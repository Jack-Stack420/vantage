"""Step 27: one codebase for Windows and Linux (0.24.0): what both use is there once, each system's own part stays its own, and settings
and history of the versions before still open.

    python tests/test_step27.py [--quick]     (nothing here is slow; --quick changes nothing)

Everything is made up and in temp folders. The class marked LINUX runs on Linux only, the one marked WINDOWS on Windows only.
"""
import ast
import importlib.util
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import vantage  # noqa: E402
from vantage import cardlist, hardware, history, names, readers, settings, store  # noqa: E402
from vantage.linux import perf  # noqa: E402  (plain file reading: works on both)

LINUX = unittest.skipUnless(vantage.LINUX, "Linux only")
WINDOWS = unittest.skipIf(vantage.LINUX, "Windows only")


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def modules():
    for folder, _, files in os.walk(os.path.join(ROOT, "vantage")):
        for name in files:
            if name.endswith(".py"):
                yield os.path.relpath(os.path.join(folder, name), ROOT)


class TestOnce(unittest.TestCase):
    def test_nothing_is_defined_twice(self):
        for path in modules():
            tree = ast.parse(read(path))
            for body in [tree.body] + [c.body for c in tree.body if isinstance(c, ast.ClassDef)]:
                found = [x.name for x in body if isinstance(x, (ast.FunctionDef, ast.ClassDef)) and not x.decorator_list]
                self.assertEqual(sorted(found), sorted(set(found)), path)

    def test_the_page_has_everything_once(self):
        found = re.findall(r"^(?:async )?(?:function|const|let) (\w+)", read("vantage", "ui", "app.js"), re.M)
        self.assertEqual(sorted(found), sorted(set(found)))
        ids = re.findall(r'\bid="([^"]+)"', read("vantage", "ui", "index.html"))
        self.assertEqual(sorted(ids), sorted(set(ids)))

    def test_no_marks_of_the_merge(self):
        for path in [*modules(), "vantage/ui/app.js", "vantage/ui/app.css", "vantage/ui/index.html", "README.md", "CHANGELOG.md"]:
            self.assertNotRegex(read(path), r"(?m)^(<{7}|={7}$|>{7}|\|{7})", path)

    def test_linux_parts_are_asked_for_behind_the_split(self):
        """Every import of vantage.linux in the shared code is under an `if LINUX` (or in vantage.py's own Linux part)."""
        for path in modules():
            if os.sep + "linux" + os.sep in path:
                continue
            for node in ast.parse(read(path)).body:  # at the top level: what every start loads
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse((node.module or "").startswith("linux"), path)

    def test_computers_own_parts_dont_hide_vantages(self):
        """hideMissing() goes by the graphics cards. It must leave a data-needs it doesn't know alone, or Windows loses its power caps."""
        code = re.search(r"function hideMissing\(.*?\n}", read("vantage", "ui", "app.js"), re.S).group()
        self.assertIn("there !== undefined", code)
        self.assertEqual(set(re.findall(r"(\w+): all\.", code)), {"gpu", "nvidia"})


class TestCards(unittest.TestCase):
    class Fake:
        def __init__(self, name, error=None):
            self.name, self.error, self.closed, self.latest = name, error, False, None

        def step(self, t):
            if self.error:
                raise OSError(self.error)
            self.latest = {"temp": 50}

        def fail(self, text, t):
            self.latest, self.why = None, text

        def data(self):
            return {"id": self.name, "latest": self.latest, "detail": {"name": self.name}, "error": getattr(self, "why", None)}

        def close(self):
            self.closed = True

    def listed(self, *cards):
        test = self

        class Listed(cardlist.CardList):
            scans = 0

            def scan(self):
                self.scans += 1
                self.keep({c.name: c for c in test.now})
        self.now = list(cards)
        return Listed()

    def test_one_that_fails_leaves_the_others(self):
        c = self.listed(self.Fake("a", "broken"), self.Fake("b"))
        c.step(1.0)
        data = c.data()
        self.assertEqual((data["latest"], data["error"]), (None, "OSError: broken"))
        self.assertEqual(data["all"][1]["latest"], {"temp": 50})

    def test_scans_again_and_closes_what_is_gone(self):
        a, b = self.Fake("a"), self.Fake("b")
        c = self.listed(a, b)
        c.step(1.0)
        c.step(2.0)
        self.assertEqual(c.scans, 1)
        self.now = [b]
        c.step(1.0 + cardlist.SCAN_SECS + 1)
        self.assertEqual((c.scans, a.closed, b.closed, [x["id"] for x in c.data()["all"]]), (2, True, False, ["b"]))
        c.step(5.0)  # the clock went back
        self.assertEqual(c.scans, 3)

    def test_none(self):
        c = self.listed()
        c.step(1.0)
        self.assertEqual(c.data(), {"latest": None, "detail": {}, "error": cardlist.NONE_FOUND, "all": [], "game": None})

    def test_never_given(self):
        g = cardlist.Given()
        for _ in range(cardlist.LOOKS):
            self.assertEqual(g.absent(), [])
            g.saw({"temp": 50, "util": None, "power": None})
        self.assertEqual(set(g.absent()), set(cardlist.NAMES) - {"temp"})

    def test_both_systems_use_it(self):
        self.assertTrue(issubclass(readers.Cards, cardlist.CardList))
        for path in ("vantage/cards.py", "vantage/linux/gpus.py"):
            text = read(path)
            self.assertIn("class Cards(CardList)", text)
            self.assertNotRegex(text, r"(?m)^(KEYS|NONE_FOUND|SCAN_SECS|LOOKS) =")


