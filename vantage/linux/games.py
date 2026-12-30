"""Games on Linux: which one is running, its frame rate, and one session per play. The play itself, its sums and the session are
../games.py's; here is only what Linux does differently.

Which game: Wayland tells no program which window is in front, so the processes are looked at instead (every CHECK_SECS). A game is
- a program on the Always list, whenever it runs; or
- one that writes a MangoHud log for Vantage: it was started with Vantage's launch option (play.sh); or
- one started from a game library folder (LIBRARIES) that has a graphics device open,
and never one on the Never list or a known non-game (games.NOT_GAMES). If several fit, the one with a log, else the biggest.
A play lasts until that process ends. Windows games (Wine, Proton) count by their own .exe name. Of a process, its program file,
the first word of its command line (Wine only: the .exe) and which devices it has open are looked at; nothing of it is kept but
the program's name and its library folder's name (the game's title).

Frame rate: only from MangoHud, only if the user switched that on (mangohud.py). Without it a play still counts, with "—" for FPS.
"""
import ntpath
import os

from .. import games
from . import mangohud

LIBRARIES = ("/steamapps/common/", "/games/", "/gog games/", "/itch/apps/")
NOT_LIBRARY = ("/steamapps/common/proton", "/steamapps/common/steamlinuxruntime", "/steamapps/common/steamworks", "/steamapps/common/steamvr/")
DEVICES = ("/dev/dri/renderD", "/dev/dri/card", "/dev/nvidia")
NO_LOG = "No frames from MangoHud. FPS needs the game to be started with Vantage's launch option (Gaming screen)."
PATIENCE = 20.0  # seconds a game gets for its first frames before Vantage says that it wasn't started with the launch option
SWITCHED_OFF = "FPS is switched off (Gaming screen)."


def library_title(path):
    """The game's folder in a game library ("Demo Game"), or ""."""
    low = path.lower()
    if any(part in low for part in NOT_LIBRARY):
        return ""
    for part in LIBRARIES:
        before, found, _ = low.partition(part)
        if found:
            rest = path[len(before) + len(found):].split("/")
            return rest[0].strip()[:60]
    return ""


class Processes:
    """The user's processes, from /proc. Only reads."""

    def __init__(self, proc="/proc"):
        self.proc = proc
        self._wine = {}  # process id: (its program file, start) -> the .exe's path

    def _read(self, pid, name):
        with open(f"{self.proc}/{pid}/{name}", "rb") as f:
            return f.read()

    def started(self, pid):
        """When the process started (kernel ticks), or None if it isn't running."""
        try:
            state, *rest = self._read(pid, "stat").rpartition(b")")[2].split()
            return None if state in (b"Z", b"X") else int(rest[18])
        except (OSError, ValueError, IndexError):
            return None

    def alive(self, pid, created):
        now = self.started(pid)
        return now is not None and (created is None or now == created)

    def path(self, pid):
        """The program a process runs: its file, or for Wine the .exe (only its name if its folder isn't known). "" if it can't be told."""
        try:
            path = os.readlink(f"{self.proc}/{pid}/exe").removesuffix(" (deleted)")
        except OSError:
            return ""
        if not os.path.basename(path).startswith("wine"):
            return path
        known = self._wine.get(pid)
        mark = (path, self.started(pid))
        if known is None or known[0] != mark:
            if len(self._wine) > 200:
                self._wine.clear()
            known = self._wine[pid] = (mark, self._wine_path(pid))
        return known[1]

    def _wine_path(self, pid):
        try:
            name = ntpath.basename(self._read(pid, "cmdline").split(b"\0")[0].decode("utf-8", "replace"))
            if not name.lower().endswith(".exe"):
                return ""
            for line in self._read(pid, "maps").decode("utf-8", "replace").splitlines():
                path = line.partition("/")[2]
                if path.lower().endswith("/" + name.lower()):
                    return "/" + path
            folder = os.readlink(f"{self.proc}/{pid}/cwd")
            return f"{folder}/{name}" if library_title(f"{folder}/{name}") else name
        except OSError:
            return ""

    def draws(self, pid):
        """It has a graphics device open."""
        place = f"{self.proc}/{pid}/fd"
        try:
            for number in os.listdir(place):
                try:
                    if os.readlink(f"{place}/{number}").startswith(DEVICES):
                        return True
                except OSError:
                    continue
        except OSError:
            pass
        return False

    def memory(self, pid):
        try:
            return int(self._read(pid, "statm").split()[1])
        except (OSError, ValueError, IndexError):
            return 0

    def find(self, always, never, logging=(), own=()):
        """(process id, path, start) of the game that is running, or None. logging: the processes with a MangoHud log."""
        best = None
        try:
            pids = [int(name) for name in os.listdir(self.proc) if name.isdigit()]
        except OSError:
            return None
        for pid in pids:
            path = self.path(pid) if pid not in own else ""
            name = games.exe_name(path)
            if not name or name in never or name in games.NOT_GAMES:
                continue
            if not (pid in logging or name in always or (library_title(path) and self.draws(pid))):
                continue
            created = self.started(pid)
            rank = (pid in logging, self.draws(pid), self.memory(pid))
            if created is not None and (best is None or rank > best[0]):
                best = (rank, (pid, path, created))
        return best[1] if best else None

    @staticmethod
    def title(path):
        """The library folder's name, else the program's."""
        return library_title(path) or os.path.splitext(os.path.basename(path or ""))[0] or "Game"


