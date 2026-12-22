"""Step 9: the in-game overlay.

    python tests\\test_step9.py            everything (about 3 s; briefly shows the overlay in screen corners and
                                           registers an unusual hotkey on a test tray window)
    python tests\\test_step9.py --quick    no real windows or hotkeys

Writes only to a temp folder, never to data\\. Nothing here reads or loads the hardware: the overlay is fed
made-up snapshots (readers.demo_snapshot), and no game is started (games are fake events).
"""
import collections
import ctypes
import os
import queue
import re
import shutil
import sys
import tempfile
import time
import unittest
import uuid
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantage import core, games, hotkeys, minitext, readers, settings, uiwin  # noqa: E402

QUICK = "--quick" in sys.argv
UI = os.path.join(ROOT, "vantage", "ui")
ALL = list(settings.OVERLAY_ITEMS)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def demo(playing=True):
    return readers.demo_snapshot(1000.0, playing=playing)


def values(**over):
    return dict(settings.clean({}), **over)


def texts(rows):
    return [(label, "".join(t for t, _ in pieces)) for _, label, pieces in rows]


# ------------------------------------------------------------------ settings and hotkey
class TestSettings(unittest.TestCase):
    def test_defaults_match_the_mockup(self):
        d = settings.DEFAULTS
        self.assertEqual((d["overlay_corner"], d["overlay_size"], d["overlay_bg"], d["overlay_items"], d["overlay_auto"]),
                         ("top-right", "m", "see", ["fps", "low", "cpu", "gpu"], True))
        self.assertEqual(settings.CHOICES["overlay_bg"], ("box", "see", "bare"))
        self.assertEqual(settings.CHOICES["overlay_corner"], ("top-left", "top-right", "bottom-left", "bottom-right"))
        for key in ("overlay_corner", "overlay_size", "overlay_bg", "overlay_items", "overlay_auto"):
            self.assertIn(key, settings.EDITABLE)
        self.assertNotIn("overlay_auto", settings.BOOLS, "on the Overlay screen, not on Settings")

    def test_items(self):
        self.assertEqual(settings.check("overlay_items", "clock,fps, vram"), ["fps", "vram", "clock"], "fixed order")
        self.assertEqual(settings.check("overlay_items", ["low", "low"]), ["low"])
        self.assertEqual(settings.check("overlay_items", ""), [], "nothing chosen is allowed")
        for odd in ("fps,ram", 5, None, [1], "gpu;cpu"):
            with self.assertRaises(ValueError, msg=odd):
                settings.check("overlay_items", odd)
        self.assertEqual(settings.clean({"overlay_items": "junk"})["overlay_items"], ["fps", "low", "cpu", "gpu"])
        self.assertLessEqual(len(",".join(ALL)), 40, "fits the window's 40-character setting value")

    def test_choices(self):
        self.assertEqual(settings.check("overlay_bg", "bare"), "bare")
        with self.assertRaises(ValueError):
            settings.check("overlay_bg", "glass")
        with self.assertRaises(ValueError):
            settings.check("overlay_corner", "middle")
        self.assertEqual(settings.clean({"overlay_size": "xl"})["overlay_size"], "m")

    def test_hotkey_is_active(self):
        self.assertGreaterEqual(hotkeys.BUILD_STEP, 9)
        self.assertEqual(hotkeys.ACTIVE, ("window", "overlay", "mini"))
        self.assertEqual(settings.DEFAULTS["hotkey_overlay"], "Ctrl+Alt+O")


