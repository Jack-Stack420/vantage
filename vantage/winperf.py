"""What Windows says about the hardware, read only and without admin: PDH counters, psutil and one
kernel32 / psapi call each. Nothing is installed and nothing is changed. (From an earlier monitor,
trimmed: no WMI. Of other programs only their name and memory: top_memory().)

No IP addresses, command lines or window titles are read. A drive's serial number is used only to tell drives apart (as a hash:
drives.py); it is never shown, written or sent.
All sizes are bytes, all rates bytes per second.
"""
import ctypes
import re
import struct
import winreg
from ctypes import wintypes

import psutil
import win32pdh

PDH_DOUBLE_NOCAP = win32pdh.PDH_FMT_DOUBLE | 0x8000  # "% Processor Performance" goes above 100
SINGLE = {  # name -> counter
    "perf": r"\Processor Information(_Total)\% Processor Performance",
    "base": r"\Processor Information(_Total)\Processor Frequency",  # the base clock, in MHz
    "modified": r"\Memory\Modified Page List Bytes",
    "standby_normal": r"\Memory\Standby Cache Normal Priority Bytes",
    "standby_reserve": r"\Memory\Standby Cache Reserve Bytes",
    "standby_core": r"\Memory\Standby Cache Core Bytes",
    "pagefile_pct": r"\Paging File(_Total)\% Usage",
}
CACHED = ("modified", "standby_normal", "standby_reserve", "standby_core")  # Task Manager's "Cached"
DISKS = {
    "idle": r"\PhysicalDisk(*)\% Idle Time",
    "read": r"\PhysicalDisk(*)\Disk Read Bytes/sec",
    "write": r"\PhysicalDisk(*)\Disk Write Bytes/sec",
}
DISK_NAME = re.compile(r"^(\d+)((?: [A-Z]:)*)$")  # "0 C:", "1 D: E:"; "_Total" is skipped
VIRTUAL = ("vethernet", "vmware", "virtualbox", "loopback", "local area connection*", "bluetooth", "vpn",
           "tailscale", "wireguard", "openvpn", "hyper-v")


IF_ROW_BYTES, IF_ROW_IN, IF_ROW_OUT = 1352, 1208, 1280  # MIB_IF_ROW2 (netioapi.h): its size, InOctets, OutOctets


def _adapter_luid(name):
    """Windows' number for the adapter with this name (as psutil gives it), or None."""
    luid = ctypes.c_ulonglong()
    if ctypes.windll.iphlpapi.ConvertInterfaceAliasToLuid(ctypes.c_wchar_p(name), ctypes.byref(luid)):
        return None
    return luid.value


class _PerformanceInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
        "CommitTotal", "CommitLimit", "CommitPeak", "PhysicalTotal", "PhysicalAvailable", "SystemCache",
        "KernelTotal", "KernelPaged", "KernelNonpaged", "PageSize")] + [
        ("HandleCount", wintypes.DWORD), ("ProcessCount", wintypes.DWORD), ("ThreadCount", wintypes.DWORD)]


def thread_kinds():
    """For each logical processor ("P" | "E" | "", core number from 0), in Windows' order; "" when
    all cores are the same kind. [] if Windows won't say."""
    get = ctypes.windll.kernel32.GetLogicalProcessorInformationEx
    length = wintypes.DWORD(0)
    get(0, None, ctypes.byref(length))  # 0 = RelationProcessorCore
    buffer = ctypes.create_string_buffer(length.value)
    if not length.value or not get(0, buffer, ctypes.byref(length)):
        return []
    data, offset, cores = buffer.raw, 0, []
    while offset < length.value:
        size = int.from_bytes(data[offset + 4:offset + 8], "little")
        efficiency = data[offset + 9]
        mask = int.from_bytes(data[offset + 32:offset + 40], "little")
        group = int.from_bytes(data[offset + 40:offset + 42], "little")
        cores.append((efficiency, [group * 64 + bit for bit in range(64) if mask >> bit & 1]))
        offset += size
    return kinds_from_cores(cores)


def kinds_from_cores(cores):
    """cores: (efficiency class, [logical processors]). The higher class is the performance cores."""
    top = max((c for c, _ in cores), default=0)
    hybrid = len({c for c, _ in cores}) > 1
    found, counts = {}, {}
    for efficiency, threads in sorted(cores, key=lambda c: c[1][:1]):
        kind = ("P" if efficiency == top else "E") if hybrid else ""
        number = counts.get(kind, 0)
        counts[kind] = number + 1
        for thread in threads:
            found[thread] = (kind, number)
    return [found.get(i, ("", 0)) for i in range(len(found))]