class NoTask:
    """In the place of the FPS reader's scheduled task: there is none on Linux."""

    def installed(self):
        return False

    def run(self):
        return None

    def want(self, on):
        pass


class Watcher(games.GameWatcher):
    def __init__(self, store=None, settings=None, readings=None, hud=None, source=None, **more):
        super().__init__(store=store, source=source or Processes(), task=NoTask(), settings=settings, readings=readings, **more)
        self.hud = hud or mangohud.MangoHud()

    def _wanted(self):
        return self.settings().get("mangohud") is True

    def _state(self):
        """(state, detail) of the FPS reading while no frames come in."""
        if not self.hud.on:
            return "off", SWITCHED_OFF
        problem = self.hud.problem()
        if problem:
            return "missing", problem
        play = self.play
        if not play:
            return "off", ""
        if play["last"] is None and self.clock() - play["start"] > PATIENCE:
            return "missing", NO_LOG
        return "waiting", ""

    def cleanup(self):
        try:
            self.hud.start(self._wanted())
        except (OSError, ValueError):
            pass  # apply() tries again
        self.status = self._state()

    def step(self, t):
        problem = None
        try:
            self.hud.apply(self._wanted())
        except (OSError, ValueError) as e:  # a full disk, a folder that can't be written to
            problem = ("error", f"Vantage can't write MangoHud's settings ({type(e).__name__}).")
        super().step(t)
        if not self.play or self.play["now"] is None:
            self.status = problem or self._state()

    def stop(self):
        super().stop()
        try:
            self.hud.stop()
        except (OSError, ValueError):
            pass

    def _look(self, t):
        always, never = games.lists(self.settings())
        found = self.source.find(always, never, set(self.hud.read(t)), (self.own_pid,))
        if found:
            self._begin(t, *found)

    def _ask(self, t):
        self.play["asked"] = t  # nothing to start; _state() says what is missing

    def _read(self):
        """This second's frames, in the shape the FPS reader's file has on Windows. The game may draw in another process than the
        one that was found (a launcher): the same game folder or the same program counts too."""
        play, t = self.play, self.clock()
        times = []
        for pid, new in self.hud.read(t).items():
            path = self.source.path(pid) if pid != play["pid"] else ""
            if pid == play["pid"] or games.exe_name(path) == play["exe"] or library_title(path) == play["title"]:
                times += new
        return {"time": t, "state": "running", "procs": [{"pid": play["pid"], "name": play["exe"], "mode": "", "ms": times}]} if times else None

    def finish(self, t):
        session = super().finish(t)
        self.status = self._state()
        return session

    def view(self):
        """As on Windows, and "hud": FPS is switched on. "quiet" in a play: no frames are to be expected, so nobody says "waiting"."""
        out = dict(super().view(), hud=self.hud.on)
        if out["play"] and out["state"] in ("off", "missing", "error"):
            out["play"]["quiet"] = True
        return out


def view(watcher, on):
    """What the Gaming screen shows about MangoHud."""
    hud = watcher.hud if watcher is not None else mangohud.MangoHud()
    return {"on": bool(on), "problem": hud.problem(), "installed": bool(hud.program()), "install": mangohud.install_command(),
            "option": mangohud.launch_option()}


def demo_view():
    """The same for the self-test, which looks at nothing here."""
    return {"on": False, "problem": "MangoHud isn't installed.", "installed": False, "install": mangohud.INSTALL[0][1],
            "option": mangohud.launch_option()}
