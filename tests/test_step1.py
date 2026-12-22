"""Step 1: skeleton. Settings, screens and page files, icon, single instance, link, tray, the core with a
fake window process, and the real window process opened and closed (it must leave no WebView2 behind).

    python tests\\test_step1.py            everything (about 15 s; shows a tray icon and the window briefly)
    python tests\\test_step1.py --quick    no real tray icon or window

Writes only to a temp folder, never to data\\.
"""
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantage import core, icon, instance, link, screens, settings  # noqa: E402

QUICK = "--quick" in sys.argv
UI = os.path.join(ROOT, "vantage", "ui")


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestSettings(TempDir):
    def test_missing_file_gives_defaults(self):
        self.assertEqual(settings.load(os.path.join(self.tmp, "none.json")), settings.DEFAULTS)

    def test_broken_file_gives_defaults_and_is_left_alone(self):
        path = os.path.join(self.tmp, "s.json")
        with open(path, "w") as f:
            f.write("{not json")
        self.assertEqual(settings.load(path), settings.DEFAULTS)
        with open(path) as f:
            self.assertEqual(f.read(), "{not json")

    def test_save_keeps_unknown_keys(self):
        path = os.path.join(self.tmp, "sub", "s.json")
        settings.save({"future_key": 5}, path)
        settings.save({"last_screen": "gaming"}, path)
        with open(path) as f:
            stored = json.load(f)
        self.assertEqual(stored["future_key"], 5)
        self.assertEqual(stored["last_screen"], "gaming")
        self.assertFalse(os.path.exists(path + ".tmp"))


class TestPage(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(UI, "index.html"), encoding="utf-8") as f:
            self.html = f.read()

    def test_sections_match_screens(self):
        found = re.findall(r'<section data-screen="([a-z]+)"', self.html)
        self.assertEqual(tuple(found), screens.SCREEN_IDS)
        for sid, title, _ in screens.SCREENS:
            self.assertIn(f'data-screen="{sid}" data-title="{title}"', self.html)

    def test_files_exist_and_no_network(self):
        refs = re.findall(r'(?:src|href)="([^"]+)"', self.html)
        self.assertTrue(refs)
        for ref in refs:
            self.assertTrue(os.path.isfile(os.path.join(UI, ref)), ref)
        for name in os.listdir(UI):
            with open(os.path.join(UI, name), encoding="utf-8") as f:
                text = f.read()
            self.assertNotRegex(text, r"https?://", f"{name} must not reach the network")
            self.assertNotIn("@import", text)

    def test_accent_and_numbers_only(self):
        with open(os.path.join(UI, "app.css"), encoding="utf-8") as f:
            css = f.read()
        self.assertIn("--accent: #8000ff;", css)
        self.assertIn('data-v="bare">Numbers only', self.html)
        bare = re.search(r"\.ov\.bare \{([^}]*)\}", css).group(1)
        self.assertIn("background: none", bare)
        self.assertIn("border: 0", bare)

    def test_valid_screen(self):
        self.assertEqual(screens.valid("history"), "history")
        self.assertEqual(screens.valid("../x"), screens.DEFAULT_SCREEN)
        self.assertEqual(screens.valid(None), screens.DEFAULT_SCREEN)


class TestIcon(TempDir):
    def test_icon_file(self):
        path = os.path.join(self.tmp, "v.ico")
        icon.write(path)
        with open(path, "rb") as f:
            head = f.read(6)
        self.assertEqual(head[:4], b"\x00\x00\x01\x00")
        self.assertEqual(int.from_bytes(head[4:6], "little"), len(icon.SIZES))
        import win32con
        import win32gui
        handle = win32gui.LoadImage(0, path, win32con.IMAGE_ICON, 16, 16, win32con.LR_LOADFROMFILE)
        self.assertTrue(handle)
        win32gui.DestroyIcon(handle)

    def test_committed_icon_is_current(self):
        path = os.path.join(self.tmp, "v.ico")
        icon.write(path)
        with open(path, "rb") as a, open(icon.ICON, "rb") as b:
            self.assertEqual(a.read(), b.read(), "assets\\vantage.ico differs: run  python -m vantage.icon")


