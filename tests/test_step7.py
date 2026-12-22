"""Step 7: the FPS reader and game detection (from an earlier monitor's game tests, adapted).

    python tests\\test_step7.py            everything (about 10 s: runs a copy of tools\\fps-reader.ps1 twice
                                           with a fake PresentMon)
    python tests\\test_step7.py --quick    no PowerShell, no real mutex

Fakes only: no game, no real PresentMon, no admin, no scheduled task is run. The reader script runs from a
throwaway copy whose output file, mutex and trace session names point at a temp folder / test names, with a
fake PresentMon (a .cmd that prints a few CSV lines). Writes only to temp folders, never to data\\.
"""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantage import core, games, minitext, readers, settings, store, uiwin  # noqa: E402

QUICK = "--quick" in sys.argv
NOW = 1_800_000_000.0
STEAM = r"D:\SteamLibrary\steamapps\common\Some Game\game.exe"
UI = os.path.join(ROOT, "vantage", "ui")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def wait_for(check, secs=10.0):
    end = time.time() + secs
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


# ------------------------------------------------------------------ what counts as a game
class TestDetection(unittest.TestCase):
    def test_rules(self):
        self.assertTrue(games.is_game(STEAM, True, set(), set()))
        self.assertFalse(games.is_game(STEAM, False, set(), set()))  # windowed in a corner: not on its own
        self.assertTrue(games.is_game(r"C:\Tools\emu.exe", False, {"emu.exe"}, set()))  # Always
        self.assertFalse(games.is_game(STEAM, True, set(), {"game.exe"}))  # Never wins
        self.assertFalse(games.is_game(STEAM, True, {"game.exe"}, {"game.exe"}))
        self.assertFalse(games.is_game(r"C:\Program Files\Google\Chrome\Application\chrome.exe", True,
                                       {"chrome.exe"}, set()))  # a browser never counts
        self.assertFalse(games.is_game(r"C:\Games\x\pythonw.exe", True, set(), set()))  # Vantage itself
        self.assertFalse(games.is_game(r"C:\Games\x\msedgewebview2.exe", True, set(), set()))  # Vantage's window
        self.assertFalse(games.is_game("", True, set(), set()))
        self.assertTrue(games.is_game(r"C:\XboxGames\Some Game\Content\game.exe", True, set(), set()))

    def test_lists_from_settings(self):
        self.assertEqual(settings.DEFAULTS["games_always"], [])
        self.assertEqual(settings.DEFAULTS["games_never"], [])
        always, never = games.lists({"games_always": ["Game.exe", "c:\\x.exe", "game", 3, "a/b.exe", " x.exe"],
                                     "games_never": "nope.exe"})
        self.assertEqual((always, never), ({"game.exe"}, set()))
        self.assertEqual(games.lists(None), (set(), set()))
        self.assertEqual(len(games.lists({"games_always": [f"g{i}.exe" for i in 300 * [0]] + ["z.exe"] * 300})[0]),
                         1)
        self.assertNotIn("games_always", settings.EDITABLE, "not editable from the window before step 8")
        with self.assertRaises(ValueError):
            settings.check("games_always", ["x.exe"])


class TestStats(unittest.TestCase):
    def test_fps_and_low(self):
        s = games.FrameStats()
        s.add([10.0] * 99 + [40.0])
        self.assertAlmostEqual(s.fps(), 100 * 1000 / 1030)
        self.assertAlmostEqual(s.p99_ms(), 10.1)  # 99 of 100 frames took 10 ms (0.1 ms bins)
        s.add([40.0] * 2)  # now 3 of 102 are slow: more than 1 %
        self.assertAlmostEqual(s.p99_ms(), 40.1)
        self.assertAlmostEqual(s.low1(), 1000 / 40.1)
        self.assertIsNone(games.FrameStats().fps())
        self.assertIsNone(games.FrameStats().low1())
        long = games.FrameStats()
        long.add([5000.0, 0, -1])
        self.assertEqual((long.frames, long.p99_ms()), (1, games.TOP_MS + games.BIN))


