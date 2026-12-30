"""What only the installed Linux package (tools/build-deb.py) needs: the check that it is complete, part of its --selftest, and
removing it. The settings and the history are the user's own files; nothing here touches them."""
import importlib
import os
import shutil
import subprocess

from .. import ASSETS, LAUNCHER, NAME, themes
from .mangohud import PLAY

MODULES = ("bottle", "gi", "proxy_tools", "psutil", "sqlite3", "typing_extensions", "webview.platforms.gtk", "vantage.alerts", "vantage.core",
           "vantage.cost", "vantage.drives", "vantage.history", "vantage.readers", "vantage.store", "vantage.linux.app", "vantage.linux.games",
           "vantage.linux.gpus", "vantage.linux.hwmon", "vantage.linux.panels", "vantage.linux.panelwin", "vantage.linux.perf",
           "vantage.linux.shortcut", "vantage.linux.tray")
REMOVE = ("pkexec", "/usr/bin/apt-get", "remove", "-y", "vantage")
CANCELLED = 126  # pkexec: the password window was closed


def problems():
    """What is wrong, as a list of texts (empty: all there)."""
    out = []
    for name in MODULES:
        try:
            importlib.import_module(name)
        except Exception as e:
            out.append(f"{name} can't be loaded ({type(e).__name__}: {e})")
    out += [f"{os.path.basename(path)} is missing" for path in (os.path.join(ASSETS, "vantage.ico"), themes.PATH, themes.FONT_CSS, PLAY)
            if not os.path.isfile(path)]
    if not os.access(PLAY, os.X_OK):
        out.append("play.sh can't be run")
    if not any(name.endswith(".ttf") for name in os.listdir(themes.FONTS)):
        out.append("the fonts are missing")
    if not shutil.which("notify-send"):
        out.append("notify-send is missing")
    return out


def forget():
    """--forget: the package's own remove script runs this for whoever is signed in."""
    from .shortcut import Shortcut
    Shortcut().forget()
    return 0


def _ask(title, text, button=None):
    """A small window. With `button` (a label): True if that was pressed."""
    from gi.repository import Gtk
    box = Gtk.MessageDialog(message_type=Gtk.MessageType.QUESTION if button else Gtk.MessageType.INFO, text=title, secondary_text=text,
                            title=NAME)
    if button:
        box.add_button("Cancel", Gtk.ResponseType.CANCEL)
        box.add_button(button, Gtk.ResponseType.OK).get_style_context().add_class("destructive-action")
        box.set_default_response(Gtk.ResponseType.CANCEL)
    else:
        box.add_button("Close", Gtk.ResponseType.OK)
    answer = box.run()
    box.destroy()
    while Gtk.events_pending():
        Gtk.main_iteration()
    return answer == Gtk.ResponseType.OK


def uninstall(ask=_ask, remove=REMOVE):
    """--uninstall, in the menu under a right click on Vantage's icon: ask, then let Ubuntu ask for the password and remove it."""
    from . import window
    if not LAUNCHER:
        print(f"This {NAME} isn't installed: just delete its folder.")
        return 1
    why = window.problem()
    if why:
        print(f"{why}\nIn a terminal:  sudo apt remove vantage")
        return 1
    if not ask(f"Uninstall {NAME}?", "If it is open, it closes. Your settings and history stay in your user folder, so nothing is lost if "
               "you install it again.", "Uninstall"):
        return 0
    try:
        done = subprocess.run(remove, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
        code, said = done.returncode, (done.stderr.strip().splitlines() or [""])[-1]
    except OSError as e:
        code, said = 1, str(e)
    if code == CANCELLED:
        return 0
    if code:
        ask(f"{NAME} wasn't removed", f"{said}\n\nYou can also remove it in a terminal:  sudo apt remove vantage".strip())
        return 1
    ask(f"{NAME} is removed", "Your settings and history are still in the folders ~/.config/vantage and ~/.local/share/vantage. Delete those "
        "too if you don't want them any more.")
    return 0
