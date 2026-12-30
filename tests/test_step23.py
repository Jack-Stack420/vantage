"""Step 23: drive and board names (names.py, drives.py, linux/disks.py), and on Linux the tray icon and notifications
(linux/tray.py), the alerts and the hotkey (linux/shortcut.py).

    python tests/test_step23.py [--quick]     (nothing here is slow; --quick changes nothing)

Made-up drives, a private message bus with a made-up desktop on it (fake_desktop.py), and GNOME settings kept in memory: the
real desktop and its settings are never touched. The classes marked LINUX run on Linux only.
"""
import os
import queue
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import vantage  # noqa: E402
from vantage import alerts, drives, names, settings  # noqa: E402
if vantage.LINUX:
    from gi.repository import Gio, GLib  # noqa: E402
    from fake_desktop import Desktop, wait  # noqa: E402
    from vantage import core  # noqa: E402
    from vantage.linux import app, disks, shortcut, tray  # noqa: E402

LINUX = unittest.skipUnless(vantage.LINUX, "Linux only")
GB = 1024 ** 3


class TestNames(unittest.TestCase):
    def test_drives(self):
        for raw, maker, want in (
                ("Samsung SSD 980 PRO 1TB", None, "Samsung 980 Pro"), ("Samsung SSD 970 EVO Plus 1TB", None, "Samsung 970 Evo Plus"),
                ("SAMSUNG MZVL2512HCJQ-00BL7", 0x144D, "Samsung PM9A1"), ("SAMSUNG MZVLB512HBJQ-000L7", 0x144D, "Samsung MZVLB512HBJQ"),
                ("Micron MTFDKBA1T0TGD-1BK1AABYY", 0x1344, "Micron 3500"), ("Micron_3400_MTFDKBA512TFH", 0x1344, "Micron 3400"),
                ("MTFDHBA256XYZ-1AB1", 0x1344, "Micron MTFDHBA256XYZ"),
                ("WDC PC SN730 SDBQNTY-512G-1001", 0x15B7, "WD PC SN730"), ("WD_BLACK SN850X 1000GB", 0x15B7, "WD Black SN850X"),
                ("WDC WD10EZEX-08WN4A0", None, "Western Digital WD10EZEX"), ("CT1000MX500SSD1", None, "Crucial MX500"),
                ("CT1000P3PSSD8", 0xC0A9, "Crucial P3 Plus"), ("KINGSTON SNV2S1000G", 0x2646, "Kingston SNV2S1000G"),
                ("ST2000DM008-2FR102", None, "Seagate ST2000DM008"), ("SK hynix PC801 HFS512GEJ9X101N", 0x1C5C, "SK hynix PC801"),
                ("KBG40ZNV512G KIOXIA", 0x1E0F, "KIOXIA KBG40ZNV512G"), ("SanDisk Cruzer Blade", None, "SanDisk Cruzer Blade"),
                ("Force MP510", 0x1987, "Force MP510"), ("Generic Flash Disk", None, ""), ("", None, "")):
            self.assertEqual(" ".join(names.drive(raw, maker)).strip(), want, raw)

    def test_a_code_nobody_checked_is_never_turned_into_a_product(self):
        self.assertEqual(names.drive("MTFDKBA512ZZZ-1AB1", 0x1344), ("Micron", "MTFDKBA512ZZZ"))
        self.assertEqual(names.drive("XY12345678", 0x1987), ("", "XY12345678"), "the controller's maker is not the brand")

    def test_no_word_twice(self):
        self.assertEqual(names.drive("KINGSTON Kingston DataTraveler DataTraveler"), ("Kingston", "DataTraveler"))

    def test_sizes(self):
        self.assertEqual([names.size(x) for x in (512110190592, 2000398934016, 1920383410176, 500107862016, 0, None)],
                         ["512 GB", "2 TB", "1.92 TB", "500 GB", "", ""])

    def test_boards_and_computers(self):
        self.assertEqual(names.board("ASUSTeK COMPUTER INC. ROG STRIX B550-F GAMING"), "ASUS ROG Strix B550-F Gaming")
        self.assertEqual(names.board("Micro-Star International Co., Ltd. MAG B550 TOMAHAWK (MS-7C91)"), "MSI MAG B550 Tomahawk")
        self.assertEqual(names.board("Demo board"), "Demo board")
        self.assertEqual(names.computer({"sys_vendor": "LENOVO", "product_name": "00XX0000XX", "product_version": "ThinkPad X00 Gen 0",
                                         "chassis_type": "10", "board_name": "00XX0000XX"}), "Lenovo ThinkPad X00 Gen 0")
        self.assertEqual(names.computer({"sys_vendor": "System manufacturer", "product_name": "System Product Name", "chassis_type": "3",
                                         "board_vendor": "ASUSTeK COMPUTER INC.", "board_name": "PRIME X570-PRO"}), "ASUS Prime X570-Pro")
        self.assertEqual(names.computer({}), "")

    def test_graphics_cards(self):
        self.assertEqual(names.gpu("NVIDIA NVIDIA GeForce(R) RTX 0000"), "NVIDIA GeForce RTX 0000")