class TestLaptop(unittest.TestCase):
    """The battery and the kind of computer on Linux, in the shape Windows gives them."""

    def folder(self, **supplies):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, files in supplies.items():
            os.makedirs(os.path.join(tmp.name, "class/power_supply", name))
            for what, value in files.items():
                with open(os.path.join(tmp.name, "class/power_supply", name, what), "w") as f:
                    f.write(f"{value}\n")
        return tmp.name

    def battery(self, **supplies):
        return perf.battery_from(perf.supplies(self.folder(**supplies)))

    def test_emptying(self):
        got = self.battery(BAT0={"type": "Battery", "present": 1, "status": "Discharging", "capacity": 40, "energy_now": 20_000_000,
                                 "energy_full": 50_000_000, "power_now": 10_000_000}, AC={"type": "Mains", "online": 0})
        self.assertEqual(got, {"percent": 40, "plugged": False, "charging": False, "power": 10, "seconds": 7200})

    def test_charging_told_in_amperes(self):
        got = self.battery(BAT1={"type": "Battery", "status": "Charging", "charge_now": 2_000_000, "charge_full": 4_000_000,
                                 "current_now": 1_500_000, "voltage_now": 12_000_000}, ADP={"type": "Mains", "online": 1})
        self.assertEqual((got["percent"], got["plugged"], got["charging"], got["power"], got["seconds"]), (50, True, True, 18, None))

    def test_full_and_without_a_number(self):
        full = self.battery(BAT0={"type": "Battery", "status": "Full", "capacity": 100, "power_now": 0}, AC={"type": "Mains", "online": 1})
        self.assertEqual((full["power"], full["charging"], full["plugged"]), (0, False, True))
        silent = self.battery(BAT0={"type": "Battery", "status": "Discharging", "capacity": 70, "power_now": 0})
        self.assertEqual((silent["power"], silent["seconds"], silent["plugged"]), (None, None, False))

    def test_two_count_together(self):
        one = {"type": "Battery", "status": "Discharging", "capacity": 90, "energy_now": 9_000_000, "energy_full": 10_000_000, "power_now": 5_000_000}
        two = dict(one, status="Not charging", capacity=30, energy_now=9_000_000, energy_full=30_000_000, power_now=0)
        got = self.battery(BAT0=one, BAT1=two)
        self.assertEqual((got["percent"], got["power"], got["seconds"]), (45, 5, 18 / 5 * 3600))

    def test_only_the_computers_own(self):
        self.assertIsNone(self.battery(mouse={"type": "Battery", "scope": "Device", "capacity": 55, "status": "Discharging"},
                                       AC={"type": "Mains", "online": 1}))
        self.assertIsNone(self.battery())

    def test_kind_and_processor(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "class/dmi/id"))
            with open(os.path.join(tmp, "cpuinfo"), "w") as f:
                f.write("processor\t: 0\nmodel name\t: Fake(R) Core(TM) 9 CPU @ 3.00GHz\n")
            source = perf.LinuxSource.__new__(perf.LinuxSource)
            source.sys = source.proc = tmp
            for case, kind in (("10", "laptop"), ("3", "desktop"), ("1", None)):
                with open(os.path.join(tmp, "class/dmi/id/chassis_type"), "w") as f:
                    f.write(case + "\n")
                self.assertEqual(source.machine(), {"kind": kind, "cpu": "Fake Core 9 @ 3.00GHz"})

    def test_battery_power_is_shown_once(self):
        snap = readers.demo_snapshot(5000.0)
        snap["windows"]["latest"]["battery"] = {"percent": 50, "plugged": False, "charging": False, "power": 9.0, "seconds": 60}
        said = [r["name"] for r in hardware.rows(snap)]
        self.assertEqual([n for n in said if "Battery" in n], ["Battery charge", "Battery power (in or out)"])
        snap["sensors"]["reading"]["battery"] = [("Battery 1 power (in or out)", 9.0, "W", 1), ("Battery 1 voltage", 12.0, "V", 2)]
        said = [r["name"] for r in hardware.rows(snap)]
        self.assertEqual(sum("power (in or out)" in n for n in said), 1)
        self.assertIn("Battery charge", said)

    def test_names(self):
        self.assertEqual((names.cpu(None), names.gpu("AMD Radeon(TM) Graphics")), ("", "AMD Radeon Graphics"))


