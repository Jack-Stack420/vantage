"""AMD graphics cards, read only and without admin rights: ADL (atiadlxx.dll, installed with AMD's driver) through ctypes.
Nothing else needs to be installed. (From an earlier monitor.)

ADL has calls that set clocks, power limits and fans. Only the ones in Adl.CALLS are ever made, and none of those can.
How a card is asked depends on its age: PMLog (from Radeon RX 5000 on, and today's processors), Overdrive N (RX 400 to Vega),
Overdrive 5 (older ones). Not yet tried on a real AMD card: tests\\test_step19.py uses a stand-in library.
"""
import ctypes
import os

DLL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "atiadlxx.dll")
# places in PMLog's list of sensors (ADL_PMLOG_SENSORS in adl_defines.h)
GFX_CLOCK, MEM_CLOCK, EDGE, MEM_TEMP, FAN_RPM, FAN_SHARE, BUSY = 1, 2, 8, 9, 14, 15, 19
VOLTAGE, CHIP_POWER, HOTSPOT, GFX_TEMP, GFX_POWER, BOARD_POWER = 21, 23, 27, 28, 30, 73
SENSORS = 256
INTEGRATED, SEPARATE = 0x2 | 0x20, 0x1  # ADL_ASIC_INTEGRATED and _FUSION; ADL_ASIC_DISCRETE


class DriverError(Exception):
    """The driver's library can't be used."""


def _ints(*names):
    return [(name, ctypes.c_int) for name in names]


class _AdapterInfo(ctypes.Structure):
    _fields_ = [*_ints("size", "index"), ("udid", ctypes.c_char * 256), *_ints("bus", "device", "function", "vendor"),
                ("name", ctypes.c_char * 256), ("display", ctypes.c_char * 256), *_ints("present", "exists"),
                ("path", ctypes.c_char * 256), ("path_ext", ctypes.c_char * 256), ("pnp", ctypes.c_char * 256), *_ints("os_index")]


class _Sensor(ctypes.Structure):
    _fields_ = _ints("supported", "value")


class _PmLog(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int), ("sensors", _Sensor * SENSORS)]


class _StatusN(ctypes.Structure):  # clocks in 10 kHz
    _fields_ = _ints("core", "memory", "dcef", "gfx", "uvd", "vce", "busy", "core_level", "memory_level", "dcef_level", "gfx_level",
                     "uvd_level", "vce_level", "bus_speed", "bus_lanes", "bus_lanes_most", "vddc", "vddci")


class _Activity5(ctypes.Structure):  # clocks in 10 kHz
    _fields_ = _ints("size", "core", "memory", "vddc", "busy", "level", "bus_speed", "bus_lanes", "bus_lanes_most", "reserved")


class _Temperature5(ctypes.Structure):  # thousandths of a degree
    _fields_ = _ints("size", "value")


class _Fan5(ctypes.Structure):
    _fields_ = _ints("size", "kind", "value", "flags")


class _Versions(ctypes.Structure):
    _fields_ = [(name, ctypes.c_char * 256) for name in ("driver", "catalyst", "adrenalin", "link")]


@ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_int)
def _room(size):  # ADL asks for memory through this
    malloc = ctypes.cdll.msvcrt.malloc
    malloc.restype, malloc.argtypes = ctypes.c_void_p, [ctypes.c_size_t]
    return malloc(size)


def _degrees(value):
    """A card without a sensor may say 0, or thousands of degrees."""
    return round(value) if 0 < value < 150 else None


def sound(found):
    """`found` without what is missing or can't be."""
    most = {"power": 2000, "gfx": 10000, "mem": 30000, "fan": 100, "rpm": 20000, "util": 100, "temp": 150, "hotspot": 150,
            "memtemp": 150, "volt": 3}
    return {k: v for k, v in found.items() if v is not None and 0 <= v <= most.get(k, 1000)}


