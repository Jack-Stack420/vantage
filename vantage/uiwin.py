"""The window process (`vantage.py --ui`): the page in vantage\\ui in a WebView2 window (pywebview).

The page is loaded from disk (a file:// address, so pywebview starts no web server) and reaches Python
only through Api's methods, which pass on to the core over link.py. Closing the window ends this
process. It also closes by itself if the core goes away.

Exit codes: 0 closed normally, 2 the core can't be reached, 3 pywebview / WebView2 (Linux: WebKitGTK) missing,
4 the page didn't come up.
"""
import ctypes
import os
import pathlib
import sys
import threading
import time
import traceback

from . import CACHE, DATA, FROZEN, LINUX, NAME, RES, icon, link, screens, themes, winstyle
if LINUX:
    from .linux import window as linux_window
else:
    import winreg

PAGE = os.path.join(RES, "vantage", "ui", "index.html")
STORAGE = os.path.join(CACHE, "webkit") if LINUX else os.path.join(DATA, "webview2")
GUI, RENDERER = (linux_window.GUI, "gtkwebkit2") if LINUX else ("edgechromium", "edgechromium")  # pywebview's names
SIZE, MIN_SIZE = (1280, 820), (960, 640)
LOAD_TIMEOUT = 20.0
WEBVIEW2_KEY = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
SYNCHRONIZE = 0x00100000


def webview2_version():
    """The installed WebView2 runtime's version, or None."""
    for hive, path in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + WEBVIEW2_KEY),
                       (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + WEBVIEW2_KEY),
                       (winreg.HKEY_CURRENT_USER, "Software\\" + WEBVIEW2_KEY)):
        try:
            with winreg.OpenKey(hive, path) as key:
                version = winreg.QueryValueEx(key, "pv")[0]
        except OSError:
            continue
        if version and version != "0.0.0.0":
            return version
    return None


def problem():
    """Why the window can't open, or None."""
    if LINUX:
        return linux_window.problem() or (None if os.path.isfile(PAGE) else f"The page {PAGE} is missing.")
    try:
        import clr  # noqa: F401  (pythonnet, which pywebview draws its window with)
        import webview  # noqa: F401
    except Exception as e:
        if FROZEN:
            return (f"Part of Vantage's window could not be loaded ({type(e).__name__}: {e}). Unpack the whole download "
                    "again into a new folder and start Vantage.exe there.")
        return (f"pywebview is not installed for this Python ({type(e).__name__}). In PowerShell run:  "
                "python -m pip install --user pywebview")
    if not webview2_version():
        return "The Microsoft Edge WebView2 Runtime is not installed."
    if not os.path.isfile(PAGE):
        return f"The page {PAGE} is missing."
    return None


