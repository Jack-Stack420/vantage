"""Step 3: the Overview's live readings and the SQLite history store.

    python tests\\test_step3.py            everything (about 10 s)
    python tests\\test_step3.py --quick    no real NVML / Windows reads and no size measurement

Writes only to a temp folder, never to data\\. Nothing here changes a hardware setting or loads the
hardware: the readers are fakes, except one short read-only sample of the real ones (not with --quick).
"""
import json
import os
import pickle
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from vantage import cards, core, drives, gpu, readers, sensors, settings, store, uiwin, wingpu  # noqa: E402

QUICK = "--quick" in sys.argv
UI = os.path.join(ROOT, "vantage", "ui")
GB = 1024 ** 3


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def fake_readers(recorder=None, windows=None, sensors_on=True):
    """Readers on step 2's fakes: a fake nvml.dll, fake Windows counters and a fake sensor switch."""
    import test_step2 as s2
    switch = s2.FakeSwitch()
    card = wingpu.Found((1, 0, 0), wingpu.NVIDIA, "Fake RTX", (0, 1), 8 << 30, 16 << 30)
    r = readers.Readers(gpu=cards.Cards(find=lambda: [card], open_nvidia=lambda bus=None: gpu.Nvml(library=s2.FakeNvmlLib())),
                        windows=windows or readers.WindowsReader(s2.FakeSource), switch=switch,
                        interval=0.05, recorder=recorder)
    if sensors_on:
        switch.set(True)
    return r


def full_snapshot(t=5000.0):
    """A real snapshot from the fakes, with a full sensor reading parsed from step 2's sample file."""
    import test_step2 as s2
    r = fake_readers()
    snap = r.step(t)
    snap["sensors"] = {"state": "on", "detail": "", "reading": sensors.parse(s2.sample_file(t))}
    with mock.patch.object(drives, "LINUX", False):  # Windows' readings, wherever this runs
        return r.names.apply(snap)  # the drives' list again, now with the sensor reader's


# ------------------------------------------------------------------ extract and Recent
class TestExtract(unittest.TestCase):
    def test_full_snapshot(self):
        snap = full_snapshot()
        v = store.extract(snap)
        self.assertEqual(v["gpu.temp"], 61)
        self.assertEqual(v["gpu.load"], 97)
        self.assertEqual(v["gpu.vram"], 5 << 30)
        self.assertAlmostEqual(v["gpu.power"], 158.4)
        self.assertEqual(v["cpu.load"], 20.0)
        self.assertEqual(v["ram.used"], 16 << 30)
        self.assertEqual(v["disk.0.busy"], 3.0)
        self.assertEqual(v["cpu.temp"], 45.0)
        self.assertTrue(any(k.startswith("fan.") for k in v), sorted(v))
        self.assertTrue(any(k.startswith("board.") for k in v), sorted(v))
        self.assertTrue(any(re.fullmatch(r"disk\.\d+\.temp", k) for k in v), sorted(v))
        for key, value in v.items():
            self.assertIsInstance(value, float, key)
            self.assertEqual(key.count("."), 1 if not key.startswith(("disk.", "dimm.")) else 2, key)

    def test_missing_parts_and_bad_values(self):
        self.assertEqual(store.extract(None), {})
        self.assertEqual(store.extract({"gpu": {"latest": None}, "windows": {"latest": None},
                                        "sensors": {"reading": None}}), {})
        snap = full_snapshot()
        snap["gpu"]["latest"].update(temp=float("nan"), util=True, power=None, fan="55")
        v = store.extract(snap)
        for key in ("gpu.temp", "gpu.load", "gpu.power", "gpu.fan"):
            self.assertNotIn(key, v)

    def test_names_and_cap(self):
        snap = full_snapshot()
        snap["sensors"]["reading"]["fans"] = [(f"Fan.{i}", 100.0 + i) for i in range(500)]
        v = store.extract(snap)
        self.assertLessEqual(len(v), store.MAX_METRICS)
        self.assertIn("fan.Fan_0", v)

    def test_recent_window_and_since(self):
        r = store.Recent(seconds=5)
        for t in range(1, 9):
            r.add(float(t), {"cpu.load": t * 10.0})
        d = r.data()
        self.assertEqual(d["t"], [4.0, 5.0, 6.0, 7.0, 8.0])
        self.assertEqual(d["cpu.load"], [40.0, 50.0, 60.0, 70.0, 80.0])
        self.assertEqual(d["gpu.temp"], [None] * 5)
        self.assertEqual(r.data(since=6.0)["t"], [7.0, 8.0])
        self.assertEqual(r.data(since=8.0)["t"], [])
        self.assertEqual(r.data(since=99.0)["t"], [4.0, 5.0, 6.0, 7.0, 8.0], "clock went back: everything")
        r.add(2.0, {"cpu.load": 1.0})  # the clock went back
        self.assertEqual(r.data()["t"], [2.0])
        json.dumps(r.data())


