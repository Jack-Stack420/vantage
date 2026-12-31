"""Step 24: the window never freezes (0.21.1, Linux): nothing waits on a main thread, and the watchdog (linux/watchdog.py).

    python tests/test_step24.py [--quick]     (--quick leaves out the hidden Wayland desktop, about 15 s)

Up to 0.21.0 the window froze for good on Wayland whenever it was open and was asked to come forward (hotkey, tray menu, a click on a
notification, a second start). TestWayland does just that in a real GNOME nobody sees (hidden_wayland.py). The others use stand-ins
that answer late or never.
"""
import os
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import vantage  # noqa: E402
from vantage import core, readers, uiwin  # noqa: E402
if vantage.LINUX:
    import psutil  # noqa: E402
    from gi.repository import Gio, GLib  # noqa: E402
    import hidden_wayland  # noqa: E402
    from vantage.linux import shortcut, window  # noqa: E402

LINUX = unittest.skipUnless(vantage.LINUX, "Linux only")
QUICK = "--quick" in sys.argv


class SlowCore:
    """A connection to a core that takes its time over the token."""
    SECONDS = 1.5

    def call(self, name, *args):
        if name == "token":
            time.sleep(self.SECONDS)
            return "tok"


class Native:
    """In the GTK window's place: writes down when it is asked for what, and at which of GLib's priorities."""

    def __init__(self):
        self.asked = []

    def __getattr__(self, name):
        return lambda *a: self.asked.append((name, GLib.main_current_source().get_priority(), time.monotonic(), threading.get_ident()))


