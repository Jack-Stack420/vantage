"""Step 20: the drives in order, the main one first, with one name each (drives.py, names.py), the same on Windows and Linux, and that
a drive's history, min / max and alerts stay with it. Every drive here is made up, except in TestThisComputer (reads only; not
with --quick).

    python tests/test_step20.py             everything
    python tests/test_step20.py --quick     without asking the real computer

The first half is the Windows version's test, run with Windows' wording on both systems; the classes from
TestLinuxDrives on are Linux only, with made-up /sys and /proc folders. Nothing opens a window, and nothing is written outside a
temp folder.
"""
import contextlib
import hashlib
import importlib.util
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
QUICK = "--quick" in sys.argv

import vantage  # noqa: E402
from test_step2 import FakeSource  # noqa: E402
from vantage import alerts, drives, hardware, names, readers, settings, store  # noqa: E402
if vantage.LINUX:
    from vantage.linux import app, disks, hwmon, perf  # noqa: E402

LINUX = unittest.skipUnless(vantage.LINUX, "Linux only")


def load_winperf():
    """winperf.py, also where there is no Windows: only its questions to a drive are used here, with made-up answers."""
    with mock.patch.dict(sys.modules, {} if not vantage.LINUX else {name: mock.Mock(PDH_FMT_DOUBLE=0x200) for name in ("win32pdh", "winreg")}):
        spec = importlib.util.spec_from_file_location("vantage.winperf_test", os.path.join(ROOT, "vantage", "winperf.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


winperf = load_winperf()


class AsWindows(unittest.TestCase):
    """The shared code as Windows runs it."""

    def setUp(self):
        patch = mock.patch.object(drives, "LINUX", False)
        patch.start()
        self.addCleanup(patch.stop)

TB = 10 ** 12


def disk(letters="", busy=1.0):
    return {"letters": letters.split(), "busy": busy, "read": 10.0, "write": 20.0}


def fact(model="Example X1", bus="SATA", ssd=True, main=False, size=TB, ident=None):
    return {"model": model, "size": size, "ssd": ssd, "nvme": bus == "NVMe", "bus": bus, "external": bus == "USB", "main": main,
            "ident": ident or f"serial of {model}"}


def info(temp=40.0, name="Example", ssd=True, nvme=False):
    return {"temp": temp, "age": 1.0, "name": name, "life": None, "hours": None, "cycles": None, "written": None, "read": None,
            "health": {"status": "Good", "ssd": ssd, "nvme": nvme, "raw": {}}}


def snapshot(disks, infos=None, t=0.0):
    return {"t": t, "gpu": {}, "game": None, "windows": {"latest": {"cpu": {}, "memory": {"used": 0}, "net": {}, "volumes": {}, "disks": disks}},
            "sensors": {"state": "on" if infos is not None else "off", "reading": None if infos is None else {"cpu": {}, "drives": infos}}}


def heads(listed):
    return [d["head"] for d in listed]


class TestOrder(AsWindows):
    def order(self, *rows, infos=None):
        """rows: (letters, fact) in Windows' order."""
        found = drives.arrange({str(n): disk(letters) for n, (letters, _) in enumerate(rows)}, infos, {str(n): f for n, (_, f) in enumerate(rows)})
        self.assertEqual(len(found), len(rows), "every drive is listed once")
        return found

    def test_one_drive(self):
        got = self.order(("C:", fact("Samsung SSD 980 PRO 1TB", "NVMe", main=True, size=1000204886016)))
        self.assertEqual((got[0]["head"], got[0]["detail"]), ("Main drive (C:) · SSD", "Samsung 980 Pro · 1 TB"))

    def test_several_nvme(self):
        got = self.order(("F:", fact(bus="NVMe")), ("D:", fact(bus="NVMe")), ("C:", fact(bus="NVMe", main=True)), ("E:", fact(bus="NVMe")))
        self.assertEqual(heads(got), ["Main drive (C:) · SSD", "Second drive (D:) · SSD", "Third drive (E:) · SSD", "Fourth drive (F:) · SSD"])

    def test_main_listed_last_and_two_with_windows(self):
        """Windows' disks 0 and 2 both hold a Windows; the running one is on 2."""
        old, data, new = fact("ADATA SU000"), fact("ST1000DM000-1XX100", ssd=False), fact("Example M2 2TB", "NVMe", main=True)
        self.assertEqual(heads(self.order(("E:", old), ("D:", data), ("C:", new))),
                         ["Main drive (C:) · SSD", "Second drive (E:) · SSD", "Third drive (D:) · Hard drive"])
        old, new = dict(old, main=True), dict(new, main=False)  # the same computer, started from the old one
        self.assertEqual(heads(self.order(("C:", old), ("D:", data), ("E:", new))),
                         ["Main drive (C:) · SSD", "Second drive (E:) · SSD", "Third drive (D:) · Hard drive"])

    def test_no_letter_or_model_decides_the_main_one(self):
        got = self.order(("C:", fact("Samsung SSD 990 PRO", "NVMe")), ("W:", fact("ST1", ssd=False, main=True)))
        self.assertEqual(heads(got), ["Main drive (W:) · Hard drive", "Second drive (C:) · SSD"])

    def test_every_kind_and_usb_last(self):
        got = self.order(("A:", fact("Stick", "USB", None)), ("B:", fact("Case", "USB", True)), ("G:", fact("?", "", None)), ("H:", fact("HD", ssd=False)),
                         ("I:", fact("SA")), ("J:", fact("NV", "NVMe")), ("C:", fact("SA2", main=True)))
        self.assertEqual(heads(got), ["Main drive (C:) · SSD", "Second drive (J:) · SSD", "Third drive (I:) · SSD", "Fourth drive (H:) · Hard drive",
                                      "Fifth drive (G:)", "Sixth drive (A:) · USB drive", "Seventh drive (B:) · USB SSD"])

    def test_windows_on_a_usb_drive(self):
        self.assertEqual(heads(self.order(("D:", fact(bus="NVMe")), ("C:", fact("S", "USB", None, main=True)))),
                         ["Main drive (C:) · USB drive", "Second drive (D:) · SSD"])

    def test_several_letters_and_none(self):
        got = self.order(("", fact("A")), ("G: E:", fact("B")), ("F:", fact("D")), ("C: D:", fact("E", main=True)))
        self.assertEqual(heads(got), ["Main drive (C: D:) · SSD", "Second drive (E: G:) · SSD", "Third drive (F:) · SSD", "Fourth drive · SSD"])

    def test_nothing_known(self):
        got = drives.arrange({"1": disk("D:"), "0": disk(""), "2": disk("C:")})
        self.assertEqual(heads(got), ["First drive (C:)", "Second drive (D:)", "Third drive"])
        self.assertFalse(any(d["main"] for d in got), "never claimed when Windows doesn't say")

    def test_kind_from_the_sensor_reader(self):
        kinds = {}
        both = {"0": disk("D:"), "1": disk("E:"), "2": disk("F:")}
        told = {"0": info(ssd=False), "1": info(nvme=True), "2": info()}
        behind_raid = {"2": fact("R", "RAID", True)}
        want = ["First drive (E:) · SSD", "Second drive (F:) · SSD", "Third drive (D:) · Hard drive"]
        self.assertEqual(heads(drives.arrange(both, told, behind_raid, kinds=kinds)), want)
        self.assertEqual(heads(drives.arrange(both, {}, behind_raid, kinds=kinds)), want, "remembered while the reader is off")
        self.assertEqual(heads(drives.arrange({"0": disk("D:")}, {"0": info(ssd=False)}, {"0": fact("X", "USB", None)})), ["First drive (D:) · USB drive"])

    def test_the_same_whatever_windows_numbers_are(self):
        rows = [("C:", fact("A", main=True)), ("D:", fact("B")), ("E:", fact("C", ssd=False)), ("F:", fact("D", "USB", None)), ("G:", fact("E", "NVMe"))]
        want = heads(self.order(*rows))
        for turn in range(1, 5):
            self.assertEqual(heads(self.order(*rows[turn:], *rows[:turn])), want)
        self.assertEqual(heads(self.order(*rows[::-1])), want)

    def test_more_than_ten(self):
        got = self.order(*[(f"{chr(67 + i)}:", fact(main=i == 0)) for i in range(12)])
        self.assertEqual([d["what"] for d in got][9:], ["Tenth drive (L:)", "Drive 11 (M:)", "Drive 12 (N:)"])


MB, GB = 10 ** 6, 10 ** 9


class TestSpace(AsWindows):
    """How full a drive is, in words: drives.space(), and the same on every screen."""

    def snap(self, letters, volumes, size=64 * GB):
        """One USB stick beside the main drive. volumes: {letter: (total, free)}"""
        snap = snapshot({"0": disk("C:"), "1": disk(letters)})
        snap["windows"]["latest"]["volumes"] = {x: {"total": t, "free": f} for x, (t, f) in {"C:": (TB, TB // 2), **volumes}.items()}
        return drives.Names().apply(snap, {0: fact(main=True), 1: fact("Stick", "USB", None, size=size)})

    def space(self, *args, **more):
        return self.snap(*args, **more)["drives"][1]["space"]

    def test_a_small_partition_on_a_big_stick(self):
        """The case that showed "0 of 0 GB": a big stick whose only letter is a small partition."""
        got = self.space("F:", {"F:": (500 * MB, 480 * MB)})
        self.assertEqual(got["text"], "20 of 500 MB")
        self.assertEqual(got["note"], "F: is only 500 MB of this 64 GB drive. The rest has no drive letter.")
        self.assertAlmostEqual(got["percent"], 20 / 500 * 100)

    def test_amounts(self):
        for used, total, want in ((429 * GB, 537 * GB, "429 of 537 GB"), (1100 * GB, 2000 * GB, "1,100 of 2,000 GB"), (300 * MB, 8 * GB, "300 MB of 8 GB"),
                                  (0, 500 * MB, "0 of 500 MB"), (0, 8 * GB, "0 of 8 GB"), (20_000, 100 * MB, "20 KB of 100 MB"), (1, 100 * MB, "1 KB of 100 MB"),
                                  (1.5 * GB, 1.9 * GB, "1.5 of 1.9 GB"), (999.9 * MB, 5 * GB, "1 of 5 GB"), (900_000, 900_000, "900 of 900 KB")):
            self.assertEqual(self.space("F:", {"F:": (total, total - used)}, size=total)["text"], want)

    def test_never_zero_of_zero(self):
        for power in range(3, 14):
            for total in (10 ** power, 4 * 10 ** power, 9.996 * 10 ** power):
                self.assertNotRegex(self.space("F:", {"F:": (total, 0)}, size=total)["text"], r"(^|of )0 ", total)

    def test_a_letter_that_cannot_be_read(self):
        for volumes in ({}, {"F:": (0, 0)}):
            got = self.space("F:", volumes)
            self.assertEqual((got["text"], got["percent"]), ("Space can't be read", None))
            self.assertIn("Windows can't read F:", got["note"])

    def test_no_letter(self):
        got = self.space("", {})
        self.assertEqual((got["text"], got["percent"]), ("No drive letter", None))

    def test_several_letters(self):
        got = self.space("F: G:", {"F:": (30 * GB, 15 * GB), "G:": (30 * GB, 25 * GB)})
        self.assertEqual((got["text"], got["note"]), ("20 of 60 GB", ""))
        got = self.space("F: G:", {"F:": (500 * MB, 0), "G:": (GB, 0)})
        self.assertEqual(got["note"], "F: and G: are only 1.5 GB of this 64 GB drive. The rest has no drive letter.")
        got = self.space("F: G:", {"F:": (500 * MB, 0)})
        self.assertEqual(got["note"], "Without G:, which Windows can't read.", "the rest may be on G:")

    def test_a_normal_drive_has_no_note(self):
        self.assertEqual(self.snap("F:", {"F:": (63 * GB, GB)})["drives"][0]["space"], {"text": "500 of 1,000 GB", "note": "", "percent": 50.0})
        self.assertEqual(self.space("F:", {"F:": (63 * GB, GB)})["note"], "")
        self.assertEqual(self.space("F:", {"F:": (500 * MB, GB)}, size=None)["note"], "", "the drive's own size isn't known")
        self.assertEqual(self.space("F:", {"F:": (500 * MB, GB)})["percent"], 0, "more free than there is")

    def test_nothing_is_claimed_before_windows_was_read(self):
        snap = snapshot({}, {0: info()})
        snap["windows"] = {"latest": None}
        self.assertEqual(drives.Names().apply(snap, {})["drives"][0]["space"], {"text": "", "note": "", "percent": None})
        self.assertFalse([f for f in hardware.drive_health(snap)[0]["facts"] if "pace" in f[0]])

    def test_everywhere_the_same(self):
        for letters, volumes, label in (("F:", {"F:": (500 * MB, 480 * MB)}, "Space used"), ("F:", {}, "Space"), ("", {}, "Space")):
            snap = self.snap(letters, volumes)
            space, health = snap["drives"][1]["space"], hardware.drive_health(snap)[1]
            facts = dict(health["facts"])
            self.assertEqual((facts[label], facts["About its space"], health["used"]), (space["text"], space["note"], space["percent"]))
            snap.pop("drives")
            self.assertEqual(drives.listed(snap)[1]["space"]["text"], space["text"], "a snapshot without names")
        with open(os.path.join(ROOT, "vantage", "ui", "app.js"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("a.space ||", page)
        self.assertNotIn("w.volumes", page, "the page works nothing out itself")

    def test_readings_text(self):
        snap = readers.demo_snapshot(1000.0)
        snap["windows"]["latest"]["volumes"]["D:"] = {"total": 500 * MB, "free": 480 * MB}
        drives.Names().apply(snap, {0: fact(size=64 * GB), 1: fact(main=True)})
        self.assertIn("; 20 of 500 MB; D: is only 500 MB of this 64 GB drive.", "\n".join(readers.describe(snap)))


class TestNames(AsWindows):
    def test_models(self):
        for raw, want in (("Samsung SSD 970 EVO Plus 1TB", "Samsung 970 Evo Plus"), ("WDC WD10EZEX-08WN4A0", "Western Digital WD10EZEX"),
                          ("CT1000MX500SSD1", "Crucial MX500"), ("ST2000DM008-2FR102", "Seagate ST2000DM008"), ("ADATA SU000 ", "ADATA SU000"),
                          ("KINGSTON Kingston DataTraveler DataTraveler", "Kingston DataTraveler"), ("Generic Flash Disk", ""), ("", ""), (None, "")):
            self.assertEqual(" ".join(names.drive(raw)).strip(), want, raw)

    def test_sizes_as_on_the_box(self):
        self.assertEqual([names.size(x) for x in (512110190592, 500107862016, 1000204886016, 1024209543168, 2048000000000, 1920383410176, 4000787030016, 0, None)],
                         ["512 GB", "500 GB", "1 TB", "1 TB", "2 TB", "1.92 TB", "4 TB", "", ""])


class TestRegister(AsWindows):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "data", "drives.json")

    def test_keys_stay_with_their_drive(self):
        self.assertEqual(drives.Register(self.path).keys({"0": "a", "1": "b"}), {"0": 0, "1": 1}, "the numbers older history used")
        self.assertEqual(drives.Register(self.path).keys({"0": "b", "1": "a"}), {"0": 1, "1": 0}, "numbered the other way round")
        self.assertEqual(drives.Register(self.path).keys({"0": "new", "1": "b", "2": "later"}), {"0": 100, "1": 1, "2": 101}, "a new one gets no old history")
        self.assertEqual(drives.Register(self.path).keys({"0": "a", "7": "later"}), {"0": 0, "7": 101}, "and an old one its own back")

    def test_a_first_second_without_drives(self):
        """The register is made from the first real list, or every drive would lose the history it has."""
        n = drives.Names(drives.Register(self.path))
        early = snapshot({}, {0: info()})
        early["windows"] = {"latest": None}
        n.apply(early, {})
        n.apply(snapshot({}), {})
        self.assertEqual([d["key"] for d in n.apply(snapshot({"0": disk("D:"), "1": disk("C:")}), {0: fact("A"), 1: fact("B", main=True)})["drives"]], ["1", "0"])

    def test_two_that_say_the_same(self):
        got = drives.Register().keys({"0": "same", "1": "same"})
        self.assertEqual(len(set(got.values())), 2)

    def test_no_serial_in_the_file(self):
        drives.Register(self.path).keys({"0": "SERIAL-1|Model|5"})
        with open(self.path, encoding="utf-8") as f:
            text = f.read()
        self.assertNotRegex(text, "SERIAL|Model")

    def test_damaged_file_is_kept_aside(self):
        os.makedirs(os.path.dirname(self.path))
        for i, text in enumerate(("{", "[]", '{"salt": "x", "next": 1, "drives": {"a": "b"}}')):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(text)
            with mock.patch.object(drives.time, "strftime", return_value=str(i)):
                self.assertEqual(drives.Register(self.path).keys({"3": "a"}), {"3": 3})
            self.assertTrue(os.path.exists(f"{self.path}.broken-{i}"))

    def test_a_folder_that_cannot_be_written(self):
        with mock.patch.object(drives.os, "replace", side_effect=PermissionError):
            r = drives.Register(self.path)
            self.assertEqual(r.keys({"0": "a"}), {"0": 0})
            self.assertEqual(r.keys({"4": "a"}), {"4": 0})

    def test_a_file_that_cannot_be_read_is_not_written_over(self):
        drives.Register(self.path).keys({"0": "a"})
        with open(self.path, "rb") as f:
            before = f.read()
        with mock.patch("builtins.open", side_effect=PermissionError):
            r = drives.Register(self.path)
        r.keys({"0": "b"})
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), before)


OLD, NEW, HDD = fact("Old", ident="OLD"), fact("New", "NVMe", ident="NEW"), fact("Big", ssd=False, ident="HDD")


class TestStaysWithItsDrive(AsWindows):
    """The same three drives before and after another start: other disk numbers, another main drive."""

    def setUp(self):
        super().setUp()
        self.names = drives.Names()
        self.before = ({"0": disk("C:", 10.0), "1": disk("D:", 20.0)}, {0: dict(OLD, main=True), 1: HDD}, {0: info(41, "Old"), 1: info(42, "Big", False)})
        self.after = ({"0": disk("D:", 21.0), "1": disk("C:", 30.0), "2": disk("E:", 11.0)}, {0: HDD, 1: dict(NEW, main=True), 2: OLD},
                      {0: info(43, "Big", False), 1: info(44, "New", nvme=True), 2: info(45, "Old")})

    def snap(self, now, t=0.0):
        disks, facts, infos = now
        return self.names.apply(snapshot(disks, infos, t), facts)

    def restart(self):
        self.names._sensor = {}

    def test_history(self):
        first = store.extract(self.snap(self.before))
        self.assertEqual((first["disk.0.busy"], first["disk.0.temp"], first["disk.1.busy"]), (10.0, 41, 20.0))
        self.restart()
        second = store.extract(self.snap(self.after))
        self.assertEqual((second["disk.0.busy"], second["disk.0.temp"]), (11.0, 45), "the old drive")
        self.assertEqual((second["disk.1.busy"], second["disk.1.temp"]), (21.0, 43), "the hard drive")
        self.assertEqual((second["disk.100.busy"], second["disk.100.temp"]), (30.0, 44), "the new one starts its own")

    def test_min_and_max_and_the_order_of_the_table(self):
        tracker = hardware.Tracker()
        tracker.add(self.snap(self.before))
        self.restart()
        tracker.add(self.snap(self.after))
        rows = [r for r in tracker.view()["rows"] if r["id"].endswith(".busy")]
        self.assertEqual([(r["name"], r["min"], r["max"]) for r in rows],
                         [("Main drive (C:) busy", 30.0, 30.0), ("Second drive (E:) busy", 10.0, 11.0), ("Third drive (D:) busy", 20.0, 21.0)])

    def test_unplugged_and_back(self):
        tracker = hardware.Tracker()
        tracker.add(self.snap(self.after))
        disks, facts, infos = self.after
        less = ({n: d for n, d in disks.items() if n != "2"}, {n: f for n, f in facts.items() if n != 2}, infos)
        snap = self.snap(less)
        self.assertEqual(heads(snap["drives"]), ["Main drive (C:) · SSD", "Second drive (D:) · Hard drive"], "though the sensor reader still names it")
        tracker.add(snap)
        self.assertFalse([r for r in tracker.view()["rows"] if "E:" in r["name"]])
        tracker.add(self.snap(({**disks, "2": disk("E:", 5.0)}, facts, infos)))
        self.assertEqual([(r["min"], r["max"]) for r in tracker.view()["rows"] if r["name"] == "Second drive (E:) busy"], [(5.0, 11.0)])

    def test_alert(self):
        told = []
        a = alerts.Alerts(settings.clean({"alert_drive_temp": 60}), notify=lambda *x: told.append(x) or True)
        self.before[2][0]["temp"] = self.after[2][2]["temp"] = 70.0  # the old drive, under both numbers
        for t in range(12):
            a.add(self.snap(self.before, 1000.0 + t))
        self.restart()
        for t in range(12, 30):
            a.add(self.snap(self.after, 1000.0 + t))
        self.assertEqual(told, [("Main drive (C:) is hot", told[0][1])], "one alert, not a second one after the move")
        self.assertIn("Main drive (C:) · SSD · Old at 70 °C", told[0][1])
        self.assertEqual(len(a.view()["active"]), 1)
        a.add(self.snap(self.before[:2] + ({1: info(42, "Big", False)},), 1031.0))
        self.assertEqual(a.view()["active"], [], "its temperature is gone: the alert ends")

    def test_an_unplugged_drives_alert_ends(self):
        a = alerts.Alerts(settings.clean({"alert_drive_temp": 60}))
        self.after[2][2]["temp"] = 70.0
        for t in range(12):
            a.add(self.snap(self.after, 1000.0 + t))
        self.assertEqual(len(a.view()["active"]), 1)
        disks, facts, infos = self.after
        a.add(self.snap(({n: d for n, d in disks.items() if n != "2"}, {n: f for n, f in facts.items() if n != 2}, infos), 1013.0))
        self.assertEqual(a.view()["active"], [])

    def test_a_swapped_drive_does_not_get_the_old_ones_temperature(self):
        self.snap(({"0": disk("C:"), "1": disk("E:")}, {0: dict(NEW, main=True), 1: OLD}, {0: info(30, "New"), 1: info(50, "Old")}))
        swapped = ({"0": disk("C:"), "1": disk("E:")}, {0: dict(NEW, main=True), 1: fact("Other", ident="OTHER")}, {0: info(30, "New"), 1: info(50, "Old")})
        for _ in range(2):
            snap = self.snap(swapped)
            self.assertEqual(set(snap["sensors"]["reading"]["drives"]), {0})
            self.assertEqual([d["detail"] for d in snap["drives"]], ["New · 1 TB", "Other · 1 TB"])
        self.names.apply(snapshot(swapped[0]), swapped[1])  # the sensor reader is started again and finds the new drive
        snap = self.snap(swapped[:2] + ({0: info(30, "New"), 1: info(33, "Other")},))
        self.assertEqual(set(snap["sensors"]["reading"]["drives"]), {0, 1})

    def test_a_second_without_windows_readings(self):
        disks, facts, infos = self.after
        facts = {n: dict(f, letters=disks[str(n)]["letters"]) for n, f in facts.items()}
        want = heads(self.snap((disks, facts, infos))["drives"])
        snap = snapshot({}, infos)
        snap["windows"] = {"latest": None, "error": "x"}
        self.assertEqual(heads(self.names.apply(snap, facts)["drives"]), want)

    def test_the_ident_stays_out_of_the_snapshot(self):
        self.assertNotRegex(json.dumps(self.snap(self.after)), "OLD|NEW|HDD")


class TestEverywhereTheSame(AsWindows):
    def test_all_screens(self):
        snap = readers.demo_snapshot(1000.0)
        want = ["Main drive (C:) · SSD", "Second drive (D:) · Hard drive"]
        self.assertEqual(heads(drives.listed(snap)), want)
        self.assertEqual(heads(hardware.drive_health(snap)), want)
        self.assertEqual(list(dict.fromkeys(r["drive"][0] for r in hardware.rows(snap) if "drive" in r)), want)
        self.assertEqual(list(dict.fromkeys(r["drive"][0] for r in readers.demo_hardware(1000.0)["rows"] if "drive" in r)), want)
        lines = [line for line in readers.describe(snap) if " drive (" in line and "busy" in line]
        self.assertEqual([line.split(":) ")[0] for line in lines], ["Main drive (C", "Second drive (D"])
        self.assertIn("drives Main drive (C:): 36 °C, Second drive (D:): 31 °C", "\n".join(readers.describe(snap)))

    def test_the_page_uses_that_order(self):
        with open(os.path.join(ROOT, "vantage", "ui", "app.js"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("const listed = snap.drives ||", page)
        with open(os.path.join(ROOT, "vantage", "packaged.py"), encoding="utf-8") as f:
            self.assertIn('"vantage.drives"', f.read())


class DriveSource(FakeSource):
    """Windows with made-up drives that can change."""

    def __init__(self):
        super().__init__()
        self.disks = {0: disk("E:"), 1: disk("C:")}
        self.about = {0: OLD, 1: dict(NEW, main=True)}
        self.asked = 0

    def facts(self, letters):
        self.asked += 1
        if self.about is None:
            raise OSError("Windows doesn't answer")
        return {n: dict(self.about.get(n) or {}, letters=has) for n, has in letters.items()}


class FakeGpu:
    game_pid, latest, error = None, None, None

    def step(self, t):
        pass

    def data(self):
        return {"latest": None, "detail": {}, "error": None, "all": [], "game": None}


class TestReader(AsWindows):
    def setUp(self):
        super().setUp()
        self.source = DriveSource()
        self.r = readers.Readers(gpu=FakeGpu(), windows=readers.WindowsReader(lambda: self.source))

    def heads(self, t):
        return heads(self.r.step(t)["drives"])

    def test_adding_removing_and_swapping(self):
        self.assertEqual(self.heads(1.0), ["Main drive (C:) · SSD", "Second drive (E:) · SSD"])
        self.heads(2.0)
        self.assertEqual(self.source.asked, 1, "asked when the drives change and every 30 s, not every second")
        self.source.disks[2] = disk("D:")
        self.source.about[2] = fact("Faster", "NVMe")
        self.assertEqual(self.heads(3.0), ["Main drive (C:) · SSD", "Second drive (D:) · SSD", "Third drive (E:) · SSD"], "in the same second")
        del self.source.disks[0]
        self.assertEqual(self.heads(4.0), ["Main drive (C:) · SSD", "Second drive (D:) · SSD"])
        self.source.about[2] = HDD  # another drive under the same number, e.g. while the computer slept
        self.assertEqual(self.heads(40.0), ["Main drive (C:) · SSD", "Second drive (D:) · Hard drive"])

    def test_a_new_drives_space_is_read_at_once(self):
        """Without waiting for the 30 s round, and once more a moment later when Windows wasn't ready."""
        volumes = {"C:": (TB, GB), "E:": (TB, GB)}
        self.source.volumes = lambda: dict(volumes)
        text = lambda t: self.r.step(t)["drives"][-1]["space"]["text"]  # noqa: E731
        text(1.0)
        self.source.disks[2], self.source.about[2] = disk("F:"), fact("Stick", "USB", None)
        self.assertEqual(text(2.0), "Space can't be read")
        volumes["F:"] = (500 * MB, 480 * MB)
        self.assertEqual(text(5.0), "20 of 500 MB")
        self.source.disks[3], self.source.about[3], volumes["G:"] = disk("G:"), fact("Stick 2", "USB", None), (8 * GB, 0)
        self.assertEqual(text(6.0), "8 of 8 GB")

    def test_windows_does_not_answer(self):
        self.source.about = None
        self.assertEqual(self.heads(1.0), ["First drive (C:)", "Second drive (E:)"])
        self.source.about = {0: None, 1: None}
        self.assertEqual(self.heads(40.0), ["First drive (C:)", "Second drive (E:)"])

    def test_a_failure_in_the_naming_still_lists_them(self):
        with mock.patch.object(self.r.names, "apply", side_effect=RuntimeError):
            snap = self.r.step(1.0)
        self.assertEqual(len(drives.listed(snap)), 2)
        self.assertEqual(len(hardware.drive_health(snap)), 2)


def descriptor(model, bus, serial=b"SERIAL1", removable=0, vendor=b""):
    text = vendor + b"\0" + model + b"\0" + serial + b"\0"
    at = 40 + len(vendor) + 1
    return struct.pack("<IIBBBBIIIII", 40, 40 + len(text), 0, 0, removable, 1, 40 if vendor else 0, at, 0, at + len(model) + 1, bus).ljust(40, b"\0") + text


def geometry(size):
    return struct.pack("<q4Iq", 0, 0, 0, 0, 512, size)


class TestWindowsAnswers(AsWindows):
    """winperf's questions, against made-up answers."""

    def facts(self, first, seek=b"", size=b""):
        return winperf.drive_facts(3, lambda path, questions: [first, seek, size])

    def test_each_kind(self):
        still, turning = struct.pack("<IIB", 12, 12, 0).ljust(12, b"\0"), struct.pack("<IIB", 12, 12, 1).ljust(12, b"\0")
        f = self.facts(descriptor(b"Example M2 2TB", 17), still, geometry(2 * TB))
        self.assertEqual((f["model"], f["ssd"], f["nvme"], f["bus"], f["external"], f["size"]), ("Example M2 2TB", True, True, "NVMe", False, 2 * TB))
        self.assertEqual([self.facts(descriptor(b"X", 11), s)["ssd"] for s in (still, turning, b"")], [True, False, None])
        stick = self.facts(descriptor(b"Cruzer", 7, removable=1, vendor=b"SanDisk"), still)
        self.assertEqual((stick["model"], stick["ssd"], stick["external"], stick["size"]), ("SanDisk Cruzer", None, True, None))
        self.assertEqual([self.facts(descriptor(b"Case", 7), s)["ssd"] for s in (still, turning)], [True, None], "a USB case often says \"turning\"")
        self.assertEqual(self.facts(descriptor(b"X", 99))["bus"], "")

    def test_no_answer(self):
        self.assertIsNone(winperf.drive_facts(3, lambda *a: None))
        self.assertIsNone(self.facts(b""))
        self.assertIsNone(self.facts(b"\0" * 12))

    def test_main_drive(self):
        letters = {0: ["E:"], 2: ["C:", "D:"]}
        volume = lambda: (r"\\?\Volume{example}", "C:")  # noqa: E731
        extents = lambda *numbers: (lambda path, q: [struct.pack("<II", len(numbers), 0) + b"".join(struct.pack("<IIqq", n, 0, 0, 1) for n in numbers)])  # noqa: E731
        self.assertEqual(winperf.main_drive(letters, volume, extents(0)), 0, "what Windows says goes before any letter")
        self.assertEqual(winperf.main_drive(letters, volume, extents(2, 0)), 2)
        self.assertEqual(winperf.main_drive(letters, volume, lambda *a: None), 2, "else the drive with the Windows folder's letter")
        self.assertEqual(winperf.main_drive(letters, volume, lambda *a: [b""]), 2)
        self.assertIsNone(winperf.main_drive(letters, lambda: (None, ""), lambda *a: None))

    def test_one_failure_does_not_take_the_others(self):
        source = object.__new__(winperf.WindowsSource)
        def one(n):
            if n == 1:
                raise OSError
            return fact(f"D{n}")
        with mock.patch.object(winperf, "drive_facts", one), mock.patch.object(winperf, "main_drive", side_effect=OSError):
            got = source.facts({0: ["C:"], 1: ["D:"]})
        self.assertEqual(got[1], {"main": False, "letters": ["D:"]})
        self.assertEqual(got[0]["model"], "D0")


@unittest.skipIf(QUICK or vantage.LINUX, "Windows only, not with --quick")
class TestThisWindowsComputer(AsWindows):
    def test_reads_only(self):
        source = winperf.WindowsSource()
        try:
            disks = source.counters()["disks"]
            facts = source.facts({n: d["letters"] for n, d in disks.items()})
        finally:
            source.close()
        got = drives.arrange({str(n): d for n, d in disks.items()}, {}, {str(n): f for n, f in facts.items()})
        self.assertEqual(len(got), len(disks))
        self.assertEqual([d["main"] for d in got], [True] + [False] * (len(got) - 1))
        self.assertIn(os.environ["SystemRoot"][:2].upper(), got[0]["letters"])


# ---------------------------------------------------------------- Linux: the same rules, other facts
def put(root, path, text):
    path = os.path.join(root, *path.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(text, bytes) else "w") as f:
        f.write(text)


class Computer:
    """Made-up /sys, /run and /proc folders with drives that can come, go and change their names."""
    NVME, SATA, USB = "pci0/{0}/nvme/nvme{0}", "pci0/ata{0}/host{0}/target{0}:0:0/{0}:0:0:0", "pci0/usb1/1-{0}/1-{0}:1.0/host{0}/target{0}:0:0/{0}:0:0:0"

    def __init__(self, root):
        self.root, self.seq, self.mounts, self.sizes = root, 0, [], {}
        for folder in ("sys/block", "sys/class/block", "proc"):
            os.makedirs(os.path.join(root, folder))
        self.mount()

    def add(self, name, place, model, gb=1000, wwid=None, parts=1, seq=None, **files):
        self.seq += 1
        device = os.path.join(self.root, "sys/devices", place.format(self.seq))
        os.makedirs(device, exist_ok=True)
        block = os.path.join(self.root, "sys/block", name)
        os.makedirs(block)
        os.symlink(device, os.path.join(block, "device"))
        put(self.root, os.path.relpath(device, self.root) + "/model", model + "\n")
        for file, text in dict({"dev": f"8:{self.seq}", "diskseq": str(seq or self.seq), "size": str(int(gb * GB / 512)), "queue__rotational": "0",
                                "removable": "0", "wwid": wwid if wwid is not None else f"id.{model}"}, **files).items():
            put(block, file.replace("__", "/"), text if isinstance(text, bytes) else text + "\n")
        for n in range(1, parts + 1):
            part = f"{name}{'p' if name[-1].isdigit() else ''}{n}"
            put(block, f"{part}/partition", f"{n}\n")
            os.symlink(os.path.join(block, part), os.path.join(self.root, "sys/class/block", part))

    def over(self, name, *parts):
        """A volume (LVM, RAID, encryption) over these partitions."""
        for part in parts:
            os.makedirs(os.path.join(self.root, "sys/block", name, "slaves", part))
        os.symlink(os.path.join(self.root, "sys/block", name), os.path.join(self.root, "sys/class/block", name))

    def remove(self, name):
        for link in os.listdir(os.path.join(self.root, "sys/class/block")):
            if link.startswith(name):
                os.unlink(os.path.join(self.root, "sys/class/block", link))
        shutil.rmtree(os.path.join(self.root, "sys/block", name))

    def rename(self, was, name):
        os.rename(os.path.join(self.root, "sys/block", was), os.path.join(self.root, "sys/block", name))

    def mount(self, **folders):
        """device="/folder", or device=("/folder", total, free); total None: it can't be read. Underscores in no names."""
        self.mounts, self.sizes = [], {}
        for device, where in folders.items():
            where, total, free = where if isinstance(where, tuple) else (where, 900 * GB, 400 * GB)
            self.mounts.append(SimpleNamespace(device=f"/dev/{device}", mountpoint=where))
            self.sizes[where] = (total, free)
        put(self.root, "proc/self/mounts", repr(self.mounts))

    def usage(self, where):
        total, free = self.sizes[where]
        if total is None:
            raise PermissionError(where)
        return SimpleNamespace(total=total, used=total - free, free=free)

    @contextlib.contextmanager
    def running(self):
        """What psutil says is mounted. (realpath of a made-up /dev/sda1 is itself.)"""
        with mock.patch.object(perf.psutil, "disk_partitions", side_effect=lambda all: self.mounts), \
                mock.patch.object(perf.psutil, "disk_usage", side_effect=self.usage):
            yield

    def readers(self, register=None):
        known = disks.Drives(self.root + "/sys", self.root + "/run")
        r = readers.Readers(gpu=FakeGpu(), windows=readers.WindowsReader(lambda: perf.LinuxSource(self.root + "/proc", self.root + "/sys", drives=known)),
                            switch=hwmon.Sensors(self.root + "/sys", self.root + "/proc", drives=known), register=register)
        return r


@LINUX
class LinuxCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.pc = Computer(tmp.name)
        run = self.pc.running()
        run.__enter__()
        self.addCleanup(run.__exit__, None, None, None)
        put(self.tmp, "proc/meminfo", "MemTotal: 1000 kB\nMemAvailable: 600 kB\n")
        put(self.tmp, "proc/loadavg", "0 0 0 1/2 3\n")
        self.path = os.path.join(self.tmp, "drives.json")

    def drives(self, t=1.0, r=None):
        return (r or self.pc.readers()).step(t)["drives"]


class TestLinuxDrives(LinuxCase):
    def test_every_kind_the_main_one_first_and_usb_last(self):
        self.pc.add("nvme0n1", Computer.NVME, "Example Fast")
        self.pc.add("sda", Computer.USB, "Stick", removable="1", queue__rotational="1")
        self.pc.add("sdb", Computer.SATA, "ST2000DM008-2FR102", gb=2000, queue__rotational="1")
        self.pc.add("sdc", Computer.SATA, "Samsung SSD 870 EVO 500GB", gb=500)
        self.pc.add("sdd", Computer.SATA, "CT1000MX500SSD1")
        self.pc.add("vda", "pci0/virtio1", "")
        self.pc.mount(sdd1="/", nvme0n1p1="/data", sda1="/a")
        got = self.drives()
        self.assertEqual(heads(got), ["Main drive · SSD", "Second drive · SSD", "Third drive · SSD", "Fourth drive · Hard drive", "Fifth drive",
                                      "Sixth drive · USB drive"])
        self.assertEqual([d["detail"] for d in got], ["Crucial MX500 · 1 TB", "Example Fast · 1 TB", "Samsung 870 Evo · 500 GB",
                                                      "Seagate ST2000DM008 · 2 TB", "1 TB", "Stick · 1 TB"])
        self.assertEqual([d["bus"] for d in got], ["SATA", "NVMe", "SATA", "SATA", "Virtual", "USB"])

    def test_one_drive(self):
        self.pc.add("nvme0n1", Computer.NVME, "Samsung SSD 980 PRO 1TB")
        self.pc.mount(nvme0n1p1="/")
        got = self.drives()
        self.assertEqual([(d["head"], d["detail"], d["main"], d["key"]) for d in got], [("Main drive · SSD", "Samsung 980 Pro · 1 TB", True, "0")])

    def test_main_through_encryption(self):
        self.pc.add("nvme0n1", Computer.NVME, "A")
        self.pc.add("nvme1n1", Computer.NVME, "B")
        self.pc.over("dm-0", "nvme1n1p1")
        self.pc.over("dm-1", "dm-0")
        self.pc.mount(**{"dm-1": "/"})
        self.assertEqual([d["raw"] for d in self.drives()], ["B", "A"])

    def test_linux_on_a_usb_drive(self):
        self.pc.add("nvme0n1", Computer.NVME, "A")
        self.pc.add("sda", Computer.USB, "Case")
        self.pc.mount(sda1="/")
        self.assertEqual(heads(self.drives()), ["Main drive · USB SSD", "Second drive · SSD"])

    def test_the_system_does_not_say(self):
        """A live stick runs from memory: no drive holds /."""
        self.pc.add("nvme0n1", Computer.NVME, "A")
        self.pc.add("sda", Computer.SATA, "B")
        got = self.drives()
        self.assertEqual(heads(got), ["First drive · SSD", "Second drive · SSD"])
        self.assertFalse(any(d["main"] for d in got))

    def test_outside_the_case(self):
        self.pc.add("nvme0n1", "pci0/thunder/{0}/nvme/nvme{0}", "Thunderbolt case")
        put(self.tmp, "sys/devices/pci0/thunder/removable", "removable\n")
        self.pc.add("mmcblk0", "pci0/mmc0/mmc0:0001", "", device__type="SD", device__name="CARD")
        self.pc.add("mmcblk1", "pci0/mmc1/mmc1:0001", "", device__type="MMC", device__name="CHIP")
        self.pc.add("mmcblk1boot0", "pci0/mmc1/mmc1:0001x", "", device__name="CHIP")
        self.pc.add("sda", Computer.SATA, "Disk", queue__rotational="1")
        self.pc.mount(sda1="/")
        self.assertEqual([(d["head"], d["bus"]) for d in self.drives()], [("Main drive · Hard drive", "SATA"), ("Second drive · SSD", "eMMC"),
                         ("Third drive · External drive", "SD card"), ("Fourth drive · External SSD", "NVMe")])

    def test_mounting_one_moves_nothing(self):
        for name, model in (("sda", "A"), ("sdb", "B"), ("sdc", "C")):
            self.pc.add(name, Computer.SATA, model)
        self.pc.mount(sda1="/")
        r = self.pc.readers()
        self.assertEqual([d["raw"] for d in self.drives(1.0, r)], ["A", "B", "C"])
        self.pc.mount(sda1="/", sdc1="/a")
        got = self.drives(2.0, r)
        self.assertEqual([d["raw"] for d in got], ["A", "B", "C"])
        self.assertEqual(got[2]["space"]["text"], "500 of 900 GB", "seen in the same second")

    def test_plugged_in_and_out(self):
        self.pc.add("sda", Computer.USB, "Stick", removable="1")
        self.pc.add("sdb", Computer.SATA, "Main")
        self.pc.mount(sdb1="/")
        r = self.pc.readers()
        self.assertEqual([d["raw"] for d in self.drives(1.0, r)], ["Main", "Stick"])
        self.pc.add("sdc", Computer.SATA, "New")
        got = self.drives(2.0, r)
        self.assertEqual([(d["raw"], d["key"]) for d in got], [("Main", "1"), ("New", "100"), ("Stick", "0")])
        self.pc.remove("sda")
        self.assertEqual([d["raw"] for d in self.drives(3.0, r)], ["Main", "New"])
        self.pc.add("sda", Computer.USB, "Other stick", removable="1")
        self.assertEqual([(d["raw"], d["key"]) for d in self.drives(4.0, r)], [("Main", "1"), ("New", "100"), ("Other stick", "101")])
        self.pc.add("sdd", Computer.USB, "Stick", removable="1")
        self.assertEqual({d["raw"]: d["key"] for d in self.drives(5.0, r)}["Stick"], "0", "its own number again, under another name")

    def test_two_sticks_that_say_the_same(self):
        for name in ("sda", "sdb"):
            self.pc.add(name, Computer.USB, "Case", wwid="t10.Same")
        self.assertEqual(len({d["key"] for d in self.drives()}), 2)


class TestLinuxSpace(LinuxCase):
    def setUp(self):
        super().setUp()
        self.pc.add("nvme0n1", Computer.NVME, "Main", parts=2)
        self.pc.add("sda", Computer.USB, "Stick", gb=64, removable="1")

    def space(self, **more):
        self.pc.mount(nvme0n1p1="/", **more)
        snap = self.pc.readers().step(1.0)
        found, health = snap["drives"][1]["space"], hardware.drive_health(snap)[1]
        facts = dict(health["facts"])
        self.assertEqual(facts.get("Space used", facts.get("Space")), found["text"], "the same in drive health")
        self.assertEqual(health["used"], found["percent"])
        for text in found.values():
            self.assertNotRegex(str(text), "Windows|letter")
        return found

    def test_a_small_partition(self):
        self.assertEqual(self.space(sda1=("/a", 500 * MB, 480 * MB)),
                         {"text": "20 of 500 MB", "note": "Only 500 MB of this 64 GB drive is mounted. The rest isn't counted.", "percent": 4.0})

    def test_not_mounted(self):
        got = self.space()
        self.assertEqual((got["text"], got["percent"]), ("Not mounted", None))
        self.assertIn("once the drive is opened", got["note"])

    def test_it_cannot_be_read(self):
        got = self.space(sda1=("/a", None, None))
        self.assertEqual((got["text"], got["percent"]), ("Space can't be read", None))
        self.assertIn("Linux can't read /a", got["note"])
        self.assertEqual(self.space(sda1=("/a", 0, 0))["text"], "Space can't be read", "never 0 of 0 GB")

    def test_one_of_two_partitions_cannot_be_read(self):
        self.pc.mount(nvme0n1p1="/", nvme0n1p2=("/b", None, None))
        got = self.pc.readers().step(1.0)["drives"][0]["space"]
        self.assertEqual((got["text"], got["note"]), ("500 of 900 GB", "Without /b, which Linux can't read."))

    def test_a_volume_over_two_drives_counts_once(self):
        self.pc.add("sdb", Computer.SATA, "One")
        self.pc.add("sdc", Computer.SATA, "Two")
        self.pc.over("dm-0", "sdb1", "sdc1")
        self.pc.mount(nvme0n1p1="/", **{"dm-0": ("/big", 2000 * GB, 500 * GB)})
        got = {d["raw"]: d["space"] for d in self.pc.readers().step(1.0)["drives"]}
        self.assertEqual(got["One"]["text"], "1,500 of 2,000 GB")
        self.assertEqual((got["Two"]["text"], got["Two"]["percent"]), ("Counted on another drive", None))


class TestLinuxStays(LinuxCase):
    """What belongs to a drive stays with it."""

    def two(self, first, second):
        for name, model in (("sda", first), ("sdb", second)):
            self.pc.add(name, Computer.SATA, model)

    def clear(self):
        for name in ("sda", "sdb"):
            self.pc.remove(name)

    def test_history_after_a_start_with_other_names(self):
        self.two("A", "B")
        self.pc.mount(sda1="/")
        first = self.pc.readers(drives.Register(self.path)).step(1.0)
        self.assertEqual([(d["raw"], d["key"]) for d in first["drives"]], [("A", "0"), ("B", "1")])
        self.clear()
        self.two("B", "A")  # the next start finds them the other way round, and runs from the other one
        self.pc.mount(sda1="/")
        second = self.pc.readers(drives.Register(self.path)).step(1.0)
        self.assertEqual([(d["what"], d["raw"], d["key"]) for d in second["drives"]], [("Main drive", "B", "1"), ("Second drive", "A", "0")])
        names_by_key = {r["id"].split(".")[0]: r["drive"][2] for r in hardware.rows(second) if "drive" in r}
        self.assertEqual(names_by_key, {"Drives/1": "B", "Drives/0": "A"})
        with open(self.path) as f:
            self.assertNotRegex(f.read(), "id\\.|Model")

    def test_numbers_of_an_older_vantage(self):
        """drives.json of 0.21 and 0.22: {"n", "label", "kind", "seen"} for each drive. Its history must stay with its drive."""
        self.two("A", "B")
        salt, size = "abc", int(1000 * GB / 512) * 512
        def code(model):
            return hashlib.sha256(f"{salt}|id.{model}|{model}|{size}".encode()).hexdigest()[:32]
        with open(self.path, "w") as f:
            json.dump({"salt": salt, "drives": {code("A"): {"n": 3, "label": 2, "kind": "drive", "seen": 20000},
                                                code("B"): {"n": 0, "label": None, "kind": "", "seen": 20000}}}, f)
        self.pc.add("sdc", Computer.SATA, "C")
        got = {d["raw"]: d["key"] for d in self.pc.readers(drives.Register(self.path)).step(1.0)["drives"]}
        self.assertEqual(got, {"A": "3", "B": "0", "C": "100"})
        self.assertFalse([n for n in os.listdir(self.tmp) if "broken" in n])
        got = {d["raw"]: d["key"] for d in self.pc.readers(drives.Register(self.path)).step(1.0)["drives"]}
        self.assertEqual(got, {"A": "3", "B": "0", "C": "100"}, "and again from the file as it is written now")

    def test_temperature_goes_with_its_drive(self):
        self.two("A", "B")
        self.pc.mount(sdb1="/")
        for n, (name, temp) in enumerate((("sda", 31), ("sdb", 42))):
            put(self.tmp, f"sys/class/hwmon/hwmon{n}/name", "drivetemp\n")
            put(self.tmp, f"sys/class/hwmon/hwmon{n}/temp1_input", f"{temp}000\n")
            os.symlink(os.path.realpath(os.path.join(self.tmp, "sys/block", name, "device")), os.path.join(self.tmp, f"sys/class/hwmon/hwmon{n}/device"))
        r = self.pc.readers()
        r.sensors_on = True
        r.switch.set(True)
        snap = r.step(1.0)
        got = store.extract(snap)
        self.assertEqual((snap["drives"][0]["raw"], got["disk.0.temp"], got["disk.1.temp"]), ("B", 31, 42))
        a = alerts.Alerts(settings.clean({"alert_drive_temp": 40}), linux=True)
        for t in range(12):
            a.add(dict(snap, t=1000.0 + t))
        self.assertEqual([e["title"] for e in a.view()["active"]], ["Main drive is hot"])

    def test_readings_text(self):
        self.two("A", "B")
        self.pc.mount(sdb1="/")
        text = "\n".join(app.describe(dict(self.pc.readers().step(1.0), gpu={"all": [], "error": "none", "latest": None, "detail": {}})))
        self.assertLess(text.index("Main drive · SSD · B"), text.index("Second drive · SSD · A"))
        self.assertIn("  Not mounted", text)


@LINUX
@unittest.skipIf(QUICK, "--quick")
class TestThisLinuxComputer(unittest.TestCase):
    def test_reads_only(self):
        known = disks.Drives()
        source = perf.LinuxSource(drives=known)
        got = drives.arrange({str(n): d for n, d in source.counters()["disks"].items()}, {}, {str(n): f for n, f in source.facts().items()})
        self.assertEqual(len(got), len(known.numbered()))
        self.assertLessEqual(sum(d["main"] for d in got), 1)
        self.assertTrue(not any(d["main"] for d in got) or got[0]["main"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
