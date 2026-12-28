"""What Windows itself says about a graphics card of any maker, read only and without admin rights: the D3DKMT queries of
gdi32.dll, which Task Manager uses too, and Windows' own GPU counters. (From an earlier monitor, extended.)

Only "enumerate", "query" and "close" calls are made (CALLS); nothing here can change a clock, a fan or a power limit.

A card is known by its place on the PCI bus. The number Windows gives it (the LUID, also in the names of the counters) is a new
one after every driver update, so it is looked up again rather than kept.
"""
import ctypes
import re
import time
from dataclasses import dataclass

NVIDIA, AMD, INTEL = 0x10DE, 0x1002, 0x8086
MAKERS = {NVIDIA: "NVIDIA", AMD: "AMD", INTEL: "Intel"}
VIRTUAL = {0x1414, 0x15AD, 0x80EE, 0x1234, 0x1B36, 0x1AF4, 0x5853, 0x1AB8}  # Microsoft's and virtual machines' pretend cards
CALLS = ("D3DKMTEnumAdapters2", "D3DKMTQueryAdapterInfo", "D3DKMTQueryStatistics", "D3DKMTCloseAdapter")
_SEGMENTS, _ADDRESS, _NAMES, _TYPE, _IDS, _NODE, _PERF, _PERF_CAPS = 3, 6, 8, 15, 31, 61, 62, 63  # KMTQUERYADAPTERINFOTYPE
# the bits of D3DKMT_ADAPTERTYPE
RENDER, SOFTWARE, HYBRID_SEPARATE, HYBRID_BUILTIN, INDIRECT = 0x1, 0x4, 0x10, 0x20, 0x40
_U32, _U64 = ctypes.c_uint32, ctypes.c_uint64


class _Luid(ctypes.Structure):
    _fields_ = [("low", _U32), ("high", ctypes.c_int32)]


class _Adapter(ctypes.Structure):
    _fields_ = [("handle", _U32), ("luid", _Luid), ("sources", _U32), ("precise", ctypes.c_int32)]


class _Adapters(ctypes.Structure):
    _fields_ = [("count", _U32), ("list", ctypes.POINTER(_Adapter))]


class _Query(ctypes.Structure):
    _fields_ = [("handle", _U32), ("kind", _U32), ("data", ctypes.c_void_p), ("size", _U32)]


class _Segments(ctypes.Structure):
    _fields_ = [("own", _U64), ("own_system", _U64), ("shared", _U64)]


class _Address(ctypes.Structure):
    _fields_ = [("bus", _U32), ("device", _U32), ("function", _U32)]


class _Names(ctypes.Structure):
    _fields_ = [(name, ctypes.c_wchar * 260) for name in ("adapter", "bios", "dac", "chip")]


class _Ids(ctypes.Structure):
    _fields_ = [("index", _U32)] + [(name, _U32) for name in ("vendor", "device", "subvendor", "subsystem", "revision", "bus")]


class _Node(ctypes.Structure):
    _fields_ = [("node", _U32), ("index", _U32), ("hertz", _U64), ("most", _U64), ("most_oc", _U64), ("mv", _U32),
                ("mv_most", _U32), ("mv_most_oc", _U32), ("latency", _U64)]


class _Perf(ctypes.Structure):
    _fields_ = [("index", _U32), ("memory_hertz", _U64), ("memory_most", _U64), ("memory_most_oc", _U64), ("bandwidth", _U64),
                ("pcie", _U64), ("rpm", _U32), ("power", _U32), ("temperature", _U32), ("state", ctypes.c_ubyte)]


class _PerfCaps(ctypes.Structure):
    _fields_ = [("index", _U32), ("bandwidth", _U64), ("pcie", _U64), ("rpm", _U32), ("temperature_most", _U32),
                ("temperature_slow", _U32)]


class _Statistics(ctypes.Structure):
    """D3DKMT_QUERYSTATISTICS; of its large result only the first numbers are needed."""
    _fields_ = [("kind", _U32), ("luid", _Luid), ("process", ctypes.c_void_p), ("result", _U64 * 97), ("which", _U32),
                ("rest", _U32)]


@dataclass
class Found:
    """A graphics chip Windows knows."""
    place: tuple  # (bus, device, function) on the PCI bus
    vendor: int
    name: str
    luid: tuple = (0, 0)  # (high, low)
    memory: int = 0  # bytes of its own
    shared: int = 0  # bytes of the computer's RAM it may use
    flags: int = RENDER

    @property
    def maker(self):
        return MAKERS.get(self.vendor, "")

    @property
    def id(self):
        """Its address, written as Linux and NVIDIA write it."""
        return "0000:{:02x}:{:02x}.{:x}".format(*self.place)

    @property
    def counter(self):
        """How the names of Windows' counters for it begin."""
        return counter_name(self.luid)

    @property
    def usable(self):
        """False: only Microsoft's stand-in driver runs it, which draws a picture and tells nothing."""
        return bool(self.flags & RENDER) and not re.match(r"Microsoft Basic", self.name)