# ------------------------------------------------------------------ the rows
class TestRows(unittest.TestCase):
    def test_like_the_mockup(self):
        rows = minitext.overlay_lines(demo(), values(overlay_items=ALL), t=time.mktime((2026, 12, 18, 21, 47, 0, 0, 0, -1)))
        self.assertEqual(texts(rows), [("FPS", "144"), ("1% LOW", "98"), ("CPU", "47°"), ("GPU", "52°"), ("GPU", "34%"),
                                       ("VRAM", "2.4 GB"), ("", "21:47")])
        self.assertEqual([r[0] for r in rows], ALL)
        self.assertTrue(all(k == "ink" for _, _, pieces in rows for _, k in pieces))

    def test_only_the_chosen_items_in_order(self):
        rows = minitext.overlay_lines(demo(), values(overlay_items=["clock", "fps"]))
        self.assertEqual([r[0] for r in rows], ["fps", "clock"])
        self.assertEqual(minitext.overlay_lines(demo(), values(overlay_items=[])), [])
        self.assertEqual(minitext.overlay_lines(demo(), {"overlay_items": "fps"}), [], "only a cleaned list counts")

    def test_no_game_and_missing_readings(self):
        rows = dict((r[0], r[2]) for r in minitext.overlay_lines(demo(playing=False), values(overlay_items=ALL)))
        self.assertEqual(rows["fps"], [("—", "dim")])
        self.assertEqual(rows["low"], [("—", "dim")])
        empty = dict((r[0], r[2]) for r in minitext.overlay_lines(None, values(overlay_items=ALL)))
        for item in ("fps", "low", "cpu", "gpu", "load", "vram"):
            self.assertEqual(empty[item], [("—", "dim")], item)
        snap = demo()
        snap["game"]["play"]["now"] = None  # the reader is starting: no frames yet
        rows = dict((r[0], r[2]) for r in minitext.overlay_lines(snap, values(overlay_items=ALL)))
        self.assertEqual((rows["fps"], rows["low"]), ([("—", "dim")], [("—", "dim")]))

    def test_fahrenheit_and_hot(self):
        rows = dict((r[0], r[2]) for r in minitext.overlay_lines(demo(), values(temp_unit="F")))
        self.assertEqual(rows["cpu"], [("117°", "ink")])
        rows = dict((r[0], r[2]) for r in minitext.overlay_lines(demo(), values(alert_gpu_temp=50)))
        self.assertEqual(rows["gpu"], [("52°", "hot")], "at its alert limit")
        rows = dict((r[0], r[2]) for r in minitext.overlay_lines(demo(), values(alert_gpu_temp=0)))
        self.assertEqual(rows["gpu"][0][1], "ink", "0 = no limit")


# ------------------------------------------------------------------ placement (no window)
class TestPlacement(unittest.TestCase):
    def test_corner_spot(self):
        from vantage.overlay import corner_spot
        area = (1920, 0, 3840, 1080)  # a second screen
        self.assertEqual(corner_spot(area, 100, 50, "top-left", 1.0), (1932, 12))
        self.assertEqual(corner_spot(area, 100, 50, "top-right", 1.0), (3728, 12))
        self.assertEqual(corner_spot(area, 100, 50, "bottom-left", 1.0), (1932, 1018))
        self.assertEqual(corner_spot(area, 100, 50, "bottom-right", 1.5), (3722, 1012))

    def test_look(self):
        from vantage import overlay
        self.assertEqual(overlay.clean_look("middle", "xl", "glass"), ("top-right", "m", "see"))
        self.assertEqual(overlay.SIZES, {"s": 11, "m": 13, "l": 16}, "the mockup's .sz-s / .sz-m / .sz-l")
        self.assertEqual([overlay.outline_width(overlay.SIZES[k], 1.0) for k in "sml"], [1, 1, 2])
        self.assertEqual(overlay.outline_width(13, 2.0), 3)
        self.assertEqual(set(overlay.ALPHA), {"box", "see"}, "numbers only has no box")
        self.assertEqual(overlay.ALPHA["see"], 140, "55 % like the mockup")


# ------------------------------------------------------------------ which screen (made-up windows on two screens)
MAIN, SECOND = (0, 0, 1920, 1080), (1920, 0, 4480, 1440)  # made-up screens, the second one bigger
GAME, OTHER = 500, 600  # process ids


