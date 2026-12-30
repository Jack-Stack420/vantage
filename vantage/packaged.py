"""Checks of the packaged Vantage.exe (built by tools\\build-exe.py), part of its --selftest: what Vantage loads only when it
needs it, and so might be missing without anyone noticing at first. Writes only in a temp folder."""
import importlib
import os
import tempfile

from . import ASSETS, ROOT, games, icon, power, sensors, startup, themes

MODULES = ("win32com.client", "win32com.shell.shell", "win32com.shell.shellcon", "pythoncom", "win32api", "win32event", "win32gui",
           "win32process", "sqlite3", "psutil", "clr", "webview", "vantage.alerts", "vantage.amd", "vantage.cardlist", "vantage.cards", "vantage.cost", "vantage.drives", "vantage.games",
           "vantage.history", "vantage.intel", "vantage.minipanel", "vantage.overlay", "vantage.power", "vantage.readers", "vantage.store",
           "vantage.tray", "vantage.trayicons", "vantage.wingpu")
TOOLS = ("setup-vantage.ps1", *(os.path.basename(path) for path in (sensors.READER, games.READER, power.HELPER)))


def problems():
    """What is wrong, as a list of texts (empty: all there)."""
    out = []
    for name in MODULES:
        try:
            importlib.import_module(name)
        except Exception as e:
            out.append(f"{name} can't be loaded ({type(e).__name__}: {e})")
    files = [os.path.join(ASSETS, "vantage.ico"), themes.PATH, themes.FONT_CSS] \
        + [os.path.join(ROOT, "tools", name) for name in TOOLS]
    out += [f"{os.path.basename(path)} is missing" for path in files if not os.path.isfile(path)]
    if not any(name.endswith(".ttf") for name in os.listdir(themes.FONTS)):
        out.append("the fonts are missing")
    try:
        with tempfile.TemporaryDirectory() as tmp:  # the Start with Windows shortcut, there and back
            made = startup.enable(tmp, icon.ICON)
            if not made["on"] or startup.disable(tmp)["on"]:
                out.append(f"the Start with Windows shortcut doesn't work ({made['error']})")
    except Exception as e:
        out.append(f"the Start with Windows shortcut doesn't work ({type(e).__name__}: {e})")
    return out