# ------------------------------------------------------------------ the database
class TestStore(TempDir):
    def make(self, days=30):
        self.path = os.path.join(self.tmp, "sub", "history.db")
        return store.Store(self.path, days=days)

    def test_write_series_and_reopen(self):
        s = self.make()
        s.write(600, {"cpu.temp": [50.0 * 60, 40.0, 70.0, 60], "gpu.temp": [60.0 * 30, 55.0, 65.0, 30]})
        s.write(660, {"cpu.temp": [52.0 * 60, 45.0, 60.0, 60]})
        self.assertEqual(s.series("cpu.temp", 0, 10_000), [(600, 50.0, 40.0, 70.0), (660, 52.0, 45.0, 60.0)])
        self.assertEqual(s.series("cpu.temp", 660, 10_000), [(660, 52.0, 45.0, 60.0)])
        self.assertEqual(s.series("nothing", 0, 10_000), [])
        self.assertEqual(s.metrics(), ["cpu.temp", "gpu.temp"])
        info = s.info()
        self.assertEqual((info["minutes"], info["first"], info["last"]), (2, 600, 660))
        self.assertGreater(info["bytes"], 0)
        s.close()
        s2 = store.Store(self.path)
        s2.write(720, {"gpu.temp": [70.0, 70.0, 70.0, 1]})
        self.assertEqual(len(s2.series("gpu.temp", 0, 10_000)), 2)
        self.assertEqual(s2.series("cpu.temp", 0, 10_000)[0][1], 50.0)
        s2.close()

    def test_same_minute_twice_is_merged(self):
        s = self.make()
        s.write(600, {"cpu.temp": [40.0 * 30, 38.0, 44.0, 30]})
        s.write(600, {"cpu.temp": [60.0 * 10, 55.0, 70.0, 10]})  # Vantage restarted within the minute
        (t, avg, lo, hi), = s.series("cpu.temp", 0, 10_000)
        self.assertAlmostEqual(avg, (40 * 30 + 60 * 10) / 40)
        self.assertEqual((lo, hi), (38.0, 70.0))
        n = sqlite3.connect(self.path).execute("SELECT n FROM minute").fetchone()[0]
        self.assertEqual(n, 40)
        s.close()

    def test_buckets(self):
        s = self.make()
        for m in range(120):  # two hours: the first at 10 °C, the second at 20 °C
            value = 10.0 if m < 60 else 20.0
            s.write(3600 + m * 60, {"cpu.temp": [value * 60, value - 1, value + m, 60]})
        hours = s.series("cpu.temp", 0, 10 ** 6, step=3600)
        self.assertEqual([h[0] for h in hours], [3600, 7200])
        self.assertEqual([h[1] for h in hours], [10.0, 20.0])
        self.assertEqual(hours[1][2:], (19.0, 20.0 + 119))
        s.close()

    def test_prune(self):
        s = self.make(days=1)
        now = 10 * 86400
        s.write(now - 2 * 86400, {"cpu.temp": [1.0, 1.0, 1.0, 1]})
        s.write(now - 3600, {"cpu.temp": [2.0, 2.0, 2.0, 1]})
        self.assertEqual(s.prune(now), 1)
        self.assertEqual([r[0] for r in s.series("cpu.temp", 0, 10 ** 9)], [now - 3600])
        s.close()

    def test_broken_file_is_kept_aside(self):
        s = self.make()
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "wb") as f:
            f.write(b"this is not a database" * 100)
        s.write(600, {"cpu.temp": [1.0, 1.0, 1.0, 1]})
        self.assertEqual(len(s.series("cpu.temp", 0, 10_000)), 1)
        aside = [n for n in os.listdir(os.path.dirname(self.path)) if ".broken-" in n]
        self.assertEqual(len(aside), 1, "the old file is moved aside, not deleted")
        s.close()

    def test_info_of_a_new_store(self):
        s = self.make()
        self.assertEqual(s.info()["minutes"], 0)
        s.close()

    @unittest.skipIf(QUICK, "--quick")
    def test_size_per_day(self):
        """About as many metrics as this PC gives, for 4 hours; 30 days must stay well under 200 MB."""
        s = self.make()
        sums = {f"m{i}": [50.0 * 60, 40.0, 60.0, 60] for i in range(40)}
        for m in range(240):
            s.write(m * 60, sums)
        s.close()
        per_day = os.path.getsize(self.path) * 6
        print(f"\n    history size: about {per_day / 1e6:.1f} MB a day, {per_day * 30 / 1e6:.0f} MB for 30 days "
              f"(40 metrics)", end=" ")
        self.assertLess(per_day * 30, 200e6)


