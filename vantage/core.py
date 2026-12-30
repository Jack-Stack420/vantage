"""The core process: tray icon, single instance, settings, and the window process.

The window is a separate process (`vantage.py --ui`, uiwin.py). Closing it ("hide to tray") ends that
process, so WebView2 and .NET give back all their memory and VRAM while you game; opening it starts a
new one. The two talk over link.py. The readers (readers.py) run here, so they keep running with the
window closed; the window asks for their latest snapshot with "readings", the last 10 minutes with
"recent", both at once with "live" (what the page uses), the history database's size with
"history_info", the Hardware screen with "hardware" (and "hardware_reset", which only forgets its min / max
in memory). The self-test core has no readers: "live" and "hardware" give fixed demo numbers, the rest None.

Step 5: "settings" (every value the Settings screen shows, Start with Windows and the hotkeys' state),
"set_setting" (one value, checked by settings.check, saved and put to use at once), "set_startup" (the
Startup shortcut, startup.py), "alerts" / "alerts_clear" (alerts.py; the list is memory only). The self-test
core shows all of it but changes and saves nothing. Global hotkeys arrive from the tray as ("hotkey", name).

Step 6: the mini panel (minipanel.py, a plain Win32 window on its own thread) and the tray's two temperature
icons. Both are fed on the main thread, once a second, from the snapshot the readers already took
(minitext.py); nothing new is read. Whether the panel shows, its opacity and click-through are settings
(mini_panel, mini_opacity, mini_click_through): the window, the tray menu ("mini", "mini_through"), the
hotkey ("hotkey", "mini") and the panel's own menu only change the setting, and the main loop puts it to use
(_sync_mini). "mini" asks for the panel's rows, the tray icons and that state, for the Mini panel screen.
The self-test core answers "mini" from demo numbers and makes no panel and no icons.

Step 7: games (games.py). A GameWatcher on its own thread finds the game in front, runs the FPS reader (task
Vantage-FPS) during a play, and saves one session per play in the history database. The readers put its view()
into every snapshot (Overview FPS tile, sidebar chip, mini panel). "games" gives that view, the latest sessions
and the Always / Never lists. The self-test core runs no watcher and answers "games" with a made-up play.

Step 8: the Gaming screen. "games" also gives the game library (time played and frame rates per game, from
the sessions: store.Store.games). "game_list" (exe name, "always" / "never" / "none") puts a program on the
Always or Never list or takes it off both (games.change_list), saved at once; the watcher reads the lists every
check, and a game put on the Never list during its play ends that play. The self-test core changes nothing.

Step 9: the in-game overlay (overlay.py, plain Win32 on its own thread), fed like the mini panel from the snapshot
already taken (minitext.overlay_lines). Its look is settings (overlay_corner, overlay_items, overlay_size,
overlay_bg); whether it shows now is not saved: a play starting shows it (overlay_auto) and its end hides it, and the
hotkey ("hotkey", "overlay"), the tray menu ("overlay",) and the Overlay screen ("overlay_show") show or hide it at
any time. "overlay" gives its rows and state for the Overlay screen. The self-test core makes no overlay and answers
"overlay" from demo numbers. During a play the overlay is told the game's process id (set_game) and sits on the
screen that game's window is on.

Step 11: power & temperature caps (power.py), opt-in (setting power_caps). "power" gives the Settings card's state
(read only); "power_apply" (action, value) runs ONE checked action of the helper elevated, through a Windows admin
prompt, and waits for it on that link thread; nothing is ever applied by the core itself. The self-test core answers
"power" from demo numbers and refuses "power_apply".

Step 10: the History screen. "history" (range "24h" / "7d" / "30d") gives the highest CPU / GPU temperature per bucket
and the time played per bar and per game (history.py), from the history database and the play going on; it reads
and writes nothing else. The answer is kept HISTORY_KEEP seconds (the database changes once a minute), so opening
the screen again doesn't scan 30 days of minutes again. The self-test core answers it with made-up history.

Threads: the tray has its own; each link connection has its own and may only read the settings, put
actions on the queue or call tray.notify(). Everything else (opening and closing the window, quitting)
happens on the main thread in run().
"""
import os
import queue
import signal
import subprocess
import sys
import threading
import time

from . import LINUX, MISSING
if LINUX:
    from .linux import app as linux_app
    from .linux import games as linux_games
    from .linux import perf as winperf  # the same names: top_memory()
else:
    import win32api
    import win32con
    import win32gui
    import win32process
    from . import winperf
from . import NAME, VERSION, alerts, games, history, hotkeys, icon, link, minitext, power, readers, screens, settings, startup, themes, uiproc
from .uiproc import UI_LOG

ENV_SCREEN = "VANTAGE_SCREEN"
FEED_SECS = 1.0  # the mini panel's rows and the tray temperatures
HISTORY_KEEP = 20.0  # seconds a History answer is kept (per range)
MEMORY_KEEP = 3.0  # seconds the Memory card's program list is kept
HELLO_WAIT = 30.0  # seconds a new window process has to call back before it counts as failed


def window_of(pid):
    """The visible top-level Vantage window of process `pid`, or 0."""
    found = []

    def each(hwnd, _):
        if win32process.GetWindowThreadProcessId(hwnd)[1] == pid and win32gui.IsWindowVisible(hwnd) \
                and win32gui.GetWindowText(hwnd).split(" ")[0] == NAME:  # "Vantage x.y.z": any version
            found.append(hwnd)
        return True
    try:
        win32gui.EnumWindows(each, None)
    except win32gui.error:
        pass
    return found[0] if found else 0


