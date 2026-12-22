"""Step 16 (0.16.2): the same Vantage, started sooner and doing less each second.

    python tests\\test_step16.py            everything (about 1 s; reads the network counters, changes nothing)
    python tests\\test_step16.py --quick    without the parts that ask Windows
"""
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from vantage import core, link, uiproc, uiwin, winperf  # noqa: E402

QUICK = "--quick" in sys.argv


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class FakeUi:
    def __init__(self):
        self.alive, self.returncode, self.pid, self.forward = True, None, 0, 0

    def running(self):
        return self.alive

    def bring_forward(self):
        self.forward += 1

    def close(self, wait=5.0):
        self.alive, self.returncode = False, 0


class FakeTray:
    alive = True

    def __init__(self):
        self.actions, self.sent, self.window_open = queue.Queue(), [], False

    def notify(self, *a, **k):
        self.sent.append(a)
        return True

    def stop(self):
        pass


class TestFirstWindow(unittest.TestCase):
    """vantage.py starts the window process before the core exists; the core takes it over in run()."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.made = []
        self.tray = FakeTray()

    def core(self, **kw):
        def make_ui(env):
            self.made.append(FakeUi())
            return self.made[-1]
        return core.Core(tray=self.tray, make_ui=make_ui, settings_path=os.path.join(self.dir.name, "s.json"), **kw)

    def test_taken_over_and_its_hello_kept(self):
        server, ui, got = link.Server(None), FakeUi(), {}

        def window():  # connects before there is a core, as the real one may
            conn = link.ClientLink(server.env()[link.ENV])
            got["hello"] = conn.call("hello")
            conn.close()
        w = threading.Thread(target=window, daemon=True)
        w.start()
        time.sleep(0.2)
        self.assertNotIn("hello", got, "it waits for the core")
        c = self.core(server=server, first_ui=ui)
        t = threading.Thread(target=c.run, daemon=True)
        t.start()
        w.join(5)
        time.sleep(0.7)  # past one round of the main loop
        self.assertEqual(got["hello"]["name"], "Vantage")
        self.assertTrue(c.ui_hello, "not taken for a window that never answered")
        self.assertIs(c.ui, ui)
        self.assertTrue(self.tray.window_open)
        self.assertEqual((self.made, ui.forward, self.tray.sent), ([], 0, []), "no second window, no notice")
        self.tray.actions.put(("close",))
        time.sleep(0.7)
        self.assertIsNone(c.ui)
        self.tray.actions.put(("open",))
        time.sleep(0.7)
        self.assertEqual(len(self.made), 1, "later windows are opened as before")
        c.handle("hello", ())
        self.tray.actions.put(("quit",))
        t.join(5)
        self.assertFalse(t.is_alive())

    def test_one_that_died_is_reported(self):
        ui = FakeUi()
        ui.alive, ui.returncode = False, 3
        c = self.core(server=link.Server(None), first_ui=ui)
        t = threading.Thread(target=c.run, daemon=True)
        t.start()
        time.sleep(0.8)
        self.assertEqual(len(self.tray.sent), 1, "the same notice as for any window that could not open")
        self.tray.actions.put(("quit",))
        t.join(5)

    def test_only_when_a_window_is_wanted(self):
        src = read("vantage.py")
        self.assertLess(src.index("instance.claim()"), src.index("uiproc.launch("), "never for a second Vantage")
        self.assertLess(src.index('if "--tray" not in argv:'), src.index("uiproc.launch("))
        self.assertLess(src.index("uiproc.launch("), src.index("from vantage.core import Core"), "before the core's modules are read")

    def test_the_process_is_started_the_same_way(self):
        with mock.patch.object(uiproc.subprocess, "Popen") as popen:
            core.UiProcess({"A": "1"}, log_path=os.path.join(self.dir.name, "ui.log")).start()
        cmd, kw = popen.call_args[0][0], popen.call_args[1]
        self.assertEqual(cmd[1:], [os.path.join(ROOT, "vantage.py"), "--ui"])
        self.assertEqual((kw["env"], kw["cwd"]), ({"A": "1"}, ROOT))

    @unittest.skipIf(QUICK, "--quick")
    def test_starting_it_reads_few_modules(self):
        code = "import sys; from vantage import uiproc, link; print([m for m in ('vantage.core', 'vantage.store', 'sqlite3', 'psutil') if m in sys.modules])"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True).stdout.strip(), "[]")


class TestNetCounter(unittest.TestCase):
    def test_missing_adapter_is_looked_for_again(self):
        src = winperf.WindowsSource.__new__(winperf.WindowsSource)
        src._net_name = src._net_luid = None
        with mock.patch.object(winperf, "_adapter_luid", return_value=None) as look:
            self.assertIsNone(src.net_counter("Gone"))
            self.assertIsNone(src.net_counter("Gone"))
        self.assertEqual(look.call_count, 2)

    @unittest.skipIf(QUICK, "--quick")
    def test_same_numbers_as_psutil(self):
        import psutil
        src = winperf.WindowsSource.__new__(winperf.WindowsSource)
        src._net_name = src._net_luid = None
        names = list(psutil.net_io_counters(pernic=True))
        self.assertTrue(names)
        for name in names:
            before = psutil.net_io_counters(pernic=True)[name]
            got = src.net_counter(name)
            after = psutil.net_io_counters(pernic=True)[name]
            self.assertTrue(before.bytes_recv <= got[0] <= after.bytes_recv, "received")
            self.assertTrue(before.bytes_sent <= got[1] <= after.bytes_sent, "sent")


class TestPage(unittest.TestCase):
    def setUp(self):
        self.js, self.graph = read("vantage", "ui", "app.js"), read("vantage", "ui", "graph.js")

    def fn(self, name):
        body = self.js[self.js.index(f"function {name}("):]
        return body[:body.index("\n}\n")]

    def test_one_call_a_second_brings_the_screen_to_go_to(self):
        class Link:
            def call(self, name, *args):
                return {"live": {"readings": None, "recent": None}, "poll": {"goto": "settings"}}[name]
        self.assertEqual(uiwin.Api(Link()).live(None), {"readings": None, "recent": None, "goto": "settings"})

        class Gone:
            def call(self, name, *args):
                raise link.LinkError("gone")
        self.assertIsNone(uiwin.Api(Gone()).live(None))
        self.assertNotIn("api.poll(", self.js)
        self.assertIn("if (r.goto) show(r.goto, false);", self.fn("tick"))

    def test_overview_is_drawn_when_it_comes_up(self):
        self.assertIn('if (!snap || current !== "overview") return;', self.fn("renderOverview"))
        self.assertIn('if (current === "overview" && LIVE.snap) renderOverview();', self.fn("show"))

    def test_looks_twice_a_second_only_while_the_sensors_start(self):
        self.assertEqual(self.js.count("setTimeout(tick, 300)"), 1)
        self.assertIn('if (LIVE.snap && LIVE.snap.sensors.state === "starting") setTimeout(tick, 300);', self.js)

    def test_graphs_forget_the_old_theme(self):
        self.assertIn("kept.clear()", self.graph)
        use = self.fn("useTheme")
        self.assertEqual(use.count("Graph.restyle();"), 2, "for the colours, and again when the font is there")
        self.assertLess(use.index("setProperty"), use.index("Graph.restyle()"))

    def test_kept_html_is_written_one_way_only(self):
        """putHtml / putMoved skip what is there already, so nothing else may write those elements' HTML."""
        kept = set(re.findall(r'put(?:Html|Moved)\(\$\("([\w-]+)"\)', self.js))
        self.assertIn("hw-drives", kept)
        for id_ in kept:
            self.assertNotRegex(self.js, rf'\$\("{id_}"\)\.(innerHTML|textContent) =', id_)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
