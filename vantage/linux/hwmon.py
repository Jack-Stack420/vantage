"""Temperatures, fans, voltages and the battery from /sys/class/hwmon, read only and without root. In the place of
sensors.SensorSwitch, with a reading in the shape of sensors.parse(), so the screens and the history are the same.

Sensors are found by their driver's name and their label, never by the hwmon number, which changes from start to start.
A value that isn't there is None or left out, never a guess; "notes" says in plain words what is missing and why.
What costs something to ask (drives, memory sticks, Wi-Fi, battery) is asked every SLOW_SECS, the rest every second.
"""
import os
import re
import time

from .. import names
from . import amd
from .perf import _names, _read, diskstats, physical_drives

SLOW_SECS = 10.0
SCAN_SECS = 30.0     # looking for sensors that came or went
OLD_SECS = 600.0     # a sleeping hard disk's last temperature isn't shown longer than this

CPU = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "via_cputemp")
DRIVES = ("nvme", "drivetemp")
STICKS = ("spd5118", "jc42")
GPUS = ("amdgpu", "radeon", "nouveau", "i915", "xe")  # gpus.py reads these
LAPTOPS = ("thinkpad", "dell_smm", "dell_ddv", "hp", "asus", "applesmc", "acer", "msi_ec")  # their fan 1 is really there
TITLES = {"thinkpad": "ThinkPad", "acpitz": "Mainboard (ACPI)", "dell_smm": "Dell", "dell_ddv": "Dell", "hp": "HP", "asus": "ASUS",
          "applesmc": "Apple"}


def _int(path):
    try:
        return int(_read(path).strip())
    except ValueError:
        return None


def temperature(path):
    """°C or None. 0 and far-off values are how drivers and firmware say that nothing is there."""
    v = _int(path)
    return None if v is None or v == 0 or not -50_000 < v < 150_000 else v / 1000


def speed(path):
    v = _int(path)
    return None if v is None or not 0 <= v < 65535 else float(v)


class Chip:
    """One hwmon folder: its driver, the device behind it, and which inputs it has."""

    def __init__(self, path):
        self.path, self.name = path, _read(os.path.join(path, "name")).strip()
        self.device = os.path.realpath(os.path.join(path, "device"))
        files = _names(path)
        self.inputs = {}  # "temp": {number: label or ""}
        for kind in ("temp", "fan", "in"):
            numbers = sorted(int(m.group(1)) for m in (re.fullmatch(kind + r"(\d+)_input", f) for f in files) if m)
            self.inputs[kind] = {n: _read(os.path.join(path, f"{kind}{n}_label")).strip()[:30] for n in numbers}
        if self.name in GPUS:
            self.kind = "gpu"
        elif self.name in CPU:
            self.kind = "cpu"
        elif self.name in DRIVES:
            self.kind = "drive"
        elif self.name in STICKS:
            self.kind = "stick"
        elif "/power_supply/" in self.device + "/":
            own = _read(os.path.join(self.device, "type")).strip() == "Battery" \
                and _read(os.path.join(self.device, "scope")).strip() != "Device"  # Device: a mouse, a headset
            self.kind = "battery" if own else "other"
        elif re.search(r"/(ieee80211|net)/", self.device + "/"):
            self.kind = "network"
        else:
            self.kind = "board"

    def temps(self):
        return [(label, n, temperature(os.path.join(self.path, f"temp{n}_input"))) for n, label in self.inputs["temp"].items()]

    @property
    def title(self):
        return TITLES.get(self.name, self.name)


def chips(sys="/sys"):
    folder = os.path.join(sys, "class/hwmon")
    found = [Chip(os.path.join(folder, n)) for n in _names(folder)]
    return sorted((c for c in found if c.name), key=lambda c: (c.name, c.device))


def topology(sys="/sys"):
    """[(package, core, "P" / "E" / "C")] of every physical core, in order. P and E only where the CPU has both."""
    def cpus(name):
        out = set()
        for part in _read(os.path.join(sys, "devices", name, "cpus")).strip().split(","):
            a, _, b = part.partition("-")
            if a.isdigit():
                out.update(range(int(a), int(b or a) + 1))
        return out
    fast, small, found = cpus("cpu_core"), cpus("cpu_atom"), {}
    folder = os.path.join(sys, "devices/system/cpu")
    for name in _names(folder):
        if re.fullmatch(r"cpu\d+", name):
            package, core = (_int(os.path.join(folder, name, "topology", f)) for f in ("physical_package_id", "core_id"))
            if core is not None:
                n = int(name[3:])
                found[package or 0, core] = "P" if small and n in fast else "E" if fast and n in small else "C"
    return [(p, c, kind) for (p, c), kind in sorted(found.items())]


