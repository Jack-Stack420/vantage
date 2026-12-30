"""The Hardware screen's data, worked out from the readers' snapshots. Read only: nothing here asks the
hardware anything; it only looks at what readers.py already read.

- rows(snapshot): every sensor as a flat list (group, name, value, unit), in the screen's order.
- Tracker: the lowest and highest value of every row since Vantage started (or since Reset, which only
  forgets these numbers in memory), and how often each GPU slowdown reason was on. Runs in the core,
  so it keeps counting while the window is closed.
- gpu_cards(gpu data): what every graphics card tells, and what it doesn't and why.
- gpu_why(gpu data): why the GPU is slowing down, in plain words, from the driver's own reason bits.
- drive_health(snapshot): a verdict per drive (healthy / keep an eye on it / back it up / unknown) from
  the drive's own SMART counters, as the sensor reader passed them on.

Everything returned is plain data (dicts, lists, strings, numbers) for the link and the page.
"""
import threading
import time

from . import drives

GB = 1024 ** 3
MAX_ROWS = 300  # a runaway sensor list can't grow the tracker without end
GROUPS = ("CPU", "GPU", "Memory", "Board", "Drives")

# Warm / hot colour cues on the screen (the same as the Overview's; alerts come in step 5)
CPU_HEAT, GPU_HEAT, DRIVE_HEAT = (80, 90), (80, 87), (50, 60)

# The GPU's slowdown reason bits (see gpu.REASONS), as shown on the screen: (bit, short name, level)
REASON_ORDER = [(0x40, "Too hot (hardware)", "bad"), (0x80, "Power brake", "bad"),
                (0x8, "Hardware slowdown", "bad"), (0x20, "Heat (driver)", "warn"),
                (0x4, "Power limit", "info"), (0x2, "Clock setting", "info"),
                (0x100, "Display clock", "info"), (0x10, "Sync boost", "info"), (0x1, "Idle", "ok")]


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return float(value)


def _row(group, key, name, value, unit, digits=0, heat=None):
    row = {"id": f"{group}/{key}", "group": group, "name": str(name)[:48], "value": _num(value),
           "unit": unit, "digits": digits}
    if heat:
        row["warm"], row["hot"] = heat
    return row


def _gpu_group(i):
    return "GPU" if i == 0 else f"GPU {i + 1}"


def _gpu_rows(out, group, g, gd):
    out.append(_row(group, "load", "Load", g.get("util"), "%"))
    out.append(_row(group, "temp", "Temperature", g.get("temp"), "°C", heat=GPU_HEAT))
    out.append(_row(group, "power", "Power", g.get("power"), "W", 1))
    out.append(_row(group, "gfx", "Core clock", g.get("gfx"), "MHz"))
    out.append(_row(group, "mem", "Memory clock", g.get("mem"), "MHz"))
    vram = g.get("vram_used")
    out.append(_row(group, "vram", "VRAM used", None if _num(vram) is None else vram / GB, "GB", 2))
    speeds = gd.get("fan_speeds") or []
    if speeds:
        for i, (pct, rpm) in enumerate(speeds):
            label = f"Fan {i + 1}" if len(speeds) > 1 else "Fan"
            out.append(_row(group, f"fan{i}.pct", f"{label} duty", pct, "%"))
            if rpm is not None:
                out.append(_row(group, f"fan{i}.rpm", f"{label} speed", rpm, "rpm"))
    else:
        out.append(_row(group, "fan", "Fans", g.get("fan"), "%"))
    for key, name, value, unit, digits in g.get("more") or []:  # what only this card has
        out.append(_row(group, key, name, value, unit, digits, heat=GPU_HEAT if key == "hotspot" else None))


