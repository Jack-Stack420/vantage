"""Step 4: the Hardware screen (every sensor with min / max, why the GPU slows down, drive health).

    python tests\\test_step4.py            everything (about 5 s)
    python tests\\test_step4.py --quick    no real NVML / Windows reads

Writes only to a temp folder, never to data\\. Nothing here changes a hardware setting or loads the
hardware: the readers are fakes, except one short read-only sample of the real ones (not with --quick).
"""
import json
import os
import pickle
import re
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from vantage import LINUX, core, hardware, readers, sensors, uiwin  # noqa: E402

QUICK = "--quick" in sys.argv
UI = os.path.join(ROOT, "vantage", "ui")
GB = 1024 ** 3


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def full_snapshot(t=5000.0, **kw):
    import test_step3 as s3
    return s3.full_snapshot(t, **kw)


def gpu_data(reasons, power=150.0, limit=160.0, default=250.0, **extra):
    latest = {"temp": 70, "power": power, "limit": limit, "gfx": 1800, "mem": 7000, "fan": 50, "util": 97,
              "vram_used": 4 * GB, "reasons": reasons}
    latest.update(extra)
    return {"latest": latest, "error": None,
            "detail": {"name": "Fake RTX", "max_gfx": 2000, "default_limit": default, "slow_temp": 95,
                       "link": [4, 16], "pcie_max": [4, 16], "driver": "1.0", "fan_speeds": [[50, 1500]]}}


def drive(life=None, status="Good", ssd=True, raw=None, **extra):
    info = {"temp": 35.0, "age": 1.0, "name": "Fake drive", "life": life, "hours": 1000.0, "cycles": 50.0,
            "written": 2e12, "read": 3e12, "health": {"status": status, "ssd": ssd, "nvme": False, "raw": raw or {}}}
    info.update(extra)
    return info


# ------------------------------------------------------------------ the sensor rows
class TestRows(unittest.TestCase):
    def test_every_part_in_screen_order(self):
        rows = hardware.rows(full_snapshot())
        groups = [r["group"] for r in rows]
        self.assertEqual(list(dict.fromkeys(groups)), list(hardware.GROUPS))
        ids = [r["id"] for r in rows]
        self.assertEqual(len(ids), len(set(ids)), "ids are unique")
        by = {r["id"]: r for r in rows}
        self.assertEqual(by["CPU/package"]["value"], 45.0)
        self.assertEqual(by["CPU/package"]["unit"], "°C")
        self.assertEqual((by["CPU/package"]["warm"], by["CPU/package"]["hot"]), hardware.CPU_HEAT)
        self.assertEqual(by["CPU/core.P1"]["name"], "P-core 1")
        self.assertEqual(by["CPU/load"]["value"], 20.0)
        self.assertEqual(by["GPU/temp"]["value"], 61.0)
        self.assertEqual(by["GPU/vram"]["value"], 5.0, "bytes shown as GB")
        self.assertEqual(by["GPU/fan0.rpm"]["value"], 1500.0)
        self.assertEqual(by["Memory/used"]["value"], 16.0)
        self.assertEqual(by["Memory/dimm1"]["value"], 40.0)
        self.assertEqual(by["Board/f.Fan #1"]["unit"], "rpm")
        self.assertEqual(by["Board/v.Vcore"]["digits"], 3)
        self.assertEqual(by["Drives/0.read"]["value"], 0.001, "bytes/s shown as MB/s")
        self.assertEqual(by["Drives/100.temp"]["value"], 35.0)
        self.assertEqual(by["Drives/100.temp"]["name"], "Second drive temperature", "no letter")
        self.assertEqual(by["Drives/100.temp"]["drive"], ["Second drive · Hard drive", "Example", "Example HDD"])
        json.dumps(rows)

    def test_missing_parts(self):
        self.assertEqual(hardware.rows(None), [])
        self.assertEqual(hardware.rows({"gpu": {"latest": None}, "windows": {"latest": None},
                                        "sensors": {"reading": None}}), [])
        snap = full_snapshot()
        snap["sensors"]["reading"] = None
        groups = {r["group"] for r in hardware.rows(snap)}
        self.assertNotIn("Board", groups)
        self.assertIn("GPU", groups)
        snap["gpu"]["latest"]["temp"] = float("nan")
        by = {r["id"]: r for r in hardware.rows(snap)}
        self.assertIsNone(by["GPU/temp"]["value"])

    def test_core_voltage_is_parsed(self):
        import test_step2 as s2
        data = s2.sample_file(5000.0)
        data["hardware"][0]["sensors"].append({"type": "Voltage", "name": "CPU Core", "id": "/intelcpu/0/voltage/0",
                                               "value": 0.734})
        reading = sensors.parse(data)
        self.assertEqual(reading["cpu"]["vcore"], 0.734)
        self.assertIsNone(sensors.parse(s2.sample_file(5000.0))["cpu"]["vcore"])


