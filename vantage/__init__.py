"""Vantage: a gaming-first system monitor for Windows and Linux. See README.md."""
import os
import sys

NAME = "Vantage"
VERSION = "0.24.0"  # the only place; every commit that changes the app bumps it and adds a CHANGELOG.md entry
LINUX = sys.platform.startswith("linux")  # what only Linux needs is in vantage/linux; everything else is shared or Windows' own
FROZEN = bool(getattr(sys, "frozen", False))  # running as the packaged Vantage.exe (tools\build-exe.py)
RES = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # what Vantage only reads: the page, fonts, icon
ROOT = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else RES  # Vantage's folder: data, tools
if LINUX:
    from .linux import MISSING, folders, launcher
    CONFIG, DATA, LOGS, CACHE = folders()  # the user's own folders: settings, history, logs, the window's cache
    LAUNCHER = launcher(ROOT)  # the `vantage` command, if this is the installed package (tools/build-deb.py)
else:
    LAUNCHER = None
    MISSING = ()  # parts of Vantage this system doesn't have yet (Linux only: vantage/linux/__init__.py)
    DATA = os.path.join(ROOT, "data")  # settings, logs, WebView2 profile; not in git
    CONFIG = CACHE = DATA
    LOGS = os.path.join(DATA, "logs")
ASSETS = os.path.join(RES, "assets")
