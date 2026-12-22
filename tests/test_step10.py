"""Step 10: the History screen (temperatures and gaming time over 24 h / 7 days / 30 days).

    python tests\\test_step10.py            everything (about 2 s; builds a full 30-day database in a temp folder
                                            to time the 30-day question)
    python tests\\test_step10.py --quick    the same without that database (about 1 s)

Fakes only: no game, no reader, no task, no window. Databases and settings files are in temp folders, never in
data\\.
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

from vantage import core, games, history, hotkeys, store, uiwin  # noqa: E402
import test_step7 as s7  # noqa: E402  (its fake readers and watcher)

QUICK = "--quick" in sys.argv
UI = os.path.join(ROOT, "vantage", "ui")
# A fixed local time: Thursday 17 December 2026, 15:20 (an odd hour, so the 2-hour bars are tested off their edges).
NOW = time.mktime((2026, 12, 17, 15, 20, 0, 0, 0, -1))


def local(y, m, d, h=0, mi=0):
    return time.mktime((y, m, d, h, mi, 0, 0, 0, -1))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def play(start, end, game="G", exe="g.exe"):
    return {"start": start, "end": end, "game": game, "exe": exe}


def session(start, secs, game="G", exe="g.exe"):
    return {"start": start, "end": start + secs, "game": game, "exe": exe, "seconds": secs, "avg_fps": 100.0,
            "low1_fps": 70.0, "max_cpu": 60.0, "max_gpu": 65.0, "avg_gpu_util": 90.0, "fps_seconds": secs,
            "present_mode": "Hardware: Independent Flip"}


# ------------------------------------------------------------------ the bars on the local clock
class TestSlots(unittest.TestCase):
    def test_24h_twelve_two_hour_bars(self):
        bars = history.slots("24h", NOW)
        self.assertEqual(len(bars), 12)
        self.assertEqual(bars[-1][:2], (local(2026, 12, 17, 14), local(2026, 12, 17, 16)), "the last holds now")
        self.assertEqual(bars[0][0], local(2026, 12, 16, 16))
        self.assertEqual([b[2] for b in bars], ["16", "18", "20", "22", "0", "2", "4", "6", "8", "10", "12", "14"])
        for a, b in zip(bars, bars[1:]):
            self.assertEqual(a[1], b[0], "no gaps, no overlaps")

    def test_7d_one_bar_a_day(self):
        bars = history.slots("7d", NOW)
        self.assertEqual(len(bars), 7)
        self.assertEqual(bars[-1][:2], (local(2026, 12, 17), local(2026, 12, 18)), "today last")
        self.assertEqual([b[2] for b in bars], ["Fri", "Sat", "Sun", "Mon", "Tue", "Wed", "Thu"])

    def test_30d_fifteen_two_day_bars(self):
        bars = history.slots("30d", NOW)
        self.assertEqual(len(bars), 15)
        self.assertEqual(bars[-1][:2], (local(2026, 12, 16), local(2026, 12, 18)), "the last ends tonight")
        self.assertEqual(bars[0][0], local(2026, 11, 18))
        self.assertEqual(bars[6][2], "30")
        self.assertEqual(bars[7][2], "2", "month ends are handled by the clock, not by adding seconds")
        for a, b in zip(bars, bars[1:]):
            self.assertEqual(a[1], b[0])

    def test_unknown_range_is_24h(self):
        self.assertEqual(history.valid("1y"), "24h")
        self.assertEqual(history.valid(None), "24h")
        self.assertEqual(history.build("week", NOW, {}, [])["range"], "24h")


# ------------------------------------------------------------------ adding it up
class TestBuild(unittest.TestCase):
    def test_play_split_over_bars_and_clipped(self):
        plays = [play(local(2026, 12, 17, 13, 30), local(2026, 12, 17, 14, 30)),  # crosses 14:00
                 play(local(2026, 12, 16, 15), local(2026, 12, 16, 17)),          # starts before the first bar (16:00)
                 play(local(2026, 12, 10), local(2026, 12, 10, 1))]               # outside the range
        v = history.build("24h", NOW, {}, plays)
        secs = [b["seconds"] for b in v["bars"]]
        self.assertEqual(secs[-1], 1800.0)
        self.assertEqual(secs[-2], 1800.0)
        self.assertEqual(secs[0], 3600.0, "only the part inside the bars counts")
        self.assertEqual(v["played"], 7200.0)
        self.assertEqual(v["games"], [{"game": "G", "exe": "g.exe", "seconds": 7200.0}])
        json.dumps(v)

    def test_the_play_going_on_counts(self):
        live = {"title": "Live One", "exe": "Live.EXE", "start": NOW - 600, "seconds": 600.0}
        v = history.build("24h", NOW, {}, [], live)
        self.assertEqual((v["bars"][-1]["seconds"], v["played"]), (600.0, 600.0))
        self.assertEqual(v["games"], [{"game": "Live One", "exe": "live.exe", "seconds": 600.0}])

    def test_games_by_exe_any_case_latest_name_most_played_first(self):
        plays = [play(NOW - 9000, NOW - 8000, "Old Name", "Game.exe"), play(NOW - 5000, NOW - 4000, "New Name", "game.EXE"),
                 play(NOW - 3000, NOW - 2900, "Other", "other.exe"), play(NOW - 2000, NOW - 1500, "No Exe", "")]
        v = history.build("7d", NOW, {}, plays)
        self.assertEqual([(g["game"], g["exe"], g["seconds"]) for g in v["games"]],
                         [("New Name", "game.exe", 2000.0), ("No Exe", "", 500.0), ("Other", "other.exe", 100.0)])

    def test_bad_plays_are_skipped(self):
        plays = [play(None, NOW), play(NOW - 10, NOW - 20), play("x", NOW), play(NOW - 100, NOW + 5000)]
        v = history.build("24h", NOW, {}, plays)
        self.assertEqual(v["played"], 100.0, "nothing counts past now")

    def test_temperatures_with_gaps_and_hottest(self):
        step = history.RANGES["24h"][1]
        first = int((NOW - 86400) // step) * step
        peaks = {"cpu.temp": [(first + step * 3, 70.0), (first + step * 4, 81.5), (first + step * 10, 60.0)],
                 "gpu.temp": [(first + step * 4, 66.0), (first + step * 5, float("nan"))]}
        v = history.build("24h", NOW, peaks, [])
        t = v["temps"]
        self.assertEqual(len(t["t"]), len(t["cpu"]))
        self.assertGreaterEqual(len(t["t"]), 48)
        self.assertEqual(t["cpu"][3:5], [70.0, 81.5])
        self.assertIsNone(t["cpu"][5], "nothing recorded: a gap")
        self.assertIsNone(t["gpu"][5], "not a number: a gap")
        self.assertEqual(v["hottest"]["cpu"], [81.5, first + step * 4.5])
        self.assertEqual(v["hottest"]["gpu"][0], 66.0)
        self.assertTrue(all(v["since"] <= x <= v["until"] for x in t["t"]), "points stay inside the graph")
        self.assertEqual(history.build("24h", NOW, {}, [])["hottest"], {"cpu": None, "gpu": None})

    def test_every_range_matches_the_mockup(self):
        for rng, points, bars in (("24h", 48, 12), ("7d", 56, 7), ("30d", 60, 15)):
            v = history.build(rng, NOW, {}, [])
            self.assertIn(len(v["temps"]["t"]), (points, points + 1), rng)
            self.assertEqual(len(v["bars"]), bars, rng)


# ------------------------------------------------------------------ the database
class TestStore(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="vantage-step10-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.st = store.Store(os.path.join(self.dir, "history.db"))
        self.addCleanup(self.st.close)

    def test_peaks_highest_per_bucket(self):
        base = int(NOW // 3600) * 3600
        self.st.write(base, {"cpu.temp": [60 * 50, 40, 71, 60], "gpu.temp": [60 * 55, 50, 66, 60], "cpu.load": [600, 1, 99, 60]})
        self.st.write(base + 60, {"cpu.temp": [60 * 50, 41, 75, 60]})
        self.st.write(base + 3600, {"cpu.temp": [60 * 50, 41, 52, 60]})
        p = self.st.peaks(["cpu.temp", "gpu.temp", "nothing"], base, base + 7200, 1800)
        self.assertEqual(p, {"cpu.temp": [(base, 75.0), (base + 3600, 52.0)], "gpu.temp": [(base, 66.0)], "nothing": []})
        self.assertEqual(self.st.peaks(["cpu.temp"], base + 7200, base + 9000, 1800), {"cpu.temp": []})

    def test_peaks_on_a_fresh_connection(self):
        base = int(NOW // 3600) * 3600
        self.st.write(base, {"cpu.temp": [60, 60, 60, 1]})
        self.st.close()
        again = store.Store(self.st.path)
        self.addCleanup(again.close)
        self.assertEqual(again.peaks(["cpu.temp"], base, base + 60, 60), {"cpu.temp": [(base, 60.0)]})

    def test_plays_overlapping(self):
        self.st.add_session(session(NOW - 90000, 600, "Old"))
        self.st.add_session(session(NOW - 86700, 600, "Across"))  # ends inside the last 24 h
        self.st.add_session(session(NOW - 100, 50, "Late"))
        got = self.st.plays(NOW - 86400, NOW)
        self.assertEqual([p["game"] for p in got], ["Across", "Late"])
        self.assertEqual(set(got[0]), {"start", "end", "game", "exe"})

    def test_view_from_the_store(self):
        self.st.add_session(session(NOW - 3600, 1200, "Real Game", "real.exe"))
        step = history.RANGES["24h"][1]
        b = int((NOW - 7200) // step) * step
        self.st.write(b, {"cpu.temp": [60 * 50, 40, 77, 60], "gpu.temp": [60 * 50, 40, 68, 60]})
        v = history.view(self.st, "24h", NOW)
        self.assertIsNone(v["error"])
        self.assertEqual(v["hottest"]["cpu"][0], 77.0)
        self.assertEqual(v["games"], [{"game": "Real Game", "exe": "real.exe", "seconds": 1200.0}])
        self.assertEqual(v["played"], 1200.0)

    def test_view_without_store_or_with_a_broken_one(self):
        v = history.view(None, "7d", NOW)
        self.assertEqual((v["range"], v["played"], v["error"]), ("7d", 0.0, None))

        class Broken:
            def peaks(self, *a):
                raise OSError("locked")
        v = history.view(Broken(), "30d", NOW)
        self.assertEqual((v["range"], v["error"], len(v["bars"])), ("30d", "OSError: locked", 15))

    @unittest.skipIf(QUICK, "--quick")
    def test_thirty_days_answer_quickly(self):
        """30 days of 40 metrics (about 1.7 million minutes) in a temp database; the 30-day question must stay short,
        since it holds the store's lock (the readers' once-a-minute write waits for it)."""
        self.st.open()
        db = self.st.db
        names = ["cpu.temp", "gpu.temp"] + [f"other.{i}" for i in range(38)]
        for n in names:
            self.st._id(n)
        first = int((NOW - 30 * 86400) // 60) * 60
        db.execute("BEGIN")
        db.execute("WITH RECURSIVE k(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM k WHERE i < 43199) "
                   "INSERT INTO minute SELECT ? + i * 60, metric.id, 50 + (i % 30), 40, 50 + (i % 37), 60 FROM k, metric",
                   (first,))
        db.execute("COMMIT")
        rows = db.execute("SELECT COUNT(*) FROM minute").fetchone()[0]
        self.assertEqual(rows, 43200 * 40)
        t0 = time.perf_counter()
        v = history.view(self.st, "30d", NOW)
        took = time.perf_counter() - t0
        print(f"\n    30-day history over {rows:,} minutes: {took * 1000:.0f} ms")
        self.assertLess(took, 3.0)
        self.assertIn(sum(x is not None for x in v["temps"]["cpu"]), (60, 61))  # the first bucket may be partial
        self.assertEqual(v["hottest"]["cpu"][0], 86.0)


# ------------------------------------------------------------------ the core and the Api
class FakeStore:
    def __init__(self):
        self.calls = 0

    def peaks(self, metrics, since, until, step):
        self.calls += 1
        return {"cpu.temp": [(int(until - 3600) // step * step, 61.0)], "gpu.temp": []}

    def plays(self, since, until):
        return [play(until - 1000, until - 400, "Stored", "stored.exe")]


class FakeRecorder:
    def __init__(self):
        self.store = FakeStore()


class TestCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-step10-core-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "settings.json")
        self.made = []

    def make(self, selftest=False, recorder=True):
        def factory(s, r):
            w = s7.FakeWatcher(s, r)
            self.made.append(w)
            return w
        readers = s7.FakeReaders()
        if recorder:
            readers.recorder = FakeRecorder()
        c = core.Core(make_ui=lambda env: None, settings_path=self.path, selftest=selftest, readers=readers,
                      startup_folder=self.tmp, make_games=factory)
        self.addCleanup(c.link.close)
        return c, readers

    def test_history_kept_a_while_per_range(self):
        c, r = self.make()
        st = r.recorder.store
        v = c._history_view("24h", now=NOW)
        self.assertEqual((v["range"], v["games"][0]["game"], v["hottest"]["cpu"][0]), ("24h", "Stored", 61.0))
        c._history_view("24h", now=NOW + 5)
        self.assertEqual(st.calls, 1, "kept, not asked again")
        c._history_view("7d", now=NOW + 5)
        self.assertEqual(st.calls, 2, "each range on its own")
        c._history_view("24h", now=NOW + core.HISTORY_KEEP + 1)
        self.assertEqual(st.calls, 3, "asked again once it is old")
        json.dumps(c.handle("history", ["30d"]))
        self.assertEqual(c.handle("history", ["forever"])["range"], "24h")
        self.assertEqual(c.handle("history", [])["range"], "24h")
        self.assertFalse(os.path.exists(self.path), "nothing saved")

    def test_the_play_going_on(self):
        c, r = self.make()
        c.start_games()
        w = self.made[0]
        w.view = lambda: {"state": "on", "detail": "", "play": {"title": "Now", "exe": "now.exe", "start": NOW - 300,
                                                               "seconds": 300.0}}
        v = c._history_view("24h", now=NOW)
        self.assertEqual([g["game"] for g in v["games"]], ["Stored", "Now"])

    def test_no_recorder(self):
        c, _ = self.make(recorder=False)
        v = c.handle("history", ["7d"])
        self.assertEqual((v["played"], v["error"], v["selftest"]), (0.0, None, False))

    def test_selftest_core(self):
        c, r = self.make(selftest=True)
        v = c.handle("history", ["7d"])
        self.assertTrue(v["selftest"])
        self.assertEqual([g["game"] for g in v["games"]], ["Sample Racer", "Demo Game"])
        self.assertIn(None, v["temps"]["cpu"])
        self.assertEqual(r.recorder.store.calls, 0, "the self-test core reads no database")
        demo = history.demo_view("24h", NOW)
        real = history.build("24h", NOW, {}, [])
        self.assertEqual(set(demo), set(real), "the demo has the real shape")
        self.assertEqual(set(demo["bars"][0]), set(real["bars"][0]))

    def test_api(self):
        class Link:
            def __init__(self):
                self.calls = []

            def call(self, name, *args):
                self.calls.append((name, args))
                return {}
        link = Link()
        api = uiwin.Api(link)
        for rng in ("7d", "30d", "24h", "1y", None, ["7d"], 7):
            api.history(rng)
        self.assertEqual([a[0] for _, a in link.calls], ["7d", "30d", "24h", "24h", "24h", "24h", "24h"])
        self.assertEqual({n for n, _ in link.calls}, {"history"})

    def test_build_step(self):
        self.assertGreaterEqual(hotkeys.BUILD_STEP, 10)
        self.assertEqual(hotkeys.ACTIVE, ("window", "overlay", "mini"))


# ------------------------------------------------------------------ the page
class TestPage(unittest.TestCase):
    def setUp(self):
        self.html, self.js = read(os.path.join(UI, "index.html")), read(os.path.join(UI, "app.js"))
        a = self.html.index('data-screen="history"')
        self.section = self.html[a:self.html.index("</section>", a)]

    def fn(self, name):
        body = self.js[self.js.index(f"function {name}("):]
        return body[:body.index("\n}\n")]

    def test_history_is_live(self):
        self.assertNotIn("sample", self.section.lower())
        self.assertNotIn("Arrives in step", self.section)
        self.assertNotIn("data-sample", self.html, "no sample graph is left on any screen")
        self.assertNotIn("Graph.sample(", self.js)
        self.assertIn('data-live="history"', self.section)
        self.assertIn('data-live="playtime"', self.section)
        for id_ in ("hist-range", "hist-tag", "graph-history", "hist-cpu", "hist-gpu", "hist-note", "graph-playtime",
                    "hist-play-tag", "hist-games"):
            self.assertIn(f'id="{id_}"', self.section, id_)
        # the mockup's parts
        for text in ('data-v="24h"', 'data-v="7d"', 'data-v="30d"', "Temperatures", "CPU max", "GPU max", "Gaming time"):
            self.assertIn(text, self.section, text)

    def test_every_id_and_call_exists(self):
        ids = set(re.findall(r'\bid="([\w-]+)"', self.html))
        used = set(re.findall(r'\$\("([\w-]+)"\)', self.js)) | set(re.findall(r'getElementById\("([\w-]+)"\)', self.js))
        self.assertEqual(sorted(used - ids), [])
        called = set(re.findall(r"\bapi\.(\w+)\(", self.js))
        self.assertIn("history", called)
        self.assertEqual(sorted(called - {n for n in dir(uiwin.Api) if not n.startswith("_")}), [])

    def test_names_are_escaped_and_units_used(self):
        body = self.fn("renderHistory")
        self.assertIn("esc(g.game)", body)
        self.assertIn("esc(g.exe)", body)
        self.assertNotIn("${g.game}", body)
        self.assertIn("tempTxt(", body)
        self.assertIn("tconv(", self.fn("drawHistoryTemps"))
        self.assertIn("renderHistory()", self.fn("useUnits"), "°C / °F changes redraw it")

    def test_selftest_checks_history(self):
        for text in ('"24 hours · highest · self-test"', "week.bars === 7", "month.bars === 15", "fHi"):
            self.assertIn(text, self.js)


class TestReadOnly(unittest.TestCase):
    def test_no_new_hardware_access(self):
        for name in ("history.py", "core.py", "store.py", "uiwin.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            self.assertEqual(re.findall(r"nvml\w*Set\w*", src), [], name)
            for word in ("nvidia-smi", "powercfg", "schtasks", "TerminateProcess", "subprocess"):
                if name == "core.py" and word == "subprocess":
                    continue  # the window process (step 1)
                self.assertNotIn(word, src, name)
        src = read(os.path.join(ROOT, "vantage", "history.py"))
        for word in ("open(", "write(", "INSERT", "DELETE", "UPDATE"):
            self.assertNotIn(word, src, "history.py only reads")
        self.assertNotRegex(read(os.path.join(UI, "app.js")), r"https?://")


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