class FakeWin32:
    """Stands in for win32gui, win32process and win32api in overlay.py. windows: hwnd -> a dict."""
    error = RuntimeError

    def __init__(self, windows, front=0):
        self.windows, self.front, self.enums = windows, front, 0

    def get(self, hwnd):
        if hwnd not in self.windows:
            raise self.error("no such window")
        return dict({"visible": True, "style": 0, "small": False, "rect": MAIN}, **self.windows[hwnd])

    def GetForegroundWindow(self):
        return self.front

    def IsWindowVisible(self, hwnd):
        return hwnd in self.windows and self.get(hwnd)["visible"]

    def GetWindowThreadProcessId(self, hwnd):
        return 1, self.get(hwnd)["pid"]

    def GetWindowLong(self, hwnd, index):
        return self.get(hwnd)["style"]

    def GetWindowRect(self, hwnd):
        return self.get(hwnd)["rect"]

    def IsIconic(self, hwnd):
        return self.get(hwnd)["small"]

    def EnumWindows(self, look, extra):
        self.enums += 1
        for hwnd in list(self.windows):
            look(hwnd, extra)

    def MonitorFromWindow(self, hwnd, flags):
        left = self.get(hwnd)["rect"][0]
        return None if left < 0 else SECOND if left >= 1920 else MAIN

    def MonitorFromPoint(self, point, flags):
        return MAIN

    def GetMonitorInfo(self, monitor):
        return {"Monitor": monitor}


