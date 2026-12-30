"""The window process on Linux: what uiwin.py does differently there. pywebview draws the window with GTK 3 and
WebKitGTK, which Ubuntu brings along (python3-gi, gir1.2-webkit2-4.1).

The core asks for the window by signal: SIGUSR2 brings it forward (WebKit keeps SIGUSR1 for itself), SIGTERM closes it, DUMP
has it write down where it is stuck. GTK's thread must never wait for anything but GTK: whatever may take time runs on a
thread of its own and comes back through on_gtk().
"""
import os
import queue
import select
import signal
import sys
import threading

from .. import LAUNCHER, link, themes
from . import watchdog

GUI = "gtk"
APP_ID = "vantage"  # what the desktop knows the windows by: vantage.desktop gives them their name and icon
SETUP = ("In Vantage's folder run:  python3 -m venv --system-site-packages .venv  and  "
         ".venv/bin/python -m pip install -r requirements-linux.txt")

AGAIN = "Part of Vantage or of what it needs is missing ({}). Install the download again: that fetches what is missing."


def problem():
    """Why the window can't open, or None."""
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import GLib
        GLib.set_prgname(APP_ID)  # before Gtk is imported, which starts it: or it takes the script's name
        from gi.repository import Gtk, WebKit2  # noqa: F401
    except (ImportError, ValueError) as e:
        if LAUNCHER:
            return AGAIN.format(f"{type(e).__name__}: {e}")
        return (f"GTK 3 or WebKitGTK is missing ({type(e).__name__}: {e}). On Ubuntu they are the packages python3-gi and "
                "gir1.2-webkit2-4.1; the .venv must be made with --system-site-packages to see them.")
    if not Gtk.init_check()[0]:
        return "There is no desktop to open a window on (neither WAYLAND_DISPLAY nor DISPLAY works)."
    try:
        import webview  # noqa: F401
    except ImportError as e:
        if LAUNCHER:
            return AGAIN.format(e)
        return f"pywebview is not installed for this Python ({e}). {SETUP}"
    return None


def title_css(theme):
    """The title bar in the page's background colour with the theme's title colour (as winstyle.py on Windows).
    No fading between them: GTK keeps every in-between colour for good, about 40 KB for each theme picked."""
    look = themes.native(theme)
    back, ink, edge = (themes.hexed(look[k]) for k in ("bg", "title", "frame"))
    return (f"headerbar, headerbar:backdrop {{ background: {back}; border-color: {edge}; box-shadow: none; transition: none; }}\n"
            f"headerbar .title, headerbar button {{ color: {ink}; text-shadow: none; transition: none; }}\n")


_provider = None