class TestInstance(unittest.TestCase):
    def test_second_acquire_refused(self):
        name = f"VantageTest-{uuid.uuid4().hex}"
        first = instance.acquire(name)
        self.assertIsNotNone(first)
        self.assertIsNone(instance.acquire(name))
        import win32api
        win32api.CloseHandle(first)
        again = instance.acquire(name)
        self.assertIsNotNone(again)
        win32api.CloseHandle(again)

    def test_names_are_vantages_own(self):
        self.assertTrue(instance.MUTEX_NAME.startswith("Vantage-"))
        self.assertTrue(instance.TRAY_CLASS.startswith("VantageTray-"))


class TestLink(unittest.TestCase):
    def test_round_trip_and_errors(self):
        server = link.Server(lambda name, args: {"name": name, "args": list(args)} if name != "bad" else 1 / 0)
        server.start()
        try:
            client = link.ClientLink(server.env()[link.ENV])
            self.assertEqual(client.call("x", 1, "a"), {"name": "x", "args": [1, "a"]})
            with self.assertRaises(link.LinkError):
                client.call("bad")
            self.assertEqual(client.call("y")["name"], "y")  # still usable after an error
            client.close()
        finally:
            server.close()

    def test_wrong_key_refused(self):
        server = link.Server(lambda name, args: True).start()
        try:
            with self.assertRaises(link.LinkError):
                link.ClientLink(f"{server.port}:{'00' * 32}")
            good = link.ClientLink(server.env()[link.ENV])  # still accepts the right key after
            self.assertTrue(good.call("x"))
            good.close()
        finally:
            server.close()

    def test_bad_spec(self):
        for spec in ("", "nonsense", "1:zz"):
            with self.assertRaises(link.LinkError):
                link.ClientLink(spec)


class FakeUi:
    def __init__(self, env):
        self.env = env
        self.alive = True
        self.returncode = None
        self.forward = 0
        self.closed = 0

    def running(self):
        return self.alive

    def bring_forward(self):
        self.forward += 1
        return True

    def close(self, wait=5.0):
        self.closed += 1
        self.alive, self.returncode = False, 0


class FakeTray:
    def __init__(self, alive=True):
        self.actions = queue.Queue()
        self.alive = alive
        self.window_open = False
        self.sent = []
        self.stopped = False

    def notify(self, title, text, warning=False, place=None):
        self.sent.append((title, text, warning))
        return self.alive

    def stop(self):
        self.stopped = True


