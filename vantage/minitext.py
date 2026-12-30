"""What the mini panel and the tray's temperature icons say, from the snapshot the readers already took.
(From an earlier monitor, rewritten for Vantage's snapshot.) No win32, nothing is read here.

lines(snap, values) gives rows of (label, [(text, kind), ...]), as on the Mini panel screen's mockup:
    CPU  48 °C · 12%     GPU  52 °C · 4%     RAM  14.2 / 64 GB     VRAM  1.9 / 12 GB     FPS  —
FPS (step 7) during a game: "144 · low 98" (this second's frame rate, the play's 1 % low so far); "waiting" while
the FPS reader starts; "—" with no game.
The panel draws the label grey on the left and the pieces right-aligned, one after another. A kind is
one of KINDS: "ink" a value, "dim" the separator or a missing value ("—"), "hot" a temperature at or above
its alert limit. The window (Mini panel screen) shows the same rows, so both use these words, never colours.

overlay_lines(snap, values, t) gives the in-game overlay's rows (step 9), as on the Overlay screen's mockup, one per
chosen item (setting overlay_items) in a fixed order: (item, label, [(text, kind), ...]), e.g.
    ("fps", "FPS", [("144", "ink")])   ("cpu", "CPU", [("61°", "ink")])   ("clock", "", [("21:47", "ink")])

tray(snap, values) gives the two tray icons: {"cpu": (number shown or None, hot, hover text), "gpu": ...}.
Temperatures follow the °C / °F setting; "hot" compares °C with the alert limits (0 = no limit).
"""
import time

GB = 1024 ** 3
KINDS = ("ink", "dim", "hot")
NONE = "—"


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def _get(d, *path):
    for key in path:
        if not isinstance(d, dict):
            return None
        d = d.get(key)
    return d


def gpu_card(snap):
    """{"latest", "detail", ...} of the graphics card to show: the one the running game draws with, else the main one. None if the
    computer has no graphics card."""
    g = _get(snap, "gpu")
    if not isinstance(g, dict):
        return {}
    every = g.get("all")
    if every is None:
        return g
    return next((c for c in every if g.get("game") and c.get("id") == g["game"]), None) or (every[0] if every else None)


def _gives(card, key):
    """Whether the card has this reading at all, as far as is known."""
    return card is not None and key not in (_get(card, "detail", "absent") or ())


def temps(snap):
    """(CPU package °C, GPU °C), each None if not read now. The CPU's is the package, as on the Overview and
    in the CPU alert; it needs the sensor reader."""
    cpu = _get(snap, "sensors", "reading", "cpu", "package")
    gpu = _get(gpu_card(snap), "latest", "temp")
    return (cpu if _num(cpu) else None), (gpu if _num(gpu) else None)


def shown_temp(c, unit):
    return c * 9 / 5 + 32 if unit == "F" else c


def _hot(c, limit):
    return c is not None and _num(limit) and limit > 0 and c >= limit


def temp_piece(c, limit, unit):
    if c is None:
        return NONE, "dim"
    return f"{shown_temp(c, unit):.0f} °{unit}", "hot" if _hot(c, limit) else "ink"


def load_piece(pct):
    return (f"{pct:.0f}%", "ink") if _num(pct) else (NONE, "dim")


def size_piece(used, total):
    if not _num(used) or not _num(total) or total <= 0:
        return NONE, "dim"
    t = total / GB
    return f"{used / GB:.1f} / {t:.0f} GB", "ink"


def fps_pieces(game):
    """The FPS row's pieces from the snapshot's "game" part (games.GameWatcher.view())."""
    play = game.get("play") if isinstance(game, dict) else None
    if not isinstance(play, dict):
        return [(NONE, "dim")]
    now = play.get("now")
    if not isinstance(now, dict) or not _num(now.get("fps")):
        return [(NONE if play.get("quiet") else "waiting", "dim")]  # quiet: Linux, FPS isn't read for this game
    out = [(f"{now['fps']:.0f}", "ink")]
    if _num(play.get("low1")):
        out += [(" · ", "dim"), ("low ", "dim"), (f"{play['low1']:.0f}", "ink")]
    return out


