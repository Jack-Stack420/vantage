"""Step 21: Vantage on Linux (vantage/linux) and the split between the two systems.

    python tests/test_step21.py [--quick]     (nothing here is slow; --quick changes nothing)

Made-up /proc and /sys files in temp folders. The classes marked LINUX run on Linux only; the rest runs on both.
"""
import os
import queue
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import vantage  # noqa: E402
from vantage import core, hardware, history, readers, settings, store, themes, uiproc, uiwin  # noqa: E402
from vantage import linux  # noqa: E402
from vantage.linux import perf  # noqa: E402

LINUX = unittest.skipUnless(vantage.LINUX, "Linux only")
GB = 1024 ** 3


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def put(root, path, text):
    path = os.path.join(root, *path.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class TestParsers(unittest.TestCase):
    def test_meminfo(self):
        got = perf.meminfo("MemTotal:  1000 kB\nHugePages_Total:   3\nodd line\n")
        self.assertEqual(got, {"MemTotal": 1024000, "HugePages_Total": 3})

    def test_diskstats(self):
        got = perf.diskstats(" 259 0 nvme0n1 10 1 200 5 20 2 400 6 0 70 80 0 0 0 0 0 0\n short\n")
        self.assertEqual(got, {"nvme0n1": (200 * 512, 400 * 512, 70)})

    def test_default_routes_lowest_metric_first(self):
        text = ("Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
                "wlan0 00000000 0100000A 0003 0 0 600 00000000 0 0 0\n"
                "eth0 00000000 0100000A 0003 0 0 100 00000000 0 0 0\n"
                "eth0 0000000A 00000000 0001 0 0 100 00FFFFFF 0 0 0\n")
        self.assertEqual(perf.default_routes(text), ["eth0", "wlan0"])

    def test_pick_adapter(self):
        stats = {"eth0": (False, 0), "wlan0": (True, 100), "eth1": (True, 1000)}
        self.assertEqual(perf.pick_adapter(stats, ["wlan0"]), "wlan0", "the one the internet goes through")
        self.assertEqual(perf.pick_adapter(stats, []), "eth1", "else a wired one that is up")
        self.assertIsNone(perf.pick_adapter({}, []))

    def test_group_memory(self):
        self.assertEqual(perf.group_memory([("b", 5), ("a", 3), ("a", 4)], 1), [["a", 2, 7]])


@LINUX
class TestLinuxSource(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proc, self.sys = os.path.join(tmp.name, "proc"), os.path.join(tmp.name, "sys")
        put(self.proc, "meminfo", "MemTotal: 1000 kB\nMemAvailable: 600 kB\nBuffers: 1 kB\nCached: 2 kB\nSReclaimable: 3 kB\n"
                                  "SwapTotal: 100 kB\nSwapFree: 75 kB\nCommitLimit: 9 kB\nCommitted_AS: 8 kB\n")
        put(self.proc, "loadavg", "0.1 0.2 0.3 2/345 99\n")
        put(self.proc, "sys/fs/file-nr", "77\t0\t999\n")
        put(self.proc, "12/comm", "demo\n")
        put(self.proc, "12/statm", "100 50 20 1 0 1 0\n")
        put(self.proc, "13/comm", "kthread\n")
        put(self.proc, "13/statm", "0 0 0 0 0 0 0\n")
        self.disk(0, 0, 0)
        for name in ("nvme0n1", "loop0", "zram0", "dm-0"):
            os.makedirs(os.path.join(self.sys, "block", name))
        part = os.path.join(self.sys, "devices", "nvme0n1", "nvme0n1p2")
        put(self.sys, "devices/nvme0n1/nvme0n1p2/partition", "2\n")
        crypt = os.path.join(self.sys, "devices", "dm-0")
        os.makedirs(os.path.join(crypt, "slaves", "nvme0n1p2"))
        os.makedirs(os.path.join(self.sys, "class", "block"))
        os.symlink(part, os.path.join(self.sys, "class", "block", "nvme0n1p2"))
        os.symlink(crypt, os.path.join(self.sys, "class", "block", "dm-0"))
        put(self.sys, "devices/system/cpu/cpu0/cpufreq/scaling_cur_freq", "1000000\n")
        put(self.sys, "devices/system/cpu/cpu1/cpufreq/scaling_cur_freq", "3000000\n")
        put(self.sys, "class/net/eth0/statistics/rx_bytes", "10\n")
        put(self.sys, "class/net/eth0/statistics/tx_bytes", "20\n")
        self.now = 100.0
        with mock.patch.object(perf.psutil, "disk_partitions", return_value=[]):
            self.source = perf.LinuxSource(self.proc, self.sys, clock=lambda: self.now)

    def disk(self, read, written, busy):
        put(self.proc, "diskstats", f"259 0 nvme0n1 1 0 {read} 0 1 0 {written} 0 0 {busy} 0\n7 0 loop0 1 0 9 0 1 0 9 0 0 9 0\n")

    def test_counters(self):
        self.now, _ = 102.0, self.disk(4000, 2000, 500)
        c = self.source.counters()
        self.assertEqual(c["clock"], 2000)
        self.assertEqual(c["cached"], 6 * 1024)
        self.assertEqual(c["pagefile_pct"], 25)
        self.assertEqual(c["disks"], {0: {"name": "nvme0n1", "letters": [], "busy": 25.0, "read": 1024000.0, "write": 512000.0}})

    def test_counters_that_start_again_give_no_negative_rate(self):
        self.now, _ = 101.0, self.disk(500, 500, 500)
        self.source.counters()
        self.now, _ = 102.0, self.disk(1, 1, 1)
        self.assertEqual(self.source.counters()["disks"][0]["read"], 0)

    def test_unknown_is_none(self):
        for name in ("cpu0", "cpu1"):
            os.remove(os.path.join(self.sys, "devices/system/cpu", name, "cpufreq/scaling_cur_freq"))
        put(self.proc, "meminfo", "MemTotal: 1000 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n")
        c = self.source.counters()
        self.assertEqual([c["clock"], c["cached"], c["pagefile_pct"]], [None] * 3)
        self.assertIsNone(self.source.net_counter("eth9"))
        with self.assertRaises(OSError):
            self.source.performance()

    def test_performance_and_net(self):
        p = self.source.performance()
        self.assertEqual((p["total"], p["available"], p["processes"], p["threads"], p["handles"]),
                         (1024000, 614400, 2, 345, 77))
        self.assertEqual(self.source.net_counter("eth0"), (10, 20))

    def test_volumes_through_encryption_and_counted_once(self):
        part = mock.Mock(device="/dev/dm-0", mountpoint="/home"), mock.Mock(device="/dev/dm-0", mountpoint="/"), \
            mock.Mock(device="/dev/loop0", mountpoint="/snap/x")
        with mock.patch.object(perf.psutil, "disk_partitions", return_value=part), \
                mock.patch.object(perf.psutil, "disk_usage", return_value=mock.Mock(total=100, used=30, free=60)):
            self.assertEqual(self.source.volumes(), {"/": (100, 70)})
        self.assertEqual(self.source.counters()["disks"][0]["letters"], ["/"])

    def test_top_memory(self):
        self.assertEqual(perf.top_memory(proc=self.proc), [["demo", 1, 30 * os.sysconf("SC_PAGE_SIZE")]])

    def test_a_snapshot_goes_through_the_shared_reader(self):
        reader = readers.WindowsReader(lambda: self.source)
        with mock.patch.object(self.source, "adapters", return_value={"eth0": (True, 1000)}):
            reader.step(1.0)
            put(self.sys, "class/net/eth0/statistics/rx_bytes", "2010\n")
            reader.step(3.0)
        got = reader.data()["latest"]
        self.assertEqual((got["cpu"]["clock"], got["net"]["down"], got["memory"]["used"]), (2000, 1000, 409600))


@LINUX
class TestLinuxStart(unittest.TestCase):
    def test_folders_follow_xdg(self):
        env = {"HOME": "/home/someone", "XDG_DATA_HOME": "/data", "XDG_STATE_HOME": "relative"}
        with mock.patch.dict(os.environ, env):
            for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                os.environ.pop(name, None)
            self.assertEqual(linux.folders(), ("/home/someone/.config/vantage", "/data/vantage",
                                               "/home/someone/.local/state/vantage", "/home/someone/.cache/vantage"))

    def test_nothing_is_written_in_the_program_folder(self):
        for path in (settings.PATH, store.PATH, uiproc.UI_LOG, uiwin.STORAGE):
            self.assertFalse(path.startswith(ROOT + os.sep), path)

    def test_second_start_asks_the_first(self):
        from vantage.linux import app
        with tempfile.TemporaryDirectory() as tmp:
            paths = os.path.join(tmp, "lock"), os.path.join(tmp, "sock")
            first, second, actions = app.Instance(*paths), app.Instance(*paths), queue.SimpleQueue()
            self.assertTrue(first.claim())
            first.listen(actions)
            self.assertFalse(second.claim(wait=1))
            self.assertEqual(actions.get(timeout=1), ("open",))
            first.close()
            self.assertTrue(second.claim(wait=1), "free again")
            second.close()

    def test_a_real_snapshot(self):
        from vantage.linux import app
        r = app.make_readers()
        snap = r.step(round(time.time(), 1))
        self.assertIn(snap["sensors"]["state"], ("on", "none"))
        self.assertIsNone(snap["game"])
        self.assertIsNone(snap["windows"]["latest"] and snap["windows"]["error"])
        self.assertEqual(snap["gpu"]["latest"] is None, snap["gpu"]["error"] is not None)
        self.assertFalse(any(k.startswith("game") for k in store.extract(snap)))
        self.assertTrue(all("Linux" in d["text"] for d in hardware.drive_health(snap)))
        r.stop()

    def test_alerts_in_the_core(self):
        from vantage.linux import app
        with tempfile.TemporaryDirectory() as tmp:
            r = app.make_readers()
            c = core.Core(readers=r, settings_path=os.path.join(tmp, "s.json"))
            try:
                self.assertTrue(c.alerts.linux)
                self.assertIs(r.alerts, c.alerts)
                self.assertEqual(c.handle("hello", ())["missing"], list(linux.MISSING))
            finally:
                c.close()

    def test_window_process_ends_when_told_whatever_threads_wait(self):
        code = ("import threading; from vantage.linux import window; "
                "threading.Thread(target=threading.Event().wait).start(); window.leave(4)")
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=ROOT, timeout=20).returncode, 4)

    def test_title_bar_of_every_theme(self):
        from vantage.linux import window
        for theme in themes.IDS:
            self.assertRegex(window.title_css(theme), r"background: #[0-9a-f]{6}", theme)


