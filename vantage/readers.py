"""The readers, sampled once a second on one background thread in the core: the graphics cards (cards.py, Linux:
linux/gpus.py), the system's own counters (winperf.py, linux/perf.py), and the sensors (sensors.py, linux/hwmon.py). Each part fails on its own: a missing driver or
an absent sensor task only shows as that part's error, the rest carries on.

snapshot() is plain data (dicts, lists, numbers, strings), safe to send over the link:
    {"t", "gpu": cardlist.CardList.data(), "windows": WindowsReader.data(), "sensors": {"state", "detail", "reading"},
     "game": games.GameWatcher.view() or None (the watcher runs on its own thread; this only asks it),
     "drives": the drives in the order every screen shows them, the main one first (drives.arrange)}
Each sample also goes into `recent` (the last 10 minutes, in memory, for the Overview's graphs), into
`hardware` (min / max of every sensor and the GPU's slowdown reasons, in memory, for the Hardware screen)
and, if there is a recorder, into the history database (store.py; the only file written, once a minute),
and into `alerts` if the core gave it one (alerts.py: limits, notifications).
Nothing here changes a setting.
"""
import threading
import time

from . import LINUX, drives, games, hardware, names, store
from . import gpu as gpu_mod
if LINUX:
    from .linux.gpus import Cards
    from .linux.perf import LinuxSource as SystemSource, pick_adapter
else:
    from .cards import Cards
    from .winperf import WindowsSource as SystemSource, pick_adapter

RETRY_SECS = 10.0  # before trying NVML again after it failed or stopped answering
MOUNT_SECS = 3.0   # a drive that just came: the system may need a moment before its space can be read
SLOW_SECS = 30.0   # adapters, drive space and which drives there are: they rarely change
LINK_SECS = 10.0   # the GPU's PCIe link


class GpuReader:
    """One NVIDIA card (NVML, Get calls only)."""

    def __init__(self, open_device=gpu_mod.Nvml):
        self.open_device = open_device
        self.device = None
        self.detail = {}
        self.latest, self.error = None, None
        self._retry_at = 0.0
        self._link_due = 0.0

    def step(self, t):
        if self.device is None:
            if t < self._retry_at:
                return
            try:
                self.device = self.open_device()
                self.detail = dict(self.device.details(), link=None, fan_speeds=[])
                if self.detail.get("name"):
                    self.detail["name"] = names.gpu(self.detail["name"])
                self._link_due = 0.0
            except gpu_mod.NvmlError as e:
                return self._fail(str(e), t)
        s = self.device.read()
        if all(s[k] is None for k in ("temp", "power", "gfx", "mem", "fan", "util", "reasons")):
            return self._fail("NVML stopped answering.", t)
        if t >= self._link_due:
            self._link_due = t + LINK_SECS
            self.detail["link"] = self.device.link()
        self.detail["fan_speeds"] = self.device.fans(self.detail.get("fans"))
        s["reason_names"] = gpu_mod.reason_names(s["reasons"])
        s["hardware_slowdown"] = bool((s["reasons"] or 0) & gpu_mod.HARDWARE)
        self.latest, self.error = s, None

    def _fail(self, text, t):
        self.latest, self.error = None, text
        self.close()
        self._retry_at = t + RETRY_SECS

    def data(self):
        return {"latest": self.latest, "detail": dict(self.detail) if self.latest else {}, "error": self.error}

    def close(self):
        if self.device is not None:
            try:
                self.device.close()
            finally:
                self.device = None