# ---------------------------------------------------------------- Linux: the drives themselves
def put(root, path, text):
    path = os.path.join(root, *path.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(text, bytes) else "w") as f:
        f.write(text)


@LINUX
class TestDisks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name

    def drive(self, name, bus, dev="8:0", seq=1, **files):
        """name: sda, bus: its place under sys/devices; files: a__b=text for block/<name>/a/b."""
        os.makedirs(os.path.join(self.root, "sys/devices", bus), exist_ok=True)
        folder = os.path.join(self.root, "sys/block", name)
        os.makedirs(folder)
        os.symlink(os.path.join(self.root, "sys/devices", bus), os.path.join(folder, "device"))
        for file, text in dict({"dev": dev, "diskseq": str(seq)}, **files).items():
            put(self.root, f"sys/block/{name}/{file.replace('__', '/')}", text if isinstance(text, bytes) else text + "\n")

    def known(self):
        return disks.Drives(self.root + "/sys", self.root + "/run")

    def test_what_each_kind_says(self):
        self.drive("nvme0n1", "pci/0000:01:00.0/nvme/nvme0", device__model="SAMSUNG MZVL2512HCJQ-00BL7   ", device__serial="S123456", wwid="eui.1",
                   queue__rotational="0", size="1000215216")
        put(self.root, "sys/devices/pci/0000:01:00.0/nvme/nvme0/device/vendor", "0x144d\n")
        self.drive("sda", "pci/ata1/host0/target0:0:0/0:0:0:0", device__model="ST2000DM008-2FR1", device__vendor="ATA", queue__rotational="1", size="3907029168")
        put(self.root, "run/udev/data/b8:0", "E:ID_MODEL_ENC=ST2000DM008-2FR102\\x20\\x20\n")
        self.drive("sdb", "pci/usb1/1-2/1-2:1.0/host6/target6:0:0/6:0:0:0", dev="8:16", device__model="Cruzer Blade", device__vendor="SanDisk",
                   queue__rotational="1", removable="1", size="60000000")
        self.drive("sdc", "pci/usb2/2-1/2-1:1.0/host7/target7:0:0/7:0:0:0", dev="8:32", device__model="Elements 25A2", device__vendor="WD",
                   queue__rotational="1", removable="0", size="3907029168", device__vpd_pgb1=b"\0\xb1\0\x3c" + struct.pack(">H", 5400) + bytes(58))
        self.drive("mmcblk0boot0", "pci/mmc0/mmc0:0001", device__name="XY")
        k = self.known()
        self.assertEqual([n for _, n in k.numbered()], ["nvme0n1", "sda", "sdb", "sdc"])
        facts = k.facts({"nvme0n1": ["/", "/boot"]})
        by = {name: facts[n] for n, name in k.numbered()}
        self.assertEqual((by["nvme0n1"]["maker"], by["nvme0n1"]["ssd"], by["nvme0n1"]["main"]), (0x144D, True, True))
        self.assertEqual((by["sda"]["model"], by["sda"]["ssd"], by["sda"]["main"]), ("ST2000DM008-2FR102", False, False))
        self.assertEqual((by["sdb"]["model"], by["sdb"]["ssd"], by["sdb"]["external"]), ("SanDisk Cruzer Blade", None, True), "sticks don't tell")
        self.assertIs(by["sdc"]["ssd"], False)


# ---------------------------------------------------------------- Linux: tray and notifications
def taken(actions):
    out = []
    while True:
        try:
            out.append(actions.get(timeout=0.3))
        except queue.Empty:
            return out