# ------------------------------------------------------------------ the recorder
class BrokenStore(store.Store):
    def __init__(self, path):
        super().__init__(path)
        self.fail = True
        self.writes = []

    def write(self, minute, sums):
        if self.fail:
            raise sqlite3.OperationalError("database is locked")
        self.writes.append(minute)
        super().write(minute, sums)


class TestRecorder(TempDir):
    def test_minute_sums_written_when_the_minute_ends(self):
        s = store.Store(os.path.join(self.tmp, "h.db"))
        rec = store.Recorder(s, clock=lambda: 0.0)
        for t in range(600, 660):
            rec.add(t + 0.3, {"cpu.temp": 40.0 + (t % 3), "gpu.temp": 50.0})
        self.assertEqual(s.info()["minutes"], 0, "nothing is written during the minute")
        rec.add(660.2, {"cpu.temp": 99.0})
        (t, avg, lo, hi), = s.series("cpu.temp", 0, 10_000)
        self.assertEqual((t, lo, hi), (600, 40.0, 42.0))
        self.assertAlmostEqual(avg, 41.0)
        self.assertEqual(rec.written, 1)
        rec.close()  # writes the minute so far
        s2 = store.Store(s.path)
        self.assertEqual(s2.series("cpu.temp", 660, 10_000), [(660, 99.0, 99.0, 99.0)])
        self.assertEqual(rec.info()["minutes"], 2)
        s2.close()

    def test_errors_are_kept_and_retried(self):
        s = BrokenStore(os.path.join(self.tmp, "h.db"))
        rec = store.Recorder(s, clock=lambda: 0.0)
        rec.add(600, {"cpu.temp": 40.0})
        rec.add(660, {"cpu.temp": 41.0})  # minute 600 can't be written
        self.assertIn("locked", rec.error)
        self.assertEqual(len(rec.pending), 1)
        self.assertIn("locked", rec.info()["error"])
        s.fail = False
        rec.add(720, {"cpu.temp": 42.0})
        self.assertIsNone(rec.error)
        self.assertEqual(s.writes, [600, 660])
        rec.close()

    def test_waiting_minutes_are_capped(self):
        s = BrokenStore(os.path.join(self.tmp, "h.db"))
        rec = store.Recorder(s, clock=lambda: 0.0)
        for m in range(100):
            rec.add(m * 60.0, {"cpu.temp": 40.0})
        self.assertEqual(len(rec.pending), 60)
        s.close()

    def test_prunes_now_and_then(self):
        now = [100 * 86400.0]
        s = store.Store(os.path.join(self.tmp, "h.db"), days=1)
        s.write(int(now[0] - 3 * 86400), {"cpu.temp": [1.0, 1.0, 1.0, 1]})
        rec = store.Recorder(s, clock=lambda: now[0])
        rec.add(now[0], {"cpu.temp": 1.0})
        rec.add(now[0] + 60, {"cpu.temp": 1.0})
        self.assertEqual([r[0] for r in s.series("cpu.temp", 0, 10 ** 9)], [int(now[0])])
        rec.close()