# ------------------------------------------------------------------ min / max and slowdown counts
class TestTracker(unittest.TestCase):
    def test_min_max_and_a_sensor_that_goes(self):
        tr = hardware.Tracker(clock=lambda: 9999.0)
        for t, temp in ((100.0, 50), (101.0, 70), (102.0, 60)):
            snap = full_snapshot(t)
            snap["gpu"]["latest"]["temp"] = temp
            tr.add(snap)
        v = tr.view()
        row = next(r for r in v["rows"] if r["id"] == "GPU/temp")
        self.assertEqual((row["value"], row["min"], row["max"]), (60.0, 50.0, 70.0))
        self.assertEqual(v["since"], 100.0)
        snap = full_snapshot(103.0)
        snap["sensors"]["reading"] = None  # the sensor reader stopped
        tr.add(snap)
        row = next(r for r in tr.view()["rows"] if r["id"] == "CPU/package")
        self.assertIsNone(row["value"], "not read now")
        self.assertEqual((row["min"], row["max"]), (45.0, 45.0), "but its min / max stay")
        self.assertEqual([r["group"] for r in tr.view()["rows"]],
                         sorted((r["group"] for r in tr.view()["rows"]), key=hardware.GROUPS.index), "still grouped")

    def test_reset_forgets_only_memory(self):
        tr = hardware.Tracker(clock=lambda: 777.0)
        tr.add(full_snapshot(100.0))
        tr.reset()
        v = tr.view()
        self.assertEqual(v["rows"], [])
        self.assertEqual(v["since"], 777.0)
        self.assertEqual(v["gpu_seconds"], 0)
        tr.add(full_snapshot(778.0))
        self.assertEqual(tr.view()["since"], 777.0)
        self.assertTrue(tr.view()["rows"])

    def test_row_cap(self):
        snap = full_snapshot()
        snap["sensors"]["reading"]["fans"] = [(f"Fan {i}", 100.0) for i in range(1000)]
        tr = hardware.Tracker()
        tr.add(snap)
        self.assertLessEqual(len(tr.view()["rows"]), hardware.MAX_ROWS)

    def test_slowdown_shares(self):
        tr = hardware.Tracker()
        for i, bits in enumerate((0x4, 0x4, 0x4, 0x1)):
            snap = full_snapshot(100.0 + i)
            snap["gpu"]["latest"]["reasons"] = bits
            tr.add(snap)
        snap = full_snapshot(200.0)
        snap["gpu"]["latest"] = snap["gpu"]["all"][0]["latest"] = None  # no GPU reading: not counted
        tr.add(snap)
        v = tr.view()
        shares = {s["name"]: s["share"] for s in v["slowdown"]}
        self.assertEqual(len(shares), len(hardware.REASON_ORDER))
        self.assertEqual(shares["Power limit"], 0.75)
        self.assertEqual(shares["Idle"], 0.25)
        self.assertEqual(shares["Too hot (hardware)"], 0.0)
        self.assertEqual(v["gpu_seconds"], 4)
        self.assertEqual(hardware.Tracker().view()["slowdown"], [], "nothing read yet")

    def test_view_is_plain_data(self):
        tr = hardware.Tracker()
        tr.add(full_snapshot())
        v = tr.view()
        json.dumps(v)
        pickle.dumps(v)
        self.assertEqual(set(v), {"t", "since", "demo", "rows", "gpu", "why", "cards", "slowdown", "gpu_seconds", "drives", "sensors"})
        self.assertEqual(hardware.Tracker().view()["rows"], [])
        json.dumps(hardware.Tracker().view())


