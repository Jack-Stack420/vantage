"""Step 19: graphics cards of any maker, more than one, laptops, and computers without a usable card. Every computer here is made
up: stand-in driver libraries, no real card is asked. Nothing opens a window."""
import copy
import ctypes
import os
import re
import struct
import sys
import threading
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
from test_step2 import FakeNvmlLib, FakeSource, FakeSwitch  # noqa: E402
from vantage import (amd, cards, gpu, hardware, history, intel, minitext, packaged, power, readers, sensors,  # noqa: E402
                     settings, store, winperf, wingpu)

GB = 1024 ** 3
NV, AM, IN = wingpu.NVIDIA, wingpu.AMD, wingpu.INTEL
FULL = wingpu.RENDER


def found(vendor, name, place=(1, 0, 0), luid=1, memory=8, shared=16, flags=FULL):
    return wingpu.Found(place, vendor, name, (0, luid), int(memory * GB), int(shared * GB), flags)


RTX = found(NV, "Fake RTX", (1, 0, 0), 1, 8)
RX = found(AM, "AMD Radeon RX 9990", (3, 0, 0), 2, 16)
APU = found(AM, "AMD Radeon(TM) Graphics", (6, 0, 0), 3, 0.5)
ARC = found(IN, "Intel(R) Arc(TM) Z900 Graphics", (4, 0, 0), 4, 12)
IRIS = found(IN, "Intel(R) UHD Graphics", (0, 2, 0), 5, 0.125)
BASIC = found(AM, "Microsoft Basic Display Adapter", (3, 0, 0), 9, 0, flags=0)


class FakeWindows:
    """wingpu.Readings for a card; `gives` by place."""
    gives, there = {}, None

    def __init__(self, place):
        self.place, self.slow_temp, self.top_rpm = place, None, 0
        self.card = object() if self.there is None or place in self.there else None
        self.closed = False

    def read(self):
        return dict(self.gives.get(self.place, {}))

    def load(self):
        return self.gives.get(("load", self.place))

    def close(self):
        self.closed = True


class FakeLibrary:
    integrated, version = None, "1.2.3"

    def __init__(self, gives, integrated=None):
        self.gives, self.integrated, self.closed = gives, integrated, False

    def read(self):
        return dict(self.gives)

    def close(self):
        self.closed = True


class FakeMemory:
    def __init__(self, own=None, shared=None):
        self.own, self.shared, self.rebuilt = own or {}, shared or {}, 0

    def rebuild(self):
        self.rebuilt += 1

    def read(self):
        return self.own, self.shared

    def close(self):
        pass


class FakePlaying:
    def __init__(self, card=None):
        self.pid, self.answer, self.asked = None, card, 0

    def card(self, pid):
        self.asked += 1
        first, self.pid = self.pid != pid, pid
        return None if first else self.answer

    def close(self):
        self.pid = None


def no_nvidia(bus=None):
    raise OSError("no nvml.dll")


def make(*computer, windows=None, libraries=None, memory=None, playing=None, nvidia=None):
    kind = type("Windows", (FakeWindows,), {"gives": windows or {}})
    lib = FakeNvmlLib()
    opened = nvidia or ((lambda bus=None: gpu.Nvml(library=lib, bus=bus)) if any(c.vendor == NV for c in computer) else no_nvidia)
    return cards.Cards(find=lambda: list(computer), open_nvidia=opened, libraries=libraries or {}, windows=kind,
                       memory=memory or FakeMemory(), playing=playing or FakePlaying())


def run(c, n=6, t=1000.0):
    for i in range(n):
        c.step(t + i)
    return c.data()


def snapshot(data, battery=None, kind="desktop"):
    snap = readers.demo_snapshot(1000.0)
    snap["gpu"] = data
    snap["windows"]["latest"].update(battery=battery, machine={"kind": kind, "cpu": "Made-up CPU"})
    return snap


