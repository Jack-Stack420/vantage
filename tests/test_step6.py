"""Step 6: the mini panel and the temperatures in the tray.

    python tests\\test_step6.py            everything (about 3 s; briefly shows the mini panel in the top right,
                                           two temperature icons in the tray, and registers an unusual hotkey)
    python tests\\test_step6.py --quick    no real windows, icons or hotkeys

Writes only to a temp folder, never to data\\. Nothing here reads or loads the hardware: the panel and the
icons are fed made-up snapshots (readers.demo_snapshot).
"""
import ctypes
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import time
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantage import core, hotkeys, minitext, readers, settings, trayicons, uiwin  # noqa: E402

QUICK = "--quick" in sys.argv
UI = os.path.join(ROOT, "vantage", "ui")
GB = 1024 ** 3
VALUES = settings.clean({})


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def demo():
    return readers.demo_snapshot(1000.0)


def texts(rows):
    return {label: "".join(t for t, _ in pieces) for label, pieces in rows}


# ------------------------------------------------------------------ the tray icons' pixels
class TestTrayIcons(unittest.TestCase):
    def test_text(self):
        self.assertEqual([trayicons.text_for(v) for v in (None, 47.4, 5, 99.6, 116.6, 5000, -3)],
                         ["--", "47", "05", "100", "117", "999", "00"])

    def test_sizes_corners_and_colours(self):
        for size in (16, 20, 24, 32):
            rows = trayicons.pixels(size, "47", "cpu")
            self.assertEqual((len(rows), {len(r) for r in rows}), (size, {size}))
            self.assertEqual(rows[0][0][3], 0, "rounded corner is see-through")
            self.assertEqual(rows[size // 2][0][:3], trayicons.BACKS["cpu"])
            self.assertIn(trayicons.INK + (255,), [p for r in rows for p in r], "white digits")
        self.assertEqual(trayicons.pixels(16, "52", "gpu")[8][0][:3], trayicons.BACKS["gpu"])
        self.assertEqual(trayicons.pixels(16, "92", "cpu", hot=True)[8][0][:3], trayicons.HOT_BACK)
        none = trayicons.pixels(16, "--", "cpu")
        self.assertEqual(none[8][0][:3], trayicons.NONE_BACK)
        self.assertIn(trayicons.NONE_INK + (255,), [p for r in none for p in r])

    def test_three_digits_fit(self):
        for size in (16, 20, 24):
            rows = trayicons.pixels(size, "117", "cpu")
            ink = [x for r in rows for x, p in enumerate(r) if p[:3] == trayicons.INK]
            self.assertTrue(ink and min(ink) >= 1 and max(ink) <= size - 2, size)

    def test_digits_differ(self):
        drawn = {ch: trayicons.pixels(16, ch * 2, "cpu") for ch in "0123456789-"}
        self.assertEqual(len({json.dumps(v) for v in drawn.values()}), 11)

    def test_real_icon_handle(self):
        handle = trayicons.make_icon(16, "47", "cpu")
        self.assertTrue(handle)
        trayicons.destroy_icon(handle)


# ------------------------------------------------------------------ what the panel and icons say
class TestMiniText(unittest.TestCase):
    def test_rows_like_the_mockup(self):
        rows = minitext.lines(demo(), VALUES)
        self.assertEqual([r[0] for r in rows], ["CPU", "GPU", "RAM", "VRAM", "FPS"])
        self.assertEqual(texts(rows), {"CPU": "47 °C · 21%", "GPU": "52 °C · 34%", "RAM": "14.0 / 64 GB",
                                       "VRAM": "2.4 / 12 GB", "FPS": "—"})
        for _, pieces in rows:
            for text, kind in pieces:
                self.assertIn(kind, minitext.KINDS)
        self.assertEqual(rows[0][1][1], (" · ", "dim"))

    def test_hot_at_the_alert_limit(self):
        snap = demo()
        snap["sensors"]["reading"]["cpu"]["package"] = 90.0
        snap["gpu"]["latest"]["temp"] = 84
        rows = dict(minitext.lines(snap, VALUES))
        self.assertEqual(rows["CPU"][0], ("90 °C", "hot"))
        self.assertEqual(rows["GPU"][0], ("84 °C", "ink"))
        icons = minitext.tray(snap, VALUES)
        self.assertEqual((icons["cpu"][1], icons["gpu"][1]), (True, False))
        off = dict(VALUES, alert_cpu_temp=0)
        self.assertEqual(dict(minitext.lines(snap, off))["CPU"][0][1], "ink", "0 = no limit")

    def test_fahrenheit(self):
        f = dict(VALUES, temp_unit="F")
        self.assertEqual(texts(minitext.lines(demo(), f))["CPU"], "117 °F · 21%")
        icons = minitext.tray(demo(), f)
        self.assertEqual(trayicons.text_for(icons["cpu"][0]), "117")
        self.assertEqual(icons["gpu"][2], "GPU 126 °F")

    def test_missing_readings(self):
        for snap in (None, {}, {"gpu": {"latest": None, "detail": {}, "error": "x"},
                                "windows": {"latest": None}, "sensors": {"state": "off", "reading": None}}):
            rows = minitext.lines(snap, VALUES)
            self.assertEqual(texts(rows), {"CPU": "— · —", "GPU": "— · —", "RAM": "—", "VRAM": "—", "FPS": "—"})
            self.assertTrue(all(k == "dim" for _, p in rows for _, k in p))
            icons = minitext.tray(snap, VALUES, sensors_on=False)
            self.assertEqual((icons["cpu"][0], icons["gpu"][0]), (None, None))
            self.assertIn("sensor reader is off", icons["cpu"][2])
        self.assertIn("waiting", minitext.tray(None, VALUES, sensors_on=True)["cpu"][2])

    def test_view_is_plain_data(self):
        v = minitext.view(demo(), VALUES)
        self.assertEqual(json.loads(json.dumps(v)), v)
        self.assertEqual(v["tray"]["cpu"], {"text": "47", "hot": False, "tip": "CPU 47 °C"})
        self.assertEqual(minitext.view(None, VALUES)["tray"]["gpu"]["text"], None)


# ------------------------------------------------------------------ settings and hotkeys
class TestSettingsAndHotkeys(unittest.TestCase):
    def test_new_settings(self):
        d = settings.DEFAULTS
        self.assertEqual((d["tray_temps"], d["mini_panel"], d["mini_opacity"], d["mini_click_through"]),
                         (True, False, 85, False))
        self.assertIn("tray_temps", settings.BOOLS, "on the Settings screen")
        for key in ("mini_panel", "mini_click_through", "mini_opacity", "tray_temps"):
            self.assertIn(key, settings.EDITABLE)
        self.assertNotIn("mini_x", settings.EDITABLE, "the position is saved by the core only")

    def test_checks(self):
        self.assertEqual(settings.check("mini_opacity", 70), 70)
        self.assertIs(type(settings.check("mini_opacity", 85.0)), int)
        for bad in (60, True, "85", None, [85]):
            with self.assertRaises(ValueError):
                settings.check("mini_opacity", bad)
        self.assertIs(settings.check("mini_panel", True), True)
        with self.assertRaises(ValueError):
            settings.check("tray_temps", 1)
        self.assertEqual(settings.clean({"mini_opacity": 3, "tray_temps": "yes"})["mini_opacity"], 85)

    def test_spot(self):
        self.assertEqual(settings.spot({"mini_x": 100, "mini_y": -20}), (100, -20))
        for odd in ({}, {"mini_x": 1}, {"mini_x": "1", "mini_y": 2}, {"mini_x": True, "mini_y": 2},
                    {"mini_x": 1.5, "mini_y": 2}, {"mini_x": 10 ** 9, "mini_y": 0}):
            self.assertEqual(settings.spot(odd), (None, None), odd)

    def test_mini_hotkey_is_active_now(self):
        self.assertGreaterEqual(hotkeys.BUILD_STEP, 6)
        self.assertIn("mini", hotkeys.ACTIVE)
        self.assertEqual("overlay" in hotkeys.ACTIVE, hotkeys.BUILD_STEP >= 9)
        self.assertEqual(settings.DEFAULTS["hotkey_mini"], "Ctrl+Alt+M")


# ------------------------------------------------------------------ the core, with a fake panel and tray
class FakePanel:
    made = []

    def __init__(self, x, y, opacity, through, start_ok=True):
        self.args = (x, y, opacity, through)
        self.actions = queue.Queue()
        self.calls = []
        self.rows = None
        self.start_ok = start_ok
        FakePanel.made.append(self)

    def start(self):
        return self.start_ok

    def show(self, on):
        self.calls.append(("show", on))

    def set_rows(self, rows):
        self.rows = rows
        self.calls.append(("rows",))

    def set_opacity(self, pct):
        self.calls.append(("opacity", pct))

    def set_through(self, on):
        self.calls.append(("through", on))

    def stop(self):
        self.calls.append(("stop",))


class FakeTray:
    def __init__(self):
        self.actions = queue.Queue()
        self.alive = True
        self.window_open = False
        self.mini = None
        self.temps = []
        self.hk = []

    def notify(self, *a, **k):
        return True

    def set_hotkeys(self, wanted):
        self.hk.append(dict(wanted))
        return {n: "off" if not t else "later" if n not in hotkeys.ACTIVE else "ok" for n, t in wanted.items()}

    def set_temps(self, temps):
        self.temps.append(temps)

    def stop(self):
        pass


class FakeReaders:
    switch = None

    def __init__(self):
        self.snap = demo()
        self.alerts = None

    def snapshot(self):
        return self.snap


class TestCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "settings.json")
        FakePanel.made = []

    def make(self, saved=None, selftest=False, make_mini=FakePanel, readers_=None):
        if saved:
            settings.save(saved, self.path)
        self.tray = FakeTray()
        c = core.Core(tray=self.tray, make_ui=lambda env: None, settings_path=self.path, selftest=selftest,
                      readers=readers_, startup_folder=self.tmp, make_mini=make_mini)
        c.readers = readers_ if not selftest else None
        self.addCleanup(c.link.close)
        return c

    def stored(self):
        return settings.load(self.path)

    def test_panel_made_where_it_was_left(self):
        c = self.make({"mini_x": 40, "mini_y": 50, "mini_opacity": 70, "mini_click_through": True})
        c.start_mini()
        self.assertEqual(FakePanel.made[0].args, (40, 50, 70, True))
        c2 = self.make({"mini_x": "odd"})
        c2.start_mini()
        self.assertEqual(FakePanel.made[1].args[:2], (None, None))

    def test_shows_feeds_and_hides(self):
        c = self.make(readers_=FakeReaders())
        c.start_mini()
        p = FakePanel.made[0]
        c._sync_mini(now=100.0)
        self.assertNotIn(("show", True), p.calls, "off by default")
        self.assertIsNone(p.rows, "no rows while hidden")
        self.assertEqual(self.tray.mini, {"shown": False, "through": False, "hotkey": ""})
        c.handle("set_setting", ("mini_panel", True))
        self.assertTrue(self.stored()["mini_panel"])
        c._sync_mini(now=100.3)
        self.assertEqual(p.calls[-2:], [("rows",), ("show", True)], "rows first, then shown")
        self.assertEqual(texts(p.rows)["CPU"], "47 °C · 21%")
        n = len(p.calls)
        c._sync_mini(now=100.6)
        self.assertEqual(len(p.calls), n, "not fed again within a second")
        c._sync_mini(now=101.2)
        self.assertEqual(p.calls[n:], [("rows",)])
        c.handle("set_setting", ("mini_opacity", 50))
        c.handle("set_setting", ("mini_click_through", True))
        c._sync_mini(now=101.3)
        self.assertIn(("opacity", 50), p.calls)
        self.assertIn(("through", True), p.calls)
        self.assertEqual(self.tray.mini["through"], True)
        c.handle("set_setting", ("mini_panel", False))
        c._sync_mini(now=101.4)
        self.assertEqual(p.calls[-1], ("show", False))

    def test_hotkey_and_tray_menu(self):
        c = self.make()
        c.hotkey_state = c.tray.set_hotkeys({"window": "Ctrl+Alt+V", "overlay": "Ctrl+Alt+O", "mini": "Ctrl+Alt+M"})
        self.assertEqual(c.hotkey_state["mini"], "ok", "registered from step 6")
        c.start_mini()
        p = FakePanel.made[0]
        c.on_hotkey("mini")
        self.assertTrue(self.stored()["mini_panel"])
        c._sync_mini(now=1.0)
        self.assertEqual(p.calls[-1], ("show", True))
        self.assertEqual(self.tray.mini["hotkey"], "Ctrl+Alt+M")
        c.on_hotkey("mini")
        self.assertFalse(self.stored()["mini_panel"])
        c._sync_mini(now=1.1)
        self.assertEqual(p.calls[-1], ("show", False))
        v = c.handle("settings", ())
        self.assertEqual(v["hotkeys"]["mini"]["state"], "ok")

    def test_tray_actions_through_run_loop(self):
        c = self.make()
        c.start_mini()
        c.open_window = lambda place=None: None
        for action in (("mini",), ("mini_through",), ("quit",)):
            self.tray.actions.put(action)
        c.actions = self.tray.actions
        c.run(show=False)
        s = self.stored()
        self.assertEqual((s["mini_panel"], s["mini_click_through"]), (True, True))
        self.assertIn(("stop",), FakePanel.made[0].calls, "stopped at quit")

    def test_panel_own_menu_and_drag_are_saved(self):
        c = self.make()
        c.start_mini()
        c.handle("set_setting", ("mini_panel", True))
        c._sync_mini(now=1.0)
        p = FakePanel.made[0]
        for a in (("opacity", 50), ("through", True), ("moved", 1200, 30), ("hide",)):
            p.actions.put(a)
        n = len(p.calls)
        c._sync_mini(now=1.1)
        s = self.stored()
        self.assertEqual((s["mini_opacity"], s["mini_click_through"], s["mini_x"], s["mini_y"], s["mini_panel"]),
                         (50, True, 1200, 30, False))
        self.assertEqual(p.calls[n:], [], "the panel already did these itself; nothing is posted back")

    def test_tray_temps_on_and_off(self):
        c = self.make(readers_=FakeReaders())
        c._sync_mini(now=1.0)
        self.assertEqual(self.tray.temps[-1]["cpu"], (47.0, False, "CPU 47 °C"))
        self.assertIsNone(self.tray.mini, "no panel, no menu entries")
        c.handle("set_setting", ("tray_temps", False))
        c._sync_mini(now=2.0)
        self.assertIsNone(self.tray.temps[-1])
        c.handle("set_setting", ("temp_unit", "F"))
        c.handle("set_setting", ("tray_temps", True))
        c._sync_mini(now=3.0)
        self.assertEqual(trayicons.text_for(self.tray.temps[-1]["cpu"][0]), "117")

    def test_mini_request(self):
        c = self.make(readers_=FakeReaders())
        c.start_mini()
        v = c.handle("mini", ())
        self.assertEqual(json.loads(json.dumps(v)), v)
        self.assertEqual((v["shown"], v["opacity"], v["through"], v["tray_temps"], v["panel"], v["selftest"]),
                         (False, 85, False, True, True, False))
        self.assertEqual(v["opacities"], [100, 85, 70, 50])
        self.assertEqual(v["rows"][0][0], "CPU")
        self.assertEqual(v["hotkey"], "Ctrl+Alt+M")
        self.assertEqual(set(v["tray"]), {"cpu", "gpu"}, "the icons, not overwritten by the has_tray flag")
        self.assertIs(v["has_tray"], True)

    def test_panel_that_cannot_start(self):
        c = self.make(make_mini=lambda *a: FakePanel(*a, start_ok=False))
        c.start_mini()
        self.assertIsNone(c.mini)
        c.on_hotkey("mini")
        self.assertFalse(self.stored().get("mini_panel"), "nothing to toggle")
        self.assertFalse(c.handle("mini", ())["panel"])
        c._sync_mini(now=1.0)  # no error

    def test_selftest_core_makes_nothing(self):
        c = self.make(selftest=True)
        c.start_mini()
        self.assertEqual(FakePanel.made, [])
        v = c.handle("mini", ())
        self.assertTrue(v["selftest"])
        self.assertEqual(texts([tuple(r) for r in v["rows"]])["GPU"], "52 °C · 34%")
        self.assertFalse(c.handle("set_setting", ("mini_panel", True))["ok"])
        self.assertFalse(os.path.exists(self.path))


# ------------------------------------------------------------------ the real panel and tray icons
@unittest.skipIf(QUICK, "--quick")
class TestRealPanel(unittest.TestCase):
    def test_panel_window(self):
        import win32con
        import win32gui
        from vantage.minipanel import BASE_W, MiniPanel, height
        p = MiniPanel(None, None, 85, False)
        try:
            self.assertTrue(p.start())
            p.set_rows(minitext.lines(demo(), VALUES))
            p.show(True)
            end = time.time() + 3
            while time.time() < end and not (p.paints and win32gui.IsWindowVisible(p.hwnd)):
                time.sleep(0.05)
            self.assertTrue(win32gui.IsWindowVisible(p.hwnd))
            self.assertGreater(p.paints, 0)
            ex = win32gui.GetWindowLong(p.hwnd, win32con.GWL_EXSTYLE)
            self.assertTrue(ex & win32con.WS_EX_TOPMOST and ex & 0x08000000 and ex & win32con.WS_EX_TOOLWINDOW,
                            "on top, never activated, not in the taskbar")
            self.assertNotEqual(win32gui.GetForegroundWindow(), p.hwnd, "never takes the focus")
            left, top, right, bottom = win32gui.GetWindowRect(p.hwnd)
            self.assertEqual((right - left, bottom - top), (round(BASE_W * p.scale), round(height([0] * 5) * p.scale)))
            gdi = ctypes.windll.gdi32
            gdi.CreateRectRgn.restype = ctypes.c_void_p
            rgn = gdi.CreateRectRgn(0, 0, 0, 0)
            ctypes.windll.user32.GetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            self.assertNotEqual(ctypes.windll.user32.GetWindowRgn(p.hwnd, rgn), 0, "rounded corners")
            gdi.DeleteObject(ctypes.c_void_p(rgn))
            p.set_through(True)
            time.sleep(0.2)
            self.assertTrue(win32gui.GetWindowLong(p.hwnd, win32con.GWL_EXSTYLE) & 0x20)
            p.show(False)
            time.sleep(0.2)
            self.assertFalse(win32gui.IsWindowVisible(p.hwnd))
        finally:
            p.stop()
        self.assertFalse(p._thread.is_alive())


@unittest.skipIf(QUICK, "--quick")
class TestRealTray(unittest.TestCase):
    COMBO = "Ctrl+Alt+Shift+F22"

    def test_temperature_icons_and_mini_hotkey(self):
        from vantage.tray import Tray
        t = Tray(class_name=f"VantageTrayTest-{uuid.uuid4().hex[:8]}")
        try:
            self.assertTrue(t.start())
            t.set_temps(minitext.tray(demo(), VALUES))
            self.assertEqual(set(t.temps_shown), {"cpu", "gpu"})
            self.assertEqual(t.temps_shown["cpu"][:2], ("47", False))
            t.set_temps({"cpu": (95.0, True, "CPU 95 °C"), "gpu": (None, False, "GPU temperature: not read")})
            self.assertEqual(t.temps_shown["cpu"][:2], ("95", True))
            self.assertEqual(t.temps_shown["gpu"][0], "--")
            t.mini = {"shown": True, "through": False, "hotkey": "Ctrl+Alt+M"}
            import win32gui
            menu, commands = t.build_menu()
            try:
                self.assertIn(("mini",), commands.values())
                self.assertIn(("mini_through",), commands.values())
            finally:
                win32gui.DestroyMenu(menu)
            got = t.set_hotkeys({"window": "", "overlay": "", "mini": self.COMBO})
            self.assertEqual(got["mini"], "ok")
            t.set_temps(None)
            self.assertEqual(t.temps_shown, {})
        finally:
            t.stop()


# ------------------------------------------------------------------ the page
class TestPage(unittest.TestCase):
    def setUp(self):
        self.html, self.js = read(os.path.join(UI, "index.html")), read(os.path.join(UI, "app.js"))
        a = self.html.index('data-screen="mini"')
        self.section = self.html[a:self.html.index("</section>", a)]
        a = self.html.index('data-screen="settings"')
        self.settings = self.html[a:self.html.index("</section>", a)]

    def test_mini_screen_is_live(self):
        self.assertNotIn("Preview only", self.section)
        self.assertNotIn("step 6", self.section)
        for id_ in ("mini-preview", "mini-show", "mini-opacity", "mini-through", "mini-hk", "mini-tray", "tray-cpu",
                    "tray-gpu", "test-notify", "mini-state"):
            self.assertIn(f'id="{id_}"', self.section, id_)
        self.assertEqual(re.findall(r'data-v="(\d+)"', self.section), ["100", "85", "70", "50"])
        self.assertEqual([int(v) for v in re.findall(r'data-v="(\d+)"', self.section)],
                         list(settings.CHOICES["mini_opacity"]))

    def test_tray_switch_in_settings(self):
        self.assertIn('data-key="tray_temps"', self.settings)
        self.assertNotIn("· step 6", self.settings)

    def test_calls_and_escaping(self):
        self.assertIn("mini", {n for n in dir(uiwin.Api) if not n.startswith("_")})
        self.assertIn("api.mini()", self.js)
        render = self.js[self.js.index("function renderMini"):]
        render = render[:render.index("\n}\n")]
        self.assertIn("esc(label)", render)
        self.assertIn("esc(t)", render)
        self.assertIn("MINI_KINDS.includes(k)", render, "only known kinds become class names")

    def test_mockup_colours_kept(self):
        css = read(os.path.join(UI, "app.css"))
        self.assertIn(".trayicon.cpu { background: #5b2bd6; }", css)
        self.assertIn(".trayicon.gpu { background: #c2389b; }", css)
        self.assertEqual(trayicons.BACKS, {"cpu": (0x5b, 0x2b, 0xd6), "gpu": (0xc2, 0x38, 0x9b)})


class TestReadOnly(unittest.TestCase):
    def test_new_files_only_draw(self):
        for name in ("minipanel.py", "minitext.py", "trayicons.py", "tray.py", "core.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            self.assertEqual(re.findall(r"nvml\w*Set\w*", src), [], name)
            for word in ("nvidia-smi", "powercfg", "schtasks"):
                self.assertNotIn(word, src, name)
        for name in ("minipanel.py", "minitext.py", "trayicons.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            for word in ("subprocess", "open(", "import os", "winreg", "import gpu", "import sensors",
                         "import readers", "import winperf"):
                self.assertNotIn(word, src, f"{name}: {word}")

    def test_copied_not_imported(self):
        for name in ("minipanel.py", "minitext.py", "trayicons.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            self.assertNotIn("from hub", src)
            self.assertNotIn("import hub", src)


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
