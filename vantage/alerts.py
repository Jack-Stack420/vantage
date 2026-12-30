"""Alerts: watch the readers' snapshots for a reading past its limit, and say so once.

Read only: nothing here asks the hardware anything; it only looks at what readers.py already read, once a
second on the readers thread. Limits come from the settings (settings.clean): CPU, GPU and drive
temperatures, RAM in use, the GPU slowing itself down to protect itself, and a board fan that stops.

- A reading must stay at or past its limit for `alert_seconds` before it warns (a short spike doesn't).
- It warns once, then stays "active" until the reading is MARGIN below the limit again (no flapping).
- The same alert gives a Windows notification at most once every REPEAT_SECS; it is listed either way.
- A reading that isn't there (sensor reader off, GPU not read, a drive's old temperature) never warns, and
  ends an active alert quietly.
- Fans: only the board's fans (the Super I/O chip), and only one that had been spinning for SPIN_SECS.
  GPU fans are left out on purpose: most cards stop them when cool. A header that was always at 0 rpm has
  nothing plugged in.
- Linux (linux=True): there "the board's fans" is often a laptop's only fan, which stops by itself when it is cool. So a
  stopped fan only counts while the CPU is at FAN_HOT or more, for FAN_SECS at least; without a CPU temperature never.
  Every graphics card is watched, and after a pause in the readings (the computer slept) all waiting starts again.

view() is plain data for the link: {"on", "active": [...], "log": [newest first]}.
"""
import threading
import time

from . import drives

MARGIN = 3          # °C or % under the limit before an active alert ends
REPEAT_SECS = 600   # one notification per alert per 10 minutes at most
SPIN_SECS = 30      # a board fan must have spun this long before a stop counts
DRIVE_STALE = 300   # seconds: an older drive temperature (an idle hard disk) isn't used
FAN_HOT = 80        # Linux: °C of the CPU at which every fan that works would turn
FAN_SECS = 30       # Linux: how long it must stay stopped at that temperature
PAUSE_SECS = 15     # Linux: a gap in the readings this long means the computer slept
KEEP = 50           # alerts kept in the list (memory only)
PLACE = "settings"  # where a click on the notification leads: the list of alerts


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return float(value)


def temp_text(celsius, unit="C"):
    if unit == "F":
        return f"{celsius * 9 / 5 + 32:.0f} °F"
    return f"{celsius:.0f} °C"


def hold_text(seconds):
    return f"{seconds:.0f} s" if seconds < 90 else f"{seconds / 60:.0f} min"