# ------------------------------------------------------------------ AMD's library
class FakeAdl:
    """atiadlxx.dll with one card at bus 3, answering PMLog or only the old calls."""

    def __init__(self, sensors=None, family=amd.SEPARATE, old=False):
        self.asked, self.log, self.family, self.old = [], sensors or {}, family, old

    def __getattr__(self, name):
        if not name.startswith("ADL2_"):
            raise AttributeError(name)

        def call(*args):
            self.asked.append(name)
            out = args[-1]._obj if hasattr(args[-1], "_obj") else None
            if name in ("ADL2_Main_Control_Create", "ADL2_Main_Control_Destroy"):
                return 0
            if name == "ADL2_Adapter_NumberOfAdapters_Get":
                out.value = 2
            elif name == "ADL2_Adapter_AdapterInfo_Get":
                for row, (index, bus) in zip(args[1], ((0, 9), (4, 3))):
                    row.index, row.bus, row.device, row.function = index, bus, 0, 0
            elif name == "ADL2_Adapter_ASICFamilyType_Get":
                args[2]._obj.value, args[3]._obj.value = self.family, 0xFF
            elif name == "ADL2_Graphics_VersionsX2_Get":
                out.adrenalin = b"25.1.1"
            elif name == "ADL2_New_QueryPMLogData_Get" and not self.old:
                for place, value in self.log.items():
                    out.sensors[place].supported, out.sensors[place].value = 1, value
            elif name == "ADL2_Overdrive5_CurrentActivity_Get" and self.old:
                out.core, out.memory, out.busy = 90000, 120000, 44
            elif name == "ADL2_Overdrive5_Temperature_Get" and self.old:
                out.value = 63000
            elif name == "ADL2_Overdrive5_FanSpeed_Get" and self.old:
                out.value = 35 if out.kind == 1 else 1100
            elif name == "ADL2_Overdrive6_CurrentPower_Get" and self.old:
                out.value = 90 * 256
            else:
                return -8  # not supported
            return 0
        return call


LOG = {amd.GFX_CLOCK: 2400, amd.MEM_CLOCK: 1250, amd.EDGE: 61, amd.HOTSPOT: 74, amd.MEM_TEMP: 70, amd.FAN_RPM: 1300, amd.FAN_SHARE: 41,
       amd.BUSY: 88, amd.VOLTAGE: 1050, amd.CHIP_POWER: 190, amd.BOARD_POWER: 230}


class TestAmd(unittest.TestCase):
    def test_a_card(self):
        a = amd.Adl((3, 0, 0), library=FakeAdl(LOG))
        self.assertEqual((a.index, a.integrated, a.version), (4, False, "25.1.1"))
        self.assertEqual(a.read(), {"temp": 61, "power": 230, "gfx": 2400, "mem": 1250, "fan": 41, "rpm": 1300, "util": 88,
                                    "hotspot": 74, "memtemp": 70, "volt": 1.05})

    def test_built_in_never_shows_the_whole_chips_power(self):
        lib = FakeAdl({amd.GFX_CLOCK: 800, amd.GFX_TEMP: 50, amd.CHIP_POWER: 45}, family=amd.INTEGRATED)
        a = amd.Adl((3, 0, 0), library=lib)
        self.assertTrue(a.integrated)
        self.assertEqual(a.read(), {"temp": 50, "gfx": 800})
        lib.log[amd.GFX_POWER] = 12
        self.assertEqual(a.read()["power"], 12)

    def test_an_older_card(self):
        self.assertEqual(amd.Adl((3, 0, 0), library=FakeAdl(old=True)).read(),
                         {"gfx": 900, "mem": 1200, "util": 44, "temp": 63, "fan": 35, "rpm": 1100, "power": 90})

    def test_impossible_numbers_are_left_out(self):
        got = amd.Adl((3, 0, 0), library=FakeAdl({amd.EDGE: 6553, amd.BUSY: 400, amd.FAN_RPM: 65535, amd.GFX_CLOCK: 500})).read()
        self.assertEqual(got, {"gfx": 500})

    def test_not_there(self):
        for make_it in (lambda: amd.Adl((7, 0, 0), library=FakeAdl(LOG)), lambda: amd.Adl((3, 0, 0), path=r"Z:\none\atiadlxx.dll")):
            self.assertRaises(amd.DriverError, make_it)

    def test_only_get_calls(self):
        lib = FakeAdl(old=True)
        a = amd.Adl((3, 0, 0), library=lib)
        a.read()
        for name in lib.asked:
            self.assertTrue(name.endswith("_Get") or name.startswith("ADL2_Main_Control_"), name)
        self.assertTrue(all(name.endswith("_Get") for name in amd.Adl.CALLS))
        self.assertRaises(ValueError, a._call, "ADL2_OverdriveN_FanControl_Set")


