"""data\\settings.json (Linux: ~/.config/vantage/settings.json): load(), save() and check().

save() keeps every key it finds in the file, also ones this version doesn't know, and writes atomically
(a temp file, then a rename), so a crash never leaves half a file. A missing or broken file gives the
defaults; a broken one is never overwritten until something is saved.

check(key, value) is the only way the window may change a setting: it knows every key the Settings screen
offers, its type and its range, and returns the cleaned value or raises ValueError with a reason to show.
Start with Windows is not a setting here: it is whether Vantage's shortcut is in the Startup folder
(startup.py), so it can never be on without the user having switched it on.
"""
import json
import os

from . import CONFIG, LINUX, hotkeys, themes

PATH = os.path.join(CONFIG, "settings.json")
DEFAULTS = {
    "last_screen": "overview",
    "sensors": True,  # run Vantage's sensor reader (task Vantage-Sensors) while Vantage runs
    "history_days": 30,  # per-minute history kept in data\\history.db
    # step 5: alerts (temperatures in °C; 0 turns that one off)
    "alerts": True,  # watch the readings at all
    "notify": True,  # show a Windows notification for an alert (they are listed in Settings either way)
    "alert_cpu_temp": 90,
    "alert_gpu_temp": 85,
    "alert_drive_temp": 60,
    "alert_ram_pct": 95,
    "alert_gpu_slowdown": True,  # the card cutting its clocks for heat / power protection
    "alert_fan_stop": True,  # a board fan that was spinning reads 0 rpm
    "alert_seconds": 10,  # how long a reading must stay over its limit before it warns
    # step 5: tray, hotkeys, units
    "close_to_tray": True,  # closing the window keeps Vantage in the tray (off: closing the window quits)
    "hotkey_window": "Ctrl+Alt+V",
    "hotkey_overlay": "Ctrl+Alt+O",  # registered from step 9
    "hotkey_mini": "Ctrl+Alt+M",  # used from step 6
    "temp_unit": "C",
    "net_unit": "Mbps",
    # step 6: tray temperatures (Settings) and the mini panel (Mini panel screen, tray menu, its own menu)
    "tray_temps": True,  # CPU and GPU temperatures as two more tray icons
    "mini_panel": False,  # the mini panel shows (it comes back as it was at the next start)
    "mini_opacity": 85,  # percent
    "mini_click_through": False,  # clicks go through it to what is behind (turn off from the tray menu)
    "mini_x": None,  # where it was dragged to (screen pixels), None for the top right of the main screen
    "mini_y": None,
    # step 7: games. Exe names ("game.exe") that always / never count as a game (games.py). Changed from the
    # Gaming screen (step 8) only through the core's "game_list" request (games.change_list), not set_setting;
    # games.lists() cleans them.
    "games_always": [],
    "games_never": [],
    # step 9: the in-game overlay (Overlay screen). It shows by itself during a game (overlay_auto) and with its
    # hotkey; whether it shows now is not saved.
    "overlay_corner": "top-right",  # of the screen the game (the window in front) is on
    "overlay_items": ["fps", "low", "cpu", "gpu"],  # what it shows, in OVERLAY_ITEMS order
    "overlay_size": "m",  # text size: s / m / l
    "overlay_bg": "see",  # box, see-through, or bare (numbers only: no box, outlined text)
    "overlay_auto": True,  # shows by itself while a game runs, hides when it ends
    # step 11: show the power & temperature caps in Settings (opt-in). Only shows them: every change is a button press
    # with a Windows admin prompt (power.py), never a setting applied by itself.
    "power_caps": False,
    "card_glow": "glow",  # every card on every screen, on top of any theme: "glow" or "flat"
    "theme": themes.DEFAULT,  # an id from themes.txt: the look of the window, overlay, mini panel and alerts
}

# Number settings: key -> (lowest, highest). In °C / % / seconds; °F is only how the page shows them.
LIMITS = {
    "alert_cpu_temp": (50, 105),
    "alert_gpu_temp": (50, 100),
    "alert_drive_temp": (35, 80),
    "alert_ram_pct": (50, 99),
    "alert_seconds": (3, 120),
}
BOOLS = ("sensors", "alerts", "notify", "alert_gpu_slowdown", "alert_fan_stop", "close_to_tray", "tray_temps",
         "power_caps")
if LINUX:  # FPS through MangoHud, which loads into the game: only if the user asks for it (Gaming screen, linux/mangohud.py)
    DEFAULTS["mangohud"] = False
    BOOLS += ("mangohud",)
