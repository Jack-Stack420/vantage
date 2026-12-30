"""Games: which game is running, its frame rate from the FPS reader, and one session per play.
(Adapted from the games module of an earlier monitor: its own task, mutex and file, sessions in data\\history.db
instead of CSV files. Nothing of the earlier monitor is imported or read.)

Detection (every CHECK_SECS, cheap): the window in front, its process's exe, and whether the window fills its
screen. A game is an exe on the Always list (setting games_always), or one started from a game library folder
(LIBRARIES) whose window fills a screen; never one on the Never list (games_never), a known non-game
(NOT_GAMES: browsers, launchers, Vantage itself...) or Vantage's own process. Once found, the play lasts until
that process ends (alt-tab doesn't end it). Programs are known by exe name and product name only: no command
lines, no window titles.

Frame rates: while a game runs, Vantage holds the mutex WANT and runs the scheduled task TASK
(tools\\fps-reader.ps1, elevated, PresentMon: it only listens to Windows' own frame events; nothing is injected
into or hooked onto the game). The reader writes FILE once a second and stops by itself when the mutex is gone:
the game ended, Vantage quit or crashed. At startup Vantage runs the task once without the mutex, which only
closes anything left over (cleanup()).

What it gives:
    view()  the play going on and the reader's state, plain data (the readers thread puts it in every snapshot,
            so the Overview, the mini panel and the per-second history all see the same numbers)
    each play's summary goes to store.Store.add_session() when it ends (sessions are kept for good).
1 % low is the frame rate at the 99th percentile frame time (the slowest 1 % of frames).
Nothing here changes any setting or hardware.
"""
import ctypes
import json
import os
import queue
import threading
import time
from ctypes import wintypes

from . import LINUX, sensors

TASK = "Vantage-FPS"
WANT = r"Local\Vantage-FPS-Want"  # held during a play (also in fps-reader.ps1)
FILE = os.path.join(sensors.DATA_DIR, "fps.json")
READER = os.path.join(sensors.CODE_DIR, "fps-reader.ps1")
CHECK_SECS = 2.0  # the window in front
STALE = 3.0  # an fps.json older than this is not used
RETRY_SECS = 5.0  # no fresh "running" from the reader this long during a play: run the task again
SETUP_HINT = ("Run tools\\setup-vantage.ps1 once more in an admin PowerShell (it adds the FPS reader), "
              "then restart Vantage.")
LIBRARIES = ("\\steamapps\\common\\", "\\epic games\\", "\\gog galaxy\\games\\", "\\gog games\\", "\\xboxgames\\",
             "\\ea games\\", "\\electronic arts\\", "\\riot games\\", "\\ubisoft game launcher\\games\\",
             "\\battle.net\\games\\", "\\blizzard games\\", "\\games\\")
NOT_GAMES = {
    # browsers and web views
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe",
    "msedgewebview2.exe", "iexplore.exe", "arc.exe",
    # launchers, chat, overlays
    "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "galaxyclient.exe", "battle.net.exe",
    "eadesktop.exe", "origin.exe", "upc.exe", "riotclientservices.exe", "riotclientux.exe", "xboxpcapp.exe",
    "gamebar.exe", "discord.exe", "nvidia app.exe", "nvcontainer.exe", "nzxt cam.exe",
    # Windows, video, Vantage (its own exe, or Python) and tools
    "explorer.exe", "dwm.exe", "applicationframehost.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "lockapp.exe", "taskmgr.exe", "vlc.exe", "mpc-hc64.exe", "mpc-be64.exe",
    "vantage.exe", "python.exe", "pythonw.exe", "llama-server.exe", "ollama.exe", "ollama app.exe", "conhost.exe",
    "windowsterminal.exe", "code.exe", "claude.exe"}
if LINUX:  # what may lie in a library folder or be put on the Always list there; Wine's own programs
    NOT_GAMES |= {"steam", "steamwebhelper", "steam-runtime-launcher-service", "reaper", "pressure-vessel-wrap", "pv-adverb", "srt-bwrap",
                  "gameoverlayui", "heroic", "lutris", "bottles", "mangohud", "gamescope", "gamemoded", "bash", "sh", "dash", "python3",
                  "firefox", "chrome", "chromium", "brave", "discord", "code", "claude", "gnome-shell", "xwayland", "nautilus", "vlc", "mpv",
                  "wineserver", "services.exe", "winedevice.exe", "plugplay.exe", "svchost.exe", "rpcss.exe", "tabtip.exe", "wineboot.exe",
                  "xalia.exe", "iscriptevaluator.exe"}