class Api:
    """What the page may call (window.pywebview.api.*). Every attribute is private (a leading _) so
    pywebview exposes only these methods."""

    def __init__(self, conn, own_link=None):
        """own_link: makes a second connection for one long request (power_apply waits for an admin prompt and
        must not hold up the page's once-a-second calls); None: link.ClientLink."""
        self._link = conn
        self._own_link = own_link or link.ClientLink
        self._apart, self._apart_lock = None, threading.Lock()  # _call_apart's connection
        self._ready = threading.Event()
        self._window = None
        self._hello = None

    def ready(self):
        self._ready.set()
        return True

    def info(self):
        return dict(self._hello or {}, screens=[list(s) for s in screens.SCREENS])

    def poll(self):
        return self._call("poll") or {}

    def readings(self):
        return self._call("readings")

    def recent(self):
        return self._call("recent")

    def live(self, since=None):
        """The page's once-a-second ask: the core's "live", plus "goto" from poll() (one trip to the page, not two)."""
        out = self._call("live", since if isinstance(since, (int, float)) and not isinstance(since, bool) else None)
        return None if out is None else dict(out, goto=self.poll().get("goto"))

    def history_info(self):
        return self._call("history_info")

    def history(self, rng="24h"):
        """The History screen: temperatures and gaming time over "24h", "7d" or "30d" (anything else: 24h)."""
        return self._call("history", rng if rng in ("24h", "7d", "30d") else "24h")

    def usage(self, rng="24h"):
        """The History screen on Linux: CPU, memory, drives and network over the same ranges as history()."""
        return self._call("usage", rng if rng in ("24h", "7d", "30d") else "24h")

    def session(self, sid):
        """One past play for the Session view, by its id from games()."""
        return self._call("session", sid if isinstance(sid, int) and not isinstance(sid, bool) else None)

    def memory(self):
        """The programs using the most memory (names only), for the Hardware screen's Memory card."""
        return self._call("memory")

    def power(self):
        """The power & temperature caps card (read only)."""
        return self._call("power")

    def power_apply(self, action, value=None):
        """One press of Apply / Reset: the core checks it and runs it through a Windows admin prompt."""
        if action not in ("gpu-limit", "gpu-reset", "cpu-max", "cpu-reset", "reset-all") or not (
                value is None or (isinstance(value, (int, float)) and not isinstance(value, bool))):
            return {"ok": False, "error": "not a caps action", "message": None, "view": None}
        try:
            conn = self._own_link()
        except link.LinkError:
            return {"ok": False, "error": "Vantage's core can't be reached.", "message": None, "view": None}
        try:
            return conn.call("power_apply", action, value)
        except link.LinkError:
            return {"ok": False, "error": "Vantage's core went away.", "message": None, "view": None}
        finally:
            conn.close()

    def hardware(self):
        return self._call("hardware")

    def hardware_reset(self):
        return self._call("hardware_reset")

    def set_screen(self, screen):
        return self._call("set_screen", str(screen))

    def settings(self):
        return self._call("settings")

    def set_setting(self, key, value):
        """One setting; the core checks it (settings.check) before saving. Only plain values pass."""
        if not isinstance(key, str) or not isinstance(value, (bool, int, float, str)):
            return {"ok": False, "error": "not a setting", "settings": None}
        out = self._call_apart("set_setting", key[:40], value[:40] if isinstance(value, str) else value)
        if key == "theme" and out and out.get("ok") and self._window is not None:
            _style(self._window, out["value"])  # the page does the rest itself
        return out

    def set_startup(self, on):
        return self._call("set_startup", bool(on))

    def set_shortcut(self, on, name="window"):
        """A hotkey on or off (Linux): "window", "overlay" or "mini"."""
        return self._call_apart("set_shortcut", bool(on), str(name)[:20])

    def alerts(self):
        return self._call("alerts")

    def alerts_clear(self):
        return self._call("alerts_clear")

    def mini(self):
        """The Mini panel screen: the panel's rows, the tray icons and the panel's state."""
        return self._call("mini")

    def overlay(self):
        """The Overlay screen: the overlay's rows (as it would show them now), its look and whether it shows."""
        return self._call("overlay")

    def overlay_show(self, on):
        """Show or hide the overlay now (the core keeps it until a play starts or ends, or the hotkey)."""
        return self._call("overlay_show", bool(on))

    def games(self):
        """The Gaming screen: the game going on, the FPS reader's state, the latest sessions, the game library and
        the Always / Never lists."""
        return self._call("games")

    def game_list(self, exe, kind):
        """Put a program ("game.exe") on the Always or Never list, or off both ("none"); the core checks it."""
        if not isinstance(exe, str) or kind not in ("always", "never", "none"):
            return {"ok": False, "error": "not a program name", "always": None, "never": None}
        return self._call("game_list", exe[:100], kind)

    def test_notification(self):
        return self._call_apart("notify", NAME, "Notifications work. Alerts will appear like this.")

    def quit_app(self):
        return self._call("quit")

    def close_window(self):
        if self._window is not None:
            threading.Thread(target=self._window.destroy, daemon=True).start()
        return True

    def _call_apart(self, name, *args):
        """Linux: a request the desktop answers in the end (D-Bus). On a second connection, made once, so that a slow
        desktop doesn't hold up the page's once-a-second calls. Windows: as _call."""
        if not LINUX:
            return self._call(name, *args)
        try:
            with self._apart_lock:
                if self._apart is None:
                    self._apart = self._own_link()
            return self._apart.call(name, *args)
        except link.LinkError:
            return self._call(name, *args) if self._apart is None else None

    def _call(self, name, *args):
        try:
            return self._link.call(name, *args)
        except link.LinkError:
            self.close_window()
            return None