# ------------------------------------------------------------------ Intel's library
def item(target, value, units, kind="d"):
    target.supported, target.units, target.type = 1, units, intel.KINDS.index(kind)
    raw = struct.pack("<" + kind, value).ljust(8, b"\0")
    target.value = int.from_bytes(raw, "little")


class FakeIgcl:
    def __init__(self, place=(4, 0, 0), flags=0, newest=1):
        self.asked, self.place, self.flags, self.newest, self.t, self.fill = [], place, flags, newest, 100.0, None

    def __getattr__(self, name):
        if not name.startswith("ctl"):
            raise AttributeError(name)

        def call(*args):
            self.asked.append(name)
            if name == "ctlInit":
                args[1]._obj.value = 77
            elif name == "ctlEnumerateDevices":
                if args[2] is None:
                    args[1]._obj.value = 1
                else:
                    args[2][0] = 5
            elif name == "ctlGetDeviceProperties":
                p = args[1]._obj
                p.bus, p.device, p.function = self.place
                p.flags, p.driver = self.flags, 32 << 48 | 0 << 32 | 101 << 16 | 6000
            elif name == "ctlPowerTelemetryGet":
                x = args[1]._obj
                if x.version > self.newest:
                    return 0x40000005
                item(x.time, self.t, intel.SECONDS)
                (self.fill or fill_arc)(x, self.t)
            elif name != "ctlClose":
                return 1 << 30
            return 0
        return call


def fill_arc(x, t):
    item(x.gpu_energy, 1000 + (t - 100) * 80, intel.JOULES)
    item(x.card_energy, 5000 + (t - 100) * 120, intel.JOULES)
    item(x.gpu_volt, 0.95, intel.VOLTS)
    item(x.gpu_clock, 2050, intel.MHZ)
    item(x.gpu_temp, 58, intel.CELSIUS)
    item(x.render_busy, 10 + (t - 100) * 0.75, intel.SECONDS)
    item(x.media_busy, 0, intel.SECONDS)
    item(x.mem_clock, 2000, intel.MHZ, "I")
    item(x.mem_temp, 66, intel.CELSIUS)
    item(x.fans[0], 900, intel.RPM, "i")


class TestIntel(unittest.TestCase):
    def test_structures_have_the_headers_sizes(self):
        self.assertEqual(ctypes.sizeof(intel._Item), 24)
        self.assertEqual(intel._Telemetry.time.offset, 8)
        self.assertEqual(ctypes.sizeof(intel._Supply), 56)
        self.assertEqual(intel._Properties.luid.offset, 8)

    def test_arc(self):
        lib = FakeIgcl()
        c = intel.Igcl((4, 0, 0), library=lib)
        self.assertEqual((c.integrated, c.version), (False, "32.0.101.6000"))
        first = c.read()
        self.assertNotIn("power", first)  # counters need two looks
        self.assertNotIn("util", first)
        lib.t += 2
        got = c.read()
        self.assertAlmostEqual(got["power"], 120)
        self.assertAlmostEqual(got["util"], 75)
        self.assertEqual((got["temp"], got["memtemp"], got["gfx"], got["mem"], got["rpm"], got["volt"]), (58, 66, 2050, 2000, 900, 0.95))
        self.assertNotIn("fan", got)

    def test_counter_that_starts_again_gives_nothing(self):
        lib = FakeIgcl()
        c = intel.Igcl((4, 0, 0), library=lib)
        c.read()
        lib.t -= 50
        self.assertNotIn("power", c.read())

    def test_older_driver_and_built_in(self):
        lib = FakeIgcl((0, 2, 0), intel.INTEGRATED, newest=0)
        lib.fill = lambda x, t: item(x.gpu_clock, 1300, intel.MHZ)
        c = intel.Igcl((0, 2, 0), library=lib)
        self.assertTrue(c.integrated)
        self.assertEqual(c.read(), {"gfx": 1300})

    def test_not_there(self):
        self.assertRaises(intel.DriverError, lambda: intel.Igcl((9, 0, 0), library=FakeIgcl()))
        self.assertRaises(intel.DriverError, lambda: intel.Igcl((4, 0, 0), path=r"Z:\none\ControlLib.dll"))

    def test_only_reading_calls(self):
        lib = FakeIgcl()
        c = intel.Igcl((4, 0, 0), library=lib)
        c.read(), c.close()
        self.assertLessEqual(set(lib.asked), intel.Igcl.CALLS)
        self.assertRaises(ValueError, c._call, "ctlOverclockPowerLimitSet")
        self.assertFalse([n for n in intel.Igcl.CALLS if "Set" in n or "Overclock" in n])