BIN = 0.1  # ms: the 1 % low histogram's step
TOP_MS = 1000.0  # longer frames count as this
MAX_LIST = 200  # names on the Always / Never lists
STATES = ("off", "waiting", "on", "missing", "error")


def exe_name(path):
    return os.path.basename(path or "").lower()


def is_game(path, fills, always, never):
    """True if the exe at `path` counts as a game (see the module's note). always / never: lower-case exe names."""
    name = exe_name(path)
    if not name or name in never or name in NOT_GAMES:
        return False
    if name in always:
        return True
    low = (path or "").lower()
    return bool(fills) and any(folder in low for folder in LIBRARIES)


def valid_name(text):
    """An exe name for the Always / Never lists: "game.exe", no folders. Linux: any file name."""
    if LINUX:
        return (isinstance(text, str) and 1 < len(text) <= 80 and text.strip() == text and "/" not in text and text.isprintable())
    return (isinstance(text, str) and 4 < len(text) <= 80 and text.lower().endswith(".exe")
            and not any(c in text for c in '\\/:*?"<>|') and text.strip() == text)


LIST_KINDS = ("always", "never", "none")  # put a name on the Always list, the Never list, or neither


def change_list(values, name, kind):
    """The Gaming screen's list buttons. Returns the new {"games_always": [...], "games_never": [...]} (sorted,
    lower case) with `name` on the `kind` list and off the other one ("none": off both). Raises ValueError with
    a reason to show for a name that isn't "game.exe", a non-game Vantage never counts, or a full list."""
    if kind not in LIST_KINDS:
        raise ValueError("expected always, never or none")
    if not valid_name(name):
        raise ValueError("Type a program's file name (no folders)" if LINUX else "Type a program's file name, such as game.exe (no folders)")
    name = name.lower()
    if kind == "always" and name in NOT_GAMES:
        raise ValueError(f"{name} is never counted as a game (browsers, launchers, Vantage itself)")
    always, never = lists(values)
    always.discard(name)
    never.discard(name)
    if kind != "none":
        target = always if kind == "always" else never
        if len(target) >= MAX_LIST:
            raise ValueError(f"The list is full ({MAX_LIST} names)")
        target.add(name)
    return {"games_always": sorted(always), "games_never": sorted(never)}


def lists(values):
    """(always, never) as sets of lower-case exe names from the settings; anything odd is left out."""
    out = []
    for key in ("games_always", "games_never"):
        names = values.get(key) if isinstance(values, dict) else None
        out.append({n.lower() for n in (names if isinstance(names, list) else [])[:MAX_LIST] if valid_name(n)})
    return tuple(out)


class FrameStats:
    """Frame times added up without keeping them: frames, total ms and a 0.1 ms histogram."""

    def __init__(self):
        self.frames, self.total = 0, 0.0
        self.bins = [0] * (int(TOP_MS / BIN) + 1)

    def add(self, times):
        for ms in times:
            if ms > 0:
                self.frames += 1
                self.total += ms
                self.bins[min(len(self.bins) - 1, int(ms / BIN))] += 1

    def fps(self):
        return self.frames * 1000.0 / self.total if self.total else None

    def p99_ms(self):
        """The frame time 99 % of frames were no slower than."""
        if not self.frames:
            return None
        need, seen = self.frames * 0.99, 0
        for i, count in enumerate(self.bins):
            seen += count
            if seen >= need:
                return (i + 1) * BIN
        return TOP_MS

    def low1(self):
        p99 = self.p99_ms()
        return 1000.0 / p99 if p99 else None


def p99(times):
    s = FrameStats()
    s.add(times)
    return s.p99_ms()


# ---- Windows
class _Rect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _Rect), ("rcWork", _Rect), ("dwFlags", ctypes.c_ulong)]