class WindowsReader:
    """CPU, memory, drives and network, from a source: winperf.WindowsSource, or linux.perf.LinuxSource on Linux. Its
    data keeps the name "windows" in the snapshot on both, so the page, the history and the tests are the same."""

    def __init__(self, open_source):
        self.open_source = open_source
        self.source = None
        self.latest, self.error = None, None
        self._net = None  # (t, received, sent) of the shown adapter
        self._slow_due = 0.0
        self._adapter = None
        self._volumes = {}
        self._kinds = []
        self._boot = None
        self._machine = None
        self._disks = None  # {drive number: its letters}, as last seen
        self.facts = {}     # {drive number: what it says about itself} (drives.py); stays out of the snapshot

    def step(self, t):
        if self.source is None:
            self.source = self.open_source()
            self._kinds = self.source.cores()
            self._boot = self.source.boot_time()
            self._machine = self.source.machine()
        c = self.source.counters()
        disks = {n: d["letters"] for n, d in c["disks"].items()}
        if self._disks is not None and set(disks) != set(self._disks):
            self.source.rebuild()  # a drive came or went
        if self._disks is not None and disks != self._disks:
            self._volumes = self.source.volumes()
            self._slow_due = min(self._slow_due, t + MOUNT_SECS)
        if disks != self._disks or t >= self._slow_due:
            try:
                self.facts = self.source.facts(disks)
            except Exception:
                self.facts = {}  # every drive is still shown, under its number
        self._disks = disks
        if t >= self._slow_due:
            self._slow_due = t + SLOW_SECS
            adapter = pick_adapter(self.source.adapters())
            if adapter != self._adapter:
                self._adapter, self._net = adapter, None
            self._volumes = self.source.volumes()
        perf = self.source.performance()
        threads = self.source.per_thread()
        clock = c["perf"] * c["base"] / 100 if c["perf"] is not None and c["base"] else c.get("clock")  # Linux: itself
        self.latest = {
            "cpu": {"total": sum(threads) / len(threads) if threads else None, "threads": threads,
                    "kinds": self._kinds, "clock": clock, "base": c["base"]},
            "memory": {"total": perf["total"], "available": perf["available"],
                       "used": perf["total"] - perf["available"], "cached": c["cached"],
                       "commit": perf["commit"], "commit_limit": perf["commit_limit"],
                       "pagefile_pct": c["pagefile_pct"]},
            "counts": {k: perf[k] for k in ("processes", "threads", "handles")},
            "disks": {str(n): d for n, d in sorted(c["disks"].items())},
            "volumes": {k: {"total": v[0], "free": v[1]} for k, v in sorted(self._volumes.items())},
            "net": self._net_rates(t),
            "uptime": None if self._boot is None else max(0.0, t - self._boot),
            "machine": self._machine, "battery": self.source.battery(),
        }
        self.error = None

    def _net_rates(self, t):
        out = {"adapter": self._adapter, "down": None, "up": None}
        if not self._adapter:
            return out
        now = self.source.net_counter(self._adapter)
        if now is None:
            self._net = None
            return out
        if self._net is not None and t > self._net[0]:
            seconds = t - self._net[0]
            out["down"] = max(0.0, (now[0] - self._net[1]) / seconds)
            out["up"] = max(0.0, (now[1] - self._net[2]) / seconds)
        self._net = (t, now[0], now[1])
        return out

    def data(self):
        return {"latest": self.latest, "error": self.error}

    def close(self):
        if self.source is not None:
            try:
                self.source.close()
            except Exception:
                pass
            self.source = None


