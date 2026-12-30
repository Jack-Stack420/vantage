"""Graphics cards on Linux, read only and without root: AMD and Intel from /sys, NVIDIA through its own library (gpu.py).
What it has in common with Windows' cards.py is in cardlist.py.

The main card is a separate card before one built into the CPU, then the first by PCI address. What a card or its driver doesn't
tell is None, and detail["notes"] says why. A card that is switched
off to save power isn't asked anything: that could wake it.
"""
import os
import re
import time

from .. import gpu as nvml
from .. import names
from ..cardlist import GB, KEYS, NONE_FOUND, SCAN_SECS, CardList, Given, shows
from . import amd
from .hwmon import Chip, _int, awake, speed, temperature
from .perf import _names, _read

FILES_SECS = 5.0  # looking for programs that began or stopped using an Intel card
MAKERS = {0x1002: "AMD", 0x8086: "Intel", 0x10DE: "NVIDIA"}
ASLEEP = "Switched off to save power: nothing is using it."


def pci_name(vendor, device, files=("/usr/share/misc/pci.ids", "/usr/share/hwdata/pci.ids")):
    """The card's name in the system's list of PCI devices, the marketing name in [brackets] if it has one, or ""."""
    text = next((t for t in map(_read, files) if t), "")
    m = re.search(rf"^{vendor:04x}  .*\n(?:[\t#].*\n|\n)*?\t{device:04x}  (.+)$", text, re.M)
    if not m:
        return ""
    name = re.findall(r"\[([^\]]+)\]", m.group(1))
    return name[-1] if name else m.group(1)


def amd_name(device, revision, path="/usr/share/libdrm/amdgpu.ids"):
    m = re.search(rf"^{device:04X},\s*{revision:02X},\s*(.+)$", _read(path), re.M | re.I)
    return m.group(1).strip() if m else ""


def integrated_amd_name(cpuinfo):
    """AMD puts the name of the built-in graphics in the CPU's: "... w/ Radeon 760M"."""
    m = re.search(r"^model name\s*:.*?\b(?:w/|with)\s+(Radeon.+)$", cpuinfo, re.M)
    return f"AMD {m.group(1).strip()}" if m else ""


def levels(text):
    """(MHz now or None, highest MHz or None) from a pp_dpm_* file: "1: 652Mhz *"."""
    found = re.findall(r"^\S+:\s*(\d+)\s*Mhz\s*(\*?)", text, re.M | re.I)
    now = next((int(v) for v, star in found if star), None)
    return now, max((int(v) for v, _ in found), default=None)


def pcie(device, which):
    """(generation, lanes) or None."""
    rate = re.match(r"([\d.]+)", _read(os.path.join(device, f"{which}_link_speed")))
    lanes = _int(os.path.join(device, f"{which}_link_width"))
    gen = {2.5: 1, 5.0: 2, 8.0: 3, 16.0: 4, 32.0: 5, 64.0: 6}.get(float(rate.group(1))) if rate else None
    return (gen, lanes) if gen and lanes and lanes < 255 else None


class Clients:
    """How busy an Intel card is with the user's own programs, from what the kernel counts for each of them
    (/proc/<pid>/fdinfo, "drm-engine-*" in i915 and "drm-cycles-*" in xe). The card's own total needs root."""

    def __init__(self, bus, proc="/proc", clock=time.monotonic):
        self.bus, self.proc, self.clock = bus, proc, clock
        self.files, self.due = [], None
        self.before = None  # (when, {(client, engine): (used, total or None)})

    def _find(self):
        found = []
        for pid in _names(self.proc):
            if pid.isdigit():
                folder = os.path.join(self.proc, pid, "fd")
                for fd in _names(folder):  # other users' programs: not readable, so not counted
                    try:
                        if os.readlink(os.path.join(folder, fd)).startswith("/dev/dri/"):
                            found.append(os.path.join(self.proc, pid, "fdinfo", fd))
                    except OSError:
                        pass
        return found

    def load(self):
        """% of the busiest part of the card since the last call, or None."""
        now = self.clock()
        if self.due is None or now >= self.due:
            self.files, self.due = self._find(), now + FILES_SECS
        used, capacity = {}, {}
        for path in self.files:
            fields = dict(re.findall(r"^(drm-[\w-]+):\s*(\S+)", _read(path), re.M))
            if fields.get("drm-pdev") != self.bus or "drm-client-id" not in fields:
                continue
            client = fields["drm-client-id"]
            for key, value in fields.items():
                if not value.isdigit():
                    continue
                if key.startswith("drm-engine-capacity-"):
                    capacity[key[20:]] = max(1, int(value))
                elif key.startswith("drm-engine-"):
                    used[client, key[11:]] = (int(value), None)
                elif key.startswith("drm-cycles-"):
                    total = fields.get("drm-total-cycles-" + key[11:], "")
                    if total.isdigit():
                        used[client, key[11:]] = (int(value), int(total))
        before, self.before = self.before, (now, used)
        if not used or before is None or now <= before[0]:
            return None
        shares = {engine: 0.0 for _, engine in used}
        for (client, engine), (value, total) in used.items():
            old = before[1].get((client, engine))
            if old is None:
                continue
            span = (now - before[0]) * 1e9 if total is None else total - old[1]
            if span > 0:
                shares[engine] += max(0, value - old[0]) / span / capacity.get(engine, 1) * 100
        return min(100.0, max(shares.values()))


