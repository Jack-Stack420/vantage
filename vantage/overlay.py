"""The in-game overlay: a few numbers in a corner of the game's screen (rows from minitext.overlay_lines).
(Corner placement from an earlier monitor's overlay; drawing rewritten for the Overlay screen's mockup.)

A plain Windows window on its own thread (no web content next to a game), per-monitor DPI aware, always on
top, never takes the focus, and every click goes through it (it can't be dragged or right-clicked: the corner
is chosen on the Overlay screen). During a game (set_game) it sits in its corner of the screen the game's window
is on, whichever window is in front, and follows the game to another screen (looked at on the TOPMOST_EVERY timer, so
within 2 s). With no game: the screen of the window in front when it shows, or the main screen. Nothing here reads hardware: the core hands it rows with set_rows(), once a
second while it shows. True exclusive fullscreen covers any overlay; borderless and windowed games don't.

Look (the mockup's .ov): rows "LABEL value", semibold, text size S / M / L (11 / 13 / 16 px at 100 %), a rounded box,
12 px in from the screen's edges. Colours, font, corners and outline come from the theme (set_theme, themes.native).
Three backgrounds:
  box   the theme's overlay background with an edge, solid
  see   see-through: much the same at 55 %, the text itself stays solid
  bare  numbers only: no box at all, each letter outlined so it reads on any scene (and a thin ring in the glow's
        colour outside the outline, if the theme has an overlay glow: GDI can't blur)
Two windows do this without drawing pixel by pixel: the text window (colour keyed: every KEY pixel is see-through)
and, under it, the box window (one alpha for all of it). The text window is owned by the box window, so Windows
keeps it on top of the box. The KEY is a hair away from the outline's colour (black: 0,0,1), so the edge where the
outline is smoothed into the background stays clean.

Threads: the overlay's thread owns both windows and the fields it draws from. Other threads post messages to it
(show, set_look, stop) or hand it a copy of the rows under `_lock` (set_rows).
"""
import ctypes
import threading

import win32api
import win32con
import win32gui
import win32process

from . import themes
from .instance import _KEY
from .minipanel import PER_MONITOR_V2, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TRANSPARENT, covered, dpi_at, user32

TEXT_CLASS = f"VantageOverlay-{_KEY}"
BOX_CLASS = f"VantageOverlayBox-{_KEY}"
TITLE = "Vantage overlay"
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
SIZES = {"s": 11, "m": 13, "l": 16}  # font px at 100 %, the mockup's .sz-s / .sz-m / .sz-l
BACKS = ("box", "see", "bare")
LINE = 1.35  # line height, as the mockup's font: 600 13px/1.35
PADDING = {"box": (11, 8), "see": (11, 8), "bare": (6, 4)}  # (x, y) px at 100 %
GAP = 7  # between a label and its value
MARGIN = 12  # from the screen's edges
ALPHA = {"box": 255, "see": 140}  # solid, 55 %; numbers only has no box
TOPMOST_EVERY = 2000  # ms: whether another always-on-top window came up over it, and which screen the game is on
WM_SHOW, WM_LOOK, WM_ROWS, WM_CAPTURE, WM_GAME, WM_THEME = (win32con.WM_APP + n for n in (31, 32, 33, 34, 35, 36))
WM_DPICHANGED = 0x02E0
LWA_COLORKEY, LWA_ALPHA = 0x1, 0x2
ANTIALIASED_QUALITY = 4  # grey smoothing only: ClearType's coloured edges would show against the key
EX_STYLE = win32con.WS_EX_TOPMOST | win32con.WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT
SWP = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_NOOWNERZORDER

gdi32 = ctypes.windll.gdi32
gdi32.GetBitmapBits.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
_class_lock = threading.Lock()
_classes = {}


def rgb(colour):
    return win32api.RGB(*colour)