def style(window, theme):
    """The title bar in the theme's colours. From any thread: GTK is only touched on its own."""
    from gi.repository import Gdk, GLib, Gtk

    def apply():
        global _provider
        screen = Gdk.Screen.get_default()
        if screen is None:
            return False
        if _provider is None:
            _provider = Gtk.CssProvider()
            Gtk.StyleContext.add_provider_for_screen(screen, _provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        _provider.load_from_data(title_css(theme).encode())
        # only when it changes: GTK loads its whole theme again for every set, even to the same value
        wish, dark = Gtk.Settings.get_default(), not themes.native(theme)["light"]
        if wish.get_property("gtk-application-prefer-dark-theme") != dark:
            wish.set_property("gtk-application-prefer-dark-theme", dark)
        return False
    GLib.idle_add(apply)


# pywebview's _createApi (js/api.js) without its  new Function : the same window.pywebview.api.<name>(...) promises.
CREATE_API = """window.pywebview._createApi = function (list) {
  list.forEach(function (one) {
    window.pywebview._returnValuesCallbacks[one.func] = {};
    window.pywebview.api[one.func] = function () {
      var id = (Math.random() + "").substring(2), args = Array.prototype.slice.call(arguments);
      var answer = new Promise(function (resolve, reject) { window.pywebview._checkValue(one.func, resolve, reject, id); });
      window.pywebview._jsApiCallback(one.func, args, id);
      return answer;
    };
  });
};
"""


def without_eval(window):
    """pywebview makes the page's functions and gives its answers through JavaScript's eval() and new Function(). The
    page's security policy (index.html) doesn't allow those, and unlike WebView2, WebKit holds pywebview to it. Neither is
    needed for what Vantage does, so they are replaced here and the policy stays strict. (Written for the pywebview in
    requirements-linux.txt; the self-test fails if another one works differently.)"""
    run = window.run_js

    def run_js(script):
        return run((CREATE_API if "window.pywebview._createApi(" in script else "") + script)

    def evaluate_js(script, callback=None):
        return window.gui.evaluate_js(f"pywebview.stringify({script})", window.uid, True)
    window.run_js, window.evaluate_js = run_js, evaluate_js


def tell_front(window, conn):
    """Tell the core whenever the window comes to the front or leaves it: the hotkey hides it only when it is in front.
    conn: as for listen()."""
    news = queue.SimpleQueue()

    def send():
        while True:
            try:
                conn.call("front", news.get())
            except link.LinkError:
                return
    def attach():
        native = window.native
        if native is None:
            return True  # not there yet: ask again
        native.connect("notify::is-active", lambda w, _: news.put(bool(w.is_active())))
        news.put(bool(native.is_active()))
        return False
    from gi.repository import GLib
    threading.Thread(target=send, daemon=True, name="front").start()
    GLib.timeout_add(100, attach)


def on_gtk(what):
    """Run what() on GTK's thread, from its loop. Always at GLib's normal priority, never a higher one: see listen()."""
    from gi.repository import GLib

    def once():
        what()
        return False
    GLib.idle_add(once, priority=GLib.PRIORITY_DEFAULT)


def listen(window, conn):
    """Do what the core asks by signal. Call before webview.start(). conn: a connection to the core that the page doesn't
    use, so a slow answer to the page holds up nothing here.

    The signal's own handler only passes the wish on. Up to 0.21.0 it called present() itself, at PRIORITY_HIGH, and on
    Wayland that froze the window for good: before GLib waits, GDK announces that it will read from the desktop's
    connection, and takes that back when its turn comes. A source of higher priority runs before GDK had that turn.
    present() then reads from the same connection itself, waiting for the desktop's answer, and libwayland lets nobody
    read until everyone who announced it has: the thread waited for itself. At normal priority GDK always had its turn.
    Asking the core for the token waits too, so that happens on a thread of its own."""
    from gi.repository import GLib
    wishes = queue.SimpleQueue()

    def forward(token):
        native = window.native
        if native is not None:
            if token:
                native.set_startup_id(token)
            native.deiconify()
            native.present()

    def close():
        native = window.native
        if native is not None:
            native.close()

    def work():
        while True:
            wishes.get()
            try:
                token = conn.call("token")
            except link.LinkError:
                token = ""
            on_gtk(lambda token=token: forward(token))
    threading.Thread(target=work, daemon=True, name="forward").start()
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGUSR2, lambda: wishes.put(True) or True)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, lambda: on_gtk(close) or True)


DUMP = signal.SIGURG  # "write down where you are": the core sends it before it ends a window that doesn't close (ignored unless listened for)


def watch():
    """The watchdog over GTK's thread, and the answer to DUMP. Call on that thread, before others are started."""
    from gi.repository import GLib
    signal.pthread_sigmask(signal.SIG_BLOCK, {DUMP})  # for every thread from here on: only sigwait() below gets it
    dog = watchdog.Watchdog("window", lambda text: print(text, flush=True)).start()  # this process's output is ui.log
    GLib.timeout_add(500, dog.beat)

    def wait_for_dump():
        while True:
            signal.sigwait({DUMP})
            dog.report("the window did not close when asked")
    threading.Thread(target=wait_for_dump, daemon=True, name="dump").start()
    return dog


def wait_for_end(pid):
    """Returns once process `pid` is gone."""
    try:
        fd = os.pidfd_open(int(pid))
    except (ValueError, OSError):
        return
    try:
        select.select([fd], [], [])
    finally:
        os.close(fd)


def leave(code):
    """End the window process now, once its window is gone. An answer pywebview was just giving the page waits for a page
    that no longer exists, for good, on a thread Python would wait for: the process would stay behind without a window."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