class Readers:
    """switch: a sensors.SensorSwitch (or None for no sensor reader at all); sensors_on: whether to run it
    (the "sensors" setting; set_sensors() switches it while running)."""

    def __init__(self, gpu=None, windows=None, switch=None, interval=1.0, clock=time.time, recorder=None,
                 sensors_on=True, register=None):
        """recorder: a store.Recorder that keeps per-minute history, or None (nothing written).
        register: a drives.Register that knows the drives again after a restart, or None (only for this run)."""
        if windows is None:
            windows = WindowsReader(SystemSource)  # the real one; tests pass a fake
        self.gpu = Cards() if gpu is None else gpu
        self.windows = windows
        self.switch = switch
        self.interval, self.clock = interval, clock
        self.recorder = recorder
        self.sensors_on = bool(sensors_on)
        self.names = drives.Names(register)
        self.alerts = None  # an alerts.Alerts, set by the core
        self.games = None  # a games.GameWatcher, set by the core (step 7)
        self.recent = store.Recent(keys=store.RECENT_KEYS + (store.DISK_TOTALS if LINUX else ()))
        self.hardware = hardware.Tracker(clock=clock)
        self.lock = threading.Lock()
        self._snapshot = None
        self._quit = threading.Event()
        self._thread = None

    def start(self):
        if self.switch is not None and self.sensors_on:
            self.switch.set(True)
        self._thread = threading.Thread(target=self.run, daemon=True, name="readers")
        self._thread.start()
        return self

    def set_sensors(self, on):
        """Run the sensor reader or not, from now on (Settings). False if there is no switch."""
        self.sensors_on = bool(on)
        if self.switch is None:
            return False
        self.switch.set(self.sensors_on)  # the switch runs / ends the task on its own thread, in order
        return True

    def run(self):
        while not self._quit.is_set():
            t0 = self.clock()
            self.step(round(t0, 1))
            self._quit.wait(max(0.05, self.interval - (self.clock() - t0)))
        self.gpu.close()
        self.windows.close()

    def step(self, t):
        """One sample of every part; one that fails shows its error and is tried again next time."""
        try:
            self.gpu.game_pid = self.games.pid() if self.games is not None else None
        except Exception:
            self.gpu.game_pid = None
        for part in (self.gpu, self.windows):
            try:
                part.step(t)
            except Exception as e:
                part.latest, part.error = None, f"{type(e).__name__}: {e}"
                if part is self.gpu:
                    part._fail(part.error, t)
                else:
                    part.close()
        sensors = {"state": "off", "detail": "", "reading": None}
        if self.switch is not None:
            try:
                reading = self.switch.poll(t)
                state, detail = self.switch.status()
                sensors = {"state": state, "detail": detail, "reading": reading}
            except Exception as e:
                sensors = {"state": "error", "detail": f"{type(e).__name__}: {e}", "reading": None}
        game = None
        if self.games is not None:
            try:
                game = self.games.view()
            except Exception as e:
                game = {"state": "error", "detail": f"{type(e).__name__}: {e}", "play": None}
        snap = {"t": t, "gpu": self.gpu.data(), "windows": self.windows.data(), "sensors": sensors, "game": game}
        try:
            self.names.apply(snap, getattr(self.windows, "facts", None))
        except Exception:
            pass  # drives.listed() still lists them all
        with self.lock:
            self._snapshot = snap
        try:
            values = store.extract(snap)
            self.recent.add(t, dict(values, **store.disk_totals(values)) if LINUX else values)
            if self.recorder is not None:
                self.recorder.add(t, values)  # writes only when a minute is over; keeps its own errors
        except Exception:
            pass  # history is never worth stopping the readings for
        try:
            self.hardware.add(snap)
        except Exception:
            pass  # nor is the Hardware screen's min / max
        if self.alerts is not None:
            try:
                self.alerts.add(snap)
            except Exception:
                pass  # nor are alerts
        return snap

    def snapshot(self):
        with self.lock:
            return self._snapshot

    def stop(self):
        """Stop sampling and switch the sensor reader off (waits for the task to be ended)."""
        self._quit.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        if self.switch is not None:
            self.switch.close()
        if self.recorder is not None and not (self._thread and self._thread.is_alive()):
            self.recorder.close()  # the minute so far