class TestScreenChoice(unittest.TestCase):
    def use(self, windows, front=0, game=GAME):
        from vantage import overlay
        fake = FakeWin32(windows, front)
        for name in ("win32gui", "win32process", "win32api"):
            patcher = mock.patch.object(overlay, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(overlay, "dpi_at", lambda x, y: 96)
        patcher.start()
        self.addCleanup(patcher.stop)
        o = overlay.Overlay()
        o._game = game
        return fake, o

    def screen(self, o):
        o._find_screen()
        return o.area

    def test_the_games_screen_not_the_one_in_front(self):
        for mine, others in ((MAIN, SECOND), (SECOND, MAIN)):
            _, o = self.use({1: {"pid": GAME, "rect": mine}, 2: {"pid": OTHER, "rect": others}}, front=2)
            self.assertEqual(self.screen(o), mine)

    def test_no_game_uses_the_window_in_front(self):
        fake, o = self.use({1: {"pid": OTHER, "rect": SECOND}}, front=1, game=0)
        self.assertEqual(self.screen(o), SECOND, "as before: Vantage's window, when it is in front")
        fake.front = 0
        self.assertEqual(self.screen(o), MAIN, "nothing in front: the main screen")
        self.assertEqual(fake.enums, 0, "never looks through the windows without a game")

    def test_game_without_a_window_falls_back(self):
        _, o = self.use({1: {"pid": OTHER, "rect": SECOND}, 2: {"pid": GAME, "rect": MAIN, "visible": False}}, front=1)
        self.assertEqual(self.screen(o), SECOND)

    def test_which_of_the_games_windows(self):
        from vantage import overlay
        fake, _ = self.use({1: {"pid": GAME, "rect": (0, 0, 300, 200)}, 2: {"pid": GAME, "rect": SECOND},
                            3: {"pid": GAME, "rect": (0, 0, 5000, 5000), "style": 0x80},  # a tool window
                            4: {"pid": GAME, "rect": (0, 0, 4000, 4000), "small": True},
                            5: {"pid": OTHER, "rect": (0, 0, 6000, 6000)}}, front=5)
        self.assertEqual(overlay.game_window(GAME), 2, "the largest real one that isn't minimized")
        fake.front = 1
        self.assertEqual(overlay.game_window(GAME, known=2), 1, "its window in front wins")
        fake.front = 5
        enums = fake.enums
        self.assertEqual(overlay.game_window(GAME, known=2), 2)
        self.assertEqual(fake.enums, enums, "a known window costs no search")
        del fake.windows[2]  # the game made itself a new window
        self.assertEqual(overlay.game_window(GAME, known=2), 1)
        self.assertEqual(overlay.game_window(12345), 0)

    def test_follows_only_while_shown_and_only_to_another_screen(self):
        fake, o = self.use({1: {"pid": GAME, "rect": MAIN}}, front=1)
        o.area = MAIN
        laid = []
        o._layout = lambda fresh=False: laid.append(fresh)
        fake.windows[1]["rect"] = SECOND
        o._follow_game()
        self.assertEqual(laid, [], "hidden: nothing to do")
        o.visible = True
        o._follow_game()
        self.assertEqual(laid, [True])
        o.area = SECOND
        o._follow_game()
        fake.windows[1]["rect"] = (-32000, -32000, -31840, -31972)  # on no screen
        o._follow_game()
        fake.windows.clear()  # closing
        fake.front = 0
        o._follow_game()
        self.assertEqual(laid, [True], "stays where it is")


# ------------------------------------------------------------------ the core, with a fake overlay, tray and games
class FakeOverlay:
    made = []

    def __init__(self, corner, size, back, start_ok=True):
        self.args = (corner, size, back)
        self.calls = []
        self.rows = None
        self.start_ok = start_ok
        FakeOverlay.made.append(self)

    def start(self):
        return self.start_ok

    def show(self, on):
        self.calls.append(("show", on))

    def set_rows(self, rows):
        self.rows = rows
        self.calls.append(("rows",))

    def set_game(self, pid):
        self.calls.append(("game", pid))

    def set_look(self, *look):
        self.calls.append(("look",) + look)

    def stop(self):
        self.calls.append(("stop",))


class FakeTray:
    def __init__(self):
        self.actions = queue.Queue()
        self.alive = True
        self.window_open = False
        self.mini = None
        self.overlay = None

    def notify(self, *a, **k):
        return True

    def set_hotkeys(self, wanted):
        return {n: "off" if not t else "ok" for n, t in wanted.items()}

    def set_temps(self, temps):
        pass

    def stop(self):
        pass


class FakeReaders:
    switch = None

    def __init__(self):
        self.snap = demo()
        self.alerts = None

    def snapshot(self):
        return self.snap

    def stop(self):
        pass


class FakeGames:
    def __init__(self):
        self.events = queue.Queue()
        self.playing = None

    def pid(self):
        return self.playing


class TestCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "settings.json")
        FakeOverlay.made = []

    def make(self, saved=None, selftest=False, make_overlay=FakeOverlay):
        if saved:
            settings.save(saved, self.path)
        self.tray = FakeTray()
        c = core.Core(tray=self.tray, make_ui=lambda env: None, settings_path=self.path, selftest=selftest,
                      startup_folder=self.tmp, make_overlay=make_overlay)
        c.readers = None if selftest else FakeReaders()
        self.addCleanup(c.link.close)
        return c

    def test_made_with_the_saved_look(self):
        c = self.make({"overlay_corner": "bottom-left", "overlay_size": "l", "overlay_bg": "bare"})
        c.start_overlay()
        self.assertEqual(FakeOverlay.made[0].args, ("bottom-left", "l", "bare"))
        c._sync_mini(now=1.0)
        self.assertEqual(FakeOverlay.made[0].calls, [], "hidden until asked; the look was given when made")
        self.assertEqual(self.tray.overlay, {"shown": False, "hotkey": ""})

    def test_a_play_shows_it_and_its_end_hides_it(self):
        c = self.make()
        c.start_overlay()
        o = FakeOverlay.made[0]
        c.games = FakeGames()
        c.games.events.put(("started", "Demo Game"))
        c._pump_games()
        c._sync_mini(now=1.0)
        self.assertEqual(o.calls[-2:], [("rows",), ("show", True)])
        self.assertEqual(texts(o.rows), [("FPS", "144"), ("1% LOW", "98"), ("CPU", "47°"), ("GPU", "52°")])
        c._sync_mini(now=1.3)
        self.assertEqual(o.calls.count(("rows",)), 1, "rows once a second")
        c._sync_mini(now=2.1)
        self.assertEqual(o.calls.count(("rows",)), 2)
        c.games.events.put(("ended", "Demo Game"))
        c._pump_games()
        c._sync_mini(now=2.2)
        self.assertEqual(o.calls[-1], ("show", False))
        c._sync_mini(now=3.5)
        self.assertEqual(o.calls.count(("rows",)), 2, "no rows while hidden")

    def test_told_the_game_before_it_shows(self):
        c = self.make()
        c.start_overlay()
        o = FakeOverlay.made[0]
        c.on_hotkey("overlay")
        c._sync_mini(now=1.0)
        self.assertNotIn("game", [call[0] for call in o.calls], "no game: nothing to say")
        c.toggle_overlay()
        c._sync_mini(now=1.1)
        c.games = FakeGames()
        c.games.playing = 4321
        del o.calls[:]
        c.games.events.put(("started", "Demo Game"))  # shows by itself
        c._pump_games()
        c._sync_mini(now=1.2)
        self.assertEqual(o.calls, [("game", 4321), ("rows",), ("show", True)], "the game first, then shown")
        c.on_hotkey("overlay")
        c._sync_mini(now=1.3)
        c.handle("overlay_show", (True,))
        c._sync_mini(now=1.4)
        self.assertEqual([call for call in o.calls if call[0] == "game"], [("game", 4321)], "told once")
        c.games.playing = None
        c._sync_mini(now=1.5)
        self.assertEqual(o.calls[-1], ("game", None))

    def test_watcher_gives_the_games_pid(self):
        w = games.GameWatcher()
        self.assertIsNone(w.pid())
        w.play = {"pid": 77}
        self.assertEqual(w.pid(), 77)

    def test_auto_off_and_hotkey(self):
        c = self.make({"overlay_auto": False})
        c.start_overlay()
        o = FakeOverlay.made[0]
        c.games = FakeGames()
        c.games.events.put(("started", "Demo Game"))
        c._pump_games()
        c._sync_mini(now=1.0)
        self.assertNotIn(("show", True), o.calls, "auto is off")
        c.hotkey_state = {"overlay": "ok"}
        c.on_hotkey("overlay")
        c._sync_mini(now=1.1)
        self.assertEqual(o.calls[-1], ("show", True))
        self.assertEqual(self.tray.overlay, {"shown": True, "hotkey": "Ctrl+Alt+O"})
        c.actions.put(("overlay",))  # the tray menu
        c.toggle_overlay()
        c._sync_mini(now=1.2)
        self.assertEqual(o.calls[-1], ("show", False))

    def test_look_changes_from_the_window(self):
        c = self.make()
        c.start_overlay()
        o = FakeOverlay.made[0]
        for key, value in (("overlay_bg", "bare"), ("overlay_corner", "bottom-right"), ("overlay_size", "s")):
            self.assertTrue(c.handle("set_setting", (key, value))["ok"], key)
        self.assertTrue(c.handle("set_setting", ("overlay_items", "fps,clock"))["ok"])
        self.assertFalse(c.handle("set_setting", ("overlay_items", "fps,ram"))["ok"])
        c._sync_mini(now=1.0)
        self.assertEqual(o.calls, [("look", "bottom-right", "s", "bare")], "one new look")
        saved = settings.load(self.path)
        self.assertEqual((saved["overlay_bg"], saved["overlay_items"]), ("bare", ["fps", "clock"]))
        r = c.handle("overlay_show", (True,))
        self.assertTrue(r["ok"] and r["shown"])
        c._sync_mini(now=1.1)
        self.assertEqual([r[0] for r in o.rows], ["fps", "clock"])

    def test_view(self):
        c = self.make()
        v = c.handle("overlay", ())
        self.assertFalse(v["alive"])
        r = c.handle("overlay_show", (True,))
        self.assertFalse(r["ok"], "no overlay: nothing to show")
        c.start_overlay()
        v = c.handle("overlay", ())
        self.assertEqual([row[0] for row in v["rows"]], ALL, "every item's row, for the preview")
        self.assertEqual((v["corner"], v["size"], v["bg"], v["items"], v["auto"], v["shown"], v["alive"], v["playing"]),
                         ("top-right", "m", "see", ["fps", "low", "cpu", "gpu"], True, False, True, True))
        self.assertEqual(v["hotkey"], "Ctrl+Alt+O")
        self.assertFalse(c.handle("overlay_show", ("yes",))["ok"])
        import pickle
        pickle.dumps(v)

    def test_overlay_that_cannot_start(self):
        c = self.make(make_overlay=lambda *a: FakeOverlay(*a, start_ok=False))
        c.start_overlay()
        self.assertIsNone(c.overlay)
        c.on_hotkey("overlay")
        c._sync_mini(now=1.0)
        self.assertIsNone(self.tray.overlay, "not in the tray menu")
        c2 = self.make(make_overlay=lambda *a: 1 / 0)
        c2.start_overlay()
        self.assertIsNone(c2.overlay)

    def test_selftest_core_makes_none_and_shows_demo(self):
        c = self.make(selftest=True)
        c.start_overlay()
        self.assertEqual(FakeOverlay.made, [])
        v = c.handle("overlay", ())
        self.assertTrue(v["selftest"])
        self.assertEqual(v["rows"][0], ["fps", "FPS", [["144", "ink"]]])
        r = c.handle("overlay_show", (True,))
        self.assertFalse(r["ok"])
        self.assertFalse(c.handle("set_setting", ("overlay_bg", "bare"))["ok"])
        self.assertFalse(os.path.exists(self.path), "nothing saved")

    def test_close_stops_it(self):
        c = self.make()
        c.start_overlay()
        c.close()
        self.assertEqual(FakeOverlay.made[0].calls[-1], ("stop",))
        self.assertIsNone(c.overlay)

    def test_api(self):
        class Link:
            calls = []

            def call(self, name, *args):
                Link.calls.append((name, args))
                return {"ok": True}
        api = uiwin.Api(Link())
        api.overlay()
        api.overlay_show(1)
        self.assertEqual(Link.calls, [("overlay", ()), ("overlay_show", (True,))])