# ------------------------------------------------------------------ readers, core and window
class TestReadersRecord(TempDir):
    def test_readers_feed_recent_and_history(self):
        s = store.Store(os.path.join(self.tmp, "h.db"))
        r = fake_readers(recorder=store.Recorder(s, clock=lambda: 0.0))
        for t in (6000.0, 6001.0, 6059.0, 6060.0):
            snap = r.step(t)
        pickle.dumps(snap)
        self.assertEqual(r.recent.data()["t"], [6000.0, 6001.0, 6059.0, 6060.0])
        self.assertEqual(r.recent.data()["gpu.temp"], [61.0] * 4)
        self.assertEqual(s.series("gpu.temp", 0, 10 ** 6), [(6000, 61.0, 61.0, 61.0)])
        self.assertEqual(s.series("cpu.temp", 0, 10 ** 6), [(6000, 50.0, 50.0, 50.0)])  # FakeSwitch's reading
        r.stop()
        self.assertEqual(len(store.Store(s.path).series("gpu.temp", 0, 10 ** 6)), 2, "stop writes the last minute")

    def test_history_failing_never_stops_the_readings(self):
        class Exploding:
            def add(self, t, values):
                raise RuntimeError("boom")

            def close(self):
                pass
        r = fake_readers(recorder=Exploding())
        snap = r.step(6000.0)
        self.assertEqual(snap["gpu"]["latest"]["temp"], 61)
        self.assertEqual(r.snapshot()["gpu"]["latest"]["temp"], 61)

    def test_thread_writes_on_stop(self):
        s = store.Store(os.path.join(self.tmp, "h.db"))
        r = fake_readers(recorder=store.Recorder(s)).start()
        end = time.time() + 2
        while time.time() < end and len(r.recent.data()["t"]) < 3:
            time.sleep(0.02)
        r.stop()
        self.assertGreaterEqual(store.Store(s.path).info()["minutes"], 1)


class TestCoreLive(TempDir):
    def core(self, **kw):
        from test_step1 import FakeTray, FakeUi
        return core.Core(tray=FakeTray(), make_ui=FakeUi, settings_path=os.path.join(self.tmp, "s.json"), **kw)

    def test_live_and_history_info(self):
        s = store.Store(os.path.join(self.tmp, "h.db"))
        r = fake_readers(recorder=store.Recorder(s))
        c = self.core(readers=r)
        try:
            self.assertEqual(c.handle("live", (None,)), {"readings": None, "recent": store.Recent().data()})
            for t in (6000.0, 6001.0, 6002.0):
                r.step(t)
            live = c.handle("live", (None,))
            self.assertEqual(live["readings"]["t"], 6002.0)
            self.assertEqual(live["recent"]["t"], [6000.0, 6001.0, 6002.0])
            self.assertEqual(c.handle("live", (6001.0,))["recent"]["t"], [6002.0], "only what's new")
            self.assertEqual(c.handle("live", ("6001",))["recent"]["t"], [6000.0, 6001.0, 6002.0], "bad since: all")
            self.assertEqual(c.handle("recent", ())["t"], [6000.0, 6001.0, 6002.0])
            info = c.handle("history_info", ())
            self.assertEqual(info["days"], 30)
            self.assertIsNone(info["error"])
            json.dumps(live)
            pickle.dumps(live)
        finally:
            c.link.close()
            r.stop()

    def test_selftest_core_has_demo_numbers_and_writes_nothing(self):
        before = set(os.listdir(self.tmp))
        c = core.Core(selftest=True, settings_path=os.path.join(self.tmp, "s.json"),
                      readers=fake_readers(recorder=store.Recorder(store.Store(os.path.join(self.tmp, "h.db")))))
        try:
            self.assertIsNone(c.readers)
            live = c.handle("live", (None,))
            self.assertTrue(live["readings"]["demo"])
            self.assertEqual(len(live["recent"]["t"]), store.RECENT_SECS)
            self.assertIsNone(c.handle("history_info", ()))
            self.assertIsNone(c.handle("readings", ()))
        finally:
            c.link.close()
        self.assertEqual(set(os.listdir(self.tmp)), before, "the self-test core wrote nothing")

    def test_demo_snapshot_has_the_real_shape(self):
        """The self-test's demo numbers must look exactly like real readings to the page."""
        real, demo = full_snapshot(), readers.demo_snapshot(5000.0)
        real = json.loads(json.dumps(real))  # as the page gets it (tuples become lists, keys strings)
        demo = json.loads(json.dumps(demo))

        def shape(a, b, where):
            if isinstance(a, dict):
                self.assertIsInstance(b, dict, where)
                if where in ("windows.latest.disks", "windows.latest.volumes"):
                    a, b = next(iter(a.values())), next(iter(b.values()))  # keyed by drive: compare one
                    return shape(a, b, where + ".*")
                self.assertEqual(sorted(a), sorted(b), where)
                for k in a:
                    shape(a[k], b[k], f"{where}.{k}".strip("."))
            elif isinstance(a, list) and a and b:
                shape(a[0], b[0], where + "[0]")
        shape(real["gpu"], demo["gpu"], "gpu")
        shape(real["windows"], demo["windows"], "windows")
        reading_real, reading_demo = real["sensors"]["reading"], demo["sensors"]["reading"]
        for k in ("cpu", "temps", "fans", "dimms"):
            shape(reading_real[k], reading_demo[k], f"sensors.reading.{k}")
        self.assertEqual(sorted(reading_real), sorted(reading_demo))
        self.assertLessEqual({"temp", "name"}, set(next(iter(reading_demo["drives"].values()))))
        self.assertEqual(set(store.extract(demo)) >= {"cpu.temp", "gpu.temp", "cpu.load", "ram.used"}, True)

    def test_settings_default(self):
        self.assertEqual(settings.DEFAULTS["history_days"], 30)
        self.assertEqual(store.PATH, os.path.join(ROOT, "data", "history.db"))