def lines(snap, values):
    """The panel's rows. `values`: settings.clean() (alert limits, temp_unit). What the computer doesn't have (a graphics card,
    memory of its own, a temperature of the card) has no row or piece."""
    snap = snap or {}
    unit = "F" if values.get("temp_unit") == "F" else "C"
    cpu_c, gpu_c = temps(snap)
    cpu_load = _get(snap, "windows", "latest", "cpu", "total")
    card = gpu_card(snap)
    gpu_load = _get(card, "latest", "util")
    mem = _get(snap, "windows", "latest", "memory") or {}
    vram_used = _get(card, "latest", "vram_used")
    vram_total = _get(card, "detail", "vram")
    sep = (" · ", "dim")
    out = [("CPU", [temp_piece(cpu_c, values.get("alert_cpu_temp"), unit), sep, load_piece(cpu_load)])]
    if card is not None:
        temp = [temp_piece(gpu_c, values.get("alert_gpu_temp"), unit), sep] if _gives(card, "temp") else []
        out.append(("GPU", temp + [load_piece(gpu_load)]))
    out.append(("RAM", [size_piece(mem.get("used"), mem.get("total"))]))
    if _gives(card, "vram_used"):
        out.append(("VRAM", [size_piece(vram_used, vram_total)]))
    return out + [("FPS", fps_pieces(snap.get("game")))]


def tray(snap, values, sensors_on=True):
    """The tray icons: {"cpu": (shown number or None, hot, tip), "gpu": (...)}; no "gpu" without a card that has a temperature."""
    unit = "F" if values.get("temp_unit") == "F" else "C"
    cpu_c, gpu_c = temps(snap or {})

    def one(name, c, limit, why):
        if c is None:
            return None, False, f"{name} temperature: {why}"
        shown = shown_temp(c, unit)
        return shown, _hot(c, limit), f"{name} {shown:.0f} °{unit}"

    cpu_why = "waiting for the sensor reader" if sensors_on else "the sensor reader is off (Settings)"
    out = {"cpu": one("CPU", cpu_c, values.get("alert_cpu_temp"), cpu_why)}
    if _gives(gpu_card(snap or {}), "temp"):
        out["gpu"] = one("GPU", gpu_c, values.get("alert_gpu_temp"), "not read")
    return out


def view(snap, values, sensors_on=True):
    """Both, as plain data for the window's Mini panel screen."""
    icons = tray(snap, values, sensors_on)
    return {"rows": [[label, [list(p) for p in pieces]] for label, pieces in lines(snap, values)],
            "tray": {part: {"text": None if v is None else str(min(999, max(0, round(v)))), "hot": hot, "tip": tip}
                     for part, (v, hot, tip) in icons.items()}}


# ---- the in-game overlay (overlay.py), as the Overlay screen's mockup: "FPS 144", "1% LOW 118", "CPU 61°"
OVERLAY_LABELS = {"fps": "FPS", "low": "1% LOW", "cpu": "CPU", "gpu": "GPU", "load": "GPU", "vram": "VRAM",
                  "clock": ""}


def _deg(c, limit, unit):
    if c is None:
        return NONE, "dim"
    return f"{shown_temp(c, unit):.0f}°", "hot" if _hot(c, limit) else "ink"


def overlay_lines(snap, values, t=None):
    """The overlay's rows for the items in values["overlay_items"] (settings.OVERLAY_ITEMS order). FPS and 1% low
    are this second's frame rate and the play's 1 % low so far ("—" with no game or before the first frames). The GPU's rows are
    those of the card the game draws with; one the computer can't have is left out."""
    snap = snap or {}
    unit = "F" if values.get("temp_unit") == "F" else "C"
    cpu_c, gpu_c = temps(snap)
    game = snap.get("game")
    play = game.get("play") if isinstance(game, dict) else None
    now = play.get("now") if isinstance(play, dict) else None
    fps = now.get("fps") if isinstance(now, dict) else None
    low = play.get("low1") if isinstance(play, dict) and _num(fps) else None
    card = gpu_card(snap)
    vram = _get(card, "latest", "vram_used")
    clock = time.strftime("%H:%M", time.localtime(time.time() if t is None else t))
    pieces = {
        "fps": (f"{fps:.0f}", "ink") if _num(fps) else (NONE, "dim"),
        "low": (f"{low:.0f}", "ink") if _num(low) else (NONE, "dim"),
        "cpu": _deg(cpu_c, values.get("alert_cpu_temp"), unit),
        "gpu": _deg(gpu_c, values.get("alert_gpu_temp"), unit),
        "load": load_piece(_get(card, "latest", "util")),
        "vram": (f"{vram / GB:.1f} GB", "ink") if _num(vram) else (NONE, "dim"),
        "clock": (clock, "ink"),
    }
    for item, key in (("gpu", "temp"), ("load", "util"), ("vram", "vram_used")):
        if not _gives(card, key):
            del pieces[item]
    items = values.get("overlay_items")
    items = items if isinstance(items, (list, tuple)) else ()
    return [(item, OVERLAY_LABELS[item], [pieces[item]]) for item in OVERLAY_LABELS
            if item in items and item in pieces]
