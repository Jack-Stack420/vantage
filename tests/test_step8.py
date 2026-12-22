"""Step 8: the Gaming screen (live FPS and frame times, game library, past sessions, Always / Never lists).

    python tests\\test_step8.py            everything (about 1 s)
    python tests\\test_step8.py --quick    the same (nothing slow here); kept for the other steps' habit

Fakes only: no game, no FPS reader, no scheduled task, no window. Databases and settings files are in temp
folders, never in data\\.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from vantage import core, games, hotkeys, readers, settings, store, uiwin  # noqa: E402
import test_step7 as s7  # noqa: E402  (its fake front window, task and watcher)

NOW = 1_800_000_000.0
UI = os.path.join(ROOT, "vantage", "ui")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def play(start, secs, game="G", exe="g.exe", fps=100.0, low=70.0, fps_secs=None, cpu=60.0, gpu=65.0):
    return {"start": start, "end": start + secs, "game": game, "exe": exe, "seconds": secs, "avg_fps": fps,
            "low1_fps": low, "max_cpu": cpu, "max_gpu": gpu, "avg_gpu_util": 90.0,
            "fps_seconds": secs if fps_secs is None else fps_secs, "present_mode": "Hardware: Independent Flip"}


# ------------------------------------------------------------------ the game library from the sessions
class TestLibrary(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="vantage-step8-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.st = store.Store(os.path.join(self.dir, "history.db"))
        self.addCleanup(self.st.close)

    def test_empty(self):
        self.assertEqual(self.st.games(), [])

    def test_added_up_per_game(self):
        self.st.add_session(play(NOW, 600, "Old Name", "Game.exe", fps=100, low=60))
        self.st.add_session(play(NOW + 1000, 1800, "New Name", "game.EXE", fps=140, low=90))  # same exe, any case
        self.st.add_session(play(NOW + 5000, 300, "Other", "other.exe", fps=50, low=40))
        lib = self.st.games()
        self.assertEqual([g["exe"] for g in lib], ["game.exe", "other.exe"], "most played first")
        g = lib[0]
        self.assertEqual((g["game"], g["plays"], g["seconds"], g["last"]), ("New Name", 2, 2400.0, NOW + 1000))
        self.assertAlmostEqual(g["avg_fps"], (100 * 600 + 140 * 1800) / 2400)  # weighted by seconds with frames
        self.assertAlmostEqual(g["low1_fps"], (60 * 600 + 90 * 1800) / 2400)
        json.dumps(lib)

    def test_plays_without_frame_rates(self):
        self.st.add_session(play(NOW, 600, fps=None, low=None, fps_secs=0))  # FPS reader not set up
        g = self.st.games()[0]
        self.assertEqual((g["plays"], g["seconds"], g["avg_fps"], g["low1_fps"]), (1, 600.0, None, None))
        self.st.add_session(play(NOW + 700, 100, fps=120, low=80, fps_secs=90))
        g = self.st.games()[0]
        self.assertEqual((g["plays"], g["seconds"]), (2, 700.0))
        self.assertAlmostEqual(g["avg_fps"], 120.0, msg="a play without frame rates doesn't pull the average down")

    def test_no_exe_name_groups_by_title_and_limit(self):
        self.st.add_session(play(NOW, 60, "A", ""))
        self.st.add_session(play(NOW + 100, 60, "B", ""))
        for i in range(5):
            self.st.add_session(play(NOW + 200 + i, 10, f"g{i}", f"g{i}.exe"))
        self.assertEqual(len(self.st.games()), 7)
        self.assertEqual({g["game"] for g in self.st.games()[:2]}, {"A", "B"})
        self.assertEqual(len(self.st.games(limit=3)), 3)

    def test_sessions_unchanged(self):
        self.st.add_session(play(NOW, 60))
        self.st.games()
        self.assertEqual(len(self.st.sessions()), 1)


# ------------------------------------------------------------------ the Always / Never lists
class TestLists(unittest.TestCase):
    def test_moves_between_lists(self):
        v = {"games_always": ["a.exe"], "games_never": ["Emu.exe"]}
        out = games.change_list(v, "EMU.exe", "always")
        self.assertEqual(out, {"games_always": ["a.exe", "emu.exe"], "games_never": []})
        out = games.change_list(out, "a.exe", "never")
        self.assertEqual(out, {"games_always": ["emu.exe"], "games_never": ["a.exe"]})
        out = games.change_list(out, "A.EXE", "none")
        self.assertEqual(out, {"games_always": ["emu.exe"], "games_never": []})
        self.assertEqual(games.change_list(out, "x.exe", "none"), out, "taking off a name not listed is fine")

    def test_refused(self):
        for name in ("game", "C:\\Games\\x.exe", "a/b.exe", " x.exe", "", None, 5, "x" * 90 + ".exe"):
            with self.assertRaises(ValueError):
                games.change_list({}, name, "always")
        with self.assertRaises(ValueError):
            games.change_list({}, "x.exe", "maybe")
        with self.assertRaisesRegex(ValueError, "never counted"):
            games.change_list({}, "Chrome.exe", "always")
        self.assertEqual(games.change_list({}, "chrome.exe", "never")["games_never"], ["chrome.exe"])
        full = {"games_always": [f"g{i}.exe" for i in range(games.MAX_LIST)]}
        with self.assertRaisesRegex(ValueError, "full"):
            games.change_list(full, "new.exe", "always")
        self.assertEqual(len(games.change_list(full, "g1.exe", "always")["games_always"]), games.MAX_LIST)

    def test_still_not_a_plain_setting(self):
        self.assertNotIn("games_always", settings.EDITABLE)
        self.assertNotIn("games_never", settings.EDITABLE)


# ------------------------------------------------------------------ the core and the window's Api
class TestCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-step8-core-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "settings.json")
        self.made = []

    def make(self, selftest=False):
        def factory(s, r):
            w = s7.FakeWatcher(s, r)
            self.made.append(w)
            return w
        c = core.Core(make_ui=lambda env: None, settings_path=self.path, selftest=selftest,
                      readers=s7.FakeReaders(), startup_folder=self.tmp, make_games=factory)
        self.addCleanup(c.link.close)
        return c

    def test_games_view_has_the_library(self):
        c = self.make()
        c.start_games()
        st = store.Store(os.path.join(self.tmp, "h.db"))
        self.addCleanup(st.close)
        st.add_session(play(NOW, 600, "G", "g.exe"))
        st.add_session(play(NOW + 900, 60, "G", "g.exe"))
        self.made[0].store = st
        v = c.handle("games", [])
        self.assertEqual((len(v["sessions"]), len(v["library"]), v["library"][0]["plays"], v["max_list"]),
                         (2, 1, 2, games.MAX_LIST))
        json.dumps(v)

        class Broken:
            def sessions(self, limit=None):
                return []

            def games(self, limit=None):
                raise OSError("locked")
        self.made[0].store = Broken()
        v = c.handle("games", [])
        self.assertEqual((v["library"], v["error"]), ([], "OSError: locked"))

    def test_game_list_saves_at_once(self):
        c = self.make()
        c.start_games()
        r = c.handle("game_list", ["Emu.exe", "always"])
        self.assertEqual(r, {"ok": True, "error": None, "always": ["emu.exe"], "never": []})
        self.assertEqual(settings.load(self.path)["games_always"], ["emu.exe"])
        self.assertEqual(games.lists(self.made[0].settings_fn()), ({"emu.exe"}, set()), "the watcher sees it")
        r = c.handle("game_list", ["emu.exe", "never"])
        self.assertEqual((r["always"], r["never"]), ([], ["emu.exe"]))
        self.assertEqual(settings.load(self.path)["games_never"], ["emu.exe"])
        self.assertEqual(c.handle("games", [])["never"], ["emu.exe"])
        r = c.handle("game_list", ["emu.exe", "none"])
        self.assertEqual((r["ok"], r["always"], r["never"]), (True, [], []))

    def test_game_list_refusals_save_nothing(self):
        c = self.make()
        for args in (["C:\\x\\y.exe", "always"], ["x.exe", "sometimes"], [], ["msedge.exe", "always"], [3, "never"]):
            r = c.handle("game_list", args)
            self.assertFalse(r["ok"], args)
            self.assertTrue(r["error"])
        self.assertFalse(os.path.exists(self.path))

    def test_selftest_core(self):
        c = self.make(selftest=True)
        r = c.handle("game_list", ["emu.exe", "always"])
        self.assertEqual((r["ok"], r["error"]), (False, "Not saved in the self-test."))
        self.assertFalse(os.path.exists(self.path))
        v = c.handle("games", [])
        self.assertEqual((len(v["library"]), len(v["sessions"])), (2, 3))
        self.assertEqual(v["library"][0]["game"], "Sample Racer")
        t = time.time()
        for row in v["sessions"]:  # the real shapes
            self.assertEqual(set(row), {"id"} | set(store.SESSION_COLUMNS))
        self.assertEqual(set(v["library"][0]), {"game", "exe", "seconds", "plays", "avg_fps", "low1_fps", "last"})
        self.assertLess(v["sessions"][0]["start"], t)

    def test_library_shape_matches_the_store(self):
        st = store.Store(os.path.join(self.tmp, "h.db"))
        self.addCleanup(st.close)
        st.add_session(play(NOW, 60))
        self.assertEqual(set(st.games()[0]), set(games.demo_library(NOW)[0]))

    def test_api(self):
        class Link:
            def __init__(self):
                self.calls = []

            def call(self, name, *args):
                self.calls.append((name, args))
                return {"ok": True}
        link = Link()
        api = uiwin.Api(link)
        self.assertIn("game_list", {n for n in dir(uiwin.Api) if not n.startswith("_")})
        api.game_list("a.exe", "never")
        api.game_list("b" * 500, "always")
        self.assertEqual(link.calls[0], ("game_list", ("a.exe", "never")))
        self.assertEqual(len(link.calls[1][1][0]), 100, "cut short before it goes to the core")
        for bad in ((["a.exe"], "never"), ("a.exe", "delete"), ("a.exe", None)):
            self.assertFalse(api.game_list(*bad)["ok"])
        self.assertEqual(len(link.calls), 2)


# ------------------------------------------------------------------ the Never list during a play, frame times
class TestWatcherAndHistory(unittest.TestCase):
    def test_marked_never_from_the_screen_ends_the_play(self):
        tmp = tempfile.mkdtemp(prefix="vantage-step8-w-")
        self.addCleanup(shutil.rmtree, tmp, True)
        values = {"games_always": [], "games_never": []}
        w = games.GameWatcher(source=s7.Front(), task=s7.Task(), path=os.path.join(tmp, "fps.json"),
                              settings=lambda: values, own_pid=1, clock=lambda: NOW)
        w.source.front = (4242, s7.STEAM, True, 5)
        w.step(NOW)
        self.assertIsNotNone(w.view()["play"])
        values.update(games.change_list(values, "game.exe", "never"))  # what the "Not a game" button does
        w.step(NOW + 1)
        self.assertIsNone(w.view()["play"])
        self.assertEqual(w.task.calls[-1], ("want", False))

    def test_frame_p99_kept_for_the_graph(self):
        self.assertIn("game.frame_p99", store.RECENT_KEYS)
        snap = readers.demo_snapshot(NOW, playing=True)
        values = store.extract(snap)
        r = store.Recent(10)
        r.add(NOW, values)
        data = r.data()
        self.assertEqual((data["game.frame_ms"][0], data["game.frame_p99"][0]), (6.96, 10.2))
        demo = readers.demo_recent(NOW, 60)
        self.assertTrue(all(isinstance(v, float) for v in demo["game.frame_p99"]))
        self.assertTrue(all(p > m for p, m in zip(demo["game.frame_p99"], demo["game.frame_ms"])))

    def test_build_step(self):
        self.assertGreaterEqual(hotkeys.BUILD_STEP, 8)
        self.assertEqual("overlay" in hotkeys.ACTIVE, hotkeys.BUILD_STEP >= 9, "the overlay hotkey from step 9")


# ------------------------------------------------------------------ the page
class TestPage(unittest.TestCase):
    def setUp(self):
        self.html, self.js = read(os.path.join(UI, "index.html")), read(os.path.join(UI, "app.js"))
        a = self.html.index('data-screen="gaming"')
        self.section = self.html[a:self.html.index("</section>", a)]

    def fn(self, name):
        body = self.js[self.js.index(f"function {name}("):]
        return body[:body.index("\n}\n")]

    def test_gaming_is_live(self):
        self.assertNotIn("data-sample", self.section)
        self.assertNotIn("sample", self.section.lower())
        self.assertNotIn("Preview", self.section)
        self.assertNotIn('"frametime"', self.js.split("function drawLive")[0], "the sample frame-time graph is gone")
        self.assertIn('data-live="frametime"', self.section)
        for id_ in ("gm-live", "gm-fps", "gm-fps-now", "gm-low", "gm-ms", "gm-p99", "gm-game", "gm-game-sub",
                    "graph-frametime", "gm-lib", "gm-sessions", "gm-always", "gm-never", "gm-exe", "gm-pick",
                    "gm-add-always", "gm-add-never", "gm-browse"):
            self.assertIn(f'id="{id_}"', self.section, id_)
        # the mockup's cards and columns
        for text in ("<h3>FPS</h3>", "<h3>1% low</h3>", "<h3>Frame time</h3>", "<h3>Game</h3>", "Frame times",
                     "Game library", "Past sessions", "<th>Time played</th>", "<th>Last played</th>",
                     "<th>Avg FPS</th>", "<th>Max temps</th>"):
            self.assertIn(text, self.section, text)

    def test_every_id_and_call_exists(self):
        ids = set(re.findall(r'\bid="([\w-]+)"', self.html))
        used = set(re.findall(r'\$\("([\w-]+)"\)', self.js)) | set(re.findall(r'getElementById\("([\w-]+)"\)', self.js))
        self.assertEqual(sorted(used - ids), [])
        called = set(re.findall(r"\bapi\.(\w+)\(", self.js))
        self.assertLessEqual({"games", "game_list"}, called)
        self.assertEqual(sorted(called - {n for n in dir(uiwin.Api) if not n.startswith("_")}), [])

    def test_names_are_escaped(self):
        tables = self.fn("renderGamesTables")
        for raw in ("${g.game}", "${x.game}", "${x.exe}", "${exe}", "${n}"):
            self.assertNotIn(raw, tables, raw)
        self.assertIn("esc(g.game)", tables)
        self.assertIn("esc(x.game)", tables)
        live = self.fn("renderGaming")
        self.assertIn('put($("gm-game"), play ? play.title', live)  # put() writes text, never HTML
        self.assertEqual((live.count("innerHTML"), live.count("putHtml(")), (0, 1), "only the badge, with fixed words")

    def test_only_the_file_name_is_used(self):
        setup = self.fn("setupGaming")
        self.assertIn("f.name", setup)
        self.assertNotIn(".path", setup)

    def test_selftest_checks_gaming(self):
        for text in ('shown("gm-fps") === "139"', 'libRows === 2 && sesRows === 3', 'shown("gm-sessions").includes("160°")'):
            self.assertIn(text, self.js)


class TestReadOnly(unittest.TestCase):
    def test_no_new_hardware_access(self):
        for name in ("core.py", "games.py", "store.py", "uiwin.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            self.assertEqual(re.findall(r"nvml\w*Set\w*", src), [], name)
            for word in ("nvidia-smi", "powercfg", "schtasks", "TerminateProcess"):
                self.assertNotIn(word, src, name)
        js = read(os.path.join(UI, "app.js"))
        self.assertNotRegex(js, r"https?://")


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