class TestWindowsCalls(unittest.TestCase):
    def test_only_queries(self):
        with open(wingpu.__file__, encoding="utf-8") as f:
            source = f.read()
        self.assertEqual(set(re.findall(r"\bD3DKMT[A-Z]\w+", source)) - set(wingpu.CALLS), set())

    def test_which_card(self):
        self.assertEqual(RTX.id, "0000:01:00.0")
        self.assertEqual(wingpu.by_card({"pid_4_luid_0x00000000_0x00000002_phys_0_eng_0": 3.0,
                                         "pid_4_luid_0x00000000_0x00000002_phys_0_eng_1": 4.0}), {RX.counter: 7.0})

    def test_built_in_or_not(self):
        for card, yes in ((RTX, False), (RX, False), (APU, True), (ARC, False), (IRIS, True),
                          (found(AM, "AMD Radeon 780M"), True), (found(AM, "AMD Radeon RX 7600M XT"), False),
                          (found(AM, "x", flags=FULL | wingpu.HYBRID_BUILTIN), True), (found(AM, "AMD Radeon Graphics", flags=FULL | wingpu.HYBRID_SEPARATE), False)):
            self.assertEqual(cards.looks_integrated(card), yes, card.name)

    def test_card_without_its_driver_is_found(self):
        out = cards.find(cards=lambda: [], listed=lambda: [(AM, "Microsoft Basic Display Adapter"), (0x1234, "Pretend")])
        self.assertEqual([(c.vendor, c.usable) for c in out], [(AM, False)])