class UiProcess:
    """One window process."""

    def __init__(self, env=None, extra=(), log_path=UI_LOG, proc=None):
        """proc: one uiproc.launch() already started (vantage.py, at launch); otherwise start() does."""
        self.env, self.extra, self.log_path = env, tuple(extra), log_path
        self.proc = proc
        self.front, self.front_until = False, float("-inf")  # Linux: is it in front, and until when it was

    def start(self):
        self.proc = uiproc.launch(self.env, self.extra, self.log_path)
        return self

    @property
    def pid(self):
        return self.proc.pid if self.proc else None

    @property
    def returncode(self):
        return self.proc.poll() if self.proc else None

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def in_front(self):
        """True if the window is the one the user is working in."""
        if LINUX:  # it tells the core itself (linux/window.py). The hotkey's own key press can take the focus for a moment
            return self.running() and (self.front or time.monotonic() - self.front_until < 0.7)
        hwnd = window_of(self.pid) if self.running() else 0
        return bool(hwnd) and win32gui.GetForegroundWindow() == hwnd and not win32gui.IsIconic(hwnd)

    def bring_forward(self):
        if LINUX:
            return linux_app.ask(self, signal.SIGUSR2)
        hwnd = window_of(self.pid) if self.running() else 0
        if not hwnd:
            return False
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except win32gui.error:  # Windows only lets the program with the focus do this
            pass
        return True

    def close(self, wait=5.0):
        """Ask the window to close; end the process if it doesn't within `wait` seconds."""
        if not self.running():
            return
        hwnd = 0
        if LINUX:
            linux_app.ask(self, signal.SIGTERM)
        else:
            hwnd = window_of(self.pid)
        if hwnd:
            try:
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            except win32gui.error:
                pass
        try:
            self.proc.wait(wait)
        except subprocess.TimeoutExpired:
            if LINUX:
                linux_app.dump(self)
            self.proc.kill()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                pass  # the system lets go of it later

    def read_output(self):
        """Only when started without a log file (the self-test)."""
        if self.proc and self.proc.stdout:
            try:
                return self.proc.communicate(timeout=5)[0] or ""
            except (subprocess.TimeoutExpired, ValueError, OSError):
                return ""
        return ""


