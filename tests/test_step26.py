"""Step 26: the Linux download (tools/build-deb.py): what is in it, that it runs from a new folder with the system's Python and nothing
of the project's, that an update and a removal leave settings and history alone, and how the desktop knows it.

    python tests/test_step26.py [--quick]      --quick leaves out the hidden GNOME (about 10 s)

Nothing is installed and no password is asked for: the package is only unpacked, and its remove script runs with its paths pointed at the
unpacked copy. Windows open on DISPLAY, which must be the hidden screen."""
import hashlib
import importlib.util
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import psutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.dirname(os.path.abspath(__file__))]
import vantage  # noqa: E402

if not vantage.LINUX:
    print("Linux only: nothing to test here")
    sys.exit(0)
from gi.repository import Gio  # noqa: E402

import fake_desktop  # noqa: E402
import hidden_wayland  # noqa: E402
from vantage.linux import app, launcher, package, shortcut  # noqa: E402

QUICK = "--quick" in sys.argv
spec = importlib.util.spec_from_file_location("build_deb", os.path.join(ROOT, "tools", "build-deb.py"))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
FIRST, SECOND = 1750000000, 1750003600  # made-up times of two builds
MARK = "VANTAGE_TEST25"


def setUpModule():
    global work, debs, roots
    if os.environ.get("DISPLAY", "") in ("", ":0", ":1"):
        sys.exit("DISPLAY must be the hidden screen")
    work = tempfile.mkdtemp(prefix="vt25-")
    debs, roots = {}, {}

    def one(name, stamp):
        folder = os.path.join(work, name)
        deb, _, _ = build.make(folder, stamp, True)
        debs[name], roots[name] = os.path.join(folder, "v.deb"), os.path.join(folder, "root")
        build.exe.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", deb, debs[name]], env={**os.environ, "SOURCE_DATE_EPOCH": str(stamp)})
        build.exe.run(["dpkg-deb", "-x", debs[name], roots[name]])
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(one, ("one", "again", "two"), (FIRST, FIRST, SECOND)))


def tearDownModule():
    for p in psutil.process_iter():  # only what this test started: it carries this run's own mark
        try:
            if p.environ().get(MARK) == work:
                p.kill()
        except (psutil.Error, OSError):
            pass
    shutil.rmtree(work, ignore_errors=True)


def wait(what, seconds=20.0):
    end = time.time() + seconds
    while time.time() < end:
        got = what()
        if got:
            return got
        time.sleep(0.1)
    raise AssertionError("waited in vain")