def _hwnd(window):
    try:
        native = window.native
        return native.Handle.ToInt64() if native is not None else 0
    except Exception:
        return 0


def _style(window, theme):
    """The title bar (and on Windows the icon) in the theme's colours."""
    if LINUX:
        linux_window.style(window, theme)
    else:
        winstyle.style(_hwnd(window), theme)


def _watch_core(pid, window):
    """Close the window if the core process ends."""
    if LINUX:
        linux_window.wait_for_end(pid)
        window.destroy()
        return
    try:
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
    except (ValueError, OSError):
        return
    if not handle:
        return
    ctypes.windll.kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)
    ctypes.windll.kernel32.CloseHandle(handle)
    try:
        window.destroy()
    except Exception:
        pass


def title(hello):
    """The window's title: the name and version the core told us, as in the sidebar."""
    return f"{hello['name']} {hello['version']}"


def run(selftest=False):
    why = problem()
    if why:
        print(why, flush=True)
        return 3
    if LINUX:
        linux_window.watch()
    try:
        conn = link.ClientLink()
        desk = link.ClientLink() if LINUX else None  # for what the desktop and the core want, apart from the page's requests
        hello = conn.call("hello")
    except link.LinkError as e:
        print(f"{NAME} window: {e}", flush=True)
        return 2

    import webview
    winstyle.set_app_id()
    api = Api(conn)
    api._hello = dict(hello)
    first = os.environ.get("VANTAGE_SCREEN")
    if first:
        api._hello["screen"] = screens.valid(first)
    theme = api._hello.get("theme", themes.DEFAULT)
    window = webview.create_window(title(api._hello), url=pathlib.Path(PAGE).as_uri(), js_api=api, width=SIZE[0],
                                   height=SIZE[1], min_size=MIN_SIZE, background_color=themes.hexed(themes.native(theme)["bg"]))
    api._window = window
    outcome = {"code": 0}

    def start():
        try:
            if not api._ready.wait(LOAD_TIMEOUT):
                print(f"The page did not come up within {LOAD_TIMEOUT:g} s.", flush=True)
                outcome["code"] = 4
                window.destroy()
                return
            if webview.renderer != RENDERER:
                print(f"pywebview chose the {webview.renderer} renderer, not {'WebKitGTK' if LINUX else 'WebView2'}.", flush=True)
            _style(window, theme)
            pid = os.environ.get(link.ENV_PID)
            if pid:
                threading.Thread(target=_watch_core, args=(pid, window), daemon=True).start()
            if selftest:
                time.sleep(0.5)
                report = window.evaluate_js("vantageSelfTest()")
                conn.call("selftest", report)
                time.sleep(0.5)
                window.destroy()
        except Exception:
            traceback.print_exc()
            outcome["code"] = 4
            try:
                window.destroy()
            except Exception:
                pass

    picture = icon.existing(theme)  # style() draws it sharper once the window is up
    if LINUX:
        linux_window.listen(window, desk)
        linux_window.tell_front(window, desk)
        linux_window.without_eval(window)
    webview.start(start, gui=GUI, private_mode=selftest, storage_path=None if selftest else STORAGE,
                  icon=picture if os.path.isfile(picture) else None)
    conn.close()
    if LINUX:
        linux_window.leave(outcome["code"])
    return outcome["code"]


if __name__ == "__main__":
    sys.exit(run("--selftest" in sys.argv))