# ------------------------------------------------------------------ whole computers
class TestComputers(unittest.TestCase):
    def test_nvidia_is_exactly_as_before(self):
        before = readers.GpuReader(lambda: gpu.Nvml(library=FakeNvmlLib()))
        for i in range(6):
            before.step(1000.0 + i)
        before = before.data()
        now = run(make(RTX))
        self.assertEqual(now["latest"], before["latest"])
        self.assertEqual({k: now["detail"][k] for k in before["detail"]}, before["detail"])
        self.assertEqual(len(now["all"]), 1)

    def test_amd(self):
        lib = FakeLibrary({"temp": 61, "power": 230, "gfx": 2400, "mem": 1250, "fan": 41, "rpm": 1300, "util": 88, "hotspot": 74}, False)
        data = run(make(RX, libraries={"AMD": lambda place: lib}, memory=FakeMemory({RX.counter: 4 * GB})))
        g, d = data["latest"], data["detail"]
        self.assertEqual((g["temp"], g["power"], g["util"], g["vram_used"], g["limit"]), (61, 230, 88, 4 * GB, None))
        self.assertEqual((d["name"], d["vram"], d["fan_speeds"], d["notes"], d["integrated"]), (RX.name, 16 * GB, [[41, 1300]], [], False))
        rows = {r["id"]: r["value"] for r in hardware.rows(snapshot(data))}
        self.assertEqual((rows["GPU/hotspot"], rows["GPU/fan0.rpm"]), (74, 1300))

    def test_intel_built_in_only_windows(self):
        def no_library(place):
            raise intel.DriverError("Intel's driver here has no control library (ControlLib.dll).")
        data = run(make(IRIS, libraries={"Intel": no_library}, windows={IRIS.place: {"gfx": 900}, ("load", IRIS.place): 12},
                        memory=FakeMemory({IRIS.counter: 1}, {IRIS.counter: 2 * GB})))
        g, d = data["latest"], data["detail"]
        self.assertEqual((g["util"], g["gfx"], g["temp"], g["power"], g["vram_used"], d["vram"]), (12, 900, None, None, None, None))
        self.assertTrue(d["integrated"])
        self.assertIn(("shared", "Shared RAM used", 2.0, "GB", 2), g["more"])
        notes = " ".join(d["notes"])
        for words in ("no control library", "uses the computer's RAM", "No fan of its own", "temperature, power"):
            self.assertIn(words, notes)
        self.assertEqual([label for label, _ in minitext.lines(snapshot(data), settings.clean({}))], ["CPU", "GPU", "RAM", "FPS"])
        self.assertNotIn("gpu", minitext.tray(snapshot(data), settings.clean({}), True))

    def test_laptop_with_two_cards_and_a_game(self):
        playing = FakePlaying(RTX.counter)
        lib = FakeLibrary({"temp": 48, "util": 5}, True)
        c = make(APU, RTX, libraries={"AMD": lambda place: lib}, playing=playing)
        c.game_pid = 4321
        data = run(c)
        self.assertEqual([x["detail"]["name"] for x in data["all"]], ["Fake RTX", "AMD Radeon Graphics"])  # the separate one first; names without (TM)
        self.assertEqual(data["game"], RTX.id)
        playing.answer = APU.counter  # the game draws with the built-in one
        for i in range(30):
            c.step(1010.0 + i)
        data = c.data()
        self.assertEqual((data["game"], data["all"][0]["id"]), (APU.id, RTX.id))
        snap = snapshot(data, {"percent": 80.0, "plugged": False, "charging": False, "power": 14.0, "seconds": 7200}, "laptop")
        self.assertEqual(minitext.gpu_card(snap)["id"], APU.id)
        self.assertEqual(minitext.temps(snap)[1], 48)
        out = store.extract(snap)
        self.assertEqual((out["gpu.temp"], out["gpu2.temp"], out["gamegpu.temp"]), (61, 48, 48))
        rows = hardware.rows(snap)
        self.assertEqual({r["group"] for r in rows} & {"GPU", "GPU 2"}, {"GPU", "GPU 2"})
        self.assertIn("b.Battery charge", " ".join(r["id"] for r in rows))
        c.game_pid = None
        c.step(1050.0)
        self.assertIsNone(c.data()["game"])

    def test_one_card_never_asks_which_one_the_game_uses(self):
        playing = FakePlaying(RTX.counter)
        c = make(RTX, playing=playing)
        c.game_pid = 1
        run(c)
        self.assertEqual(playing.asked, 0)

    def test_two_nvidia_cards_are_told_apart(self):
        asked = []

        def opened(bus=None):
            asked.append(bus)
            return gpu.Nvml(library=FakeNvmlLib())
        run(make(RTX, found(NV, "Other", (2, 0, 0), 8), nvidia=opened))
        self.assertEqual(sorted(asked), ["00000000:01:00.0", "00000000:02:00.0"])

    def test_no_card(self):
        c = make()
        data = run(c)
        self.assertEqual((data["latest"], data["all"], data["error"]), (None, [], cards.NONE_FOUND))
        snap = snapshot(data)
        self.assertFalse([r for r in hardware.rows(snap) if r["group"].startswith("GPU")])
        values = settings.clean({"overlay_items": ["fps", "cpu", "gpu", "load", "vram"]})
        self.assertEqual([x[0] for x in minitext.lines(snap, values)], ["CPU", "RAM", "FPS"])
        self.assertEqual(set(minitext.tray(snap, values, True)), {"cpu"})
        self.assertNotIn("gpu.temp", store.extract(snap))
        self.assertTrue(power.gpu_numbers(snap)["none"])
        tracker = hardware.Tracker()
        tracker.add(snap)
        view = tracker.view()
        self.assertEqual((view["cards"], view["why"]), ([], False))
        self.assertTrue(readers.describe(snap))

    def test_no_driver(self):
        data = run(make(BASIC))
        self.assertIsNone(data["latest"])
        self.assertIn("AMD's own driver isn't installed", data["error"])
        self.assertIn("isn't installed", hardware.gpu_cards(data)[0]["text"])

    def test_windows_that_tells_nothing_still_reads_nvidia(self):
        lib = FakeNvmlLib()
        c = cards.Cards(find=lambda: None, open_nvidia=lambda bus=None: gpu.Nvml(library=lib), libraries={}, windows=FakeWindows,
                        memory=FakeMemory(), playing=FakePlaying())
        self.assertEqual(run(c)["latest"]["temp"], 61)

    def test_a_driver_that_hangs_costs_only_its_readings(self):
        gate = threading.Event()
        self.addCleanup(gate.set)

        def stuck(place):
            gate.wait(20)
            return FakeLibrary({})
        old, cards.FIRST_WAIT = cards.FIRST_WAIT, 0.05
        self.addCleanup(setattr, cards, "FIRST_WAIT", old)
        c = make(RTX, RX, libraries={"AMD": stuck}, windows={("load", RX.place): 7})
        start = time.monotonic()
        data = run(c, 5)
        self.assertLess(time.monotonic() - start, 2)
        by_name = {x["detail"]["name"]: x["latest"] for x in data["all"]}
        self.assertEqual((by_name["Fake RTX"]["temp"], by_name[RX.name]["util"], by_name[RX.name]["temp"]), (61, 7, None))

    def test_a_card_that_leaves_and_a_new_driver(self):
        there = [RTX, RX]
        libs = []

        def library(place):
            libs.append(FakeLibrary({"temp": 50}))
            return libs[-1]
        c = make(RTX, RX, libraries={"AMD": library})
        c.find = lambda: list(there)
        run(c)
        there[1] = found(AM, RX.name, RX.place, 77, 16)  # a new driver: a new LUID
        c.step(1031.0), c.step(1032.0)
        self.assertEqual(len(libs), 2)
        there.pop()
        c.step(1070.0)
        self.assertEqual(len(c.data()["all"]), 1)

    def test_only_nvidia_can_be_capped(self):
        amd_only = power.gpu_numbers(snapshot(run(make(RX, windows={RX.place: {"temp": 50}}))))
        self.assertTrue(amd_only["none"])
        self.assertIsNone(amd_only["max"])
        c = make(RTX)
        self.assertEqual(power.gpu_numbers(snapshot(run(c)))["max"], 250.0)