def counter_name(luid):
    return "luid_0x{:08x}_0x{:08x}_".format(luid[0] & 0xFFFFFFFF, luid[1])


def _gdi():
    return ctypes.WinDLL("gdi32")


def _query(gdi, handle, kind, data):
    """`data`, filled in; None if the card or this Windows doesn't answer that."""
    ask = _Query(handle, kind, ctypes.cast(ctypes.pointer(data), ctypes.c_void_p), ctypes.sizeof(data))
    return data if gdi.D3DKMTQueryAdapterInfo(ctypes.byref(ask)) == 0 else None


def _opened(gdi):
    """[(handle, LUID)] of every adapter; each handle must be closed."""
    ask = _Adapters(0, None)
    if gdi.D3DKMTEnumAdapters2(ctypes.byref(ask)) or not ask.count:
        return []
    found = (_Adapter * ask.count)()
    ask.list = found
    if gdi.D3DKMTEnumAdapters2(ctypes.byref(ask)):
        return []
    return [(a.handle, (a.luid.high, a.luid.low)) for a in found[:ask.count]]


def _close(gdi, handle):
    gdi.D3DKMTCloseAdapter(ctypes.byref(_U32(handle)))


def _card(gdi, handle, luid):
    kind = _query(gdi, handle, _TYPE, _U32())
    if kind is None or kind.value & (SOFTWARE | INDIRECT):
        return None
    place, ids = _query(gdi, handle, _ADDRESS, _Address()), _query(gdi, handle, _IDS, _Ids())
    if not place or not ids or ids.vendor in VIRTUAL:
        return None
    names, sizes = _query(gdi, handle, _NAMES, _Names()), _query(gdi, handle, _SEGMENTS, _Segments())
    return Found((place.bus, place.device, place.function), ids.vendor, names.adapter.strip() if names else "", luid,
                 sizes.own if sizes else 0, sizes.shared if sizes else 0, kind.value)


def cards(gdi=None):
    """[Found] of the graphics chips Windows runs, each once; None when it won't say (an older Windows)."""
    try:
        gdi, out = gdi or _gdi(), {}
        for handle, luid in _opened(gdi):
            try:
                card = _card(gdi, handle, luid)
            finally:
                _close(gdi, handle)
            if card:
                out.setdefault((card.place, card.vendor), card)
        return list(out.values())
    except (OSError, AttributeError):
        return None


class _DisplayDevice(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("name", ctypes.c_wchar * 32), ("text", ctypes.c_wchar * 128),
                ("flags", ctypes.c_ulong), ("id", ctypes.c_wchar * 128), ("key", ctypes.c_wchar * 128)]


def listed():
    """[(vendor number, name)] of the PCI cards Windows' display list has, each once: also those without their own driver."""
    found, i, device = [], 0, _DisplayDevice()
    device.cb = ctypes.sizeof(device)
    try:
        while i < 100 and ctypes.windll.user32.EnumDisplayDevicesW(None, i, ctypes.byref(device), 0):
            i += 1
            vendor = re.match(r"PCI\\VEN_([0-9A-F]{4})&DEV_([0-9A-F]{4})", device.id, re.I)
            if vendor and (vendor[1], vendor[2], device.text) not in found:
                found.append((vendor[1], vendor[2], device.text))
    except (OSError, AttributeError):
        pass
    return [(int(vendor, 16), text.strip()) for vendor, _, text in found]


