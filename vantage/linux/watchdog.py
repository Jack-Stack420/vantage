"""Notices when a main thread has stopped answering, and writes where every thread is into Vantage's log (ui.log).

The main thread says beat() again and again from its own loop: the window process from GTK's, the core from Core.run().
If nothing is heard for LIMIT seconds, one dump is written, and one more line once it answers again. Nothing is ended or
restarted here. Only file, line and function names of the program are written: no values, and no path that leads through the
user's folders. A sleeping computer doesn't count: time.monotonic mostly stands still meanwhile, but some laptops wake for
moments with every program still stopped, and that adds up. So after a sleep the time without a beat starts again.
Not seen: a main thread that hangs inside C code without letting other Python threads run.
"""
import os
import sys
import threading
import time

from .. import RES, VERSION

LIMIT = 5.0


def place(path):
    """A source file without the folders before it: "vantage/linux/window.py", "gi/overrides/Gio.py"."""
    path = os.path.abspath(path) if not path.startswith("<") else path
    if path.startswith(RES + os.sep) and "site-packages" not in path:
        return os.path.relpath(path, RES)
    for start in ("site-packages/", "dist-packages/", "/lib/python3." + str(sys.version_info[1]) + "/"):
        if start in path:
            return path.rpartition(start)[2]
    return os.path.basename(path)


def stacks(first=None):
    """Where every thread is now, as text; `first`: the thread number to begin with."""
    names, lines = {t.ident: t.name for t in threading.enumerate()}, []
    frames = sys._current_frames()
    for ident in sorted(frames, key=lambda i: i != first):
        lines.append(f"  thread {names.get(ident, '?')}:")
        frame = frames[ident]
        while frame is not None:
            code = frame.f_code
            lines.append(f"    {place(code.co_filename)}:{frame.f_lineno} {code.co_name}")
            frame = frame.f_back
    return "\n".join(lines)


def slept():
    """How long this computer has slept since it was started, in seconds."""
    return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()


def to_file(path):
    """A write() that adds to the log at `path`."""
    def write(text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    return write


class Watchdog:
    def __init__(self, who, write, limit=LIMIT):
        """who: "window" or "core", for the log. write(text). Make it on the thread to be watched."""
        self.who, self.write, self.limit = who, write, limit
        self.main = threading.get_ident()
        self.last = time.monotonic()
        self._quit = threading.Event()

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="watchdog").start()
        return self

    def beat(self):
        self.last = time.monotonic()
        return True  # so GLib asks again

    def stop(self):
        self._quit.set()

    def report(self, why):
        """Write the dump now."""
        try:
            self.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {why} (Vantage {VERSION})\n{stacks(self.main)}")
        except OSError:
            pass  # a full disk is no reason to stop

    def _run(self):
        told = None  # the beat after which the stall that was written down began
        asleep, woke = slept(), 0.0
        while not self._quit.wait(min(1.0, self.limit / 4)):
            if slept() - asleep > 0.5:
                asleep, woke = slept(), time.monotonic()
            last = self.last
            if told is not None and last != told:
                try:
                    self.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} the {self.who} answers again after {last - told:.0f} s")
                except OSError:
                    pass
                told = None
            if told is None and time.monotonic() - max(last, woke) > self.limit:
                told = last
                self.report(f"the {self.who} has not answered for {self.limit:g} s")
