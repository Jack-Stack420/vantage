"""The core process on Linux: only one Vantage at a time, the window process, and putting Vantage together.

Closing the window leaves Vantage in the tray (tray.py) where the desktop shows one; without one it quits (core.py).
"""
import fcntl
import glob
import os
import queue
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zlib

from .. import DATA, NAME
from . import watchdog
from .shortcut import LATE  # noqa: F401  (core.py)

SHOW, TOGGLE = b"show", b"toggle"  # what another start may ask of the running Vantage; a token may follow after a space
ASKS = {SHOW: ("open",), TOGGLE: ("hotkey", "window"), b"toggle-overlay": ("hotkey", "overlay"), b"toggle-mini": ("hotkey", "mini")}


# ---- one Vantage per history, whichever copy of the program it is (on Windows: one per folder, instance.py)
def _place(kind):
    folder = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return os.path.join(folder, f"vantage-{os.getuid()}-data-{zlib.crc32(DATA.encode()):08x}.{kind}")


def older_running():
    """Whether a Vantage before 0.23.0 runs: it named its lock after its program folder, so claim() doesn't see it, and two
    would write the same history."""
    mine = re.compile(rf"vantage-{os.getuid()}-[0-9a-f]{{8}}\.lock$")
    for path in glob.glob(os.path.join(os.path.dirname(_place("lock")), "vantage-*.lock")):
        if mine.fullmatch(os.path.basename(path)):
            try:
                with open(path) as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # let go again right away
            except BlockingIOError:
                return True
            except OSError:
                pass
    return False


class Instance:
    """The lock a running Vantage holds (Linux lets go of it however Vantage ends), and the socket a second start asks it
    to show its window through."""

    def __init__(self, lock=None, address=None):
        self.lock_path, self.address = lock or _place("lock"), address or _place("sock")
        self.lock = self.socket = None

    def claim(self, wait=10.0):
        """True to run, False if a running Vantage was asked to show its window instead. One that is starting or closing
        may not answer yet, so this keeps trying; after `wait` seconds of no answer it says False too, with a message."""
        end = time.time() + wait
        while True:
            lock = open(self.lock_path, "a")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.lock = lock
                return True
            except OSError:
                lock.close()
            if self.ask_running():
                return False
            if time.time() > end:
                print(f"{NAME} is already running but doesn't answer. End it first (System Monitor), then start it again.",
                      file=sys.stderr)
                return False
            time.sleep(0.1)

    def ask_running(self, what=SHOW):
        """Ask the running Vantage to show its window (or to show / hide it). False if none answers. On Wayland the desktop
        hands the program a token that lets it put a window in front: it goes along."""
        token = os.environ.get("XDG_ACTIVATION_TOKEN") or os.environ.get("DESKTOP_STARTUP_ID") or ""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(2)
                s.connect(self.address)
                s.sendall((what + b" " + token.encode()).strip()[:500])
                return s.recv(2) == b"ok"
        except OSError:
            return False

    def listen(self, actions):
        """Put ("open",) on the core's queue whenever a second start asks. Only with the lock held."""
        try:
            os.unlink(self.address)  # left by one that crashed: the lock says it isn't running
        except OSError:
            pass
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.bind(self.address)
        os.chmod(self.address, 0o600)
        self.socket.listen(4)
        threading.Thread(target=self._serve, args=(actions,), daemon=True, name="instance").start()

    def _serve(self, actions):
        while True:
            try:
                conn, _ = self.socket.accept()
            except OSError:
                return  # closed
            with conn:
                try:
                    conn.settimeout(2)
                    what, _, token = conn.recv(512).partition(b" ")
                    if what in ASKS:
                        if token and what in (SHOW, TOGGLE):  # only the window comes to the front
                            actions.put(("token", token.decode("utf-8", "replace")))
                        actions.put(ASKS[what])
                        conn.sendall(b"ok")
                except OSError:
                    pass

    def close(self):
        if self.socket is not None:
            self.socket.close()
            try:
                os.unlink(self.address)
            except OSError:
                pass
            self.socket = None
        if self.lock is not None:
            self.lock.close()
            self.lock = None


# ---- the window process, from the core's side (core.UiProcess; window.listen() answers)
def ask(ui, what):
    """Send the window process a signal. False if it isn't running."""
    if not ui.running():
        return False
    ui.proc.send_signal(what)
    return True


def dump(ui, wait=0.5):
    """Have a window that doesn't close write down where it is stuck (window.watch), just before the core ends it."""
    from .window import DUMP
    if ask(ui, DUMP):
        time.sleep(wait)