# ------------------------------------------------------------------ the watcher with fakes
class Front:
    def __init__(self):
        self.front = None
        self.running = True

    def now(self):
        return self.front

    def alive(self, pid, created):
        return self.running

    @staticmethod
    def title(path):
        return "Some Game"


class Task:
    def __init__(self, installed=True):
        self.calls = []
        self.is_installed = installed

    def installed(self):
        return self.is_installed

    def run(self):
        self.calls.append("run")

    def want(self, on):
        self.calls.append(("want", on))


class TestWatcher(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="vantage-games-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.store = store.Store(os.path.join(self.dir, "history.db"))
        self.addCleanup(self.store.close)
        self.front, self.task = Front(), Task()
        self.lists = {"games_always": [], "games_never": []}
        self.w = games.GameWatcher(store=self.store, source=self.front, task=self.task,
                                   path=os.path.join(self.dir, "fps.json"), settings=lambda: self.lists,
                                   readings=lambda: (61, 72, 90), own_pid=1, clock=lambda: NOW + 30)

    def fps(self, t, ms, pid=4242, name="game.exe", mode="Hardware: Independent Flip", state="running"):
        with open(os.path.join(self.dir, "fps.json"), "w", encoding="utf-8") as f:
            json.dump({"v": 1, "time": t, "state": state, "errors": ["boom"] if state == "error" else [],
                       "procs": [{"pid": pid, "name": name, "frames": len(ms), "ms": ms, "mode": mode},
                                 {"pid": 9, "name": "chrome.exe", "frames": 1, "ms": [16.6], "mode": "Composed"}]}, f)

    def test_a_whole_play(self):
        self.w.step(NOW)
        self.assertIsNone(self.w.view()["play"])  # nothing in front
        self.front.front = (1, STEAM, True, 5)  # Vantage's own process: never
        self.w.step(NOW + 2)
        self.assertIsNone(self.w.view()["play"])
        self.front.front = (4242, STEAM, True, 5)
        self.w.step(NOW + 3.9)  # the check is every 2 s
        self.assertIsNone(self.w.view()["play"])
        self.w.step(NOW + 4)
        view = self.w.view()
        self.assertEqual((view["play"]["title"], view["play"]["exe"], view["state"]), ("Some Game", "game.exe", "waiting"))
        self.assertEqual(self.task.calls, [("want", True), "run"])  # the mutex first, so the reader sees it
        self.assertEqual(self.w.events.get_nowait(), ("started", "Some Game"))
        self.fps(NOW + 5, [10.0] * 100)
        self.w.step(NOW + 5)
        now = self.w.view()["play"]["now"]
        self.assertAlmostEqual(now["fps"], 100.0)
        self.assertEqual(now["mode"], "Hardware: Independent Flip")
        self.assertEqual(self.w.status, ("on", ""))
        self.fps(NOW + 6, [20.0] * 50, mode="Composed: Flip")
        self.w.step(NOW + 6)
        self.fps(NOW + 7, [10.0] * 100)
        self.w.step(NOW + 7)
        json.dumps(self.w.view())  # plain data
        self.front.running = False  # the game ended
        self.front.front = None
        self.w.step(NOW + 64)
        self.assertIsNone(self.w.view()["play"])
        self.assertEqual(self.w.view()["state"], "off")
        self.assertEqual(self.task.calls[-1], ("want", False))  # the reader stops by itself
        self.assertEqual(self.w.events.get_nowait()[0], "ended")
        rows = self.store.sessions()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["game"], r["exe"], r["seconds"], r["fps_seconds"], r["start"], r["end"]),
                         ("Some Game", "game.exe", 60.0, 3, NOW + 4, NOW + 64))
        self.assertAlmostEqual(r["avg_fps"], 250 * 1000 / 3000)  # 250 frames in 3 s
        self.assertAlmostEqual(r["low1_fps"], 1000 / 20.1)  # slowest 1 %: 20 ms (0.1 ms bins)
        self.assertEqual((r["max_cpu"], r["max_gpu"], r["avg_gpu_util"]), (61, 72, 90))
        self.assertEqual(r["present_mode"], "Hardware: Independent Flip")  # the most common one

    def test_by_exe_name_when_another_process_presents(self):
        self.front.front = (4242, STEAM, True, 5)
        self.w.step(NOW)
        self.fps(NOW + 1, [5.0] * 10, pid=777, name="Game.exe")
        self.w.step(NOW + 1)
        self.assertAlmostEqual(self.w.view()["play"]["now"]["fps"], 200.0)

    def test_odd_frame_times_are_ignored(self):
        self.front.front = (4242, STEAM, True, 5)
        self.w.step(NOW)
        self.fps(NOW + 1, [10.0, "x", None, -3, True, 1e9, 10.0])
        self.w.step(NOW + 1)
        self.assertAlmostEqual(self.w.view()["play"]["now"]["fps"], 100.0)

    def test_task_run_again_when_quiet(self):
        self.front.front = (4242, STEAM, True, 5)
        self.w.step(NOW)
        for t in (1, 2, 3, 4):
            self.w.step(NOW + t)  # no fps.json at all
        self.assertEqual(self.task.calls.count("run"), 1)
        self.w.step(NOW + 5)
        self.assertEqual(self.task.calls.count("run"), 2)
        self.fps(NOW + 6.5, [10.0], state="error")
        self.w.step(NOW + 7)
        self.assertEqual(self.w.status, ("error", "boom"))
        self.fps(NOW, [10.0])  # stale: not used
        self.w.step(NOW + 8)
        self.assertIsNone(self.w.view()["play"]["now"])

    def test_never_list_ends_the_play(self):
        self.front.front = (4242, STEAM, True, 5)
        self.w.step(NOW)
        self.lists["games_never"] = ["GAME.EXE"]
        self.w.step(NOW + 1)
        self.assertIsNone(self.w.view()["play"])
        self.w.step(NOW + 4)
        self.assertIsNone(self.w.view()["play"])  # not found again

    def test_always_list_finds_a_windowed_program(self):
        self.lists["games_always"] = ["Emu.exe"]
        self.front.front = (55, r"C:\Tools\emu.exe", False, 5)
        self.w.step(NOW)
        self.assertEqual(self.w.view()["play"]["exe"], "emu.exe")

    def test_not_set_up(self):
        self.task.is_installed = False
        self.w.cleanup()
        self.assertEqual(self.w.view()["state"], "missing")
        self.front.front = (4242, STEAM, True, 5)
        self.w.step(NOW)
        self.assertEqual(self.w.status[0], "missing")
        self.assertNotIn("run", self.task.calls)
        self.front.running = False
        self.w.step(NOW + 3)
        self.assertEqual(self.w.view()["state"], "missing", "still not set up after the play")
        self.assertEqual(len(self.store.sessions()), 1, "the play is saved even without frame rates")
        self.assertIsNone(self.store.sessions()[0]["avg_fps"])

    def test_startup_cleanup_runs_without_the_mutex(self):
        self.w.cleanup()
        self.assertEqual(self.task.calls, [("want", False), "run"])
        self.task.is_installed = False
        self.task.calls.clear()
        self.w.cleanup()
        self.assertEqual(self.task.calls, [])

    def test_stop_saves_the_play(self):
        self.front.front = (4242, STEAM, True, 5)
        self.w.step(NOW)
        self.w.stop()
        self.assertEqual(len(self.store.sessions()), 1)
        self.assertEqual(self.store.sessions()[0]["seconds"], 30.0)
        self.assertEqual(self.task.calls[-1], ("want", False))

    def test_a_broken_store_never_stops_the_watcher(self):
        class Broken:
            def add_session(self, s):
                raise OSError("disk full")
        self.w.store = Broken()
        self.front.front = (4242, STEAM, True, 5)
        self.w.step(NOW)
        self.front.running = False
        self.w.step(NOW + 3)
        self.assertIsNone(self.w.view()["play"])
        self.assertIn("disk full", self.w.store_error)

    def test_thread_starts_and_stops(self):
        self.front.front = (4242, STEAM, True, 5)
        self.w.clock = time.time
        self.w.start()
        self.assertTrue(wait_for(lambda: self.w.view()["play"] is not None, 5))
        self.assertEqual(self.task.calls[:2], [("want", False), "run"])  # the clean-up first
        self.w.stop()
        self.assertFalse(self.w._thread.is_alive())
        self.assertEqual(len(self.store.sessions()), 1)


