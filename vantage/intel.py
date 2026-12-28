"""Intel graphics, built in and Arc, read only and without admin rights: Intel's control library (ControlLib.dll, installed with
Intel's driver) through ctypes. Nothing else needs to be installed.

The library also has calls that overclock a card and set its fans and power limits. Only the ones in Igcl.CALLS are ever made, and
none of those can. The structures and units are those of Intel's igcl_api.h (github.com/intel/drivers.gpu.control-library).
Older built-in graphics have a driver without this library: Windows' own readings (wingpu.py) are what is left there.
Not yet tried on a real Intel computer: tests\\test_step19.py uses a stand-in library.
"""
import ctypes
import os

from .amd import DriverError, sound

DLL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "ControlLib.dll")
HEADER = 1 << 16 | 1  # the header's version these structures are from: 1.1
USE_LEVEL_ZERO = 0x1  # needed for telemetry
MHZ, WATTS, CELSIUS, JOULES, SECONDS, RPM, PERCENT, MILLIVOLTS, VOLTS = 0, 4, 5, 6, 7, 9, 11, 13, 3  # ctl_units_t
KINDS = ("b", "B", "h", "H", "i", "I", "q", "Q", "f", "d")  # ctl_data_type_t, as struct / ctypes letters
INTEGRATED = 0x1
_U8, _U16, _U32, _U64 = ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint32, ctypes.c_uint64


class _Id(ctypes.Structure):
    _fields_ = [("a", _U32), ("b", _U16), ("c", _U16), ("d", _U8 * 8)]


class _Init(ctypes.Structure):
    _fields_ = [("size", _U32), ("version", _U8), ("app", _U32), ("flags", _U32), ("supported", _U32), ("uid", _Id)]


class _Properties(ctypes.Structure):
    _fields_ = [("size", _U32), ("version", _U8), ("luid", ctypes.c_void_p), ("luid_size", _U32), ("kind", _U32), ("functions", _U32),
                ("driver", _U64), ("firmware", _U64 * 3), ("vendor", _U32), ("device_id", _U32), ("revision", _U32), ("eus", _U32),
                ("sub_slices", _U32), ("slices", _U32), ("name", ctypes.c_char * 100), ("flags", _U32), ("frequency", _U32),
                ("subsystem", _U16), ("subvendor", _U16), ("bus", _U8), ("device", _U8), ("function", _U8), ("xe_cores", _U32),
                ("reserved", ctypes.c_char * 108)]


class _Item(ctypes.Structure):
    _fields_ = [("supported", _U8), ("units", _U32), ("type", _U32), ("value", _U64)]


class _Supply(ctypes.Structure):
    _fields_ = [("supported", _U8), ("kind", _U32), ("energy", _Item), ("voltage", _Item)]


class _Telemetry(ctypes.Structure):
    _fields_ = [("size", _U32), ("version", _U8),
                *((name, _Item) for name in ("time", "gpu_energy", "gpu_volt", "gpu_clock", "gpu_temp", "all_busy", "render_busy", "media_busy")),
                ("gpu_limited", _U8 * 5),
                *((name, _Item) for name in ("mem_energy", "mem_volt", "mem_clock", "mem_rate", "mem_read", "mem_write", "mem_temp")),
                ("mem_limited", _U8 * 5), ("card_energy", _Item), ("supplies", _Supply * 5), ("fans", _Item * 5),
                *((name, _Item) for name in ("vr_temp", "mem_vr_temp", "sa_vr_temp", "effective_clock", "over_volt", "power_share", "temp_share",
                                             "read_rate", "write_rate"))]


def number(item, *units):
    """The item's value if the driver gives it in one of these units, else None."""
    if not item.supported or item.units not in units or item.type >= len(KINDS):
        return None
    raw = _U64(item.value)
    value = {"b": ctypes.c_int8, "B": _U8, "h": ctypes.c_int16, "H": _U16, "i": ctypes.c_int32, "I": _U32, "q": ctypes.c_int64,
             "Q": _U64, "f": ctypes.c_float, "d": ctypes.c_double}[KINDS[item.type]].from_buffer(raw).value
    return value if value == value and abs(value) != float("inf") else None