def demo_snapshot(t, playing=False):
    """Fixed made-up readings in the real snapshot's shape, for the self-test (which has no readers).
    tests\\test_step3.py checks the shape matches a real snapshot. playing: a made-up game is running."""
    gb = 1024 ** 3
    card = {"latest": {"temp": 52, "power": 61.5, "limit": 160.0, "gfx": 1410, "mem": 8000, "fan": 38,
                           "util": 34, "vram_used": int(2.4 * gb), "reasons": 0x4,
                           "reason_names": ["power limit"], "hardware_slowdown": False},
            "detail": {"name": "Demo GPU", "vram": 12 * gb, "driver": "0.0", "max_gfx": 2000, "max_mem": 8000,
                           "default_limit": 250.0, "min_limit": 100.0, "max_limit": 250.0, "slow_temp": 95,
                           "pcie_max": [4, 16], "fans": 2, "link": [4, 16], "fan_speeds": [[38, 1210], [38, 1190]],
                       "integrated": False, "maker": "NVIDIA", "notes": [], "index": 0},
            "error": None}
    snap = {
        "t": t, "demo": True,
        "gpu": dict(card, all=[dict(card, id="0000:01:00.0")], game=None),
        "windows": {"latest": {
            "cpu": {"total": 21.0, "threads": [21.0] * 16, "kinds": [], "clock": 4200.0, "base": 3000.0},
            "memory": {"total": 64 * gb, "available": 50 * gb, "used": 14 * gb, "cached": 9 * gb,
                       "commit": 20 * gb, "commit_limit": 72 * gb, "pagefile_pct": 3.0},
            "counts": {"processes": 240, "threads": 3100, "handles": 110000},
            "disks": {"0": {"letters": ["D:"], "busy": 0.0, "read": 0.0, "write": 0.0},  # the main drive isn't Windows' first
                      "1": {"letters": ["C:"], "busy": 4.0, "read": 1.5e6, "write": 3.1e5}},
            "volumes": {"C:": {"total": 2000e9, "free": 900e9}, "D:": {"total": 4000e9, "free": 2500e9}},
            "net": {"adapter": "demo", "down": 1.9e6, "up": 2.4e5}, "uptime": 7200.0,
            "machine": {"kind": "desktop", "cpu": "Demo CPU"}, "battery": None}, "error": None},
        "sensors": {"state": "on", "detail": "", "reading": {
            "cpu": {"package": 47.0, "hottest": 55.0, "power": 38.2, "cores_power": 30.1, "vcore": 1.05,
                    "cores": [["P1", 50.0], ["E1", 47.0]]},
            "board": "Demo board", "chip": "Demo chip",
            "temps": [["System", 34.0], ["VRM MOS", 41.0]],
            "fans": [["CPU fan", 1104.0], ["System fan #1", 820.0], ["System fan #2", 0.0]],
            "volts": [["Vcore", 1.1]], "dimms": [[0, 38.0], [2, 39.0]],
            "drives": {"1": {"temp": 36.0, "age": 1.0, "name": "Demo SSD", "life": 90.0, "hours": 5000.0,
                             "cycles": 800.0, "written": 20000.0 * gb, "read": 30000.0 * gb,
                             "health": {"status": "Good", "ssd": True, "nvme": False, "raw": {5: 0.0, 196: 0.0}}},
                       "0": {"temp": 31.0, "age": 30.0, "name": "Demo HDD", "life": None, "hours": 8000.0,
                             "cycles": 1200.0, "written": 6.0e12, "read": 9.0e12,
                             "health": {"status": "Unknown", "ssd": False, "nvme": False,
                                        "raw": {5: 8.0, 197: 0.0, 198: 0.0}}}}}},
        "game": games.demo_view(t, playing),
    }
    return drives.Names().apply(snap, {
        0: {"model": "Demo HDD D200", "size": 4000787030016, "ssd": False, "bus": "SATA", "main": False, "ident": "demo 0"},
        1: {"model": "Demo SSD M500", "size": 2000398934016, "ssd": True, "nvme": True, "bus": "NVMe", "main": True, "ident": "demo 1"}})


def demo_hardware(t):
    """The Hardware screen for the self-test: a minute of made-up readings that move a little, so the
    min / max columns differ from now."""
    import math
    tracker = hardware.Tracker(clock=lambda: t - 60)
    for i in range(60, -1, -1):
        snap = demo_snapshot(t - i)
        wave = math.sin(i / 7)
        snap["gpu"]["latest"]["temp"] = 52 + round(4 * wave)
        snap["gpu"]["latest"]["power"] = 61.5 + 20 * wave
        snap["gpu"]["latest"]["reasons"] = 0x1 if i % 3 == 1 else 0x4
        snap["sensors"]["reading"]["cpu"]["package"] = 47.0 + 5 * wave
        tracker.add(snap)
    return tracker.view()