class Alerts:
    """add(snap) on the readers thread; view(), configure() and clear() from any thread."""

    def __init__(self, values, notify=None, clock=time.time, linux=False):
        """values: settings.clean(...). notify(title, text) -> bool shows a notification."""
        self.notify, self.clock, self.linux = notify, clock, linux
        self.last = None    # when the last snapshot was
        self.lock = threading.Lock()
        self.values = dict(values)
        self.state = {}     # key -> {"over": since, "active": entry or None, "told": last notification time}
        self.fans = {}      # board fan name -> {"spin": since, "zero": since}
        self.log = []       # newest last
        self._next_id = 1

    def configure(self, values):
        """New settings. An alert whose check was turned off ends now."""
        with self.lock:
            self.values = dict(values)
            t = self.clock()
            for key, st in self.state.items():
                if st["active"] and not self._wanted(key):
                    self._end(st, t)
                if not self._wanted(key):
                    st["over"] = None

    def _wanted(self, key):
        v = self.values
        kind = key.split(":", 1)[0]
        if not v.get("alerts", True):
            return False
        return {"cpu": bool(v.get("alert_cpu_temp")), "gpu": bool(v.get("alert_gpu_temp")),
                "drive": bool(v.get("alert_drive_temp")), "ram": bool(v.get("alert_ram_pct")),
                "slow": bool(v.get("alert_gpu_slowdown")), "fan": bool(v.get("alert_fan_stop"))}.get(kind, False)

    # ---- the readers thread
    def add(self, snap):
        """One snapshot. Returns the alerts that started now (each also notified, if wanted)."""
        if not isinstance(snap, dict):
            return []
        t = _num(snap.get("t"))
        t = self.clock() if t is None else t
        started = []
        with self.lock:
            if self.linux:
                if self.last is not None and not 0 <= t - self.last < PAUSE_SECS:
                    for st in self.state.values():
                        st["over"] = None
                    for f in self.fans.values():
                        f["spin"] = f["zero"] = None
                self.last = t
            v = self.values
            unit = v.get("temp_unit", "C")
            hold = v.get("alert_seconds", 10)
            g = (snap.get("gpu") or {}).get("latest") or {}
            w = (snap.get("windows") or {}).get("latest") or {}
            sens = snap.get("sensors") or {}
            r = sens.get("reading") if sens.get("state") == "on" else None
            cpu = (r or {}).get("cpu") or {}

            checks = []  # (key, value, limit, title, text(value, limit))
            lim = v.get("alert_cpu_temp")
            checks.append(("cpu", _num(cpu.get("package")), lim, "CPU is hot",
                           lambda x, lim: f"CPU package at {temp_text(x, unit)} (your limit {temp_text(lim, unit)})"))
            lim = v.get("alert_gpu_temp")
            checks.append(("gpu", _num(g.get("temp")), lim, "GPU is hot",
                           lambda x, lim: f"GPU at {temp_text(x, unit)} (your limit {temp_text(lim, unit)})"))
            for n, card in enumerate(((snap.get("gpu") or {}).get("all") or [])[1:], 2):
                checks.append((f"gpu:{n}", _num((card.get("latest") or {}).get("temp")), lim, f"GPU {n} is hot",
                               lambda x, lim, n=n: f"GPU {n} at {temp_text(x, unit)} (your limit {temp_text(lim, unit)})"))
            lim = v.get("alert_drive_temp")
            infos = {str(n): d for n, d in ((r or {}).get("drives") or {}).items()}
            for drive in drives.listed(snap):  # by its own key: an alert stays with its drive when the order changes
                info = infos.get(drive["n"]) or {}
                age = _num(info.get("age"))
                temp = _num(info.get("temp")) if age is None or age <= DRIVE_STALE else None
                checks.append((f"drive:{drive['key']}", temp, lim, f"{drive['what']} is hot",
                               lambda x, lim, label=drive["name"]: f"{label} at {temp_text(x, unit)} "
                                                            f"(your limit {temp_text(lim, unit)})"))
            mem = w.get("memory") or {}
            total, used = _num(mem.get("total")), _num(mem.get("used"))
            pct = used / total * 100 if total and used is not None else None
            checks.append(("ram", pct, v.get("alert_ram_pct"), "Memory is nearly full",
                           lambda x, lim: f"{x:.0f} % of RAM in use (your limit {lim:.0f} %)"))
            cards = [c.get("latest") or {} for c in (snap.get("gpu") or {}).get("all") or []]
            g = next((c for c in cards if c.get("hardware_slowdown") is not None), g)  # only NVIDIA's driver tells
            slow = g.get("hardware_slowdown") if g else None
            names = [n for n in (g.get("reason_names") or []) if n not in ("idle", "power limit")] if g else []
            checks.append(("slow", None if slow is None else (1.0 if slow else 0.0), 1, "GPU is slowing itself down",
                           lambda x, lim: "The card is cutting its clocks to protect itself"
                                          + (f" ({', '.join(names)})" if names else "")
                                          + ". Check its cooling and power cables."))

            here = {c[0] for c in checks}
            checks += [(key, None, None, "", None) for key in self.state if key.startswith("drive:") and key not in here]  # unplugged
            for key, value, limit, title, text in checks:
                entry = self._level(key, value, limit, t, hold, title, text)
                if entry:
                    started.append(entry)
            if r is not None:
                started += self._fans(r.get("fans") or [], t, hold, _num(cpu.get("package")), unit)
            else:  # the sensor reader stopped: fan alerts end, nothing new from them
                for key in [k for k in self.state if k.startswith("fan:")]:
                    st = self.state[key]
                    if st["active"]:
                        self._end(st, t)
                    st["over"] = None
        for entry in started:
            self._tell(entry)
        return started

    def _level(self, key, value, limit, t, hold, title, text):
        st = self.state.setdefault(key, {"over": None, "active": None, "told": None})
        limit = _num(limit)
        if not self._wanted(key) or not limit or value is None:
            st["over"] = None
            if st["active"]:
                self._end(st, t)
            return None
        margin = 0.5 if key == "slow" else MARGIN
        if st["active"]:
            st["active"]["peak"] = max(st["active"]["peak"], value)
            if value < limit - margin:
                self._end(st, t)
                st["over"] = None
            return None
        if value < limit:
            st["over"] = None
            return None
        if st["over"] is None:
            st["over"] = t
        if t - st["over"] < hold:
            return None
        body = text(value, limit) + ("" if key == "slow" else f", for {hold_text(t - st['over'])}.")
        return self._start(st, key, title, body, t, value)

    def _fans(self, fans, t, hold, cpu=None, unit="C"):
        started = []
        idle_is_fine = self.linux and (cpu is None or cpu < FAN_HOT)
        hold = max(hold, FAN_SECS) if self.linux else hold
        seen = set()
        for name, rpm in fans[:40]:
            name = str(name)[:40]
            rpm = _num(rpm)
            if rpm is None or name in seen:
                continue
            seen.add(name)
            f = self.fans.setdefault(name, {"spin": None, "zero": None, "spun": False})
            key = f"fan:{name}"
            st = self.state.setdefault(key, {"over": None, "active": None, "told": None})
            if rpm > 0:
                f["spin"] = f["spin"] if f["spin"] is not None else t
                f["zero"] = None
                if t - f["spin"] >= SPIN_SECS:
                    f["spun"] = True
                if st["active"]:
                    self._end(st, t)
                continue
            f["spin"] = None
            if idle_is_fine:
                f["zero"] = None
                if st["active"]:
                    self._end(st, t)
                    f["spun"] = True  # it did turn once: if the CPU gets hot again, it counts again
                continue
            if not f["spun"] or not self._wanted(key):
                continue
            if f["zero"] is None:
                f["zero"] = t
            if st["active"] or t - f["zero"] < hold:
                continue
            entry = self._start(st, key, f"Fan stopped: {name}",
                                f"{name} was spinning and has read 0 rpm for {hold_text(t - f['zero'])}"
                                + (f" while the CPU is at {temp_text(cpu, unit)}. " if self.linux else ". ") +
                                "Check that it isn't blocked or unplugged.", t, 0.0)
            f["spun"] = False  # it must spin again before it can warn again
            started.append(entry)
        return started

    def _start(self, st, key, title, text, t, value):
        entry = {"id": self._next_id, "key": key, "title": title, "text": text, "t": t, "until": None,
                 "peak": value, "notified": False}
        self._next_id += 1
        st["active"] = entry
        self.log.append(entry)
        del self.log[:-KEEP]
        if self.values.get("notify", True) and (st["told"] is None or t - st["told"] >= REPEAT_SECS):
            st["told"] = t
            entry["notified"] = None  # to be sent, outside the lock
        return entry

    def _end(self, st, t):
        st["active"]["until"] = t
        st["active"] = None

    def _tell(self, entry):
        if entry["notified"] is None:
            sent = False
            if self.notify:
                try:
                    sent = bool(self.notify(entry["title"], entry["text"]))
                except Exception:
                    sent = False
            with self.lock:
                entry["notified"] = sent

    # ---- any thread
    def view(self):
        with self.lock:
            log = [dict(e) for e in reversed(self.log)]
            on = bool(self.values.get("alerts", True))
        return {"on": on, "active": [e for e in log if e["until"] is None], "log": log}

    def clear(self):
        """Forget the list (memory only). Alerts still active stay active, but leave the list."""
        with self.lock:
            self.log = []


def demo_view(t):
    """Two made-up alerts for the self-test, in view()'s shape."""
    a = Alerts({"alerts": True, "notify": False, "alert_gpu_temp": 85, "alert_seconds": 10,
                "alert_fan_stop": True, "temp_unit": "C"}, clock=lambda: t)
    gpu = {"t": t - 120, "gpu": {"latest": {"temp": 88}}, "sensors": {"state": "off"}}
    for i in range(12):
        a.add(dict(gpu, t=t - 120 + i))
    a.add({"t": t - 60, "gpu": {"latest": {"temp": 70}}, "sensors": {"state": "off"}})
    fan = {"state": "on", "reading": {"cpu": {}, "fans": [["System fan #1", 800.0]]}}
    for i in range(SPIN_SECS + 1):
        a.add({"t": t - 50 + i, "sensors": fan})
    stop = {"state": "on", "reading": {"cpu": {}, "fans": [["System fan #1", 0.0]]}}
    for i in range(11):
        a.add({"t": t - 15 + i, "sensors": stop})
    return a.view()