# ------------------------------------------------------------------ why the GPU slows down
class TestGpuWhy(unittest.TestCase):
    def test_each_reason(self):
        cases = [(0x40, "bad", "Too hot"), (0x80, "bad", "Power brake"), (0x8, "bad", "Hardware slowdown"),
                 (0x20, "warn", "heat"), (0x4, "info", "power limit"), (0x2, "info", "setting"),
                 (0x100, "info", "setting"), (0x1, "ok", "idle"), (0, "ok", "Not held back")]
        for bits, level, word in cases:
            why = hardware.gpu_why(gpu_data(bits))
            self.assertEqual(why["level"], level, hex(bits))
            self.assertIn(word.lower(), why["headline"].lower(), hex(bits))
            self.assertTrue(why["text"])

    def test_worst_reason_wins_and_all_are_listed(self):
        why = hardware.gpu_why(gpu_data(0x4 | 0x40 | 0x1))
        self.assertEqual(why["level"], "bad")
        self.assertEqual(why["active"], ["Too hot (hardware)", "Power limit", "Idle"])

    def test_lowered_power_limit_is_explained(self):
        why = hardware.gpu_why(gpu_data(0x4, power=159.6, limit=160.0, default=250.0))
        self.assertIn("below the card's default of 250 W", why["text"])
        facts = dict(why["facts"])
        self.assertEqual(facts["Power"], "159.6 W of 160 W limit")
        self.assertEqual(facts["Default limit"], "250 W (yours is lower)")
        self.assertEqual(facts["Temperature"], "70 °C (slows at 95 °C)")
        self.assertEqual(facts["Core clock"], "1800 MHz of 2000 MHz max")
        normal = hardware.gpu_why(gpu_data(0x4, limit=250.0, default=250.0))
        self.assertIn("normal under full load", normal["text"])
        self.assertEqual(dict(normal["facts"])["Default limit"], "250 W")

    def test_no_gpu_and_no_reasons(self):
        why = hardware.gpu_why({"latest": None, "detail": {}, "error": "nvml.dll was not found"})
        self.assertEqual((why["level"], why["text"]), ("off", "nvml.dll was not found"))
        self.assertEqual(hardware.gpu_why(None)["level"], "off")
        why = hardware.gpu_why(gpu_data(None))
        self.assertEqual(why["level"], "off")
        self.assertEqual(why["active"], [])

    def test_bits_match_the_driver_names(self):
        from vantage import gpu
        self.assertEqual({bit for bit, _, _ in hardware.REASON_ORDER}, {bit for bit, _ in gpu.REASONS})
        self.assertTrue(all(level in ("ok", "info", "warn", "bad") for _, _, level in hardware.REASON_ORDER))
        for bit, _, level in hardware.REASON_ORDER:
            self.assertEqual(level == "bad", bool(bit & gpu.HARDWARE), hex(bit))


# ------------------------------------------------------------------ drive health
class TestDriveHealth(unittest.TestCase):
    def test_verdicts(self):
        cases = [
            (drive(life=95, raw={5: 0, 196: 0}), "good", "95 %"),
            (drive(ssd=False, status="Unknown", raw={"5": 0, "197": 0, "198": 0}), "good", "No bad"),
            (drive(raw={5: 3}), "warn", "swapped 3 worn sectors"),
            (drive(raw={196: 1}), "warn", "swapped 1 worn sector "),
            (drive(raw={197: 2}), "bad", "2 sectors"),
            (drive(raw={"198": 1}), "bad", "1 sector "),
            (drive(life=8), "bad", "8 %"),
            (drive(life=25), "warn", "25 %"),
            (drive(status="Bad"), "bad", "health check failed"),
            (drive(status="Warning"), "warn", "warning"),
        ]
        for info, level, words in cases:
            got = hardware.verdict(info)
            self.assertEqual(got[0], level, (info, got))
            self.assertIn(words, got[2], got)
        self.assertEqual(hardware.verdict(drive(health=None))[0], "unknown")
        self.assertEqual(hardware.verdict(None, sensors_on=False)[:2], ("unknown", "Not read"))
        self.assertEqual(hardware.verdict(None)[:2], ("unknown", "No health data"))

    def test_drives_from_windows_and_the_sensor_reader(self):
        snap = full_snapshot()
        drives = {d["n"]: d for d in hardware.drive_health(snap)}
        self.assertEqual(sorted(drives), ["0", "1"])
        c = drives["0"]  # Windows only (the fake sensor file has no drive 0)
        self.assertEqual(c["letters"], ["C:"])
        self.assertEqual(c["level"], "unknown")
        self.assertEqual(dict(c["facts"])["Space used"], "429 of 537 GB")
        self.assertAlmostEqual(c["used"], 80.0)
        hdd = drives["1"]  # the sensor reader only: the sample hard disk
        self.assertEqual((hdd["raw"], hdd["head"], hdd["level"]), ("Example HDD", "Second drive · Hard drive", "good"))
        facts = dict(hdd["facts"])
        self.assertEqual(facts["Powered on"], "1,234 h (51 days)")
        self.assertEqual(facts["Written"], "1 MB", "from the sector count (2048 x 512 bytes)")
        self.assertEqual(facts["Swapped sectors"], "0")
        self.assertEqual(hdd["age"], 300.0)
        json.dumps(hardware.drive_health(snap))
        self.assertEqual(hardware.drive_health(None), [])

    def test_sensors_off_says_so(self):
        snap = full_snapshot()
        snap["sensors"] = {"state": "missing", "detail": "", "reading": None}
        d = hardware.drive_health(snap)[0]
        self.assertEqual(d["headline"], "Not read")
        self.assertIn("sensor reader", d["text"])

    def test_no_serial_numbers_get_through(self):
        import test_step2 as s2
        data = s2.sample_file(5000.0)
        part = data["hardware"][-1]
        part["serial"] = "ZA1SERIAL9"
        part["health"]["serial"] = "ZA1SERIAL9"
        part["sensors"].append({"type": "Data", "name": "Serial ZA1SERIAL9", "id": "/hdd/1/x", "value": 1})
        snap = full_snapshot()
        snap["sensors"]["reading"] = sensors.parse(data)
        tr = hardware.Tracker()
        tr.add(snap)
        self.assertNotIn("ZA1SERIAL9", json.dumps(tr.view()))