class TestCore(TempDir):
    def make(self, tray_alive=True, selftest=False):
        self.uis = []

        def make_ui(env):
            ui = FakeUi(env)
            self.uis.append(ui)
            return ui
        self.tray = FakeTray(tray_alive)
        self.path = os.path.join(self.tmp, "settings.json")
        return core.Core(tray=self.tray, make_ui=make_ui, settings_path=self.path, selftest=selftest)

    def test_open_toggle_and_place(self):
        c = self.make()
        c.open_window()
        self.assertEqual(len(self.uis), 1)
        self.assertIn(link.ENV, self.uis[0].env)
        self.assertTrue(self.tray.window_open)
        c.handle("hello", ())
        c.open_window("gaming")  # already open: forward, and the page is told to switch
        self.assertEqual(len(self.uis), 1)
        self.assertEqual(self.uis[0].forward, 1)
        self.assertEqual(c.handle("poll", ()), {"goto": "gaming"})
        self.assertEqual(c.handle("poll", ()), {"goto": None})
        c.close_window()
        self.assertIsNone(c.ui)
        self.assertFalse(self.tray.window_open)
        self.assertEqual(self.tray.sent, [])  # it said hello: no failure notice
        c.open_window("../../bad")
        self.assertEqual(self.uis[1].env[core.ENV_SCREEN], "overview")
        c.link.close()

    def test_set_screen_saved_except_selftest(self):
        c = self.make()
        self.assertEqual(c.handle("set_screen", ("history",)), "history")
        self.assertEqual(settings.load(self.path)["last_screen"], "history")
        self.assertEqual(c.handle("hello", ())["screen"], "history")
        c.link.close()
        t = self.make(selftest=True)
        os.remove(self.path)
        t.handle("set_screen", ("gaming",))
        self.assertFalse(os.path.exists(self.path))
        t.link.close()

    def test_window_that_never_said_hello(self):
        c = self.make()
        c.open_window()
        self.uis[0].alive, self.uis[0].returncode = False, 3
        self.assertTrue(c._check_ui())  # tray alive: keep running
        self.assertEqual(len(self.tray.sent), 1)
        self.assertTrue(self.tray.sent[0][2])
        c.link.close()

    def test_no_tray_closing_window_quits(self):
        c = self.make(tray_alive=False)
        c.open_window()
        c.handle("hello", ())
        self.uis[0].alive = False
        self.uis[0].returncode = 0
        self.assertFalse(c._check_ui())
        c.link.close()

    def test_run_loop(self):
        c = self.make()
        t = threading.Thread(target=c.run, kwargs={"show": False})
        t.start()
        time.sleep(0.3)
        self.assertEqual(self.uis, [])  # --tray: no window
        self.tray.actions.put(("toggle",))
        time.sleep(0.8)
        self.assertEqual(len(self.uis), 1)
        c.handle("hello", ())
        self.tray.actions.put(("toggle",))
        time.sleep(0.8)
        self.assertEqual(self.uis[0].closed, 1)
        self.assertIsNone(c.ui)
        self.assertTrue(c.handle("quit", ()))
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertTrue(self.tray.stopped)

    def test_notify_and_unknown(self):
        c = self.make()
        self.assertTrue(c.handle("notify", ("T", "x")))
        self.assertEqual(self.tray.sent[-1][:2], ("T", "x"))
        with self.assertRaises(ValueError):
            c.handle("nope", ())
        c.link.close()


@unittest.skipIf(QUICK, "--quick")
class TestRealTray(unittest.TestCase):
    def test_icon_menu_notify(self):
        from vantage.tray import Tray
        tray = Tray(class_name=f"VantageTrayTest-{uuid.uuid4().hex[:8]}")
        try:
            self.assertTrue(tray.start())
            menu, commands = tray.build_menu()
            self.assertIn(("open",), commands.values())
            self.assertIn(("quit",), commands.values())
            self.assertNotIn(("close",), commands.values())
            import win32gui
            win32gui.DestroyMenu(menu)
            tray.window_open = True
            menu, commands = tray.build_menu()
            self.assertIn(("close",), commands.values())
            win32gui.DestroyMenu(menu)
        finally:
            tray.stop()
        self.assertFalse(tray.alive)


@unittest.skipIf(QUICK, "--quick")
class TestRealWindow(TempDir):
    """The real window process: opens, calls back, closes on request, and leaves no WebView2 behind."""

    def test_open_close_frees_everything(self):
        import psutil
        log = os.path.join(self.tmp, "ui.log")
        c = core.Core(make_ui=lambda env: core.UiProcess(env, log_path=log).start(),
                      settings_path=os.path.join(self.tmp, "s.json"))
        c.link.start()
        try:
            c.open_window()
            pid = c.ui.pid
            end = time.time() + 30
            while time.time() < end and not (c.ui_hello and core.window_of(pid)):
                time.sleep(0.2)
            self.assertTrue(c.ui_hello, "the window process called back")
            self.assertTrue(core.window_of(pid), "its window is visible")
            time.sleep(1.5)  # the page loads and WebView2 starts its own processes
            kids = [p.pid for p in psutil.Process(pid).children(recursive=True)]
            self.assertTrue(kids, "WebView2 processes started")
            c.close_window()
            self.assertIsNone(c.ui)
            time.sleep(2)
            left = [k for k in kids if psutil.pid_exists(k)]
            self.assertEqual(left, [], "no WebView2 process left after the window closed")
            self.assertFalse(psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE)
        finally:
            c.close()
            with open(log, encoding="utf-8") as f:
                output = f.read()
            self.assertNotIn("Traceback", output, output)


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