class _BatteryState(ctypes.Structure):  # SYSTEM_BATTERY_STATE
    _fields_ = [(name, ctypes.c_ubyte) for name in ("plugged", "present", "charging", "discharging")] + [
        ("spare", ctypes.c_ubyte * 3), ("tag", ctypes.c_ubyte), ("full", wintypes.DWORD), ("left", wintypes.DWORD), ("rate", wintypes.DWORD),
        ("seconds", wintypes.DWORD), ("low", wintypes.DWORD), ("warn", wintypes.DWORD)]


UNKNOWN_RATE, UNKNOWN_TIME = 0x80000000, 0xFFFFFFFF
LAPTOP, DESKTOP = (2, 8), (1, 3)  # POWER_PLATFORM_ROLE: mobile, slate; desktop, workstation


def battery_from(state):
    """{"percent", "plugged", "charging", "power" (W, in or out), "seconds" (left at this rate)} or None without a battery. What
    the battery doesn't tell is None."""
    if not state.present or not state.full:
        return None
    rate = state.rate if state.rate < UNKNOWN_RATE else state.rate - (1 << 32)  # mW, below 0 while it empties
    known = state.rate != UNKNOWN_RATE and abs(rate) < 1_000_000
    seconds = state.seconds if state.discharging and 0 < state.seconds < 7 * 86400 else None
    return {"percent": min(100.0, state.left / state.full * 100), "plugged": bool(state.plugged), "charging": bool(state.charging),
            "power": abs(rate) / 1000 if known and (rate or not state.discharging and not state.charging) else None, "seconds": seconds}


def machine_from(role, cpu):
    """{"kind": "laptop" | "desktop" | None (Windows doesn't say), "cpu": its name or None}"""
    cpu = " ".join(re.sub(r"\((?:R|TM)\)|\bCPU\b(?= @)", "", str(cpu or ""), flags=re.I).split())
    return {"kind": "laptop" if role in LAPTOP else "desktop" if role in DESKTOP else None, "cpu": cpu[:60] or None}


# ---- what a drive says about itself (drives.py makes its name and place from it). Everything is asked with no access rights at
# all, so without admin, and Windows answers from what it already knows: no drive is woken up.
QUERY_PROPERTY, GET_GEOMETRY_EX, VOLUME_EXTENTS = 0x2D1400, 0x700A0, 0x560000
BUSES = {3: "ATA", 4: "FireWire", 7: "USB", 8: "RAID", 10: "SAS", 11: "SATA", 12: "SD card", 13: "eMMC", 14: "Virtual", 15: "Virtual",
         17: "NVMe"}
EXTERNAL = (4, 7, 12, 15)  # 15: a disk image opened in Windows


def _kernel():
    k = ctypes.WinDLL("kernel32")
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                  ctypes.c_void_p, ctypes.c_void_p]
    return k


def ask_device(path, questions):
    """[the answer's bytes, b"" if it doesn't answer] for each (code, request, size), or None if the device can't be opened. Read
    only: it is opened with no access, so nothing can be written."""
    k = _kernel()
    handle = k.CreateFileW(path, 0, 3, None, 3, 0, None)  # share read and write, open existing
    if handle in (None, wintypes.HANDLE(-1).value):
        return None
    try:
        answers = []
        for code, request, size in questions:
            out, got = ctypes.create_string_buffer(size), wintypes.DWORD()
            ok = k.DeviceIoControl(handle, code, request, len(request or b""), out, size, ctypes.byref(got), None)
            answers.append(out.raw[:got.value] if ok else b"")
        return answers
    finally:
        k.CloseHandle(handle)


def device_descriptor(data):
    """{"model", "serial", "bus", "removable"} from a STORAGE_DEVICE_DESCRIPTOR's bytes."""
    def text(offset):
        return data[offset:].split(b"\0")[0].decode("ascii", "replace").strip() if 36 <= offset < len(data) else ""
    _, _, _, _, removable, _, vendor, product, _, serial, bus = struct.unpack_from("<IIBBBBIIIII", data)
    maker, model = text(vendor), text(product)
    if maker and maker not in ("ATA", "NVMe") and not model.lower().startswith(maker.lower()):
        model = f"{maker} {model}".strip()
    return {"model": model, "serial": text(serial), "bus": bus, "removable": bool(removable)}


