"""Themes: themes.txt, the variables and colours made from it, the one stylesheet (tokens only), the bundled fonts, the
setting and the live switch in the core, the window's title bar, the overlay and the mini panel.

    python tests\\test_step13.py            everything (about 2 s; briefly shows the overlay and the mini panel)
    python tests\\test_step13.py --quick    no real windows

Writes only to a temp folder, never to data\\.
"""
import os
import re
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantage import core, icon, minipanel, overlay, settings, startup, themes, trayicons, uiwin, winstyle  # noqa: E402

QUICK = "--quick" in sys.argv
UI = os.path.join(ROOT, "vantage", "ui")
COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl)a?\(")
# the only rules that may hold plain colours: the little pictures (a game, a desktop, the real tray icons)
PICTURES = (".scene", ".scene::after", ".desk", ".mini", ".trayicon", ".trayicon.cpu", ".trayicon.gpu")


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def rules(css):
    """[(selector, body)] of app.css without its comments, the themes.py block and the @ rules' frames."""
    css = css[:css.index(themes.START)] + css[css.index(themes.END) + len(themes.END):]
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(s.strip(), b) for s, b in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


class TestData(unittest.TestCase):
    def test_every_theme_fills_every_token(self):
        self.assertEqual(len(themes.TOKENS), 50)
        self.assertEqual(len(set(themes.TOKENS)), 50)
        for line in read("vantage", "themes.txt").splitlines():
            if line.startswith("#"):
                continue
            tid, name, *values = line.split("|")
            self.assertEqual(len(values), 50, tid)
            self.assertTrue(name.strip() and all(v.strip() for v in values), f"{tid}: an empty token")
        for tid in themes.IDS:
            self.assertTrue(all(v.strip() for v in themes.tokens(tid).values()), tid)

    def test_ids_and_names_are_unique(self):
        ids = [line.split("|")[0] for line in read("vantage", "themes.txt").splitlines() if not line.startswith("#")]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(tuple(ids), themes.IDS)
        self.assertEqual(len({n for _, n in themes.NAMES}), len(ids))
        self.assertEqual(ids, "purple daylight glacier arena recon outrun graphite venom redline deepsea sakura".split())

    def test_bad_lines_are_refused(self):
        good = "a|A|" + "|".join(["x"] * 50)
        self.assertEqual(list(themes.parse(good)), ["a"])
        for bad in (good + "|x", good[:-2], good[:-1], good + "\n" + good, good.replace("a|A", "A b|A"), good.replace("a|A", "a| ")):
            self.assertRaises(ValueError, themes.parse, bad)

    def test_values_make_sense(self):
        for tid in themes.IDS:
            t = themes.tokens(tid)
            self.assertIn(t["scheme"], ("dark", "light"))
            for key in ("c1", "c2", "c3", "bg", "ovText", "ovOutline", "ovSee", "ovStroke", "ovLabel"):
                self.assertRegex(t[key], r"^#[0-9a-fA-F]{6}$", f"{tid} {key}: graphs and Win32 windows need a plain colour")
            for key in ("fillOp", "lineW", "ovOutlineW", "neon", "headWeight", "numWeight"):
                float(t[key])

    def test_shorthands(self):
        self.assertEqual(themes.tokens("arena")["fontHead"], '"Barlow Condensed","Barlow",sans-serif')
        self.assertEqual(themes.tokens("sakura")["fontUi"], '"Nunito",system-ui,sans-serif')
        tex = themes.tokens("recon")["cardTex"]
        self.assertEqual(tex.count("linear-gradient(#D2C08A,#D2C08A)"), 8)
        self.assertEqual((tex.count("/12px 2px no-repeat"), tex.count("/2px 12px no-repeat")), (4, 4))
        self.assertEqual(themes.tokens("recon")["radius"], "0px")
        self.assertEqual(themes.tokens("no such theme"), themes.tokens("purple"))


class TestPurple(unittest.TestCase):
    """Vantage Purple is the app's original look, to the value."""

    def test_window(self):
        t = themes.css_vars("purple")
        for name, value in {"--bg": "#09080f", "--side": "#0d0b15", "--surface": "#13111d", "--surface2": "#191626",
                            "--line": "#241f35", "--line2": "#332b4d", "--text": "#ece9f5", "--dim": "#9089a8",
                            "--mute": "#5f5878", "--accent": "#8000ff", "--accent-hover": "#8f1aff", "--c1": "#a855ff",
                            "--accent-text": "#c4a0ff", "--c2": "#ff6ad5", "--c3": "#38d6f5", "--ok": "#3ddc97",
                            "--warn": "#ffb547", "--hot": "#ff4d6d", "--radius": "14px", "--radius-sm": "10px",
                            "--fill-op": ".32", "--line-w": "2.2", "--neon": "1", "--shadow": "0 0 transparent",
                            "--card": "linear-gradient(180deg,#191626,#13111d)", "--nav-on-icon": "#c4a0ff"}.items():
            self.assertEqual(t[name], value, name)
        self.assertTrue(t["--font-ui"].startswith('"Segoe UI Variable Text","Segoe UI"'))

    def test_win32_windows(self):
        n = themes.native("purple")
        self.assertEqual((n["face"], n["small_radius"], n["panel_radius"], n["light"]), ("Segoe UI", 8, 12, False))
        self.assertEqual((n["bg"], n["frame"]), ((0x09, 0x08, 0x0f), (0x3a, 0x16, 0x6e)))
        o = n["overlay"]
        self.assertEqual(o["box"], {"box": ((0x0d, 0x0b, 0x15), (0x33, 0x2b, 0x4d)), "see": ((0x09, 0x08, 0x0f), (0x2c, 0x2a, 0x36))})
        self.assertEqual(o["colours"], {"ink": (255, 255, 255), "dim": (0x90, 0x89, 0xa8), "hot": (0xff, 0x4d, 0x6d)})
        self.assertEqual(o["label"], {"box": (0xc4, 0xa0, 0xff), "see": (0xc4, 0xa0, 0xff), "bare": (0xe2, 0xcc, 0xff)})
        self.assertEqual((o["outline"], o["key"], o["halo"], o["outline_w"]), ((0, 0, 0), (0, 0, 1), None, 2))
        self.assertEqual(n["mini"], {"back": (0x0d, 0x0b, 0x15), "edge": (0x4a, 0x26, 0x86), "colours": {
            "label": (0x90, 0x89, 0xa8), "ink": (0xec, 0xe9, 0xf5), "dim": (0x5f, 0x58, 0x78), "hot": (0xff, 0x4d, 0x6d)}})


class TestWin32Colours(unittest.TestCase):
    def test_overlay_reads_in_every_theme(self):
        for tid in themes.IDS:
            o = themes.native(tid)["overlay"]
            for back, (fill, _) in o["box"].items():
                for what, colour, least in (("value", o["colours"]["ink"], 4.5), ("missing", o["colours"]["dim"], 4.5),
                                            ("hot", o["colours"]["hot"], 3), ("label", o["label"][back], 4.5)):
                    self.assertGreaterEqual(themes.contrast(colour, fill), least, f"{tid} {back} {what}")
            drawn = list(o["colours"].values()) + list(o["label"].values()) + [o["outline"], o["halo"]]
            self.assertNotIn(o["key"], drawn, f"{tid}: something drawn would be see-through")
            self.assertLessEqual(max(abs(a - b) for a, b in zip(o["key"], o["outline"])), 1)

    def test_outline(self):
        self.assertEqual([overlay.outline_width(px, 1.0, 2.0) for px in (11, 13, 16)], [1, 1, 2])
        self.assertEqual([overlay.outline_width(px, 1.0, 2.5) for px in (11, 13, 16)], [1, 2, 2])


class TestTokensOnly(unittest.TestCase):
    def test_stylesheet_has_no_colours_of_its_own(self):
        for selector, body in rules(read("vantage", "ui", "app.css")):
            if selector not in PICTURES:
                self.assertNotRegex(body, COLOUR, selector)
            self.assertNotRegex(body, r"font(-family)?:[^;]*(Segoe|sans-serif)", selector)
            for radius in re.findall(r"border-radius:([^;]*);", body + ";"):
                self.assertTrue("var(--" in radius or radius.strip() == "50%" or selector == ".trayicon", f"{selector}: {radius}")

    def test_page_and_scripts(self):
        for name in ("index.html", "app.js", "graph.js"):
            text = re.sub(r"&#\d+;", "", read("vantage", "ui", name))
            text = text.replace('"rgba(0, 0, 0, 0)"', "").replace("`rgba(${", "")  # the self-test's "none", graph.js's fade
            self.assertNotRegex(text, r"#[0-9a-fA-F]{6}\b|\brgba?\(\d", name)
            self.assertNotIn("Segoe", text, name)

    def test_windows_hold_no_colours(self):
        for name in ("overlay.py", "minipanel.py", "winstyle.py", "uiwin.py"):
            text = read("vantage", name)
            self.assertNotRegex(text, r"\(0x[0-9a-fA-F]{2}, 0x[0-9a-fA-F]{2}, 0x[0-9a-fA-F]{2}\)|\"#[0-9a-fA-F]{6}\"", name)
            self.assertNotIn("Segoe", text, name)

    def test_no_theme_has_code_of_its_own(self):
        ids = "|".join(i for i in themes.IDS if i != themes.DEFAULT)
        for folder, names in (("vantage", os.listdir(os.path.join(ROOT, "vantage"))), (os.path.join("vantage", "ui"), os.listdir(UI))):
            for name in names:
                if name.endswith((".py", ".js", ".css", ".html")):
                    self.assertNotRegex(read(folder, name), rf"""["'=.\[](?:{ids})["'\]\s]""", name)

    def test_every_variable_used_exists(self):
        known = set(themes.css_vars("purple"))
        for tid in themes.IDS:
            self.assertEqual(set(themes.css_vars(tid)), known, f"{tid}: a variable of the theme before would stay")
        css = read("vantage", "ui", "app.css")
        own = set(re.findall(r"(--[\w-]+):", "".join(b for _, b in rules(css))))
        used = set(re.findall(r"var\((--[\w-]+)", css + read("vantage", "ui", "index.html")))
        used |= set(re.findall(r'"(--[\w-]+)"', read("vantage", "ui", "graph.js") + read("vantage", "ui", "app.js")))
        self.assertEqual(used - known - own, set())

    def test_fallback_block_is_current(self):
        self.assertIn(themes.css_block(), read("vantage", "ui", "app.css"), "run  python -m vantage.themes")


class TestFonts(unittest.TestCase):
    def test_bundled_with_licences(self):
        files = [f for names in themes.font_files().values() for f in names]
        folder = os.listdir(themes.FONTS)
        self.assertEqual(sorted(files), sorted(f for f in folder if f.endswith(".ttf")), "every file listed, every listed file there")
        for name in files:
            with open(os.path.join(themes.FONTS, name), "rb") as f:
                self.assertEqual(f.read(4), b"\x00\x01\x00\x00", name)
        for family in themes.font_files():
            licence = f"OFL-{family.replace(' ', '').lower()}.txt"
            self.assertIn("SIL Open Font License", read("vantage", "fonts", licence).replace("SIL OPEN FONT LICENSE", "SIL Open Font License"))

    def test_every_theme_font_is_there(self):
        used = set()
        for tid in themes.IDS:
            for key in themes.FONT_TOKENS + ("fontPlain",):
                used |= set(re.findall(r'"([^"]+)"', themes.tokens(tid)[key]))
        windows = {f for f in used if f.startswith("Segoe UI")}
        self.assertEqual(used - windows, set(themes.font_files()), "bundled: exactly the fonts the themes use")

    def test_no_network(self):
        for name in ("fonts.css", "app.css", "index.html"):
            self.assertNotRegex(read("vantage", "ui", name), r"https?://|@import")

    def test_windows_finds_the_real_semibold(self):
        import win32gui
        for tid in themes.IDS:
            for wanted in (400, 600):
                face, weight = themes.gdi_face(themes.native(tid)["face"], wanted)
                lf = win32gui.LOGFONT()
                lf.lfFaceName, lf.lfWeight, lf.lfHeight = face, weight, -13
                font, dc = win32gui.CreateFontIndirect(lf), win32gui.CreateCompatibleDC(0)
                old = win32gui.SelectObject(dc, font)
                got = win32gui.GetTextFace(dc)
                win32gui.SelectObject(dc, old)
                win32gui.DeleteObject(font)
                win32gui.DeleteDC(dc)
                self.assertEqual(got, face, tid)


class FakeWindow:
    """Stands in for the overlay and the mini panel: remembers the themes it was told."""
    def __init__(self, *_):
        import queue
        self.actions, self.told = queue.Queue(), []

    def start(self):
        return True

    def set_theme(self, theme):
        self.told.append(theme)

    def __getattr__(self, name):
        return lambda *a: None


class TestSwitch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")
        self.path = os.path.join(self.tmp, "settings.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def core(self, **kw):
        return core.Core(settings_path=self.path, startup_folder=self.tmp, **kw)

    def test_setting(self):
        self.assertEqual(settings.DEFAULTS["theme"], "purple")
        self.assertEqual(settings.check("theme", "arena"), "arena")
        for bad in ("nope", "", None, True, 3):
            self.assertRaises(ValueError, settings.check, "theme", bad)
        self.assertEqual(settings.clean({"theme": "gone"})["theme"], "purple", "a theme that no longer exists")

    def test_live_everywhere_and_remembered(self):
        made = []

        def make(*a):
            made.append(FakeWindow())
            return made[-1]
        c = self.core(make_mini=make, make_overlay=make)
        c.start_mini()
        c.start_overlay()
        c._sync_mini()
        self.assertEqual([w.told for w in made], [[], []], "they start in the default theme")
        got = c.handle("set_setting", ["theme", "venom"])
        self.assertTrue(got["ok"])
        self.assertEqual(got["settings"]["theme_vars"], themes.css_vars("venom"), "the page gets the new look in the answer")
        c._sync_mini()
        c._sync_mini()
        self.assertEqual([w.told for w in made], [["venom"], ["venom"]], "told once")
        again = self.core(make_mini=make, make_overlay=make)  # the next start
        self.assertEqual(again.handle("hello", [])["theme"], "venom")
        self.assertEqual(again.handle("settings", [])["values"]["theme"], "venom")
        again.start_mini()
        again.start_overlay()
        again._sync_mini()
        self.assertEqual([w.told for w in made[2:]], [["venom"], ["venom"]])
        self.assertFalse(c.handle("set_setting", ["theme", "../x"])["ok"])

    def test_drop_down(self):
        view = self.core().handle("settings", [])
        self.assertEqual([tuple(n) for n in view["themes"]], list(themes.NAMES))
        self.assertIn('<select id="set-theme"', read("vantage", "ui", "index.html"))

    def test_title_bar_follows(self):
        class Conn:
            def call(self, name, *args):
                return {"ok": args[1] in themes.IDS, "value": args[1]}
        told, old, hwnd = [], winstyle.style, uiwin._hwnd
        winstyle.style, uiwin._hwnd = (lambda h, theme: told.append((h, theme))), (lambda w: 7)
        try:
            api = uiwin.Api(Conn())
            api._window = object()
            api.set_setting("theme", "daylight")
            api.set_setting("theme", "nope")
            api.set_setting("temp_unit", "F")
        finally:
            winstyle.style, uiwin._hwnd = old, hwnd
        self.assertEqual(told, [(7, "daylight")])


@unittest.skipIf(QUICK, "--quick")
class TestRealWindows(unittest.TestCase):
    def test_overlay_switches_while_it_shows(self):
        import win32gui
        o = overlay.Overlay("bottom-left", "m", "bare")
        self.assertTrue(o.start())
        try:
            o.set_rows([("fps", "FPS", [("144", "ink")])])
            o.show(True)
            for tid in themes.IDS[::-1]:
                o.set_theme(tid)
                w, h, px = o.capture()
                look = o.theme["overlay"]
                seen = {(px[i + 2], px[i + 1], px[i]) for i in range(0, len(px), 4)}
                for what in (look["key"], look["outline"], look["colours"]["ink"], look["label"]["bare"]):
                    self.assertIn(what, seen, tid)
                self.assertEqual((px[2], px[1], px[0]), look["key"], f"{tid}: see-through around the text")
                import win32api
                self.assertEqual(win32gui.GetLayeredWindowAttributes(o.text_hwnd)[0], win32api.RGB(*look["key"]), tid)
            self.assertTrue(o.on_screen)
        finally:
            o.stop()

    def test_mini_panel_switches_where_it_is(self):
        import win32gui
        p = minipanel.MiniPanel(None, None, 100, False)
        self.assertTrue(p.start())
        try:
            p.set_rows([("CPU", [("48 °C", "ink")])])
            p.show(True)
            time.sleep(0.1)
            before, paints = win32gui.GetWindowRect(p.hwnd), p.paints
            p.set_theme("sakura")
            end = time.time() + 2
            while p.paints == paints and time.time() < end:
                time.sleep(0.02)
            self.assertGreater(p.paints, paints, "drawn again at once")
            self.assertEqual(win32gui.GetWindowRect(p.hwnd), before, "same place and size")
        finally:
            p.stop()


class TestHeader(unittest.TestCase):
    def test_brand_uses_tokens_only(self):
        css = dict(rules(read("vantage", "ui", "app.css")))
        word = css[".brand .word"]
        for token in ("--head-style", "--head-weight", "--font-brand", "--brand-track", "--head-case"):
            self.assertIn(f"var({token})", word)
        self.assertIn("var(--font-ui)", css[".brand .word small"])
        html = read("vantage", "ui", "index.html")
        logo = html[html.index('<div class="brand">'):html.index('<div class="word">')]
        self.assertIsNone(COLOUR.search(logo))
        for token in ("--side", "--surface", "--frame-edge", "--accent", "--c1"):
            self.assertIn(f"var({token})", logo)

    def test_brand_follows_the_headings(self):
        for tid in themes.IDS:
            t = themes.tokens(tid)
            if tid != themes.DEFAULT:
                self.assertEqual((t["fontBrand"], t["brandTrack"]), (t["fontHead"], t["headTrack"]), tid)
        purple = themes.css_vars("purple")
        self.assertEqual((purple["--brand-track"], purple["--title-ink"]), (".4px", "#ffffff"), "the original look")
        self.assertIn("Segoe UI Variable Text", purple["--font-brand"])

    def test_title_bar_colours(self):
        for tid in themes.IDS:
            look = themes.native(tid)
            self.assertGreaterEqual(themes.contrast(look["title"], look["bg"]), 4.5, tid)
        self.assertEqual(winstyle.title_ink(themes.native("purple")), winstyle.DWMWA_COLOR_DEFAULT, "Windows' own white")
        self.assertEqual(winstyle.title_ink(themes.native("arena")), 0x00E6FF, "its accent, as 0xBBGGRR")


class FakeTray:
    alive = True

    def __init__(self):
        import queue
        self.actions, self.icons = queue.Queue(), []

    def set_icon(self, theme):
        self.icons.append(theme)

    def stop(self):
        pass

    def set_temps(self, temps):
        pass


class TestIcon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")
        self.icons, self.desk = os.path.join(self.tmp, "icons"), os.path.join(self.tmp, "desk")
        os.mkdir(self.desk)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def link(self, args=None, where=None):
        path = os.path.join(where or self.desk, startup.LINK_NAME)
        link = startup._shell().CreateShortcut(path)
        link.TargetPath = startup.pythonw()
        link.Arguments = args or f'"{startup.SCRIPT}"'
        link.WorkingDirectory, link.Description = ROOT, "mine"
        link.IconLocation = icon.ICON + ",0"
        link.Save()
        return path

    def shown(self, path):
        return startup._shell().CreateShortcut(path).IconLocation.lower()

    def test_every_theme_has_one_from_its_tokens(self):
        import win32con
        import win32gui
        seen = set()
        for tid in themes.IDS:
            t, path = themes.tokens(tid), icon.file(tid, self.icons)
            self.assertTrue(os.path.isfile(path), tid)
            seen.add(path)
            px = {p for row in icon._pixels(64, tid) for p in row}
            for token in ("accent", "c1"):
                self.assertIn(themes.rgba(t[token])[:3] + (255,), px, f"{tid}: {token}")
            for size in (16, 32, 256):
                h = win32gui.LoadImage(0, path, win32con.IMAGE_ICON, size, size, win32con.LR_LOADFROMFILE)
                self.assertTrue(h, tid)
                win32gui.DestroyIcon(h)
        self.assertEqual(len(seen), len(themes.IDS))
        self.assertEqual(icon.file("purple", self.icons), icon.ICON)
        self.assertEqual(len(os.listdir(self.icons)), len(themes.IDS) - 1, "no left-over parts")
        self.assertIsNone(COLOUR.search(read("vantage", "icon.py")))
        self.assertNotIn("0x80, 0x00, 0xFF", read("vantage", "icon.py"))

    def test_v_stands_out(self):
        for tid in themes.IDS:
            look = themes.native(tid)["icon"]
            # Vantage Purple's original is the least of them (the light half carries it)
            self.assertGreater(max(themes.contrast(look[k], look["back"]) for k in ("left", "right")), 3, tid)

    def test_not_drawn_yet(self):
        self.assertEqual(icon.existing("venom", self.icons), icon.ICON)
        path = icon.file("venom", self.icons)
        self.assertEqual(icon.existing("venom", self.icons), path)

    def test_shortcut_only_ours_and_only_its_icon(self):
        ours, other = self.link(), os.path.join(self.tmp, "other")
        os.mkdir(other)
        theirs = self.link('"C:\\elsewhere\\vantage.py"', other)
        with open(theirs, "rb") as f:
            before = f.read()
        path = icon.file("arena", self.icons)
        places = [self.desk, other, os.path.join(self.tmp, "missing")]
        self.assertEqual(startup.set_icon(path, places), [ours])
        self.assertEqual(self.shown(ours), path.lower() + ",0")
        link = startup._shell().CreateShortcut(ours)
        self.assertEqual((link.TargetPath.lower(), link.Arguments, link.Description),
                         (startup.pythonw().lower(), f'"{startup.SCRIPT}"', "mine"))
        with open(theirs, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(startup.set_icon(path, places), [], "nothing to do the second time")
        self.assertEqual(startup.set_icon(icon.file("purple", self.icons), places), [ours], "and back")
        self.assertEqual(self.shown(ours), icon.ICON.lower() + ",0")

    def test_core_switches_tray_and_shortcut(self):
        path, tray = self.link(), FakeTray()
        c = core.Core(tray=tray, settings_path=os.path.join(self.tmp, "s.json"), startup_folder=self.tmp,
                      icon_places=[self.desk], icon_folder=self.icons)

        def until(want):
            end = time.time() + 10
            while self.shown(path) != want.lower() + ",0" and time.time() < end:
                time.sleep(0.05)
            self.assertEqual(self.shown(path), want.lower() + ",0")
        try:
            c._sync_mini()
            for tid in ("venom", "sakura", "purple"):
                self.assertTrue(c.handle("set_setting", ["theme", tid])["ok"])
                c._sync_mini()
                c._sync_mini()
                until(icon.path_for(tid, self.icons))
            self.assertEqual(tray.icons, ["purple", "venom", "sakura", "purple"], "told once each")
        finally:
            c.close()

    def test_left_alone_without_places_and_in_the_selftest(self):
        for kw in ({}, {"selftest": True, "icon_places": [self.desk]}):
            c = core.Core(settings_path=os.path.join(self.tmp, "s.json"), icon_folder=self.icons, **kw)
            c._sync_icon("venom")
            self.assertIsNone(c._icon_thread)
        self.assertFalse(os.path.exists(self.icons))

    def test_temperatures_stay_readable(self):
        for back in list(trayicons.BACKS.values()):
            self.assertGreater(themes.contrast(trayicons.INK, back), 4.5)
        self.assertNotIn("theme", read("vantage", "trayicons.py").lower().replace("theme's", ""))


@unittest.skipIf(QUICK, "--quick")
class TestRealIcons(unittest.TestCase):
    @staticmethod
    def look(handle, size):
        """The (r, g, b) values an icon has when drawn on black."""
        import win32gui
        import win32ui
        screen = win32gui.GetDC(0)
        src = win32ui.CreateDCFromHandle(screen)
        mem, bmp = src.CreateCompatibleDC(), win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(src, size, size)
        mem.SelectObject(bmp)
        win32gui.DrawIconEx(mem.GetSafeHdc(), 0, 0, handle, size, size, 0, 0, 3)
        px = bmp.GetBitmapBits(True)
        mem.DeleteDC()
        src.DeleteDC()
        win32gui.ReleaseDC(0, screen)
        return {(px[i + 2], px[i + 1], px[i]) for i in range(0, len(px), 4)}

    def test_tray_icon_switches(self):
        import uuid
        from vantage.tray import Tray
        t = Tray(class_name=f"VantageTrayTest-{uuid.uuid4().hex[:8]}", theme="arena")
        self.assertTrue(t.start())
        try:
            for tid in ("arena", "venom", "purple"):
                t.set_icon(tid)
                self.assertIn(themes.native(tid)["icon"]["left"], self.look(t._icon_handle, 16), tid)
                self.assertTrue(t._icon(1), "Windows still has it")
        finally:
            t.stop()

    def test_window_icons_switch(self):
        import win32gui
        hwnd = win32gui.CreateWindowEx(0, "STATIC", "", 0, 0, 0, 10, 10, 0, 0, 0, None)
        try:
            for tid in ("outrun", "purple"):
                winstyle.style(hwnd, tid)
                for which, size in ((winstyle.ICON_SMALL, 16), (winstyle.ICON_BIG, 32)):
                    handle = win32gui.SendMessage(hwnd, 0x7F, which, 0)  # WM_GETICON
                    self.assertIn(themes.native(tid)["icon"]["left"], self.look(handle, size), tid)
        finally:
            win32gui.DestroyWindow(hwnd)


@unittest.skipIf(QUICK, "--quick")
class TestNoFlicker(unittest.TestCase):
    """The overlay and the mini panel blinked every few seconds: their stay-on-top timers restacked them each time, the
    overlay's box over its own text for a moment. Nothing may be restacked or redrawn without a reason."""
    ROWS = [("fps", "FPS", [("144", "ink")]), ("cpu", "CPU", [("61°", "ink")])]

    def setUp(self):
        self.covered = overlay.covered, minipanel.covered
        overlay.covered = minipanel.covered = lambda hwnd: False  # whatever else is on this desktop now

    def tearDown(self):
        overlay.covered, minipanel.covered = self.covered

    def shown_overlay(self, back="see"):
        o = overlay.Overlay("bottom-left", "m", back)
        self.assertTrue(o.start())
        o.set_rows(self.ROWS)
        o.show(True)
        end = time.time() + 3
        while not o.on_screen and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(o.on_screen)
        return o

    def tick(self, hwnd):
        import win32con
        import win32gui
        for _ in range(5):
            win32gui.SendMessage(hwnd, win32con.WM_TIMER, 1, 0)

    def test_timers_leave_them_alone(self):
        for tid in themes.IDS:
            o = self.shown_overlay()
            p = minipanel.MiniPanel(None, None, 100, False)
            self.assertTrue(p.start())
            try:
                p.set_rows([("CPU", [("48 °C", "ink")])])
                p.show(True)
                o.set_theme(tid)
                p.set_theme(tid)
                time.sleep(0.15)
                before = o.paints, o.box_paints, o.raises, p.paints, p.raises
                self.tick(o.text_hwnd)
                self.tick(p.hwnd)
                o.set_rows(self.ROWS)  # the same numbers again
                time.sleep(0.05)
                self.assertEqual((o.paints, o.box_paints, o.raises, p.paints, p.raises), before, tid)
            finally:
                o.stop()
                p.stop()

    def test_new_digits_only_draw_the_text(self):
        import win32gui
        o = self.shown_overlay()
        try:
            boxes, raises, paints = o.box_paints, o.raises, o.paints
            o.set_rows([("fps", "FPS", [("111", "ink")]), ("cpu", "CPU", [("11°", "ink")])])  # no wider
            end = time.time() + 2
            while o.paints == paints and time.time() < end:
                time.sleep(0.02)
            self.assertEqual((o.paints, o.box_paints, o.raises), (paints + 1, boxes, raises))
            self.assertTrue(win32gui.IsWindowVisible(o.box_hwnd))
        finally:
            o.stop()

    def test_box_never_goes_over_the_text(self):
        """Covered by another program: both come to the front, and at no step is the box above the text."""
        import win32gui
        overlay.covered = lambda hwnd: True
        o = self.shown_overlay()
        real, orders = win32gui.SetWindowPos, []

        def text_first():
            hwnd = overlay.user32.GetTopWindow(None)
            while hwnd and hwnd not in (o.text_hwnd, o.box_hwnd):
                hwnd = overlay.user32.GetWindow(hwnd, 2)
            return hwnd == o.text_hwnd

        def spy(*a):
            real(*a)
            orders.append(text_first())
        win32gui.SetWindowPos = spy
        try:
            raises = o.raises
            self.tick(o.text_hwnd)
            self.assertGreaterEqual(o.raises, raises + 5)
            self.assertGreaterEqual(len(orders), 10)
            self.assertTrue(all(orders), orders)
        finally:
            win32gui.SetWindowPos = real
            o.stop()

    def test_covered_ignores_our_own_windows(self):
        src = read("vantage", "minipanel.py")
        self.assertIn("== _PID", src)
        o = self.shown_overlay("box")
        try:
            import win32gui
            hwnd = win32gui.CreateWindowEx(0x08000088, "STATIC", "", 0x80000000, *o.rect, 0, 0, 0, None)  # topmost, ours
            win32gui.ShowWindow(hwnd, 4)
            over = []
            real = minipanel._cloaked
            minipanel._cloaked = lambda h: over.append(h) or real(h)
            try:
                self.covered[0](o.text_hwnd)
            finally:
                minipanel._cloaked = real
                win32gui.DestroyWindow(hwnd)
            self.assertNotIn(hwnd, over)
        finally:
            o.stop()


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