class Igcl:
    """Intel's library for one card, the one at `place` on the PCI bus. Everything it can't tell is left out."""
    maker = "Intel"

    CALLS = frozenset(("ctlInit", "ctlEnumerateDevices", "ctlGetDeviceProperties", "ctlPowerTelemetryGet", "ctlClose"))

    def __init__(self, place, path=DLL, library=None):
        self.api, self.device, self.before = ctypes.c_void_p(), None, None
        try:
            self.lib = library or ctypes.CDLL(path)  # the full path, never a stray ControlLib.dll
        except OSError:
            raise DriverError("Intel's driver here has no control library (ControlLib.dll).") from None
        init = _Init(size=ctypes.sizeof(_Init), app=HEADER, flags=USE_LEVEL_ZERO)
        if not self._call("ctlInit", ctypes.byref(init), ctypes.byref(self.api)):
            raise DriverError("Intel's control library didn't start.")
        self.integrated, self.version = None, None
        for device in self._devices():
            found = _Properties(size=ctypes.sizeof(_Properties), version=2)
            luid = (_U32 * 2)()
            found.luid, found.luid_size = ctypes.cast(luid, ctypes.c_void_p), ctypes.sizeof(luid)
            if self._call("ctlGetDeviceProperties", device, ctypes.byref(found)) and (found.bus, found.device, found.function) == tuple(place):
                self.device, self.integrated = device, bool(found.flags & INTEGRATED)
                parts = [found.driver >> shift & 0xFFFF for shift in (48, 32, 16, 0)]
                self.version = ".".join(map(str, parts)) if 20 <= parts[0] < 100 else None  # as Windows writes a driver's version
        if self.device is None:
            self.close()
            raise DriverError("Intel's control library doesn't know this card.")

    def _call(self, function, *args):
        if function not in self.CALLS:
            raise ValueError(function)
        try:
            return getattr(self.lib, function)(*args) in (0, 1)  # 1: also open in another program
        except (AttributeError, OSError):  # not in this driver's library, or it crashed
            return False

    def _devices(self):
        count = _U32()
        if not self._call("ctlEnumerateDevices", self.api, ctypes.byref(count), None) or not 0 < count.value < 100:
            return []
        rows = (ctypes.c_void_p * count.value)()
        if not self._call("ctlEnumerateDevices", self.api, ctypes.byref(count), rows):
            return []
        return [ctypes.c_void_p(row) for row in rows[:count.value] if row]

    def telemetry(self):
        for version in (1, 0):  # an older driver knows only the first version
            found = _Telemetry(size=ctypes.sizeof(_Telemetry), version=version)
            if self._call("ctlPowerTelemetryGet", self.device, ctypes.byref(found)):
                return found
        return None

    def read(self):
        """{"temp", "power", "gfx", "mem", "fan", "rpm", "util", "memtemp", "volt", "video"}, only what the card gives. Power and
        load come from counters, so from the second time on."""
        x = self.telemetry()
        if x is None:
            self.before = None
            return {}
        now = {"time": number(x.time, SECONDS), "card": number(x.card_energy, JOULES), "chip": number(x.gpu_energy, JOULES),
               "render": number(x.render_busy, SECONDS), "all": number(x.all_busy, SECONDS), "media": number(x.media_busy, SECONDS)}
        before, self.before = self.before or {}, now

        def rate(key):
            if None in (now["time"], before.get("time"), now[key], before.get(key)):
                return None
            seconds = now["time"] - before["time"]
            return (now[key] - before[key]) / seconds if seconds > 0.05 and now[key] >= before[key] else None

        def share(key):
            v = rate(key)
            return None if v is None or v > 1.5 else min(100.0, v * 100)

        temp = number(x.gpu_temp, CELSIUS)
        memtemp = number(x.mem_temp, CELSIUS)
        chosen = "card" if now["card"] else "chip"  # the whole card where it is measured, else the chip
        volt, millivolts = number(x.gpu_volt, VOLTS), number(x.gpu_volt, MILLIVOLTS)
        volt = millivolts / 1000 if volt is None and millivolts is not None else volt
        rpms = [v for v in (number(f, RPM) for f in x.fans) if v is not None and 0 <= v < 20000]
        shares = [v for v in (number(f, PERCENT) for f in x.fans) if v is not None and 0 <= v <= 100]
        busy = share("render")
        out = sound({"temp": temp or None, "memtemp": memtemp or None, "power": rate(chosen), "gfx": number(x.gpu_clock, MHZ),
                     "mem": number(x.mem_clock, MHZ) or None, "util": share("all") if busy is None else busy, "volt": volt or None,
                     "video": share("media"), "rpm": rpms[0] if rpms else None, "fan": shares[0] if shares else None})
        if len(rpms) > 1:
            out["rpms"] = rpms
        return out

    def close(self):
        if self.api:
            self._call("ctlClose", self.api)
            self.api = ctypes.c_void_p()
