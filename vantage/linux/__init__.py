"""Everything in Vantage that is only for Linux. The shared code asks `vantage.LINUX` and comes here; nothing in this
folder is imported on Windows.

    __init__.py  the folders Vantage's files go in, and what isn't built for Linux yet (MISSING)
    perf.py      CPU, memory, drives, network and battery charge from /proc and /sys (on Windows: winperf.py)
    hwmon.py     temperatures, fans, battery from /sys/class/hwmon (on Windows: the sensor reader's file, sensors.py)
    disks.py     which drives there are and what they say about themselves (their order and names: ../drives.py, ../names.py)
    gpus.py      the graphics cards: AMD, Intel, NVIDIA (on Windows: ../cards.py; what both share: ../cardlist.py, ../gpu.py)
    amd.py       the gpu_metrics file of the amdgpu driver
    window.py    the window process: GTK / WebKitGTK instead of WebView2, the title bar's colours
    tray.py      the tray icon and the notifications, over D-Bus (on Windows: tray.py)
    shortcut.py  the hotkeys, as keyboard shortcuts of GNOME (on Windows the tray registers them)
    games.py     which game is running (on Windows: the window in front, ../games.py)
    mangohud.py  frame times from MangoHud, only if the user switches that on (on Windows: the FPS reader)
    play.sh      starts a game with MangoHud while that is on; the user puts it in the game's launch options
    panels.py    the overlay and the mini panel, from the core's side (on Windows: ../overlay.py, ../minipanel.py)
    panelwin.py  their windows, in a process of their own
    watchdog.py  writes down where every thread is when a main thread stops answering
    package.py   what only the installed package needs: its self-test, and removing it
    app.py       the core process: one Vantage at a time, showing and closing the window process, starting it all
"""
import os

# Parts of Vantage that aren't built for Linux yet. The page hides everything marked data-needs="<one of these>", and the
# core starts nothing for them. Take a name out once its Linux part is there.
# "tray_temps": the two temperature icons; "sensor_task": the switch for the Windows sensor reader, which isn't needed here.
MISSING = ("startup", "power", "tray_temps", "sensor_task")


def launcher(root):
    """The `vantage` command that belongs to the program folder `root`, or None if it isn't laid out like the installed package
    (<somewhere>/lib/vantage with <somewhere>/bin/vantage; installed: /usr)."""
    lib, name = os.path.split(root)
    command = os.path.join(os.path.dirname(lib), "bin", "vantage")
    return command if name == "vantage" and os.path.basename(lib) == "lib" and os.path.isfile(command) else None


def _base(variable, *default):
    """A user folder by the XDG rules: the variable if it holds a full path, else the default under the home folder."""
    path = os.environ.get(variable) or ""
    return path if os.path.isabs(path) else os.path.join(os.path.expanduser("~"), *default)


def folders():
    """(settings, history, logs, cache): ~/.config/vantage, ~/.local/share/vantage, ~/.local/state/vantage and
    ~/.cache/vantage, unless the XDG variables say otherwise."""
    return (os.path.join(_base("XDG_CONFIG_HOME", ".config"), "vantage"),
            os.path.join(_base("XDG_DATA_HOME", ".local", "share"), "vantage"),
            os.path.join(_base("XDG_STATE_HOME", ".local", "state"), "vantage"),
            os.path.join(_base("XDG_CACHE_HOME", ".cache"), "vantage"))
