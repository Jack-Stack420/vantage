"""Vantage: a gaming-first Windows system monitor. See README.md."""
import os

NAME = "Vantage"
VERSION = "0.17.1"  # the only place; every commit that changes the app bumps it and adds a CHANGELOG.md entry
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")  # settings, logs, WebView2 profile; not in git
LOGS = os.path.join(DATA, "logs")
ASSETS = os.path.join(ROOT, "assets")