def rows(snap):
    """Every sensor in the snapshot: [{"id", "group", "name", "value", "unit", "digits", ("warm", "hot")}], a drive's
    also with "drive" (its lines of text) and "short" (the name without the drive's). A sensor that wasn't read this second has value None."""
    out = []
    if not isinstance(snap, dict):
        return out
    w = (snap.get("windows") or {}).get("latest")
    r = (snap.get("sensors") or {}).get("reading")

    # CPU
    if w:
        out.append(_row("CPU", "load", "Load", w["cpu"].get("total"), "%"))
        out.append(_row("CPU", "clock", "Clock (average)", w["cpu"].get("clock"), "MHz"))
    if r:
        cpu = r.get("cpu") or {}
        out.append(_row("CPU", "package", "Package temperature", cpu.get("package"), "°C", heat=CPU_HEAT))
        out.append(_row("CPU", "hottest", "Hottest core", cpu.get("hottest"), "°C", heat=CPU_HEAT))
        for name, temp in cpu.get("cores") or []:
            kind = {"P": "P-core", "E": "E-core"}.get(str(name)[:1], "Core")
            label = f"Chiplet {str(name)[3:]}" if str(name).startswith("CCD") else f"{kind} {str(name)[1:]}"
            out.append(_row("CPU", f"core.{name}", label, temp, "°C", heat=CPU_HEAT))
        for name, temp in cpu.get("more") or []:  # Linux: what the chip tells besides
            out.append(_row("CPU", f"more.{name}", name, temp, "°C", heat=CPU_HEAT))
        out.append(_row("CPU", "power", "Package power", cpu.get("power"), "W", 1))
        out.append(_row("CPU", "cores_power", "Cores power", cpu.get("cores_power"), "W", 1))
        if cpu.get("vcore") is not None:
            out.append(_row("CPU", "vcore", "Core voltage", cpu.get("vcore"), "V", 3))

    # GPU (one group for each card)
    cards = (snap.get("gpu") or {}).get("all")
    for i, card in enumerate([snap.get("gpu") or {}] if cards is None else cards):
        if card.get("latest"):
            _gpu_rows(out, _gpu_group(i), card["latest"], card.get("detail") or {})

    # Memory
    if w:
        out.append(_row("Memory", "used", "RAM used", w["memory"]["used"] / GB, "GB", 1))
    if r:
        for slot, temp in r.get("dimms") or []:
            out.append(_row("Memory", f"dimm{slot}", f"Stick in slot {slot}", temp, "°C"))

    # Board (the Super I/O chip: temperatures, fans, voltages)
    if r:
        for name, value in r.get("temps") or []:
            out.append(_row("Board", f"t.{name}", name, value, "°C"))
        for name, value in r.get("fans") or []:
            out.append(_row("Board", f"f.{name}", name, value, "rpm"))
        for name, value in r.get("volts") or []:
            out.append(_row("Board", f"v.{name}", name, value, "V", 3))
        for name, value, unit, digits in r.get("battery") or []:
            out.append(_row("Board", f"b.{name}", name, value, unit, digits))

    battery = (w or {}).get("battery")
    if battery:
        out.append(_row("Board", "b.Battery charge", "Battery charge", battery.get("percent"), "%"))
        if not any(" power " in name for name, *_ in (r or {}).get("battery") or []):  # Linux' sensors may have told it above
            out.append(_row("Board", "b.Battery power (in or out)", "Battery power (in or out)", battery.get("power"), "W", 1))

    # Drives
    disks = (w or {}).get("disks") or {}
    infos = {str(k): v for k, v in ((r or {}).get("drives") or {}).items()}
    for drive in drives.listed(snap):
        disk, info = disks.get(drive["n"]), infos.get(drive["n"])

        def row(key, what, value, unit, digits=0, heat=None):  # the table shows the drive once, above its rows
            out.append(dict(_row("Drives", f"{drive['key']}.{key}", f"{drive['what']} {what}",
                                 value, unit, digits, heat),
                            drive=[drive["head"], drive["detail"], drive["raw"]], short=what.capitalize()))
        if info is not None:
            row("temp", "temperature", info.get("temp"), "°C", heat=DRIVE_HEAT)
        if disk is not None:
            row("busy", "busy", disk.get("busy"), "%")
            for what in ("read", "write"):
                v = _num(disk.get(what))
                row(what, what, None if v is None else v / 1e6, "MB/s", 1)
    return out


