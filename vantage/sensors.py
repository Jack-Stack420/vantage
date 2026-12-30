"""Temperatures, fans, power and voltages from Vantage's own sensor reader, and its on / off switch.
(From an earlier monitor, renamed; Vantage never reads another program's reader or files.)

The reader (tools\\sensor-reader.ps1, installed by tools\\setup-vantage.ps1) runs elevated from the
scheduled task TASK and writes FILE once a second. Vantage only runs or ends that task by its fixed name,
without a shell, and reads the file. Nothing here changes any hardware setting.

While on, Vantage holds the mutex WANT. The reader stops by itself a few seconds after nobody holds it,
so a Vantage that crashed or was ended never leaves the reader running.

States: "off", "starting", "on" (detail: what the reader couldn't read), "missing" (not set up),
"error" (detail: why). A reading older than STALE seconds is never shown.

Only model and chip names are taken from the file: memory sticks and drives are known by their
slot and drive number, so nothing like a serial number can get through.
"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time

if sys.platform == "win32":  # nothing here runs on Linux; the shared modules only read its names
    import win32api
    import win32event

from . import names

TASK = "Vantage-Sensors"
WANT = r"Local\Vantage-Sensors-Want"  # held while Vantage wants readings (also in sensor-reader.ps1)
CODE_DIR = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Vantage")
DATA_DIR = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Vantage")
FILE = os.path.join(DATA_DIR, "sensors.json")
READER = os.path.join(CODE_DIR, "sensor-reader.ps1")
SCHTASKS = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "schtasks.exe")
STALE = 5.0  # seconds
START_WAIT = 20.0  # for the first reading after switching on (the library takes a few seconds to start)
NO_READINGS = "No readings from the sensor reader. Restart Vantage to try again."
SETUP_HINT = "Run tools\\setup-vantage.ps1 once in an admin PowerShell, then restart Vantage."


class Tasks:
    """The scheduled task. run() and end() return None, or what went wrong."""

    def __init__(self, task=TASK, reader=READER):
        self.task, self.reader = task, reader

    def _call(self, verb):
        try:
            done = subprocess.run([SCHTASKS, verb, "/tn", self.task], capture_output=True, text=True,
                                  errors="replace", timeout=10,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as e:
            return f"schtasks {verb}: {type(e).__name__}"
        if done.returncode:
            return (done.stderr or done.stdout).strip() or f"schtasks {verb} failed ({done.returncode})"
        return None

    def installed(self):
        return os.path.isfile(self.reader) and self._call("/query") is None

    def run(self):
        return self._call("/run")

    def end(self):
        return self._call("/end")


class Want:
    """The mutex that keeps the reader running. hold() and release() may be called any number of times."""

    def __init__(self, name=WANT):
        self.name, self.handle = name, None

    def hold(self):
        if self.handle is None:
            self.handle = win32event.CreateMutex(None, False, self.name)

    def release(self):
        if self.handle is not None:
            win32api.CloseHandle(self.handle)
            self.handle = None


class SensorSwitch:
    """set() and status() are for any thread; poll() is called by the thread that samples.
    The task is run and ended on a worker thread, in the order asked."""

    def __init__(self, path=FILE, tasks=None, want=None, clock=time.time):
        self.path, self.tasks, self.clock = path, tasks or Tasks(), clock
        self.want = want or Want()
        self.lock = threading.Lock()
        self.on = False
        self._since = 0.0
        self._asked = 0  # goes up at every change, so a late answer to an earlier one is dropped
        self._status = ("off", "")
        self._failed = None  # (state, detail) from running the task
        self._data = None  # the last file that could be read
        self._jobs = queue.Queue()
        self._worker = threading.Thread(target=self._work, daemon=True)
        self._worker.start()

    # ---- the switch
    def set(self, on):
        with self.lock:
            self.on = bool(on)
            self._asked += 1
            self._since = self.clock()
            self._failed = self._data = None
            self._status = ("starting" if on else "off", "")
            if self.on:
                self.want.hold()  # before the task runs, so the reader sees it at once
            else:
                self.want.release()
            self._jobs.put((self.on, self._asked))

    def status(self):
        with self.lock:
            return self._status

    def close(self):
        """As Vantage quits: end the reader if it is on, and wait for that."""
        with self.lock:
            if self.on:
                self.on = False
                self.want.release()
                self._jobs.put((False, self._asked))
            self._jobs.put(None)
        self._worker.join(timeout=15)

    def _work(self):
        while True:
            job = self._jobs.get()
            if job is None:
                return
            on, asked = job
            try:
                if not self.tasks.installed():
                    failed = ("missing", SETUP_HINT) if on else None
                else:
                    problem = self.tasks.run() if on else self.tasks.end()
                    failed = ("error", problem) if on and problem else None
            except Exception as e:  # the switch must keep working
                failed = ("error", f"{type(e).__name__}: {e}") if on else None
            with self.lock:
                if failed and asked == self._asked:
                    self._failed = self._status = failed

    # ---- the readings
    def poll(self, now=None):
        """The reading to show (see parse), or None; brings status() up to date."""
        now = self.clock() if now is None else now
        with self.lock:
            on, since, failed, asked = self.on, self._since, self._failed, self._asked
        if not on or failed:
            return None
        data = read_file(self.path)
        if data is None:
            data = self._data  # being replaced this instant, or gone: its time tells how old it is
        else:
            self._data = data
        reading, status = None, None
        if data and abs(now - data["time"]) <= STALE and data["time"] >= since - STALE:
            if data.get("state") == "running":
                try:
                    reading = parse(data)
                    status = ("on", "; ".join(str(e) for e in data.get("errors") or []))
                except (KeyError, TypeError, ValueError, AttributeError):
                    status = ("error", "sensors.json isn't in the expected form; run the setup script again.")
            elif data.get("state") == "error":
                status = ("error", "; ".join(str(e) for e in data.get("errors") or []) or "the reader failed")
        if status is None:
            status = ("starting", "") if now - since < START_WAIT else ("error", NO_READINGS)
        with self.lock:
            if asked != self._asked or self._failed:  # switched, or running the task failed, meanwhile
                return None
            self._status = status
        return reading


def read_file(path=FILE):
    """The reader's file as a dict with a numeric "time", or None if it can't be read this instant."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        data["time"] + 0
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


