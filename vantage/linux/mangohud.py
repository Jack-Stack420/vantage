"""Frame times through MangoHud, a program of its own (https://github.com/flightlessmango/MangoHud) that loads into the game.

Vantage itself never loads anything into a game, so this is off until the user switches it on (setting "mangohud", Gaming
screen), Vantage never installs MangoHud, and only games started through play.sh get it:
- play.sh looks at the first line of Vantage's own MangoHud settings (CONF). Only if that says "on" does it start the game
  with MangoHud; otherwise the game starts as if play.sh weren't there. The user's own MangoHud settings are never touched.
- MangoHud then writes one line per frame into LOGS; read() takes the new lines once a second. Nothing of MangoHud's own
  display is shown: the numbers appear in Vantage and its overlay (panels.py).
- MangoHud reads CONF again whenever it changes, so switching on and off also works during a game (it stays loaded until the
  game ends, but does nothing).

Read in MangoHud's source for 0.6.9 (Ubuntu 24.04), 0.7.2 and 0.8.1:
- Without a settings file it shows its display, so CONF is never deleted, only made quiet (QUIET).
- 0.7 and 0.8 don't start a log while "no_display" is set, so there the display is on, but far outside the picture.
- The log is opened for appending and each line is written at once, so it can be emptied while the game goes on.
Everything here runs on the games thread.
"""
import os
import shlex
import shutil
import time

from .. import CACHE, CONFIG, ROOT

CONF = os.path.join(CONFIG, "MangoHud.conf")
LOGS = os.path.join(CACHE, "mangohud")
PLAY = os.path.join(ROOT, "vantage", "linux", "play.sh")
ON, OFF = "# vantage: on", "# vantage: off"  # the first line of CONF (play.sh)
SIZE = 4096  # CONF always has this length: one write in place is one change for MangoHud, never half a file
EMPTY_AT = 4_000_000  # bytes: a log longer than this is emptied (it has been read)
CHUNK = 8_000_000  # bytes read of a log at once
FORGET = 20.0  # seconds without new lines before a log nobody writes any more is deleted
KEYS = ("toggle_hud", "toggle_hud_position", "toggle_logging", "toggle_fps_limit", "reload_cfg", "upload_log", "upload_logs")
NEW_KEYS = ("toggle_preset", "reset_fps_metrics")  # from 0.7 on
QUIET = ["no_display"]
INSTALL = (("apt", "sudo apt install mangohud"), ("dnf", "sudo dnf install mangohud"), ("pacman", "sudo pacman -S mangohud"),
           ("zypper", "sudo zypper install mangohud"))


def install_command(which=shutil.which):
    """How to get MangoHud here, as a command for a terminal; "" if that isn't known."""
    return next((command for program, command in INSTALL if which(program)), "")


def launch_option():
    """What goes into Steam's launch options."""
    return f"{shlex.quote(PLAY)} %command%"


def settings_text(on, reading, old, folder):
    """The text of CONF. on: games started through play.sh load MangoHud. reading: Vantage reads its log now. old: a MangoHud
    before 0.7."""
    lines = [ON if on else OFF, "# Written by Vantage for games started with its launch option. Changes here are lost."]
    lines += [f"{key}=" for key in KEYS + (() if old else NEW_KEYS)]  # none of MangoHud's own keys do anything
    if not (on and reading):
        lines += QUIET
    else:
        lines += [f"output_folder={folder}", "log_interval=0", "autostart_log=1"]
        lines += QUIET if old else ["position=top-left", "offset_x=30000", "offset_y=30000", "alpha=0", "background_alpha=0", "fps=0",
                                    "frame_timing=0", "frametime=0", "cpu_stats=0", "gpu_stats=0"]
    text = "\n".join(lines) + "\n"
    if len(text.encode()) > SIZE:
        raise ValueError("the folder's name is too long")
    return text + "\n" * (SIZE - len(text.encode()))


def _before_07(program):
    """A MangoHud before 0.7: its start script doesn't know --version yet."""
    try:
        with open(program or "", encoding="utf-8", errors="replace") as f:
            return "--version" not in f.read(20000)
    except OSError:
        return False


class Log:
    """One log file: what was read of it, and which process writes it."""

    def __init__(self, path, t):
        self.path, self.seen, self.grew = path, t, t
        self.offset, self.rest, self.columns = 0, b"", None
        self.pid = None

    def read(self, t):
        """The frame times (ms) written since the last call."""
        with open(self.path, "r+b") as f:
            size = os.fstat(f.fileno()).st_size
            if size < self.offset:
                self.offset, self.rest = 0, b""
            if size == self.offset:
                return []
            f.seek(self.offset)
            data = f.read(CHUNK)
            self.offset += len(data)
            self.grew = t
            if self.offset > EMPTY_AT and self.offset == size:
                f.truncate(0)
                self.offset = 0
        *lines, self.rest = (self.rest + data).split(b"\n")
        out = []
        for line in lines:
            cells = line.decode("ascii", "replace").strip().split(",")
            if "frametime" in cells and "fps" in cells:
                self.columns = (cells.index("frametime"), cells.index("elapsed") if "elapsed" in cells else None)
            elif self.columns:
                ms = _frame(cells, *self.columns)
                if ms:
                    out.append(ms)
        return out