class Tracker:
    """Min / max of every row and the GPU's slowdown reasons, since `since`. Thread safe. A sensor that was never read is left
    out of view(): every computer has other ones."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.lock = threading.Lock()
        self.snap = None
        self._reset(None)

    def _reset(self, t):
        self.since = t
        self.seen = {}        # id -> row with "min", "max" (insertion order = screen order, except the drives')
        self.places = {}      # "Drives/<key>" -> its place among the drives there now
        self.gpu_samples = 0  # seconds with a GPU reading
        self.reasons = {}     # bit -> seconds it was on

    def add(self, snap):
        """One snapshot (the readers thread, once a second)."""
        t = snap.get("t") if isinstance(snap, dict) else None
        found = rows(snap)
        places = {f"Drives/{drive['key']}": i for i, drive in enumerate(drives.listed(snap))}
        with self.lock:
            self.places = places or self.places
            self.snap = snap
            if self.since is None:
                self.since = t
            for row in self.seen.values():
                row["value"] = None  # gone this second (e.g. the sensor reader stopped): keep its min / max
            for row in found:
                old = self.seen.get(row["id"])
                if old is None:
                    if len(self.seen) >= MAX_ROWS:
                        continue
                    old = self.seen[row["id"]] = dict(row, min=None, max=None)
                old.update(row)  # a drive's name changes with its place; min / max stay with it
                v = row["value"]
                if v is not None:
                    old["min"] = v if old["min"] is None else min(old["min"], v)
                    old["max"] = v if old["max"] is None else max(old["max"], v)
            g = why_card((snap or {}).get("gpu")).get("latest")
            bits = g.get("reasons") if g else None
            if isinstance(bits, int) and not isinstance(bits, bool):
                self.gpu_samples += 1
                for bit, _, _ in REASON_ORDER:
                    if bits & bit:
                        self.reasons[bit] = self.reasons.get(bit, 0) + 1

    def reset(self):
        """Forget the min / max and the slowdown counts (memory only); counting starts again now."""
        with self.lock:
            self._reset(self.clock())

    def view(self):
        """Everything the Hardware screen shows, plain data."""
        with self.lock:
            snap = self.snap
            table = [dict(row) for row in self.seen.values() if row["min"] is not None
                     and (row["group"] != "Drives" or row["id"].split(".")[0] in self.places)]  # an unplugged drive's wait for it
            places = dict(self.places)
            # Rows grouped in screen order; within a group, the order they first came in
            order = {name: i for i, name in enumerate(GROUPS)}
            table.sort(key=lambda row: (order.get(row["group"].split(" ")[0], len(GROUPS)), row["group"], places.get(row["id"].split(".")[0], 0)))
            samples, counts, since = self.gpu_samples, dict(self.reasons), self.since
        shares = [{"name": name, "level": level, "share": counts.get(bit, 0) / samples}
                  for bit, name, level in REASON_ORDER if samples]
        sensors = (snap or {}).get("sensors") or {"state": "off", "detail": "", "reading": None}
        return {"t": (snap or {}).get("t"), "since": since, "demo": bool((snap or {}).get("demo")),
                "rows": table, "gpu": gpu_why(why_card((snap or {}).get("gpu"))), "slowdown": shares,
                "why": tells_why((snap or {}).get("gpu")), "cards": gpu_cards((snap or {}).get("gpu")),
                "gpu_seconds": samples, "drives": drive_health(snap),
                "sensors": {"state": sensors.get("state"), "detail": sensors.get("detail") or "",
                            "notes": (sensors.get("reading") or {}).get("notes") or []}}


# ------------------------------------------------------------------ the graphics cards
def gpu_cards(gpu):
    """[{"group", "title", "text" (why there are no readings, or ""), "facts": [[label, text]], "notes": [what is missing and
    why]}] for every graphics card."""
    out = []
    for i, card in enumerate((gpu or {}).get("all") or []):
        g, d, facts = card.get("latest"), card.get("detail") or {}, []
        if g:
            def fact(label, value, text):
                if _num(value) is not None:
                    facts.append([label, text])
            top, limit, vram = _num(d.get("max_gfx")), _num(g.get("limit")), _num(d.get("vram"))
            fact("Load", g.get("util"), f"{_w(g.get('util'))} %")
            fact("Core clock", g.get("gfx"), f"{_w(g.get('gfx'))} MHz" + (f" of {_w(top)} MHz max" if top else ""))
            top = _num(d.get("max_mem"))
            fact("Memory clock", g.get("mem"), f"{_w(g.get('mem'))} MHz" + (f" of {_w(top)} MHz max" if top else ""))
            fact("Temperature", g.get("temp"), f"{_w(g.get('temp'))} °C")
            fact("Power", g.get("power"), f"{_w(g.get('power'), 1)} W" + (f" of {_w(limit)} W limit" if limit else ""))
            used = _num(g.get("vram_used"))
            fact("VRAM", used, f"{(used or 0) / GB:.1f}" + (f" of {vram / GB:.1f} GB" if vram else " GB"))
            shared, room = next((v for key, _, v, *_ in g.get("more") or [] if key == "shared"), None), _num(d.get("shared"))
            fact("Shared RAM", shared, f"{shared or 0:.1f}" + (f" of up to {room / GB:.1f} GB" if room else " GB"))
            link, best = d.get("link"), d.get("pcie_max")
            if link:
                facts.append(["PCIe link", f"Gen {link[0]} x{link[1]}" + (f" (up to Gen {best[0]} x{best[1]})" if best else "")])
        facts.append(["Type", "Built into the CPU" if d.get("integrated") else "Separate card"])
        if d.get("driver"):
            facts.append(["Driver", str(d["driver"])])
        out.append({"group": _gpu_group(i), "title": str(d.get("name") or "Graphics card"), "facts": facts,
                    "text": "" if g else card.get("error") or "Waiting for the graphics driver.",
                    "notes": list(d.get("notes") or []) if g else []})
    return out


# ------------------------------------------------------------------ why the GPU slows down
def why_card(gpu):
    """The card gpu_why() is about: NVIDIA's (only its driver tells the reasons), else the main one."""
    gpu = gpu or {}
    return next((c for c in gpu.get("all") or [] if (c.get("detail") or {}).get("maker") == "NVIDIA"), gpu)