def demo_memory():
    """The Memory card's programs for the self-test, in Core._memory_view()'s shape."""
    gb = 1024 ** 3
    return {"programs": [["demogame", 1, int(5.2 * gb)], ["browser", 14, int(2.1 * gb)], ["chat", 5, int(0.6 * gb)]],
            "error": None}


def demo_recent(t, seconds=store.RECENT_SECS):
    """10 minutes of made-up points ending at t, in store.Recent.data()'s shape (self-test only)."""
    import math
    recent = store.Recent(seconds)
    for i in range(seconds):
        x = i / 30.0
        recent.add(t - seconds + 1 + i, {
            "cpu.load": 20 + 12 * math.sin(x), "cpu.temp": 46 + 6 * math.sin(x * 0.7),
            "gpu.load": 30 + 20 * math.sin(x * 1.3), "gpu.temp": 52 + 5 * math.sin(x * 0.5),
            "gpu.power": 60 + 25 * math.sin(x * 1.3), "ram.used": 14 * 1024 ** 3, "gpu.vram": 2.4 * 1024 ** 3,
            "net.down": 1.5e6 + 1e6 * math.sin(x * 2), "net.up": 2e5 + 1e5 * math.sin(x * 3),
            "game.fps": 140 + 8 * math.sin(x * 4), "game.frame_ms": 1000 / (140 + 8 * math.sin(x * 4)),
            "game.frame_p99": 1000 / (140 + 8 * math.sin(x * 4)) * (1.4 + 0.2 * math.sin(x * 7))})
    return recent.data()


def _fmt(value, unit="", digits=0):
    return "-" if value is None else f"{value:.{digits}f}{unit}"