def _frame(cells, at, elapsed):
    """A line's frame time in ms, or None. The first frame of a log began before it (its time since the last one MangoHud saw)."""
    try:
        ms = float(cells[at])
        if not 0 < ms < 60000 or (elapsed is not None and ms * 1e6 > float(cells[elapsed])):
            return None
        return ms
    except (ValueError, IndexError):
        return None


class MangoHud:
    def __init__(self, conf=CONF, folder=LOGS, proc="/proc", which=shutil.which):
        self.conf, self.folder, self.proc, self.which = conf, folder, proc, which
        self.on = False
        self._written = None
        self._found, self._found_until, self._old = None, 0.0, False
        self._logs = {}
        self._search_due = 0.0

    # ---- is it there, and its settings
    def program(self):
        """MangoHud's path, or None if it isn't installed (looked at every 5 s)."""
        now = time.monotonic()
        if now >= self._found_until:
            self._found, self._found_until = self.which("mangohud"), now + 5
            self._old = _before_07(self._found)
        return self._found

    def problem(self):
        """Why it can't be used, or ""."""
        if "#" in self.folder or "\n" in self.folder:
            return "MangoHud can't write to a folder with # in its name."
        return "" if self.program() else "MangoHud isn't installed."

    def _write(self, on, reading, always=False):
        text = settings_text(on, reading, bool(self.program()) and self._old, self.folder)
        if (text == self._written and not always) or (not on and not os.path.exists(self.conf)):
            return  # never made for someone who doesn't use it
        os.makedirs(os.path.dirname(self.conf), exist_ok=True)
        f = os.open(self.conf, os.O_WRONLY | os.O_CREAT, 0o600)
        try:
            os.pwrite(f, text.encode(), 0)
            if os.fstat(f).st_size != SIZE:
                os.ftruncate(f, SIZE)
        finally:
            os.close(f)
        self._written = text

    def start(self, on):
        """When Vantage starts: logs of an earlier time go, and CONF is written again even if it is the same, so that a game
        that is already running starts a new log."""
        self.on = bool(on)
        self._logs.clear()
        for path in self._files(".csv"):
            _remove(path)
        self.apply(on, always=True)

    def apply(self, on, always=False):
        self.on = bool(on)
        reading = self.on and not self.problem()
        if reading:
            os.makedirs(self.folder, mode=0o700, exist_ok=True)
        self._write(self.on, reading, always)

    def stop(self):
        """Vantage ends: a game going on logs no more. The setting stays."""
        self._write(self.on, False)
        self._logs.clear()

    # ---- the logs
    def _files(self, end):
        try:
            return [e.path for e in os.scandir(self.folder) if e.name.endswith(end) and e.is_file(follow_symlinks=False)]
        except OSError:
            return []

    def read(self, t):
        """{process id: [frame times in ms since the last call]} of every game that logs now; an empty list for one that made no
        frame. A log whose process isn't found yet waits (its lines stay in the file)."""
        out = {}
        if not self.on:
            return out
        found = set()
        for path in self._files(".csv"):
            if path.endswith("_summary.csv"):  # MangoHud's own sum at the end of a log
                _remove(path)
                continue
            found.add(path)
            self._logs.setdefault(path, Log(path, t))
        for path in set(self._logs) - found:
            del self._logs[path]
        self._find_writers(t)
        for log in list(self._logs.values()):
            if log.pid is None:
                if t - log.seen > FORGET:
                    self._forget(log)
                continue
            try:
                out.setdefault(log.pid, []).extend(log.read(t))
            except OSError:
                self._forget(log)
                continue
            if t - log.grew > FORGET and log.path not in self._open_logs(log.pid):
                self._forget(log)
        return out

    def _forget(self, log):
        self._logs.pop(log.path, None)
        _remove(log.path)

    def _find_writers(self, t):
        """Which process has each new log open: the known ones first; all of the user's at most every 2 s."""
        new = {log.path: log for log in self._logs.values() if log.pid is None}
        if not new:
            return
        known = {log.pid for log in self._logs.values() if log.pid}
        for pids in (known, None):
            if pids is None:
                if t < self._search_due:
                    return
                self._search_due = t + 2.0
                pids = [int(name) for name in os.listdir(self.proc) if name.isdigit()]
            for pid in pids:
                for path in self._open_logs(pid):
                    if path in new:
                        new.pop(path).pid = pid
                if not new:
                    return

    def _open_logs(self, pid):
        """The logs of ours that process `pid` has open. By file, not by name: a game in Steam's container may see another path."""
        out, place = [], f"{self.proc}/{pid}/fd"
        try:
            for number in os.listdir(place):
                try:
                    if not os.readlink(f"{place}/{number}").endswith(".csv"):
                        continue
                    there = os.stat(f"{place}/{number}")
                    out += [path for path in self._logs if _same(path, there)]
                except OSError:
                    continue
        except OSError:
            pass
        return out


def _same(path, there):
    try:
        here = os.stat(path)
    except OSError:
        return False
    return (here.st_dev, here.st_ino) == (there.st_dev, there.st_ino)


def _remove(path):
    try:
        os.unlink(path)
    except OSError:
        pass