class Core:
    def __init__(self, tray=None, make_ui=None, settings_path=settings.PATH, selftest=False, readers=None,
                 startup_folder=None, make_mini=None, make_games=None, make_overlay=None, power=None,
                 icon_places=None, icon_folder=icon.FOLDER, server=None, first_ui=None, actions=None, shortcut=None, beat=None):
        """readers: a readers.Readers to start with run() and stop at close(), or None (tests, self-test).
        startup_folder: where Start with Windows puts its shortcut (None: the user's Startup folder).
        make_mini: makes the mini panel, make_mini(x, y, opacity, through) -> a minipanel.MiniPanel (None: no
        panel; tests pass a fake). The self-test core never makes one.
        make_games: makes the game watcher, make_games(settings_fn, readings_fn) -> a games.GameWatcher (None: no
        watcher). The self-test core never makes one.
        make_overlay: makes the overlay, make_overlay(corner, size, back) -> an overlay.Overlay (None: no overlay).
        The self-test core never makes one.
        power: a power.Power for the caps (None: no caps; the self-test core never has one).
        icon_places: the folders whose Vantage.lnk gets the theme's icon (startup.icon_places(); None: shortcuts are
        left alone). icon_folder: where the themes' .ico files are kept.
        server: a link.Server not started yet, whose env() a window process already has (None: one of its own).
        first_ui: that window process (a UiProcess), started by vantage.py before this module was read; it waits for
        the link until run() starts it, then counts as the window run() opens.
        actions: the queue run() listens to when there is no tray to bring one (None: a new one).
        shortcut: Linux: a linux.shortcut.Shortcut for the hotkey (there the tray has none).
        beat: Linux: called on every turn of run()'s loop, for the watchdog (linux/watchdog.py)."""
        self.beat = beat or (lambda: None)
        self.tray = tray
        self.readers = None if selftest else readers
        self.selftest = selftest
        self.settings_path = settings_path
        self.settings = settings.load(settings_path)
        self.lock = threading.Lock()  # guards settings, goto and the hello flag
        self.actions = tray.actions if tray else actions or queue.Queue()
        self.make_ui = make_ui or (lambda env: UiProcess(env).start())
        self.link = server or link.Server(self.handle)
        self.link.handler = self.handle
        self.first_ui = first_ui
        self.ui = None
        self.ui_started = 0.0
        self.ui_hello = False
        self.goto = None  # a screen the open window should switch to
        self.selftest_report = None
        self.selftest_done = threading.Event()
        self.stopped = False
        self.startup_folder = startup_folder
        self.shortcut = None if selftest else shortcut
        self._shortcut_known = {}  # Linux: {name: {"on", "text"}} as the desktop last said
        self.token = ""  # Linux: the desktop's permission to put the window in front, for the next time that is asked
        self._trayless = None  # since when there is neither a window nor a tray icon
        self.closing = False  # the core itself is closing the window (tray menu, hotkey), not the user
        self.hotkey_state = {}
        self.save_lock = threading.Lock()  # one settings.save() at a time (link threads and the main loop)
        self.make_mini = None if selftest else make_mini
        self.mini = None  # the mini panel, once run() made it
        self._mini_applied = {}  # what the panel was last told: shown, opacity, through
        self._feed_due = 0.0
        self.make_games = None if selftest else make_games
        self.games = None  # the game watcher, once run() started it
        self.make_overlay = None if selftest else make_overlay
        self.overlay = None  # the overlay, once run() made it
        self.overlay_on = False  # it shows now (not saved); changed under self.lock, applied by the main loop
        self._overlay_applied = {}  # what it was last told: look, shown
        self.power = None if selftest else power
        self.icon_places = None if selftest else icon_places
        self.icon_folder = icon_folder
        self._icon_theme = None  # the theme whose icon the tray and the shortcuts were last told
        self._icon_wake = threading.Event()
        self._icon_thread = None
        self._history = {}  # range: (when, answer); link threads, under self.lock
        self._memory = None  # (when, answer), under self.lock
        self.alerts = None
        if self.readers is not None and "alerts" not in MISSING:
            self.alerts = alerts.Alerts(settings.clean(self.settings), notify=self._alert_notify, linux=LINUX)
            self.readers.alerts = self.alerts

    # ---- link thread(s)
    def handle(self, name, args):
        if name == "hello":
            with self.lock:
                self.ui_hello = True
                screen = screens.valid(self.settings.get("last_screen"))
                theme = settings.clean(self.settings)["theme"]
            return {"name": NAME, "version": VERSION, "tray": bool(self.tray and self.tray.alive),
                    "screen": screen, "selftest": self.selftest, "theme": theme, "linux": LINUX, "missing": list(MISSING)}
        if name == "poll":
            with self.lock:
                goto, self.goto = self.goto, None
            return {"goto": goto}
        if name == "front":  # Linux: the window came to the front or left it
            ui, on = self.ui, bool(args and args[0])
            if ui is not None:
                if getattr(ui, "front", False) and not on:
                    ui.front_until = time.monotonic()
                ui.front = on
            return True
        if name == "token":
            with self.lock:
                token, self.token = self.token, ""
            return token
        if name == "set_shortcut":  # Linux: a hotkey on or off, in the desktop's own keyboard settings
            return self._set_shortcut(*((list(args) + [None, "window"][len(args):])[:2]))
        if name == "set_screen":
            screen = screens.valid(args[0] if args else None)
            with self.lock:
                if self.selftest or self.settings.get("last_screen") == screen:
                    return screen
                self.settings["last_screen"] = screen
                values = {"last_screen": screen}
            with self.save_lock:
                settings.save(values, self.settings_path)
            return screen
        if name == "readings":
            return self.readers.snapshot() if self.readers else None
        if name == "recent":
            return self.readers.recent.data() if self.readers else None
        if name == "live":  # the page's once-a-second ask: the snapshot and the graph points after `since`
            since = args[0] if args and isinstance(args[0], (int, float)) and not isinstance(args[0], bool) else None
            if self.selftest:
                t = round(time.time(), 1)
                return {"readings": readers.demo_snapshot(t, playing=True), "recent": readers.demo_recent(t)}
            if not self.readers:
                return {"readings": None, "recent": None}
            return {"readings": self.readers.snapshot(), "recent": self.readers.recent.data(since)}
        if name == "hardware":
            if self.selftest:
                return readers.demo_hardware(round(time.time(), 1))
            return self.readers.hardware.view() if self.readers else None
        if name == "hardware_reset":  # the min / max in memory only; no hardware is touched
            if self.readers and not self.selftest:
                self.readers.hardware.reset()
                return True
            return False
        if name == "history_info":
            recorder = self.readers.recorder if self.readers else None
            return recorder.info() if recorder else None
        if name == "history":
            return self._history_view(args[0] if args else None)
        if name == "usage":  # the History screen on Linux: CPU, memory, drives and network
            return self._usage_view(args[0] if args else None)
        if name == "session":
            return self._session_view(args[0] if args else None)
        if name == "memory":
            return self._memory_view()
        if name == "power":
            return self._power_view()
        if name == "power_apply":  # one press; waits here for the admin prompt and the helper
            action, value = (list(args) + [None, None])[:2]
            return self._power_apply(action, value)
        if name == "settings":
            return self._settings_view()
        if name == "set_setting":
            key, value = (list(args) + [None, None])[:2]
            return self._set_setting(key, value)
        if name == "set_startup":
            on = args[0] if args else None
            if not isinstance(on, bool):
                return {"ok": False, "error": "expected on or off", "startup": self._startup()}
            if self.selftest:
                return {"ok": False, "error": "Not changed in the self-test.", "startup": self._startup()}
            done = startup.enable(self.startup_folder, self._icon_now()) if on else startup.disable(self.startup_folder)
            return {"ok": done["on"] == on, "error": done["error"], "startup": done}
        if name == "alerts":
            if self.selftest:
                return alerts.demo_view(round(time.time(), 1))
            return self.alerts.view() if self.alerts else None
        if name == "alerts_clear":  # the list in memory only
            if self.alerts and not self.selftest:
                self.alerts.clear()
                return True
            return False
        if name == "mini":
            return self._mini_view()
        if name == "games":
            return self._games_view()
        if name == "overlay":
            return self._overlay_view()
        if name == "overlay_show":  # the Overlay screen's switch: shows / hides it now (the main loop applies it)
            on = args[0] if args else None
            if not isinstance(on, bool):
                return dict(self._overlay_view(), ok=False, error="expected on or off")
            if self.selftest:
                return dict(self._overlay_view(), ok=False, error="Not shown in the self-test.")
            if self.overlay is None:
                return dict(self._overlay_view(), ok=False, error="The overlay could not start; see data\\logs.")
            if LINUX and on and self.overlay.problem():
                return dict(self._overlay_view(), ok=False, error=self.overlay.problem())
            with self.lock:
                self.overlay_on = on
            return dict(self._overlay_view(), ok=True, error=None)
        if name == "game_list":
            exe, kind = (list(args) + [None, None])[:2]
            return self._game_list(exe, kind)
        if name == "notify":
            title, text = (list(args) + ["", ""])[:2]
            return bool(self.tray and self.tray.notify(str(title), str(text)))
        if name == "quit":
            self.actions.put(("quit",))
            return True
        if name == "selftest":
            self.selftest_report = args[0] if args else None
            self.selftest_done.set()
            return True
        raise ValueError(f"unknown request {name!r}")

    # ---- settings (link threads; the lock is never held while calling the tray, the readers or startup.py)
    def _startup(self):
        return startup.status(self.startup_folder)

    def _hotkey_texts(self, values):
        return {name: values[key] for key, name in settings.HOTKEYS.items()}

    def _hotkey_view(self, values):
        state = dict(self.hotkey_state)
        out = {}
        for key, name in settings.HOTKEYS.items():
            text = values[key]
            if not text:
                now = "off"
            elif name not in hotkeys.ACTIVE:
                now = "later"
            else:
                now = state.get(name) or "no tray"
            out[name] = {"key": key, "text": text, "state": now, "label": hotkeys.LABELS[name],
                         "step": hotkeys.STEP.get(name)}
            if self.shortcut is not None:  # Linux: what the desktop had for it when it was last asked
                known = self._shortcut_known.get(name) or {"on": False, "text": ""}
                out[name].update(text=known["text"], state="ok" if known["on"] else "off")
        return out

    def _settings_view(self):
        with self.lock:
            values = settings.clean(self.settings)
        return {"values": values, "limits": {k: list(v) for k, v in settings.LIMITS.items()},
                "off_allowed": list(settings.OFF_ALLOWED), "defaults": {k: settings.DEFAULTS[k] for k in values},
                "startup": self._startup(), "hotkeys": self._hotkey_view(values),
                **({"shortcut": self._shortcut_view(values)} if LINUX else {}),
                "tray": bool(self.tray and self.tray.alive), "sensor_switch": bool(self.readers and self.readers.switch),
                "selftest": self.selftest, "themes": [list(n) for n in themes.NAMES],
                "theme_vars": themes.css_vars(values["theme"])}

    def _set_setting(self, key, value):
        """{"ok", "value", "error", "settings"}: the cleaned value is saved and put to use at once."""
        with self.lock:
            current = settings.clean(self.settings)
        try:
            value = settings.check(key, value, current)
        except ValueError as e:
            return {"ok": False, "error": str(e), "settings": self._settings_view()}
        if self.selftest:
            return {"ok": False, "error": "Not saved in the self-test.", "settings": self._settings_view()}
        new = dict(current, **{key: value})
        if key in settings.HOTKEYS and self.shortcut is not None:
            now, name = self.shortcut.status(), settings.HOTKEYS[key]
            if now["why"] == linux_app.LATE:
                return {"ok": False, "error": now["why"], "settings": self._settings_view()}
            if now["keys"][name]["on"]:  # it is in use: change it there too
                problem = self.shortcut.set(value, name)
                if problem:
                    return {"ok": False, "error": problem, "settings": self._settings_view()}
        elif key in settings.HOTKEYS:
            problem = self._apply_hotkeys(new, key, current)
            if problem:
                return {"ok": False, "error": problem, "settings": self._settings_view()}
        with self.lock:
            self.settings[key] = value
            values = settings.clean(self.settings)
        with self.save_lock:
            settings.save({key: value}, self.settings_path)
        if self.alerts is not None:
            self.alerts.configure(values)
        if key == "sensors" and self.readers is not None:
            self.readers.set_sensors(value)
        return {"ok": True, "value": value, "error": None, "settings": self._settings_view()}

    def _shortcut_view(self, values):
        """The hotkeys on Linux: what the desktop has now, and the keys each would get. "on" and "text" are the window's."""
        now = self.shortcut.status() if self.shortcut is not None else {"available": self.selftest, "on": False, "text": "", "why": "", "keys": {}}
        if now["why"] != linux_app.LATE:
            self._shortcut_known = now["keys"]
            self.hotkey_state = {name: "ok" for name, k in now["keys"].items() if k["on"]}
        keys = {}
        for key, name in settings.HOTKEYS.items():
            has = now["keys"].get(name) or {"on": False, "text": ""}
            keys[name] = dict(has, text=has["text"] or values[key] or settings.DEFAULTS[key])
        return dict(now, text=keys["window"]["text"], keys=keys)

    def _set_shortcut(self, on, name="window"):
        """{"ok", "error", "settings"}"""
        key = next((k for k, n in settings.HOTKEYS.items() if n == name), None)
        if not isinstance(on, bool) or self.shortcut is None or key is None:
            error = "Not changed in the self-test." if self.selftest else "The hotkey can't be changed here."
        else:
            with self.lock:
                text = settings.clean(self.settings)[key] or settings.DEFAULTS[key]
            error = self.shortcut.set(text if on else "", name)
        return {"ok": error is None, "error": error, "settings": self._settings_view()}

    def _apply_hotkeys(self, values, changed=None, before=None):
        """Register the hotkeys in `values` with the tray. If the one just changed is taken by another
        program, the ones `before` come back and the reason is returned."""
        if not (self.tray and self.tray.alive and hasattr(self.tray, "set_hotkeys")):
            return None
        state = self.tray.set_hotkeys(self._hotkey_texts(values))
        name = settings.HOTKEYS.get(changed)
        if name and state.get(name) == "in use":
            self.hotkey_state = self.tray.set_hotkeys(self._hotkey_texts(before))
            return f"{values[changed]} is already used by another program; pick another."
        self.hotkey_state = state
        return None

    def _mini_view(self):
        """The Mini panel screen: the panel's rows and the tray icons (from the snapshot already taken, or demo
        numbers in the self-test), and the panel's state."""
        with self.lock:
            values = settings.clean(self.settings)
        if self.selftest:
            snap = readers.demo_snapshot(round(time.time(), 1), playing=True)
        else:
            snap = self.readers.snapshot() if self.readers else None
        view = minitext.view(snap, values, values["sensors"])
        hk = self._hotkey_view(values)["mini"]
        view.update({"shown": values["mini_panel"], "opacity": values["mini_opacity"],
                     "through": values["mini_click_through"], "tray_temps": values["tray_temps"],
                     "panel": self.mini is not None, "has_tray": bool(self.tray and self.tray.alive),
                     "hotkey": hk["text"], "hotkey_state": hk["state"], "selftest": self.selftest,
                     "opacities": list(settings.CHOICES["mini_opacity"])})
        if LINUX and self.mini is not None:  # why it can't be shown, and whether the desktop keeps it on top ("x11") or not
            view.update(problem=self.mini.problem(), backend=self.mini.panels.backend)
        return view

    def _overlay_view(self):
        """The Overlay screen: every item's row as the overlay would show it now (from the snapshot already taken, or
        demo numbers in the self-test), its look and state."""
        with self.lock:
            values = settings.clean(self.settings)
            on = self.overlay_on
        if self.selftest:
            snap = readers.demo_snapshot(round(time.time(), 1), playing=True)
        else:
            snap = self.readers.snapshot() if self.readers else None
        play = ((snap or {}).get("game") or {}).get("play") if isinstance((snap or {}).get("game"), dict) else None
        hk = self._hotkey_view(values)["overlay"]
        every = dict(values, overlay_items=list(settings.OVERLAY_ITEMS))  # every item's row: the page shows the chosen
        return {"rows": [[item, label, [list(p) for p in pieces]]
                         for item, label, pieces in minitext.overlay_lines(snap, every)],
                "corner": values["overlay_corner"], "items": values["overlay_items"], "size": values["overlay_size"],
                "bg": values["overlay_bg"], "auto": values["overlay_auto"], "shown": on and self.overlay is not None,
                "alive": self.overlay is not None, "playing": isinstance(play, dict), "hotkey": hk["text"],
                "hotkey_state": hk["state"], "has_tray": bool(self.tray and self.tray.alive),
                "selftest": self.selftest, **({"problem": self.overlay.problem()} if LINUX and self.overlay is not None else {})}

    def _games_view(self):
        """The game going on, the FPS reader's state, the latest sessions (newest first) and the lists."""
        with self.lock:
            always, never = (sorted(x) for x in games.lists(self.settings))
        out = {"view": None, "sessions": [], "library": [], "error": None, "always": always, "never": never,
               "max_list": games.MAX_LIST, "selftest": self.selftest}
        if LINUX:
            with self.lock:
                on = settings.clean(self.settings)["mangohud"]
            out["mangohud"] = linux_games.demo_view() if self.selftest else linux_games.view(self.games, on)
        if self.selftest:
            t = round(time.time(), 1)
            out["view"] = games.demo_view(t)
            out["sessions"] = games.demo_sessions(t)
            out["library"] = games.demo_library(t)
            return out
        watcher = self.games
        if watcher is None:
            return out
        out["view"] = watcher.view()
        if watcher.store is not None:
            try:
                out["sessions"] = watcher.store.sessions(limit=50)
                out["library"] = watcher.store.games(limit=100)
            except Exception as e:
                out["error"] = f"{type(e).__name__}: {e}"
        out["error"] = out["error"] or watcher.store_error
        return out

    def _history_view(self, rng, now=None):
        """The History screen for range `rng` (history.view), kept HISTORY_KEEP seconds per range."""
        rng = history.valid(rng)
        now = time.time() if now is None else now
        if self.selftest:
            return history.demo_view(rng, round(now))
        with self.lock:
            kept = self._history.get(rng)
        if kept and 0 <= now - kept[0] < HISTORY_KEEP:
            return kept[1]
        recorder = getattr(self.readers, "recorder", None)
        watcher = self.games
        play = (watcher.view() or {}).get("play") if watcher is not None else None
        out = history.view(recorder.store if recorder else None, rng, now, play)
        with self.lock:
            self._history[rng] = (now, out)
        return out

    def _usage_view(self, rng):
        """CPU, memory, drives and network over range `rng` (history.usage_view), kept like _history_view's answers."""
        rng, now = history.valid(rng), time.time()
        if self.selftest:
            return history.usage_demo(rng, round(now))
        with self.lock:
            kept = self._history.get(("usage", rng))
        if kept and 0 <= now - kept[0] < HISTORY_KEEP:
            return kept[1]
        recorder = getattr(self.readers, "recorder", None)
        out = history.usage_view(recorder.store if recorder else None, rng, now)
        with self.lock:
            self._history[("usage", rng)] = (now, out)
        return out

    def _session_view(self, sid):
        """One past play with its minutes (history.session_view); only reads the database."""
        if self.selftest:
            return history.demo_session(sid, round(time.time()))
        recorder = getattr(self.readers, "recorder", None)
        return history.session_view(recorder.store if recorder else getattr(self.games, "store", None), sid)

    def _memory_view(self):
        """{"programs": [[name, how many, bytes]], "error"} for the Memory card, read only when asked (the page asks while
        the Hardware screen shows) and kept MEMORY_KEEP seconds."""
        if self.selftest:
            return readers.demo_memory()
        now = time.monotonic()
        with self.lock:
            kept = self._memory
        if kept and now - kept[0] < MEMORY_KEEP:
            return kept[1]
        try:
            out = {"programs": winperf.top_memory(), "error": None}
        except Exception as e:
            out = {"programs": [], "error": f"{type(e).__name__}: {e}"}
        with self.lock:
            self._memory = (now, out)
        return out

    def _power_view(self):
        """The caps card: the GPU limit and range from the snapshot, the CPU plan (read only, only with the caps on)."""
        with self.lock:
            enabled = settings.clean(self.settings)["power_caps"]
        if self.selftest:
            return dict(power.demo_view(readers.demo_snapshot(round(time.time(), 1))), enabled=enabled)
        snap = self.readers.snapshot() if self.readers else None
        if self.power is None:
            return power.unavailable_view(snap, enabled)
        return self.power.view(snap, enabled)

    def _power_apply(self, action, value):
        """{"ok", "error", "message", "view"}: one checked action run elevated (power.Power.apply)."""
        with self.lock:
            enabled = settings.clean(self.settings)["power_caps"]
        if self.selftest:
            out = {"ok": False, "error": "Not changed in the self-test.", "message": None}
        elif not enabled:
            out = {"ok": False, "error": "Switch on the caps first.", "message": None}
        elif self.power is None:
            out = {"ok": False, "error": "The caps are not available in this Vantage.", "message": None}
        else:
            ui = self.ui
            hwnd = window_of(ui.pid) if ui is not None and ui.running() else 0  # the admin prompt comes up over it
            out = self.power.apply(action, value, self.readers.snapshot() if self.readers else None, hwnd=hwnd)
        out["view"] = self._power_view()
        return out

    def _game_list(self, exe, kind):
        """{"ok", "error", "always", "never"}: `exe` put on the Always / Never list or off both, saved at once."""
        with self.lock:
            current = {k: self.settings.get(k) for k in ("games_always", "games_never")}
        try:
            changes = games.change_list(current, exe, kind)
        except ValueError as e:
            ok, error, changes = False, str(e), None
        else:
            ok, error = (False, "Not saved in the self-test.") if self.selftest else (True, None)
        if ok:
            with self.lock:
                self.settings.update(changes)
            with self.save_lock:
                settings.save(changes, self.settings_path)
        with self.lock:
            always, never = (sorted(x) for x in games.lists(self.settings))
        return {"ok": ok, "error": error, "always": always, "never": never}

    def _game_readings(self):
        """(CPU package °C, GPU °C, GPU busy %: of the card the game draws with) from the snapshot the readers already took (games thread)."""
        snap = self.readers.snapshot() if self.readers else None
        cpu, gpu = minitext.temps(snap or {})
        util = ((minitext.gpu_card(snap or {}) or {}).get("latest") or {}).get("util")
        return cpu, gpu, util

    def _game_settings(self):
        with self.lock:
            out = {k: list(self.settings.get(k) or []) if isinstance(self.settings.get(k), list) else []
                   for k in ("games_always", "games_never")}
            if LINUX:
                out["mangohud"] = settings.clean(self.settings)["mangohud"]
            return out

    def start_games(self):
        """Start the game watcher (main thread, once). A watcher that can't start only means no FPS."""
        if self.make_games is None or self.games is not None:
            return
        try:
            self.games = self.make_games(self._game_settings, self._game_readings).start()
        except Exception:
            self.games = None
        if self.readers is not None:
            self.readers.games = self.games

    def _pump_games(self):
        """A play starting shows the overlay (setting overlay_auto); a play ending hides it."""
        if self.games is None:
            return
        while True:
            try:
                event = self.games.events.get_nowait()
            except queue.Empty:
                break
            what = event[0] if isinstance(event, tuple) and event else None
            with self.lock:
                auto = settings.clean(self.settings)["overlay_auto"]
                if what == "started" and auto:
                    self.overlay_on = True
                elif what == "ended":
                    self.overlay_on = False

    def _save_quietly(self, changes):
        """A choice made on the panel, the tray menu or a hotkey: used even if it can't be saved."""
        with self.lock:
            self.settings.update(changes)
        try:
            with self.save_lock:
                settings.save(changes, self.settings_path)
        except (OSError, ValueError):
            pass

    # ---- the mini panel and the tray temperatures (main thread)
    def start_mini(self):
        if self.make_mini is None or self.mini is not None:
            return
        with self.lock:
            values = settings.clean(self.settings)
            x, y = settings.spot(self.settings)
        try:
            panel = self.make_mini(x, y, values["mini_opacity"], values["mini_click_through"])
            self.mini = panel if panel.start() else None
        except Exception:
            self.mini = None
        self._mini_applied = {"opacity": values["mini_opacity"], "through": values["mini_click_through"],
                              "shown": False, "theme": themes.DEFAULT}

    def toggle_mini(self):
        with self.lock:
            on = settings.clean(self.settings)["mini_panel"]
        if self.mini is not None:
            self._save_quietly({"mini_panel": not on})

    def _pump_mini(self):
        """What was done on the panel itself (its own menu, a drag)."""
        if self.mini is None:
            return
        while True:
            try:
                action = self.mini.actions.get_nowait()
            except queue.Empty:
                break
            what = action[0]
            if what == "hide":
                self._mini_applied["shown"] = False
                self._save_quietly({"mini_panel": False})
            elif what == "opacity":
                self._mini_applied["opacity"] = action[1]
                self._save_quietly({"mini_opacity": action[1]})
            elif what == "through":
                self._mini_applied["through"] = bool(action[1])
                self._save_quietly({"mini_click_through": bool(action[1])})
            elif what == "moved":
                self._save_quietly({"mini_x": int(action[1]), "mini_y": int(action[2])})

    # ---- the icon in the theme's colours (the window does its own: winstyle.style)
    def _icon_now(self):
        with self.lock:
            theme = settings.clean(self.settings)["theme"]
        return icon.existing(theme, self.icon_folder)

    def _sync_icon(self, theme):
        """A new theme: the tray icon at once, the shortcuts' icon file on a thread of its own (drawing the large picture
        takes a moment, and Explorer may too)."""
        if theme == self._icon_theme:
            return
        self._icon_theme = theme
        if self.tray is not None and hasattr(self.tray, "set_icon"):
            self.tray.set_icon(theme)
        if self.icon_places is None:
            return
        self._icon_wake.set()
        if self._icon_thread is None:
            self._icon_thread = threading.Thread(target=self._icon_work, daemon=True, name="icon")
            self._icon_thread.start()

    def _icon_work(self):
        """Always the newest theme: ones only passed by while picking are skipped."""
        while True:
            self._icon_wake.wait()
            self._icon_wake.clear()
            if self.stopped:
                return
            try:
                startup.set_icon(icon.file(self._icon_theme, self.icon_folder), self.icon_places)
            except Exception:
                pass  # a shortcut's picture is never worth stopping Vantage for

    # ---- the overlay (main thread)
    def start_overlay(self):
        if self.make_overlay is None or self.overlay is not None:
            return
        with self.lock:
            values = settings.clean(self.settings)
        look = (values["overlay_corner"], values["overlay_size"], values["overlay_bg"])
        try:
            made = self.make_overlay(*look)
            self.overlay = made if made.start() else None
        except Exception:
            self.overlay = None
        self._overlay_applied = {"look": look, "shown": False, "game": None, "theme": themes.DEFAULT}

    def toggle_overlay(self):
        if self.overlay is not None:
            with self.lock:
                self.overlay_on = not self.overlay_on

    def _sync_overlay(self, values, feed, snap_fn, now):
        """Put the look to use, show or hide it, and once a second (while it shows) hand it new rows."""
        overlay = self.overlay
        with self.lock:
            on = self.overlay_on
        if overlay is not None:
            if LINUX and on and overlay.problem():
                with self.lock:
                    on = self.overlay_on = False
            done = self._overlay_applied
            look = (values["overlay_corner"], values["overlay_size"], values["overlay_bg"])
            if done.get("look") != look:
                overlay.set_look(*look)
                done["look"] = look
            if done.get("theme", themes.DEFAULT) != values["theme"]:
                overlay.set_theme(values["theme"])
                done["theme"] = values["theme"]
            game = self.games.pid() if self.games is not None else None
            if done.get("game") != game:  # before show(), so it comes up on the game's screen
                overlay.set_game(game)
                done["game"] = game
            if on and (feed or not done.get("shown")):
                overlay.set_rows(minitext.overlay_lines(snap_fn(), values, now))
            if done.get("shown") != on:
                overlay.show(on)
                done["shown"] = on
        if self.tray is not None:
            hk = values["hotkey_overlay"] if self.hotkey_state.get("overlay") == "ok" else ""
            self.tray.overlay = None if overlay is None else {"shown": on, "hotkey": hk}

    def _sync_mini(self, now=None):
        """Put the settings to use: the panel shown or not, its opacity and click-through, the tray menu;
        once a second the panel's rows and the tray temperatures, from the snapshot already taken. The overlay
        too (_sync_overlay)."""
        self._pump_mini()
        with self.lock:
            values = settings.clean(self.settings)
        self._sync_icon(values["theme"])
        now = time.time() if now is None else now
        feed = now >= self._feed_due
        if feed:
            self._feed_due = now + FEED_SECS
        snap = self.readers.snapshot() if (feed and self.readers) else None
        panel = self.mini
        if panel is not None:
            done = self._mini_applied
            if done.get("opacity") != values["mini_opacity"]:
                panel.set_opacity(values["mini_opacity"])
                done["opacity"] = values["mini_opacity"]
            if done.get("through") != values["mini_click_through"]:
                panel.set_through(values["mini_click_through"])
                done["through"] = values["mini_click_through"]
            if done.get("theme", themes.DEFAULT) != values["theme"]:
                panel.set_theme(values["theme"])
                done["theme"] = values["theme"]
            if values["mini_panel"] and (feed or not done.get("shown")):
                if snap is None and self.readers:
                    snap = self.readers.snapshot()
                panel.set_rows(minitext.lines(snap, values))
            if done.get("shown") != values["mini_panel"]:
                panel.show(values["mini_panel"])
                done["shown"] = values["mini_panel"]
        if self.tray is not None:
            hk = values["hotkey_mini"] if self.hotkey_state.get("mini") == "ok" else ""
            self.tray.mini = None if panel is None else {"shown": values["mini_panel"],
                                                         "through": values["mini_click_through"], "hotkey": hk}
            if feed and self.tray.alive and hasattr(self.tray, "set_temps"):
                self.tray.set_temps(minitext.tray(snap, values, values["sensors"]) if values["tray_temps"] else None)

        def snap_fn():
            nonlocal snap
            if snap is None and self.readers:
                snap = self.readers.snapshot()
            return snap
        self._sync_overlay(values, feed, snap_fn, now)

    def _alert_notify(self, title, text):
        """An alert's Windows notification (readers thread). A click on it opens Settings, where alerts are listed."""
        return bool(self.tray and (self.tray.alive or LINUX) and self.tray.notify(title, text, warning=True, place=alerts.PLACE))

    # ---- main thread
    def open_window(self, place=None):
        if self.ui is not None and self.ui.running():
            if place:
                with self.lock:
                    self.goto = screens.valid(place)
            self.ui.bring_forward()
            return
        env = dict(os.environ)
        env.update(self.link.env())
        if place:
            env[ENV_SCREEN] = screens.valid(place)
        with self.lock:
            self.ui_hello = False
            token, self.token = self.token, ""
        if token:
            env["XDG_ACTIVATION_TOKEN"] = env["DESKTOP_STARTUP_ID"] = token
        self.ui_started = time.time()
        self.ui = self.make_ui(env)
        self._window_state(True)

    def close_window(self):
        if self.ui is not None:
            self.closing = True
            self.ui.close()
        self._check_ui()

    def on_hotkey(self, name):
        if name == "window":  # show / hide: hide only if it is the window in front, else bring it there
            ui = self.ui
            if ui is not None and ui.running() and getattr(ui, "in_front", lambda: False)():
                self.close_window()
            else:
                self.open_window()
        elif name == "mini":
            self.toggle_mini()
        elif name == "overlay":
            self.toggle_overlay()

    def _window_state(self, is_open):
        if self.tray:
            self.tray.window_open = is_open

    def _no_way_back(self, wait=10.0):
        """Linux: the window is closed and the tray icon went away (the desktop's extension was switched off): after a moment
        the window comes back, so Vantage never runs where nobody can reach it. False: the session is over, quit."""
        if not LINUX or self.tray is None or self.tray.alive or self.ui is not None:
            self._trayless = None
            return True
        if getattr(self.tray, "closed", False):
            return False
        now = time.monotonic()
        self._trayless = self._trayless or now
        if now - self._trayless >= wait:
            self._trayless = None
            self.open_window()
        return True

    def _check_ui(self):
        """Notice a window process that ended. Returns False if Vantage should quit."""
        if self.ui is None or self.ui.running():
            if self.ui is not None and not self.ui_hello and time.time() - self.ui_started > HELLO_WAIT:
                self.ui.close(wait=1)  # hung while starting
            else:
                return True
        code = self.ui.returncode
        with self.lock:
            hello = self.ui_hello
            to_tray = settings.clean(self.settings)["close_to_tray"]
        by_core, self.closing = self.closing, False
        self.ui = None
        self._window_state(False)
        if not hello:
            self._failed(code)
        if not (self.tray and self.tray.alive):
            return False  # no tray icon to come back from: closing the window quits
        if hello and not by_core and not to_tray:
            return False  # the user closed the window and asked for that to quit Vantage
        return True

    def _failed(self, code):
        where = UI_LOG if LINUX else "data\\logs\\ui.log"
        text = f"The {NAME} window could not open (code {code}). Details are in {where}."
        if LINUX and self.tray and self.tray.alive:  # the desktop may take its time: not on the main thread
            threading.Thread(target=self.tray.notify, args=(NAME, text, True), daemon=True, name="notify").start()
        elif self.tray and self.tray.alive:
            self.tray.notify(NAME, text, warning=True)
        elif LINUX:
            linux_app.tell(text)
        else:
            win32api.MessageBox(0, text, NAME, win32con.MB_OK | win32con.MB_ICONWARNING)

    def run(self, show=True):
        """Until Quit. `show`: open the window now (it opens anyway without a tray icon)."""
        if self.readers:
            self.readers.start()
        if not self.selftest:
            with self.lock:
                values = settings.clean(self.settings)
            self._apply_hotkeys(values)
            self.start_games()
            self.start_mini()
            self.start_overlay()
            self._sync_mini()
            if self.shortcut is not None:  # which hotkeys are on, for the screens that name them; the desktop may take its time
                threading.Thread(target=self._shortcut_view, args=(values,), daemon=True, name="hotkeys").start()
        if self.first_ui is not None:  # before the link answers, so its "hello" isn't taken for an earlier window's
            self.ui, self.first_ui, self.ui_started = self.first_ui, None, time.time()
            self._window_state(True)
            self.link.start()
        else:
            self.link.start()
            if show or not (self.tray and self.tray.alive):
                self.open_window()
        while True:
            self.beat()
            try:
                action = self.actions.get(timeout=0.5)
            except queue.Empty:
                action = None
            if action:
                kind = action[0]
                if kind == "quit":
                    break
                if kind == "token":
                    with self.lock:
                        self.token = str(action[1])[:400]
                    continue
                if kind == "open":
                    self.open_window(action[1] if len(action) > 1 else None)
                elif kind == "close":
                    self.close_window()
                elif kind == "hotkey":
                    self.on_hotkey(action[1] if len(action) > 1 else None)
                elif kind == "mini":
                    self.toggle_mini()
                elif kind == "overlay":
                    self.toggle_overlay()
                elif kind == "mini_through":
                    with self.lock:
                        through = settings.clean(self.settings)["mini_click_through"]
                    self._save_quietly({"mini_click_through": not through})
                elif kind == "toggle":
                    if self.ui is not None and self.ui.running():
                        self.close_window()
                    else:
                        self.open_window()
            if not self.selftest:
                try:
                    self._pump_games()
                    self._sync_mini()
                except Exception:
                    pass  # the panel and tray numbers are never worth stopping Vantage for
            if not self._check_ui() or not self._no_way_back():
                break
        self.close()

    def close(self):
        if self.stopped:
            return
        self.stopped = True
        self._icon_wake.set()
        if self.ui is not None:
            self.ui.close()
        if self.mini is not None:
            self.mini.stop()
            self.mini = None
        if self.overlay is not None:
            self.overlay.stop()
            self.overlay = None
        self.link.close()
        if self.games is not None:
            try:
                self.games.stop()  # saves the play going on and lets the FPS reader stop
            except Exception:
                pass
            if self.readers is not None:
                self.readers.games = None
        if self.readers:
            self.readers.stop()  # also ends the sensor reader
        if self.tray:
            self.tray.stop()


def run_selftest(timeout=40.0):
    """Open the real window, let the page check every screen, close it. Writes nothing to data\\:
    no tray icon, no instance mutex, settings only read, WebView2 in private mode, output piped."""
    core = Core(selftest=True, make_ui=lambda env: UiProcess(env, ("--selftest",), log_path=None).start())
    core.link.start()
    core.open_window()
    end = time.time() + timeout
    while time.time() < end and not core.selftest_done.is_set() and core.ui.running():
        core.selftest_done.wait(0.2)
    report = core.selftest_report
    ui = core.ui
    if ui is not None:
        try:
            ui.proc.wait(10)
        except subprocess.TimeoutExpired:
            ui.close(wait=2)
    output = ui.read_output() if ui else ""
    core.link.close()
    return report, (ui.returncode if ui else None), output