@LINUX
class TestTheWindowsThread(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.native, cls.beats = Native(), []
        window.listen(types.SimpleNamespace(native=cls.native), SlowCore())
        loop = GLib.MainLoop()
        GLib.timeout_add(20, lambda: cls.beats.append(time.monotonic()) or True)
        GLib.timeout_add(200, lambda: os.kill(os.getpid(), signal.SIGUSR2))
        GLib.timeout_add(int(SlowCore.SECONDS * 1000) + 600, lambda: os.kill(os.getpid(), signal.SIGTERM))
        GLib.timeout_add(int(SlowCore.SECONDS * 1000) + 900, loop.quit)
        loop.run()

    def test_everything_is_done(self):
        self.assertEqual([a[0] for a in self.native.asked], ["set_startup_id", "deiconify", "present", "close"])

    def test_gtk_is_never_asked_ahead_of_its_own_turn(self):
        """At a higher priority than GDK's own source, present() waits for itself on Wayland: the freeze."""
        for name, priority, _, thread in self.native.asked:
            self.assertGreaterEqual(priority, GLib.PRIORITY_DEFAULT, name)
            self.assertEqual(thread, threading.get_ident())

    def test_a_slow_core_holds_nothing_up(self):
        self.assertLess(max(b - a for a, b in zip(self.beats, self.beats[1:])), 0.5)


@LINUX
class TestSlowDesktop(unittest.TestCase):
    def test_a_silent_notification_service_leaves_the_page_its_readings(self):
        class Conn:
            def __init__(self):
                self.lock = threading.Lock()

            def call(self, name, *args):
                with self.lock:  # one request at a time, as link.ClientLink
                    if name in ("notify", "set_shortcut", "set_setting"):
                        time.sleep(1)
                    return {}

            def close(self):
                pass
        api = uiwin.Api(Conn(), own_link=Conn)
        for ask in (api.test_notification, lambda: api.set_shortcut(True), lambda: api.set_setting("theme", "purple")):
            thread = threading.Thread(target=ask)
            thread.start()
            time.sleep(0.1)
            t = time.monotonic()
            api.live(None)
            self.assertLess(time.monotonic() - t, 0.5)
            thread.join()

    def test_gnome_settings_that_never_answer(self):
        done = threading.Event()
        self.addCleanup(done.set)
        s = shortcut.Shortcut(Gio.memory_settings_backend_new(), "GNOME")
        with mock.patch.object(shortcut, "LIMIT", 0.3, create=True), mock.patch.object(Gio.Settings, "sync", lambda *_: done.wait(3)):
            t = time.monotonic()
            self.assertIn("answer", s.set("Ctrl+Alt+V") or "")
            self.assertIn("answer", s.status()["why"])
            self.assertLess(time.monotonic() - t, 1.5)
        done.set()
        time.sleep(0.2)
        self.assertTrue(s.status()["on"], "and it goes on as soon as they do")

    def test_the_message_about_a_failed_window_doesnt_hold_up_the_core(self):
        tray = mock.Mock(alive=True, actions=queue.SimpleQueue(), notify=lambda *a, **k: time.sleep(1))
        with tempfile.TemporaryDirectory() as tmp:
            c = core.Core(tray=tray, settings_path=os.path.join(tmp, "settings.json"))
            t = time.monotonic()
            c._failed(1)
            self.assertLess(time.monotonic() - t, 0.5)


class TestSlowReadings(unittest.TestCase):
    """Not what froze 0.21.0 (this passed there too), and it has to stay that way."""

    def test_sensors_drives_and_history_that_hang(self):
        for slow in ("sensors", "graphics", "drives", "history"):
            with self.subTest(slow=slow), tempfile.TemporaryDirectory() as tmp:
                hang, beats = threading.Event(), []

                def part(name, **more):
                    wait = (lambda *_: hang.wait(20)) if name == slow else (lambda *_: None)
                    return mock.Mock(step=wait, poll=wait, add=wait, data=lambda: {"latest": None, "detail": {}, "error": "", "all": []}, **more)
                r = readers.Readers(gpu=part("graphics"), windows=part("drives", facts={}), recorder=part("history"),
                                    switch=part("sensors", status=lambda: ("on", "")))
                actions = queue.SimpleQueue()
                c = core.Core(make_ui=lambda env: mock.Mock(running=lambda: True, returncode=0), readers=r,
                              settings_path=os.path.join(tmp, "s.json"), actions=actions)
                sync = c._sync_mini
                c._sync_mini = lambda *a: (beats.append(time.monotonic()), sync(*a))
                main = threading.Thread(target=c.run)
                main.start()
                for _ in range(3):
                    time.sleep(0.3)
                    t = time.monotonic()
                    c.handle("live", (None,))
                    self.assertLess(time.monotonic() - t, 0.3)
                self.assertLess(max(b - a for a, b in zip(beats, beats[1:])), 1)
                hang.set()
                actions.put(("quit",))
                main.join(10)
                self.assertFalse(main.is_alive())


class TestClosing(unittest.TestCase):
    def test_a_window_the_system_doesnt_let_go_of(self):
        proc = mock.Mock(poll=lambda: None, pid=0)
        proc.wait.side_effect = subprocess.TimeoutExpired("x", 1)
        with mock.patch.object(core, "window_of", lambda pid: 0):
            core.UiProcess(proc=proc).close(wait=0)  # raised up to 0.21.0, which ended the core
        proc.kill.assert_called_once()

    @LINUX
    def test_a_stuck_window_says_where_before_it_is_ended(self):
        code = ("import signal, sys, time; sys.path.insert(0, %r)\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nfrom vantage.linux import window\nfrom gi.repository import GLib\nwindow.watch()\n"
                "def stuck_right_here():\n    print('stuck', flush=True)\n    time.sleep(60)\n"
                "GLib.timeout_add(1, stuck_right_here)\nGLib.MainLoop().run()") % ROOT
        ui = core.UiProcess(proc=subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True))
        self.assertEqual(ui.proc.stdout.readline(), "stuck\n")
        ui.close(wait=0.2)
        self.assertFalse(ui.running())
        said = ui.read_output()
        self.assertIn("did not close when asked", said)
        self.assertIn("stuck_right_here", said)


@LINUX
class TestThemes(unittest.TestCase):
    """Every theme picked made the open window bigger, for good (up to 0.21.0)."""

    def test_the_title_bar_doesnt_fade(self):
        for theme in ("purple", "daylight"):
            rules = [r for r in window.title_css(theme).splitlines() if r]
            self.assertTrue(rules and all("transition: none" in r for r in rules), rules)

    def test_gtk_loads_its_theme_again_only_for_light_or_dark(self):
        sets, now = [], {"dark": False}

        def put(_, dark):
            sets.append(dark)
            now["dark"] = dark
        wish = types.SimpleNamespace(get_property=lambda _: now["dark"], set_property=put)
        gtk = types.SimpleNamespace(CssProvider=mock.Mock, StyleContext=mock.Mock(), STYLE_PROVIDER_PRIORITY_USER=800,
                                    Settings=types.SimpleNamespace(get_default=lambda: wish))
        fake = types.SimpleNamespace(Gtk=gtk, Gdk=mock.Mock(), GLib=types.SimpleNamespace(idle_add=lambda f, *a: f(*a)))
        with mock.patch.dict(sys.modules, {"gi.repository": fake}), mock.patch.object(window, "_provider", None):
            for theme in ("purple", "arena", "venom", "daylight", "daylight", "purple"):
                window.style(None, theme)
        self.assertEqual(sets, [True, False, True])


