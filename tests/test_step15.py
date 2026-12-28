"""Card glow (Settings > Appearance), the cards that open something with their way back, the Memory card on Hardware and the
Session view on Gaming.

    python tests\\test_step15.py            everything (about 1 s)
    python tests\\test_step15.py --quick    without the one real reading of the programs' memory

The clicks themselves (there and back, the glow's look) are checked in the real window by  python vantage.py --selftest.
Writes only to a temp folder, never to data\\.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantage import core, games, history, readers, settings, store, themes, uiwin, winperf  # noqa: E402

QUICK = "--quick" in sys.argv
START = 1_797_000_030.0  # half past a minute


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def core(self, **more):
        c = core.Core(settings_path=os.path.join(self.tmp, "s.json"), **more)
        self.addCleanup(c.link.close)
        return c


class TestGlow(Temp):
    def test_setting(self):
        self.assertEqual(settings.clean({})["card_glow"], "glow", "on by default")
        self.assertEqual(settings.clean({"card_glow": "neon"})["card_glow"], "glow")
        for bad in (True, "", None, "Glow"):
            self.assertRaises(ValueError, settings.check, "card_glow", bad)

    def test_saved_and_kept_for_every_theme(self):
        c = self.core()
        self.assertTrue(c.handle("set_setting", ("card_glow", "flat"))["ok"])
        for tid in themes.IDS:
            answer = c.handle("set_setting", ("theme", tid))
            self.assertEqual(answer["settings"]["values"]["card_glow"], "flat", tid)
        self.assertEqual(self.core().handle("settings", ())["values"]["card_glow"], "flat", "after a restart")

    def test_one_rule_for_every_card(self):
        css, html = read("vantage", "ui", "app.css"), read("vantage", "ui", "index.html")
        self.assertNotRegex(html, r'class="[^"]*\bglow\b', "no card glows on its own")
        self.assertNotIn(".card.glow", css)
        self.assertEqual(css.count("html:not(.flat) .card {"), 1)
        self.assertNotIn(".card.stat {", css, "stat cards have no look of their own")
        for screen in re.split(r'<section data-screen="', html)[1:]:
            self.assertIn('class="card', screen, screen[:12])
        others = [s.strip() for s, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S))
                  if "box-shadow" in body and re.search(r"\.card(?![\w-])", s)]
        self.assertEqual(sorted(others), [".card", "html.flat .card", "html:not(.flat) .card"], "no card has a shadow of its own")
        self.assertIn("html.flat .card { box-shadow: none; }", css)
        self.assertEqual(re.findall(r'id="set-glow">(.*)</div></div>', html),
                         ['<button data-v="glow">Glow</button><button data-v="flat">No glow</button>'])
        self.assertEqual(settings.CHOICES["card_glow"], ("glow", "flat"))

    def test_set_before_the_page_is_shown(self):
        js = read("vantage", "ui", "app.js")
        use = js[js.index("function useTheme("):]
        use = use[:use.index("\n}\n")]
        self.assertLess(use.index('toggle("flat"'), use.index('remove("wait")'), "no flash of the other look at the start")

    def test_cut_cards_glow_inside(self):
        for tid in themes.IDS:
            self.assertEqual(themes.css_vars(tid)["--clipped"], "0" if themes.tokens(tid)["clip"] == "none" else "1", tid)
        self.assertEqual(themes.css_vars("purple")["--clipped"], "0")


class TestCards(unittest.TestCase):
    def setUp(self):
        self.html, self.js, self.css = (read("vantage", "ui", n) for n in ("index.html", "app.js", "app.css"))

    def test_which_card_opens_what(self):
        cards = re.findall(r'<div (?:id="gpu-card" )?class="card stat go" data-go="(\w+)" role="button" tabindex="0" title="[^"]+">.*?<h3>([^<]+)</h3>', self.html)
        self.assertEqual(cards, [("cpu", "CPU"), ("gpu", "GPU"), ("memory", "Memory"), ("frames", "FPS"), ("frames", "FPS"),
                                 ("frames", "1% low"), ("frames", "Frame time"), ("game", "Game")])
        go = self.js[self.js.index("const GO = {"):]
        go = go[:go.index("};")]
        self.assertEqual(set(re.findall(r"(\w+): ", go)), {what for what, _ in cards})
        for target in re.findall(r'openCard\("\w+", "([\w-]+)"\)', self.js):
            self.assertIn(f'id="{target}"', self.html)

    def test_keyboard_and_states(self):
        self.assertIn('e.key === "Enter" || e.key === " "', self.js)
        for rule in (".card.go:hover", ".card.go:active", ".card.go:focus-visible", "tr.go:hover", "tr.go:active"):
            self.assertIn(rule, self.css)

    def test_the_sidebar_forgets_the_way_back(self):
        self.assertIn("if (!keepBack) BACK.list = [];", self.js)
        self.assertIn('id="back"', self.html)

    def test_session_rows_open_by_id_only(self):
        self.assertIn('data-id="${Number(x.id)}"', self.js)

    def test_names_are_escaped(self):
        for fn in ("renderMemory", "renderSession"):
            body = self.js[self.js.index(f"function {fn}("):]
            body = body[:body.index("\n}\n")]
            self.assertNotRegex(body, r"\$\{(name|s\.game|s\.exe)\}", fn)
            if fn == "renderSession":
                self.assertNotRegex(body, "innerHTML|putHtml|putMoved")
            else:
                self.assertIn("esc(name)", body)
                self.assertIn("esc(v.error ?", body)


class TestSession(Temp):
    def setUp(self):
        super().setUp()
        self.st = store.Store(os.path.join(self.tmp, "h.db"), days=30)
        self.addCleanup(self.st.close)
        end = START + 240  # covers minutes 0-4, the first and last only half
        self.sid = self.st.add_session({"start": START, "end": end, "game": "A Game", "exe": "a.exe", "seconds": 240.0, "avg_fps": 100.0,
                                        "low1_fps": 60.0, "max_cpu": 70.0, "max_gpu": 65.0, "avg_gpu_util": 90.0, "fps_seconds": 238, "present_mode": "x"})
        first = int(START // 60) * 60
        for i in range(-1, 6):
            if i == 2:
                continue  # nothing written that minute: a gap
            power = 500.0 if i in (-1, 0, 4, 5) else 100.0 + i * 10
            self.st.write(first + i * 60, {"game.fps": [100.0 * 60, 80.0, 120.0, 60], "gpu.temp": [60.0 * 60, 55.0, 64.0 + i, 60],
                                           "gpu.power": [power * 60, power - 5, power + 5, 60], "net.up": [1.0, 1.0, 1.0, 1]})
        self.first = first

    def test_store(self):
        self.assertEqual(self.st.session(self.sid)["game"], "A Game")
        self.assertIsNone(self.st.session(self.sid + 1))
        rows = self.st.minutes(("game.fps", "no.such"), START, START + 240)
        self.assertEqual([r[0] for r in rows], [self.first + i * 60 for i in (0, 1, 3, 4)], "only the play's minutes")
        self.assertEqual(rows[0][1:], ("game.fps", 100.0, 80.0, 120.0, 60))
        self.assertEqual(self.st.minutes(("no.such",), 0, START * 2), [])

    def test_view(self):
        v = history.session_view(self.st, self.sid)
        self.assertEqual((v["session"]["id"], v["days"], v["error"], v["selftest"]), (self.sid, 30, None, False))
        self.assertEqual(v["lines"]["t"], [self.first + i * 60 for i in range(5)])
        self.assertEqual(v["lines"]["fps"], [100.0, 100.0, None, 100.0, 100.0], "a gap stays a gap")
        self.assertEqual(v["lines"]["fps_low"][0], 80.0)
        self.assertEqual(v["lines"]["gpu_temp"], [64.0, 65.0, None, 67.0, 68.0], "the highest")
        self.assertEqual(v["lines"]["cpu_temp"], [None] * 5, "never read")
        self.assertEqual(v["power"], {"cpu": None, "gpu": [120.0, 135.0]}, "without the half minutes at both ends")
        json.dumps(v)

    def test_short_play_and_old_play(self):
        sid = self.st.add_session({"start": START, "end": START + 20, "game": "Short", "exe": "s.exe"})
        self.assertEqual(history.session_view(self.st, sid)["power"]["gpu"], [500.0, 505.0], "its only minute")
        old = self.st.add_session({"start": START - 9e6, "end": START - 8.9e6, "game": "Old", "exe": "o.exe"})
        v = history.session_view(self.st, old)
        self.assertEqual((v["session"]["game"], v["lines"]["t"], v["power"]["gpu"], v["error"]), ("Old", [], None, None))

    def test_bad_ids_and_a_broken_store(self):
        for bad in (None, True, "1", 1.5, 0, -1, 2 ** 70, self.sid + 99):
            v = history.session_view(self.st, bad)
            self.assertEqual((v["session"], v["error"]), (None, None), bad)
        self.assertIsNone(history.session_view(None, 1)["session"])
        broken = types.SimpleNamespace(session=mock.Mock(side_effect=OSError("gone")), days=30)
        self.assertIn("gone", history.session_view(broken, 1)["error"])

    def test_through_the_core(self):
        fake = types.SimpleNamespace(store=self.st)
        c = self.core()
        c.games = fake
        self.assertEqual(c.handle("session", (self.sid,))["session"]["game"], "A Game")
        c.games = None

    def test_selftest_has_the_real_shape(self):
        c = self.core(selftest=True)
        demo, real = c.handle("session", (3,)), history.session_view(self.st, self.sid)
        self.assertEqual(set(demo), set(real))
        self.assertEqual(set(demo["lines"]), set(real["lines"]))
        self.assertEqual(set(demo["session"]), set(real["session"]))
        self.assertEqual(set(demo["session"]), set(games.demo_sessions(START)[0]))
        self.assertIsNone(c.handle("session", ())["session"])

    def test_api_passes_an_id_only(self):
        asked = []
        api = uiwin.Api(types.SimpleNamespace(call=lambda name, *args: asked.append((name, args))))
        for value in (5, "5", True, None, [1]):
            api.session(value)
        self.assertEqual([args[0] for _, args in asked], [5, None, None, None, None])


class TestMemory(Temp):
    def test_grouped_by_program(self):
        got = winperf.group_memory({"_Total": 999, "Idle:0": 8, "chrome:1": 100, "Chrome:22": 50, "a b:3": 120, "x:4": 1, "odd:name:5": 2}, 3)
        self.assertEqual(got, [["chrome", 2, 150], ["a b", 1, 120], ["odd:name", 1, 2]])
        self.assertEqual(winperf.group_memory({}, 3), [])

    def test_core_keeps_it_a_moment_and_never_raises(self):
        c = self.core()
        with mock.patch.object(winperf, "top_memory", side_effect=[[["a", 1, 5]], OSError("no counter")]) as ask, \
                mock.patch.object(core.time, "monotonic", side_effect=[100.0, 101.0, 100.0 + core.MEMORY_KEEP]):
            self.assertEqual(c.handle("memory", ())["programs"], [["a", 1, 5]])
            self.assertEqual(c.handle("memory", ())["programs"], [["a", 1, 5]])
            self.assertEqual(ask.call_count, 1)
            self.assertIn("no counter", c.handle("memory", ())["error"])

    def test_selftest_reads_nothing(self):
        c = self.core(selftest=True)
        with mock.patch.object(winperf, "top_memory", side_effect=AssertionError("asked Windows")):
            self.assertEqual(c.handle("memory", ()), readers.demo_memory())

    def test_only_while_hardware_shows(self):
        js = read("vantage", "ui", "app.js")
        calls = [line.strip() for line in js.splitlines() if "refreshMemory()" in line and "function" not in line]
        self.assertEqual(len(calls), 3)
        for line in calls:
            self.assertRegex(line, r'current === "hardware"|info\.selftest')

    @unittest.skipIf(QUICK, "--quick")
    def test_real_reading(self):
        got = winperf.top_memory(5)
        self.assertEqual(len(got), 5)
        self.assertEqual([g[2] for g in got], sorted((g[2] for g in got), reverse=True))
        for name, count, size in got:
            self.assertNotRegex(name, r"[\\/]|:\d+$", "a name, no path and no process id")
            self.assertTrue(count >= 1 and size > 0)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