class TestPage(unittest.TestCase):
    def setUp(self):
        self.html, self.js = read(os.path.join(UI, "index.html")), read(os.path.join(UI, "app.js"))

    def overview(self):
        a = self.html.index('data-screen="overview"')
        return self.html[a:self.html.index("</section>", a)]

    def test_every_id_the_script_uses_exists(self):
        ids = set(re.findall(r'\bid="([\w-]+)"', self.html))
        used = set(re.findall(r'\$\("([\w-]+)"\)', self.js)) | set(re.findall(r'getElementById\("([\w-]+)"\)', self.js))
        self.assertTrue(used, "found the ids")
        self.assertEqual(sorted(used - ids), [])

    def test_overview_has_no_sample_graphs_left(self):
        ov = self.overview()
        self.assertNotIn("data-sample", ov)
        self.assertNotIn("sample", ov.lower())
        self.assertGreaterEqual(ov.count('data-live="'), 6)

    def test_page_calls_only_api_methods(self):
        called = set(re.findall(r"\bapi\.(\w+)\(", self.js))
        methods = {n for n in dir(uiwin.Api) if not n.startswith("_")}
        self.assertLessEqual({"live", "history_info"}, called)
        self.assertEqual(sorted(called - methods), [])

    def test_live_link_requests_are_known_to_the_core(self):
        src = read(os.path.join(ROOT, "vantage", "uiwin.py"))
        asked = set(re.findall(r'self\._call\("(\w+)"', src))
        c = core.Core(selftest=True)
        try:
            for name in asked - {"quit"}:
                try:
                    c.handle(name, ())
                except ValueError as e:
                    self.fail(f"the core doesn't know {name!r}: {e}")
        finally:
            c.link.close()


class TestReadOnly(unittest.TestCase):
    def test_no_writes_to_hardware(self):
        for name in ("store.py", "readers.py", "core.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            for word in ("nvidia-smi", "powercfg", "Set", "schtasks"):
                hits = re.findall(rf"\b{re.escape(word)}\w*", src) if word != "Set" else re.findall(r"nvml\w*Set\w*", src)
                self.assertEqual(hits, [], f"{name}: {word}")

    def test_store_writes_only_its_own_file(self):
        src = read(os.path.join(ROOT, "vantage", "store.py"))
        self.assertNotIn("open(", src.replace("self.open(", "").replace("def open(", ""), "no other files opened")


@unittest.skipIf(QUICK, "--quick")
class TestRealReaders(TempDir):
    def test_real_readers_record_a_minute(self):
        """Two real read-only samples (no sensor reader) into a temp database."""
        s = store.Store(os.path.join(self.tmp, "h.db"))
        r = readers.Readers(recorder=store.Recorder(s))
        try:
            now = time.time()
            minute = int(now // 60) * 60
            r.step(round(minute + 1.0, 1))
            time.sleep(1.0)
            r.step(round(minute + 2.0, 1))
        finally:
            r.gpu.close()
            r.windows.close()
            r.recorder.close()
        s2 = store.Store(s.path)
        names = s2.metrics()
        self.assertIn("cpu.load", names)
        self.assertIn("ram.used", names)
        if r.gpu.error is None:
            self.assertIn("gpu.temp", names)
        self.assertEqual(s2.info()["minutes"], 1)
        s2.close()


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