def drive_facts(number, ask=ask_device):
    """One physical drive's facts for drives.py ("main" is added by WindowsSource.facts), or None if it doesn't answer."""
    answers = ask(rf"\\.\PhysicalDrive{int(number)}", [
        (QUERY_PROPERTY, struct.pack("<III", 0, 0, 0), 1024),  # what it is
        (QUERY_PROPERTY, struct.pack("<III", 7, 0, 0), 12),    # whether it loses time moving a head
        (GET_GEOMETRY_EX, None, 256)])
    if not answers or len(answers[0]) < 36:
        return None
    d, seek, geometry = device_descriptor(answers[0]), answers[1], answers[2]
    size = struct.unpack_from("<q", geometry, 24)[0] if len(geometry) >= 32 else None
    nvme, external = d["bus"] == 17, d["bus"] in EXTERNAL or d["removable"]
    ssd = True if nvme or d["bus"] == 13 else not seek[8] if len(seek) >= 9 else None
    if external and (d["removable"] or ssd is False):
        ssd = None  # sticks and cards, and USB cases that don't pass it on
    return {"model": d["model"], "size": size, "ssd": ssd, "nvme": nvme, "bus": BUSES.get(d["bus"], ""), "external": external,
            "ident": f"{d['serial']}|{d['model']}|{size}"}


def windows_volume():
    """(the volume the running Windows is on, as a device path; its drive letter "C:" or ""). Asked from Windows."""
    k, text = ctypes.WinDLL("kernel32"), ctypes.create_unicode_buffer(300)
    if not k.GetSystemWindowsDirectoryW(text, 300) or not k.GetVolumePathNameW(text.value, text, 300):
        return None, ""
    place = text.value
    letter = place[:2].upper() if re.match(r"[A-Za-z]:", place) else ""
    if not k.GetVolumeNameForVolumeMountPointW(place, text, 300):
        return (rf"\\.\{letter}" if letter else None), letter
    return text.value.rstrip("\\"), letter


def main_drive(letters, volume=windows_volume, ask=ask_device):
    """The number of the physical drive the running Windows is on, or None if Windows doesn't say. A copy of Windows on another drive
    isn't running, so it doesn't count. letters: {drive number: its letters}, for when the volume itself doesn't answer."""
    path, letter = volume()
    answer = (ask(path, [(VOLUME_EXTENTS, None, 1024)]) or [b""])[0] if path else b""
    if len(answer) >= 12 and struct.unpack_from("<I", answer)[0]:
        return struct.unpack_from("<I", answer, 8)[0]  # the first piece's drive, where a volume spans several
    return next((n for n, has in letters.items() if letter and letter in has), None)


def pick_adapter(stats):
    """The adapter to show from {name: (up, speed)}: a connected wired one first, never a virtual one."""
    names = [n for n in stats if not any(word in n.lower() for word in VIRTUAL)]
    names.sort(key=lambda n: (not stats[n][0], "ethernet" not in n.lower(), n))
    return names[0] if names else None