class Foreground:
    """The window in front: (process id, exe path, fills its screen, creation time) or None. A few Win32
    calls; a process's path and start are looked up once and kept while it runs. Only reads."""

    def __init__(self):
        self.user32, self.kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.MonitorFromWindow.restype = wintypes.HANDLE
        self.user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        self.user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.c_void_p)
        self.user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.c_void_p)
        self.user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
        self.kernel32.OpenProcess.restype = wintypes.HANDLE
        self.kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        self.kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        self.kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                             ctypes.c_void_p)
        self.kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.c_void_p,) * 4
        self._paths = {}  # pid -> (path, created)

    def now(self):
        u = self.user32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None
        path, created = self._process(pid.value)
        return pid.value, path, self._fills(hwnd), created

    def _times(self, handle):
        times = [wintypes.FILETIME() for _ in range(4)]
        if not self.kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return None
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime

    def _process(self, pid):
        known = self._paths.get(pid)
        if known and self.alive(pid, known[1]):
            return known
        if len(self._paths) > 64:
            self._paths.clear()
        found = ("", None)
        handle = self.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            try:
                size = wintypes.DWORD(1024)
                buf = ctypes.create_unicode_buffer(1024)
                path = buf.value if self.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
                found = (path, self._times(handle))
            finally:
                self.kernel32.CloseHandle(handle)
        self._paths[pid] = found
        return found

    def alive(self, pid, created):
        """The process with this id and start time still runs."""
        handle = self.kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)  # + SYNCHRONIZE
        if not handle:
            return False
        try:
            if self.kernel32.WaitForSingleObject(handle, 0) == 0:  # signalled: it ended
                return False
            if created is None:
                return True
            now = self._times(handle)
            return True if now is None else now == created
        finally:
            self.kernel32.CloseHandle(handle)

    def _fills(self, hwnd):
        u = self.user32
        rect, info = _Rect(), _MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if not u.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        monitor = u.MonitorFromWindow(hwnd, 2)  # nearest
        if not monitor or not u.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return False
        m = info.rcMonitor
        return rect.left <= m.left and rect.top <= m.top and rect.right >= m.right and rect.bottom >= m.bottom

    @staticmethod
    def title(path):
        """The game's name from its exe's version info (product name), else the exe's name."""
        stem = os.path.splitext(os.path.basename(path or ""))[0] or "Game"
        try:
            import win32api
            pairs = win32api.GetFileVersionInfo(path, "\\VarFileInfo\\Translation")
            for lang, page in pairs or []:
                for key in ("ProductName", "FileDescription"):
                    value = win32api.GetFileVersionInfo(path, f"\\StringFileInfo\\{lang:04x}{page:04x}\\{key}")
                    if value and value.strip() and len(value.strip()) <= 60:
                        return value.strip()
        except Exception:
            pass
        return stem


class FpsTask:
    """The scheduled task (run by its fixed name, as the sensor reader's) and the mutex that keeps it reading.
    run() returns None or what went wrong."""

    def __init__(self, task=TASK, reader=READER, want=WANT):
        self.tasks = sensors.Tasks(task=task, reader=reader)
        self.mutex = sensors.Want(want)

    def installed(self):
        return self.tasks.installed()

    def run(self):
        return self.tasks.run()

    def want(self, on):
        if on:
            self.mutex.hold()
        else:
            self.mutex.release()