class TestFromBefore(unittest.TestCase):
    def test_settings_of_both(self):
        """0.20.1 on Windows and 0.23.0 on Linux: every value stays, also one the other system doesn't know."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            old = dict(settings.DEFAULTS, theme="daylight", temp_unit="F", mangohud=True, power_caps=True, games_always=["demo.exe"], kept="as it is")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(old, f)
            values = settings.load(path)
            settings.save(dict(values, last_screen="history"), path)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), dict(old, last_screen="history"))

    def test_history_of_both(self):
        """Names only one system wrote until now are read by both."""
        now = 1_700_000_000
        with tempfile.TemporaryDirectory() as tmp:
            s = store.Store(os.path.join(tmp, "history.db"))
            self.addCleanup(s.close)
            s.write(now // 60 * 60 - 600, {"cpu.temp": [60, 60, 60, 1], "gpu.temp": [50, 50, 50, 1], "gpu2.temp": [44, 44, 44, 1],
                                           "gpu2.clock": [900, 900, 900, 1], "disk.0.read": [5, 5, 5, 1], "gamegpu.temp": [51, 51, 51, 1]})
            got = history.view(s, "24h", now)
            self.assertEqual((got["error"], got["hottest"]["cpu"][0], got["hottest"]["gpu2"][0]), (None, 60, 44))
            self.assertEqual(history.usage_view(s, "24h", now)["highest"]["read"][0], 5)
            s.close()


@WINDOWS
class TestWindowsDownload(unittest.TestCase):
    def test_without_the_linux_part(self):
        spec = importlib.util.spec_from_file_location("build_exe", os.path.join(ROOT, "tools", "build-exe.py"))
        exe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(exe)
        self.assertIn("vantage.linux", exe.EXCLUDE)

    def test_nothing_of_linux_is_loaded(self):
        import subprocess
        code = "import sys; import vantage.core, vantage.readers, vantage.uiwin, vantage.tray; print([m for m in sys.modules if m.startswith('vantage.linux')])"
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual((out.stdout.strip(), out.returncode), ("[]", 0), out.stderr)


@LINUX
class TestLinuxCards(unittest.TestCase):
    """The same questions to a made-up computer with AMD's built-in graphics and a separate AMD card (test_step22.py has the files)."""

    def setUp(self):
        import test_step22
        from vantage.linux import gpus
        self.gpus = gpus
        self.computer = test_step22.Computer()
        self.computer.setUp()
        self.addCleanup(self.computer.doCleanups)
        self.computer.make(test_step22.amd_laptop, test_step22.amd_card)

    def test_as_on_windows(self):
        cards = self.computer.cards()
        for _ in range(cardlist.LOOKS):
            self.computer.now += 1
            cards.step(self.computer.now)
        data = cards.data()
        self.assertEqual([c["detail"]["integrated"] for c in data["all"]], [False, True])
        for card in data["all"]:
            self.assertEqual(card["detail"]["maker"], "AMD")
            self.assertIn("reasons", card["latest"])
            self.assertIsNone(card["latest"]["hardware_slowdown"])
            self.assertEqual([k for k in card["detail"]["absent"] if card["latest"][k] is not None], [])
        self.assertIsNone(data["game"])
        self.assertFalse(hardware.tells_why(data), "only NVIDIA's driver says why it slows down")

    def test_report(self):
        root, find, waited = self.computer.root, self.gpus.find, []
        with mock.patch.object(self.gpus, "find", lambda *a, **k: find(*a, **k) if a else find(root + "/sys", root + "/proc")):
            lines = self.gpus.report(self.computer.cards(), wait=waited.append)
        self.assertEqual(len(waited), cardlist.LOOKS)
        self.assertEqual(sum("maker 1002" in line for line in lines), 2)
        self.assertIn("Vantage shows:", lines)
        self.assertTrue(any(line.startswith("GPU 2: ") for line in lines))


if __name__ == "__main__":
    unittest.main(argv=[a for a in sys.argv if a != "--quick"])
