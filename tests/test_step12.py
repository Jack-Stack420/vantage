"""Step 12: the finish. Vantage's own cost (python vantage.py --cost) and the final README.

    python tests\\test_step12.py            everything (about 3 s: watches a stand-in "core", a sleeping Python
                                            process whose command line names vantage.py; the real Vantage is never
                                            started)
    python tests\\test_step12.py --quick    without that (under 1 s)

Fakes only: made-up process lists and CPU times, files in temp folders. Nothing is started but that stand-in, and
nothing is changed.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantage import cost, hotkeys  # noqa: E402

QUICK = "--quick" in sys.argv
SCRIPT = os.path.join(ROOT, "vantage.py")
PY = r"C:\Python315\pythonw.exe"


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


# ------------------------------------------------------------------ finding Vantage's processes
class TestFind(unittest.TestCase):
    def test_roles(self):
        self.assertEqual(cost.vantage_role([PY, SCRIPT]), "core")
        self.assertEqual(cost.vantage_role([PY, SCRIPT.upper(), "--tray"]), "core", "any case")
        self.assertEqual(cost.vantage_role([PY, SCRIPT, "--ui"]), "window")
        self.assertEqual(cost.vantage_role([PY, SCRIPT, "--ui", "--selftest"]), "window")
        for args in ([PY, SCRIPT, "--cost", "60"], [PY, SCRIPT, "--readings"], [PY, SCRIPT, "--selftest"],
                     [PY, r"C:\Other\vantage.py"], [PY, "vantage.py"], [PY, "-m", "vantage"], [], None):
            self.assertIsNone(cost.vantage_role(args), args)

    def test_parts_with_children_and_reader_pids(self):
        procs = [(10, 1, "pythonw.exe", [PY, SCRIPT]),
                 (20, 10, "pythonw.exe", [PY, SCRIPT, "--ui"]),
                 (21, 20, "msedgewebview2.exe", None), (22, 21, "msedgewebview2.exe", None),  # WebView2 and its children
                 (30, 5, "msedgewebview2.exe", None),  # another app's WebView2
                 (40, 7, "powershell.exe", None),  # the sensor reader (elevated: no command line)
                 (50, 8, "powershell.exe", None), (51, 50, "presentmon-2.6.1-x64.exe", None),
                 (60, 1, "python.exe", None),  # couldn't be read
                 (70, 1, "notepad.exe", None)]
        parts = cost.find(procs, {"sensor reader": 40, "FPS reader": 50})
        self.assertEqual(parts, {10: "core", 20: "window", 21: "window", 22: "window", 40: "sensor reader",
                                 50: "FPS reader", 51: "FPS reader"})
        # a stale pid now used by another program is not Vantage's
        self.assertEqual(cost.find(procs, {"sensor reader": 70, "FPS reader": None}).get(70), None)
        self.assertEqual(cost.find([], {"sensor reader": None, "FPS reader": None}), {})

    def test_reader_pid_files(self):
        d = tempfile.mkdtemp(prefix="vantage-step12-")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "sensors.json")
        for text, want in (('{"v": 1, "pid": 4242}', 4242), ('{"pid": true}', None), ('{"pid": -1}', None),
                           ('{"pid": "7"}', None), ("[]", None), ("broken", None)):
            with open(path, "w", encoding="utf-8-sig") as f:  # the readers write a BOM (PowerShell)
                f.write(text)
            self.assertEqual(cost._reader_pid(path), want, text)
        self.assertIsNone(cost._reader_pid(os.path.join(d, "missing.json")))

    def test_readers_write_their_pid(self):
        sensor = read(os.path.join(ROOT, "tools", "sensor-reader.ps1"))
        fps = read(os.path.join(ROOT, "tools", "fps-reader.ps1"))
        self.assertIn("pid      = $PID", sensor)
        self.assertIn("state = $state; pid = $PID", fps)


# ------------------------------------------------------------------ adding it up
class TestWatch(unittest.TestCase):
    def test_cpu_and_memory_per_part(self):
        w = cost.Watch()
        mb = 2 ** 20
        w.look(0.0, {1: "core", 2: "window"}, {1: (10.0, 60 * mb), 2: (5.0, 30 * mb)})
        w.look(1.0, {1: "core", 2: "window", 3: "window"}, {1: (10.02, 61 * mb), 2: (5.5, 30 * mb), 3: (2.0, 100 * mb)})
        w.look(2.0, {1: "core", 3: "window"}, {1: (10.04, 62 * mb), 3: (2.1, 90 * mb)})  # the window closed
        r = w.report(threads=16)
        self.assertAlmostEqual(r["core"]["cpu_core"], 2.0)  # 0.04 s of CPU over 2 s
        self.assertAlmostEqual(r["core"]["cpu_all"], 0.125)
        self.assertAlmostEqual(r["window"]["cpu_core"], 30.0, msg="0.5 s + 0.1 s (the new one counts from when seen)")
        self.assertAlmostEqual(r["window"]["peak_core"], 50.0)
        self.assertEqual((r["core"]["mem"], r["core"]["peak_mem"]), (62.0, 62.0))
        self.assertEqual((r["window"]["mem"], r["window"]["peak_mem"]), (90.0, 130.0))
        self.assertFalse(r["sensor reader"]["seen"])
        self.assertAlmostEqual(r["total"]["cpu_core"], 32.0)
        json.dumps(r)

    def test_unreadable_part(self):
        w = cost.Watch()
        w.look(0.0, {1: "core", 9: "sensor reader"}, {1: (1.0, None), 9: None})
        w.look(1.0, {1: "core", 9: "sensor reader"}, {1: (1.01, None), 9: None})
        r = w.report(threads=4)
        self.assertTrue(r["sensor reader"]["unreadable"])
        self.assertEqual(r["core"]["mem"], 0.0, "memory not readable counts as 0, the CPU still counts")
        text = "\n".join(cost.lines(r, 1.0, 4, "2026-12-18 10:00"))
        self.assertIn("sensor reader   not readable without admin", text)
        self.assertIn("window          not running", text)

    def test_report_text_names_no_programs(self):
        w = cost.Watch()
        w.look(0.0, {1: "core"}, {1: (1.0, 50 * 2 ** 20)})
        w.look(60.0, {1: "core"}, {1: (1.3, 52 * 2 ** 20)})
        text = cost.lines(w.report(16), 60.0, 16, "2026-12-18 10:00")
        self.assertTrue(text[2].startswith("core"))
        self.assertIn("0.50 %", text[2])
        self.assertIn("52 MB", text[2])
        joined = "\n".join(text).lower()
        for word in (".exe", "python", "\\", "vantage.py", "webview"):
            self.assertNotIn(word, joined)

    def test_seconds_argument(self):
        self.assertEqual(cost.seconds_arg(["--cost"]), 60)
        self.assertEqual(cost.seconds_arg(["--cost", "120"]), 120)
        self.assertEqual(cost.seconds_arg(["--cost", "3"]), 10)
        self.assertEqual(cost.seconds_arg(["--cost", "99999"]), 600)
        self.assertEqual(cost.seconds_arg(["--cost", "--x"]), 60)
        with self.assertRaises(ValueError):
            cost.seconds_arg(["--cost", "abc"])

    @unittest.skipIf(QUICK, "--quick")
    def test_watches_a_stand_in_core(self):
        """A sleeping Python process whose command line names vantage.py stands in for the core (the real Vantage
        isn't started): found, measured, reported."""
        code = "import time\nt = time.time()\nwhile time.time() - t < 6:\n    sum(range(20000))\n    time.sleep(0.01)"
        stand_in = subprocess.Popen([sys.executable, "-c", code, SCRIPT], creationflags=0x08000000)
        self.addCleanup(stand_in.kill)
        time.sleep(0.5)
        said = []
        self.assertEqual(cost.run(2, write=False, out=said.append), 0)
        core_line = next(line for line in said if line.startswith("core"))
        self.assertRegex(core_line, r"\d+\.\d\d %")
        self.assertIn("window          not running", said)
        stand_in.kill()
        stand_in.wait(5)
        said = []
        if not any(cost.vantage_role(a) == "core" for _, _, _, a in cost._processes(__import__("psutil"))):
            self.assertEqual(cost.run(2, write=False, out=said.append), 1, "nothing found: it says so and stops")
            self.assertIn("isn't running", said[-1])


# ------------------------------------------------------------------ read only, and the final notes
class TestReadOnly(unittest.TestCase):
    def test_cost_only_looks(self):
        src = read(os.path.join(ROOT, "vantage", "cost.py"))
        for word in ("subprocess", "kill(", "terminate(", "suspend(", "nice(", "nvidia-smi", "powercfg", "schtasks",
                     "runas", "win32", "ctypes", "set_setting", "settings.save"):
            self.assertNotIn(word, src, word)
        self.assertEqual(src.count('open(path, "w"'), 1, "writes only its report, in data\\logs")
        self.assertIn("LOGS", src)
        self.assertNotIn("print(", src.replace("out=print", ""), "everything goes through out()")


class TestFinalNotes(unittest.TestCase):
    def setUp(self):
        self.readme = read(os.path.join(ROOT, "README.md"))

    def test_build_step(self):
        self.assertEqual(hotkeys.BUILD_STEP, 12)

    def test_readme_is_final(self):
        # the public README (0.17.0): for strangers
        self.assertNotIn("planned, step", self.readme)
        self.assertNotIn("still a preview", self.readme)
        self.assertIn("python vantage.py --cost", self.readme)
        for heading in ("## Features", "## System requirements", "## Install", "## One-time admin setup", "## Uninstall",
                        "## Reporting bugs", "## License"):
            self.assertIn(heading, self.readme, heading)
        self.assertIn("setup-vantage.ps1 -Remove", self.readme)
        self.assertIn("tests\\test_step1.py", self.readme)
        # no folder of anyone's own PC: only the example install folder and Windows' own folders
        for path in re.findall(r"[A-Z]:\\[^\s`*]*", self.readme):  # (stops at a space: "C:\Program Files" -> "C:\Program")
            self.assertTrue(path in ("C:\\Apps\\Vantage", "C:\\Program", "C:\\ProgramData\\Vantage")
                            or path.startswith("C:\\Apps\\Vantage\\"), path)
        for word in ("%USERPROFILE%", "\\Users\\"):
            self.assertNotIn(word, self.readme)


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
