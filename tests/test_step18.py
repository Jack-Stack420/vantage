"""The Windows download with Vantage.exe (tools\\build-exe.py) and what Vantage does differently as Vantage.exe.

    python tests\\test_step18.py            everything (about a minute: packs the last commit and runs its self-test)
    python tests\\test_step18.py --quick    without packing

Packs into a temp folder only; release\\ isn't touched. The packing tests need .venv-build (see tools\\build-exe.py) and are
skipped without it.
"""
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
QUICK = "--quick" in sys.argv

from vantage import VERSION, cost, games, startup, uiproc  # noqa: E402

spec = importlib.util.spec_from_file_location("build_exe", os.path.join(ROOT, "tools", "build-exe.py"))
exe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exe)

EXE = r"C:\Apps\Vantage\Vantage.exe"


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


class TestAsAnExe(unittest.TestCase):
    """The few places that ask vantage.FROZEN."""

    def test_folders(self):
        code = ("import sys; sys.frozen = True; sys.executable = r'C:\\Apps\\Vantage\\Vantage.exe'\n"
                "import vantage as v; from vantage import power, uiwin, settings\n"
                "print(v.ROOT, v.DATA, settings.PATH, power.SETUP, v.RES, uiwin.PAGE, v.ASSETS, sep='\\n')")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(out[:3], [r"C:\Apps\Vantage", r"C:\Apps\Vantage\data", r"C:\Apps\Vantage\data\settings.json"])
        self.assertIn(r'"C:\Apps\Vantage\tools\setup-vantage.ps1"', out[3])
        self.assertEqual(out[4:], [ROOT, os.path.join(ROOT, "vantage", "ui", "index.html"), os.path.join(ROOT, "assets")])

    def test_window_process(self):
        with mock.patch.object(uiproc, "FROZEN", True), mock.patch.object(uiproc.sys, "executable", EXE), \
                mock.patch.object(uiproc.subprocess, "Popen") as popen:
            uiproc.launch({}, ("--selftest",), log_path=None)
        self.assertEqual(popen.call_args[0][0], [EXE, "--ui", "--selftest"])

    def test_start_with_windows(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(startup, "FROZEN", True), \
                mock.patch.object(startup.sys, "executable", os.path.join(tmp, "Vantage.exe")):
            open(startup.sys.executable, "w").close()
            st = startup.enable(tmp)
            self.assertTrue(st["on"], st)
            target, args = startup._read(st["path"])
            self.assertEqual((os.path.basename(target).lower(), args), ("vantage.exe", "--tray"))
            with mock.patch.object(startup.sys, "executable", os.path.join(tmp, "other", "Vantage.exe")):
                self.assertTrue(startup.status(tmp)["other"], "another copy's shortcut is left alone")
            self.assertFalse(startup.disable(tmp)["on"])

    def test_cost(self):
        with mock.patch.object(cost, "EXE", EXE.lower()):
            self.assertEqual(cost.vantage_role([EXE]), "core")
            self.assertEqual(cost.vantage_role([EXE, "--tray"]), "core")
            self.assertEqual(cost.vantage_role([EXE, "--ui"]), "window")
            for args in ([EXE, "--cost", "60"], [EXE, "--selftest"], [r"C:\Other\Vantage.exe"], [], None):
                self.assertIsNone(cost.vantage_role(args), args)

    def test_never_a_game(self):
        self.assertFalse(games.is_game(r"C:\Games\Vantage\Vantage.exe", True, set(), set()))


class TestChecks(unittest.TestCase):
    def test_private_words(self):
        pattern = exe.private_pattern({"someone", r"C:\Work\App"})
        for data in (b"x\0Someone\0", "by someone.".encode("utf-16-le"), rb"in c:\work\app\src"):
            self.assertTrue(pattern.search(data), data)
        for data in (b"someones", b"awesomeone", b"nothing here"):
            self.assertFalse(pattern.search(data), data)
        words = exe.private_words()
        self.assertIn(ROOT, words)
        self.assertIn(os.path.expanduser("~").replace("\\", "/"), words)

    def test_looks_inside_zips(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("a.txt", "secret")
        self.assertIn(("lib.zip:a.txt", b"secret"), list(exe.contents("lib.zip", data.getvalue())))

    def test_unwanted_files(self):
        for name in ("HANDOFF.md", "data/settings.json", "docs/history.md", "x/ui.log", "tests/a.txt", "_internal/a.py", "b.pdb"):
            self.assertTrue(exe.UNWANTED.search(name), name)
        for name in ("Vantage.exe", "_internal/base_library.zip", "_internal/vantage/themes.txt", "tools/setup-vantage.ps1"):
            self.assertFalse(exe.UNWANTED.search(name), name)

    def test_zip_times(self):
        when = (2026, 1, 2, 3, 4, 6)
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "in", "sub"))
            for name in ("b.txt", "sub/a.txt"):
                with open(os.path.join(tmp, "in", *name.split("/")), "w") as f:
                    f.write(name)
            path = os.path.join(tmp, "t.zip")
            exe.write_zip(os.path.join(tmp, "in"), path, "V", when)
            with zipfile.ZipFile(path) as z:
                self.assertEqual([(e.filename, e.date_time) for e in z.infolist()], [("V/b.txt", when), ("V/sub/a.txt", when)])