@LINUX
class TestTray(unittest.TestCase):
    def setUp(self):
        self.desktop = Desktop()
        self.desktop.__enter__()
        self.addCleanup(self.desktop.__exit__)
        self.actions = queue.SimpleQueue()

    def tray(self):
        t = tray.Tray(actions=self.actions, address=self.desktop.address)
        self.addCleanup(t.stop)
        t.start()
        return t

    def test_without_a_tray_there_is_none(self):
        started = time.time()
        t = self.tray()
        self.assertFalse(t.alive)
        self.assertLess(time.time() - started, 2, "it doesn't hold up the start")
        self.assertFalse(t.notify("Title", "Text"), "nobody shows notifications here")

    def test_a_tray_nobody_shows_does_not_count(self):
        self.desktop.tray(host=False)
        t = self.tray()
        self.assertFalse(t.alive)
        self.desktop.set_host(True)
        self.assertTrue(wait(lambda: t.alive))
        self.desktop.set_host(False)
        self.assertTrue(wait(lambda: not t.alive))

    def test_it_goes_and_comes_back(self):
        self.desktop.tray()
        t = self.tray()
        self.assertTrue(t.alive)
        self.desktop.tray_gone()
        self.assertTrue(wait(lambda: not t.alive))
        self.desktop.tray()
        self.assertTrue(wait(lambda: t.alive and self.desktop.items))

    def test_the_menu(self):
        self.desktop.tray()
        t = self.tray()
        self.assertEqual(list(self.desktop.menu()), ["Open Vantage", "-", "Quit Vantage"])
        t.window_open = True
        self.assertEqual(list(self.desktop.menu()), ["Open Vantage", "Close window", "-", "Quit Vantage"])
        for label in ("Open Vantage", "Close window", "Quit Vantage"):
            self.desktop.click(label)
        self.assertEqual(taken(self.actions), [("open",), ("close",), ("quit",)])

    def test_the_icon(self):
        self.desktop.tray()
        self.tray()
        item, face = self.desktop.items[-1], "org.kde.StatusNotifierItem"
        got = self.desktop.ask(item, "/StatusNotifierItem", "org.freedesktop.DBus.Properties", "GetAll", GLib.Variant("(s)", (face,)))[0]
        self.assertEqual((got["Id"], got["Status"], got["Menu"]), ("vantage", "Active", "/MenuBar"))
        for w, h, data in got["IconPixmap"]:
            self.assertEqual(len(data), w * h * 4)
        self.assertEqual(got["IconPixmap"][-1][2][(24 * 48 + 24) * 4], 255, "alpha first; solid in the middle")
        self.desktop.ask(item, "/StatusNotifierItem", face, "ProvideXdgActivationToken", GLib.Variant("(s)", ("tok",)))
        self.desktop.ask(item, "/StatusNotifierItem", face, "Activate", GLib.Variant("(ii)", (0, 0)))
        self.assertEqual(taken(self.actions), [("token", "tok"), ("toggle",)])

    def test_notifications_work_without_a_tray(self):
        self.desktop.notes()
        t = self.tray()
        self.assertTrue(t.notify("CPU is hot", "91 °C & <more>", warning=True, place="settings"))
        title, text, actions, hints = self.desktop.shown[-1]
        self.assertEqual((title, text, actions[0], hints["urgency"]), ("CPU is hot", "91 °C &amp; &lt;more&gt;", "default", 1))
        self.assertEqual(hints["image-data"][:3], (48, 48, 192))
        self.desktop.click_note(99)
        self.desktop.click_note(1, token="tok")
        self.assertEqual(taken(self.actions), [("token", "tok"), ("open", "settings")], "another program's click is not ours")

    def test_the_end_of_the_session(self):
        t = self.tray()
        self.desktop.daemon.terminate()
        self.assertTrue(wait(lambda: t.closed and not t.alive))
        self.assertFalse(t.notify("x", "y"))


class FakeUi:
    def __init__(self):
        self.alive, self.returncode, self.env, self.front, self.front_until = True, 0, None, False, 0

    def running(self):
        return self.alive

    def close(self, wait=0):
        self.alive = False

    def in_front(self):
        return self.front

    def bring_forward(self):
        self.forward = True