# ------------------------------------------------------------------ the history database's sessions
class TestStore(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="vantage-store-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "history.db")

    def test_sessions_kept_newest_first_and_cleaned(self):
        s = store.Store(self.path)
        self.addCleanup(s.close)
        s.add_session({"start": 100, "end": 200, "game": "A" * 200, "exe": "a.exe", "avg_fps": float("nan"),
                       "low1_fps": "90", "present_mode": None})
        s.add_session({"start": 300, "end": 400, "game": "B", "exe": "b.exe", "avg_fps": 120.5, "fps_seconds": 99})
        rows = s.sessions()
        self.assertEqual([r["game"][:1] for r in rows], ["B", "A"])
        self.assertEqual((len(rows[1]["game"]), rows[1]["avg_fps"], rows[1]["low1_fps"], rows[1]["present_mode"]),
                         (80, None, None, ""))
        self.assertEqual([r["game"] for r in s.sessions(since=250)], ["B"])
        self.assertEqual(len(s.sessions(limit=1)), 1)
        with self.assertRaises(ValueError):
            s.add_session({"game": "no times"})
        s.prune(10 ** 10)  # minutes are pruned; sessions are kept for good
        self.assertEqual(len(s.sessions()), 2)

    def test_a_step_6_database_gains_the_table(self):
        import sqlite3
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("INSERT INTO meta VALUES ('schema', '1')")
        db.execute("CREATE TABLE minute (t INTEGER NOT NULL, m INTEGER NOT NULL, avg REAL, min REAL, max REAL, "
                   "n INTEGER NOT NULL, PRIMARY KEY (t, m)) WITHOUT ROWID")
        db.execute("INSERT INTO minute VALUES (60, 1, 5, 5, 5, 1)")
        db.commit()
        db.close()
        s = store.Store(self.path)
        self.addCleanup(s.close)
        s.add_session({"start": 1, "end": 2, "game": "G", "exe": "g.exe"})
        self.assertEqual(len(s.sessions()), 1)
        self.assertEqual(s.info()["minutes"], 1, "the old minutes stay")
        self.assertEqual(s.db.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()[0], "2")

    def test_fps_metrics_in_snapshots(self):
        snap = readers.demo_snapshot(5000.0, playing=True)
        values = store.extract(snap)
        self.assertAlmostEqual(values["game.fps"], 143.6)
        self.assertAlmostEqual(values["game.frame_ms"], 6.96)
        self.assertAlmostEqual(values["game.frame_p99"], 10.2)
        self.assertNotIn("game.fps", store.extract(readers.demo_snapshot(5000.0)))
        self.assertIn("game.fps", store.RECENT_KEYS)
        rec = store.Recent()
        rec.add(1.0, values)
        self.assertEqual(rec.data()["game.fps"], [143.6])


# ------------------------------------------------------------------ the readers and the mini panel
class TestReadersAndMini(unittest.TestCase):
    class FakePart:
        latest, error = None, None

        def step(self, t):
            pass

        def data(self):
            return {"latest": None, "detail": {}, "error": None}

        def close(self):
            pass

    def test_snapshot_carries_the_game(self):
        r = readers.Readers(gpu=self.FakePart(), windows=self.FakePart())
        self.assertIsNone(r.step(1.0)["game"])

        class W:
            def view(self):
                return games.demo_view(1.0)
        r.games = W()
        snap = r.step(2.0)
        self.assertEqual(snap["game"]["play"]["title"], "Demo Game")
        self.assertEqual(r.recent.data()["game.fps"][-1], 143.6)

        class Bad:
            def view(self):
                raise RuntimeError("x")
        r.games = Bad()
        self.assertEqual(r.step(3.0)["game"]["state"], "error")

    def test_demo_view_shapes_match(self):
        w = games.GameWatcher(source=Front(), task=Task(), store=None, clock=lambda: NOW)
        self.assertEqual(sorted(w.view()), sorted(games.demo_view(NOW)))
        w.source.front = (4242, STEAM, True, 5)
        w.step(NOW)
        w.play["now"] = {"fps": 1.0, "ms": 1.0, "p99": 1.0, "mode": ""}
        self.assertEqual(sorted(w.view()["play"]), sorted(games.demo_view(NOW)["play"]))
        self.assertEqual(sorted(w.view()["play"]["now"]), sorted(games.demo_view(NOW)["play"]["now"]))
        self.assertEqual(games.demo_view(NOW, playing=False), {"state": "off", "detail": "", "play": None})

    def test_fps_row(self):
        values = settings.clean({})

        def row(game):
            snap = readers.demo_snapshot(1000.0)
            snap["game"] = game
            return dict((label, "".join(t for t, _ in pieces)) for label, pieces in minitext.lines(snap, values))["FPS"]
        self.assertEqual(row(None), "—")
        self.assertEqual(row({"state": "off", "detail": "", "play": None}), "—")
        self.assertEqual(row(games.demo_view(1000.0)), "144 · low 98")
        waiting = games.demo_view(1000.0)
        waiting["play"]["now"] = None
        self.assertEqual(row(waiting), "waiting")
        no_low = games.demo_view(1000.0)
        no_low["play"]["low1"] = None
        self.assertEqual(row(no_low), "144")
        kinds = {k for _, pieces in minitext.lines(readers.demo_snapshot(1.0, True), values) for _, k in pieces}
        self.assertTrue(kinds <= set(minitext.KINDS))


# ------------------------------------------------------------------ the core
class FakeWatcher:
    def __init__(self, settings_fn, readings_fn):
        self.settings_fn, self.readings_fn = settings_fn, readings_fn
        self.events = queue.Queue()
        self.started = self.stopped = False
        self.store = None
        self.store_error = None

    def start(self):
        self.started = True
        return self

    def stop(self):
        self.stopped = True

    def view(self):
        return games.demo_view(NOW)


class FakeReaders:
    switch = None

    def __init__(self):
        self.snap = readers.demo_snapshot(1000.0)
        self.alerts = None
        self.games = None

    def snapshot(self):
        return self.snap

    def start(self):
        pass

    def stop(self):
        self.stopped_with = self.games


class TestCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "settings.json")
        self.made = []

    def make(self, selftest=False, make_games=None):
        def factory(s, r):
            w = FakeWatcher(s, r)
            self.made.append(w)
            return w
        self.readers = FakeReaders()
        c = core.Core(make_ui=lambda env: None, settings_path=self.path, selftest=selftest,
                      readers=self.readers, startup_folder=self.tmp, make_games=make_games or factory)
        self.addCleanup(c.link.close)
        return c

    def test_watcher_started_fed_and_stopped(self):
        settings.save({"games_always": ["Emu.exe", "bad/x.exe"], "games_never": ["n.exe"]}, self.path)
        c = self.make()
        c.start_games()
        c.start_games()  # once
        self.assertEqual(len(self.made), 1)
        w = self.made[0]
        self.assertTrue(w.started)
        self.assertIs(self.readers.games, w)
        self.assertEqual(w.readings_fn(), (47.0, 52, 34))  # CPU package, GPU °C, GPU busy from the snapshot
        self.assertEqual(games.lists(w.settings_fn()), ({"emu.exe"}, {"n.exe"}))
        w.events.put(("started", "X"))
        c._pump_games()
        self.assertTrue(w.events.empty())
        view = c.handle("games", [])
        self.assertEqual((view["view"]["play"]["title"], view["always"], view["never"], view["sessions"]),
                         ("Demo Game", ["emu.exe"], ["n.exe"], []))
        json.dumps(view)
        c.close()
        self.assertTrue(w.stopped)
        self.assertIsNone(self.readers.stopped_with, "the watcher is let go before the readers stop")

    def test_games_request_with_sessions(self):
        c = self.make()
        c.start_games()
        st = store.Store(os.path.join(self.tmp, "h.db"))
        self.addCleanup(st.close)
        st.add_session({"start": 1, "end": 61, "game": "G", "exe": "g.exe", "avg_fps": 90})
        self.made[0].store = st
        self.assertEqual(c.handle("games", [])["sessions"][0]["game"], "G")

        class Broken:
            def sessions(self, limit=None):
                raise OSError("locked")
        self.made[0].store = Broken()
        self.assertEqual(c.handle("games", [])["error"], "OSError: locked")
        self.assertEqual(c.handle("games", [])["sessions"], [])

    def test_a_watcher_that_cannot_start(self):
        def broken(s, r):
            raise OSError("no")
        c = self.make(make_games=broken)
        c.start_games()
        self.assertIsNone(c.games)
        self.assertIsNone(c.handle("games", [])["view"])
        c.close()

    def test_selftest_core_runs_no_watcher(self):
        c = self.make(selftest=True)
        c.start_games()
        self.assertEqual(self.made, [])
        view = c.handle("games", [])
        self.assertTrue(view["selftest"])
        self.assertEqual(view["view"]["play"]["title"], "Demo Game")
        self.assertGreaterEqual(len(view["sessions"]), 1)  # step 8's Gaming screen shows three
        live = c.handle("live", [None])
        self.assertEqual(live["readings"]["game"]["play"]["exe"], "demogame.exe")
        self.assertEqual(c.handle("mini", [])["rows"][4], ["FPS", [["144", "ink"], [" · ", "dim"], ["low ", "dim"],
                                                                   ["98", "ink"]]])

    def test_api_has_games(self):
        self.assertIn("games", {n for n in dir(uiwin.Api) if not n.startswith("_")})