# ------------------------------------------------------------------ readers, core, window
class TestWiring(unittest.TestCase):
    def core(self, tmp, **kw):
        from test_step1 import FakeTray, FakeUi
        return core.Core(tray=FakeTray(), make_ui=FakeUi, settings_path=os.path.join(tmp, "s.json"), **kw)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_readers_feed_the_tracker_and_the_core_answers(self):
        import test_step3 as s3
        r = s3.fake_readers()
        c = self.core(self.tmp, readers=r)
        try:
            for t in (6000.0, 6001.0, 6002.0):
                r.step(t)
            v = c.handle("hardware", ())
            self.assertEqual(v["t"], 6002.0)
            self.assertEqual(v["since"], 6000.0)
            self.assertEqual(v["gpu_seconds"], 3)
            self.assertEqual(v["gpu"]["headline"], "Held back by its power limit")
            self.assertTrue(any(row["group"] == "GPU" for row in v["rows"]))
            pickle.dumps(v)
            self.assertIs(c.handle("hardware_reset", ()), True)
            self.assertEqual(c.handle("hardware", ())["rows"], [])
        finally:
            c.link.close()
            r.stop()

    def test_a_broken_tracker_never_stops_the_readings(self):
        import test_step3 as s3

        class Broken(hardware.Tracker):
            def add(self, snap):
                raise RuntimeError("boom")
        r = s3.fake_readers()
        r.hardware = Broken()
        snap = r.step(7000.0)
        self.assertIsNotNone(snap["gpu"]["latest"])
        self.assertEqual(r.recent.data()["t"], [7000.0])
        r.stop()

    def test_core_without_readers_and_selftest_core(self):
        c = self.core(self.tmp)
        try:
            self.assertIsNone(c.handle("hardware", ()))
            self.assertIs(c.handle("hardware_reset", ()), False)
        finally:
            c.link.close()
        before = set(os.listdir(self.tmp))
        c = core.Core(selftest=True, settings_path=os.path.join(self.tmp, "s.json"))
        try:
            v = c.handle("hardware", ())
            self.assertTrue(v["demo"])
            self.assertIs(c.handle("hardware_reset", ()), False)
        finally:
            c.link.close()
        self.assertEqual(set(os.listdir(self.tmp)), before, "the self-test core wrote nothing")

    def test_demo_has_the_real_shape(self):
        """The self-test's Hardware numbers look like the real ones to the page."""
        tr = hardware.Tracker()
        tr.add(full_snapshot())
        real = json.loads(json.dumps(tr.view()))
        demo = json.loads(json.dumps(readers.demo_hardware(5000.0)))
        self.assertEqual(sorted(real), sorted(demo))
        self.assertEqual(sorted(real["rows"][0]), sorted(demo["rows"][0]))
        self.assertEqual(sorted(real["gpu"]), sorted(demo["gpu"]))
        self.assertEqual(sorted(real["drives"][0]), sorted(demo["drives"][0]))
        self.assertEqual({r["group"] for r in demo["rows"]}, set(hardware.GROUPS))
        self.assertEqual([d["level"] for d in demo["drives"]], ["good", "warn"])
        self.assertEqual(demo["gpu"]["level"], "info")
        # and the demo reading itself has what sensors.parse gives for a drive
        import test_step2 as s2
        parsed = sensors.parse(s2.sample_file(5000.0))["drives"][1]
        demo_drive = readers.demo_snapshot(5000.0)["sensors"]["reading"]["drives"]["1"]
        self.assertEqual(sorted(parsed), sorted(demo_drive))

    def test_window_api(self):
        methods = {n for n in dir(uiwin.Api) if not n.startswith("_")}
        self.assertLessEqual({"hardware", "hardware_reset"}, methods)


