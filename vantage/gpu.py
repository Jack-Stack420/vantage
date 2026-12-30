"""The GPU, read only: NVML (nvml.dll, installed with the NVIDIA driver) through ctypes.
(From an earlier monitor's GPU module, trimmed: no CSV or alerts here.)

Only nvmlInit_v2 / nvmlShutdown, nvmlSystemGetDriverVersion and nvmlDevice*Get* calls are made. Nothing
here may ever call an nvmlDeviceSet* function or anything else that changes clocks, power limits or fans:
tests\\test_step2.py checks every NVML name in this file. (The power caps of step 11 are a separate,
elevated script run only on a button press.)
"""
import ctypes
import os

from . import LINUX

DLL = "libnvidia-ml.so.1" if LINUX else os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvml.dll")
# the bits of nvmlDeviceGetCurrentClocksThrottleReasons
REASONS = [(0x1, "idle"), (0x2, "application clock setting"), (0x4, "power limit"),
           (0x8, "hardware slowdown"), (0x10, "sync boost"), (0x20, "software thermal slowdown"),
           (0x40, "hardware thermal slowdown"), (0x80, "power brake slowdown"),
           (0x100, "display clock setting")]
# the reasons that mean trouble; the others are GPU Boost stepping the clocks as it normally does
HARDWARE = 0x8 | 0x40 | 0x80


def reason_names(bits):
    if bits is None:
        return []
    return [name for bit, name in REASONS if bits & bit]


class NvmlError(Exception):
    """NVML can't be used at all (no nvml.dll, no driver, no GPU)."""


class _Utilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _Memory(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _FanSpeedInfo(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint), ("fan", ctypes.c_uint), ("speed", ctypes.c_uint)]


FAN_INFO_V1 = ctypes.sizeof(_FanSpeedInfo) | (1 << 24)  # NVML_STRUCT_VERSION(FanSpeedInfo, 1)


