"""The hotkeys that show or hide the window, the overlay and the mini panel, as custom keyboard shortcuts of GNOME.

On Wayland no program can take a key for itself; the desktop has to offer it. GNOME 46 (Ubuntu 24.04) doesn't have the portal
for that (org.freedesktop.portal.GlobalShortcuts), so what is left is what a user can do by hand in Settings > Keyboard: a
shortcut that runs a command. Vantage adds each only when the user switches it on in its Settings, changes only its own entries
(PATHS), and takes them out again when they are switched off. Whether one is on is read from GNOME, never kept in a file here.
The command is  vantage.py --toggle [overlay | mini]  (installed:  vantage --toggle ...), which asks the running Vantage (app.py)
and does nothing if there is none. The installed Vantage takes over the hotkeys a copy in another folder has set (_adopt).
"""
import os
import queue
import re
import shlex
import threading
import time

from .. import LAUNCHER, NAME, hotkeys, uiproc

KEYS = "org.gnome.settings-daemon.plugins.media-keys"
FOLDER = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
PATH = FOLDER + "vantage/"  # the window's
PATHS = {"window": PATH, "overlay": FOLDER + "vantage-overlay/", "mini": FOLDER + "vantage-mini/"}
TITLES = {"window": f"Show or hide {NAME}", "overlay": f"Show or hide the {NAME} overlay", "mini": f"Show or hide the {NAME} mini panel"}
OTHERS = ("org.gnome.desktop.wm.keybindings", "org.gnome.shell.keybindings", "org.gnome.mutter.keybindings",
          "org.gnome.mutter.wayland.keybindings", KEYS)
MODS = {"control": "Ctrl", "primary": "Ctrl", "ctrl": "Ctrl", "alt": "Alt", "mod1": "Alt", "shift": "Shift", "super": "Super", "meta": "Super",
        "mod4": "Super", "hyper": "Hyper"}


def command(name="window"):
    more = () if name == "window" else (name,)
    return " ".join(shlex.quote(part) for part in (*([LAUNCHER] if LAUNCHER else uiproc.me()), "--toggle", *more))


def to_gnome(text):
    """"Ctrl+Alt+V" -> "<Control><Alt>v"."""
    *mods, key = hotkeys.normal(text).split("+")
    return "".join({"Ctrl": "<Control>"}.get(m, f"<{m}>") for m in mods) + (key.lower() if len(key) == 1 else key)


def from_gnome(binding):
    """(the modifiers, the key) of a GNOME shortcut, to compare two of them; None for none."""
    mods = frozenset(MODS.get(m.lower(), m) for m in re.findall(r"<([^>]+)>", binding))
    key = re.sub(r"<[^>]+>", "", binding).strip().upper()
    return (mods, key) if key and key != "DISABLED" else None


LIMIT = 4.0  # seconds GNOME's settings get to answer
LATE = "GNOME's keyboard settings don't answer right now. Try again in a moment."