class Card:
    """A card read from /sys. Subclasses fill in what their driver has."""
    integrated = False

    def __init__(self, bus, device, card=None, sys="/sys", proc="/proc", clock=time.monotonic):
        self.bus, self.device, self.card, self.sys, self.proc, self.clock = bus, device, card, sys, proc, clock
        self.vendor, self.product = self._hex("vendor"), self._hex("device")
        self.driver = os.path.basename(os.path.realpath(os.path.join(device, "driver"))) \
            if os.path.exists(os.path.join(device, "driver")) else ""
        self.latest, self.error, self.detail = None, None, {}
        self.given = Given()
        self._chip = None
        self._energy = None

    def _hex(self, name):
        try:
            return int(_read(os.path.join(self.device, name)).strip(), 16)
        except ValueError:
            return 0

    def _file(self, name):
        return os.path.join(self.device, name)

    @property
    def maker(self):
        return MAKERS.get(self.vendor, "")

    @property
    def rank(self):
        return (self.integrated, self.vendor not in MAKERS, self.bus)

    def name(self):
        name = pci_name(self.vendor, self.product)
        maker = self.maker
        if name:
            return name if maker.lower() in name.lower() else f"{maker} {name}"
        return f"{maker} graphics" if maker else "Graphics card"

    def hwmon(self):
        """The card's own hwmon folder, looked for again if it went away (its number changes)."""
        if self._chip is None or not os.path.isdir(self._chip.path):
            folder = self._file("hwmon")
            self._chip = next((Chip(os.path.join(folder, n)) for n in _names(folder)), None)
        return self._chip

    def _temps(self):
        chip = self.hwmon()
        return {label.lower() or f"temp{n}": v for label, n, v in chip.temps() if v is not None} if chip else {}

    def _micro(self, name):
        """A µW value in W; 0 there means there is none."""
        chip = self.hwmon()
        v = _int(os.path.join(chip.path, name)) if chip else None
        return v / 1e6 if v else None

    def _fans(self):
        chip, out = self.hwmon(), []
        for n in chip.inputs["fan"] if chip else ():
            rpm, duty = speed(os.path.join(chip.path, f"fan{n}_input")), _int(os.path.join(chip.path, f"pwm{n}"))
            if rpm is not None:
                out.append((None if duty is None else duty / 255 * 100, rpm))
        return out

    def details(self):
        link = None if self.integrated else pcie(self.device, "max")
        return {"name": names.gpu(self.name()), "vram": None, "driver": self.driver, "max_gfx": None, "max_mem": None,
                "default_limit": self._micro("power1_cap_default"), "min_limit": None, "max_limit": None, "slow_temp": None,
                "pcie_max": link, "fans": len(self._fans()), "integrated": self.integrated, "maker": self.maker,
                "notes": []}

    def read(self):
        """The keys of gpu.Nvml.read(), and "more": [(key, name, value, unit, digits)] for what only this card has."""
        return dict(dict.fromkeys(KEYS), more=[])

    def step(self, t):
        if not awake(self.device):
            self.latest, self.error = None, ASLEEP
            self.detail = {"name": self.detail.get("name") or names.gpu(self.name()), "integrated": self.integrated, "driver": self.driver,
                           "maker": self.maker, "notes": []}
            return
        if "fans" not in self.detail:
            self.detail = self.details()
        got = self.read()
        self.detail["fan_speeds"] = self._fans()
        self.detail["link"] = None if self.integrated else pcie(self.device, "current")
        if all(v is None for k, v in got.items() if k != "more") and not got["more"]:
            self.latest = None
            self.error = f"The {self.driver} driver gives no readings." if self.driver else "No driver is loaded for it."
            return
        self.given.saw(got, *(["fan"] if self.detail["fan_speeds"] else []))
        self.detail["absent"] = self.given.absent()
        got["reason_names"], got["hardware_slowdown"] = [], None  # only NVIDIA's driver tells
        self.latest, self.error = got, None

    def fail(self, text, t):
        self.latest, self.error = None, text

    def data(self):
        return {"id": self.bus, "latest": self.latest, "detail": dict(self.detail), "error": self.error}

    def close(self):
        pass