# ------------------------------------------------------------------ the real mutex and the reader script
@unittest.skipIf(QUICK, "--quick")
class TestMutex(unittest.TestCase):
    def test_want_holds_and_lets_go(self):
        import win32api
        import win32event
        name = f"Local\\Vantage-FPS-Test-{os.getpid()}"
        task = games.FpsTask(want=name)

        def exists():
            try:
                handle = win32event.OpenMutex(0x00100000, False, name)  # SYNCHRONIZE
            except win32api.error:
                return False
            win32api.CloseHandle(handle)
            return True

        self.assertFalse(exists())
        task.want(True)
        task.want(True)  # once is enough
        self.assertTrue(exists())
        task.want(False)
        self.assertFalse(exists())

    def test_task_names(self):
        t = games.FpsTask()
        self.assertEqual((t.tasks.task, t.mutex.name), ("Vantage-FPS", r"Local\Vantage-FPS-Want"))
        self.assertTrue(t.tasks.reader.endswith(r"\Vantage\fps-reader.ps1"))
        self.assertTrue(games.FILE.endswith(r"\Vantage\fps.json"))


@unittest.skipIf(QUICK, "--quick")
class TestReaderScript(unittest.TestCase):
    """tools\\fps-reader.ps1 from a copy: its output file, PresentMon, mutex and trace session changed."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="vantage-fpsreader-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        script = read(os.path.join(ROOT, "tools", "fps-reader.ps1"))
        self.out = os.path.join(self.dir, "fps.json")
        self.mutex_name = f"Local\\Vantage-FPS-Test-{os.getpid()}"
        fake = os.path.join(self.dir, "fake-presentmon.cmd")
        with open(fake, "w", encoding="ascii") as f:
            f.write("@echo off\r\n"
                    "echo Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,"
                    "AllowsTearing,PresentMode,MsBetweenPresents\r\n"
                    "echo game.exe,4242,0x1,DXGI,0,0,1,Hardware: Independent Flip,6.9\r\n"
                    "echo game.exe,4242,0x1,DXGI,0,0,1,Hardware: Independent Flip,7.1\r\n"
                    "echo other.exe,77,0x2,DXGI,1,0,0,Composed: Flip,16.7\r\n"
                    "ping -n 30 127.0.0.1 >nul\r\n")
        for old, new in (('"$env:ProgramData\\Vantage\\fps.json"', f'"{self.out}"'),
                         ("Join-Path $CODE 'PresentMon-2.6.1-x64.exe'", f"'{fake}'"),
                         ("'Local\\Vantage-FPS-Want'", f"'{self.mutex_name}'"),
                         ("$SESSION = 'VantageFPS'", "$SESSION = 'VantageFPSTest'")):
            self.assertIn(old, script)
            script = script.replace(old, new)
        self.script = os.path.join(self.dir, "fps-reader.ps1")
        with open(self.script, "w", encoding="utf-8-sig") as f:
            f.write(script)

    def run_script(self):
        return subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                 "-File", self.script], creationflags=subprocess.CREATE_NO_WINDOW)

    def state(self):
        try:
            with open(self.out, encoding="utf-8-sig") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def test_without_the_mutex_it_only_cleans_up(self):
        p = self.run_script()
        self.assertEqual(p.wait(30), 0)
        self.assertEqual(self.state()["state"], "stopped")

    def test_reads_frames_and_stops_when_let_go(self):
        import win32api
        import win32event
        mutex = win32event.CreateMutex(None, False, self.mutex_name)
        p = self.run_script()
        try:
            self.assertTrue(wait_for(lambda: any((self.state() or {}).get("procs") or []), 20))
            data = self.state()
            self.assertEqual(data["state"], "running")
            game = next(x for x in data["procs"] if x["pid"] == 4242)
            self.assertEqual((game["name"], game["frames"], game["ms"], game["mode"]),
                             ("game.exe", 2, [6.9, 7.1], "Hardware: Independent Flip"))
            self.assertEqual(p.poll(), None)
            # what Vantage makes of that file
            w = games.GameWatcher(source=Front(), task=Task(), path=self.out, clock=time.time)
            w.source.front = (4242, STEAM, True, 5)
            w.step(time.time())
            w.step(time.time())
            self.assertAlmostEqual(w.view()["play"]["now"]["fps"], 2000 / 14, places=3)
        finally:
            win32api.CloseHandle(mutex)  # the game ended / Vantage closed
        self.assertEqual(p.wait(15), 0)
        self.assertEqual(self.state()["state"], "stopped")


# ------------------------------------------------------------------ the scripts, the page, read-only rules
class TestScripts(unittest.TestCase):
    def setUp(self):
        self.setup = read(os.path.join(ROOT, "tools", "setup-vantage.ps1"))
        self.reader = read(os.path.join(ROOT, "tools", "fps-reader.ps1"))

    def test_pinned_presentmon(self):
        self.assertIn("$PRESENTMON = 'PresentMon-2.6.1-x64.exe'", self.setup)
        self.assertIn("$PRESENTMON_SHA256 = '809C339627136CB618B1C702A330045614D90BED42A9A4C74F0D817D8142845A'",
                      self.setup)
        self.assertIn("Get-AuthenticodeSignature -LiteralPath $presentMonPath", self.setup)
        self.assertIn("-notlike 'CN=Intel Corporation,*'", self.setup)
        self.assertIn("$hash -ne $PRESENTMON_SHA256", self.setup)
        checks = self.setup.index("Get-AuthenticodeSignature")
        self.assertLess(checks, self.setup.index("New-LockedFolder $CODE"), "checked before anything changes")
        self.assertIn("tools/presentmon/", read(os.path.join(ROOT, ".gitignore")))

    def test_no_case_insensitive_variable_clash(self):
        for name, text in (("setup-vantage.ps1", self.setup), ("fps-reader.ps1", self.reader)):
            code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())  # comments name $presentMon
            names = set(re.findall(r"\$([A-Za-z_][A-Za-z0-9_]*)", code))
            lower = {}
            for n in names:
                lower.setdefault(n.lower(), set()).add(n)
            clashes = {k: v for k, v in lower.items() if len(v) > 1}
            self.assertEqual(clashes, {}, name)

    def test_vantage_names_only(self):
        for text in (self.setup, self.reader):
            self.assertIn("Vantage-FPS", text) if text is self.setup else self.assertIn("Local\\Vantage-FPS-Want", text)
        names = re.findall(r"\$(?:TASK|FPS_TASK|FPS_SESSION) = '([^']*)'", self.setup)
        self.assertEqual(len(names), 3, names)
        self.assertTrue(all(n.startswith("Vantage") for n in names), names)
        self.assertIn("$FPS_SESSION = 'VantageFPS'", self.setup)
        self.assertIn("'fps.json', 'fps.json.tmp'", self.setup)
        self.assertIn("'fps-reader.ps1', $PRESENTMON", self.setup)
        self.assertIn('Where-Object { $_.ExecutablePath -eq "$CODE\\$PRESENTMON" }', self.setup,
                      "only Vantage's own PresentMon is ever stopped")

    def test_reader_only_listens(self):
        args = self.reader[self.reader.index("$info.Arguments"):self.reader.index("$info.UseShellExecute")]
        for flag in ("--output_stdout", "--no_track_input", "--no_track_gpu", "--session_name $SESSION"):
            self.assertIn(flag, args)
        for word in ("nvidia-smi", "powercfg", "Set-ItemProperty", "reg add", "Invoke-WebRequest"):
            self.assertNotIn(word, self.reader)


class TestPage(unittest.TestCase):
    def setUp(self):
        self.html, self.js = read(os.path.join(UI, "index.html")), read(os.path.join(UI, "app.js"))

    def test_fps_tile_and_chip_are_live(self):
        for id_ in ("chip-fps", "fps-now", "fps-low", "fps-game", "spark-fps"):
            self.assertIn(f'id="{id_}"', self.html, id_)
        self.assertNotIn("FPS: not set up yet", self.html)
        self.assertIn("renderFps(snap && snap.game)", self.js)
        render = self.js[self.js.index("function renderFps("):]
        render = render[:render.index("\n}\n")]
        self.assertNotRegex(render, "innerHTML|putHtml|putMoved", "game names only as text")
        chip = self.js[self.js.index("function renderFpsChip"):]
        self.assertNotRegex(chip[:chip.index("\n}\n")], "innerHTML|putHtml|putMoved")

    def test_selftest_checks_fps(self):
        self.assertIn('shown("chip-fps") === "FPS: on"', self.js)
        self.assertIn('miniRows[4] === "FPS144 · low 98"', self.js)


class TestReadOnly(unittest.TestCase):
    def test_games_only_reads(self):
        src = read(os.path.join(ROOT, "vantage", "games.py"))
        self.assertEqual(re.findall(r"nvml\w*Set\w*", src), [])
        for word in ("nvidia-smi", "powercfg", "subprocess", "winreg", "WriteProcessMemory", "CreateRemoteThread",
                     "SetWindowsHookEx", "TerminateProcess", "PROCESS_ALL_ACCESS", "GetWindowText", "CommandLine"):
            self.assertNotIn(word, src, word)
        self.assertIn("OpenProcess(0x1000, False, pid)", src, "query-limited rights only")
        self.assertNotIn("open(self.path, \"w", src)
        for name in ("core.py", "minitext.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            for word in ("nvidia-smi", "powercfg", "schtasks"):
                self.assertNotIn(word, src, name)

    def test_copied_not_imported(self):
        for name in ("games.py",):
            src = read(os.path.join(ROOT, "vantage", name))
            self.assertNotIn("from hub", src)
            self.assertNotIn("import hub", src)


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