def describe(snap, sensors_now=None):
    """Lines for --readings. sensors_now: (state, detail, reading) to show instead of snap["sensors"]."""
    gb, mb = 1024 ** 3, 1024 ** 2
    lines = []
    everything = snap["gpu"].get("all")
    for i, g in enumerate([snap["gpu"]] if not everything else everything):
        s, d, name = g["latest"], g["detail"], "GPU      " if i == 0 else f"GPU {i + 1}    "
        if not s:
            lines.append(f"{name}{d.get('name', '') + ': ' if i else ''}not read: {g['error']}")
            continue
        if d.get("maker", "NVIDIA") != "NVIDIA":
            lines.append(f"{name}{d.get('name') or '?'}: {_fmt(s['temp'], ' °C')}, {_fmt(s['power'], ' W', 1)}, "
                         f"{_fmt(s['util'], ' %')} busy, core {_fmt(s['gfx'], ' MHz')}, fan {_fmt(s['fan'], ' %')}, "
                         f"VRAM {_fmt(None if s['vram_used'] is None else s['vram_used'] / gb, ' GB', 1)}, driver {d.get('driver') or '-'}")
            lines += [f"         {note}" for note in d.get("notes") or []]
            continue
        lines.append(f"{name}{d.get('name') or '?'}: {_fmt(s['temp'], ' °C')}, {_fmt(s['power'], ' W', 1)} "
                     f"of {_fmt(s['limit'], ' W')} limit (range {_fmt(d.get('min_limit'), '')}-"
                     f"{_fmt(d.get('max_limit'), ' W')}, default {_fmt(d.get('default_limit'), ' W')}), "
                     f"{_fmt(s['util'], ' %')} busy, core {_fmt(s['gfx'], ' MHz')}, fan {_fmt(s['fan'], ' %')}, "
                     f"VRAM {_fmt(None if s['vram_used'] is None else s['vram_used'] / gb, '', 1)} of "
                     f"{_fmt(None if d.get('vram') is None else d['vram'] / gb, ' GB', 1)}, driver {d.get('driver')}")
        lines.append(f"         slowdown reasons: {', '.join(s['reason_names']) or 'none'}")
    w = snap["windows"]
    if w["latest"]:
        x = w["latest"]
        cpu, mem, net = x["cpu"], x["memory"], x["net"]
        lines.append(f"CPU      {_fmt(cpu['total'], ' %')} busy over {len(cpu['threads'])} threads, "
                     f"clock {_fmt(cpu['clock'], ' MHz')} (base {_fmt(cpu['base'], ' MHz')})")
        lines.append(f"Memory   {_fmt(mem['used'] / gb, '', 1)} of {_fmt(mem['total'] / gb, ' GB', 1)} in use, "
                     f"cached {_fmt(None if mem['cached'] is None else mem['cached'] / gb, ' GB', 1)}")
        for drive in drives.listed(snap):
            disk = x["disks"].get(drive["n"])
            if disk is None:
                continue
            lines.append(f"{drive['head']}{' · ' + drive['detail'] if drive['detail'] else ''}: {_fmt(disk['busy'], ' %')} busy, "
                         f"read {_fmt(None if disk['read'] is None else disk['read'] / mb, ' MB/s', 1)}, "
                         f"write {_fmt(None if disk['write'] is None else disk['write'] / mb, ' MB/s', 1)}"
                         + "".join(f"; {text}" for text in (drive["space"]["text"], drive["space"]["note"]) if text))
        lines.append(f"Network  down {_fmt(None if net['down'] is None else net['down'] / 1024, ' KB/s', 1)}, "
                     f"up {_fmt(None if net['up'] is None else net['up'] / 1024, ' KB/s', 1)}")
    else:
        lines.append(f"{'System ' if LINUX else 'Windows'}  not read: {w['error']}")
    state, detail, reading = sensors_now or (snap["sensors"]["state"], snap["sensors"]["detail"],
                                             snap["sensors"]["reading"])
    if reading:
        cpu, infos = reading["cpu"], {str(n): d for n, d in reading["drives"].items()}
        lines.append(f"Sensors  CPU package {_fmt(cpu['package'], ' °C')}, hottest core {_fmt(cpu['hottest'], ' °C')}, "
                     f"{_fmt(cpu['power'], ' W', 1)}; board {reading['board'] or '?'} ({reading['chip'] or '?'}), "
                     f"{len(reading['temps'])} temps, {len(reading['fans'])} fans; "
                     f"{len(reading['dimms'])} memory sticks; drives "
                     + ", ".join(f"{d['what']}: {_fmt((infos.get(d['n']) or {}).get('temp'), ' °C')}"
                                 for d in drives.listed(snap) if d["n"] in infos))
    else:
        lines.append(f"Sensors  {state}{': ' + detail if detail else ''}")
    return lines


def print_readings():
    """python vantage.py --readings: two samples a second apart (rates need two), then print. The sensor
    reader is not started: its file is only read if Vantage is running it."""
    from . import sensors
    if LINUX:
        from .linux.app import describe as describe_linux, make_readers
        readers = make_readers()
    else:
        readers = Readers()
    try:
        readers.step(round(time.time(), 1))
        time.sleep(1.0)
        snap = readers.step(round(time.time(), 1))
    finally:
        readers.gpu.close()
        readers.windows.close()
    if LINUX:
        for line in describe_linux(snap):
            print(line)
        return 0
    data = sensors.read_file()
    if data is None:
        installed = sensors.Tasks().installed()
        now = ("missing", sensors.SETUP_HINT, None) if not installed else ("off", "Vantage isn't running it", None)
    elif abs(time.time() - data["time"]) > sensors.STALE:
        now = ("off", "no fresh readings (Vantage runs the reader while it is open)", None)
    elif data.get("state") == "running":
        now = ("on", "; ".join(map(str, data.get("errors") or [])), sensors.parse(data))
    else:
        now = (str(data.get("state")), "; ".join(map(str, data.get("errors") or [])), None)
    for line in describe(snap, now):
        print(line)
    return 0