class AmdCard(Card):
    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        chip = self.hwmon()
        self.integrated = bool(amd.read(self._file("gpu_metrics"))["integrated"] if awake(self.device) else False) \
            or bool(chip and "vddnb" in chip.inputs["in"].values())

    def name(self):
        return (_read(self._file("product_name")).strip()[:60] or amd_name(self.product, self._hex("revision"))
                or (integrated_amd_name(_read(os.path.join(self.proc, "cpuinfo"))) if self.integrated else "") or super().name())

    def details(self):
        out = super().details()
        out["vram"] = _int(self._file("mem_info_vram_total")) or None
        out["max_gfx"], out["max_mem"] = levels(_read(self._file("pp_dpm_sclk")))[1], levels(_read(self._file("pp_dpm_mclk")))[1]
        out["min_limit"], out["max_limit"] = self._micro("power1_cap_min"), self._micro("power1_cap_max")
        if self.integrated:
            out["shared"] = _int(self._file("mem_info_gtt_total"))
            if not out["fans"]:
                out["notes"].append("No fan of its own: the computer's fan cools it.")
        return out

    def read(self):
        out, chip = super().read(), self.hwmon()
        m, temps = amd.read(self._file("gpu_metrics")), self._temps()
        clocks = {label: _int(os.path.join(chip.path, f"freq{n}_input")) for n in (1, 2)
                  for label in [_read(os.path.join(chip.path, f"freq{n}_label")).strip()]} if chip else {}
        out["temp"] = temps.get("edge", next(iter(temps.values()), None))
        if self.integrated:  # its hwmon power is the whole chip's: shown with the CPU (hwmon.py)
            out["power"] = m["gfx_power"]
        else:
            power = self._micro("power1_average")
            out["power"] = self._micro("power1_input") if power is None else power
            out["limit"] = self._micro("power1_cap")
        out["gfx"] = clocks["sclk"] / 1e6 if clocks.get("sclk") else levels(_read(self._file("pp_dpm_sclk")))[0]
        out["mem"] = clocks["mclk"] / 1e6 if clocks.get("mclk") else levels(_read(self._file("pp_dpm_mclk")))[0] or m["mem"]
        out["util"] = _int(self._file("gpu_busy_percent"))
        out["vram_used"] = _int(self._file("mem_info_vram_used")) if self.detail.get("vram") else None
        fans = self._fans()
        out["fan"] = fans[0][0] if fans else None
        for key, label, name in (("hotspot", "junction", "Hot spot"), ("memtemp", "mem", "Memory temperature")):
            if label in temps:
                out["more"].append((key, name, temps[label], "°C", 0))
        for key, file, name in (("membusy", "mem_busy_percent", "Memory controller load"), ("video", "vcn_busy_percent", "Video engine load")):
            v = _int(self._file(file))
            if v is not None and 0 <= v <= 100:
                out["more"].append((key, name, v, "%", 0))
        shared = _int(self._file("mem_info_gtt_used"))
        if shared is not None and self.integrated:
            out["more"].append(("shared", "Shared RAM used", shared / GB, "GB", 2))
        for n, label in chip.inputs["in"].items() if chip else ():
            v = _int(os.path.join(chip.path, f"in{n}_input"))
            if label == "vddgfx" and v:  # 0: not told
                out["more"].append(("volt", "Core voltage", v / 1000, "V", 3))
        return out


class IntelCard(Card):
    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.integrated = self.bus == "0000:00:02.0"  # where Intel's built-in graphics always are
        self.clients = Clients(self.bus, self.proc, self.clock)

    def _clock(self, which):
        """MHz: i915 keeps its files with the card, xe with the first graphics unit."""
        old = {"now": ("gt_act_freq_mhz",), "max": ("gt_RP0_freq_mhz", "gt_max_freq_mhz")}[which]
        new = {"now": ("act_freq",), "max": ("rp0_freq", "max_freq")}[which]
        for path in [os.path.join(self.card or "", n) for n in old] + [self._file(f"tile0/gt0/freq0/{n}") for n in new]:
            v = _int(path)
            if v is not None:
                return v
        return None

    def details(self):
        out = super().details()
        out["max_gfx"] = self._clock("max")
        out["default_limit"] = self._micro("power1_rated_max")
        out["notes"].append("Load counts your own programs only: the card's total needs administrator rights.")
        if self.integrated:
            out["notes"].append("No temperature or power of its own: it is part of the CPU.")
            out["notes"].append("It has no memory of its own: it uses the computer's RAM.")
        else:
            out["notes"].append("Memory in use is left out: Linux tells it only to an administrator.")
        return out

    def _power(self):
        power = self._micro("power1_input")
        if power is not None:
            return power
        chip = self.hwmon()
        energy, now = _int(os.path.join(chip.path, "energy1_input")) if chip else None, self.clock()
        before, self._energy = self._energy, None if energy is None else (now, energy)
        if energy is None or before is None or now <= before[0] or energy < before[1]:
            return None
        return (energy - before[1]) / 1e6 / (now - before[0])

    def read(self):
        out, temps = super().read(), self._temps()
        out["temp"] = temps.get("pkg", next(iter(temps.values()), None))
        out["power"], out["limit"] = self._power(), self._micro("power1_max")
        out["gfx"], out["util"] = self._clock("now"), self.clients.load()
        if "vram" in temps:
            out["more"].append(("memtemp", "Memory temperature", temps["vram"], "°C", 0))
        return out