# ------------------------------------------------------------------ the real overlay window
@unittest.skipIf(QUICK, "--quick")
class TestRealOverlay(unittest.TestCase):
    def wait(self, test, secs=3):
        end = time.time() + secs
        while time.time() < end and not test():
            time.sleep(0.05)
        return test()

    def test_window_corners_and_backgrounds(self):
        import win32api
        import win32con
        import win32gui
        from vantage import overlay
        o = overlay.Overlay("top-right", "m", "see")
        try:
            self.assertTrue(o.start())
            o.set_rows(minitext.overlay_lines(demo(), values()))
            o.show(True)
            self.assertTrue(self.wait(lambda: o.paints and win32gui.IsWindowVisible(o.text_hwnd)))
            for hwnd in (o.text_hwnd, o.box_hwnd):
                ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
                self.assertTrue(ex & win32con.WS_EX_TOPMOST and ex & 0x08000000 and ex & win32con.WS_EX_TOOLWINDOW
                                and ex & 0x20 and ex & 0x80000, "on top, never activated, not in the taskbar, "
                                                                "click-through, layered")
                self.assertNotEqual(win32gui.GetForegroundWindow(), hwnd, "never takes the focus")
            self.assertEqual(win32gui.GetWindow(o.text_hwnd, win32con.GW_OWNER), o.box_hwnd, "kept above its box")
            self.assertTrue(win32gui.IsWindowVisible(o.box_hwnd), "see-through has a box")
            key, alpha, flags = win32gui.GetLayeredWindowAttributes(o.text_hwnd)
            look = o.theme["overlay"]
            self.assertEqual((key, flags), (win32api.RGB(*look["key"]), 1), "colour keyed")
            self.assertEqual(win32gui.GetLayeredWindowAttributes(o.box_hwnd)[1:], (140, 2), "55 % box")
            left, top, right, bottom = win32gui.GetWindowRect(o.text_hwnd)
            area = o.area
            m = round(overlay.MARGIN * o.scale)
            self.assertEqual((right, top), (area[2] - m, area[1] + m), "top right of its screen")
            self.assertEqual(win32gui.GetWindowRect(o.box_hwnd), (left, top, right, bottom))
            self.assertGreater(bottom - top, 4 * round(13 * overlay.LINE * o.scale) - 1, "four rows")

            o.set_look("bottom-left", "l", "bare")
            self.assertTrue(self.wait(lambda: o.rect and o.rect[0] == area[0] + m and not win32gui.IsWindowVisible(o.box_hwnd)))
            left, top, right, bottom = win32gui.GetWindowRect(o.text_hwnd)
            self.assertEqual((left, bottom), (area[0] + m, area[3] - m), "bottom left")
            w, h, px = o.capture()
            colours = collections.Counter(tuple(px[i + 2 - j] for j in range(3)) for i in range(0, len(px), 4))  # as RGB
            self.assertEqual(colours.most_common(1)[0][0], look["key"], "numbers only: see-through around the text")
            self.assertIn(look["outline"], colours, "black outline")
            self.assertIn(look["colours"]["ink"], colours, "white numbers")
            self.assertIn(look["label"]["bare"], colours, "light purple labels")
            # every pixel touching the see-through key is black or the key: the outline closes the text off
            touching = set()
            for y in range(h):
                for x in range(w):
                    i = 4 * (y * w + x)
                    if (px[i + 2], px[i + 1], px[i]) != look["key"]:
                        continue
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h:
                            j = 4 * (ny * w + nx)
                            touching.add((px[j + 2], px[j + 1], px[j]))
            self.assertLessEqual(touching, {look["key"], look["outline"]}, touching - {look["key"], look["outline"]})

            o.set_look("bottom-left", "s", "box")
            self.assertTrue(self.wait(lambda: win32gui.IsWindowVisible(o.box_hwnd)
                                      and win32gui.GetLayeredWindowAttributes(o.box_hwnd)[1] == 255))
            small = o.rect
            o.set_rows([])  # nothing chosen: nothing on screen
            self.assertTrue(self.wait(lambda: not win32gui.IsWindowVisible(o.text_hwnd)))
            o.set_rows(minitext.overlay_lines(demo(), values(overlay_items=ALL)))
            self.assertTrue(self.wait(lambda: win32gui.IsWindowVisible(o.text_hwnd) and o.rect and o.rect[3] > small[3]))
            o.show(False)
            self.assertTrue(self.wait(lambda: not win32gui.IsWindowVisible(o.text_hwnd)
                                      and not win32gui.IsWindowVisible(o.box_hwnd)))
        finally:
            o.stop()
        self.assertFalse(o._thread.is_alive())

    def test_follows_a_game_window_across_the_real_screens(self):
        """A small borderless window of this test's own process plays the game, on each screen in turn."""
        import win32api
        import win32con
        import win32gui
        from vantage import overlay
        screens = [tuple(rect) for _, _, rect in win32api.EnumDisplayMonitors()]
        if len(screens) < 2:
            self.skipTest("one screen")
        old = ctypes.windll.user32.SetThreadDpiAwarenessContext
        old.restype, old.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        before = old(overlay.PER_MONITOR_V2)
        screens = [tuple(rect) for _, _, rect in win32api.EnumDisplayMonitors()]
        game = win32gui.CreateWindowEx(0x08000000, "STATIC", "", win32con.WS_POPUP, 0, 0, 200, 100, 0, 0, 0, None)
        o = overlay.Overlay("top-right", "m", "see")

        def put(area):
            win32gui.SetWindowPos(game, win32con.HWND_BOTTOM, area[0] + 300, area[1] + 300, 200, 100,
                                  win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)

        def at(area):
            m = round(overlay.MARGIN * o.scale)
            return o.area == area and o.rect and (o.rect[0] + o.rect[2], o.rect[1]) == (area[2] - m, area[1] + m)
        try:
            self.assertTrue(o.start())
            o.set_rows(minitext.overlay_lines(demo(), values()))
            o.set_game(os.getpid())
            for area in screens:  # shown afresh (hotkey, tray, switch): on the game's screen each time
                put(area)
                o.show(True)
                self.assertTrue(self.wait(lambda: at(area)), (area, o.area, o.rect))
                o.show(False)
                self.assertTrue(self.wait(lambda: not o.on_screen))
            o.show(True)
            for area in screens:  # moved while it shows: follows within the 2 s timer
                put(area)
                self.assertTrue(self.wait(lambda: at(area) and win32gui.GetWindowRect(o.text_hwnd)[:2] == o.rect[:2], 4),
                                (area, o.area, o.rect))
        finally:
            o.stop()
            win32gui.DestroyWindow(game)
            old(before)

    def test_width_holds_while_digits_change(self):
        from vantage import overlay
        o = overlay.Overlay("top-left", "m", "see")
        try:
            self.assertTrue(o.start())
            rows = [("fps", "FPS", [("144", "ink")])]
            o.set_rows(rows)
            o.show(True)
            self.assertTrue(self.wait(lambda: o.rect is not None))
            wide = o.rect[2]
            o.set_rows([("fps", "FPS", [("9", "ink")])])
            time.sleep(0.3)
            self.assertEqual(o.rect[2], wide, "doesn't shrink while it shows")
            o.show(False)
            time.sleep(0.1)
            o.show(True)
            self.assertTrue(self.wait(lambda: o.rect is not None and o.rect[2] < wide), "measured afresh when shown again")
        finally:
            o.stop()


