"""Step 2: readers. NVML (Get calls only), Windows counters, the sensor switch and file, the core's
"readings", the reader and setup scripts, and running next to another sensor reader.

    python tests\\test_step2.py            everything except --live (about 25 s)
    python tests\\test_step2.py --quick    no PowerShell runs, no real NVML / Windows reads
    python tests\\test_step2.py --live     only the side-by-side check of two real readers (about 1 min).
                                          Needs tools\\setup-vantage.ps1 done, another reader running that
                                          writes the same sensors.json format, its file's path in the
                                          environment variable VANTAGE_OTHER_READER, and no Vantage running the sensor reader. No admin. It runs the task Vantage-Sensors for
                                          about 40 s and ends it.

Writes only to a temp folder, never to data\\. Nothing here changes a hardware setting; the reader run
by the normal tests is not elevated, so it can't reach the board's chips at all.
"""
import ctypes
import glob
import json
import os
import pickle
import queue
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantage import core, gpu, readers, sensors, settings  # noqa: E402

QUICK = "--quick" in sys.argv
LIVE = "--live" in sys.argv
TOOLS = os.path.join(ROOT, "tools")
READER_PS1 = os.path.join(TOOLS, "sensor-reader.ps1")
SETUP_PS1 = os.path.join(TOOLS, "setup-vantage.ps1")
LHM = glob.glob(os.path.expandvars(
    r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\LibreHardwareMonitor.LibreHardwareMonitor_*"))
LHM = next((p for p in LHM if os.path.isfile(os.path.join(p, "LibreHardwareMonitorLib.dll"))), None)
OTHER_FILE = os.environ.get("VANTAGE_OTHER_READER", "")  # --live only: the other reader's sensors.json


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def mutex_exists(name):
    """True if a mutex of this name exists. Opens it without waiting on it, and closes it at once."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenMutexW.restype = ctypes.c_void_p
    handle = k32.OpenMutexW(0x00100000, False, name)  # SYNCHRONIZE only
    if handle:
        k32.CloseHandle(ctypes.c_void_p(handle))
        return True
    return ctypes.get_last_error() == 5  # access denied: it exists


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


# ------------------------------------------------------------------ NVML
ALLOWED_NVML = re.compile(r"nvml(Init_v2|Shutdown|SystemGetDriverVersion|Device\w*Get\w*)")


class FakeNvmlLib:
    """Answers like nvml.dll; records every function asked for."""

    def __init__(self, fail_init=False, dead=False):
        self.asked = []
        self.fail_init, self.dead = fail_init, dead
        self.values = {"nvmlDeviceGetTemperature": 61, "nvmlDeviceGetPowerUsage": 158_400,
                       "nvmlDeviceGetEnforcedPowerLimit": 160_000, "nvmlDeviceGetFanSpeed": 55,
                       "nvmlDeviceGetCurrentClocksThrottleReasons": 0x4,
                       "nvmlDeviceGetPowerManagementDefaultLimit": 250_000, "nvmlDeviceGetNumFans": 2,
                       "nvmlDeviceGetTemperatureThreshold": 95, "nvmlDeviceGetMaxPcieLinkGeneration": 4,
                       "nvmlDeviceGetMaxPcieLinkWidth": 16, "nvmlDeviceGetCurrPcieLinkGeneration": 1,
                       "nvmlDeviceGetCurrPcieLinkWidth": 16, "nvmlDeviceGetFanSpeed_v2": 55}

    def __getattr__(self, name):
        if not name.startswith("nvml"):
            raise AttributeError(name)

        def call(*args):
            self.asked.append(name)
            if name == "nvmlInit_v2":
                return 9 if self.fail_init else 0
            if name in ("nvmlShutdown", "nvmlDeviceGetHandleByIndex_v2"):
                return 0
            if self.dead:
                return 15  # NVML_ERROR_GPU_IS_LOST
            out = args[-1]._obj if args and hasattr(args[-1], "_obj") else None
            if name == "nvmlDeviceGetName":
                ctypes.memmove(args[1], b"Fake RTX\0", 9)
            elif name == "nvmlSystemGetDriverVersion":
                ctypes.memmove(args[0], b"999.99\0", 7)
            elif name == "nvmlDeviceGetClockInfo":
                out.value = 1800 if args[1] == 0 else 7000
            elif name == "nvmlDeviceGetMaxClockInfo":
                out.value = 2000 if args[1] == 0 else 8000
            elif name == "nvmlDeviceGetUtilizationRates":
                out.gpu, out.memory = 97, 40
            elif name == "nvmlDeviceGetMemoryInfo":
                out.total, out.used, out.free = 8 << 30, 5 << 30, 3 << 30
            elif name == "nvmlDeviceGetPowerManagementLimitConstraints":
                args[1]._obj.value, args[2]._obj.value = 100_000, 250_000
            elif name == "nvmlDeviceGetFanSpeedRPM":
                out.speed = 1500
            elif name in self.values:
                out.value = self.values[name]
            else:
                return 3  # NVML_ERROR_NOT_SUPPORTED
            return 0
        return call


class TestNvml(unittest.TestCase):
    def test_only_get_calls_in_the_code(self):
        """Every NVML function the code can call: a quoted name (called with getattr) or lib.<name>."""
        called = []
        for name in ("gpu.py", "readers.py"):
            text = read(os.path.join(ROOT, "vantage", name))
            found = [a or b for a, b in re.findall(r'"(nvml\w+)"|lib\.(nvml\w+)', text)]
            for function in found:
                self.assertRegex(function, "^" + ALLOWED_NVML.pattern + "$", f"{name}: {function} is not a Get call")
            self.assertNotIn("nvidia-smi", text)
            self.assertNotRegex(text, r"lib\.\w*Set")
            called += found
        self.assertGreater(len(set(called)), 20)

    def test_read_and_details_with_fake_library(self):
        lib = FakeNvmlLib()
        n = gpu.Nvml(library=lib)
        s = n.read()
        self.assertEqual((s["temp"], s["power"], s["limit"], s["gfx"], s["mem"], s["util"]),
                         (61, 158.4, 160.0, 1800, 7000, 97))
        self.assertEqual(s["vram_used"], 5 << 30)
        d = n.details()
        self.assertEqual((d["name"], d["driver"], d["default_limit"], d["min_limit"], d["max_limit"]),
                         ("Fake RTX", "999.99", 250.0, 100.0, 250.0))
        self.assertEqual(d["pcie_max"], (4, 16))
        self.assertEqual(n.fans(2), [(55, 1500), (55, 1500)])
        self.assertEqual(n.link(), (1, 16))
        n.close()
        for name in lib.asked:
            self.assertRegex(name, ALLOWED_NVML)

    def test_no_driver(self):
        with self.assertRaises(gpu.NvmlError):
            gpu.Nvml(path=os.path.join(tempfile.gettempdir(), "no-such-nvml.dll"))
        with self.assertRaises(gpu.NvmlError):
            gpu.Nvml(library=FakeNvmlLib(fail_init=True))

    def test_reason_names(self):
        self.assertEqual(gpu.reason_names(0x4 | 0x40), ["power limit", "hardware thermal slowdown"])
        self.assertEqual(gpu.reason_names(None), [])

    def test_gpu_reader_fails_alone_and_retries(self):
        libs = []

        def open_device():
            if not libs:
                libs.append(None)
                raise gpu.NvmlError("no driver")
            lib = FakeNvmlLib()
            libs.append(lib)
            return gpu.Nvml(library=lib)
        r = readers.GpuReader(open_device)
        r.step(100.0)
        self.assertEqual(r.data()["error"], "no driver")
        r.step(105.0)  # too soon to try again
        self.assertEqual(len(libs), 1)
        r.step(110.0)
        self.assertIsNone(r.data()["error"])
        self.assertEqual(r.data()["latest"]["reason_names"], ["power limit"])
        self.assertFalse(r.data()["latest"]["hardware_slowdown"])
        self.assertEqual(r.data()["detail"]["fan_speeds"], [(55, 1500), (55, 1500)])
        libs[-1].dead = True  # e.g. a driver update
        r.step(111.0)
        self.assertEqual(r.data()["error"], "NVML stopped answering.")
        self.assertIn("nvmlShutdown", libs[-1].asked)

    @unittest.skipIf(QUICK, "--quick")
    def test_real_nvml_once(self):
        """One real read (Get calls only), if this PC has the NVIDIA driver."""
        if not os.path.isfile(gpu.DLL):
            self.skipTest("no nvml.dll")
        n = gpu.Nvml()
        try:
            s, d = n.read(), n.details()
        finally:
            n.close()
        self.assertIsNotNone(s["temp"])
        self.assertTrue(d["name"])


# ------------------------------------------------------------------ Windows
class FakeSource:
    def __init__(self):
        self.rebuilt = 0
        self.closed = False
        self.disks = {0: {"letters": ["C:"], "busy": 3.0, "read": 1000.0, "write": 2000.0}}
        self.net = {"Ethernet": (1_000_000, 50_000), "vEthernet (WSL)": (9, 9)}

    def counters(self):
        return {"perf": 120.0, "base": 3000.0, "cached": 4 << 30, "pagefile_pct": 2.0, "disks": dict(self.disks)}

    def per_thread(self):
        return [10.0, 30.0]

    def performance(self):
        return {"total": 32 << 30, "available": 16 << 30, "commit": 20 << 30, "commit_limit": 40 << 30,
                "processes": 300, "threads": 4000, "handles": 150000}

    def net_counter(self, adapter):
        return self.net.get(adapter)

    def adapters(self):
        return {"Ethernet": (True, 1000), "vEthernet (WSL)": (True, 10000)}

    def volumes(self):
        return {"C:": (500 << 30, 100 << 30)}

    def boot_time(self):
        return 1000.0

    def battery(self):
        return None

    def machine(self):
        return {"kind": "desktop", "cpu": "Example CPU"}

    def cores(self):
        return [("P", 0), ("P", 0)]

    def rebuild(self):
        self.rebuilt += 1

    def close(self):
        self.closed = True


class TestWindows(unittest.TestCase):
    def test_reader_with_fake_source(self):
        src = FakeSource()
        r = readers.WindowsReader(lambda: src)
        r.step(2000.0)
        x = r.data()["latest"]
        self.assertEqual(x["cpu"]["total"], 20.0)
        self.assertEqual(x["cpu"]["clock"], 3600.0)
        self.assertEqual(x["memory"]["used"], 16 << 30)
        self.assertEqual(x["net"], {"adapter": "Ethernet", "down": None, "up": None})  # needs two samples
        self.assertEqual(x["uptime"], 1000.0)
        src.net["Ethernet"] = (1_002_000, 51_000)
        r.step(2002.0)
        x = r.data()["latest"]
        self.assertEqual((x["net"]["down"], x["net"]["up"]), (1000.0, 500.0))
        self.assertEqual(x["volumes"], {"C:": {"total": 500 << 30, "free": 100 << 30}})
        src.disks[1] = {"letters": ["D:"], "busy": 0.0, "read": 0.0, "write": 0.0}
        r.step(2003.0)
        self.assertEqual(src.rebuilt, 1)  # a drive came: counters rebuilt
        r.close()
        self.assertTrue(src.closed)

    def test_pick_adapter(self):
        from vantage.winperf import kinds_from_cores, pick_adapter
        self.assertEqual(pick_adapter({"Wi-Fi": (True, 300), "Ethernet": (True, 1000),
                                       "vEthernet (x)": (True, 1)}), "Ethernet")
        self.assertEqual(pick_adapter({"Wi-Fi": (True, 300), "Ethernet": (False, 0)}), "Wi-Fi")
        self.assertIsNone(pick_adapter({"Loopback Pseudo-Interface 1": (True, 1)}))
        self.assertEqual(kinds_from_cores([(1, [0, 1]), (0, [2]), (0, [3])]),
                         [("P", 0), ("P", 0), ("E", 0), ("E", 1)])

    @unittest.skipIf(QUICK, "--quick")
    def test_real_windows_twice(self):
        from vantage.winperf import WindowsSource
        r = readers.WindowsReader(WindowsSource)
        try:
            r.step(time.time())
            time.sleep(1.0)
            r.step(time.time())
        finally:
            r.close()
        x = r.data()["latest"]
        self.assertGreater(len(x["cpu"]["threads"]), 0)
        self.assertGreater(x["memory"]["total"], 1 << 30)
        self.assertIsNotNone(x["cpu"]["clock"])
        self.assertTrue(x["disks"])
        self.assertNotIn("ip", json.dumps(x).lower().replace("pipe", ""))  # no addresses are read


# ------------------------------------------------------------------ sensors
def sample_file(t, state="running", errors=(), cpu_temp=45.0):
    """In the form sensor-reader.ps1 writes (made-up parts and values, with the serial-free ids it uses)."""
    return {"v": 1, "time": t, "state": state, "errors": list(errors), "hardware": [
        {"type": "Cpu", "name": "Example CPU", "id": "/intelcpu/0", "parent": "", "read": t, "sensors": [
            {"type": "Temperature", "name": "CPU Package", "id": "/intelcpu/0/temperature/0", "value": cpu_temp},
            {"type": "Temperature", "name": "Core Max", "id": "/intelcpu/0/temperature/1", "value": cpu_temp + 3},
            {"type": "Temperature", "name": "P-Core #1", "id": "/intelcpu/0/temperature/2", "value": cpu_temp + 1},
            {"type": "Temperature", "name": "E-Core #2", "id": "/intelcpu/0/temperature/3", "value": None},
            {"type": "Power", "name": "CPU Package", "id": "/intelcpu/0/power/0", "value": 31.5}]},
        {"type": "Motherboard", "name": "Example board", "id": "/motherboard", "parent": "", "read": t,
         "sensors": []},
        {"type": "SuperIO", "name": "Example chip", "id": "/lpc/example/0", "parent": "/motherboard", "read": t,
         "sensors": [{"type": "Temperature", "name": "System #1", "id": "/lpc/example/0/temperature/0", "value": 33},
                     {"type": "Fan", "name": "Fan #1", "id": "/lpc/example/0/fan/0", "value": 900},
                     {"type": "Voltage", "name": "Vcore", "id": "/lpc/example/0/voltage/0", "value": 1.2}]},
        {"type": "Memory", "name": "x", "id": "/memory/dimm/1", "parent": "", "read": t,
         "sensors": [{"type": "Temperature", "name": "DIMM #1", "id": "/memory/dimm/1/temperature/0", "value": 40}]},
        {"type": "Storage", "name": "Example HDD", "id": "/hdd/1", "parent": "", "read": t - 300, "sensors": [
            {"type": "Temperature", "name": "Temperature", "id": "/hdd/1/temperature/0", "value": 35},
            {"type": "Data", "name": "Power On Hours", "id": "/hdd/1/data/0", "value": 1234}],
         "health": {"status": "Good", "ssd": False, "nvme": False, "raw": {"5": 0, "241": 2048}}}]}


class FakeTasks:
    def __init__(self, installed=True, run_problem=None):
        self.is_installed, self.run_problem = installed, run_problem
        self.calls = queue.Queue()

    def installed(self):
        return self.is_installed

    def run(self):
        self.calls.put("run")
        return self.run_problem

    def end(self):
        self.calls.put("end")
        return None


class TestSensors(TempDir):
    def make(self, **kw):
        self.path = os.path.join(self.tmp, "sensors.json")
        self.now = [1000.0]
        self.want_name = rf"Local\VantageTest-{uuid.uuid4().hex}"
        self.tasks = FakeTasks(**kw)
        return sensors.SensorSwitch(self.path, self.tasks, sensors.Want(self.want_name), clock=lambda: self.now[0])

    def write(self, data):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def wait_status(self, s, state):
        end = time.time() + 3
        while time.time() < end and s.status()[0] != state:
            s.poll()
            time.sleep(0.02)
        return s.status()

    def test_on_reading_stale_and_off(self):
        s = self.make()
        self.assertFalse(mutex_exists(self.want_name))
        s.set(True)
        self.assertTrue(mutex_exists(self.want_name), "the want mutex is held while on")
        self.assertEqual(self.tasks.calls.get(timeout=2), "run")
        self.assertIsNone(s.poll())
        self.assertEqual(s.status()[0], "starting")
        self.write(sample_file(1000.5))
        r = s.poll()
        self.assertEqual(r["cpu"]["package"], 45.0)
        self.assertEqual(r["cpu"]["cores"], [("P1", 46.0), ("E2", None)])
        self.assertEqual(r["chip"], "Example chip")
        self.assertEqual(r["dimms"], [(1, 40)])
        self.assertEqual(r["drives"][1]["written"], 2048 * 512)
        self.assertEqual(r["drives"][1]["age"], 300.0)
        self.assertEqual(s.status(), ("on", ""))
        self.now[0] = 1010.0  # the file stopped changing
        self.assertIsNone(s.poll())
        self.assertEqual(s.status(), ("starting", ""))
        self.now[0] = 1030.0
        s.poll()
        self.assertEqual(s.status(), ("error", sensors.NO_READINGS))
        s.set(False)
        self.assertFalse(mutex_exists(self.want_name), "released when switched off")
        self.assertEqual(self.tasks.calls.get(timeout=2), "end")
        s.close()

    def test_close_releases_and_ends(self):
        s = self.make()
        s.set(True)
        self.tasks.calls.get(timeout=2)
        s.close()
        self.assertFalse(mutex_exists(self.want_name))
        self.assertEqual(self.tasks.calls.get(timeout=2), "end")

    def test_not_set_up(self):
        s = self.make(installed=False)
        s.set(True)
        self.assertEqual(self.wait_status(s, "missing"), ("missing", sensors.SETUP_HINT))
        s.close()

    def test_run_fails(self):
        s = self.make(run_problem="Access is denied.")
        s.set(True)
        self.assertEqual(self.wait_status(s, "error"), ("error", "Access is denied."))
        s.close()

    def test_reader_error_and_bad_file(self):
        s = self.make()
        s.set(True)
        self.write(sample_file(1000.0, state="error", errors=["PawnIO not found"]))
        s.poll()
        self.assertEqual(s.status(), ("error", "PawnIO not found"))
        data = sample_file(1000.0)
        del data["hardware"][0]["sensors"]
        self.write(data)
        s.poll()
        self.assertEqual(s.status()[0], "error")
        with open(self.path, "w") as f:
            f.write("{half")
        self.assertIsNone(s.poll())  # being replaced: the last good one is judged by its age
        s.close()

    def test_names_are_vantage_only(self):
        self.assertEqual(sensors.TASK, "Vantage-Sensors")
        for path in (sensors.FILE, sensors.READER, sensors.CODE_DIR, sensors.DATA_DIR):
            self.assertIn(os.sep + "Vantage", path)


# ------------------------------------------------------------------ readers and the core
class FakeSwitch:
    def __init__(self):
        self.on, self.closed = False, False

    def set(self, on):
        self.on = on

    def poll(self, now=None):
        return {"cpu": {"package": 50}} if self.on else None

    def status(self):
        return ("on", "") if self.on else ("off", "")

    def close(self):
        self.closed = True


class BrokenWindows(readers.WindowsReader):
    def __init__(self):
        super().__init__(lambda: None)

    def step(self, t):
        raise OSError("counters broke")


class TestReaders(unittest.TestCase):
    def make(self, windows=None):
        lib = FakeNvmlLib()
        self.switch = FakeSwitch()
        return readers.Readers(gpu=readers.GpuReader(lambda: gpu.Nvml(library=lib)),
                               windows=windows or readers.WindowsReader(FakeSource), switch=self.switch,
                               interval=0.05)

    def test_snapshot_is_plain_data(self):
        r = self.make()
        r.switch.set(True)
        snap = r.step(5000.0)
        json.dumps(snap)
        pickle.dumps(snap)
        self.assertEqual(snap["sensors"]["state"], "on")
        self.assertEqual(snap["gpu"]["latest"]["temp"], 61)
        self.assertEqual(snap["windows"]["latest"]["cpu"]["total"], 20.0)

    def test_one_part_failing_leaves_the_others(self):
        r = self.make(windows=BrokenWindows())
        snap = r.step(5000.0)
        self.assertEqual(snap["windows"]["error"], "OSError: counters broke")
        self.assertIsNone(snap["windows"]["latest"])
        self.assertEqual(snap["gpu"]["latest"]["temp"], 61)

    def test_thread_start_stop(self):
        r = self.make().start()
        self.assertTrue(self.switch.on, "start switches the sensor reader on")
        end = time.time() + 2
        while time.time() < end and r.snapshot() is None:
            time.sleep(0.02)
        self.assertIsNotNone(r.snapshot())
        r.stop()
        self.assertTrue(self.switch.closed, "stop switches it off")
        self.assertFalse(r._thread.is_alive())


class TestCoreReadings(TempDir):
    def test_core_starts_serves_and_stops_readers(self):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from test_step1 import FakeTray, FakeUi
        tray = FakeTray()
        r = TestReaders().make()
        c = core.Core(tray=tray, make_ui=FakeUi, settings_path=os.path.join(self.tmp, "s.json"), readers=r)
        self.assertIsNone(c.handle("readings", ()))  # nothing yet
        t = threading.Thread(target=c.run, kwargs={"show": False})
        t.start()
        end = time.time() + 3
        while time.time() < end and c.handle("readings", ()) is None:
            time.sleep(0.05)
        snap = c.handle("readings", ())
        self.assertEqual(snap["gpu"]["latest"]["temp"], 61)
        c.handle("quit", ())
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertTrue(r.switch.closed)

    def test_selftest_core_never_has_readers(self):
        r = TestReaders().make()
        c = core.Core(selftest=True, settings_path=os.path.join(self.tmp, "s.json"), readers=r)
        self.assertIsNone(c.readers)
        self.assertIsNone(c.handle("readings", ()))
        c.link.close()

    def test_settings_default_on(self):
        self.assertTrue(settings.DEFAULTS["sensors"])


# ------------------------------------------------------------------ the scripts
def code_lines(path):
    """The script without comments (whole-line and trailing)."""
    out = []
    for line in read(path).splitlines():
        if line.lstrip().startswith("#"):
            continue
        out.append(re.sub(r"\s+#\s.*$", "", line))
    return "\n".join(out)


class TestScripts(unittest.TestCase):
    def test_reader_is_read_only_and_offline(self):
        code = code_lines(READER_PS1)
        for bad in (r"\.Control\b", r"SetSoftware", r"SetDefault", r"\.Set[A-Z]\w*\(", r"WebRequest", r"WebClient",
                    r"RestMethod", r"Net\.Sockets", r"https?://", r"Start-Process", r"Invoke-Expression", r"\biex\b",
                    r"Remove-Item", r"Stop-Process"):
            self.assertNotRegex(code, bad, f"sensor-reader.ps1 must not use {bad}")
        self.assertIn("$env:PSModulePath = \"$PSHOME\\Modules\"", code)

    def test_reader_only_looks_at_the_other_files_time(self):
        code = code_lines(READER_PS1)
        uses = re.findall(r".*\$Other\b.*", code)
        self.assertEqual(len(uses), 3, uses)  # the parameter, "none given", and one time stamp
        self.assertIn("[string]$Other = ''", code, "no other reader by default")
        self.assertTrue(any("GetLastWriteTimeUtc($Other)" in u for u in uses))
        self.assertRegex(code, r"\$Out = \"\$env:ProgramData\\Vantage\\sensors\.json\"")

    def test_want_name_matches(self):
        self.assertIn(f"[string]$Want = '{sensors.WANT}'", read(READER_PS1))

    def test_setup_touches_only_vantage(self):
        code = code_lines(SETUP_PS1)
        folders = re.findall(r"\$env:Program(?:Data|Files)\\(\w+)", code)
        self.assertEqual(sorted(set(folders)), ["Vantage", "WindowsPowerShell"], "no other program's folders")
        self.assertIn("$TASK = 'Vantage-Sensors'", code)
        self.assertIn('$CODE = "$env:ProgramFiles\\Vantage"', code)
        self.assertIn('$DATA = "$env:ProgramData\\Vantage"', code)
        self.assertIn("#Requires -RunAsAdministrator", read(SETUP_PS1))
        self.assertNotRegex(code, r"Start-ScheduledTask|schtasks|https?://|nvidia-smi|powercfg")
        # every task call names $TASK (or, from step 7, a loop over exactly $TASK and $FPS_TASK), every process it
        # ends is matched on Vantage's own path
        self.assertIn("$FPS_TASK = 'Vantage-FPS'", code)
        loops = re.findall(r"foreach \(\$name in ([^)]*)\)", code)
        self.assertTrue(loops and all(x == "$TASK, $FPS_TASK" for x in loops), loops)
        self.assertRegex(code, r"\$tasks = @\(@\(\$TASK, [^\n]*\n\s*@\(\$FPS_TASK, ")
        for call in re.findall(r"(?:Stop|Unregister|Get|Register)-ScheduledTask\b[^\n]*", code):
            self.assertTrue("$TASK" in call or "-TaskName $name" in call or "-TaskName $t[0]" in call, call)
        self.assertIn("$mine = \"*`\"$CODE\\sensor-reader.ps1`\"*\", \"*`\"$CODE\\fps-reader.ps1`\"*\"", code)
        self.assertNotRegex(code, r"Remove-Item[^\n]*\$(?!path\b)")  # only the two checked folders

    def test_scripts_parse(self):
        if QUICK:
            self.skipTest("--quick")
        files = ", ".join(f"'{f}'" for f in (READER_PS1, SETUP_PS1))
        cmd = (f"$n = 0; foreach ($f in @({files})) {{ $e = $null; "
               "[void][Management.Automation.Language.Parser]::ParseFile($f, [ref]$null, [ref]$e); $n += $e.Count }; $n")
        done = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(done.stdout.strip(), "0", done.stdout + done.stderr)


@unittest.skipIf(QUICK or LHM is None, "--quick, or LibreHardwareMonitor isn't installed")
class TestReaderScript(TempDir):
    """The real script with the real library, NOT elevated: it can't reach the board's chips, drives or
    memory sticks without admin, so this tests the script itself (file, stopping, timing), not the sensors."""

    def run_reader(self, want, *extra, wait=True):
        self.out = os.path.join(self.tmp, "sensors.json")
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", READER_PS1,
               "-Lib", LHM, "-Out", self.out, "-Want", want, *extra]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if wait:
            p.wait(90)
        return p

    def test_without_want_it_stops_before_loading(self):
        start = time.time()
        p = self.run_reader(rf"Local\VantageTest-{uuid.uuid4().hex}", "-FirstWant", "1",
                            "-Other", os.path.join(self.tmp, "none.json"))
        self.assertEqual(p.returncode, 0, p.stdout.read())
        self.assertLess(time.time() - start, 15)
        data = sensors.read_file(self.out)
        self.assertEqual(data["state"], "stopped")
        self.assertEqual(data["hardware"], [])

    def test_runs_while_wanted_staggers_and_stops(self):
        want = sensors.Want(rf"Local\VantageTest-{uuid.uuid4().hex}")
        want.hold()
        other = os.path.join(self.tmp, "other.json")
        with open(other, "w") as f:
            f.write("{}")
        quit_other = threading.Event()

        def other_reader():
            """Pretends to be another reader: writes its file at .000 of every second."""
            while not quit_other.is_set():
                time.sleep(1 - time.time() % 1)
                os.utime(other)
        threading.Thread(target=other_reader, daemon=True).start()
        try:
            p = self.run_reader(want.name, "-Other", other, wait=False)
            writes, last, end = [], None, time.time() + 40
            while time.time() < end and len(writes) < 8 and p.poll() is None:
                try:
                    m = os.stat(self.out).st_mtime
                    if m != last:
                        last = m
                        data = sensors.read_file(self.out)
                        if data and data["state"] == "running":
                            writes.append(m)
                except OSError:
                    pass
                time.sleep(0.01)
            self.assertGreaterEqual(len(writes), 8, "it writes once a second while wanted")
            gaps = [b - a for a, b in zip(writes, writes[1:])]
            # the first pass after start moves to ~0.5 s after the other reader's write, so that one gap may be shorter
            self.assertTrue(0.4 < gaps[0] < 1.6 and all(0.6 < g < 1.6 for g in gaps[1:]), gaps)
            # after settling, each pass starts ~0.5 s after the other reader's write (and writes a little later)
            phases = [m % 1 for m in writes[3:]]
            self.assertTrue(all(0.45 < ph < 0.9 for ph in phases), phases)
            want.release()
            p.wait(20)
            self.assertEqual(p.returncode, 0)
            self.assertEqual(sensors.read_file(self.out)["state"], "stopped", "it stops once not wanted")
        finally:
            quit_other.set()
            want.release()
            if p.poll() is None:
                p.kill()


# ------------------------------------------------------------------ side by side (after setup)
@unittest.skipUnless(LIVE, "--live")
class TestLiveSideBySide(unittest.TestCase):
    """Vantage's real reader (elevated, from its task) next to another real reader (VANTAGE_OTHER_READER)."""

    SECONDS = 30

    def test_side_by_side(self):
        if not sensors.Tasks().installed():
            self.fail("Vantage-Sensors is not set up: run tools\\setup-vantage.ps1 in an admin PowerShell first.")
        if mutex_exists(sensors.WANT):  # a Vantage (step 2 or later) is running the reader itself
            self.fail("Vantage is running its sensor reader: quit it (tray icon > Quit) and run this again.")
        if not OTHER_FILE:
            self.fail("Set VANTAGE_OTHER_READER to the other reader's sensors.json, then run this again.")
        before = sensors.read_file(OTHER_FILE)
        if not before or abs(time.time() - before["time"]) > sensors.STALE or before.get("state") != "running":
            self.fail("The other sensor reader isn't running: switch it on, then run this again.")
        print("\nThe other reader is running. Taking 10 s of its readings alone ...", flush=True)
        alone = self.collect([OTHER_FILE], 10)[OTHER_FILE]

        want = sensors.Want()
        tasks = sensors.Tasks()
        want.hold()
        try:
            self.assertIsNone(tasks.run())
            print("Started Vantage-Sensors; waiting for its first readings ...", flush=True)
            end = time.time() + 30
            while time.time() < end:
                data = sensors.read_file()
                if data and data.get("state") == "running" and abs(time.time() - data["time"]) < 2:
                    break
                time.sleep(0.25)
            else:
                self.fail(f"no readings from Vantage's reader within 30 s: {sensors.read_file()}")
            print(f"Both running. Comparing for {self.SECONDS} s ...", flush=True)
            both = self.collect([sensors.FILE, OTHER_FILE], self.SECONDS)
            bus = {n: mutex_exists(n) for n in (r"Global\Access_ISABUS.HTP.Method", r"Global\Access_SMBUS.HTP.Method",
                                                 r"Global\Access_PCI")}
        finally:
            want.release()
            tasks.end()
        time.sleep(5)
        after_v, after_p = sensors.read_file(), sensors.read_file(OTHER_FILE)
        self.report(alone, both, bus, after_v, after_p)

    @staticmethod
    def collect(paths, seconds):
        """{path: [file, ...]}, each distinct write once."""
        found = {p: [] for p in paths}
        end = time.time() + seconds
        while time.time() < end:
            for p in paths:
                data = sensors.read_file(p)
                if data and data.get("state") == "running" and (not found[p] or found[p][-1]["time"] != data["time"]):
                    data["_seen"] = time.time()
                    found[p].append(data)
            time.sleep(0.05)
        return found

    @staticmethod
    def values(files):
        """{sensor id: [value per file]} and {sensor id: type}."""
        out, kinds = {}, {}
        for f in files:
            for part in f["hardware"]:
                for s in part["sensors"]:
                    out.setdefault(s["id"], []).append(s["value"])
                    kinds[s["id"]] = s["type"]
        return out, kinds

    def report(self, alone, both, bus, after_v, after_p):
        v, p = both[sensors.FILE], both[OTHER_FILE]
        problems = []

        def check(ok, text):
            print(("  ok    " if ok else "  FAIL  ") + text)
            if not ok:
                problems.append(text)

        need = self.SECONDS * 0.8
        check(len(v) >= need, f"Vantage's reader wrote {len(v)} times in {self.SECONDS} s")
        check(len(p) >= need, f"The other reader kept writing: {len(p)} times in {self.SECONDS} s")
        errors_v = sorted({e for f in v for e in f["errors"]})
        errors_p = sorted({e for f in p for e in f["errors"]} - {e for f in alone for e in f["errors"]})
        check(not errors_v, f"no errors from Vantage's reader {errors_v or ''}")
        check(not errors_p, f"no new errors from the other reader {errors_p or ''}")
        ids_v = {part["id"] for f in v for part in f["hardware"]}
        ids_p = {part["id"] for f in p for part in f["hardware"]}
        check(ids_v == ids_p, f"both see the same {len(ids_v)} parts {sorted(ids_v ^ ids_p) or ''}")

        base, kinds = self.values(alone)
        vv, _ = self.values(v)
        pv, _ = self.values(p)
        # a sensor that always had a value before should not lose it now (a reader timing out on a bus);
        # at most 2 % of those values may be missing
        steady = [i for i, vals in base.items() if vals and all(x is not None for x in vals)]
        lost_v = {i: vv.get(i, []).count(None) for i in steady if vv.get(i, []).count(None)}
        lost_p = {i: pv.get(i, []).count(None) for i in steady if pv.get(i, []).count(None)}
        check(sum(lost_v.values()) <= 0.02 * len(v) * len(steady),
              f"Vantage's readings were complete ({sum(lost_v.values())} missing values) {lost_v or ''}")
        check(sum(lost_p.values()) <= 0.02 * len(p) * len(steady),
              f"The other reader's readings stayed complete ({sum(lost_p.values())} missing values) {lost_p or ''}")

        # garbage check: interleaved questions to a chip would give wild values
        limits = {"Temperature": (-5, 125), "Fan": (0, 12000), "Voltage": (-0.5, 20), "Control": (0, 100.5),
                  "Power": (0, 1000)}
        wild = []
        for name, vals in (("Vantage", vv), ("other", pv)):
            for i, xs in vals.items():
                low, high = limits.get(kinds.get(i), (None, None))
                if low is not None:
                    wild += [f"{name} {i}={x}" for x in xs if x is not None and not low <= x <= high]
        check(not wild, f"every value in range {wild[:5] or ''}")
        diffs = {}
        for i, kind in kinds.items():
            if kind == "Temperature" and vv.get(i) and pv.get(i):
                a = [x for x in vv[i] if x is not None]
                b = [x for x in pv[i] if x is not None]
                if a and b:
                    diffs[i] = abs(statistics.median(a) - statistics.median(b))
        worst = max(diffs.items(), key=lambda kv: kv[1], default=(None, 0))
        check(worst[1] <= 3.0, f"the two agree on {len(diffs)} temperatures (largest median difference "
                               f"{worst[1]:.1f} °C{', ' + worst[0] if worst[0] else ''})")

        # (the installed reader runs once a second on its own clock: it is given no -Other, so no phase check here;
        # the staggering itself is tested with a fake other reader in TestReaderScript)
        check(all(bus.values()), "the shared bus locks exist: "
                                 + ", ".join(f"{n.split(chr(92))[1]} {'yes' if ok else 'no'}" for n, ok in bus.items()))
        stopped = after_v is None or after_v.get("state") != "running" or time.time() - after_v["time"] > 3
        check(stopped, "Vantage's reader stopped when released")
        check(bool(after_p) and after_p.get("state") == "running" and time.time() - after_p["time"] < 3,
              "the other reader is still running afterwards")
        self.assertEqual(problems, [])


if __name__ == "__main__":
    argv = [a for a in sys.argv if a not in ("--quick", "--live")]
    if LIVE:
        argv += ["TestLiveSideBySide"]
    unittest.main(argv=argv, verbosity=1)
