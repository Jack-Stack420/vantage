"""The process with the overlay and the mini panel (`vantage.py --panels`); panels.py starts it and tells it what to show.

On Wayland a program can't place its own window or keep it above others: GNOME ignores both. Through XWayland, which GNOME has for
older programs, it can: a popup window there stays above all others, fullscreen games too, where it was put, never takes the focus and
lets clicks through. So these two windows ask for X11 first (GDK_BACKEND=x11,wayland). Nothing is loaded into a game or drawn by it.
A popup, not an ordinary window kept above (set_keep_above): GNOME 46 gives a new window no focus if it overlaps one of those, so a game
started while a panel shows would not get the keys. GNOME doesn't move popups either, so dragging is done here. Without
XWayland the mini panel is an ordinary window the user can move and pin (Always on Top in its title bar's menu), and there is no overlay.
Seen in GNOME 46 (tests/test_step25.py).

The same rules as in window.py: GTK's thread waits for nothing but GTK, input is read on a thread of its own and comes back through
on_gtk() at normal priority. Colours, font and corners come from the theme (themes.native).
"""
import ctypes
import json
import os
import sys
import threading

from .. import NAME, themes
from . import watchdog
from .window import APP_ID, on_gtk

MINI_W, ROW, PAD_X, PAD_Y, FONT = 250, 22, 14, 10, 13  # as ../minipanel.py
SIZES = {"s": 11, "m": 13, "l": 16}  # as ../overlay.py, like the four below
PADDING = {"box": (11, 8), "see": (11, 8), "bare": (6, 4)}
LINE, GAP, MARGIN = 1.35, 7, 12
SEE = 0.55
MINI_MARGIN = 16


def css_colour(colour, alpha=1.0):
    return f"rgba({colour[0]},{colour[1]},{colour[2]},{alpha:g})"


def ring(colour, width):
    """text-shadow steps that draw an outline `width` px wide."""
    return [f"{x}px {y}px {css_colour(colour)}" for x in range(-width, width + 1) for y in range(-width, width + 1)
            if (x or y) and x * x + y * y <= width * width + 1]


def css(theme, plain_font, size="m", back="see"):
    """The style of both windows. plain_font: the desktop's own, for a theme whose font isn't bundled."""
    look = themes.native(theme)
    mini, over = look["mini"], look["overlay"]
    font = f'font-family: "{look["face"]}", "{plain_font}", sans-serif; font-weight: 600; transition: none;'
    px = SIZES.get(size, SIZES["m"])
    x, y = PADDING.get(back, PADDING["see"])
    shadow = "none"
    if back == "bare":
        box = "background-color: transparent; border: 0;"
        width = max(1, round(px / 10 * over["outline_w"] / 2))
        shadow = ", ".join(ring(over["outline"], width) + (ring(over["halo"], width + 1) if over["halo"] else []))
    else:
        fill, edge = over["box"][back]
        alpha = SEE if back == "see" else 1
        box = f"background-color: {css_colour(fill, alpha)}; border: 1px solid {css_colour(edge, alpha)};"
    return (f"window.vantage-mini {{ background-color: {css_colour(mini['back'])}; border: 1px solid {css_colour(mini['edge'])}; "
            f"border-radius: {look['panel_radius']:g}px; box-shadow: none; transition: none; }}\n"
            f"window.vantage-mini > box {{ padding: {PAD_Y}px {PAD_X}px; }}\n"
            f"window.vantage-mini label {{ font-size: {FONT}px; {font} }}\n"
            f"window.vantage-overlay {{ {box} border-radius: {look['small_radius']:g}px; box-shadow: none; transition: none; }}\n"
            f"window.vantage-overlay > box {{ padding: {y}px {x}px; }}\n"
            f"window.vantage-overlay label {{ font-size: {px}px; {font} text-shadow: {shadow}; }}\n")


def markup(pieces, colours):
    from gi.repository import GLib
    return "".join(f'<span foreground="{themes.hexed(colours.get(kind, colours["ink"]))}">{GLib.markup_escape_text(str(text))}</span>'
                   for text, kind in pieces)


def corner_spot(area, w, h, corner):
    """(x, y) of a w x h window in a corner of area (x, y, width, height)."""
    left, top, width, height = area
    return (left + MARGIN if corner.endswith("left") else left + width - w - MARGIN,
            top + MARGIN if corner.startswith("top") else top + height - h - MARGIN)


def bundled_fonts():
    """Make the theme fonts known to this process only; nothing is installed. Before GTK draws its first text."""
    try:
        library = ctypes.CDLL("libfontconfig.so.1")
        library.FcConfigAppFontAddFile.argtypes = (ctypes.c_void_p, ctypes.c_char_p)
        for files in themes.font_files().values():
            for name in files:
                library.FcConfigAppFontAddFile(None, os.path.join(themes.FONTS, name).encode())
    except (OSError, AttributeError):
        pass  # the desktop's own font then


