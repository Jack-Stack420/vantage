"""Step 22: temperatures, fans and graphics cards on Linux (vantage/linux: hwmon.py, gpus.py, amd.py).

    python tests/test_step22.py [--quick]     (nothing here is slow; --quick changes nothing)

Made-up /sys and /proc folders for an Intel laptop with a second (NVIDIA) card, AMD chips with built-in graphics, an AMD card,
an Intel card and a computer with no graphics card; a made-up NVIDIA library. The classes marked LINUX run on Linux only.
"""
import ctypes
import os
import re
import struct
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import vantage  # noqa: E402
from vantage import hardware, history, readers, store  # noqa: E402
from vantage.linux import amd  # noqa: E402
if vantage.LINUX:
    from vantage.linux import app, gpus, hwmon  # noqa: E402

LINUX = unittest.skipUnless(vantage.LINUX, "Linux only")
GB = 1024 ** 3


# ---------------------------------------------------------------- made-up computers
def put(root, path, text):
    path = os.path.join(root, *path.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(text, bytes) else "w") as f:
        f.write(text)


def link(root, path, to):
    path = os.path.join(root, *path.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    os.symlink(os.path.join(root, *to.split("/")), path)


def chip(root, number, name, device, **files):
    """An hwmon folder of `device` (a path under sys/devices), linked from class/hwmon as the kernel does."""
    folder = f"sys/devices/{device}/hwmon/hwmon{number}"
    put(root, f"{folder}/name", name + "\n")
    for file, value in files.items():
        put(root, f"{folder}/{file}", f"{value}\n")
    link(root, f"{folder}/device", f"sys/devices/{device}")
    link(root, f"sys/class/hwmon/hwmon{number}", folder)


def card(root, bus, vendor, device, driver, node=None, **files):
    folder = f"sys/devices/pci/{bus}"
    for file, value in dict(vendor=vendor, device=device, revision="0x00", **{"class": "0x030000"}, **files).items():
        put(root, f"{folder}/{file.replace('__', '/')}", value if isinstance(value, bytes) else f"{value}\n")
    os.makedirs(os.path.join(root, "sys/drivers", driver), exist_ok=True)
    link(root, f"{folder}/driver", f"sys/drivers/{driver}")
    link(root, f"sys/bus/pci/devices/{bus}", folder)
    if node is not None:
        link(root, f"{folder}/drm/card{node}/device", folder)
        link(root, f"sys/class/drm/card{node}", f"{folder}/drm/card{node}")


def cpus(root, cores, threads=1):
    for n in range(cores * threads):
        put(root, f"sys/devices/system/cpu/cpu{n}/topology/core_id", f"{n % cores}\n")
        put(root, f"sys/devices/system/cpu/cpu{n}/topology/physical_package_id", "0\n")


def drive(root, name, device, model="Made-up drive", rotational=0):
    put(root, f"sys/devices/{device}/model", model + "  \n")
    put(root, f"sys/block/{name}/queue/rotational", f"{rotational}\n")
    link(root, f"sys/block/{name}/device", f"sys/devices/{device}")


def bare(root):
    """No sensors and no graphics card."""
    put(root, "proc/diskstats", "")
    cpus(root, 2)
    os.makedirs(os.path.join(root, "sys/class/hwmon"))


def intel_laptop(root):
    """P and E cores, i915 built-in graphics, an NVIDIA card, an NVMe and a hard disk, a battery, a dell fan."""
    cpus(root, 4)
    put(root, "sys/devices/cpu_core/cpus", "0-1\n")
    put(root, "sys/devices/cpu_atom/cpus", "2-3\n")
    chip(root, 5, "coretemp", "platform/coretemp.0", temp1_input=61000, temp1_label="Package id 0", temp2_input=60000, temp2_label="Core 0",
         temp3_input=58000, temp3_label="Core 1", temp4_input=55000, temp4_label="Core 2", temp5_input=54000, temp5_label="Core 3")
    chip(root, 1, "dell_smm", "platform/dell", fan1_input=2400, fan1_label="CPU Fan", fan2_input=0, fan2_label="Video Fan",
         temp1_input=59000, temp1_label="CPU", temp2_input=0, temp2_label="Other")
    chip(root, 0, "nvme", "pci/nvme/nvme0", temp1_input=41850, temp1_label="Composite", temp2_input=50850, temp2_label="Sensor 1")
    chip(root, 2, "drivetemp", "pci/ata1/0:0:0:0", temp1_input=35000)
    chip(root, 3, "BAT0", "acpi/power_supply/BAT0", in0_input=12100, power1_input=8500000)
    put(root, "sys/devices/acpi/power_supply/BAT0/type", "Battery\n")
    chip(root, 4, "hidpp_battery_0", "usb/power_supply/hidpp_battery_0", in0_input=3900)
    put(root, "sys/devices/usb/power_supply/hidpp_battery_0/type", "Battery\n")
    put(root, "sys/devices/usb/power_supply/hidpp_battery_0/scope", "Device\n")
    chip(root, 6, "jc42", "i2c/0-0019", temp1_input=38500)
    chip(root, 7, "iwlwifi_1", "pci/wifi/ieee80211/phy0", temp1_input=47000)
    drive(root, "nvme0n1", "pci/nvme/nvme0")
    drive(root, "sda", "pci/ata1/0:0:0:0", rotational=1)
    disk_io(root, 100)
    put(root, "sys/class/powercap/intel-rapl:0/name", "package-0\n")
    put(root, "sys/class/powercap/intel-rapl:0/energy_uj", "1000000\n")
    card(root, "0000:00:02.0", "0x8086", "0x46a6", "i915", node=1)
    put(root, "sys/devices/pci/0000:00:02.0/drm/card1/gt_act_freq_mhz", "650\n")
    put(root, "sys/devices/pci/0000:00:02.0/drm/card1/gt_RP0_freq_mhz", "1400\n")
    client(root, 1000)
    card(root, "0000:01:00.0", "0x10de", "0x28e0", "nvidia", node=0, power__runtime_status="active")


def disk_io(root, sectors):
    put(root, "proc/diskstats", f"8 0 sda 1 0 {sectors} 0 1 0 5 0 0 1 0\n259 0 nvme0n1 1 0 7 0 1 0 5 0 0 1 0\n")


def client(root, busy_ms, pid=200, fd=5, number=9, bus="0000:00:02.0"):
    """A program using the Intel card."""
    path = os.path.join(root, f"proc/{pid}/fd/{fd}")
    if not os.path.islink(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.symlink("/dev/dri/renderD128", path)
    put(root, f"proc/{pid}/fdinfo/{fd}", f"pos:\t0\ndrm-driver:\ti915\ndrm-client-id:\t{number}\ndrm-pdev:\t{bus}\n"
        f"drm-engine-render:\t{busy_ms * 1_000_000} ns\ndrm-engine-video:\t0 ns\ndrm-engine-capacity-video:\t2\n")


def metrics3(temps, clocks, power=1500, mem=1000):
    """gpu_metrics v3.0. temps in °C, one per place, clocks 0 where the core is switched off."""
    data = bytearray(264)
    struct.pack_into("<HBB", data, 0, 264, 3, 0)
    struct.pack_into("<16H", data, 8, *[int(t * 100) for t in temps] + [0] * (16 - len(temps)))
    struct.pack_into("<I", data, 124, power)
    struct.pack_into("<H", data, 186, mem)
    struct.pack_into("<16H", data, 190, *clocks + [0] * (16 - len(clocks)))
    return bytes(data)


def amd_laptop(root, metrics=None):
    """A chip with built-in graphics; 4 cores, in a design with places for 6."""
    cpus(root, 4, threads=2)
    put(root, "proc/cpuinfo", "processor : 0\nmodel name\t: AMD Ryzen 9 0000 w/ Radeon 000M\n")
    put(root, "proc/diskstats", "")
    chip(root, 3, "k10temp", "pci/0000:00:18.3", temp1_input=52125, temp1_label="Tctl")
    card(root, "0000:c1:00.0", "0x1002", "0xfff0", "amdgpu", node=1, gpu_busy_percent=12, mem_info_vram_total=2 * GB, mem_info_vram_used=GB,
         mem_info_gtt_total=8 * GB, mem_info_gtt_used=GB // 2, pp_dpm_sclk="0: 600Mhz *\n1: 2800Mhz", pp_dpm_mclk="0: 1000Mhz\n1: 2400Mhz",
         gpu_metrics=metrics or metrics3([50, 49, 48, 47, 46, 51], [3000, 0, 2000, 2000, 0, 1500]))
    chip(root, 9, "amdgpu", "pci/0000:c1:00.0", temp1_input=48000, temp1_label="edge", power1_input=15000000, power1_label="PPT",
         freq1_input=1200000000, freq1_label="sclk", in0_input=0, in0_label="vddgfx", in1_input=0, in1_label="vddnb")
    chip(root, 4, "thinkpad", "platform/thinkpad_hwmon", fan1_input=0, fan2_input=0, temp1_input=52000, temp1_label="CPU",
         temp4_input=0, temp5_input=33000)
    chip(root, 5, "acpi_fan", "platform/PNP0C0B:00", fan1_input=0)


def amd_card(root, bus="0000:03:00.0", node=0, number=8):
    card(root, bus, "0x1002", "0x744c", "amdgpu", node=node, gpu_busy_percent=80, mem_info_vram_total=16 * GB, mem_info_vram_used=4 * GB,
         mem_busy_percent=30, pp_dpm_sclk="0: 500Mhz\n1: 2500Mhz *", current_link_speed="16.0 GT/s PCIe", current_link_width=8,
         max_link_speed="16.0 GT/s PCIe", max_link_width=16)
    chip(root, number, "amdgpu", f"pci/{bus}", temp1_input=65000, temp1_label="edge", temp2_input=80000, temp2_label="junction",
         temp3_input=70000, temp3_label="mem", power1_average=200000000, power1_cap=300000000, power1_cap_default=300000000,
         freq1_input=2400000000, freq1_label="sclk", freq2_input=1250000000, freq2_label="mclk", fan1_input=1500, pwm1=102,
         in0_input=950, in0_label="vddgfx")


class FakeNvml:
    """libnvidia-ml.so.1 with one card per PCI address asked for. Records what was called."""

    def __init__(self):
        self.asked = []

    def __getattr__(self, name):
        if not name.startswith("nvml"):
            raise AttributeError(name)

        def call(*args):
            self.asked.append((name, *[a for a in args if isinstance(a, bytes)]))
            if name in ("nvmlInit_v2", "nvmlShutdown", "nvmlDeviceGetHandleByPciBusId_v2"):
                return 0
            out = args[-1]._obj if args and hasattr(args[-1], "_obj") else None
            if name == "nvmlDeviceGetName":
                ctypes.memmove(args[1], b"Made-up RTX\0", 12)
            elif name == "nvmlDeviceGetTemperature":
                out.value = 57
            elif name == "nvmlDeviceGetPowerUsage":
                out.value = 45_500
            elif name == "nvmlDeviceGetUtilizationRates":
                out.gpu = 33
            elif name == "nvmlDeviceGetMemoryInfo":
                out.total, out.used = 8 * GB, 2 * GB
            elif name == "nvmlDeviceGetCurrentClocksThrottleReasons":
                out.value = 0x4
            else:
                return 3  # not supported
            return 0
        return call


class Computer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.now = tmp.name, 100.0

    def make(self, *builders):
        for build in builders:
            build(self.root)

    def sensors(self):
        return hwmon.Sensors(self.root + "/sys", self.root + "/proc", clock=lambda: self.now)

    def cards(self, library=None):
        return gpus.Cards(self.root + "/sys", self.root + "/proc", clock=lambda: self.now, library=library)

    def put(self, path, value):
        put(self.root, path, value if isinstance(value, bytes) else f"{value}\n")

    def snapshot(self, s, c):
        c.step(self.now)
        reading = s.poll()
        state, detail = s.status()
        return {"t": self.now, "gpu": c.data(), "windows": {"latest": None, "error": None}, "game": None,
                "sensors": {"state": state, "detail": detail, "reading": reading}}


# ---------------------------------------------------------------- temperatures and fans
@LINUX
class TestSensors(Computer):
    def test_intel(self):
        self.make(intel_laptop)
        s = self.sensors()
        r = s.poll()
        self.assertEqual(s.status(), ("on", ""))
        self.assertEqual((r["cpu"]["package"], r["cpu"]["hottest"]), (61, 60))
        self.assertEqual(r["cpu"]["cores"], [("P1", 60), ("P2", 58), ("E1", 55), ("E2", 54)])
        self.assertEqual(r["fans"], [("CPU Fan", 2400), ("Video Fan", 0)])
        self.assertEqual(r["sure_fans"], ["CPU Fan"])
        self.assertEqual(r["temps"], [("Dell CPU", 59), ("Wi-Fi", 47)], "the 0 of a sensor that isn't there is left out")
        self.assertEqual(r["dimms"], [(1, 38.5)])
        self.assertEqual({n: (d["temp"], d["name"]) for n, d in r["drives"].items()}, {0: (41.85, "Made-up drive"), 1: (35, "Made-up drive")})
        self.assertEqual(r["battery"], [("Battery voltage", 12.1, "V", 2), ("Battery power (in or out)", 8.5, "W", 1)], "not the mouse's")

    def test_the_hwmon_numbers_do_not_matter(self):
        self.make(intel_laptop)
        before = self.sensors().poll()
        folder = os.path.join(self.root, "sys/class/hwmon")
        targets = [os.readlink(os.path.join(folder, n)) for n in sorted(os.listdir(folder))]
        for n in os.listdir(folder):
            os.unlink(os.path.join(folder, n))
        for i, target in enumerate(reversed(targets)):
            os.symlink(target, os.path.join(folder, f"hwmon{i + 20}"))
        self.assertEqual(self.sensors().poll(), before)

    def test_intel_power_from_the_energy_counter(self):
        self.make(intel_laptop)
        s = self.sensors()
        self.assertIsNone(s.poll()["cpu"]["power"], "one look isn't enough")
        self.now += 2
        self.put("sys/class/powercap/intel-rapl:0/energy_uj", 31000000)
        self.assertEqual(s.poll()["cpu"]["power"], 15)
        self.now += 2
        self.put("sys/class/powercap/intel-rapl:0/energy_uj", 5)
        self.assertIsNone(s.poll()["cpu"]["power"], "it started again at 0")

    def test_locked_power_says_so(self):
        self.make(intel_laptop)
        real = open

        def locked(path, *a, **k):
            if str(path).endswith("energy_uj"):
                raise PermissionError
            return real(path, *a, **k)
        with mock.patch("builtins.open", locked):
            r = self.sensors().poll()
        self.assertIsNone(r["cpu"]["power"])
        self.assertTrue(any("administrator" in n for n in r["notes"]), r["notes"])

    def test_amd(self):
        self.make(amd_laptop)
        r = self.sensors().poll()
        self.assertEqual((r["cpu"]["package"], r["cpu"]["power"]), (52.125, 15), "the chip's power, told by the graphics driver")
        self.assertEqual(r["cpu"]["cores"], [("C1", 50), ("C2", 48), ("C3", 47), ("C4", 51)], "not the places of switched off cores")
        self.assertEqual(r["fans"], [("Fan 1", 0), ("Fan 2", 0)], "the ACPI fan is the same one again")
        self.assertEqual((r["sure_fans"], r["chip"]), (["Fan 1"], "thinkpad"))
        self.assertEqual(r["temps"], [("ThinkPad CPU", 52), ("ThinkPad sensor 5", 33)])

    def test_a_fan_that_turned_is_known_to_be_there(self):
        self.make(amd_laptop)
        s = self.sensors()
        fan = "sys/devices/platform/thinkpad_hwmon/hwmon/hwmon4/fan2_input"
        s.poll()
        self.put(fan, 3000)
        self.assertEqual(s.poll()["sure_fans"], ["Fan 1", "Fan 2"])
        self.put(fan, 0)
        self.assertEqual(s.poll()["sure_fans"], ["Fan 1", "Fan 2"])
        self.put(fan, 65535)
        self.assertEqual([n for n, _ in s.poll()["fans"]], ["Fan 1"], "65535: the firmware doesn't know")

    def test_amd_cores_wait_until_all_are_known_then_say_why_not(self):
        self.make(lambda root: amd_laptop(root, metrics3([50, 49, 48, 47, 46, 51], [3000, 0, 0, 2000, 0, 1500])))
        s = self.sensors()
        self.assertEqual(s.poll()["cpu"]["cores"], [(f"C{i}", None) for i in (1, 2, 3, 4)])
        self.now += 61
        r = s.poll()
        self.assertEqual((r["cpu"]["cores"], r["cpu"]["hottest"]), ([], None))
        self.assertTrue(any("per CPU core" in n for n in r["notes"]))
        self.put("sys/devices/pci/0000:c1:00.0/gpu_metrics", metrics3([50, 49, 48, 47, 46, 51], [3000, 0, 2000, 0, 0, 0]))
        self.assertEqual([v for _, v in s.poll()["cpu"]["cores"]], [50, 48, 47, 51], "remembered while a core sleeps")

    def test_tdie_goes_before_tctl(self):
        self.make(bare, lambda root: chip(root, 0, "k10temp", "pci/18.3", temp1_input=70000, temp1_label="Tctl", temp2_input=60000,
                                          temp2_label="Tdie", temp3_input=58000, temp3_label="Tccd1"))
        cpu = self.sensors().poll()["cpu"]
        self.assertEqual((cpu["package"], cpu["more"]), (60, [("Chiplet 1", 58)]))

    def test_a_sleeping_hard_disk_is_left_alone(self):
        self.make(intel_laptop)
        s, path = self.sensors(), "sys/devices/pci/ata1/0:0:0:0/hwmon/hwmon2/temp1_input"
        s.poll()
        self.put(path, 44000)
        self.now += 60
        self.assertEqual(s.poll()["drives"][1]["temp"], 35, "nothing was read or written: not asked")
        disk_io(self.root, 200)
        self.assertEqual(s.poll()["drives"][1]["temp"], 44)
        self.now += 700
        self.assertIsNone(s.poll()["drives"][1]["temp"], "too old to show")

    def test_unreadable_sensor_is_none_and_the_rest_goes_on(self):
        self.make(intel_laptop)
        os.remove(os.path.join(self.root, "sys/devices/platform/coretemp.0/hwmon/hwmon5/temp3_input"))
        s = self.sensors()
        s.poll()
        os.remove(os.path.join(self.root, "sys/devices/platform/coretemp.0/hwmon/hwmon5/temp1_input"))
        self.assertEqual(s.poll()["cpu"]["package"], 59, "the board's own CPU sensor stands in")

    def test_nothing_found(self):
        self.make(bare)
        s = self.sensors()
        self.assertIsNone(s.poll())
        self.assertEqual(s.status()[0], "none")
        s.set(False)
        self.assertEqual((s.poll(), s.status()[0]), (None, "off"))


class TestAmdMetrics(unittest.TestCase):
    def test_unknown_or_cut_files_give_nothing(self):
        good = metrics3([50], [1000])
        for data in (b"", b"\x08\x01", good[:-1], struct.pack("<HBB", 4, 9, 9), struct.pack("<HBB", 4, 3, 0)):
            self.assertEqual((amd.metrics(data)["cores"], amd.metrics(data)["gfx_power"]), ([], None))

    def test_v2(self):
        data = bytearray(120)
        struct.pack_into("<HBB", data, 0, 120, 2, 1)
        struct.pack_into("<8H", data, 8, 4500, 4600, 0xFFFF, 45, 0, 0, 0, 0)
        struct.pack_into("<8H", data, 88, 3000, 1400, 2000, 2000, 0, 0, 0, 0xFFFF)
        m = amd.metrics(bytes(data))
        self.assertEqual(m["cores"][:4], [(45, True), (46, True), (None, True), (None, True)])
        self.assertEqual((m["cores"][7], m["integrated"], m["gfx_power"]), ((None, False), True, None))


# ---------------------------------------------------------------- graphics cards
@LINUX
class TestCards(Computer):
    def test_amd_built_in(self):
        self.make(amd_laptop)
        c = self.cards()
        c.step(1)
        g, d = c.data()["latest"], c.data()["detail"]
        self.assertEqual((g["util"], g["temp"], g["gfx"], g["mem"], g["vram_used"]), (12, 48, 1200, 1000, GB))
        self.assertEqual(g["power"], 1.5, "the graphics' own power, not the 15 W of the whole chip")
        self.assertIsNone(g["fan"])
        self.assertEqual((d["name"], d["integrated"], d["max_gfx"], d["vram"]), ("AMD Radeon 000M", True, 2800, 2 * GB))
        self.assertEqual([m[0] for m in g["more"]], ["shared"], "no 0 V")

    def test_amd_card(self):
        self.make(bare, amd_card)
        c = self.cards()
        c.step(1)
        g, d = c.data()["latest"], c.data()["detail"]
        self.assertEqual((g["util"], g["temp"], g["power"], g["limit"], g["gfx"], g["mem"]), (80, 65, 200, 300, 2400, 1250))
        self.assertEqual((d["fan_speeds"], g["fan"]), ([(40, 1500)], 40))
        self.assertEqual({m[1]: m[2] for m in g["more"]}, {"Hot spot": 80, "Memory temperature": 70, "Memory controller load": 30, "Core voltage": 0.95})
        self.assertEqual((d["link"], d["pcie_max"], d["integrated"]), ((4, 8), (4, 16), False))

    def test_intel_and_nvidia(self):
        self.make(intel_laptop)
        lib = FakeNvml()
        c = self.cards(lib)
        c.step(1)
        self.now += 2
        client(self.root, 1500)
        c.step(3)
        nvidia, intel = c.data()["all"]
        self.assertEqual((nvidia["latest"]["temp"], nvidia["latest"]["power"], nvidia["latest"]["util"], nvidia["detail"]["name"]),
                         (57, 45.5, 33, "Made-up RTX"))
        self.assertIn(("nvmlDeviceGetHandleByPciBusId_v2", b"0000:01:00.0"), lib.asked)
        self.assertEqual((intel["latest"]["gfx"], intel["detail"]["max_gfx"], intel["latest"]["util"]), (650, 1400, 25))
        self.assertEqual([intel["latest"][k] for k in ("temp", "power", "fan", "vram_used", "limit")], [None] * 5, "never a 0 for what isn't told")
        self.assertTrue(any("own programs" in n for n in intel["detail"]["notes"]))
        self.assertEqual(c.data()["latest"], nvidia["latest"], "the separate card is the main one")

    def test_intel_card_with_xe(self):
        self.make(bare)
        card(self.root, "0000:03:00.0", "0x8086", "0xe20b", "xe", node=0, tile0__gt0__freq0__act_freq=2000, tile0__gt0__freq0__rp0_freq=2850)
        chip(self.root, 1, "xe", "pci/0000:03:00.0", temp2_input=55000, temp2_label="pkg", temp3_input=60000, temp3_label="vram",
             energy1_input=1000000, power1_max=190000000, fan1_input=900)
        c, info = self.cards(), "drm-driver: xe\ndrm-client-id: 3\ndrm-pdev: 0000:03:00.0\ndrm-cycles-rcs: {}\ndrm-total-cycles-rcs: {}\n"
        client(self.root, 0, bus="0000:03:00.0")
        self.put("proc/200/fdinfo/5", info.format(100, 1000))
        c.step(1)
        self.assertIsNone(c.latest["power"])
        self.now += 2
        self.put("proc/200/fdinfo/5", info.format(700, 2000))
        self.put("sys/devices/pci/0000:03:00.0/hwmon/hwmon1/energy1_input", 101000000)
        c.step(3)
        g = c.latest
        self.assertEqual((g["temp"], g["power"], g["limit"], g["gfx"], g["util"]), (55, 50, 190, 2000, 60))
        self.assertEqual(c.data()["detail"]["fan_speeds"], [(None, 900)])

    def test_a_program_counted_twice_counts_once(self):
        self.make(intel_laptop)
        client(self.root, 1000, fd=6)  # the same client, opened twice
        clients = gpus.Clients("0000:00:02.0", self.root + "/proc", clock=lambda: self.now)
        self.assertIsNone(clients.load())
        self.now += 1
        client(self.root, 1400), client(self.root, 1400, fd=6)
        self.assertAlmostEqual(clients.load(), 40)

    def test_a_sleeping_card_is_not_asked(self):
        self.make(intel_laptop)
        self.put("sys/devices/pci/0000:01:00.0/power/runtime_status", "suspended")
        lib = FakeNvml()
        c = self.cards(lib)
        c.step(1)
        self.assertEqual(lib.asked, [])
        self.assertEqual((c.data()["all"][0]["latest"], c.data()["all"][0]["error"]), (None, gpus.ASLEEP))
        self.assertIsNotNone(c.data()["all"][1]["latest"])

    def test_nvidia_without_its_library(self):
        self.make(intel_laptop)
        with mock.patch.object(gpus.nvml.ctypes, "CDLL", side_effect=OSError):
            c = self.cards()
            c.step(1)
        self.assertIsNone(c.latest)
        self.assertIn("isn't installed", c.error)

    def test_no_card(self):
        self.make(bare)
        c = self.cards()
        c.step(1)
        self.assertEqual(c.data(), {"latest": None, "detail": {}, "error": gpus.NONE_FOUND, "all": [], "game": None})

    def test_a_card_with_no_readings_says_so(self):
        self.make(bare)
        card(self.root, "0000:05:00.0", "0x1234", "0x1111", "madeup", node=0)
        c = self.cards()
        c.step(1)
        self.assertEqual((c.latest, c.error), (None, "The madeup driver gives no readings."))

    def test_two_amd_cards_and_one_that_leaves(self):
        self.make(amd_laptop, amd_card)
        c = self.cards()
        c.step(1)
        self.assertEqual([d["detail"]["integrated"] for d in c.data()["all"]], [False, True])
        os.unlink(os.path.join(self.root, "sys/bus/pci/devices/0000:03:00.0"))
        self.now += 31
        c.step(2)
        self.assertEqual([d["detail"]["integrated"] for d in c.data()["all"]], [True])

    def test_names(self):
        ids = os.path.join(self.root, "ids")
        put(self.root, "ids", "# list\n8086  Intel Corporation\n\t46a6  Alder Lake [Iris Xe Graphics]\n\t\t1028 0001  Sub\n\t46a7  Plain\n"
                              "10de  NVIDIA\n\t46a8  Other [GeForce X]\n")
        self.assertEqual([gpus.pci_name(0x8086, d, (ids,)) for d in (0x46a6, 0x46a7, 0x46a8)], ["Iris Xe Graphics", "Plain", ""])
        put(self.root, "amd", "1.0.0\n73BF,\tC1,\tAMD Radeon X\n")
        self.assertEqual((gpus.amd_name(0x73bf, 0xc1, self.root + "/amd"), gpus.amd_name(0x73bf, 0xc2, self.root + "/amd")), ("AMD Radeon X", ""))


# ---------------------------------------------------------------- on the screens and in the history
@LINUX
class TestScreens(Computer):
    def test_two_cards_everywhere(self):
        self.make(intel_laptop)
        snap = self.snapshot(self.sensors(), self.cards(FakeNvml()))
        values = store.extract(snap)
        self.assertEqual((values["gpu.temp"], values["gpu.load"], values["gpu2.clock"], values["cpu.temp"], values["disk.1.temp"]), (57, 33, 650, 61, 35))
        self.assertNotIn("gpu2.temp", values, "the Intel one has no temperature")
        t = hardware.Tracker(clock=lambda: 1.0)
        t.add(snap)
        view = t.view()
        self.assertEqual(list(dict.fromkeys(r["group"] for r in view["rows"])), ["CPU", "GPU", "GPU 2", "Memory", "Board", "Drives"])
        self.assertTrue(all(r["min"] is not None for r in view["rows"]), "nothing that was never read")
        self.assertEqual([(c["group"], c["title"]) for c in view["cards"]][0], ("GPU", "Made-up RTX"))
        self.assertIn("power limit", view["gpu"]["headline"])
        self.assertTrue(all("administrator" in d["text"] for d in view["drives"]))
        self.assertTrue(app.describe(snap))

    def test_no_card_no_sensors(self):
        self.make(bare)
        snap = self.snapshot(self.sensors(), self.cards())
        self.assertEqual((store.extract(snap), hardware.rows(snap), hardware.gpu_cards(snap["gpu"])), ({}, [], []))
        self.assertIn(gpus.NONE_FOUND, app.describe(snap))

    def test_min_and_max(self):
        self.make(amd_laptop)
        s, c, t = self.sensors(), self.cards(), hardware.Tracker()
        for temp in (48000, 71000, 60000):
            self.put("sys/devices/pci/0000:c1:00.0/hwmon/hwmon9/temp1_input", temp)
            t.add(self.snapshot(s, c))
        row = next(r for r in t.view()["rows"] if r["id"] == "GPU/temp")
        self.assertEqual((row["value"], row["min"], row["max"]), (60, 48, 71))


class TestShared(unittest.TestCase):
    NOW = 1_700_000_000

    def test_one_card_adds_nothing(self):
        snap = readers.demo_snapshot(5000.0)
        self.assertEqual(len(snap["gpu"]["all"]), 1)
        self.assertEqual({r["group"] for r in hardware.rows(snap)}, set(hardware.GROUPS))
        self.assertEqual([c["group"] for c in hardware.gpu_cards(snap["gpu"])], ["GPU"])
        self.assertFalse(any(k.startswith("gpu2") for k in store.extract(snap)))
        self.assertEqual(set(store.Recent().data()), {"t", *store.RECENT_KEYS})

    def test_a_card_that_tells_no_limit(self):
        why = hardware.gpu_why({"latest": {"util": 33, "power": 45.5, "temp": 57, "reasons": 0x4}, "detail": {}})
        self.assertEqual(why["facts"], [["Load", "33 %"], ["Power", "45.5 W"], ["Temperature", "57 °C"]])
        self.assertNotIn("—", why["text"])

    def test_history_of_one_and_two_cards(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = store.Store(os.path.join(tmp, "history.db"))
            s.write(self.NOW // 60 * 60 - 600, {"cpu.temp": [60, 60, 60, 1], "gpu.temp": [50, 50, 50, 1]})
            self.assertEqual(set(history.view(s, "24h", self.NOW)["temps"]), {"t", "cpu", "gpu"})
            s.write(self.NOW // 60 * 60 - 600, {"gpu2.temp": [44, 44, 44, 1], "gpu2.load": [9, 9, 9, 1]})
            got = history.view(s, "24h", self.NOW)
            self.assertEqual((got["hottest"]["gpu"][0], got["hottest"]["gpu2"][0]), (50, 44))
            self.assertEqual(history.usage_view(s, "24h", self.NOW)["highest"]["gpu2"][0], 9)
            s.close()

    def test_drive_totals(self):
        self.assertEqual(store.disk_totals({"disk.0.read": 2, "disk.1.read": 3, "disk.0.busy": 9}), {"disk.read": 5, "disk.write": None})

    def test_the_linux_readers_only_read(self):
        for name in ("hwmon.py", "gpus.py", "amd.py"):
            with open(os.path.join(ROOT, "vantage", "linux", name), encoding="utf-8") as f:
                text = f.read()
            self.assertNotRegex(text, r"subprocess|os\.system|nvml\w*Set|\.write\(|sudo", name)
            self.assertEqual(re.findall(r'open\([^)]*"[wa+]b?"', text), [], name)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
