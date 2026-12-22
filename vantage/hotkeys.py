"""Global hotkeys as text ("Ctrl+Alt+V") and as what RegisterHotKey takes (modifiers, virtual key).

The tray registers them (tray.Tray.set_hotkeys) with MOD_NOREPEAT, so holding the keys fires once.
Every hotkey needs Ctrl or Alt, so a single key a game uses is never taken. Win is refused (Windows keeps
those for itself). Keys: A-Z, 0-9, F1-F24. "" means off. Nothing here registers anything.
"""
MOD_ALT, MOD_CONTROL, MOD_SHIFT = 0x1, 0x2, 0x4
MOD_NOREPEAT = 0x4000
MODS = (("Ctrl", MOD_CONTROL), ("Alt", MOD_ALT), ("Shift", MOD_SHIFT))
NAMES = ("window", "overlay", "mini")
LABELS = {"window": "Show / hide Vantage", "overlay": "Show / hide overlay", "mini": "Show / hide mini panel"}
STEP = {"overlay": 9, "mini": 6}  # not registered before these steps: nothing to show yet
BUILD_STEP = 12  # the step this version is at
ACTIVE = tuple(n for n in NAMES if STEP.get(n, 0) <= BUILD_STEP)  # registered now: all three


def _key(name):
    name = name.upper()
    if len(name) == 1 and (name.isalpha() or name.isdigit()) and name.isascii():
        return name, ord(name)
    if name.startswith("F") and name[1:].isdigit() and 1 <= int(name[1:]) <= 24:
        return name, 0x70 + int(name[1:]) - 1
    raise ValueError(f"{name or 'no key'} can't be used: pick a letter, a digit or F1-F24")


def parse(text):
    """(modifiers, virtual key) or None for off; ValueError with the reason."""
    if text is None or not str(text).strip():
        return None
    parts = [p.strip() for p in str(text).split("+") if p.strip()]
    mods, key = 0, None
    for part in parts:
        low = part.lower()
        found = [bit for name, bit in MODS if name.lower() == low or (low == "control" and name == "Ctrl")]
        if found:
            mods |= found[0]
        elif low in ("win", "windows", "meta"):
            raise ValueError("Windows keeps the Win key combinations for itself")
        elif key is None:
            key = _key(part)
        else:
            raise ValueError("only one key besides Ctrl, Alt and Shift")
    if key is None:
        raise ValueError("add a key after Ctrl / Alt")
    if not mods & (MOD_CONTROL | MOD_ALT):
        raise ValueError("needs Ctrl or Alt, so it never takes a key a game uses")
    return mods, key[1]


def text_of(mods, vk):
    names = [name for name, bit in MODS if mods & bit]
    key = chr(vk) if 0x30 <= vk <= 0x5A else f"F{vk - 0x70 + 1}"
    return "+".join(names + [key])


def normal(text):
    """The hotkey written the standard way ("" for off); ValueError if it can't be used."""
    combo = parse(text)
    return "" if combo is None else text_of(*combo)


def same(a, b):
    try:
        return bool(a) and bool(b) and parse(a) == parse(b)
    except ValueError:
        return False