@LINUX
class TestWatchdog(unittest.TestCase):
    def setUp(self):
        from vantage.linux import watchdog
        self.module, self.said = watchdog, []
        self.dog = watchdog.Watchdog("window", self.said.append, limit=0.4).start()
        self.addCleanup(self.dog.stop)

    def beat_for(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.dog.beat()
            time.sleep(0.02)

    def test_says_where_it_is_stuck_once_and_when_it_is_over(self):
        def somewhere_slow():
            time.sleep(1.2)
        self.beat_for(0.8)
        self.assertEqual(self.said, [])
        somewhere_slow()
        self.beat_for(0.4)
        self.assertEqual(len(self.said), 2, self.said)
        first = self.said[0].splitlines()
        self.assertIn("the window has not answered for 0.4 s", first[0])
        self.assertIn("MainThread", first[1])
        self.assertIn("test_step24.py", first[2])
        self.assertIn("somewhere_slow", first[2])
        self.assertIn("answers again after 1 s", self.said[1])

    def test_waking_up_isnt_a_stall(self):
        """After a sleep the clock may have gone on while every program was stopped: 73 s once, with nothing wrong."""
        self.beat_for(0.3)
        with mock.patch.object(self.module, "slept", return_value=self.module.slept() + 9000):
            self.dog.last -= 73
            time.sleep(0.25)
            self.beat_for(0.3)
            self.assertEqual(self.said, [])
            time.sleep(1)  # stuck after it woke up: still written down
        self.assertIn("has not answered", "".join(self.said))

    def test_nothing_personal(self):
        text = self.module.stacks()
        for word in (os.path.expanduser("~"), os.path.basename(os.path.expanduser("~")) + "/", ROOT):
            self.assertNotIn(word, text)
        home = os.path.expanduser("~")
        self.assertEqual(self.module.place(os.path.join(ROOT, "vantage", "link.py")), os.path.join("vantage", "link.py"))
        self.assertEqual(self.module.place(home + "/x/lib/python3.12/site-packages/webview/window.py"), "webview/window.py")
        self.assertEqual(self.module.place(home + "/secret/thing.py"), "thing.py")

    def test_the_real_limit(self):
        self.assertEqual(self.module.LIMIT, 5.0)

    def test_the_cores_loop_beats(self):
        beats = []
        with tempfile.TemporaryDirectory() as tmp:
            actions = queue.SimpleQueue()
            c = core.Core(make_ui=lambda env: mock.Mock(running=lambda: True, returncode=0), settings_path=os.path.join(tmp, "s.json"),
                          actions=actions, beat=lambda: beats.append(1))
            threading.Timer(1.3, actions.put, [("quit",)]).start()
            c.run()
        self.assertGreaterEqual(len(beats), 3)


@LINUX
@unittest.skipIf(QUICK, "--quick")
class TestWayland(unittest.TestCase):
    def test_coming_forward_doesnt_freeze_the_window(self):
        why = hidden_wayland.missing()
        if why:
            self.skipTest(why)
        run = [sys.executable, os.path.join(ROOT, "vantage.py")]
        with hidden_wayland.Hidden() as h:
            vantage_ = subprocess.Popen(run, env=h.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            h._until(lambda: any((w[1] or "").startswith("Vantage") for w in h.windows()))
            time.sleep(2)
            ui = next(c for c in psutil.Process(vantage_.pid).children() if "--ui" in c.cmdline())
            for _ in range(5):
                self.assertEqual(subprocess.run(run, env=h.env, timeout=20).returncode, 0)  # a second start: "show yourself"
                time.sleep(0.4)
            self.assertTrue(ui.is_running())
            t = time.monotonic()
            ui.send_signal(signal.SIGTERM)  # a window whose thread answers closes at once
            gone, _ = psutil.wait_procs([ui], timeout=4)
            self.assertTrue(gone, "the window froze when it was asked to come forward")
            self.assertLess(time.monotonic() - t, 3)
            vantage_.send_signal(signal.SIGTERM)
            self.assertEqual(vantage_.wait(10), 0)
            with open(os.path.join(h.env["XDG_STATE_HOME"], "vantage", "ui.log"), encoding="utf-8") as f:
                self.assertNotIn("not answered", f.read())


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