class TestMachine(unittest.TestCase):
    def test_kind(self):
        self.assertEqual(winperf.machine_from(2, "Fake(R) Core(TM) 9 CPU @ 3.00GHz"), {"kind": "laptop", "cpu": "Fake Core 9 @ 3.00GHz"})
        self.assertEqual(winperf.machine_from(1, None), {"kind": "desktop", "cpu": None})
        self.assertIsNone(winperf.machine_from(0, "")["kind"])

    def test_battery(self):
        self.assertEqual(ctypes.sizeof(winperf._BatteryState), 32)
        state = winperf._BatteryState(plugged=0, present=1, discharging=1, full=50000, left=25000, rate=(1 << 32) - 15000, seconds=6000)
        self.assertEqual(winperf.battery_from(state), {"percent": 50.0, "plugged": False, "charging": False, "power": 15.0, "seconds": 6000})
        state.rate, state.seconds = winperf.UNKNOWN_RATE, winperf.UNKNOWN_TIME
        self.assertEqual((winperf.battery_from(state)["power"], winperf.battery_from(state)["seconds"]), (None, None))
        self.assertIsNone(winperf.battery_from(winperf._BatteryState()))

    def test_amd_processor(self):
        def sensor(kind, name, value):
            return {"type": kind, "name": name, "value": value}
        from test_step2 import sample_file
        data = sample_file(1000.0)
        cpu = next(h for h in data["hardware"] if h["type"] == "Cpu")
        cpu["sensors"] = [sensor("Temperature", "Core (Tctl/Tdie)", 60.5), sensor("Temperature", "CCD1 (Tdie)", 55.0),
                          sensor("Temperature", "CCDs Max (Tdie)", 57.0), sensor("Power", "Package", 70.0)]
        got = sensors.parse(data)["cpu"]
        self.assertEqual((got["package"], got["hottest"], got["power"], got["cores"]), (60.5, 57.0, 70.0, [("CCD1", 55.0)]))


class TestAround(unittest.TestCase):
    def test_history_line_for_a_second_card(self):
        self.assertEqual(history.more_gpus(["gpu.temp", "gpu3.temp", "gpu2.temp"]), (("gpu2", "gpu2.temp"), ("gpu3", "gpu3.temp")))

    def test_packed(self):
        for name in ("amd", "cards", "intel", "wingpu"):
            self.assertIn(f"vantage.{name}", packaged.MODULES)

    def test_a_sensor_never_read_has_no_row(self):
        t = hardware.Tracker()
        data = run(make(RX, windows={RX.place: {"gfx": 700}}))
        t.add(snapshot(data))
        ids = [r["id"] for r in t.view()["rows"]]
        self.assertIn("GPU/gfx", ids)
        self.assertNotIn("GPU/temp", ids)


if __name__ == "__main__":
    unittest.main(argv=[a for a in sys.argv if a != "--quick"])