# ---- the watcher
class GameWatcher:
    """Runs on its own thread once start() is called. `source` is a Foreground, `task` an FpsTask, `store` a
    store.Store for the sessions (or None), `readings()` gives (CPU °C, GPU °C, GPU busy %) from the snapshot
    Vantage already took, `settings()` the current settings (for the Always / Never lists)."""

    def __init__(self, store=None, source=None, task=None, path=FILE, settings=None, readings=None,
                 clock=time.time, own_pid=None):
        self.store, self.path, self.clock = store, path, clock
        self.source, self.task = source, task
        self.settings = settings or (lambda: {})
        self.readings = readings or (lambda: (None, None, None))
        self.own_pid = os.getpid() if own_pid is None else own_pid
        self.lock = threading.Lock()
        self.events = queue.Queue(maxsize=100)  # ("started", title) / ("ended", title), for the overlay (step 9)
        self.play = None  # the play going on (see _begin)
        self.status = ("off", "")  # of the FPS reader: one of STATES, and a detail
        self.missing = False  # the task isn't set up (found at cleanup and at each play)
        self.saved = 0  # sessions written since start
        self.store_error = None
        self._check_due = 0.0
        self._quit = threading.Event()
        self._thread = None

    # ---- the thread
    def start(self):
        if self.source is None:
            self.source = Foreground()
        if self.task is None:
            self.task = FpsTask()
        self._thread = threading.Thread(target=self._run, daemon=True, name="games")
        self._thread.start()
        return self

    def stop(self):
        self._quit.set()
        if self._thread:
            self._thread.join(timeout=15)
        self.finish(self.clock())

    def _run(self):
        self.cleanup()
        while not self._quit.is_set():
            try:
                self.step(self.clock())
            except Exception:  # a bad moment must not stop the watcher
                pass
            self._quit.wait(1.0 if self.play else CHECK_SECS)

    def cleanup(self):
        """At startup: the task without the mutex only closes a session left over."""
        try:
            if self.task.installed():
                self.missing = False
                self.task.want(False)
                self.task.run()
            else:
                self.missing = True
                self.status = ("missing", SETUP_HINT)
        except Exception as e:
            self.status = ("error", f"{type(e).__name__}: {e}")

    # ---- one step
    def step(self, t):
        if self.play:
            self._during(t)
        if not self.play and t >= self._check_due:
            self._check_due = t + CHECK_SECS
            self._look(t)

    def _look(self, t):
        front = self.source.now()
        if not front:
            return
        pid, path, fills, created = front
        always, never = lists(self.settings())
        if pid == self.own_pid or not is_game(path, fills, always, never) or not self.source.alive(pid, created):
            return
        self._begin(t, pid, path, created)

    def _begin(self, t, pid, path, created):
        title = str(self.source.title(path))[:60]
        with self.lock:
            self.play = {"pid": pid, "created": created, "exe": exe_name(path)[:80], "title": title, "start": t,
                         "stats": FrameStats(), "seconds": 0, "max_cpu": None, "max_gpu": None, "util_sum": 0.0,
                         "util_n": 0, "modes": {}, "now": None, "asked": None, "last": None}
        self._event(("started", title))
        self._ask(t)

    def _event(self, event):
        try:
            self.events.put_nowait(event)
        except queue.Full:
            pass

    def _ask(self, t):
        """Hold the mutex and run the task (again)."""
        try:
            if not self.task.installed():
                self.missing = True
                self.status = ("missing", SETUP_HINT)
                self.play["asked"] = t
                return
            self.missing = False
            self.task.want(True)  # before the task runs, so the reader sees it at once
            problem = self.task.run()
            self.status = ("error", problem) if problem else ("waiting", "")
        except Exception as e:
            self.status = ("error", f"{type(e).__name__}: {e}")
        self.play["asked"] = t

    def _during(self, t):
        play = self.play
        _, never = lists(self.settings())
        if not self.source.alive(play["pid"], play["created"]) or play["exe"] in never:
            self.finish(t)
            return
        cpu, gpu, util = (list(self.readings() or ()) + [None] * 3)[:3]
        for key, value in (("max_cpu", cpu), ("max_gpu", gpu)):
            if _num(value) and (play[key] is None or value > play[key]):
                play[key] = value
        if _num(util):
            play["util_sum"] += util
            play["util_n"] += 1
        data = self._read()
        fresh = data and _num(data.get("time")) and abs(t - data["time"]) <= STALE
        if fresh and data.get("state") == "running":
            self.status = ("on", "")
            play["last"] = t
            self._second(play, data)
        else:
            if fresh and data.get("state") == "error":
                self.status = ("error", "; ".join(str(e) for e in data.get("errors") or [])[:200] or "the reader failed")
            with self.lock:
                play["now"] = None
            quiet_since = play["last"] or play["asked"] or play["start"]
            if t - quiet_since >= RETRY_SECS and t - (play["asked"] or 0) >= RETRY_SECS:
                self._ask(t)  # the task ended (or never started): run it again

    def _read(self):
        try:
            with open(self.path, encoding="utf-8-sig") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def _second(self, play, data):
        procs = [p for p in data.get("procs") or [] if isinstance(p, dict)]
        mine = [p for p in procs if p.get("pid") == play["pid"]]
        if not mine:  # a launcher's child, or the game's own helper process: same exe name
            mine = [p for p in procs if str(p.get("name", "")).lower() == play["exe"]]
        times = [float(ms) for p in mine for ms in (p.get("ms") or [])
                 if _num(ms) and 0 < ms < 60000][:5000]
        if not times:
            with self.lock:
                play["now"] = None
            return
        mode = str(mine[0].get("mode") or "")[:60]
        with self.lock:
            play["stats"].add(times)
            play["seconds"] += 1
            play["modes"][mode] = play["modes"].get(mode, 0) + 1
            play["now"] = {"fps": len(times) * 1000.0 / sum(times), "ms": sum(times) / len(times),
                           "p99": p99(times), "mode": mode}

    def finish(self, t):
        """End the play going on: let the reader stop, and save its session."""
        with self.lock:
            play, self.play = self.play, None
        if not play:
            return None
        try:
            self.task.want(False)  # the reader sees the mutex gone and stops, closing its trace session
        except Exception:
            pass
        self.status = ("missing", SETUP_HINT) if self.missing else ("off", "")
        stats = play["stats"]
        modes = play["modes"]
        session = {"start": play["start"], "end": t, "game": play["title"], "exe": play["exe"],
                   "seconds": max(0.0, t - play["start"]), "avg_fps": stats.fps(), "low1_fps": stats.low1(),
                   "max_cpu": play["max_cpu"], "max_gpu": play["max_gpu"],
                   "avg_gpu_util": play["util_sum"] / play["util_n"] if play["util_n"] else None,
                   "fps_seconds": play["seconds"], "present_mode": max(modes, key=modes.get) if modes else ""}
        if self.store is not None:
            try:
                self.store.add_session(session)
                self.saved += 1
                self.store_error = None
            except Exception as e:
                self.store_error = f"{type(e).__name__}: {e}"
        self._event(("ended", play["title"]))
        return session

    # ---- for the rest of Vantage (any thread)
    def pid(self):
        """The running game's process id, or None (the overlay goes to that game's screen)."""
        with self.lock:
            return self.play["pid"] if self.play else None

    def view(self):
        """{"state", "detail", "play"}: play is None or {"title", "exe", "start", "seconds", "fps" / "low1"
        (the whole play so far), "now": {"fps", "ms", "p99", "mode"} or None (this second)}. Plain data."""
        state, detail = self.status
        with self.lock:
            play = self.play
            if not play:
                return {"state": state, "detail": detail, "play": None}
            out = {"title": play["title"], "exe": play["exe"], "start": play["start"],
                   "seconds": max(0.0, self.clock() - play["start"]),
                   "now": dict(play["now"]) if play["now"] else None,
                   "fps": play["stats"].fps(), "low1": play["stats"].low1()}
        return {"state": state, "detail": detail, "play": out}


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v not in (float("inf"), float("-inf"))