class TestPage(unittest.TestCase):
    def setUp(self):
        self.html, self.js = read(os.path.join(UI, "index.html")), read(os.path.join(UI, "app.js"))
        a = self.html.index('data-screen="hardware"')
        self.section = self.html[a:self.html.index("</section>", a)]

    def test_hardware_is_live_now(self):
        self.assertNotIn("Arrives in step", self.section)
        self.assertNotIn("sample", self.section.lower())
        for id_ in ("hw-rows", "hw-why-head", "hw-why-text", "hw-why-facts", "hw-slowdown", "hw-drives",
                    "hw-filter", "hw-reset", "hw-live", "hw-since"):
            self.assertIn(f'id="{id_}"', self.section, id_)

    def test_every_id_and_call_exists(self):
        ids = set(re.findall(r'\bid="([\w-]+)"', self.html))
        used = set(re.findall(r'\$\("([\w-]+)"\)', self.js)) | set(re.findall(r'getElementById\("([\w-]+)"\)', self.js))
        self.assertEqual(sorted(used - ids), [])
        called = set(re.findall(r"\bapi\.(\w+)\(", self.js))
        self.assertLessEqual({"hardware", "hardware_reset"}, called)
        self.assertEqual(sorted(called - {n for n in dir(uiwin.Api) if not n.startswith("_")}), [])

    def test_filter_buttons_match_the_groups(self):
        buttons = re.findall(r'data-v="(\w+)"', self.section[self.section.index('id="hw-filter"'):])[:6]
        self.assertEqual(buttons, ["all", *hardware.GROUPS])

    def test_sensor_names_are_escaped(self):
        render = self.js[self.js.index("function renderHardware"):]
        render = render[:render.index("\n}\n")]
        for text in ("esc(r.short || r.name)", "esc(head)", "esc(detail)", "esc(d.head ||", "esc(d.detail)"):
            self.assertIn(text, render)
        self.assertNotRegex(render, r"\$\{r\.name\}|\$\{d\.(title|head|detail)\}")


class TestReadOnly(unittest.TestCase):
    def test_hardware_module_only_looks(self):
        src = read(os.path.join(ROOT, "vantage", "hardware.py"))
        for word in ("nvidia-smi", "powercfg", "schtasks", "subprocess", "ctypes", "nvml", "open(", "import os",
                     "winreg", "win32"):
            self.assertNotIn(word, src, word)

    def test_reset_is_memory_only(self):
        src = read(os.path.join(ROOT, "vantage", "core.py"))
        reset = src[src.index('if name == "hardware_reset"') + 10:]
        reset = reset[:reset.index("if name ==")]
        self.assertNotRegex(reset, r"save|write|open|Popen|subprocess|run\(")

    def test_no_hardware_writes_anywhere_new(self):
        for name in ("hardware.py", "readers.py", "core.py", "uiwin.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            self.assertEqual(re.findall(r"nvml\w*Set\w*", src), [], name)
            self.assertNotIn("nvidia-smi", src, name)
            self.assertNotIn("powercfg", src, name)


@unittest.skipIf(QUICK, "--quick")
class TestRealReaders(unittest.TestCase):
    def test_real_sample_through_the_tracker(self):
        """Two real read-only samples (no sensor reader started) into a Tracker."""
        import time
        r = readers.Readers()
        try:
            r.step(round(time.time(), 1))
            time.sleep(1.0)
            r.step(round(time.time(), 1))
        finally:
            r.gpu.close()
            r.windows.close()
        v = r.hardware.view()
        ids = {row["id"] for row in v["rows"]}
        self.assertLessEqual({"CPU/load", "Memory/used"}, ids)
        if r.gpu.error is None:
            self.assertIn("GPU/temp", ids)
            if (r.gpu.latest or {}).get("reasons") is not None:  # only NVIDIA's driver tells why a card slows down
                self.assertNotEqual(v["gpu"]["level"], "off")
                self.assertEqual(v["gpu_seconds"], 2)
        self.assertTrue(v["drives"])
        json.dumps(v)


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