class Nvml:
    """Reads the first GPU, or the one at PCI address `bus` (a computer with more than one NVIDIA card). `library` is for tests
    (a fake with the same function names)."""

    def __init__(self, path=DLL, library=None, bus=None):
        try:
            self.lib = library or (ctypes.CDLL if LINUX else ctypes.WinDLL)(path)  # Windows: the full path, never a stray nvml.dll
        except OSError:
            if LINUX:
                raise NvmlError(f"The NVIDIA driver's library ({path}) isn't installed.") from None
            raise NvmlError(f"nvml.dll was not found ({path}). It comes with the NVIDIA driver.") from None
        self.device = ctypes.c_void_p()
        self._start("nvmlInit_v2")
        try:
            if bus is None:
                self._start("nvmlDeviceGetHandleByIndex_v2", 0, ctypes.byref(self.device))
            else:
                self._start("nvmlDeviceGetHandleByPciBusId_v2", bus.encode("ascii"), ctypes.byref(self.device))
        except NvmlError:
            self.close()
            raise
        name = ctypes.create_string_buffer(96)
        self.name = name.value.decode("utf-8", "replace") if self._call(
            "nvmlDeviceGetName", name, len(name)) else None
        self.slow_temp = self._number("nvmlDeviceGetTemperatureThreshold", 1)  # 1 = slowdown

    def _start(self, function, *args):
        try:
            code = getattr(self.lib, function)(*args)
        except (AttributeError, OSError) as e:
            raise NvmlError(f"NVML call {function} failed ({type(e).__name__}).") from None
        if code != 0:
            raise NvmlError(f"NVML call {function} failed (error {code}).")

    def _call(self, function, *args):
        """True if the device call succeeded."""
        try:
            return getattr(self.lib, function)(self.device, *args) == 0
        except (AttributeError, OSError):  # not in this driver's nvml.dll, or it crashed
            return False

    def _number(self, function, *args, kind=ctypes.c_uint):
        value = kind()
        return value.value if self._call(function, *args, ctypes.byref(value)) else None

    def read(self):
        """One sample; a value NVML wouldn't give is None. Power in W, clocks in MHz, memory in bytes."""
        util = _Utilization()
        memory = _Memory()
        power = self._number("nvmlDeviceGetPowerUsage")  # milliwatts
        limit = self._number("nvmlDeviceGetEnforcedPowerLimit")
        has_memory = self._call("nvmlDeviceGetMemoryInfo", ctypes.byref(memory))
        return {"temp": self._number("nvmlDeviceGetTemperature", 0),
                "power": None if power is None else power / 1000,
                "limit": None if limit is None else limit / 1000,
                "gfx": self._number("nvmlDeviceGetClockInfo", 0),
                "mem": self._number("nvmlDeviceGetClockInfo", 2),
                "fan": self._number("nvmlDeviceGetFanSpeed"),
                "util": util.gpu if self._call("nvmlDeviceGetUtilizationRates", ctypes.byref(util)) else None,
                "vram_used": memory.used if has_memory else None,
                "reasons": self._number("nvmlDeviceGetCurrentClocksThrottleReasons", kind=ctypes.c_ulonglong)}

    def details(self):
        """What doesn't change, read once: {"name", "vram" (bytes), "driver", "max_gfx", "max_mem" (MHz),
        "default_limit", "min_limit", "max_limit" (W), "slow_temp" (°C), "pcie_max": (generation, lanes),
        "fans": how many}. A value the card won't give is None."""
        memory = _Memory()
        driver = ctypes.create_string_buffer(96)
        try:
            ok = self.lib.nvmlSystemGetDriverVersion(driver, len(driver)) == 0
        except (AttributeError, OSError):
            ok = False
        limit = self._number("nvmlDeviceGetPowerManagementDefaultLimit")
        low, high = ctypes.c_uint(), ctypes.c_uint()
        has_range = self._call("nvmlDeviceGetPowerManagementLimitConstraints", ctypes.byref(low), ctypes.byref(high))
        gen, width = self._number("nvmlDeviceGetMaxPcieLinkGeneration"), self._number("nvmlDeviceGetMaxPcieLinkWidth")
        return {"name": self.name,
                "vram": memory.total if self._call("nvmlDeviceGetMemoryInfo", ctypes.byref(memory)) else None,
                "driver": driver.value.decode("ascii", "replace") if ok else None,
                "max_gfx": self._number("nvmlDeviceGetMaxClockInfo", 0),
                "max_mem": self._number("nvmlDeviceGetMaxClockInfo", 2),
                "default_limit": None if limit is None else limit / 1000,
                "min_limit": low.value / 1000 if has_range else None,
                "max_limit": high.value / 1000 if has_range else None,
                "slow_temp": self.slow_temp,
                "pcie_max": (gen, width) if gen and width else None,
                "fans": self._number("nvmlDeviceGetNumFans")}

    def index(self):
        """The driver's number for this card (the power caps are for number 0), or None."""
        return self._number("nvmlDeviceGetIndex")

    def link(self):
        """(generation, lanes) of the PCIe link now (it drops to a slower one when idle), or None."""
        gen, width = self._number("nvmlDeviceGetCurrPcieLinkGeneration"), self._number("nvmlDeviceGetCurrPcieLinkWidth")
        return (gen, width) if gen and width else None

    def fans(self, count):
        """[(%, RPM)] for each fan; a value the card won't give is None."""
        out = []
        for fan in range(count or 0):
            info = _FanSpeedInfo(version=FAN_INFO_V1, fan=fan)
            rpm = info.speed if self._call("nvmlDeviceGetFanSpeedRPM", ctypes.byref(info)) else None
            out.append((self._number("nvmlDeviceGetFanSpeed_v2", fan), rpm))
        return out

    def close(self):
        try:
            self.lib.nvmlShutdown()
        except (AttributeError, OSError):
            pass