class Adl:
    """AMD's library for one card, the one at `place` on the PCI bus. Everything it can't tell is left out."""
    maker = "AMD"

    CALLS = frozenset(("ADL2_Adapter_NumberOfAdapters_Get", "ADL2_Adapter_AdapterInfo_Get", "ADL2_Adapter_ASICFamilyType_Get",
                       "ADL2_Graphics_VersionsX2_Get", "ADL2_New_QueryPMLogData_Get", "ADL2_OverdriveN_PerformanceStatus_Get",
                       "ADL2_OverdriveN_Temperature_Get", "ADL2_Overdrive6_CurrentPower_Get", "ADL2_Overdrive5_CurrentActivity_Get",
                       "ADL2_Overdrive5_Temperature_Get", "ADL2_Overdrive5_FanSpeed_Get"))

    def __init__(self, place, path=DLL, library=None):
        self.context = ctypes.c_void_p()
        try:
            self.lib = library or ctypes.WinDLL(path)  # the full path, never a stray atiadlxx.dll
            code = self.lib.ADL2_Main_Control_Create(_room, 1, ctypes.byref(self.context))
        except (AttributeError, OSError):  # not installed, too old, or it crashed
            raise DriverError("AMD's driver library (atiadlxx.dll) is missing or too old.") from None
        if code not in (0, 1):
            raise DriverError(f"AMD's driver library didn't start (error {code}).")
        self.index = self.find(place)
        if self.index is None:
            self.close()
            raise DriverError("AMD's driver library doesn't know this card.")
        self.integrated, self.version = self._integrated(), self._version()

    def _call(self, function, *args):
        """True if the call succeeded (1: with a warning)."""
        if function not in self.CALLS:
            raise ValueError(function)
        try:
            return getattr(self.lib, function)(self.context, *args) in (0, 1)
        except (AttributeError, OSError):  # not in this driver's library, or it crashed
            return False

    def find(self, place):
        """The number ADL gives the card at this place on the PCI bus, or None."""
        count = ctypes.c_int()
        if not self._call("ADL2_Adapter_NumberOfAdapters_Get", ctypes.byref(count)) or not 0 < count.value < 1000:
            return None
        rows = (_AdapterInfo * count.value)()
        for row in rows:
            row.size, row.index, row.bus = ctypes.sizeof(_AdapterInfo), -1, -1
        if not self._call("ADL2_Adapter_AdapterInfo_Get", rows, ctypes.sizeof(rows)):
            return None
        return next((r.index for r in rows if (r.bus, r.device, r.function) == tuple(place) and r.index >= 0), None)

    def _integrated(self):
        """True: part of the processor, False: a card of its own, None: it doesn't say."""
        kinds, known = ctypes.c_int(), ctypes.c_int()
        if not self._call("ADL2_Adapter_ASICFamilyType_Get", self.index, ctypes.byref(kinds), ctypes.byref(known)):
            return None
        kind = kinds.value & known.value
        return True if kind & INTEGRATED else False if kind & SEPARATE else None

    def _version(self):
        """AMD's name for the driver, or None."""
        found = _Versions()
        if not self._call("ADL2_Graphics_VersionsX2_Get", ctypes.byref(found)):
            return None
        return (found.adrenalin or found.catalyst or found.driver).decode("ascii", "replace").strip() or None

    def sensors(self):
        """{place in PMLog's list: value} of the sensors this card has."""
        log = _PmLog(ctypes.sizeof(_PmLog))
        if not self._call("ADL2_New_QueryPMLogData_Get", self.index, ctypes.byref(log)):
            return {}
        return {i: s.value for i, s in enumerate(log.sensors) if s.supported}

    def read(self):
        """{"temp", "power", "gfx", "mem", "fan", "rpm", "util", "hotspot", "memtemp", "volt"}, only what the card gives."""
        log = self.sensors()
        found = self._new(log)
        if "temp" not in found and "gfx" not in found:  # an older card
            found = self._old() | found
        return found

    def _new(self, log):
        temps = [t for t in (_degrees(log.get(k, 0)) for k in (EDGE, GFX_TEMP, HOTSPOT)) if t]
        # In a processor the "chip" is the whole processor, so only the graphics part's own number counts there. A card of its
        # own: the whole card where it is measured (RX 7000 on), else the chip.
        power = log.get(GFX_POWER) if self.integrated else log.get(BOARD_POWER) or log.get(CHIP_POWER)
        volt = log.get(VOLTAGE)
        return sound({"temp": temps[0] if temps else None, "power": power or None,
                      "gfx": log.get(GFX_CLOCK), "mem": log.get(MEM_CLOCK), "fan": log.get(FAN_SHARE), "rpm": log.get(FAN_RPM),
                      "util": log.get(BUSY), "hotspot": _degrees(log.get(HOTSPOT, 0)), "memtemp": _degrees(log.get(MEM_TEMP, 0)),
                      "volt": volt / 1000 if volt else None})

    def _old(self):
        found, index = {}, self.index
        five, heat = _Activity5(ctypes.sizeof(_Activity5)), _Temperature5(ctypes.sizeof(_Temperature5))
        if self._call("ADL2_Overdrive5_CurrentActivity_Get", index, ctypes.byref(five)):
            found |= {"gfx": round(five.core / 100) or None, "mem": round(five.memory / 100) or None, "util": five.busy}
        if self._call("ADL2_Overdrive5_Temperature_Get", index, 0, ctypes.byref(heat)):
            found["temp"] = _degrees(heat.value / 1000)
        for name, kind in (("fan", 1), ("rpm", 2)):
            fan = _Fan5(ctypes.sizeof(_Fan5), kind)
            if self._call("ADL2_Overdrive5_FanSpeed_Get", index, 0, ctypes.byref(fan)):
                found[name] = fan.value
        power = ctypes.c_int()
        if not self.integrated and self._call("ADL2_Overdrive6_CurrentPower_Get", index, 0, ctypes.byref(power)):
            found["power"] = power.value / 256 or None  # in 256ths of a watt
        now, edge = _StatusN(), ctypes.c_int()
        if self._call("ADL2_OverdriveN_PerformanceStatus_Get", index, ctypes.byref(now)):
            newer = {"gfx": round(now.core / 100), "mem": round(now.memory / 100), "util": now.busy}
            found |= {k: v for k, v in newer.items() if v or k == "util"}
        if self._call("ADL2_OverdriveN_Temperature_Get", index, 1, ctypes.byref(edge)) and _degrees(edge.value / 1000):
            found["temp"] = _degrees(edge.value / 1000)
        return sound(found)

    def close(self):
        try:
            self.lib.ADL2_Main_Control_Destroy(self.context)
        except (AttributeError, OSError):
            pass