DRIVE_SENSORS = {"Life": "life", "Power On Hours": "hours", "Power On Count": "cycles",
                 "Data Written": "written", "Data Read": "read"}
SECTOR = 512  # attributes 241 / 242 of a hard disk count sectors of this size
GIB = 1024 ** 3


def _drive_values(sensors, health):
    """{"life": %, "hours", "cycles", "written" / "read": bytes, "health"}, None where the drive gives none.
    The library's "Data Written" / "Data Read" are GiB (it labels them GB); a hard disk's come from its
    sector counts."""
    out = dict.fromkeys(DRIVE_SENSORS.values())
    for what, name, value in sensors:
        if name in DRIVE_SENSORS and value is not None and value >= 0:
            key = DRIVE_SENSORS[name]
            out[key] = value * GIB if what == "Data" and key in ("written", "read") else value  # GiB; hours stay hours
    if health and not health["ssd"]:
        for key, attribute in (("written", 241), ("read", 242)):
            if out[key] is None and health["raw"].get(attribute) is not None:
                out[key] = health["raw"][attribute] * SECTOR
    out["health"] = health
    return out


def _health(health):
    """{"status", "ssd", "nvme", "raw": {attribute number: raw value}} or None (no SMART data)."""
    if not isinstance(health, dict):
        return None
    raw = {}
    for k, v in (health.get("raw") or {}).items():
        if str(k).isdigit() and _number(v) is not None:
            raw[int(k)] = v
    return {"status": str(health.get("status") or "")[:20], "ssd": bool(health.get("ssd")),
            "nvme": bool(health.get("nvme")), "raw": raw}