def unique(pairs):
    """Names used twice get a number, so no row or history line stands for two sensors."""
    seen, out = {}, []
    for name, value in pairs:
        seen[name] = seen.get(name, 0) + 1
        out.append((name if seen[name] == 1 else f"{name} ({seen[name]})", value))
    return out


class Sensors:
    """set(), poll(), status() and close() as sensors.SensorSwitch."""

    def __init__(self, sys="/sys", proc="/proc", clock=time.monotonic, drives=None):
        """drives: the disks.Drives that perf.LinuxSource has too, so both use the same drive numbers."""
        self.sys, self.proc, self.clock, self.drives = sys, proc, clock, drives
        self.on = True
        self._status = ("starting", "")
        self._chips, self._due = [], None
        self._cores = []
        dmi = os.path.join(sys, "class/dmi/id")  # not product_serial and the like: those are the owner's business
        self._computer = names.computer({k: _read(os.path.join(dmi, k)).strip() for k in (
            "sys_vendor", "product_name", "product_version", "product_family", "board_vendor", "board_name", "chassis_type")})
        self._kept = {}      # chip path: (when, what it said)
        self._running = {}   # amdgpu folder: (since when, places in gpu_metrics that hold a real core)
        self._spun = set()   # fans that have turned since Vantage started
        self._io = {}        # hard disk: its counters when it was last asked
        self._energy = None  # (when, microjoules) of the CPU package

    def set(self, on):
        self.on = bool(on)
        if not on:
            self._status = ("off", "")

    def status(self):
        return self._status

    def close(self):
        pass

    def poll(self, t=None):
        if not self.on:
            return None
        now = self.clock()
        if self._due is None or now >= self._due:
            self._chips, self._cores, self._due = chips(self.sys), topology(self.sys), now + SCAN_SECS
            paths = {c.path for c in self._chips}
            self._kept = {p: v for p, v in self._kept.items() if p in paths}
        r = self.read(now)
        found = r["cpu"]["package"] is not None or r["temps"] or r["fans"] or r["dimms"] or r["battery"] \
            or any(d["temp"] is not None for d in r["drives"].values())
        self._status = ("on", "") if found else ("none", "Linux shows no temperature or fan sensors on this computer.")
        return r if found else None

    def _slow(self, chip, now, ask):
        kept = self._kept.get(chip.path)
        if kept is None or now - kept[0] >= SLOW_SECS:
            kept = self._kept[chip.path] = (now, ask())
        return kept[1]

    def read(self, now):
        by = {}
        for chip in self._chips:
            by.setdefault(chip.kind, []).append(chip)
        notes = []
        cpu = self._cpu(by, now, notes)
        temps, volts = self._board(by, now)
        fans, sure, fan_chips = self._fans(by.get("board", []) + by.get("cpu", []))
        drives = self._drives(by.get("drive", []), now, notes)
        if not fans:
            notes.append("No fan speeds: no driver here reports a fan.")
        return {"cpu": cpu, "board": self._computer,
                "chip": ", ".join(sorted({c.name for c in by.get("board", []) + fan_chips if c.inputs["temp"] or c in fan_chips}))[:40],
                "temps": temps, "fans": fans, "sure_fans": sure, "volts": volts, "dimms": self._sticks(by.get("stick", []), now),
                "drives": drives, "battery": self._battery(by.get("battery", []), now), "health": False, "notes": notes}

    # ---- CPU
    def _cpu(self, by, now, notes):
        packages, cores, more = [], [], []
        for chip in by.get("cpu", []):
            values = chip.temps()
            for label, n, v in values:
                m = re.fullmatch(r"Core (\d+)", label)
                p = re.fullmatch(r"(?:Package|Physical) id (\d+)", label)
                if p:
                    packages.append(v)
                elif m:
                    cores.append((next((int(q.group(1)) for q in (re.fullmatch(r"(?:Package|Physical) id (\d+)", x[0]) for x in values)
                                        if q), 0), int(m.group(1)), v))
                elif label.startswith("Tccd"):
                    more.append((f"Chiplet {label[4:]}", v))
                elif label == "Tdie" or (label == "Tctl" and not any(x[0] == "Tdie" for x in values)) or not label:
                    packages.append(v)
        package = max((v for v in packages if v is not None), default=None)
        if package is None:  # no CPU driver: a board sensor that says it is the CPU's
            package = next((v for c in by.get("board", []) for label, _, v in c.temps()
                            if v is not None and label.lower() in ("cpu", "cpu package", "cpu temperature")), None)
        kinds, count, named = {(p, c): k for p, c, k in self._cores}, {}, []
        for p, c, v in sorted(cores, key=lambda x: x[:2]):
            kind = kinds.get((p, c), "C")
            count[kind] = count.get(kind, 0) + 1
            named.append((f"{kind}{count[kind]}", v))
        power = None
        for chip in by.get("gpu", []):
            if chip.name != "amdgpu":
                continue
            m = amd.read(os.path.join(chip.device, "gpu_metrics")) if awake(chip.device) else amd.metrics(b"")
            if not (m["integrated"] or "vddnb" in chip.inputs["in"].values()):
                continue
            if not named:
                named = self._amd_cores(chip.device, m["cores"], now)
            # On a chip with built-in graphics this is the power of the whole chip, not of the graphics
            uw = next((v for v in (_int(os.path.join(chip.path, f"power1_{w}")) for w in ("input", "average")) if v), None)
            power = uw / 1e6 if uw else None
        locked = False
        if power is None:
            power, locked = self._rapl(now)
        if package is None:
            notes.append("No CPU temperature: no driver here reports one.")
        elif not named:
            notes.append("No temperature per CPU core: the driver gives one for the whole CPU.")
        if locked:
            notes.append("CPU power is left out: Linux lets only an administrator read it.")
        temps = [v for _, v in named if v is not None]
        return {"package": package, "hottest": max(temps) if temps else None, "power": power, "cores_power": None, "vcore": None,
                "cores": named, "more": more}

    def _amd_cores(self, device, places, now):
        """gpu_metrics has a place for every core the chip was designed with, also those switched off at the factory, whose
        clock is always 0. Nothing is shown until the running ones are as many as Linux counts."""
        if not places:
            return []
        since, running = self._running.setdefault(device, (now, set()))
        running.update(i for i, (_, on) in enumerate(places) if on)
        if len(running) != len(self._cores):  # not known yet, or (after a while) not to be known
            return [(f"C{i + 1}", None) for i in range(len(self._cores))] if now - since < 60 else []
        return [(f"C{i + 1}", places[place][0] if place < len(places) else None) for i, place in enumerate(sorted(running))]

    def _rapl(self, now):
        """(W or None, is it there but only for root)."""
        folder = os.path.join(self.sys, "class/powercap")
        for name in _names(folder):
            path = os.path.join(folder, name)
            if not re.fullmatch(r"intel-rapl:\d+", name) or not _read(os.path.join(path, "name")).startswith("package"):
                continue
            try:
                with open(os.path.join(path, "energy_uj"), encoding="ascii") as f:
                    energy = int(f.read())
            except PermissionError:
                return None, True
            except (OSError, ValueError):
                return None, False
            before, self._energy = self._energy, (now, energy)
            if before and now > before[0] and energy >= before[1]:  # it starts again at 0 now and then
                return (energy - before[1]) / 1e6 / (now - before[0]), False
            return None, False
        return None, False

    # ---- board, fans
    def _board(self, by, now):
        temps, volts = [], []
        for chip in by.get("board", []):
            for label, n, v in chip.temps():
                if v is not None:
                    temps.append((f"{chip.title} {label or f'sensor {n}'}" if label or len(chip.inputs["temp"]) > 1 else chip.title, v))
            for n, label in chip.inputs["in"].items():
                v = _int(os.path.join(chip.path, f"in{n}_input"))
                if label and v:  # without a label it may be a divided voltage: not the real one
                    volts.append((label, v / 1000))
        for chip in by.get("network", []):
            for label, n, v in self._slow(chip, now, chip.temps):
                if v is not None:
                    temps.append(("Wi-Fi" if "/ieee80211/" in chip.device else "Network adapter", v))
        return unique(temps), unique(volts)

    def _fans(self, found):
        """([(name, rpm)], the names of those that are really there (the others may be an empty fan header), their chips)."""
        found = [c for c in found if c.inputs["fan"]]
        if any(c.name != "acpi_fan" for c in found):
            found = [c for c in found if c.name != "acpi_fan"]  # the same fan again, as the firmware tells it
        fans, sure = [], []
        for chip in found:
            for n, label in chip.inputs["fan"].items():
                v = speed(os.path.join(chip.path, f"fan{n}_input"))
                if v is None:
                    continue
                name = label or f"Fan {n}"
                fans.append((name if len(found) == 1 else f"{chip.title} {name}", v))
                if v > 0:
                    self._spun.add((chip.device, n))
                sure.append((chip.device, n) in self._spun or (chip.name.startswith(LAPTOPS) and n == 1))
        fans = unique(fans)
        return fans, [name for (name, _), real in zip(fans, sure) if real], found

    # ---- memory sticks, battery
    def _sticks(self, found, now):
        out = {}
        for chip in found:
            m = re.search(r"-00([0-9a-f]{2})$", chip.device)
            slot = int(m.group(1), 16) & 7 if m else 0
            while slot in out:
                slot += 1
            out[slot] = next((v for _, _, v in self._slow(chip, now, chip.temps)), None)
        return sorted(out.items())

    def _battery(self, found, now):
        """[(name, value, unit, digits)]"""
        out = []
        for i, chip in enumerate(found):
            name = "Battery" if len(found) == 1 else f"Battery {i + 1}"
            temps, volt, watt, state = self._slow(chip, now, lambda c=chip: (
                c.temps(), _int(os.path.join(c.path, "in0_input")), _int(os.path.join(c.path, "power1_input")),
                _read(os.path.join(c.device, "status")).strip()))
            out += [(f"{name} temperature", v, "°C", 0) for _, _, v in temps[:1] if v is not None]
            if volt:
                out.append((f"{name} voltage", volt / 1000, "V", 2))
            if watt is not None and (watt or state in ("Full", "Not charging")):
                out.append((f"{name} power (in or out)", watt / 1e6, "W", 1))
        return out

    # ---- drives
    def _drives(self, found, now, notes):
        """{drive number as in perf.py: {...}} for every real drive, with its temperature where there is one."""
        out, block, without = {}, os.path.join(self.sys, "block"), []
        counts = None
        for number, name in (self.drives.numbered() if self.drives else enumerate(physical_drives(self.sys))):
            device = os.path.realpath(os.path.join(block, name, "device"))
            chip = next((c for c in found if c.device == device), None)
            if chip is None and name.startswith("nvme"):  # behind the kernel's multipath layer
                chip = next((c for c in found if os.path.basename(c.device) == re.match(r"nvme\d+", name).group()), None)
            temp = age = None
            if chip is None:
                without.append(name)
            else:
                disk = _read(os.path.join(block, name, "queue/rotational")).strip() == "1"
                kept = self._kept.get(chip.path)
                if disk:  # asked only after it read or wrote something, so Vantage never keeps it from sleeping
                    counts = diskstats(_read(os.path.join(self.proc, "diskstats"))) if counts is None else counts
                    if kept is None or (now - kept[0] >= SLOW_SECS and counts.get(name) != self._io.get(name)):
                        self._io[name] = counts.get(name)
                        self._kept[chip.path] = kept = (now, chip.temps())
                    values = kept[1]
                else:
                    values = self._slow(chip, now, chip.temps)
                age = now - self._kept[chip.path][0]
                temp = next((v for label, _, v in values if label == "Composite"), values[0][2] if values else None)
                if age > OLD_SECS:
                    temp = None
            out[number] = {"temp": temp, "age": age, "name": " ".join(_read(os.path.join(block, name, "device/model")).split())[:60],
                           "life": None, "hours": None, "cycles": None, "written": None, "read": None, "health": None}
        if any(n.startswith("sd") for n in without):
            notes.append("No temperature for some drives: SATA drives need the drivetemp module, which an administrator can load; "
                         "USB drives rarely give one.")
        return out


def awake(device):
    """False if the device is switched off to save power: asking it anything could wake it."""
    return _read(os.path.join(device, "power/runtime_status")).strip() not in ("suspended", "suspending")
