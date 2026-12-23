"""Start with Windows: a Vantage shortcut in the user's own Startup folder, made only when the user switches
it on in Settings (off by default: nothing here runs by itself).

The shortcut starts `pythonw.exe vantage.py --tray` (the tray icon, no window, no console), or `Vantage.exe --tray`
when this is the packaged Vantage. There is no
setting for this: the shortcut being there *is* the setting, so it can be seen and removed in Explorer too
(shell:startup). Vantage only ever makes or removes its own `Vantage.lnk`, one that points at this folder's
vantage.py; a different file of that name is left alone and reported. No registry Run key, no scheduled
task, no admin rights.

status() / enable() / disable() take the folder, so tests use a temp folder and never the real one.

set_icon() gives Vantage's own shortcuts (this one, Desktop\\Vantage.lnk and one pinned to the taskbar) the theme's icon. It
only ever changes the icon of a Vantage.lnk that starts this folder's vantage.py; it makes none.
"""
import os
import sys

from . import FROZEN, NAME, ROOT, icon

LINK_NAME = f"{NAME}.lnk"
SCRIPT = os.path.join(ROOT, "vantage.py")
ARGS = "--tray"


def folder():
    """The user's Startup folder, or None."""
    try:
        from win32com.shell import shell, shellcon
        return shell.SHGetFolderPath(0, shellcon.CSIDL_STARTUP, None, 0)
    except Exception:
        return None


def pythonw():
    """pythonw.exe beside this Python (no console window), or this Python if there is none."""
    exe = sys.executable
    base = os.path.basename(exe).lower()
    if base == "python.exe":
        alt = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(alt):
            return alt
    return exe


def _shell():
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()  # each link thread needs COM set up for itself
    return win32com.client.Dispatch("WScript.Shell")


def _read(path):
    """(target, arguments) of a shortcut, or None if it can't be read."""
    try:
        link = _shell().CreateShortcut(path)
        return str(link.TargetPath or ""), str(link.Arguments or "")
    except Exception:
        return None


def _ours(path):
    found = _read(path)
    if not found:
        return False
    target, args = found
    if FROZEN:
        return os.path.normcase(os.path.realpath(target)) == os.path.normcase(os.path.realpath(sys.executable))  # (short names)
    return os.path.basename(target).lower() in ("pythonw.exe", "python.exe") \
        and os.path.normcase(os.path.normpath(SCRIPT)) in os.path.normcase(args)


def status(where=None):
    """{"on": our shortcut is there, "other": a Vantage.lnk that isn't ours is there, "path", "error"}."""
    where = where if where is not None else folder()
    if not where:
        return {"on": False, "other": False, "path": None, "error": "The Startup folder couldn't be found."}
    path = os.path.join(where, LINK_NAME)
    if not os.path.exists(path):
        return {"on": False, "other": False, "path": path, "error": None}
    ours = _ours(path)
    return {"on": ours, "other": not ours, "path": path,
            "error": None if ours else f"A {LINK_NAME} that Vantage didn't make is in the Startup folder; "
                                       "Vantage leaves it alone."}


def icon_places():
    """The folders a Vantage.lnk of ours may be in: the desktop, the taskbar's pins, Startup."""
    out = []
    try:
        from win32com.shell import shell, shellcon
        out.append(shell.SHGetFolderPath(0, shellcon.CSIDL_DESKTOPDIRECTORY, None, 0))
        out.append(os.path.join(shell.SHGetFolderPath(0, shellcon.CSIDL_APPDATA, None, 0),
                                r"Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"))
    except Exception:
        pass
    return [p for p in out + [folder()] if p]


def set_icon(icon_path, places):
    """Put the icon on our shortcuts in these folders. Returns the paths changed; one that can't be is left as it is."""
    done = []
    for place in places:
        path = os.path.join(place, LINK_NAME)
        if not os.path.isfile(path) or not _ours(path):
            continue
        try:
            link = _shell().CreateShortcut(path)
            if os.path.normcase(str(link.IconLocation)) in (os.path.normcase(icon_path), os.path.normcase(icon_path) + ",0"):
                continue
            link.IconLocation = f"{icon_path},0"
            link.Save()
            done.append(path)
            from win32com.shell import shell, shellcon
            shell.SHChangeNotify(shellcon.SHCNE_UPDATEITEM, shellcon.SHCNF_PATHW | shellcon.SHCNF_FLUSHNOWAIT,
                                 os.path.abspath(path), None)  # Explorer shows it now
        except Exception:
            continue
    return done


def enable(where=None, icon_path=icon.ICON):
    """Make the shortcut. Returns status()."""
    now = status(where)
    if now["on"] or now["other"] or not now["path"]:
        return now
    try:
        link = _shell().CreateShortcut(now["path"])
        link.TargetPath = pythonw()
        link.Arguments = ARGS if FROZEN else f'"{SCRIPT}" {ARGS}'
        link.WorkingDirectory = ROOT
        link.Description = f"{NAME} in the notification area"
        if os.path.isfile(icon_path):
            link.IconLocation = icon_path
        link.Save()
    except Exception as e:
        return dict(now, error=f"The shortcut couldn't be made ({type(e).__name__}).")
    return status(where)


def disable(where=None):
    """Remove our shortcut (only ours). Returns status()."""
    now = status(where)
    if not now["on"]:
        return now
    try:
        os.remove(now["path"])
    except OSError as e:
        return dict(now, error=f"The shortcut couldn't be removed ({type(e).__name__}).")
    return status(where)