@LINUX
class TestCore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "settings.json")
        self.tray = mock.Mock(spec=["alive", "closed", "notify", "stop", "actions", "window_open", "mini", "overlay", "set_icon"],
                              alive=True, closed=False, actions=queue.SimpleQueue())
        self.uis = []

        def make(env):
            self.uis.append(FakeUi())
            self.uis[-1].env = env
            return self.uis[-1]
        self.core = core.Core(tray=self.tray, make_ui=make, settings_path=self.path, shortcut=shortcut.Shortcut(Gio.memory_settings_backend_new(), "GNOME"))
        self.addCleanup(self.core.close)

    def user_closes(self):
        self.core.ui_hello = True
        self.uis[-1].alive = False
        return self.core._check_ui()

    def test_closing_the_window_keeps_it_in_the_tray(self):
        self.core.open_window()
        self.assertTrue(self.user_closes())
        self.assertFalse(self.tray.window_open)

    def test_closing_quits_without_a_tray_or_if_asked_to(self):
        self.tray.alive = False
        self.core.open_window()
        self.assertFalse(self.user_closes())
        self.tray.alive = True
        self.assertTrue(self.core._set_setting("close_to_tray", False)["ok"])
        self.core.open_window()
        self.assertFalse(self.user_closes())

    def test_a_tray_that_goes_away_brings_the_window_back(self):
        self.assertTrue(self.core._no_way_back(wait=0.05))
        self.tray.alive = False
        self.assertTrue(self.core._no_way_back(wait=0.05))
        self.assertEqual(self.uis, [], "it may come back by itself")
        time.sleep(0.06)
        self.assertTrue(self.core._no_way_back(wait=0.05))
        self.assertEqual(len(self.uis), 1)
        self.uis[0].alive, self.core.ui, self.tray.closed = False, None, True
        self.assertFalse(self.core._no_way_back(), "the session is over: quit")

    def test_quit_really_quits(self):
        thread = threading.Thread(target=self.core.run)
        thread.start()
        self.assertTrue(wait(lambda: self.uis))
        self.tray.actions.put(("quit",))
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertFalse(self.uis[0].alive)
        self.tray.stop.assert_called_once()

    def test_the_hotkey_shows_and_hides(self):
        self.core.on_hotkey("window")
        self.assertEqual(len(self.uis), 1)
        self.core.on_hotkey("window")
        self.assertTrue(self.uis[0].forward, "behind another window: brought forward, not closed")
        self.core.handle("front", (True,))
        self.core.on_hotkey("window")
        self.assertFalse(self.uis[0].alive)

    def test_the_hotkey_right_after_the_focus_left(self):
        ui = core.UiProcess(proc=mock.Mock(poll=lambda: None))
        self.assertFalse(ui.in_front())
        self.core.ui = ui
        self.core.handle("front", (True,))
        self.core.handle("front", (False,))
        self.assertTrue(ui.in_front(), "the key press itself can take it")
        ui.front_until -= 1
        self.assertFalse(ui.in_front())
        self.core.ui = None

    def test_the_token_goes_to_the_window(self):
        self.core.token = "tok"
        self.core.open_window()
        self.assertEqual((self.uis[0].env["XDG_ACTIVATION_TOKEN"], self.core.handle("token", ())), ("tok", ""))

    def test_the_switch_in_settings(self):
        view = self.core.handle("settings", ())["shortcut"]
        self.assertEqual((view["available"], view["on"], view["text"]), (True, False, "Ctrl+Alt+V"))
        self.assertTrue(self.core.handle("set_shortcut", (True,))["settings"]["shortcut"]["on"])
        out = self.core.handle("set_setting", ("hotkey_window", "Ctrl+Shift+F9"))
        self.assertEqual((out["ok"], out["settings"]["shortcut"]["text"]), (True, "Ctrl+Shift+F9"))
        self.assertFalse(self.core.handle("set_shortcut", (False,))["settings"]["shortcut"]["on"])

    def test_alerts_reach_the_desktop_without_a_tray(self):
        self.tray.alive = False
        self.assertTrue(self.core._alert_notify("CPU is hot", "x"))
        self.tray.notify.assert_called_with("CPU is hot", "x", warning=True, place="settings")