@unittest.skipUnless(vantage.LINUX, "Linux only")
class TestCost(unittest.TestCase):
    def test_vantage_and_its_web_processes_are_found(self):
        from vantage import cost
        parts = cost.find([(10, 1, "python3", ["python3", cost.SCRIPT]),
                           (11, 10, "python3", ["python3", cost.SCRIPT, "--ui"]),
                           (12, 11, "webkitwebprocess", None), (13, 11, "webkitnetworkprocess", None),
                           (14, 1, "webkitwebprocess", None),  # another program's
                           (15, 1, "python3", ["python3", cost.SCRIPT, "--cost"])], {"sensor reader": None, "FPS reader": None})
        self.assertEqual(parts, {10: "core", 11: "window", 12: "window", 13: "window"})


class TestSplit(unittest.TestCase):
    def test_the_page_knows_every_missing_part(self):
        used = set(re.findall(r'data-needs="(\w+)"', read("vantage", "ui", "index.html")))
        self.assertLessEqual(used, {*linux.MISSING, "gpu", "nvidia"}, "a data-needs nobody can be missing")  # the last two: the computer's own
        self.assertEqual(set(linux.MISSING) - used, set())

    def test_windows_has_everything(self):
        if not vantage.LINUX:
            self.assertEqual(vantage.MISSING, ())
            self.assertEqual(vantage.DATA, os.path.join(vantage.ROOT, "data"))
            self.assertEqual({vantage.CONFIG, vantage.CACHE}, {vantage.DATA})

    def test_the_page_policy_stays_strict(self):
        self.assertNotIn("unsafe-eval", read("vantage", "ui", "index.html"))


