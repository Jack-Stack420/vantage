"""Vantage: a gaming-first Windows system monitor. See README.md."""
import os
import sys

NAME = "Vantage"
VERSION = "0.18.0"  # the only place; every commit that changes the app bumps it and adds a CHANGELOG.md entry
FROZEN = bool(getattr(sys, "frozen", False))  # running as the packaged Vantage.exe (tools\build-exe.py)
RES = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # what Vantage only reads: the page, fonts, icon
ROOT = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else RES  # Vantage's folder: data, tools
DATA = os.path.join(ROOT, "data")  # settings, logs, WebView2 profile; not in git
LOGS = os.path.join(DATA, "logs")
ASSETS = os.path.join(RES, "assets")