def tell(text):
    """Something the user must know while there is no window: a desktop notification, and the terminal."""
    print(text, file=sys.stderr, flush=True)
    try:
        subprocess.Popen(["notify-send", "--app-name", NAME, NAME, text], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


# ---- the readers
def make_readers(recorder=None, register=None):
    """register: a drives.Register, which knows the drives again after each start."""
    from ..readers import Readers, WindowsReader
    from .disks import Drives
    from .gpus import Cards
    from .hwmon import Sensors
    from .perf import LinuxSource
    known = Drives()
    return Readers(gpu=Cards(), windows=WindowsReader(lambda: LinuxSource(drives=known)), switch=Sensors(drives=known),
                   recorder=recorder, register=register)


def describe(snap):
    """Lines for --readings: every reading there is, and what is missing."""
    from .. import drives, hardware
    lines, group = [], None
    for row in hardware.rows(snap):
        if row["value"] is None:
            continue
        if row["group"] != group:
            group = row["group"]
            lines.append(group)
        lines.append(f"  {row['name']:<34} {row['value']:.{row['digits']}f} {row['unit']}")
    for drive in drives.listed(snap):
        lines.append(" · ".join(x for x in (drive["head"], drive["detail"]) if x) + (f", reported as: {drive['raw']}" if drive["raw"] else ""))
        lines += [f"  {text}" for text in (drive["space"]["text"], drive["space"]["note"]) if text]
    for card in hardware.gpu_cards(snap["gpu"]):
        lines.append(f"{card['group']}: {card['title']}" + (f" ({card['text']})" if card["text"] else ""))
        lines += [f"  {note}" for note in card["notes"]]
    if not snap["gpu"]["all"]:
        lines.append(snap["gpu"]["error"])
    sensors = snap["sensors"]
    lines += ((sensors["reading"] or {}).get("notes") or []) if sensors["reading"] else [f"Sensors: {sensors['detail']}"]
    return lines


# ---- start
def run(argv):
    """python vantage.py on Linux: open Vantage, or show the one already running."""
    instance = Instance()
    if "--toggle" in argv:  # GNOME runs this for the hotkeys (shortcut.py)
        part = next((name for name in ("overlay", "mini") if name in argv), None)
        if not instance.ask_running(TOGGLE + b"-" + part.encode() if part else TOGGLE):
            print(f"{NAME} isn't running.", file=sys.stderr)
            return 1
        return 0
    if not instance.claim():
        return 0
    if older_running():
        instance.close()
        tell(f"An older {NAME} is still open. Quit it first (its tray icon > Quit {NAME}), then open this one.")
        return 1
    signal.signal(signal.SIGUSR2, signal.SIG_IGN)  # the window process starts out ignoring it too, until it listens
    from .. import link, uiproc
    server = link.Server(None)
    # It takes the longest and waits for the core's answer. With --tray there is none, unless there turns out to be no tray
    window = None if "--tray" in argv else uiproc.launch(dict(os.environ, **server.env()))
    from .. import drives, settings, store
    from ..core import Core, UiProcess
    from .games import Watcher
    from .panels import MiniPanel, Overlay, Panels
    from .shortcut import Shortcut
    from .tray import Tray
    values = settings.load()
    try:
        days = max(1, int(values.get("history_days", store.DAYS)))
    except (TypeError, ValueError):
        days = store.DAYS
    recorder = store.Recorder(store.Store(store.PATH, days=days))
    readers = make_readers(recorder, drives.Register(drives.PATH))
    panels = Panels()
    actions = queue.SimpleQueue()  # its put() is safe inside a signal handler, queue.Queue's is not
    for ending in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):  # logging out, Ctrl+C: quit in order, history saved
        signal.signal(ending, lambda *_: actions.put(("quit",)))
    tray = Tray(theme=settings.clean(values)["theme"], actions=actions)
    tray.start()
    dog = watchdog.Watchdog("core", watchdog.to_file(uiproc.UI_LOG)).start()
    core = Core(tray=tray, readers=readers, server=server, first_ui=UiProcess(proc=window) if window else None,
                shortcut=Shortcut(), beat=dog.beat,
                make_mini=lambda *look: MiniPanel(panels, *look), make_overlay=lambda *look: Overlay(panels, *look),
                make_games=lambda settings_fn, readings_fn: Watcher(store=recorder.store, settings=settings_fn, readings=readings_fn))
    try:
        instance.listen(actions)
        core.run(show="--tray" not in argv)
    finally:
        core.close()
        instance.close()
    return 0