def tells_why(gpu):
    """Whether there is a card whose driver tells why it slows down."""
    return (gpu or {}).get("all") is None or (why_card(gpu).get("detail") or {}).get("maker") == "NVIDIA"


def _w(v, digits=0):
    v = _num(v)
    return "—" if v is None else f"{v:.{digits}f}"


def gpu_why(gpu):
    """{"level": ok | info | warn | bad | off, "headline", "text", "active": [short names], "facts": [[label, text]]}"""
    gpu = gpu or {}
    g, d = gpu.get("latest"), gpu.get("detail") or {}
    if not g:
        return {"level": "off", "headline": "GPU not read", "active": [], "facts": [],
                "text": gpu.get("error") or "Waiting for the graphics driver."}
    bits = g.get("reasons")
    power, limit, default = _num(g.get("power")), _num(g.get("limit")), _num(d.get("default_limit"))
    lowered = limit is not None and default is not None and limit < default - 1
    if not isinstance(bits, int) or isinstance(bits, bool):
        level, headline = "off", "The driver doesn't say"
        text = "This card or driver doesn't report why its clocks change."
        active = []
    else:
        active = [name for bit, name, _ in REASON_ORDER if bits & bit]
        if bits & 0x40:
            level, headline = "bad", "Too hot: the card is cutting its clocks hard"
            text = ("The GPU hit its own hardware temperature limit and slowed itself down to protect itself. "
                    "Check its fans, the case airflow and dust.")
        elif bits & 0x80:
            level, headline = "bad", "Power brake: told to slow down"
            text = ("The card was signalled to slow down at once, usually because the power supply or its "
                    "cable can't keep up. Check the GPU's power cables.")
        elif bits & 0x8:
            level, headline = "bad", "Hardware slowdown"
            text = ("The card cut its clocks by itself, for heat or because its power supply couldn't keep up. "
                    "Check its temperature, fans and power cables.")
        elif bits & 0x20:
            level, headline = "warn", "Slowing down a little for heat"
            text = ("The driver is lowering the clocks to keep the GPU cooler. More airflow or a lower power "
                    "limit helps.")
        elif bits & 0x4:
            level, headline = "info", "Held back by its power limit"
            if lowered:
                text = (f"It is using all the power it is allowed: {_w(power)} W of a {_w(limit)} W limit. "
                        f"That limit is set below the card's default of {_w(default)} W, so this is expected. "
                        "It goes back to the default when the PC restarts.")
            else:
                text = (f"It is using all the power it is allowed ({_w(limit)} W). That's normal under full load: "
                        "the GPU boosts as high as its power limit allows.")
        elif bits & (0x2 | 0x100 | 0x10):
            level, headline = "info", "Clocks held by a setting"
            text = ("A clock setting (an application clock, the display clock or sync boost) is capping the "
                    "clocks. Nothing is wrong.")
        elif bits & 0x1:
            level, headline = "ok", "Not held back: idle"
            text = "Nothing is asking much of the GPU, so it runs slowly to save power. That's normal."
        else:
            level, headline = "ok", "Not held back"
            text = "Nothing is limiting the GPU right now: it runs as fast as the work needs."
    facts = [["Load", f"{_w(g.get('util'))} %"]]
    top = _num(d.get("max_gfx"))
    facts.append(["Core clock", f"{_w(g.get('gfx'))} MHz" + (f" of {_w(top)} MHz max" if top else "")])
    facts.append(["Power", f"{_w(power, 1)} W of {_w(limit)} W limit"])
    if default is not None:
        facts.append(["Default limit", f"{_w(default)} W" + (" (yours is lower)" if lowered else "")])
    slow = _num(d.get("slow_temp"))
    facts.append(["Temperature", f"{_w(g.get('temp'))} °C" + (f" (slows at {_w(slow)} °C)" if slow else "")])
    link, top_link = d.get("link"), d.get("pcie_max")
    if link:
        facts.append(["PCIe link", f"Gen {link[0]} x{link[1]}" + (f" (up to Gen {top_link[0]} x{top_link[1]})" if top_link else "")])
    if d.get("driver"):
        facts.append(["Driver", str(d["driver"])])
    # a laptop's card often has no power limit to tell: leave out what it doesn't say
    facts = [[k, v.replace(" of — W limit", "")] for k, v in facts if not v.startswith("—")]
    text = text.replace(" (— W)", "")
    return {"level": level, "headline": headline, "text": text, "active": active, "facts": facts}