@unittest.skipIf(QUICK, "--quick")
class TestRealTray(unittest.TestCase):
    COMBO = "Ctrl+Alt+Shift+F21"

    def test_menu_and_hotkey(self):
        import win32gui
        from vantage.tray import Tray
        t = Tray(class_name=f"VantageTrayTest-{uuid.uuid4().hex[:8]}")
        try:
            self.assertTrue(t.start())
            menu, commands = t.build_menu()
            win32gui.DestroyMenu(menu)
            self.assertNotIn(("overlay",), commands.values(), "not without an overlay")
            t.overlay = {"shown": True, "hotkey": "Ctrl+Alt+O"}
            menu, commands = t.build_menu()
            win32gui.DestroyMenu(menu)
            self.assertIn(("overlay",), commands.values())
            got = t.set_hotkeys({"window": "", "overlay": self.COMBO, "mini": ""})
            self.assertEqual(got["overlay"], "ok", "registered from step 9")
        finally:
            t.stop()


# ------------------------------------------------------------------ the page
class TestPage(unittest.TestCase):
    def setUp(self):
        self.html, self.js = read(os.path.join(UI, "index.html")), read(os.path.join(UI, "app.js"))
        self.css = read(os.path.join(UI, "app.css"))
        a = self.html.index('data-screen="overlay"')
        self.section = self.html[a:self.html.index("</section>", a)]

    def test_overlay_screen_is_live(self):
        self.assertNotIn("Preview only", self.section)
        self.assertNotIn("step 9", self.section)
        self.assertNotIn("sample numbers", self.section)
        for id_ in ("ov-state", "ov-corner", "ov-contents", "ov-size", "ov-bg", "ov-preview", "ov-tag", "ov-show",
                    "ov-auto", "ov-hk", "ov-hk-note", "ov-note"):
            self.assertIn(f'id="{id_}"', self.section, id_)
        self.assertEqual(re.findall(r'data-item="(\w+)"', self.section), ALL)
        self.assertEqual(re.findall(r'data-corner="([\w-]+)"', self.section), list(settings.CHOICES["overlay_corner"]))
        self.assertEqual(re.findall(r'<button data-v="(\w+)"', self.section),
                         list(settings.CHOICES["overlay_size"]) + list(settings.CHOICES["overlay_bg"]))
        self.assertIn('data-v="bare">Numbers only', self.section)

    def test_page_talks_to_the_core(self):
        for call in ("api.overlay()", "api.overlay_show(", 'saveOverlay("overlay_corner"', 'saveOverlay("overlay_items"',
                     'saveOverlay("overlay_size"', 'saveOverlay("overlay_bg"', 'saveSetting("overlay_auto"'):
            self.assertIn(call, self.js, call)
        self.assertNotIn("OV_ROWS", self.js, "no sample numbers left")
        self.assertIn('const OV_ITEMS = ["fps", "low", "cpu", "gpu", "load", "vram", "clock"]', self.js)
        self.assertIn("esc(label)", self.js)
        self.assertIn("esc(t)", self.js)

    def test_numbers_only_css(self):
        bare = re.search(r"\.ov\.bare \{([^}]*)\}", self.css).group(1)
        self.assertIn("background: none", bare)
        self.assertIn("text-shadow", bare)

    def test_selftest_checks_the_overlay(self):
        self.assertIn("overlay preview rows", self.js)
        self.assertIn('overlay "Numbers only" has no background and outlined text', self.js)


# ------------------------------------------------------------------ read only
class TestReadOnly(unittest.TestCase):
    def test_overlay_only_draws(self):
        for name in ("overlay.py", "minitext.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            self.assertEqual(re.findall(r"nvml\w*Set\w*", src), [], name)
            for word in ("nvidia-smi", "powercfg", "schtasks", "subprocess", "open(", "import os", "winreg",
                         "import gpu", "import sensors", "import readers", "import winperf", "SetWindowsHookEx",
                         "CreateRemoteThread", "WriteProcessMemory"):
                self.assertNotIn(word, src, f"{name}: {word}")

    def test_copied_not_imported(self):
        src = read(os.path.join(ROOT, "vantage", "overlay.py"))
        self.assertNotIn("from hub", src)
        self.assertNotIn("import hub", src)


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
