"""The overlay and the mini panel on Linux, from the core's side: the same methods as ../overlay.py and ../minipanel.py. The windows
themselves are in a process of their own (panelwin.py, `vantage.py --panels`), started when one of them is shown and ended when none
is, so GTK takes no memory otherwise and a desktop that goes away can't take the core with it.

They talk over the process's input and output, a line of JSON each: down goes everything the windows need (always the newest, older
ones are skipped), up comes
    {"ready": "x11" / "wayland"}   {"moved": [x, y]}   {"hide": "mini"}
All of it on a thread of its own: the core's main loop only leaves a note and never waits.
"""
import json
import os
import queue
import subprocess
import threading
import time

from .. import ROOT, themes, uiproc

AGAIN = 10.0  # seconds before a process that ended by itself is started again
TRIES = 3     # that often in a row, then it says it can't and rests
REST = 60.0
STAYED = 60.0  # seconds after which a process counts as having worked


def launch():
    env = dict(os.environ, GDK_BACKEND="x11,wayland")  # why: panelwin.py
    os.makedirs(os.path.dirname(uiproc.UI_LOG), exist_ok=True)
    with open(uiproc.UI_LOG, "ab") as log:
        return subprocess.Popen(uiproc.me("--panels"), env=env, cwd=ROOT, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=log)


class Panels:
    def __init__(self, launch=launch):
        self.launch = launch
        self.state = {"theme": themes.DEFAULT, "mini": {"show": False}, "overlay": {"show": False}}
        self.actions = queue.Queue()  # of the mini panel, for core.py
        self.backend = None  # "x11": can stay on top; "wayland": an ordinary window; None: not known yet
        self._failed_until = 0.0
        self.proc = None
        self._changed = threading.Condition()
        self._news, self._quit = False, False
        self._thread = None

    @property
    def failed(self):
        return time.monotonic() < self._failed_until

    # ---- from the core's main loop: never waits
    def start(self):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return False
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="panels")
            self._thread.start()
        return True

    def put(self, part, **values):
        """Something new for "mini" or "overlay"; part None: for both."""
        with self._changed:
            target = self.state if part is None else self.state[part]
            if all(key in target and target[key] == value for key, value in values.items()):
                return
            target.update(values)
            self._news = True
            self._changed.notify()

    def stop(self):
        with self._changed:
            self._quit = True
            self._changed.notify()
        if self._thread is not None:
            self._thread.join(timeout=5)

    # ---- the thread
    def _wanted(self):
        return not self._quit and not self.failed and (self.state["mini"]["show"] or self.state["overlay"]["show"])

    def _run(self):
        failures, since, retry = 0, 0.0, 0.0
        while True:
            with self._changed:
                if not self._news and not self._quit:
                    self._changed.wait(1.0)
                line, self._news = json.dumps(self.state).encode() + b"\n" if self._news or self.proc is None else None, False
                wanted, leave = self._wanted(), self._quit
            if self.proc is not None and self.proc.poll() is not None:  # it ended by itself
                failures = 1 if time.monotonic() - since > STAYED else failures + 1
                self._end()
                retry = time.monotonic() + AGAIN
                if failures >= TRIES:
                    self._failed_until = time.monotonic() + REST
                continue
            if not wanted:
                if self.proc is not None:
                    self._end()
                if not self.failed:
                    failures, retry = 0, 0.0
                if leave:
                    return
                continue
            if self.proc is None:
                if time.monotonic() < retry:
                    continue
                try:
                    self.proc, since = self.launch(), time.monotonic()
                except OSError:
                    self._failed_until = time.monotonic() + REST
                    continue
                threading.Thread(target=self._listen, args=(self.proc,), daemon=True, name="panels-listen").start()
            if line:
                try:
                    self.proc.stdin.write(line)
                    self.proc.stdin.flush()
                except OSError:
                    pass  # it ended: seen above

    def _end(self):
        """Closing its input makes it leave; if it doesn't, it is ended."""
        proc, self.proc = self.proc, None
        try:
            proc.stdin.close()
        except OSError:
            pass
        for ending in (lambda: None, proc.terminate, proc.kill):
            ending()
            try:
                proc.wait(2)
                return
            except subprocess.TimeoutExpired:
                continue

    def _listen(self, proc):
        for line in proc.stdout:
            try:
                said = json.loads(line)
                if "ready" in said:
                    self.backend = said["ready"]
                elif "moved" in said:
                    x, y = (int(v) for v in said["moved"])
                    self.put("mini", x=x, y=y)  # for the next time it is shown
                    self.actions.put(("moved", x, y))
                elif said.get("hide") == "mini":
                    self.actions.put(("hide",))
            except (ValueError, TypeError, AttributeError):
                continue  # a library that prints something
        proc.stdout.close()


class _Panel:
    part = None

    def __init__(self, panels):
        self.panels = panels

    def start(self):
        return self.panels.start()

    def stop(self):
        self.panels.put(self.part, show=False)
        self.panels.stop()

    def show(self, on):
        self.panels.put(self.part, show=bool(on))

    def set_rows(self, rows):
        self.panels.put(self.part, rows=json.loads(json.dumps(rows)))

    def set_theme(self, theme):
        self.panels.put(None, theme=theme)

    def problem(self):
        """Why it can't be used now, in words for the page, or ""."""
        if self.panels.failed:
            return "It could not start. Details are in ~/.local/state/vantage/ui.log."
        return ""


class MiniPanel(_Panel):
    part = "mini"

    def __init__(self, panels, x=None, y=None, opacity=85, through=False):
        super().__init__(panels)
        self.actions = panels.actions
        panels.put("mini", x=x, y=y, opacity=int(opacity), through=bool(through))

    def set_opacity(self, percent):
        self.panels.put("mini", opacity=int(percent))

    def set_through(self, on):
        self.panels.put("mini", through=bool(on))

    def show(self, on):
        self.panels.put("mini", show=bool(on))


class Overlay(_Panel):
    part = "overlay"

    def __init__(self, panels, corner="top-right", size="m", back="see"):
        super().__init__(panels)
        self.set_look(corner, size, back)

    def set_look(self, corner, size, back):
        self.panels.put("overlay", corner=corner, size=size, back=back)

    def set_game(self, pid):
        """Nothing: which screen a game is on can't be asked on Wayland. The overlay stays on the main screen."""

    def problem(self):
        if self.panels.backend == "wayland":
            return "This desktop has no XWayland, so no program can keep an overlay above a game here."
        return super().problem()