class TestContents(unittest.TestCase):
    def test_only_what_belongs(self):
        names = set(build.exe.files_in(roots["one"]))
        for wanted in ("usr/bin/vantage", "usr/lib/vantage/vantage.py", "usr/lib/vantage/vantage/ui/index.html", "usr/lib/vantage/vantage/themes.txt",
                       "usr/lib/vantage/vantage/linux/play.sh", "usr/lib/vantage/webview/platforms/gtk.py", "usr/lib/vantage/webview/js/lib/polyfill.js",
                       "usr/lib/vantage/bottle.py", "usr/share/applications/vantage.desktop", "usr/share/icons/hicolor/256x256/apps/vantage.png",
                       "usr/share/doc/vantage/copyright", "usr/share/doc/vantage/licenses/pywebview.txt"):
            self.assertIn(wanted, names)
        wrong = [n for n in names if re.search(r"(?i)handoff|claude|history\.md|tests?/|\.(dll|jar|ps1|bat|pyc|log|db)$|/data/|android|winforms", n)]
        self.assertEqual(wrong, [])
        fonts = [n for n in names if n.endswith(".ttf")]
        self.assertEqual(len(fonts), len([n for n in os.listdir(os.path.join(ROOT, "vantage", "fonts")) if n.endswith(".ttf")]))
        self.assertTrue([n for n in names if "/OFL-" in n])
        self.assertTrue(os.access(os.path.join(roots["one"], "usr/lib/vantage/vantage/linux/play.sh"), os.X_OK))

    def test_the_same_commit_gives_the_same_file(self):
        digests = {name: hashlib.sha256(build.read(path)).hexdigest() for name, path in debs.items()}
        self.assertEqual(digests["one"], digests["again"])

    def test_a_later_build_is_an_update(self):
        one, two = (build.exe.run(["dpkg-deb", "-f", debs[n], "Version"]).strip() for n in ("one", "two"))
        self.assertTrue(one.startswith(vantage.VERSION + "-"))
        self.assertEqual(subprocess.run(["dpkg", "--compare-versions", one, "lt", two]).returncode, 0)

    def test_what_it_needs_is_in_ubuntu(self):
        needs = build.exe.run(["dpkg-deb", "-f", debs["one"], "Depends"])
        for part in needs.replace("\n", " ").split(","):
            names = [re.sub(r"\(.*?\)", "", n).strip() for n in part.split("|")]
            self.assertTrue(any(subprocess.run(["apt-cache", "show", n], capture_output=True).returncode == 0 for n in names), names)

    def test_nothing_personal(self):
        words = build.exe.private_words(work) - {tempfile.gettempdir()}
        self.assertEqual(build.check(roots["one"], words), [])
        with open(os.path.join(roots["again"], "usr/bin/vantage"), "a") as f:
            f.write(os.path.expanduser("~"))
        self.assertEqual(len(build.check(roots["again"], words)), 1, "the search finds it")

    def test_menu_entry(self):
        path = os.path.join(roots["one"], "usr/share/applications/vantage.desktop")
        if shutil.which("desktop-file-validate"):
            done = subprocess.run(["desktop-file-validate", path], capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertIn(b"vantage --uninstall", build.read(path))


class TestRun(unittest.TestCase):
    """The unpacked package, as a new user's: own folders, a made-up desktop."""

    def setUp(self):
        self.home = tempfile.mkdtemp(dir=work)
        self.place = os.path.join(self.home, "opt")
        shutil.copytree(roots["one"], self.place)
        self.desk = fake_desktop.Desktop().__enter__()
        self.desk.tray()
        self.desk.notes()
        self.env = dict(build.own_place(os.path.join(self.home, "u")), DBUS_SESSION_BUS_ADDRESS=self.desk.address, **{MARK: work})
        self.command = os.path.join(self.place, "usr/bin/vantage")

    def tearDown(self):
        self.desk.__exit__()

    def start(self, *words):
        return subprocess.Popen([self.command, *words], env=self.env, cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def family(self, proc):
        me = psutil.Process(proc.pid)
        return [me, *me.children(recursive=True)]

    def window(self, proc):
        return wait(lambda: next((p for p in self.family(proc) if "--ui" in p.cmdline()), None))

    def test_a_life(self):
        settings, history = (os.path.join(self.home, "u", *p) for p in (("config", "vantage", "settings.json"), ("data", "vantage", "history.db")))
        os.makedirs(os.path.dirname(settings))
        with open(settings, "w") as f:
            f.write('{"theme": "daylight"}')
        first = self.start()
        ui = self.window(first)
        wait(lambda: any("WebKitWebProcess" in p.name() for p in ui.children(recursive=True)))
        time.sleep(2)
        if shutil.which("xwininfo"):
            tree = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True).stdout
            self.assertIn('("vantage" "Vantage")', tree, "how X11 desktops find the icon")
        for p in self.family(first):  # nothing of the project's, nor of its Python
            if p.name().startswith("python"):
                self.assertEqual(p.cmdline()[:3], ["/usr/bin/python3", "-sE", os.path.join(self.place, "usr/lib/vantage/vantage.py")])
            used = "\n".join([*p.cmdline(), p.cwd(), *(m.path for m in p.memory_maps()), *(f.path for f in p.open_files())])
            self.assertNotIn(ROOT, used)
            self.assertNotIn(".venv", used)
        self.assertEqual(self.start().wait(20), 0)  # a second start shows the open one
        self.assertEqual(self.start("--toggle").wait(20), 0)
        self.assertIsNone(first.poll())
        first.send_signal(signal.SIGTERM)
        self.assertEqual(first.wait(15), 0)
        self.assertTrue(os.path.isfile(history))
        with sqlite3.connect(history) as db:
            tables = sorted(r[0] for r in db.execute("select name from sqlite_master where type='table'"))
            db.execute("create table a_mark (x)")
        self.assertTrue(tables)
        shutil.rmtree(self.place)  # an update: other files in the same place
        shutil.copytree(roots["two"], self.place)
        second = self.start("--tray")
        wait(lambda: self.desk.items)
        time.sleep(1)
        second.send_signal(signal.SIGTERM)
        self.assertEqual(second.wait(15), 0)
        with sqlite3.connect(history) as db:
            self.assertEqual(db.execute("select count(*) from sqlite_master where name='a_mark'").fetchone()[0], 1, "the same history goes on")
        with open(settings) as f:
            self.assertIn("daylight", f.read())

    def script(self, name):
        """The package's own script with its paths pointed at the unpacked copy, and no user of this computer in reach."""
        text = {"prerm": build.PRERM}[name]
        lib, bin_ = os.path.join(self.place, "usr/lib/vantage"), os.path.join(self.place, "usr/bin/vantage")
        text = text.replace("/usr/lib/vantage", lib).replace("/usr/bin/vantage", bin_).replace("/run/user/", self.home + "/nobody/")
        path = os.path.join(self.home, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_the_remove_script_closes_it(self):
        for word in ("upgrade", "remove"):
            running = self.start("--tray")
            wait(lambda: self.desk.items)
            self.desk.items.clear()
            os.makedirs(os.path.join(self.place, "usr/lib/vantage/vantage/__pycache__"), exist_ok=True)
            self.assertEqual(subprocess.run(["sh", "-e", self.script("prerm"), word]).returncode, 0)
            self.assertEqual(running.wait(1), 0, "quit in order")
            self.assertFalse(os.path.exists(os.path.join(self.place, "usr/lib/vantage/vantage/__pycache__")))
            self.assertTrue(os.path.isdir(os.path.join(self.home, "u", "data", "vantage")))

    def test_it_only_means_the_installed_one(self):
        pattern = re.search(r"running='(.*)'", build.PRERM)[1]
        for line, hit in (("/usr/bin/python3 -sE /usr/lib/vantage/vantage.py", True), ("/usr/bin/python3 -sE /usr/lib/vantage/vantage.py --tray", True),
                          ("/usr/bin/python3 -sE /usr/lib/vantage/vantage.py --uninstall", False),
                          ("/usr/bin/python3 -sE /usr/lib/vantage/vantage.py --ui", False), ("/x/.venv/bin/python /x/vantage.py", False)):
            self.assertEqual(bool(re.search(pattern, line)), hit, line)
        for text in (build.PRERM, build.POSTINST):
            self.assertEqual(subprocess.run(["sh", "-n"], input=text, text=True).returncode, 0)
            for theirs in (".config", ".local", ".cache"):
                self.assertNotIn(theirs, text)

    def test_an_older_copy_is_named(self):
        """0.22.0 named its lock after its folder: both would write the same history."""
        import fcntl
        path = os.path.join(self.env["XDG_RUNTIME_DIR"], f"vantage-{os.getuid()}-0123abcd.lock")
        with open(path, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.start().wait(20), 1)
            wait(lambda: self.desk.shown)
            self.assertIn("older Vantage", self.desk.shown[0][1])
        with mock.patch.dict(os.environ, self.env):
            self.assertFalse(app.older_running(), "one that ended is no matter")


class TestInstalled(unittest.TestCase):
    def test_which_folder_is_the_package(self):
        self.assertEqual(launcher(os.path.join(roots["one"], "usr/lib/vantage")), os.path.join(roots["one"], "usr/bin/vantage"))
        self.assertIsNone(launcher(ROOT))
        self.assertIsNone(vantage.LAUNCHER)

    def test_hotkeys_move_to_it_and_go_with_it(self):
        backend = Gio.memory_settings_backend_new()
        old = shortcut.Shortcut(backend, "ubuntu:GNOME")
        other = shortcut.FOLDER + "other/"
        self.assertIsNone(old.set("Ctrl+Alt+V"))
        self.assertIsNone(old.set("Ctrl+Alt+M", "mini"))
        main = old._settings(shortcut.KEYS)
        main.set_strv("custom-keybindings", main.get_strv("custom-keybindings") + [other])
        old._entry(other).set_string("command", "/usr/bin/vantage-like --toggle")
        old.forget()
        with mock.patch.object(shortcut, "LAUNCHER", "/usr/bin/vantage"):
            plain = shortcut.Shortcut(backend, "ubuntu:GNOME", adopt=False)
            self.assertFalse(plain.status()["on"])
            plain.forget()  # another copy's: not this one's to take out
            new = shortcut.Shortcut(backend, "ubuntu:GNOME", adopt=True)
            # old.forget() took the first ones out, so set them again as the other copy would
        self.assertIsNone(old.set("Ctrl+Alt+V"))
        self.assertIsNone(old.set("Ctrl+Alt+M", "mini"))
        with mock.patch.object(shortcut, "LAUNCHER", "/usr/bin/vantage"):
            plain.forget()
            self.assertEqual(len(main.get_strv("custom-keybindings")), 3)
            got = new.status()
            self.assertEqual({k: v["text"] for k, v in got["keys"].items()}, {"window": "Ctrl+Alt+V", "overlay": "", "mini": "Ctrl+Alt+M"})
            self.assertEqual(new._entry(shortcut.PATHS["mini"]).get_string("command"), "/usr/bin/vantage --toggle mini")
            new.forget()
        self.assertEqual(main.get_strv("custom-keybindings"), [other])
        self.assertEqual(new._entry(other).get_string("command"), "/usr/bin/vantage-like --toggle")

    def test_uninstall_asks_first(self):
        asked = []

        def ask(answer):
            return lambda *texts: asked.append(texts[0]) or answer
        with mock.patch.object(package, "LAUNCHER", "/usr/bin/vantage"), mock.patch("vantage.linux.window.problem", return_value=None):
            self.assertEqual(package.uninstall(ask(False), ("false",)), 0)
            self.assertEqual(asked, ["Uninstall Vantage?"])
            self.assertEqual(package.uninstall(ask(True), ("sh", "-c", "exit 126")), 0)
            self.assertEqual(asked[1:], ["Uninstall Vantage?"], "the password window was closed: nothing more to say")
            self.assertEqual(package.uninstall(ask(True), ("sh", "-c", "echo busy >&2; exit 100")), 1)
            self.assertEqual(asked[-1], "Vantage wasn't removed")
            self.assertEqual(package.uninstall(ask(True), ("true",)), 0)
            self.assertEqual(asked[-1], "Vantage is removed")
        with mock.patch("builtins.print"):
            self.assertEqual(package.uninstall(ask(True), ("false",)), 1, "a copy in a folder has nothing to uninstall")


@unittest.skipIf(QUICK, "--quick")
class TestDesktop(unittest.TestCase):
    def test_gnome_knows_the_window(self):
        why = hidden_wayland.missing()
        if why:
            self.skipTest(why)
        share = os.path.join(roots["one"], "usr/share")
        folders = {"XDG_DATA_DIRS": share + ":" + os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share"),
                   "PATH": os.path.join(roots["one"], "usr/bin") + ":/usr/bin:/bin"}
        with mock.patch.dict(os.environ, folders), hidden_wayland.Hidden() as h:
            running = subprocess.Popen(["vantage"], env=dict(h.env, **{MARK: work}), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            h._until(lambda: any((w[1] or "").startswith("Vantage") for w in h.windows()))
            time.sleep(1)
            entry = "imports.gi.Shell.AppSystem.get_default().lookup_app('vantage.desktop')"
            self.assertEqual(h.eval(f"{entry}.get_name()"), "Vantage")
            self.assertEqual(h.eval(f"{entry}.get_windows().length"), 1, "the dock shows the window under the menu entry's icon")
            self.assertEqual(h.eval(f"{entry}.get_app_info().list_actions()"), ["uninstall"])
            self.assertTrue(h.eval("new imports.gi.St.IconTheme().has_icon('vantage')"))
            if os.environ.get("PICTURE"):
                h.picture(os.environ["PICTURE"])
            running.send_signal(signal.SIGTERM)
            self.assertEqual(running.wait(15), 0)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