def corner_spot(area, w, h, corner, scale):
    """Top-left (x, y) of a w x h window in `corner` of `area` (left, top, right, bottom)."""
    left, top, right, bottom = area
    m = round(MARGIN * scale)
    x = left + m if corner.endswith("left") else right - w - m
    y = top + m if corner.startswith("top") else bottom - h - m
    return x, y


def outline_width(font_px, scale, token=2.0):
    """How far the outline reaches (numbers only). `token`: the theme's ovOutlineW, the whole stroke's width, half of
    it outside the letter; 2 gives 1 px at S and M, 2 px at L (100 %)."""
    return max(1, round(scale * font_px / 10 * token / 2))


def ring_offsets(ring):
    """Where copies of the text go to make an outline `ring` px wide."""
    return [(dx, dy) for dx in range(-ring, ring + 1) for dy in range(-ring, ring + 1)
            if (dx or dy) and dx * dx + dy * dy <= ring * ring + 1]


def clean_look(corner, size, back):
    return (corner if corner in CORNERS else "top-right", size if size in SIZES else "m",
            back if back in BACKS else "see")


def _is_window_of(hwnd, pid):
    """A visible, ordinary window (no tool window) of process `pid`."""
    try:
        return bool(hwnd and win32gui.IsWindowVisible(hwnd)
                    and win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                    and not win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOOLWINDOW)
    except win32gui.error:  # it closed meanwhile
        return False


def game_window(pid, known=0):
    """The game's window: the one in front if it is the game's, else `known` (the last answer) while it is still
    there, else the game's largest (one that isn't minimized first). 0 if it has none. Only the last case looks
    through all windows."""
    front = win32gui.GetForegroundWindow()
    for hwnd in (front, known):
        if _is_window_of(hwnd, pid):
            return hwnd
    found = []

    def look(hwnd, _):
        if _is_window_of(hwnd, pid):
            try:
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                found.append((not win32gui.IsIconic(hwnd), (right - left) * (bottom - top), hwnd))
            except win32gui.error:
                pass
        return True
    win32gui.EnumWindows(look, None)
    return max(found)[2] if found else 0


def screen_of(hwnd):
    """(left, top, right, bottom) of the screen most of the window is on, or None if it is gone or on none."""
    try:
        monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONULL) if hwnd else None
        return tuple(win32api.GetMonitorInfo(monitor)["Monitor"]) if monitor else None
    except win32api.error:
        return None


def main_screen():
    return tuple(win32api.GetMonitorInfo(win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY))["Monitor"])