class Readings:
    """The live readings of one card. Any of them can be None: not every driver gives them all."""

    def __init__(self, place, gdi=None, clock=time.perf_counter):
        self.gdi, self.clock = gdi or _gdi(), clock
        self.handle, self.card = None, None
        for handle, luid in _opened(self.gdi):
            card = None if self.card else _card(self.gdi, handle, luid)
            if card and card.place == place:
                self.handle, self.card = handle, card
            else:
                _close(self.gdi, handle)
        self.nodes = self._nodes() if self.card else 0
        caps = self._ask(_PERF_CAPS, _PerfCaps())
        self.top_rpm = caps.rpm if caps else 0
        slow = round(caps.temperature_slow / 10) if caps else 0
        self.slow_temp = slow if 60 <= slow <= 125 else None  # some drivers put nothing sensible there
        self._busy = None  # the last _spent()

    def _ask(self, kind, data):
        return _query(self.gdi, self.handle, kind, data) if self.handle else None

    def _statistics(self, kind, which=0):
        high, low = self.card.luid
        ask = _Statistics(kind=kind, luid=_Luid(low, high), which=which)
        return ask.result if self.gdi.D3DKMTQueryStatistics(ctypes.byref(ask)) == 0 else None

    def _nodes(self):
        found = self._statistics(0)  # the adapter: (segments, engines), four bytes each
        return min(found[0] >> 32, 64) if found else 0

    def load(self):
        """% of the time its busiest engine worked since the last call, as Task Manager shows it; None the first time."""
        before, self._busy = self._busy, self._spent()
        if not before or not self._busy or self._busy[0] <= before[0]:
            return None
        most = max(b - a for a, b in zip(before[1], self._busy[1]))
        return max(0, min(100, round(most * 100 / (self._busy[0] - before[0]))))

    def _spent(self):
        """(now, the seconds each engine has worked since it started), or None: never a 0 that isn't one."""
        found = [self._statistics(5, node) for node in range(self.nodes)] if self.handle else []
        return (self.clock(), [f[0] / 1e7 for f in found]) if found and None not in found else None

    def read(self):
        """{"temp" °C, "rpm", "fan" %, "gfx", "max_gfx", "mem", "max_mem" MHz}, only what the driver fills in: a 0 there means
        nothing, except for a fan it has a top speed for: that one stands still."""
        perf, node = self._ask(_PERF, _Perf()), self._ask(_NODE, _Node())

        def mhz(hertz):
            return round(hertz / 1e6) if 0 < hertz < 3e10 else None

        turning = perf is not None and bool(perf.rpm or self.top_rpm) and perf.rpm < 20000
        temp = round(perf.temperature / 10) if perf else 0
        found = {"temp": temp if 0 < temp < 150 else None,
                 "rpm": perf.rpm if turning else None,
                 "fan": min(100, round(100 * perf.rpm / self.top_rpm)) if turning and self.top_rpm else None,
                 "gfx": mhz(node.hertz) if node else None, "max_gfx": mhz(node.most) if node else None,
                 "mem": mhz(perf.memory_hertz) if perf else None, "max_mem": mhz(perf.memory_most) if perf else None}
        return {k: v for k, v in found.items() if v is not None}

    def close(self):
        if self.handle:
            _close(self.gdi, self.handle)
            self.handle = None


# ---- Windows' counters (as Task Manager)
_LUID = re.compile(r"luid_0x[0-9a-f]+_0x[0-9a-f]+_", re.I)


def by_card(values):
    """{"luid_0x..._0x..._": the sum} from {counter instance: value}."""
    out = {}
    for name, value in values.items():
        m = _LUID.search(name)
        if m:
            out[m.group().lower()] = out.get(m.group().lower(), 0) + value
    return out


class Memory:
    """The memory in use of every card."""

    def __init__(self):
        self.query, self.handles = None, {}

    def rebuild(self):
        """After a card came or went: wildcard counters only see the cards there when added."""
        import win32pdh
        self.close()
        self.query = win32pdh.OpenQuery()
        for key, name in (("own", "Dedicated Usage"), ("shared", "Shared Usage")):
            self.handles[key] = win32pdh.AddEnglishCounter(self.query, rf"\GPU Adapter Memory(*)\{name}")

    def read(self):
        """({card's counter name: bytes of its own in use}, {...: bytes of the computer's RAM}); empty where not told."""
        import win32pdh
        try:
            if self.query is None:
                self.rebuild()
            win32pdh.CollectQueryData(self.query)
            return tuple(by_card(win32pdh.GetFormattedCounterArray(self.handles[k], win32pdh.PDH_FMT_LARGE)) for k in ("own", "shared"))
        except Exception:  # no such counter in this Windows
            self.close()
            return {}, {}

    def close(self):
        if self.query is not None:
            import win32pdh
            try:
                win32pdh.CloseQuery(self.query)
            except Exception:
                pass
        self.query, self.handles = None, {}


class Playing:
    """Which card a program draws with, from how busy it keeps each one. The program itself is not touched or opened."""

    def __init__(self):
        self.query = self.counter = self.pid = None

    def values(self, pid):
        """{counter instance: %} of this program's engines since the last call; {} the first time."""
        import win32pdh
        try:
            fresh = pid != self.pid
            if fresh:
                self.close()
                self.query = win32pdh.OpenQuery()
                self.counter = win32pdh.AddEnglishCounter(self.query, rf"\GPU Engine(pid_{int(pid)}_*)\Utilization Percentage")
                self.pid = pid
            win32pdh.CollectQueryData(self.query)
            return {} if fresh else win32pdh.GetFormattedCounterArray(self.counter, win32pdh.PDH_FMT_DOUBLE)
        except Exception:  # it draws nothing yet, or ended
            self.close()
            return {}

    def card(self, pid):
        """The counter name of the card it keeps busiest, or None if that can't be told now."""
        found = {}
        for name, value in self.values(pid).items():
            if re.match(rf"pid_{int(pid)}_", name) and "engtype_copy" not in name.lower():
                found[name] = value
        busy = by_card(found)
        best = max(busy, key=busy.get, default=None)
        return best if best and busy[best] >= 1 else None

    def close(self):
        if self.query is not None:
            import win32pdh
            try:
                win32pdh.CloseQuery(self.query)
            except Exception:
                pass
        self.query = self.counter = self.pid = None