# ------------------------------------------------------------------ drive health
def _count(raw, attribute):
    v = _num((raw or {}).get(attribute)) if raw else None
    if v is None:
        v = _num((raw or {}).get(str(attribute))) if raw else None
    return None if v is None else int(v)


def _tb(v):
    v = _num(v)
    if v is None:
        return None
    return f"{v / 1e12:.1f} TB" if v >= 1e12 else f"{v / 1e9:.0f} GB" if v >= 1e9 else f"{v / 1e6:.0f} MB"


def verdict(info, sensors_on=True, supported=True):
    """(level, headline, text) for one drive's sensor-reader entry (sensors.parse's drives[n]) or None.
    level: good | warn | bad | unknown."""
    if not supported:
        return "unknown", "Health not read", "Linux lets only an administrator read a drive's own health data (SMART)."
    if not info:
        if not sensors_on:
            return "unknown", "Not read", "Drive health needs Vantage's sensor reader (see Settings)."
        return "unknown", "No health data", "The sensor reader found no SMART data for this drive."
    health = info.get("health") or {}
    raw = health.get("raw") or {}
    life = _num(info.get("life"))
    status = str(health.get("status") or "").lower()
    pending, bad, moved, events = _count(raw, 197), _count(raw, 198), _count(raw, 5), _count(raw, 196)
    if pending or bad:
        n = (pending or 0) + (bad or 0)
        return ("bad", "Back up this drive",
                f"It has {n} sector{'s' if n != 1 else ''} it can't read reliably. Copy what matters to another "
                "drive soon, then think about replacing it.")
    if life is not None and life <= 10:
        return "bad", "Nearly worn out", f"Only {life:.0f} % of its rated life is left. Plan to replace it."
    if any(word in status for word in ("bad", "fail", "critical")):
        return "bad", "The drive reports a problem", "Its own health check failed. Back it up and replace it."
    if moved or events:
        n = moved or events
        return ("warn", "Keep an eye on it",
                f"It has swapped {n} worn sector{'s' if n != 1 else ''} for spares. A few are common; if the number "
                "keeps growing, back it up and replace it.")
    if life is not None and life <= 30:
        return "warn", "Wearing out", f"{life:.0f} % of its rated life is left. Fine for now; keep backups."
    if "warn" in status:
        return "warn", "Keep an eye on it", "Its own health check gives a warning."
    if not health and life is None:
        return "unknown", "No health data", "This drive gives no SMART data to the sensor reader."
    if life is not None:
        return "good", "Healthy", f"{life:.0f} % of its rated life left, and no bad sectors."
    return "good", "Healthy", "No bad, pending or unreadable sectors."