# ---- words for the window
def status_text(state):
    """The sidebar chip's words for a reader state."""
    return {"off": "off until a game", "waiting": "starting", "on": "on", "missing": "not set up",
            "error": "error"}.get(state, str(state))


def demo_sessions(t):
    """Made-up past plays for the self-test, in Store.sessions()'s shape (newest first)."""
    def one(i, ago, secs, title, exe, fps, low, cpu, gpu):
        return {"id": i, "start": t - ago, "end": t - ago + secs, "game": title, "exe": exe, "seconds": float(secs),
                "avg_fps": fps, "low1_fps": low, "max_cpu": cpu, "max_gpu": gpu, "avg_gpu_util": 92.0,
                "fps_seconds": secs - 10, "present_mode": "Hardware: Independent Flip"}
    return [one(3, 86400, 2400, "Demo Game", "demogame.exe", 131.0, 88.0, 71.0, 69.0),
            one(2, 3 * 86400, 5400, "Sample Racer", "racer.exe", 92.5, 61.2, 78.0, 74.0),
            one(1, 5 * 86400, 1800, "Demo Game", "demogame.exe", 127.0, 85.0, 70.0, 68.0)]


def demo_library(t):
    """The game library the demo sessions add up to, in Store.games()'s shape."""
    return [{"game": "Sample Racer", "exe": "racer.exe", "seconds": 5400.0, "plays": 1, "avg_fps": 92.5,
             "low1_fps": 61.2, "last": t - 3 * 86400},
            {"game": "Demo Game", "exe": "demogame.exe", "seconds": 4200.0, "plays": 2, "avg_fps": 129.3,
             "low1_fps": 86.7, "last": t - 86400}]


def demo_view(t, playing=True):
    """A made-up play for the self-test (which runs no watcher), in view()'s shape."""
    if not playing:
        return {"state": "off", "detail": "", "play": None}
    return {"state": "on", "detail": "", "play": {
        "title": "Demo Game", "exe": "demogame.exe", "start": t - 754, "seconds": 754.0,
        "now": {"fps": 143.6, "ms": 6.96, "p99": 10.2, "mode": "Hardware: Independent Flip"},
        "fps": 139.2, "low1": 97.8}}