PANEL_BOOLS = ("mini_panel", "mini_click_through", "overlay_auto")  # on the Mini panel / Overlay screens
CHOICES = {"temp_unit": ("C", "F"), "net_unit": ("Mbps", "MBps"), "mini_opacity": (100, 85, 70, 50),
           "overlay_corner": ("top-left", "top-right", "bottom-left", "bottom-right"),
           "overlay_size": ("s", "m", "l"), "overlay_bg": ("box", "see", "bare"),
           "theme": themes.IDS, "card_glow": ("glow", "flat")}
OVERLAY_ITEMS = ("fps", "low", "cpu", "gpu", "load", "vram", "clock")  # the Overlay screen's Contents, in order
LISTS = ("overlay_items",)  # a few names from a fixed set; the window sends them as "fps,low"
HOTKEYS = {"hotkey_window": "window", "hotkey_overlay": "overlay", "hotkey_mini": "mini"}
EDITABLE = tuple(LIMITS) + BOOLS + PANEL_BOOLS + tuple(CHOICES) + tuple(HOTKEYS) + LISTS
OFF_ALLOWED = ("alert_cpu_temp", "alert_gpu_temp", "alert_drive_temp", "alert_ram_pct")  # 0 = off


def load(path=PATH):
    data = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            stored = json.load(f)
        if isinstance(stored, dict):
            data.update(stored)
    except (OSError, ValueError):
        pass
    return data


def save(values, path=PATH):
    """Write `values` on top of what the file holds now (unknown keys are kept)."""
    current = load(path)
    current.update(values)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(current, f, indent=2, sort_keys=True)
    os.replace(tmp, path)
    return current


def check(key, value, current=None):
    """The cleaned value for `key`, or ValueError with a reason in plain words. `current`: all settings now
    (for hotkeys, which must not repeat one another)."""
    if key not in EDITABLE:
        raise ValueError(f"{key!r} can't be changed from the window")
    if key in BOOLS or key in PANEL_BOOLS:
        if not isinstance(value, bool):
            raise ValueError("expected on or off")
        return value
    if key in CHOICES:
        if isinstance(value, bool) or value not in CHOICES[key]:
            raise ValueError(f"expected one of {', '.join(map(str, CHOICES[key]))}")
        return CHOICES[key][CHOICES[key].index(value)]  # the listed value itself (85, not 85.0)
    if key in LISTS:
        return overlay_items(value)
    if key in HOTKEYS:
        text = hotkeys.normal(value)  # raises ValueError with the reason
        if text:
            for other, name in HOTKEYS.items():
                if other != key and current and hotkeys.same(current.get(other), text):
                    raise ValueError(f"{text} is already the {hotkeys.LABELS[name].lower()} hotkey")
        return text
    lo, hi = LIMITS[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise ValueError("expected a number")
    value = int(round(value))
    if value == 0 and key in OFF_ALLOWED:
        return 0
    if not lo <= value <= hi:
        raise ValueError(f"between {lo} and {hi}" + (" (or 0 for off)" if key in OFF_ALLOWED else ""))
    return value


def overlay_items(value):
    """The overlay's contents as a list in OVERLAY_ITEMS order, from a list or "fps,low" text (empty is allowed:
    the overlay then shows nothing). ValueError for anything else."""
    if isinstance(value, str):
        value = [part.strip() for part in value.split(",") if part.strip()]
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        raise ValueError("expected a list of overlay items")
    odd = [v for v in value if v not in OVERLAY_ITEMS]
    if odd:
        raise ValueError(f"{odd[0][:20]!r} is not something the overlay shows")
    return [item for item in OVERLAY_ITEMS if item in value]


def number(values, key):
    """A stored number, or its default if the file holds something odd (edited by hand)."""
    try:
        return check(key, values.get(key, DEFAULTS[key]))
    except ValueError:
        return DEFAULTS[key]


def spot(values):
    """The mini panel's saved (x, y), or (None, None) if the file holds something odd."""
    x, y = values.get("mini_x"), values.get("mini_y")
    if all(isinstance(v, int) and not isinstance(v, bool) and -100000 < v < 100000 for v in (x, y)):
        return x, y
    return None, None


def clean(values):
    """Every editable setting from `values`, each replaced by its default if the file holds something odd."""
    out = {}
    for key in EDITABLE:
        try:
            out[key] = check(key, values.get(key, DEFAULTS[key]))
        except ValueError:
            out[key] = DEFAULTS[key]
    return out
