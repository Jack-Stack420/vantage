"""Only one Vantage per folder: a second launch shows the first one's window and exits.
(From an earlier monitor.)"""
import ctypes
import threading
import time
import zlib

import win32api
import win32con
import win32event
import win32gui
import win32process
import winerror

from . import ROOT

_KEY = f"{zlib.crc32(ROOT.lower().encode()):08x}"
MUTEX_NAME = f"Vantage-{_KEY}"
TRAY_CLASS = f"VantageTray-{_KEY}"  # the running core's hidden tray window
WM_SHOW_VANTAGE = win32con.WM_APP + 2
RETRY_SECS = 3.0
_late = None  # the mutex, if it was only got after claim() gave up


def acquire(name=MUTEX_NAME):
    """A handle to keep while running, or None if Vantage is already running."""
    handle = win32event.CreateMutex(None, False, name)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        win32api.CloseHandle(handle)
        return None
    return handle


def claim(wait=10.0, name=MUTEX_NAME, tray_class=TRAY_CLASS):
    """(handle, True) to run, or (None, False) if a running Vantage was shown instead.

    One that is starting or closing may hold the mutex without a tray window yet, so this keeps trying
    both. If neither works within `wait` seconds, run anyway without the mutex (a hung Vantage must not
    stop a new one) and keep trying for it in the background.
    """
    end = time.time() + wait
    while True:
        handle = acquire(name)
        if handle is not None:
            return handle, True
        if show_running(wait=0, tray_class=tray_class):
            return None, False
        if time.time() > end:
            threading.Thread(target=_keep_trying, args=(name,), daemon=True).start()
            return None, True
        time.sleep(0.1)


def _keep_trying(name):
    global _late
    while _late is None:
        time.sleep(RETRY_SECS)
        _late = acquire(name)


def show_running(wait=5.0, tray_class=TRAY_CLASS):
    """Ask the running Vantage to show its window. False if it could not be reached."""
    end = time.time() + wait
    while True:
        try:
            hwnd = win32gui.FindWindow(tray_class, None)
        except win32gui.error:
            hwnd = 0
        pid = win32process.GetWindowThreadProcessId(hwnd)[1] if hwnd else None
        if pid:
            ctypes.windll.user32.AllowSetForegroundWindow(pid)  # we have the focus; hand it over
            win32gui.PostMessage(hwnd, WM_SHOW_VANTAGE, 0, 0)
            return True
        if time.time() > end:
            return False
        time.sleep(0.2)