class Shortcut:
    """status() and set() from any thread, never longer than LIMIT. backend: other settings than the user's, in tests."""

    def __init__(self, backend=None, desktop=None, adopt=LAUNCHER == "/usr/bin/vantage"):
        """adopt: take over the hotkeys another copy of Vantage has set."""
        self.backend, self.adopt = backend, adopt
        self.desktop = os.environ.get("XDG_CURRENT_DESKTOP", "") if desktop is None else desktop
        self.lock = threading.Lock()  # held while GNOME is asked, also after LIMIT, until it does answer

    def _limited(self, work, late):
        """work() on a thread of its own, one at a time; `late` if it isn't done within LIMIT seconds. Gio.Settings waits
        for the settings service without a limit of its own."""
        end = time.monotonic() + LIMIT
        if not self.lock.acquire(timeout=LIMIT):
            return late
        answer = queue.SimpleQueue()

        def run():
            try:
                answer.put((work(), None))
            except Exception as e:
                answer.put((None, e))
            finally:
                self.lock.release()
        threading.Thread(target=run, daemon=True, name="shortcut").start()
        try:
            value, problem = answer.get(timeout=max(0.05, end - time.monotonic()))
        except queue.Empty:
            return late
        if problem is not None:
            raise problem
        return value

    def _settings(self, schema, path=None):
        """Gio.Settings, or None where that isn't installed (asking for one that isn't there would end the program)."""
        from gi.repository import Gio
        source = Gio.SettingsSchemaSource.get_default()
        found = source.lookup(schema, True) if source else None
        return Gio.Settings.new_full(found, self.backend, path) if found else None

    def _entry(self, path=PATH):
        return self._settings(KEYS + ".custom-keybinding", path)

    def _why_not(self):
        """Why it can't be done here, or None."""
        if "GNOME" in self.desktop.upper().split(":"):
            try:
                if self._settings(KEYS) is not None and self._entry() is not None:
                    return None
            except ImportError:
                pass
        name = self.desktop.split(":")[-1] or "This desktop"
        return (f"{name} doesn't let {NAME} set a hotkey by itself. You can add one in its own keyboard settings, with this "
                f"command: {command()}")

    def status(self):
        """{"available", "on", "text": the keys GNOME has for the window ("Ctrl+Alt+V") or "", "why": why it can't be used or "",
        "keys": {"window" / "overlay" / "mini": {"on", "text"}}}."""
        return self._limited(self._status, self._none(LATE))

    @staticmethod
    def _none(why):
        return {"available": False, "on": False, "text": "", "why": why, "keys": {name: {"on": False, "text": ""} for name in PATHS}}

    def _status(self):
        why = self._why_not()
        if why:
            return self._none(why)
        listed, keys = self._settings(KEYS).get_strv("custom-keybindings"), {}
        for name, path in PATHS.items():
            entry = self._entry(path)
            if self.adopt and path in listed:
                self._adopt(entry, name)
            on = path in listed and entry.get_string("command") == command(name)
            combo = from_gnome(entry.get_string("binding")) if on else None
            text = "+".join([m for m in ("Ctrl", "Alt", "Shift", "Super") if m in combo[0]] + [combo[1]]) if combo else ""
            keys[name] = {"on": bool(combo), "text": text}
        return dict(keys["window"], available=True, why="", keys=keys)

    @staticmethod
    def _adopt(entry, name):
        """The user switched it on in a copy of Vantage in another folder: the same keys now reach this one."""
        more = "" if name == "window" else f" {name}"
        if entry.get_string("command") != command(name) and re.search(r"vantage\.py'? --toggle" + more + "$", entry.get_string("command")):
            entry.set_string("command", command(name))

    def forget(self):
        """Before the package is removed: take out the hotkeys that start this Vantage. Nothing else is touched."""
        def work():
            if self._settings(KEYS) is None or self._entry() is None:
                return
            listed = self._settings(KEYS).get_strv("custom-keybindings")
            for name, path in PATHS.items():
                if path in listed and self._entry(path).get_string("command") == command(name):
                    self._take_out(path)
        return self._limited(work, LATE)

    def _take_out(self, path):
        from gi.repository import Gio
        main, entry = self._settings(KEYS), self._entry(path)
        listed = main.get_strv("custom-keybindings")
        ok = main.set_strv("custom-keybindings", [p for p in listed if p != path]) if path in listed else True
        for key in ("binding", "command", "name"):
            entry.reset(key)
        Gio.Settings.sync()
        return ok

    def _used_by(self, wanted, own=PATH):
        """What already has these keys, or None."""
        for schema in OTHERS:
            found = self._settings(schema)
            if found is None:
                continue
            for key in found.props.settings_schema.list_keys():
                value = found.get_value(key).unpack()
                if key != "custom-keybindings" and any(isinstance(v, str) and from_gnome(v) == wanted
                                                       for v in (value if isinstance(value, list) else [value])):
                    return key.replace("-", " ")
        for path in self._settings(KEYS).get_strv("custom-keybindings"):
            if path != own and path.startswith("/") and path.endswith("/"):
                other = self._entry(path)
                if from_gnome(other.get_string("binding")) == wanted:
                    return other.get_string("name")[:40] or "another shortcut"
        return None

    def set(self, text, name="window"):
        """Switch one on with these keys, or off with "". None, or what went wrong."""
        return self._limited(lambda: self._set(text, name), LATE)

    def _set(self, text, name):
        from gi.repository import Gio
        why = self._why_not()
        if why:
            return why
        path = PATHS[name]
        main, entry = self._settings(KEYS), self._entry(path)
        listed = main.get_strv("custom-keybindings")
        if text:
            binding = to_gnome(text)
            user = self._used_by(from_gnome(binding), path)
            if user:
                return f"{text} is already used in GNOME ({user}); pick another."
            ok = (entry.set_string("name", TITLES[name]) and entry.set_string("command", command(name))
                  and entry.set_string("binding", binding))
            if ok and path not in listed:
                ok = main.set_strv("custom-keybindings", listed + [path])
        else:
            ok = self._take_out(path)
        Gio.Settings.sync()
        return None if ok else "GNOME's keyboard settings are locked on this computer."