class TestUsage(unittest.TestCase):
    NOW = 1_700_000_000

    def test_build(self):
        b = (self.NOW // 300) * 300 - 600
        got = history.usage_build("24h", self.NOW, {"cpu": [[(b, 10, 5, 50)]],
                                                    "read": [[(b, 1, 0, 7)], [(b, 2, 0, 9), (b + 300, 4, 0, 4)]]})
        self.assertEqual([v for v in got["lines"]["cpu"] if v is not None], [10])
        self.assertEqual([v for v in got["lines"]["read"] if v is not None], [3, 4], "added up over the drives")
        self.assertEqual(got["highest"]["read"], [9, b + 150])
        self.assertIsNone(got["highest"]["ram"])

    def test_kept_over_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "history.db")
            for i in (3, 2):  # two runs of Vantage
                recorder = store.Recorder(store.Store(path), clock=lambda: self.NOW)
                recorder.add(self.NOW - i * 600, {"cpu.load": 10.0 * i, "disk.0.read": 5.0, "disk.1.read": 6.0})
                recorder.close()
            s = store.Store(path)
            got = history.usage_view(s, "24h", self.NOW)
            s.close()
        self.assertIsNone(got["error"])
        self.assertEqual([v for v in got["lines"]["cpu"] if v is not None], [30, 20])
        self.assertEqual(got["highest"]["cpu"][0], 30)
        self.assertEqual([v for v in got["lines"]["read"] if v is not None], [11, 11])

    def test_no_store_and_odd_ranges(self):
        for rng in ("24h", "7d", "30d", "x", None):
            got = history.usage_view(None, rng, self.NOW)
            self.assertFalse(any(v is not None for line in got["lines"].values() for v in line))
            self.assertEqual(len(got["t"]), len(got["lines"]["cpu"]))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
