"""The History screen (step 10): temperatures and gaming time over the last 24 hours, 7 days or 30 days.

Everything comes from what Vantage already keeps in data\\history.db: the highest CPU package and GPU temperature
per bucket (Store.peaks over the per-minute table) and the time played, from the sessions (Store.plays) plus the
play going on (the game watcher's view). Nothing new is read and nothing is written here.

- Temperatures: one point per bucket (24 h: 30 min, 7 days: 3 h, 30 days: 12 h; the mockup's 48 / 56 / 60 points),
  the bucket's highest reading; a bucket with nothing recorded (Vantage closed) is None, a gap in the line.
- Gaming time: bars on the local clock (24 h: twelve 2-hour bars, the last holding now; 7 days: one per day, today
  last; 30 days: fifteen 2-day bars, the last ending today). A play is split over the bars it crosses.
- Games: time played per game in the range (by exe name, any case; the latest play's name), most played first.

session_view() is one past play for the Gaming screen's Session view: its row and its minutes, from the same database.

build() is plain arithmetic over what it is given (tests and the self-test use it with made-up data); view() asks
the store. All times are epoch seconds; the page does the units.
"""
import re
import time

RANGES = {  # range: (seconds shown by the temperature line, its bucket)
    "24h": (86400, 1800),
    "7d": (7 * 86400, 3 * 3600),
    "30d": (30 * 86400, 12 * 3600),
}
DEFAULT = "24h"
TEMPS = (("cpu", "cpu.temp"), ("gpu", "gpu.temp"))  # CPU package, GPU core: as the Overview and the alerts
MAX_GAMES = 50
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def valid(rng):
    return rng if rng in RANGES else DEFAULT


def _local(y, m, d, h=0):
    """Epoch seconds of a local clock time; mktime puts days / hours out of range right (and handles DST)."""
    return time.mktime((y, m, d, h, 0, 0, 0, 0, -1))


def slots(rng, now):
    """The gaming-time bars: [(start, end, label)], oldest first, on the local clock."""
    lt = time.localtime(now)
    y, m, d = lt.tm_year, lt.tm_mon, lt.tm_mday
    out = []
    if rng == "24h":
        top = lt.tm_hour - lt.tm_hour % 2  # the 2-hour bar holding now
        for k in range(11, -1, -1):
            start, end = _local(y, m, d, top - 2 * k), _local(y, m, d, top - 2 * k + 2)
            out.append((start, end, str(time.localtime(start).tm_hour)))
    elif rng == "7d":
        for k in range(6, -1, -1):
            start, end = _local(y, m, d - k), _local(y, m, d - k + 1)
            out.append((start, end, WEEKDAYS[time.localtime(start).tm_wday]))
    else:
        for k in range(14, -1, -1):
            start, end = _local(y, m, d - 2 * k - 1), _local(y, m, d - 2 * k + 1)
            out.append((start, end, str(time.localtime(start).tm_mday)))
    return out


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v not in (float("inf"), float("-inf"))