class OtherCard(Card):
    """Any other driver (nouveau, radeon, a virtual machine's): what its hwmon folder has."""

    def read(self):
        out, temps, fans = super().read(), self._temps(), self._fans()
        out["temp"] = next(iter(temps.values()), None)
        out["power"] = self._micro("power1_average") or self._micro("power1_input")
        out["fan"] = fans[0][0] if fans else None
        return out


class NvidiaCard(Card):
    """readers.GpuReader does the reading, as on Windows."""

    def __init__(self, *args, library=None, **more):
        super().__init__(*args, **more)
        from ..readers import GpuReader
        self.reader = GpuReader(lambda: nvml.Nvml(library=library, bus=self.bus))

    def step(self, t):
        if not awake(self.device):
            self.reader.close()
            self.reader.latest = None
            self.latest, self.error = None, ASLEEP
        else:
            self.reader.step(t)
            self.latest, self.error = self.reader.latest, self.reader.error
        self.detail = dict(self.reader.detail) if self.latest else {"name": names.gpu(self.name())}
        self.detail.update(integrated=False, maker=self.maker, notes=[])

    def close(self):
        self.reader.close()


def find(sys="/sys", proc="/proc", clock=time.monotonic, library=None, known=()):
    """Every graphics card, the main one first. Cards in `known` ({address and driver: Card}) are kept as they are."""
    known, out = dict(known), {}
    nodes = {}
    for name in _names(os.path.join(sys, "class/drm")):
        if re.fullmatch(r"card\d+", name):
            path = os.path.join(sys, "class/drm", name)
            nodes[os.path.basename(os.path.realpath(os.path.join(path, "device")))] = path
    folder = os.path.join(sys, "bus/pci/devices")
    for bus in _names(folder):
        device = os.path.realpath(os.path.join(folder, bus))
        if not _read(os.path.join(device, "class")).strip().startswith("0x03"):
            continue
        driver = os.path.basename(os.path.realpath(os.path.join(device, "driver")))
        key = (bus, driver, bus in nodes)
        if key not in known:
            kind = {"amdgpu": AmdCard, "i915": IntelCard, "xe": IntelCard, "nvidia": NvidiaCard}.get(driver, OtherCard)
            more = {"library": library} if kind is NvidiaCard else {}
            known[key] = kind(bus, device, nodes.get(bus), sys=sys, proc=proc, clock=clock, **more)
        out[key] = known[key]
    return dict(sorted(out.items(), key=lambda item: item[1].rank))


class Cards(CardList):
    """Every graphics card on the PCI bus."""

    def __init__(self, sys="/sys", proc="/proc", clock=time.monotonic, library=None):
        super().__init__()
        self.sys, self.proc, self.clock, self.library = sys, proc, clock, library

    def scan(self):
        self.keep(find(self.sys, self.proc, self.clock, self.library, self.cards))

    def step(self, t):
        super().step(self.clock())  # the computer's own count, which a changed time of day doesn't move


def report(cards=None, wait=time.sleep):
    """Lines for --graphics: which cards and drivers there are, and what Vantage makes of them, to send with a report about wrong
    readings. No serial numbers and no names of programs."""
    lines = []
    for card in find().values():
        lines.append(f"{card.name()} (maker {card.vendor:04x}, model {card.product:04x}, place {card.bus}): driver {card.driver or 'none'}"
                     + ("" if awake(card.device) else ", switched off to save power"))
        chip = card.hwmon() if awake(card.device) else None
        if chip:
            lines.append(f"  its sensors: {', '.join(f'{len(found)} {kind}' for kind, found in chip.inputs.items() if found) or 'none'}")
        card.close()
    return lines + shows(cards or Cards(), wait)
