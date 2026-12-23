"""Starts the window process (`vantage.py --ui`). On its own, with few imports, so vantage.py can start the window before
the core's own modules are read; core.UiProcess looks after the process from then on."""
import os
import subprocess
import sys
import time

from . import FROZEN, LOGS, ROOT

UI_LOG = os.path.join(LOGS, "ui.log")
UI_LOG_MAX = 1_000_000  # bytes; started afresh above this
CREATE_NO_WINDOW = 0x08000000


def launch(env, extra=(), log_path=UI_LOG):
    """The started Popen. env: the environment with link.Server.env() in it. log_path None: its output is piped."""
    cmd = [sys.executable, *([] if FROZEN else [os.path.join(ROOT, "vantage.py")]), "--ui", *extra]
    if log_path:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        try:
            if os.path.getsize(log_path) > UI_LOG_MAX:
                os.remove(log_path)
        except OSError:
            pass
        out = open(log_path, "a", encoding="utf-8")
        out.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} window process started\n")
        out.flush()
    else:
        out = subprocess.PIPE
    try:
        return subprocess.Popen(cmd, env=env, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, text=True)
    finally:
        if out is not subprocess.PIPE:
            out.close()
