"""What Linux says about the hardware, read only and without root: /proc, /sys and psutil. The Linux side of winperf.py,
with the same names and shapes, so readers.WindowsReader (shared, whatever its name says) works with either.

No IP addresses, serial numbers, command lines or window titles are read. All sizes are bytes, all rates bytes per second.
A value Linux doesn't give is None, never a guess.
"""
import os
import re
import time

import psutil

from .. import names

BATTERY_SECS = 10.0  # asking a battery takes the computer some work, and it changes slowly
SECTOR = 512  # /proc/diskstats counts in these, whatever the drive's own sector size
NOT_DRIVES = ("loop", "ram", "zram", "dm-", "md", "sr", "fd", "nbd")  # snaps, swap in memory, layers over real drives, ...


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _names(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def physical_drives(sys="/sys"):
    """The real drives, in name order (their place is the drive number the page and the history use)."""
    return [n for n in _names(os.path.join(sys, "block")) if not n.startswith(NOT_DRIVES)]


def meminfo(text):
    """{name: bytes} from /proc/meminfo's text."""
    out = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            out[name] = int(parts[0]) * (1024 if parts[1:] == ["kB"] else 1)
    return out


def diskstats(text):
    """{drive or partition: (bytes read, bytes written, milliseconds busy)} since the start, from /proc/diskstats' text."""
    out = {}
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 13:
            out[f[2]] = (int(f[5]) * SECTOR, int(f[9]) * SECTOR, int(f[12]))
    return out


def default_routes(text):
    """The adapters with a default route, the preferred (lowest metric) first, from /proc/net/route's text."""
    found = []
    for line in text.splitlines()[1:]:
        f = line.split()
        if len(f) >= 8 and f[1] == "00000000" and f[7] == "00000000" and f[6].isdigit():
            found.append((int(f[6]), f[0]))
    return [name for _, name in sorted(found)]


def pick_adapter(stats, routes=None):
    """The adapter to show from {name: (up, speed)}, which holds real ones only (LinuxSource.adapters): a connected one
    first, then the one the internet goes through, then a wired one."""
    routes = default_routes(_read("/proc/net/route")) if routes is None else routes
    order = {name: i for i, name in enumerate(routes)}
    return min(stats, key=lambda n: (not stats[n][0], order.get(n, len(order)), not n.startswith("e"), n), default=None)


def supplies(sys="/sys"):
    """[{file: its text}] of every power supply that is the computer's own (a mouse's battery isn't)."""
    folder, out = os.path.join(sys, "class/power_supply"), []
    for name in _names(folder):
        one = {what: _read(os.path.join(folder, name, what)).strip() for what in ("type", "scope", "present")}
        if one["scope"] == "Device" or one["present"] == "0":
            continue
        more = ("status", "capacity", "energy_now", "energy_full", "charge_now", "charge_full", "power_now", "current_now",
                "voltage_now") if one["type"] == "Battery" else ("online",)
        out.append(dict(one, **{what: _read(os.path.join(folder, name, what)).strip() for what in more}))
    return out


def battery_from(found):
    """As winperf.battery_from(): {"percent", "plugged", "charging", "power" (W, in or out), "seconds" (left at this rate)}, all
    batteries together, or None without one. found: supplies(). What a battery doesn't tell is None."""
    def number(one, what):
        return float(one[what]) if re.fullmatch(r"-?\d+", one.get(what) or "") else None

    def product(a, b):
        return None if a is None or b is None else a * b / 1e6
    batteries = [one for one in found if one["type"] == "Battery"]
    if not batteries:
        return None
    left, full, power, shares, states = [], [], [], [], []
    for one in batteries:
        volt, now, most, watt = number(one, "voltage_now"), number(one, "energy_now"), number(one, "energy_full"), number(one, "power_now")
        left.append(product(number(one, "charge_now"), volt) if now is None else now)  # µWh, or µAh and µV
        full.append(product(number(one, "charge_full"), volt) if most is None else most)
        power.append(product(number(one, "current_now"), volt) if watt is None else watt)
        shares.append(number(one, "capacity"))
        states.append(one["status"])
    percent = shares[0] if len(batteries) == 1 else None
    if percent is None and None not in left and None not in full and sum(full) > 0:
        percent = sum(left) / sum(full) * 100
    if percent is None and None not in shares:
        percent = sum(shares) / len(shares)
    if percent is None:
        return None
    lines = [one["online"] for one in found if one.get("online")]
    emptying, charging = "Discharging" in states, "Charging" in states
    known = [abs(v) / 1e6 for v in power if v is not None]
    watts = sum(known) if known else None
    if not watts and (emptying or charging):  # 0 then means that it doesn't tell
        watts = None
    seconds = sum(left) / 1e6 / watts * 3600 if emptying and not charging and watts and None not in left else None
    return {"percent": min(100.0, max(0.0, percent)), "plugged": any(v != "0" for v in lines) if lines else not emptying,
            "charging": charging, "power": watts, "seconds": seconds if seconds and seconds < 7 * 86400 else None}


class LinuxSource:
    """The real Linux; `proc` and `sys` are other folders in tests. drives: a disks.Drives, which numbers the
    drives and knows what they say about themselves; without it a drive's number is its place in the list."""

    def __init__(self, proc="/proc", sys="/sys", clock=time.monotonic, drives=None):
        self.proc, self.sys, self.clock, self.drives = proc, sys, clock, drives
        self._disks = {}  # drive: its last (when, read, written, busy ms)
        self._mounts, self._parts = {}, {}  # drive: [mount points]; drive: the mount point of a volume counted on another drive
        self._mounted = None  # Linux' own list of what is mounted, as last seen
        self._battery = None  # (when, what it said)
        psutil.cpu_percent(percpu=True)  # the first reading counts from here
        self.volumes()
        self._drives()

    def rebuild(self):
        """After a drive came or went: where everything is mounted."""
        self.volumes()

    def close(self):
        pass

    # ---- once a second
    def clock_mhz(self):
        """The average clock of all threads now, in MHz, or None."""
        folder = os.path.join(self.sys, "devices/system/cpu")
        found = [_read(os.path.join(folder, n, "cpufreq/scaling_cur_freq")).strip()
                 for n in _names(folder) if n.startswith("cpu") and n[3:].isdigit()]
        found = [int(v) for v in found if v.isdigit()]
        return sum(found) / len(found) / 1000 if found else None

    def _physical(self):
        return physical_drives(self.sys)

    def _drives(self):
        if self._mounted != _read(os.path.join(self.proc, "self/mounts")):  # a stick was opened or ejected: seen at once
            self.volumes()
        now, stats, out = self.clock(), diskstats(_read(os.path.join(self.proc, "diskstats"))), {}
        for number, name in (self.drives.numbered() if self.drives else enumerate(self._physical())):
            entry = {"name": name, "letters": list(self._mounts.get(name, [])), "busy": None, "read": None, "write": None}
            counts, before = stats.get(name), self._disks.get(name)
            if counts:
                if before and now > before[0]:
                    seconds = now - before[0]
                    read, written, busy = (max(0, a - b) for a, b in zip(counts, before[1:]))
                    entry.update(read=read / seconds, write=written / seconds, busy=min(100.0, busy / seconds / 10))
                self._disks[name] = (now, *counts)
            out[number] = entry
        self._disks = {n: v for n, v in self._disks.items() if n in stats}
        return out

    def counters(self):
        """As winperf's, with "clock" (MHz) itself: Linux gives the clock, not a share of a base clock."""
        m = meminfo(_read(os.path.join(self.proc, "meminfo")))
        cached = [m.get(k) for k in ("Buffers", "Cached", "SReclaimable")]  # "buff/cache" in  free
        swap, swap_free = m.get("SwapTotal"), m.get("SwapFree")
        return {"perf": None, "base": None, "clock": self.clock_mhz(),
                "cached": None if None in cached else sum(cached),
                "pagefile_pct": (swap - swap_free) / swap * 100 if swap and swap_free is not None else None,
                "disks": self._drives()}

    def per_thread(self):
        return psutil.cpu_percent(percpu=True)

    def performance(self):
        m = meminfo(_read(os.path.join(self.proc, "meminfo")))
        if "MemTotal" not in m or "MemAvailable" not in m:
            raise OSError("/proc/meminfo can't be read")
        load, files = _read(os.path.join(self.proc, "loadavg")).split(), _read(os.path.join(self.proc, "sys/fs/file-nr")).split()
        threads = load[3].partition("/")[2] if len(load) > 3 else ""
        return {"total": m["MemTotal"], "available": m["MemAvailable"],
                "commit": m.get("Committed_AS"), "commit_limit": m.get("CommitLimit"),
                "processes": sum(n.isdigit() for n in _names(self.proc)),
                "threads": int(threads) if threads.isdigit() else None,
                "handles": int(files[0]) if files and files[0].isdigit() else None}

    def net_counter(self, adapter):
        """(bytes received, bytes sent) of one adapter since it came up, or None if it isn't there."""
        folder = os.path.join(self.sys, "class/net", adapter, "statistics")
        got = [_read(os.path.join(folder, n)).strip() for n in ("rx_bytes", "tx_bytes")]
        return (int(got[0]), int(got[1])) if all(v.isdigit() for v in got) else None

    # ---- now and then
    def battery(self):
        """battery_from() what Linux says, or None without one."""
        now = self.clock()
        if self._battery is None or not 0 <= now - self._battery[0] < BATTERY_SECS:
            self._battery = (now, battery_from(supplies(self.sys)))
        return self._battery[1]

    def adapters(self):
        """{adapter: (up, speed in Mbit/s)}, only those with hardware behind them: no loopback, VPN, bridge or container."""
        return {name: (s.isup, s.speed) for name, s in psutil.net_if_stats().items()
                if os.path.exists(os.path.join(self.sys, "class/net", name, "device"))}

    def drives_of(self, device):
        """The real drives behind a mounted device: through its partition, and through encryption, LVM or RAID."""
        name = os.path.basename(os.path.realpath(device))
        folder = os.path.realpath(os.path.join(self.sys, "class/block", name))
        below = _names(os.path.join(folder, "slaves"))
        if below:
            return sorted({d for b in below for d in self.drives_of(b)})
        if os.path.exists(os.path.join(folder, "partition")):
            name = os.path.basename(os.path.dirname(folder))
        return [name] if name in self._physical() else []

    def volumes(self):
        """{mount point: (total, free)} for every file system on a real drive, each counted once (its shortest mount
        point). free: what isn't used, as  df  counts Used, so the part kept for root is in it."""
        found, mounts, parts, seen = {}, {}, {}, set()
        self._mounted = _read(os.path.join(self.proc, "self/mounts"))
        for p in sorted(psutil.disk_partitions(all=False), key=lambda p: (len(p.mountpoint), p.mountpoint)):
            if p.device in seen or not p.device.startswith("/dev/"):
                continue
            drives = self.drives_of(p.device)
            if not drives:
                continue
            seen.add(p.device)
            mounts.setdefault(drives[0], []).append(p.mountpoint)  # one over several drives counts once, on the first
            for other in drives[1:]:
                parts.setdefault(other, p.mountpoint)
            try:
                usage = psutil.disk_usage(p.mountpoint)
            except OSError:
                continue  # the drive says "Space can't be read" (drives.space)
            found[p.mountpoint] = (usage.total, usage.total - usage.used)
        self._mounts, self._parts = mounts, parts
        return found

    def facts(self, letters=None):
        """{drive number: what it says about itself} (drives.py). letters: for Windows' source; here the mounts are known already."""
        return self.drives.facts(self._mounts, self._parts) if self.drives else {}

    def boot_time(self):
        return psutil.boot_time()

    # ---- once
    def machine(self):
        """{"kind": "laptop" | "desktop" | None (not told), "cpu": its name or None}, as winperf's."""
        case = _read(os.path.join(self.sys, "class/dmi/id/chassis_type")).strip()
        found = re.search(r"^model name\s*:\s*(.+)$", _read(os.path.join(self.proc, "cpuinfo")), re.M)
        return {"kind": "laptop" if case in names.SMALL_CASES else "desktop" if case in names.BIG_CASES else None,
                "cpu": names.cpu(found.group(1) if found else "") or None}

    def cores(self):
        return []  # which kind of core each thread is: not told apart here, and not shown anywhere


# ---- the Hardware screen's Memory card (asked only while it shows)
def group_memory(values, limit):
    """[[program, how many, bytes]], the most memory first, from [(name, bytes)]. Names only."""
    found = {}
    for name, size in values:
        entry = found.setdefault(name, [name, 0, 0])
        entry[1] += 1
        entry[2] += size
    return sorted(found.values(), key=lambda e: (-e[2], e[0].lower()))[:limit]


def top_memory(limit=8, proc="/proc"):
    """The programs using the most memory now, all processes of one name together: the memory only they use (resident
    minus shared, the Memory column of GNOME's System Monitor), and the name Linux itself keeps (as in  top )."""
    page, values = os.sysconf("SC_PAGE_SIZE"), []
    for pid in _names(proc):
        if pid.isdigit():
            pages, name = _read(os.path.join(proc, pid, "statm")).split(), _read(os.path.join(proc, pid, "comm")).strip()
            if name and len(pages) > 2 and int(pages[1]):  # kernel threads have no memory of their own
                values.append((name, max(0, int(pages[1]) - int(pages[2])) * page))
    return group_memory(values, limit)