class Overlay:
    def __init__(self, corner="top-right", size="m", back="see"):
        self.look = clean_look(corner, size, back)
        self.theme = themes.native(themes.DEFAULT)  # replaced whole, never changed in place
        self.text_hwnd = self.box_hwnd = 0
        self.visible = False  # asked to show (it stays hidden while it has no rows)
        self.on_screen = False  # really showing now
        self.scale = 1.0
        self.area = None  # the screen it sits on (left, top, right, bottom)
        self.rect = None  # where it is: (x, y, w, h)
        self._game = 0  # the running game's process id (0: no game)
        self._game_hwnd = 0  # its window, as last found
        self.paints = 0  # for tests: how often the text was drawn
        self.box_paints = 0  # and its box
        self.raises = 0  # and how often both were brought to the front
        self._rows = []
        self._shown_look = None  # the look it was laid out for
        self._box_drawn = None  # what the box on screen was drawn for: (theme, background, w, h)
        self._width = 0  # widest it has been since it showed (so the box doesn't twitch as digits change)
        self._font = None
        self._font_key = None
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._captured = threading.Event()
        self._capture = None
        self._thread = threading.Thread(target=self._run, daemon=True, name="overlay")

    # ---- from other threads
    def start(self):
        """True once both windows exist (hidden)."""
        self._thread.start()
        self._ready.wait(5)
        return bool(self.text_hwnd and self.box_hwnd)

    def show(self, on):
        self._post(WM_SHOW, int(bool(on)))

    def set_look(self, corner, size, back):
        with self._lock:
            self.look = clean_look(corner, size, back)
        self._post(WM_LOOK, 0)

    def set_theme(self, theme):
        """Draw it in this theme (an id from themes.txt) from now on."""
        with self._lock:
            self.theme = themes.native(theme)
        self._post(WM_THEME, 0)

    def set_game(self, pid):
        """The running game's process id (its window's screen is used), or None: no game."""
        self._post(WM_GAME, int(pid or 0))

    def set_rows(self, rows):
        """rows: [(item, label, [(text, kind), ...]), ...] from minitext.overlay_lines."""
        rows = [(str(item), str(label), [(str(t), str(k)) for t, k in pieces]) for item, label, pieces in rows]
        with self._lock:
            changed = rows != self._rows
            self._rows = rows
        if changed:
            self._post(WM_ROWS, 0)

    def capture(self, timeout=3):
        """For tests: (w, h, BGRA bytes) of the text window as drawn now, with the box under it where there is
        one, or None."""
        self._captured.clear()
        self._post(WM_CAPTURE, 0)
        return self._capture if self._captured.wait(timeout) else None

    def stop(self):
        if self.box_hwnd:
            self._post(win32con.WM_CLOSE, 0)
        if self._thread.ident:
            self._thread.join(timeout=3)

    def _post(self, msg, wparam):
        if self.text_hwnd:
            try:
                win32gui.PostMessage(self.text_hwnd, msg, wparam, 0)
            except win32gui.error:
                pass

    # ---- the overlay's thread
    def _run(self):
        try:
            user32.SetThreadDpiAwarenessContext(PER_MONITOR_V2)  # windows made on this thread only
            hinst = win32api.GetModuleHandle(None)
            box = win32gui.CreateWindowEx(EX_STYLE, _register(BOX_CLASS, hinst), TITLE, win32con.WS_POPUP,
                                          0, 0, 1, 1, 0, 0, hinst, None)
            _windows[box] = self
            self.box_hwnd = box
            text = win32gui.CreateWindowEx(EX_STYLE, _register(TEXT_CLASS, hinst), TITLE, win32con.WS_POPUP,
                                           0, 0, 1, 1, box, 0, hinst, None)  # owned by the box: always above it
            _windows[text] = self
            self.text_hwnd = text
            self._set_key()
            self._box_alpha()
            user32.SetTimer(text, 1, TOPMOST_EVERY, None)
        except Exception:
            self.text_hwnd = self.box_hwnd = 0
        self._ready.set()
        if self.text_hwnd:
            win32gui.PumpMessages()

    def _set_key(self):
        win32gui.SetLayeredWindowAttributes(self.text_hwnd, rgb(self.theme["overlay"]["key"]), 255, LWA_COLORKEY)

    def _box_alpha(self):
        back = self.look[2]
        if back in ALPHA:
            win32gui.SetLayeredWindowAttributes(self.box_hwnd, 0, ALPHA[back], LWA_ALPHA)

    def _corner(self):
        """The box's corner rounding, as a diameter in screen pixels (0: square)."""
        return 2 * round(self.theme["small_radius"] * self.scale)

    def _font_px(self):
        return SIZES[self.look[1]]

    def _make_font(self):
        face, weight = themes.gdi_face(self.theme["face"], 600)
        key = (self.look[1], self.scale, face)
        if key == self._font_key and self._font:
            return
        lf = win32gui.LOGFONT()
        lf.lfHeight = -round(self._font_px() * self.scale)
        lf.lfWeight = weight
        lf.lfQuality = ANTIALIASED_QUALITY
        lf.lfFaceName = face
        old, self._font, self._font_key = self._font, win32gui.CreateFontIndirect(lf), key
        if old:
            win32gui.DeleteObject(old)

    def _find_screen(self):
        """The screen of the game's window, else of the window in front, else the main one; and its scaling."""
        self.area = self._game_screen() or screen_of(win32gui.GetForegroundWindow()) or main_screen()
        self.scale = dpi_at(self.area[0] + 8, self.area[1] + 8) / 96

    def _game_screen(self):
        """The screen the game's window is on, or None (no game, or it has no window now)."""
        if not self._game:
            return None
        self._game_hwnd = game_window(self._game, self._game_hwnd)
        return screen_of(self._game_hwnd)

    def _follow_game(self):
        """While it shows: move to the game's screen if that is another one."""
        if self.visible:
            area = self._game_screen()
            if area and area != self.area:
                self._layout(fresh=True)

    def _measure(self, rows):
        """(w, h) for these rows at the current look and scale."""
        s = self.scale
        pad_x, pad_y = (round(v * s) for v in PADDING[self.look[2]])
        line = round(self._font_px() * LINE * s)
        hdc = win32gui.GetDC(0)
        try:
            old = win32gui.SelectObject(hdc, self._font)
            widest = 0
            for _, label, pieces in rows:
                w = win32gui.GetTextExtentPoint32(hdc, label)[0] + round(GAP * s) if label else 0
                w += sum(win32gui.GetTextExtentPoint32(hdc, t)[0] for t, _ in pieces)
                widest = max(widest, w)
            win32gui.SelectObject(hdc, old)
        finally:
            win32gui.ReleaseDC(0, hdc)
        return widest + 2 * pad_x, line * len(rows) + 2 * pad_y

    def _layout(self, fresh=False):
        """Size and place both windows for the rows; show them if asked and there is something to show."""
        with self._lock:
            rows = list(self._rows)
            look = self.look
        if fresh or self.area is None or look != self._shown_look:
            if fresh or self.area is None:
                self._find_screen()
            self._shown_look = look
            self._width = 0
            self._box_alpha()
        self._make_font()
        if not (self.visible and rows):
            self._hide_windows()
            return
        w, h = self._measure(rows)
        self._width = w = max(w, self._width)
        x, y = corner_spot(self.area, w, h, look[0], self.scale)
        new = (x, y, w, h)
        if new != self.rect:
            self.rect = new
            d = self._corner()
            win32gui.SetWindowRgn(self.box_hwnd, win32gui.CreateRoundRectRgn(0, 0, w + 1, h + 1, d, d), False)
            flags = win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER | win32con.SWP_NOOWNERZORDER
            for hwnd in (self.box_hwnd, self.text_hwnd):
                win32gui.SetWindowPos(hwnd, 0, x, y, w, h, flags)
        # only what changed is touched: new digits draw the text window again and nothing else
        boxed = look[2] in ALPHA
        drawn = (self.theme, look[2], w, h)
        fresh_windows = not self.on_screen
        if boxed and (drawn != self._box_drawn or not win32gui.IsWindowVisible(self.box_hwnd)):
            self._box_drawn = drawn
            win32gui.ShowWindow(self.box_hwnd, win32con.SW_SHOWNOACTIVATE)
            self._redraw(self.box_hwnd)
            fresh_windows = True
        elif not boxed and win32gui.IsWindowVisible(self.box_hwnd):
            win32gui.ShowWindow(self.box_hwnd, win32con.SW_HIDE)
        if not win32gui.IsWindowVisible(self.text_hwnd):
            win32gui.ShowWindow(self.text_hwnd, win32con.SW_SHOWNOACTIVATE)
        self._redraw(self.text_hwnd)
        if fresh_windows:
            self._raise()
        self.on_screen = True

    @staticmethod
    def _redraw(hwnd):
        """Draw it now, not when the thread next has nothing to do."""
        win32gui.InvalidateRect(hwnd, None, False)
        win32gui.UpdateWindow(hwnd)

    def _raise(self):
        """Both to the front, the text first and its box right under it. The other way round (or the box to the very
        front) the box lies over the text for a moment, which shows as the numbers blinking."""
        self.raises += 1
        win32gui.SetWindowPos(self.text_hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, SWP)
        win32gui.SetWindowPos(self.box_hwnd, self.text_hwnd, 0, 0, 0, 0, SWP)

    def _hide_windows(self):
        for hwnd in (self.text_hwnd, self.box_hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
        self.on_screen = False
        self.rect = None

    def _proc(self, hwnd, msg, wparam, lparam):
        if msg == win32con.WM_PAINT:
            self._paint(hwnd)
            return 0
        if msg == win32con.WM_MOUSEACTIVATE:
            return 3  # MA_NOACTIVATE
        if msg == win32con.WM_NCHITTEST:
            return -1  # HTTRANSPARENT: clicks go to what is behind
        if hwnd != self.text_hwnd:  # the box only paints; everything else is the text window's
            if msg == win32con.WM_DESTROY:
                _windows.pop(hwnd, None)
                win32gui.PostQuitMessage(0)
                return 0
            return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)
        if msg == WM_SHOW:
            self.visible = bool(wparam)
            self._layout(fresh=self.visible)
            return 0
        if msg in (WM_LOOK, WM_ROWS):
            if self.visible:
                self._layout()
            return 0
        if msg == WM_THEME:
            self._set_key()
            self._width = 0  # another font
            self.rect = None  # and other corners
            if self.visible:
                self._layout()
            return 0
        if msg == WM_GAME:
            if wparam != self._game:
                self._game, self._game_hwnd = wparam, 0
                self._follow_game()  # a game ending leaves it where it is
            return 0
        if msg == WM_CAPTURE:
            try:
                self._capture = self._grab()
            finally:
                self._captured.set()
            return 0
        if msg == win32con.WM_TIMER:
            self._follow_game()
            if self.on_screen and covered(self.text_hwnd):
                self._raise()
            return 0
        if msg in (win32con.WM_DISPLAYCHANGE, WM_DPICHANGED):  # screens changed: find its corner again
            if self.visible:
                self._layout(fresh=True)
            return 0
        if msg == win32con.WM_CLOSE:
            win32gui.DestroyWindow(self.box_hwnd)  # destroys the text window it owns too
            return 0
        if msg == win32con.WM_DESTROY:
            _windows.pop(hwnd, None)
            if self._font:
                win32gui.DeleteObject(self._font)
                self._font = None
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    # ---- drawing (the overlay's thread)
    def _draw_box(self, dc, w, h, back):
        fill, edge = self.theme["overlay"]["box"][back]
        d = self._corner()
        border = max(1, round(self.scale))
        brushes = [win32gui.CreateSolidBrush(rgb(c)) for c in (fill, edge)]
        outer = win32gui.CreateRoundRectRgn(0, 0, w + 1, h + 1, d, d)
        inner = win32gui.CreateRoundRectRgn(border, border, w - border + 1, h - border + 1,
                                            *[max(2, d - 2 * border) if d else 0] * 2)
        win32gui.FillRect(dc, (0, 0, w, h), brushes[0])
        win32gui.FillRgn(dc, outer, brushes[1])
        win32gui.FillRgn(dc, inner, brushes[0])
        for obj in brushes + [outer, inner]:
            win32gui.DeleteObject(obj)

    def _draw_text(self, dc, w, h, rows, back, behind=None):
        """The rows on `behind` (a colour), or on the KEY colour."""
        look = self.theme["overlay"]
        brush = win32gui.CreateSolidBrush(rgb(behind or look["key"]))
        win32gui.FillRect(dc, (0, 0, w, h), brush)
        win32gui.DeleteObject(brush)
        win32gui.SetBkMode(dc, win32con.TRANSPARENT)
        old = win32gui.SelectObject(dc, self._font)
        s = self.scale
        pad_x, pad_y = (round(v * s) for v in PADDING[back])
        line = round(self._font_px() * LINE * s)
        under = []  # (colour, offsets) drawn before the text: the glow's ring, then the outline
        if back == "bare":
            ring = outline_width(self._font_px(), s, look["outline_w"])
            if look["halo"]:
                under.append((look["halo"], ring_offsets(ring + 1)))
            under.append((look["outline"], ring_offsets(ring)))
        flags = win32con.DT_SINGLELINE | win32con.DT_VCENTER | win32con.DT_NOPREFIX | win32con.DT_LEFT
        for i, (_, label, pieces) in enumerate(rows):
            y0 = pad_y + i * line
            x = pad_x
            colours = look["colours"]
            parts = ([(label, look["label"][back])] if label else []) + [(t, colours.get(k, colours["ink"])) for t, k in pieces]
            spots = []
            for n, (text, colour) in enumerate(parts):
                spots.append((text, colour, x))
                x += win32gui.GetTextExtentPoint32(dc, text)[0] + (round(GAP * s) if label and n == 0 else 0)
            for text, colour, x in spots:
                for shade, offsets in under:
                    win32gui.SetTextColor(dc, rgb(shade))
                    for dx, dy in offsets:
                        win32gui.DrawText(dc, text, -1, (x + dx, y0 + dy, w, y0 + line + dy), flags)
                win32gui.SetTextColor(dc, rgb(colour))
                win32gui.DrawText(dc, text, -1, (x, y0, w, y0 + line), flags)
        win32gui.SelectObject(dc, old)

    def _paint(self, hwnd):
        hdc, ps = win32gui.BeginPaint(hwnd)
        try:
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            w, h = right - left, bottom - top
            if w <= 0 or h <= 0 or not self._font:
                return
            mem = win32gui.CreateCompatibleDC(hdc)
            bitmap = win32gui.CreateCompatibleBitmap(hdc, w, h)
            old = win32gui.SelectObject(mem, bitmap)
            back = self._shown_look[2] if self._shown_look else self.look[2]
            if hwnd == self.box_hwnd:
                if back in ALPHA:
                    self._draw_box(mem, w, h, back)
                    self.box_paints += 1
            else:
                with self._lock:
                    rows = list(self._rows)
                self._draw_text(mem, w, h, rows, back)
                self.paints += 1
            win32gui.BitBlt(hdc, 0, 0, w, h, mem, 0, 0, win32con.SRCCOPY)
            win32gui.SelectObject(mem, old)
            win32gui.DeleteObject(bitmap)
            win32gui.DeleteDC(mem)
        finally:
            win32gui.EndPaint(hwnd, ps)

    def _grab(self):
        """(w, h, BGRA bytes): what the text window draws, KEY pixels left as they are (tests)."""
        if not self.rect or not self._font:
            return None
        _, _, w, h = self.rect
        with self._lock:
            rows = list(self._rows)
        back = self._shown_look[2]
        screen = win32gui.GetDC(0)
        mem = win32gui.CreateCompatibleDC(screen)
        bitmap = win32gui.CreateCompatibleBitmap(screen, w, h)
        old = win32gui.SelectObject(mem, bitmap)
        try:
            self._draw_text(mem, w, h, rows, back)
            buf = ctypes.create_string_buffer(w * h * 4)
            got = gdi32.GetBitmapBits(int(bitmap), len(buf), buf)
            return (w, h, buf.raw) if got == len(buf) else None
        finally:
            win32gui.SelectObject(mem, old)
            win32gui.DeleteObject(bitmap)
            win32gui.DeleteDC(mem)
            win32gui.ReleaseDC(0, screen)


_windows = {}  # hwnd -> Overlay (both of its windows)


def _register(name, hinst):
    with _class_lock:
        if name not in _classes:
            wc = win32gui.WNDCLASS()
            wc.hInstance = hinst
            wc.lpszClassName = name
            wc.hCursor = win32gui.LoadCursor(0, win32con.IDC_ARROW)
            wc.lpfnWndProc = _dispatch
            _classes[name] = win32gui.RegisterClass(wc)
        return _classes[name]


def _dispatch(hwnd, msg, wparam, lparam):
    overlay = _windows.get(hwnd)
    if overlay is None:
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)
    try:
        return overlay._proc(hwnd, msg, wparam, lparam)
    except Exception:
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)