AMD_PACKAGE = ("Core (Tdie)", "Core (Tctl/Tdie)", "Core (Tctl)")  # the library gives a processor one or two of them


def parse(data):
    """{"cpu": {"package", "hottest", "power", "cores_power" (°C and W), "vcore" (V), "cores": [("P1", °C)]},
    "board": model, "chip": name, "temps" / "fans" / "volts": [(name, value)] from the board's chip,
    "dimms": [(slot number, °C)], "drives": {drive number: {"temp": °C, "age": seconds or None, "name",
    "life", "hours", "cycles", "written", "read" (bytes) and "health" (see _health)}}}.
    A value that wasn't read is None; a part that wasn't found is empty. AMD processors have other names in the library: their
    "package" is the processor's own temperature (Tdie, or Tctl where it gives only that)."""
    out = {"cpu": {"package": None, "hottest": None, "power": None, "cores_power": None, "vcore": None,
                   "cores": []},
           "board": "", "chip": "", "temps": [], "fans": [], "volts": [], "dimms": [], "drives": {}}
    cpu = out["cpu"]
    for part in data["hardware"]:
        kind, ident = part["type"], part["id"]
        sensors = [(s["type"], str(s["name"])[:40], _number(s["value"])) for s in part["sensors"]]
        if kind == "Cpu":
            ccds, amd = [], {}  # AMD's chiplets and its temperatures for the whole processor
            for what, name, value in sensors:
                core = re.fullmatch(r"(?:(P|E)-)?Core #(\d+)", name)
                if what == "Temperature" and name == "CPU Package":
                    cpu["package"] = value
                elif what == "Temperature" and name == "Core Max":
                    cpu["hottest"] = value
                elif what == "Temperature" and core:
                    cpu["cores"].append((f"{core.group(1) or 'C'}{core.group(2)}", value))
                elif what == "Temperature" and name in AMD_PACKAGE and value and value > 0:
                    amd[name] = value
                elif what == "Temperature" and name == "CPU Cores":  # AMD before Ryzen: one temperature
                    cpu["package"] = value if value and value > 0 else None
                elif what == "Temperature" and name == "CCDs Max (Tdie)":
                    cpu["hottest"] = value
                elif what == "Temperature" and re.fullmatch(r"CCD\d+ \(Tdie\)", name):
                    ccds.append((name.split(" ")[0], value))
                elif what == "Power" and name in ("CPU Package", "Package"):
                    cpu["power"] = value
                elif what == "Power" and name == "CPU Cores":
                    cpu["cores_power"] = value
                elif what == "Voltage" and name in ("CPU Core", "Core (SVI2 TFN)"):
                    cpu["vcore"] = value
            cpu["cores"] += ccds
            if cpu["package"] is None:
                cpu["package"] = next((amd[name] for name in AMD_PACKAGE if name in amd), None)
        elif kind == "Motherboard":
            out["board"] = names.board(str(part["name"])[:60])
        elif kind == "SuperIO":
            out["chip"] = str(part["name"])[:40]
            for what, key in (("Temperature", "temps"), ("Fan", "fans"), ("Voltage", "volts")):
                out[key] += [(name, value) for w, name, value in sensors if w == what]
        elif ident.startswith("/memory/dimm/"):
            temp = next((v for w, name, v in sensors if w == "Temperature" and name.startswith("DIMM #")), None)
            out["dimms"].append((int(ident.rsplit("/", 1)[1]), temp))
        elif kind == "Storage":
            number = int(ident.rsplit("/", 1)[1])
            temp = next((v for w, name, v in sensors
                         if w == "Temperature" and name in ("Temperature", "Composite Temperature")), None)
            read = _number(part.get("read"))
            out["drives"][number] = {"temp": temp if temp and temp > 0 else None,  # 0 means unknown
                                     "age": None if read is None else max(0.0, data["time"] - read),
                                     "name": str(part.get("name") or "").strip()[:60],
                                     **_drive_values(sensors, _health(part.get("health")))}
    return out