def click_through(window, on):
    """Clicks go to what is below the window, or not. Only once the window is shown: showing it takes this back. GNOME sees a change
    with the next picture of the window, so it is drawn again. PyGObject needs an extra package for this call, so it is made directly."""
    try:
        gtk, cairo = ctypes.CDLL("libgtk-3.so.0"), ctypes.CDLL("libcairo.so.2")
        cairo.cairo_region_create.restype = ctypes.c_void_p
        gtk.gtk_widget_input_shape_combine_region.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        cairo.cairo_region_destroy.argtypes = (ctypes.c_void_p,)
        nothing = cairo.cairo_region_create() if on else None
        gtk.gtk_widget_input_shape_combine_region(hash(window), nothing)  # hash(): the C object's address
        if nothing:
            cairo.cairo_region_destroy(nothing)
        window.queue_draw()
        return True
    except (OSError, AttributeError):
        return False


class Windows:
    def __init__(self, say, backend):
        """say(dict): to the core. backend: "x11" or "wayland"."""
        from gi.repository import Gtk
        self.say, self.backend = say, backend
        self.state = {}
        self.mini = self.overlay = None
        self._css, self._provider = None, Gtk.CssProvider()
        self._drag = None  # while the mini panel is dragged: where on it the pointer holds it
        self._through = False  # clicks go through the mini panel now
        self._ghost = None  # and the copy of it that follows the pointer
        name = Gtk.Settings.get_default().get_property("gtk-font-name") or "Sans 11"
        self._font = name.rsplit(" ", 1)[0].replace('"', "").split(",")[0]

    # ---- making them
    def _window(self, kind, title):
        from gi.repository import Gtk
        w = Gtk.Window(type=Gtk.WindowType.POPUP if self.backend == "x11" else Gtk.WindowType.TOPLEVEL)
        w.set_title(title)
        w.get_style_context().add_class(kind)
        w.set_resizable(False)
        w.set_accept_focus(False)
        w.set_focus_on_map(False)
        if self.backend == "x11":
            seen = w.get_screen().get_rgba_visual()
            if seen is not None:
                w.set_visual(seen)
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        rows.show()
        w.add(rows)
        return w

    def _fill(self, window, rows, height, gap, stretch, colours, label_colour):
        from gi.repository import Gtk
        box = window.get_child()
        lines = box.get_children()
        if len(lines) != len(rows):
            for line in lines:
                line.destroy()
            lines = []
            for _ in rows:
                line = Gtk.Box(spacing=gap)
                line.parts = Gtk.Label(xalign=0), Gtk.Label(xalign=0)
                line.pack_start(line.parts[0], False, False, 0)
                (line.pack_end if stretch else line.pack_start)(line.parts[1], False, False, 0)
                line.set_size_request(-1, height)
                line.show_all()
                box.pack_start(line, False, False, 0)
                lines.append(line)
        for line, (label, pieces) in zip(lines, rows):
            left, right = line.parts
            line.set_size_request(-1, height)
            for part, text in ((left, markup([(label, "label")], {"label": label_colour, "ink": label_colour})), (right, markup(pieces, colours))):
                if part.get_label() != text:
                    part.set_markup(text)
            left.set_visible(bool(label))

    # ---- what the core says
    def update(self, state):
        from gi.repository import Gdk, Gtk
        self.state = state
        look, over, mini = themes.native(state["theme"]), state["overlay"], state["mini"]
        text = css(state["theme"], self._font, over.get("size"), over.get("back"))
        if text != self._css:
            if self._css is None:
                Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self._provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)
            self._provider.load_from_data(text.encode())
            self._css = text
        self._update_mini(mini, look["mini"])
        if self.backend == "x11":
            self._update_overlay(over, look["overlay"])

    def _update_mini(self, state, look):
        if not state["show"]:
            self._end_drag()
            if self.mini is not None:
                self.mini.destroy()
                self.mini, self._through = None, False
            return
        from gi.repository import Gdk
        new = self.mini is None
        if new:
            w = self.mini = self._window("vantage-mini", f"{NAME} mini panel")
            w.get_child().set_size_request(MINI_W, -1)
            w.connect("delete-event", self._closed)
            w.connect("button-press-event", self._pressed)
            w.connect("motion-notify-event", self._moved)
            w.connect("button-release-event", self._released)
            w.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.BUTTON1_MOTION_MASK)
        self._fill(self.mini, state.get("rows") or [], ROW, 12, True, look["colours"], look["colours"]["label"])
        if self._ghost is None:
            self.mini.set_opacity(state["opacity"] / 100)
        if new:
            if self.backend == "x11":
                self.mini.move(*self._mini_spot(state))
            self.mini.show()
        through = state["through"] and self.backend == "x11"
        if through != self._through:
            click_through(self.mini, through)
            self._through = through

    def _mini_spot(self, state):
        """Where it was, if that is still on a screen, else top right of the main one."""
        size = self.mini.get_preferred_size()[1]
        x, y = state.get("x"), state.get("y")
        if x is not None and y is not None and any(a <= x + dx < a + w and b <= y + 8 < b + h for a, b, w, h in self._screens() for dx in (8, size.width - 8)):
            return x, y
        left, top, width, _ = self._area()
        return left + width - size.width - MINI_MARGIN, top + MINI_MARGIN

    def _update_overlay(self, state, look):
        if not state["show"] or not state.get("rows"):  # nothing chosen: nothing to show
            if self.overlay is not None:
                self.overlay.destroy()
                self.overlay = None
            return
        new = self.overlay is None
        if new:
            self.overlay = self._window("vantage-overlay", f"{NAME} overlay")
            self.overlay.connect("size-allocate", lambda *_: self._place_overlay())
        px, back = SIZES[state["size"]], state["back"]
        self._fill(self.overlay, [row[1:] for row in state["rows"]], round(px * LINE), GAP, False, look["colours"], look["label"][back])
        self._place_overlay()
        if new:
            self.overlay.show()
            click_through(self.overlay, True)

    def _place_overlay(self):
        """In its corner, below the top bar and beside the dock: they are above every window unless a game fills the screen."""
        if self.overlay is None:
            return
        size = self.overlay.get_preferred_size()[1]
        spot = corner_spot(self._area(), size.width, size.height, self.state["overlay"]["corner"])
        if spot != getattr(self.overlay, "spot", None):
            self.overlay.spot = spot
            self.overlay.move(*spot)

    # ---- screens
    @staticmethod
    def _screens():
        from gi.repository import Gdk
        display = Gdk.Display.get_default()
        found = [display.get_monitor(i).get_geometry() for i in range(display.get_n_monitors())]
        return [(a.x, a.y, a.width, a.height) for a in found]

    @staticmethod
    def _area():
        from gi.repository import Gdk
        display = Gdk.Display.get_default()
        a = (display.get_primary_monitor() or display.get_monitor(0)).get_workarea()
        return a.x, a.y, a.width, a.height

    # ---- what the user does on the mini panel
    def _closed(self, *_):
        self.say({"hide": "mini"})
        return True  # the core takes it away

    def _pressed(self, window, event):
        if event.button == 1 and self.backend == "x11":
            x, y = window.get_position()
            self._drag = (event.x_root - x, event.y_root - y)
        elif event.button == 1:
            window.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
        return True

    def _moved(self, window, event):
        """The panel itself stays where it is, unseen, and a copy follows the pointer: XWayland gives the pointer's place counted from
        the window that was pressed, which goes wrong if that window moves."""
        if self._drag:
            if self._ghost is None:
                look = themes.native(self.state["theme"])["mini"]
                self._ghost = self._window("vantage-mini", f"{NAME} mini panel (moving)")
                self._ghost.get_child().set_size_request(MINI_W, -1)
                self._fill(self._ghost, self.state["mini"].get("rows") or [], ROW, 12, True, look["colours"], look["colours"]["label"])
                self._ghost.set_opacity(self.state["mini"]["opacity"] / 100)
                self._ghost.move(*self._dragged_to(event))
                self._ghost.show()
                click_through(self._ghost, True)
                window.set_opacity(0)
            else:
                self._ghost.move(*self._dragged_to(event))
        return True

    def _dragged_to(self, event):
        return round(event.x_root - self._drag[0]), round(event.y_root - self._drag[1])

    def _released(self, window, event):
        if self._drag and event.button == 1:
            spot = self._dragged_to(event)
            if self._ghost is not None:
                window.move(*spot)
                window.set_opacity(self.state["mini"]["opacity"] / 100)
                self.say({"moved": list(spot)})
            self._end_drag()
        return True

    def _end_drag(self):
        self._drag = None
        if self._ghost is not None:
            self._ghost.destroy()
            self._ghost = None


def run():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    bundled_fonts()
    from gi.repository import GLib
    GLib.set_prgname(APP_ID)  # before Gtk is imported (window.problem)
    from gi.repository import Gdk, Gtk
    if not Gtk.init_check()[0]:
        print("The overlay and the mini panel have no desktop to open on.", file=sys.stderr)
        return 3
    out = threading.Lock()

    def say(what):
        with out:
            try:
                print(json.dumps(what), flush=True)
            except OSError:
                pass  # the core is gone: its end of the input is too
    backend = "x11" if "X11" in type(Gdk.Display.get_default()).__name__ else "wayland"
    windows = Windows(say, backend)
    dog = watchdog.Watchdog("panels", lambda text: print(text, file=sys.stderr, flush=True)).start()
    GLib.timeout_add(500, dog.beat)

    def read():
        for line in sys.stdin.buffer:
            state = json.loads(line)
            on_gtk(lambda state=state: windows.update(state))
        on_gtk(Gtk.main_quit)
    threading.Thread(target=read, daemon=True, name="read").start()
    say({"ready": backend})
    Gtk.main()
    return 0