@unittest.skipIf(QUICK, "--quick")
@unittest.skipUnless(os.path.isfile(exe.PYTHON), "no .venv-build (see tools\\build-exe.py)")
class TestPackage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="vantage-test-")
        cls.addClassCleanup(tmp.cleanup)
        cls.stamp = int(exe.git("log", "-1", "--format=%ct", "HEAD"))
        cls.folder = exe.make(tmp.name, VERSION, cls.stamp)
        cls.files = exe.files_in(cls.folder)
        cls.work = tmp.name

    def test_nothing_personal(self):
        wrong, looked = exe.check(self.folder, exe.private_words(self.work, sys.base_prefix))
        self.assertEqual(wrong, [])
        self.assertGreater(looked, len(self.files) + 100, "the packed parts were searched too")

    def test_the_search_sees_packed_code(self):
        """The check above means something only if it finds a word that is in there, compressed."""
        wrong, _ = exe.check(self.folder, {"Vantage-Sensors-Want"})
        self.assertTrue([w for w in wrong if w.startswith("Vantage.exe:") and "vantage.sensors " in w], wrong)
        with open(self.files["Vantage.exe"], "rb") as f:
            self.assertNotIn(b"Vantage-Sensors-Want", f.read())

    def test_what_a_user_needs(self):
        for name in ("Vantage.exe", "Vantage.exe.config", "READ ME FIRST.txt", "README.md", "LICENSE", "licenses/Python.txt",
                     "tools/setup-vantage.ps1", "tools/presentmon/PUT-PRESENTMON-HERE.txt"):
            self.assertIn(name, self.files)
        for name in ("setup-vantage.ps1", "sensor-reader.ps1", "fps-reader.ps1", "power-helper.ps1"):
            committed = subprocess.run(["git", "cat-file", "--filters", f"HEAD:tools/{name}"], cwd=ROOT, capture_output=True,
                                       check=True).stdout.replace(b"\r\n", b"\n")
            with open(self.files[f"tools/{name}"], "rb") as f:
                self.assertEqual(f.read().replace(b"\r\n", b"\n"), committed, name)

    def test_a_licence_text_for_everything_packed(self):
        for name in ["Python", "webview2-sdk", *exe.LIBRARIES]:
            with open(self.files[f"licenses/{name}.txt"], encoding="utf-8") as f:
                self.assertRegex(f.read(), r"(?i)copyright", name)

    def test_time_inside_the_exe(self):
        with open(self.files["Vantage.exe"], "rb") as f:
            head = f.read(4096)
        at = int.from_bytes(head[60:64], "little")
        self.assertEqual(int.from_bytes(head[at + 8:at + 12], "little"), self.stamp, "the commit's time, not the build's")

    def test_selftest_as_downloaded(self):
        """With Windows' "from the internet" mark on every file, which .NET refuses without Vantage.exe.config."""
        for path in self.files.values():
            with open(path + ":Zone.Identifier", "w") as f:
                f.write("[ZoneTransfer]\nZoneId=3\n")
        done = subprocess.run([self.files["Vantage.exe"], "--selftest"], capture_output=True, text=True, errors="replace", timeout=90)
        self.assertEqual(done.returncode, 0, done.stdout[-2000:])
        self.assertIn("package complete", done.stdout)
        self.assertIn("SELFTEST PASS", done.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "data")), "the self-test writes nothing there")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