def drive_health(snap):
    """[{"n", "key", "head", "detail", "raw", "letters", "level", "headline", "text", "life", "used", "age", "facts"}],
    one per drive Windows or the sensor reader knows, in drives.arrange()'s order and with its names."""
    if not isinstance(snap, dict):
        return []
    sensors = snap.get("sensors") or {}
    r = sensors.get("reading") or {}
    infos = {str(k): v for k, v in (r.get("drives") or {}).items()}
    out = []
    for drive in drives.listed(snap):
        info, letters = infos.get(drive["n"]), drive["letters"]
        health = (info or {}).get("health") or {}
        level, headline, text = verdict(info, sensors.get("state") == "on", r.get("health") is not False and sensors.get("state") != "none")
        space = drive["space"]
        facts = []
        if info:
            raw = health.get("raw") or {}
            temp = _num(info.get("temp"))
            if temp is not None:
                facts.append(["Temperature", f"{temp:.0f} °C"])
            hours = _num(info.get("hours"))
            if hours is not None:
                facts.append(["Powered on", f"{hours:,.0f} h ({hours / 24 / 365:.1f} years)" if hours >= 24 * 365
                              else f"{hours:,.0f} h ({hours / 24:.0f} days)"])
            cycles = _num(info.get("cycles"))
            if cycles is not None:
                facts.append(["Times switched on", f"{cycles:,.0f}"])
            if _tb(info.get("written")):
                facts.append(["Written", _tb(info.get("written"))])
            if _tb(info.get("read")):
                facts.append(["Read", _tb(info.get("read"))])
            for attribute, label in ((5, "Swapped sectors"), (196, "Swap events"), (197, "Pending sectors"),
                                     (198, "Unreadable sectors")):
                v = _count(raw, attribute)
                if v is not None:
                    facts.append([label, f"{v:,}"])
        if space["text"]:
            facts.append(["Space" if space["percent"] is None else "Space used", space["text"]])
        if space["note"]:
            facts.append(["About its space", space["note"]])
        if any(x.startswith("/") for x in letters):
            facts.append(["Used at", " ".join(letters)])  # Linux
        if drive["bus"]:
            facts.append(["Connected by", drive["bus"]])
        out.append({"n": drive["n"], "key": drive["key"], "head": drive["head"], "detail": drive["detail"], "raw": drive["raw"], "letters": letters,
                    "level": level, "headline": headline, "text": text, "life": _num((info or {}).get("life")),
                    "used": space["percent"],
                    "age": _num((info or {}).get("age")), "facts": facts})
    return out