def build(rng, now, peaks, plays, play=None, selftest=False):
    """The History screen's data for `rng` ending at `now`.
    peaks: {"cpu.temp": [(bucket start, highest)], "gpu.temp": [...]} (Store.peaks with this range's bucket);
    plays: [{"start", "end", "game", "exe"}] (Store.plays); play: the play going on (GameWatcher.view()["play"])
    or None. Returns plain data:
    {"range", "since", "until", "step", "temps": {"t": [bucket middles], "cpu": [...], "gpu": [...]} (and "gpu2", ... with more cards),
     "hottest": {"cpu": [value, time] or None, "gpu": ...}, "bars": [{"start", "end", "label", "seconds"}],
     "played": seconds in the bars, "games": [{"game", "exe", "seconds"}], "error": None, "selftest"}."""
    rng = valid(rng)
    span, step = RANGES[rng]
    until, since = float(now), float(now) - span
    first = int(since // step) * step
    buckets = list(range(first, int(until) + 1, step))
    temps = {"t": [min(until, max(since, b + step / 2)) for b in buckets]}
    hottest = {}
    for key, metric in TEMPS + more_gpus(n for n in peaks if peaks[n]):
        found = {int(b): v for b, v in (peaks.get(metric) or []) if _num(v) and _num(b)}
        temps[key] = [found.get(b) for b in buckets]
        best = max(((v, b) for b, v in found.items() if since - step < b <= until), default=None)
        hottest[key] = [best[0], min(until, best[1] + step / 2)] if best else None

    bars = [{"start": s, "end": e, "label": label, "seconds": 0.0} for s, e, label in slots(rng, now)]
    lo, hi = bars[0]["start"], bars[-1]["end"]
    every = list(plays or [])
    if play and _num(play.get("start")):
        every.append({"start": play["start"], "end": now, "game": play.get("title") or "", "exe": play.get("exe") or ""})
    per_game = {}
    for p in every:
        start, end = p.get("start"), p.get("end")
        if not (_num(start) and _num(end)) or end <= start:
            continue
        start, end = max(start, lo), min(end, hi, now)
        if end <= start:
            continue
        for bar in bars:
            overlap = min(end, bar["end"]) - max(start, bar["start"])
            if overlap > 0:
                bar["seconds"] += overlap
        exe = str(p.get("exe") or "").lower()
        key = exe or "name:" + str(p.get("game") or "")
        g = per_game.setdefault(key, {"game": "", "exe": exe, "seconds": 0.0, "_last": None})
        g["seconds"] += end - start
        if g["_last"] is None or p["start"] >= g["_last"]:
            g["_last"], g["game"] = p["start"], str(p.get("game") or exe or "?")[:80]
    games = sorted(per_game.values(), key=lambda g: (-g["seconds"], g["game"].lower()))[:MAX_GAMES]
    for g in games:
        del g["_last"]
    return {"range": rng, "since": since, "until": until, "step": step, "temps": temps, "hottest": hottest,
            "bars": bars, "played": sum(b["seconds"] for b in bars), "games": games, "error": None,
            "selftest": bool(selftest)}


MORE_TEMPS = ("gpu2.temp", "gpu3.temp", "gpu4.temp")


def more_gpus(names):
    """(("gpu2", "gpu2.temp"), ...) for the other graphics cards in the history."""
    return tuple((n[:4], n) for n in sorted(names) if re.fullmatch(r"gpu[2-4]\.temp", n))


def view(store, rng, now, play=None):
    """build() from the history database (store: a store.Store, or None with nothing recorded)."""
    rng = valid(rng)
    span, step = RANGES[rng]
    if store is None:
        return build(rng, now, {}, [], play)
    bars = slots(rng, now)
    try:
        peaks = store.peaks([m for _, m in TEMPS] + list(MORE_TEMPS), now - span - step, now + 1, step)
        plays = store.plays(min(now - span, bars[0][0]), now + 1)
    except Exception as e:
        out = build(rng, now, {}, [], play)
        out["error"] = f"{type(e).__name__}: {e}"
        return out
    return build(rng, now, peaks, plays, play)


def demo_view(rng, now, play=None):
    """Made-up history for the self-test (which keeps none): smooth temperatures with a gap, the demo sessions."""
    from . import games
    import math
    rng = valid(rng)
    span, step = RANGES[rng]
    peaks = {}
    for metric, base, swing, seed in (("cpu.temp", 62.0, 9.0, 1.0), ("gpu.temp", 66.0, 7.0, 2.5)):
        first = int((now - span) // step) * step
        rows = []
        for i, b in enumerate(range(first, int(now) + 1, step)):
            if 0.30 <= i / (span / step) < 0.38:
                continue  # Vantage was closed for a while
            rows.append((b, round(base + swing * math.sin(i / 5 + seed) + 3 * math.sin(i / 1.7 + seed * 2), 1)))
        peaks[metric] = rows
    plays = [{"start": s["start"], "end": s["end"], "game": s["game"], "exe": s["exe"]} for s in games.demo_sessions(now)]
    if play is None:
        play = games.demo_view(now)["play"]
    return build(rng, now, peaks, plays, play, selftest=True)


# ---- one past play (the Gaming screen's Session view)
SESSION_LINES = {  # line: (metric, which of the minute's numbers)
    "fps": ("game.fps", "avg"), "fps_low": ("game.fps", "min"),
    "frame_ms": ("game.frame_ms", "avg"), "frame_p99": ("game.frame_p99", "avg"),
    "cpu_temp": ("cpu.temp", "max"), "gpu_temp": ("gpu.temp", "max"),
    "cpu_power": ("cpu.power", "avg"), "gpu_power": ("gpu.power", "avg"),
}
GAME_GPU = {"gamegpu.temp": "gpu.temp", "gamegpu.power": "gpu.power"}  # the game drew with another card than the main one
SESSION_METRICS = (*dict.fromkeys(metric for metric, _ in SESSION_LINES.values()), *GAME_GPU)


def session_build(session, rows, days=None, selftest=False):
    """The Session view. session: a Store.sessions() row, or None; rows: Store.minutes(SESSION_METRICS, start, end).
    {"session", "lines": {"t": [minute starts], "fps": [...], ...} (a minute with nothing recorded is None, a gap),
     "power": {"cpu": [average, highest] or None, "gpu": ...}, "days": how long minutes are kept, "error", "selftest"}."""
    lines = {"t": [], **{name: [] for name in SESSION_LINES}}
    out = {"session": session, "lines": lines, "power": {"cpu": None, "gpu": None}, "days": days, "error": None,
           "selftest": bool(selftest)}
    if not session or not rows:
        return out
    found = {}
    for t, metric, avg, lo, hi, n in rows:
        found.setdefault(int(t), {})[metric] = {"avg": avg, "min": lo, "max": hi, "n": n}
    if any(metric in minute for minute in found.values() for metric in GAME_GPU):  # then only that card's numbers are the game's
        for minute in found.values():
            for theirs, main in GAME_GPU.items():
                minute.pop(main, None)
                if theirs in minute:
                    minute[main] = minute.pop(theirs)
    lines["t"] = list(range(min(found), max(found) + 1, 60))
    for name, (metric, which) in SESSION_LINES.items():
        lines[name] = [found.get(t, {}).get(metric, {}).get(which) for t in lines["t"]]
    # The first and last minute also hold seconds outside the play: left out of the power numbers if there are others.
    inside = [t for t in found if t >= session["start"] and t + 60 <= session["end"]] or list(found)
    for part in ("cpu", "gpu"):
        got = [found[t][f"{part}.power"] for t in inside if f"{part}.power" in found[t]]
        if got:
            out["power"][part] = [sum(g["avg"] * g["n"] for g in got) / sum(g["n"] for g in got), max(g["max"] for g in got)]
    return out


def session_view(store, sid):
    """session_build() from the history database; an unknown id, or no store, gives "session": None."""
    if store is None or isinstance(sid, bool) or not isinstance(sid, int) or not 0 < sid < 2 ** 63:
        return session_build(None, [])
    try:
        session = store.session(sid)
        rows = store.minutes(SESSION_METRICS, session["start"], session["end"]) if session else []
    except Exception as e:
        return dict(session_build(None, []), error=f"{type(e).__name__}: {e}")
    return session_build(session, rows, store.days)


def demo_session(sid, now):
    """A demo session (games.demo_sessions) with made-up minutes, for the self-test."""
    from . import games
    import math
    session = next((s for s in games.demo_sessions(now) if s["id"] == sid), None)
    rows = []
    if session:
        for i, t in enumerate(range(int(session["start"] // 60) * 60, int(session["end"]), 60)):
            wave, fps = math.sin(i / 4), session["avg_fps"] + 8 * math.sin(i / 3)
            for metric, avg, spread in (("game.fps", fps, 20), ("game.frame_ms", 1000 / fps, 1), ("game.frame_p99", 1400 / fps, 2),
                                        ("cpu.temp", session["max_cpu"] - 5 + 3 * wave, 2),
                                        ("gpu.temp", session["max_gpu"] - 5 + 3 * wave, 2),
                                        ("cpu.power", 70 + 8 * wave, 10), ("gpu.power", 150 + 6 * wave, 8)):
                rows.append((t, metric, avg, avg - spread, avg + spread, 60))
    return session_build(session, rows, 30, selftest=True)