class WindowsSource:
    """The real Windows. readers.WindowsReader uses it; tests give that a fake one."""

    def __init__(self):
        self.query = None
        self.handles = {}
        self._net_name = self._net_luid = None  # the adapter net_counter() was last asked for, and Windows' id for it
        self._build()
        psutil.cpu_percent(percpu=True)  # the first reading counts from here

    def _build(self):
        if self.query is not None:
            try:
                win32pdh.CloseQuery(self.query)
            except Exception:
                pass
        self.query = win32pdh.OpenQuery()
        self.handles = {}
        for name, path in list(SINGLE.items()) + list(DISKS.items()):
            try:
                self.handles[name] = win32pdh.AddEnglishCounter(self.query, path)
            except Exception:
                self.handles[name] = None
        try:
            win32pdh.CollectQueryData(self.query)  # rates need an earlier sample to compare with
        except Exception:
            pass

    def rebuild(self):
        """After a drive came or went: wildcard counters only see the drives there when added."""
        self._build()

    def close(self):
        if self.query is not None:
            try:
                win32pdh.CloseQuery(self.query)
            except Exception:
                pass
            self.query = None

    def _value(self, name):
        try:
            return win32pdh.GetFormattedCounterValue(self.handles[name], PDH_DOUBLE_NOCAP)[1]
        except Exception:  # no such counter, or no second sample yet
            return None

    def _array(self, name):
        try:
            return win32pdh.GetFormattedCounterArray(self.handles[name], win32pdh.PDH_FMT_DOUBLE)
        except Exception:
            return {}

    # ---- once a second
    def counters(self):
        """The PDH side: {"perf", "base", "cached", "pagefile_pct", "disks"}; None where unknown."""
        win32pdh.CollectQueryData(self.query)
        cached = [self._value(n) for n in CACHED]
        idle, read, write = self._array("idle"), self._array("read"), self._array("write")
        disks = {}
        for instance, value in idle.items():
            found = DISK_NAME.match(instance)
            if found:
                disks[int(found.group(1))] = {
                    "letters": found.group(2).split(), "busy": max(0.0, min(100.0, 100 - value)),
                    "read": read.get(instance), "write": write.get(instance)}
        return {"perf": self._value("perf"), "base": self._value("base"),
                "cached": None if None in cached else sum(cached),
                "pagefile_pct": self._value("pagefile_pct"), "disks": disks}

    def per_thread(self):
        return psutil.cpu_percent(percpu=True)

    def performance(self):
        """Counts and memory from GetPerformanceInfo."""
        info = _PerformanceInfo()
        info.cb = ctypes.sizeof(info)
        if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):
            raise OSError("GetPerformanceInfo failed")
        page = info.PageSize
        return {"total": info.PhysicalTotal * page, "available": info.PhysicalAvailable * page,
                "commit": info.CommitTotal * page, "commit_limit": info.CommitLimit * page,
                "processes": info.ProcessCount, "threads": info.ThreadCount, "handles": info.HandleCount}

    def net_counter(self, adapter):
        """(bytes received, bytes sent) of one adapter since Windows started, or None if it isn't there. Asks Windows for
        that adapter only: psutil's net_io_counters() reads every one, which took most of each second's sampling."""
        if adapter != self._net_name:
            self._net_name, self._net_luid = adapter, _adapter_luid(adapter)
        if self._net_luid is None:
            self._net_name = None  # look again next time
            return None
        row = ctypes.create_string_buffer(IF_ROW_BYTES)
        struct.pack_into("<Q", row, 0, self._net_luid)
        if ctypes.windll.iphlpapi.GetIfEntry2(row):
            self._net_name = None
            return None
        return struct.unpack_from("<Q", row, IF_ROW_IN)[0], struct.unpack_from("<Q", row, IF_ROW_OUT)[0]

    # ---- now and then
    def adapters(self):
        """{adapter: (up, speed in Mbit/s)}"""
        return {name: (s.isup, s.speed) for name, s in psutil.net_if_stats().items()}

    def volumes(self):
        """{letter: (total, free)} for every drive letter with a file system that answers."""
        found = {}
        for p in psutil.disk_partitions():
            if not p.fstype or "cdrom" in p.opts:
                continue
            try:
                usage = psutil.disk_usage(p.mountpoint)
            except OSError:
                continue
            found[p.device[:2]] = (usage.total, usage.free)
        return found

    def battery(self):
        """battery_from() what Windows says now, or None."""
        state = _BatteryState()
        try:
            if ctypes.windll.powrprof.CallNtPowerInformation(5, None, 0, ctypes.byref(state), ctypes.sizeof(state)):  # SystemBatteryState
                return None
        except (OSError, AttributeError):
            return None
        return battery_from(state)

    def machine(self):
        """What kind of computer this is, looked up at every start."""
        try:
            role = ctypes.windll.powrprof.PowerDeterminePlatformRoleEx(2)
        except (OSError, AttributeError):
            role = None
        cpu = None
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0]
        except OSError:
            pass
        return machine_from(role, cpu)

    def boot_time(self):
        return psutil.boot_time()

    def facts(self, letters):
        """{drive number: drive_facts(), "main" and "letters"} for {drive number: its letters}. A drive that doesn't answer has only
        the last two; one that fails doesn't take the others with it."""
        def safe(ask, *args):
            try:
                return ask(*args)
            except Exception:
                return None
        main = safe(main_drive, letters)
        return {n: dict(safe(drive_facts, n) or {}, main=n == main, letters=has) for n, has in letters.items()}

    # ---- once
    def cores(self):
        return thread_kinds()


# ---- the Hardware screen's Memory card (asked only while it shows)
PROCESS_MEMORY = r"\Process V2(*)\Working Set - Private"  # "chrome:4020": Task Manager's Memory column, no admin


def group_memory(values, limit):
    """[[program, how many, bytes]], the most memory first, from {"name:pid": bytes}. Names only."""
    found = {}
    for instance, size in values.items():
        name = instance.rpartition(":")[0]  # "_Total" has no pid, so no name either
        if name and name != "Idle":
            entry = found.setdefault(name.lower(), [name, 0, 0])
            entry[1] += 1
            entry[2] += max(0, int(size))
    return sorted(found.values(), key=lambda e: (-e[2], e[0].lower()))[:limit]


def top_memory(limit=8):
    """The programs using the most memory now, all processes of one name together (group_memory)."""
    query = win32pdh.OpenQuery()
    try:
        counter = win32pdh.AddEnglishCounter(query, PROCESS_MEMORY)
        win32pdh.CollectQueryData(query)
        values = win32pdh.GetFormattedCounterArray(counter, win32pdh.PDH_FMT_LARGE)
    finally:
        win32pdh.CloseQuery(query)
    return group_memory(values, limit)