@LINUX
class TestShortcut(unittest.TestCase):
    OTHER = shortcut.FOLDER + "other/" if vantage.LINUX else ""

    def setUp(self):
        self.backend = Gio.memory_settings_backend_new()
        self.s = shortcut.Shortcut(self.backend, "ubuntu:GNOME")
        self.main = self.s._settings(shortcut.KEYS)
        self.main.set_strv("custom-keybindings", [self.OTHER])
        other = self.s._entry(self.OTHER)
        other.set_string("name", "My own")
        other.set_string("binding", "<Primary><Alt>k")

    def test_on_change_off(self):
        off = {"on": False, "text": ""}
        self.assertEqual(self.s.status(), dict(off, available=True, why="", keys={"window": off, "overlay": off, "mini": off}))
        self.assertIsNone(self.s.set("Ctrl+Alt+V"))
        self.assertEqual(self.main.get_strv("custom-keybindings"), [self.OTHER, shortcut.PATH])
        entry = self.s._entry()
        self.assertEqual((entry.get_string("binding"), entry.get_string("command")), ("<Control><Alt>v", shortcut.command()))
        self.assertTrue(entry.get_string("command").endswith("vantage.py --toggle"))
        self.assertIsNone(self.s.set("Ctrl+Shift+F9"))
        self.assertEqual((self.s.status()["on"], self.s.status()["text"]), (True, "Ctrl+Shift+F9"))
        self.assertIsNone(self.s.set(""))
        self.assertFalse(self.s.status()["on"])
        self.assertEqual(self.main.get_strv("custom-keybindings"), [self.OTHER], "the user's own stays")
        self.assertEqual(self.s._entry().get_string("command"), "", "nothing is left behind")

    def test_keys_that_are_taken(self):
        self.assertIn("My own", self.s.set("Ctrl+Alt+K"))
        self.s._settings("org.gnome.desktop.wm.keybindings").set_strv("close", ["<Alt>F4"])
        self.assertIn("close", self.s.set("Alt+F4"))
        self.assertEqual(self.main.get_strv("custom-keybindings"), [self.OTHER])

    def test_other_desktops_say_why(self):
        s = shortcut.Shortcut(self.backend, "KDE")
        got = s.status()
        self.assertFalse(got["available"])
        self.assertIn("--toggle", got["why"])
        self.assertIn("KDE", s.set("Ctrl+Alt+V"))

    def test_toggle_reaches_the_running_vantage(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_ACTIVATION_TOKEN": "tok"}):
            paths, actions = (os.path.join(tmp, "lock"), os.path.join(tmp, "sock")), queue.SimpleQueue()
            first, second = app.Instance(*paths), app.Instance(*paths)
            self.assertFalse(second.ask_running(app.TOGGLE), "none is running")
            first.claim()
            first.listen(actions)
            self.assertTrue(second.ask_running(app.TOGGLE))
            self.assertEqual(taken(actions), [("token", "tok"), ("hotkey", "window")])
            first.close()


# ---------------------------------------------------------------- alerts
class TestAlerts(unittest.TestCase):
    def setUp(self):
        self.told = []
        self.a = alerts.Alerts(settings.clean({}), notify=lambda *x: self.told.append(x) or True, linux=True)
        self.t = 1000.0
        self.drives = drives.arrange({"0": {"letters": ["/"]}}, {}, {"0": {"model": "Samsung SSD 980 PRO 1TB", "ssd": True, "main": True}})

    def run_for(self, seconds, cpu=50.0, fan=2000.0, **more):
        for _ in range(int(seconds)):
            self.t += 1
            self.a.add(dict({"t": self.t, "gpu": {}, "windows": {"latest": {"disks": {"0": {"letters": []}}}}, "drives": self.drives, "sensors": {"state": "on", "reading": {
                    "cpu": {"package": cpu}, "fans": [["Fan 1", fan]], "drives": more.pop("drives", {})}}}, **more))

    def titles(self):
        return [t for t, _ in self.told]

    def test_a_fan_that_rests_is_no_alarm(self):
        self.run_for(60)
        self.run_for(600, cpu=45.0, fan=0.0)
        self.run_for(600, cpu=79.0, fan=0.0)
        self.run_for(600, cpu=None, fan=0.0)
        self.assertEqual(self.told, [])

    def test_a_fan_that_stops_while_the_cpu_is_hot(self):
        self.run_for(60)
        self.run_for(29, cpu=85.0, fan=0.0)
        self.assertEqual(self.told, [])
        self.run_for(5, cpu=85.0, fan=0.0)
        self.assertEqual(self.titles(), ["Fan stopped: Fan 1"])
        self.assertIn("while the CPU is at 85 °C", self.told[0][1])

    def test_a_fan_that_never_turned(self):
        self.run_for(300, cpu=85.0, fan=0.0)
        self.assertEqual(self.told, [])

    def test_sleep_is_not_time_over_the_limit(self):
        self.run_for(5, cpu=95.0)
        self.t += 3600
        self.run_for(5, cpu=95.0)
        self.assertEqual(self.told, [])
        self.run_for(10, cpu=95.0)
        self.assertEqual(self.titles(), ["CPU is hot"])

    def test_drives_and_every_graphics_card(self):
        card = {"latest": {"temp": 90}}
        for _ in range(15):
            self.run_for(1, drives={"0": {"temp": 65.0, "age": 1.0}}, gpu={"latest": {"temp": 50}, "all": [{"latest": {"temp": 50}}, card]})
        self.assertEqual(sorted(self.titles()), ["GPU 2 is hot", "Main drive is hot"])
        self.assertIn("Main drive · SSD · Samsung 980 Pro at 65 °C", dict(self.told)["Main drive is hot"])

    def test_windows_fans_as_before(self):
        self.a.linux = False
        self.run_for(40)
        self.run_for(11, cpu=40.0, fan=0.0)
        self.assertEqual(self.titles(), ["Fan stopped: Fan 1"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
