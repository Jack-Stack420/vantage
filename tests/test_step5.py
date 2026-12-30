"""Step 5: Settings (alert limits, tray / startup, hotkeys, units), alerts and notifications.

    python tests\\test_step5.py            everything (about 3 s; registers two unusual global hotkeys briefly)
    python tests\\test_step5.py --quick    no real tray window or hotkeys

Writes only to a temp folder, never to data\\ and never to the real Startup folder. Nothing here changes a
hardware setting or loads the hardware: alerts are fed made-up snapshots.
"""
import json
import os
import pickle
import queue
import re
import shutil
import sys
import tempfile
import time
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from vantage import alerts, core, hotkeys, readers, settings, startup, uiwin  # noqa: E402

QUICK = "--quick" in sys.argv
UI = os.path.join(ROOT, "vantage", "ui")
GB = 1024 ** 3


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


# ------------------------------------------------------------------ settings
class TestSettings(TempDir):
    def test_defaults_the_user_chose(self):
        d = settings.DEFAULTS
        self.assertEqual((d["alert_cpu_temp"], d["alert_gpu_temp"], d["alert_drive_temp"], d["alert_ram_pct"]),
                         (90, 85, 60, 95))
        self.assertEqual(d["alert_seconds"], 10)
        self.assertEqual(d["hotkey_window"], "Ctrl+Alt+V")
        self.assertTrue(d["alert_fan_stop"] and d["alert_gpu_slowdown"] and d["close_to_tray"] and d["alerts"])
        self.assertNotIn("startup", " ".join(d), "Start with Windows is the shortcut, not a setting")
        self.assertEqual(settings.clean({}), {k: d[k] for k in settings.EDITABLE})

    def test_check_numbers(self):
        self.assertEqual(settings.check("alert_cpu_temp", 92.4), 92)
        self.assertEqual(settings.check("alert_cpu_temp", 0), 0, "0 = off")
        self.assertEqual(settings.check("alert_seconds", 3), 3)
        for key, bad in (("alert_cpu_temp", 49), ("alert_cpu_temp", 106), ("alert_gpu_temp", 101),
                         ("alert_ram_pct", 100), ("alert_seconds", 0), ("alert_seconds", 121),
                         ("alert_cpu_temp", True), ("alert_cpu_temp", "90"), ("alert_cpu_temp", float("nan"))):
            with self.assertRaises(ValueError, msg=(key, bad)):
                settings.check(key, bad)
        with self.assertRaisesRegex(ValueError, "or 0 for off"):
            settings.check("alert_drive_temp", 20)

    def test_check_other_kinds(self):
        self.assertIs(settings.check("notify", False), False)
        with self.assertRaises(ValueError):
            settings.check("notify", 1)
        self.assertEqual(settings.check("temp_unit", "F"), "F")
        with self.assertRaises(ValueError):
            settings.check("temp_unit", "K")
        for key in ("last_screen", "history_days", "nonsense", "hotkey_bogus"):
            with self.assertRaises(ValueError, msg=key):
                settings.check(key, 1)

    def test_check_hotkeys(self):
        self.assertEqual(settings.check("hotkey_window", "alt+ctrl+v"), "Ctrl+Alt+V")
        self.assertEqual(settings.check("hotkey_window", ""), "")
        current = settings.clean({})
        with self.assertRaisesRegex(ValueError, "already the show / hide overlay hotkey"):
            settings.check("hotkey_window", "Ctrl+Alt+O", current)
        self.assertEqual(settings.check("hotkey_overlay", "Ctrl+Alt+O", current), "Ctrl+Alt+O", "itself is fine")

    def test_clean_replaces_odd_values(self):
        values = settings.clean({"alert_cpu_temp": "hot", "notify": "yes", "hotkey_window": "Win+V",
                                 "temp_unit": "F", "alert_gpu_temp": 0})
        self.assertEqual(values["alert_cpu_temp"], 90)
        self.assertIs(values["notify"], True)
        self.assertEqual(values["hotkey_window"], "Ctrl+Alt+V")
        self.assertEqual(values["temp_unit"], "F")
        self.assertEqual(values["alert_gpu_temp"], 0)
        self.assertEqual(settings.number({"alert_seconds": -5}, "alert_seconds"), 10)

    def test_saved_and_loaded(self):
        path = os.path.join(self.tmp, "s.json")
        settings.save({"alert_cpu_temp": 85, "future": 1}, path)
        self.assertEqual(settings.clean(settings.load(path))["alert_cpu_temp"], 85)
        self.assertEqual(settings.load(path)["future"], 1)


class TestHotkeys(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(hotkeys.parse("Ctrl+Alt+V"), (hotkeys.MOD_CONTROL | hotkeys.MOD_ALT, ord("V")))
        self.assertEqual(hotkeys.parse("control+shift+f12"), (hotkeys.MOD_CONTROL | hotkeys.MOD_SHIFT, 0x7B))
        self.assertEqual(hotkeys.parse(" Alt + 5 "), (hotkeys.MOD_ALT, ord("5")))
        self.assertIsNone(hotkeys.parse(""))
        self.assertIsNone(hotkeys.parse(None))
        for bad, why in (("V", "Ctrl or Alt"), ("Shift+V", "Ctrl or Alt"), ("Win+Alt+V", "Win key"),
                         ("Ctrl+Alt", "add a key"), ("Ctrl+A+B", "only one key"), ("Ctrl+F25", "F1-F24"),
                         ("Ctrl+é", "letter"), ("Ctrl+Space", "letter")):
            with self.assertRaisesRegex(ValueError, why, msg=bad):
                hotkeys.parse(bad)

    def test_written_one_way(self):
        for text in ("Ctrl+Alt+V", "Ctrl+Alt+Shift+F24", "Alt+0", "Ctrl+F1"):
            self.assertEqual(hotkeys.normal(text), text)
        self.assertEqual(hotkeys.normal("shift+alt+ctrl+m"), "Ctrl+Alt+Shift+M")
        self.assertTrue(hotkeys.same("ctrl+alt+v", "Alt+Ctrl+V"))
        self.assertFalse(hotkeys.same("", ""))
        self.assertFalse(hotkeys.same("Win+V", "Win+V"))

    def test_only_the_window_hotkey_now(self):
        self.assertIn("window", hotkeys.ACTIVE)
        if hotkeys.BUILD_STEP < 9:
            self.assertNotIn("overlay", hotkeys.ACTIVE, "the overlay hotkey comes in step 9")
        else:
            self.assertIn("overlay", hotkeys.ACTIVE, "registered from step 9")


# ------------------------------------------------------------------ alerts
def snap(t, cpu=None, gpu=None, slow=None, fans=None, drives=None, ram=None, sensors_on=True, disks=None):
    s = {"t": t, "gpu": {"latest": None, "detail": {}, "error": None},
         "windows": {"latest": None, "error": None}, "sensors": {"state": "off", "detail": "", "reading": None}}
    if gpu is not None or slow is not None:
        s["gpu"]["latest"] = {"temp": gpu, "hardware_slowdown": bool(slow),
                              "reason_names": ["hardware slowdown"] if slow else []}
    if ram is not None or disks is not None:
        s["windows"]["latest"] = {"memory": {"total": 64 * GB, "used": (ram or 0) / 100 * 64 * GB},
                                  "disks": disks or {}}
    if sensors_on:
        s["sensors"] = {"state": "on", "detail": "", "reading": {
            "cpu": {"package": cpu}, "fans": fans or [], "drives": drives or {}}}
    return s


class TestAlerts(unittest.TestCase):
    def make(self, **values):
        sent = []
        a = alerts.Alerts(dict(settings.clean({}), **values), notify=lambda title, text: sent.append((title, text)) or True)
        return a, sent

    def test_must_stay_over_for_the_hold_time(self):
        a, sent = self.make()
        for i in range(10):  # 0..9 s over the limit
            self.assertEqual(a.add(snap(100 + i, cpu=95)), [])
        got = a.add(snap(110, cpu=95))
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["title"], "CPU is hot")
        self.assertIn("95 °C (your limit 90 °C), for 10 s", got[0]["text"])
        self.assertEqual(len(sent), 1)
        self.assertTrue(a.view()["log"][0]["notified"])

    def test_a_short_spike_does_not_warn(self):
        a, sent = self.make()
        for i in range(30):
            a.add(snap(100 + i, cpu=95 if i % 5 else 80))
        self.assertEqual(a.view()["log"], [])
        self.assertEqual(sent, [])

    def test_warns_once_and_ends_below_the_margin(self):
        a, sent = self.make()
        for i in range(40):
            a.add(snap(100 + i, gpu=90))
        for i in range(20):
            a.add(snap(140 + i, gpu=83))  # under 85 but within 3: still active
        v = a.view()
        self.assertEqual(len(v["log"]), 1)
        self.assertEqual(len(v["active"]), 1)
        self.assertEqual(v["log"][0]["peak"], 90)
        a.add(snap(160, gpu=81))
        v = a.view()
        self.assertEqual(v["active"], [])
        self.assertEqual(v["log"][0]["until"], 160)
        self.assertEqual(len(sent), 1)

    def test_one_notification_per_ten_minutes(self):
        a, sent = self.make()
        t = 1000
        for _ in range(3):  # three times over and back within a few minutes
            for i in range(12):
                a.add(snap(t + i, gpu=90))
            a.add(snap(t + 12, gpu=70))
            t += 60
        self.assertEqual(len(a.view()["log"]), 3, "each is listed")
        self.assertEqual(len(sent), 1, "but notified once")
        t = 1000 + alerts.REPEAT_SECS + 1
        for i in range(12):
            a.add(snap(t + i, gpu=90))
        self.assertEqual(len(sent), 2)

    def test_notifications_off_still_lists(self):
        a, sent = self.make(notify=False)
        for i in range(12):
            a.add(snap(100 + i, gpu=90))
        self.assertEqual(sent, [])
        self.assertIs(a.view()["log"][0]["notified"], False)

    def test_zero_turns_a_limit_off_and_alerts_off_turns_all_off(self):
        a, sent = self.make(alert_gpu_temp=0)
        for i in range(30):
            a.add(snap(100 + i, gpu=99))
        self.assertEqual(a.view()["log"], [])
        a, sent = self.make(alerts=False)
        for i in range(30):
            a.add(snap(100 + i, gpu=99, cpu=110, ram=99))
        self.assertEqual(a.view()["log"], [])
        self.assertFalse(a.view()["on"])

    def test_turning_a_check_off_ends_it(self):
        a, _ = self.make()
        for i in range(12):
            a.add(snap(100 + i, gpu=90))
        self.assertEqual(len(a.view()["active"]), 1)
        a.configure(dict(settings.clean({}), alert_gpu_temp=0))
        self.assertEqual(a.view()["active"], [])

    def test_hold_time_setting(self):
        a, _ = self.make(alert_seconds=3)
        for i in range(4):
            a.add(snap(100 + i, gpu=90))
        self.assertEqual(len(a.view()["log"]), 1)

    def test_missing_reading_never_warns_and_ends_quietly(self):
        a, sent = self.make()
        for i in range(12):
            a.add(snap(100 + i, cpu=95))
        for i in range(12):
            a.add(snap(112 + i, sensors_on=False))  # the sensor reader stopped
        v = a.view()
        self.assertEqual(v["active"], [])
        self.assertEqual(len(v["log"]), 1)
        a.add(None)
        a.add({"t": "x"})

    def test_ram(self):
        a, _ = self.make()
        for i in range(12):
            a.add(snap(100 + i, ram=97))
        e = a.view()["log"][0]
        self.assertEqual(e["title"], "Memory is nearly full")
        self.assertIn("97 % of RAM in use (your limit 95 %)", e["text"])

    def test_drives_by_letter_and_stale_ones_skipped(self):
        a, _ = self.make()
        drives = {"0": {"temp": 65.0, "age": 1.0, "name": "SSD"}, "1": {"temp": 70.0, "age": 9999.0, "name": "HDD"}}
        for i in range(12):
            a.add(snap(100 + i, drives=drives, disks={"0": {"letters": ["C:"]}}))
        log = a.view()["log"]
        self.assertEqual([e["title"] for e in log], ["First drive (C:) is hot"], "drive 1's temperature is too old to use")

    def test_gpu_slowdown(self):
        a, sent = self.make()
        for i in range(12):
            a.add(snap(100 + i, gpu=70, slow=True))
        e = a.view()["log"][0]
        self.assertEqual(e["title"], "GPU is slowing itself down")
        self.assertIn("hardware slowdown", e["text"])
        a.add(snap(112, gpu=70, slow=False))
        self.assertEqual(a.view()["active"], [])
        a, _ = self.make(alert_gpu_slowdown=False)
        for i in range(12):
            a.add(snap(100 + i, gpu=70, slow=True))
        self.assertEqual(a.view()["log"], [])

    def test_a_board_fan_that_stops(self):
        a, sent = self.make()
        t = 100
        for i in range(alerts.SPIN_SECS + 1):
            a.add(snap(t + i, fans=[["System fan #1", 820.0], ["System fan #2", 0.0]]))
        t += alerts.SPIN_SECS + 1
        for i in range(11):
            a.add(snap(t + i, fans=[["System fan #1", 0.0], ["System fan #2", 0.0]]))
        log = a.view()["log"]
        self.assertEqual([e["title"] for e in log], ["Fan stopped: System fan #1"], "fan #2 never spun: nothing plugged in")
        a.add(snap(t + 11, fans=[["System fan #1", 800.0]]))
        self.assertEqual(a.view()["active"], [], "spinning again ends it")

    def test_a_fan_must_have_spun_a_while(self):
        a, _ = self.make()
        for i in range(5):
            a.add(snap(100 + i, fans=[["CPU fan", 900.0]]))
        for i in range(30):
            a.add(snap(105 + i, fans=[["CPU fan", 0.0]]))
        self.assertEqual(a.view()["log"], [])

    def test_gpu_fans_are_never_watched(self):
        src = read(os.path.join(ROOT, "vantage", "alerts.py"))
        body = src[src.index("def add("):src.index("def _level(")]
        self.assertNotIn("fan_speeds", body)
        self.assertNotIn('"fan"', body)
        self.assertIn('r.get("fans")', body)

    def test_fahrenheit_text(self):
        a, _ = self.make(temp_unit="F")
        for i in range(12):
            a.add(snap(100 + i, gpu=90))
        self.assertIn("194 °F (your limit 185 °F)", a.view()["log"][0]["text"])

    def test_list_is_capped_cleared_and_plain(self):
        a, _ = self.make(alert_seconds=3)
        t = 0
        for _ in range(alerts.KEEP + 10):
            for i in range(4):
                a.add(snap(t + i, gpu=90))
            a.add(snap(t + 4, gpu=50))
            t += 10
        v = a.view()
        self.assertEqual(len(v["log"]), alerts.KEEP)
        self.assertGreater(v["log"][0]["t"], v["log"][-1]["t"], "newest first")
        json.dumps(v)
        pickle.dumps(v)
        a.clear()
        self.assertEqual(a.view()["log"], [])

    def test_a_broken_notifier_is_harmless(self):
        def boom(title, text):
            raise OSError("no")
        a = alerts.Alerts(settings.clean({}), notify=boom)
        for i in range(12):
            a.add(snap(100 + i, gpu=90))
        self.assertIs(a.view()["log"][0]["notified"], False)

    def test_demo_has_the_real_shape(self):
        demo = json.loads(json.dumps(alerts.demo_view(5000.0)))
        a, _ = self.make()
        for i in range(12):
            a.add(snap(100 + i, gpu=90))
        real = json.loads(json.dumps(a.view()))
        self.assertEqual(sorted(demo), sorted(real))
        self.assertEqual(sorted(demo["log"][0]), sorted(real["log"][0]))
        self.assertEqual((len(demo["log"]), len(demo["active"])), (2, 1))


# ------------------------------------------------------------------ Start with Windows
class TestStartup(TempDir):
    def test_off_until_switched_on(self):
        st = startup.status(self.tmp)
        self.assertEqual((st["on"], st["other"], st["error"]), (False, False, None))
        self.assertEqual(os.listdir(self.tmp), [])

    def test_on_and_off(self):
        st = startup.enable(self.tmp)
        self.assertTrue(st["on"], st)
        target, args = startup._read(st["path"])
        self.assertEqual(os.path.basename(target).lower(), "pythonw.exe")
        self.assertIn(startup.SCRIPT, args)
        self.assertTrue(args.endswith("--tray"))
        self.assertTrue(startup.enable(self.tmp)["on"], "twice is fine")
        self.assertFalse(startup.disable(self.tmp)["on"])
        self.assertEqual(os.listdir(self.tmp), [])
        self.assertFalse(startup.disable(self.tmp)["on"], "twice is fine")

    def test_someone_elses_vantage_lnk_is_left_alone(self):
        path = os.path.join(self.tmp, startup.LINK_NAME)
        with open(path, "w") as f:
            f.write("not ours")
        self.assertTrue(startup.status(self.tmp)["other"])
        self.assertFalse(startup.enable(self.tmp)["on"])
        startup.disable(self.tmp)
        with open(path) as f:
            self.assertEqual(f.read(), "not ours")

    def test_no_folder(self):
        st = startup.status("")
        self.assertFalse(st["on"])
        self.assertTrue(st["error"])

    def test_only_the_startup_folder(self):
        src = read(os.path.join(ROOT, "vantage", "startup.py"))
        for word in ("winreg", "CurrentVersion\\\\Run", "schtasks", "subprocess", "runas"):
            self.assertNotIn(word, src, word)


# ------------------------------------------------------------------ the core
class FakeTray:
    def __init__(self, alive=True, taken=()):
        self.actions = queue.Queue()
        self.alive = alive
        self.window_open = False
        self.sent = []
        self.taken = set(taken)
        self.registered = []
        self.stopped = False

    def notify(self, title, text, warning=False, place=None):
        self.sent.append((title, text, warning, place))
        return self.alive

    def set_hotkeys(self, wanted):
        self.registered.append(dict(wanted))
        out = {}
        for name, text in wanted.items():
            out[name] = "off" if not text else "later" if name not in hotkeys.ACTIVE else \
                "in use" if text in self.taken else "ok"
        return out

    def stop(self):
        self.stopped = True


class FakeUi:
    def __init__(self, env):
        self.alive, self.returncode = True, None
        self.front = False
        self.closed = self.forward = 0

    def running(self):
        return self.alive

    def in_front(self):
        return self.front

    def bring_forward(self):
        self.forward += 1
        return True

    def close(self, wait=5.0):
        self.closed += 1
        self.alive, self.returncode = False, 0


class TestCore(TempDir):
    def make(self, readers_=None, selftest=False, **kw):
        self.tray = kw.pop("tray", None) or FakeTray()
        self.path = os.path.join(self.tmp, "settings.json")
        self.folder = os.path.join(self.tmp, "Startup")
        os.makedirs(self.folder, exist_ok=True)
        self.uis = []

        def make_ui(env):
            ui = FakeUi(env)
            self.uis.append(ui)
            return ui
        c = core.Core(tray=self.tray, make_ui=make_ui, settings_path=self.path, readers=readers_,
                      selftest=selftest, startup_folder=self.folder)
        self.addCleanup(c.link.close)
        return c

    def test_settings_view(self):
        c = self.make()
        v = c.handle("settings", ())
        self.assertEqual(v["values"], settings.clean({}))
        self.assertFalse(v["startup"]["on"])
        self.assertEqual(v["hotkeys"]["window"]["text"], "Ctrl+Alt+V")
        self.assertEqual(v["hotkeys"]["overlay"]["state"], "later" if hotkeys.BUILD_STEP < 9 else "no tray")
        self.assertEqual(v["limits"]["alert_cpu_temp"], [50, 105])
        pickle.dumps(v)

    def test_set_setting_saves_and_uses_it(self):
        import test_step3 as s3
        r = s3.fake_readers()
        c = self.make(r)
        self.assertIs(r.alerts, c.alerts)
        out = c.handle("set_setting", ("alert_gpu_temp", 80))
        self.assertTrue(out["ok"], out)
        self.assertEqual(settings.load(self.path)["alert_gpu_temp"], 80)
        self.assertEqual(c.alerts.values["alert_gpu_temp"], 80, "alerts use it at once")
        out = c.handle("set_setting", ("alert_gpu_temp", 300))
        self.assertFalse(out["ok"])
        self.assertIn("between", out["error"])
        self.assertEqual(settings.load(self.path)["alert_gpu_temp"], 80, "a bad value is never saved")
        out = c.handle("set_setting", ("last_screen", "gaming"))
        self.assertFalse(out["ok"])
        r.stop()

    def test_sensors_switch_live(self):
        import test_step3 as s3
        r = s3.fake_readers()
        c = self.make(r)
        self.assertTrue(c.handle("set_setting", ("sensors", False))["ok"])
        self.assertFalse(r.switch.on)
        self.assertEqual(r.step(100.0)["sensors"]["state"], "off")
        c.handle("set_setting", ("sensors", True))
        self.assertTrue(r.switch.on)
        r.stop()

    def test_hotkeys_registered_and_one_in_use(self):
        tray = FakeTray(taken={"Ctrl+Alt+K"})
        c = self.make(tray=tray)
        c._apply_hotkeys(settings.clean({}))
        self.assertEqual(c.handle("settings", ())["hotkeys"]["window"]["state"], "ok")
        out = c.handle("set_setting", ("hotkey_window", "Ctrl+Alt+K"))
        self.assertFalse(out["ok"])
        self.assertIn("another program", out["error"])
        self.assertEqual(tray.registered[-1]["window"], "Ctrl+Alt+V", "the old one came back")
        self.assertNotIn("hotkey_window", settings.load(self.path) if os.path.exists(self.path) else {})
        out = c.handle("set_setting", ("hotkey_window", "Ctrl+Shift+F9"))
        self.assertTrue(out["ok"], out)
        self.assertEqual(tray.registered[-1]["window"], "Ctrl+Shift+F9")
        self.assertEqual(settings.load(self.path)["hotkey_window"], "Ctrl+Shift+F9")
        out = c.handle("set_setting", ("hotkey_window", ""))
        self.assertTrue(out["ok"])
        self.assertEqual(out["settings"]["hotkeys"]["window"]["state"], "off")

    def test_window_hotkey_shows_and_hides(self):
        c = self.make()
        c.on_hotkey("window")
        self.assertEqual(len(self.uis), 1, "opened")
        c.on_hotkey("window")
        self.assertEqual(self.uis[0].forward, 1, "open but behind another window: brought forward")
        self.uis[0].front = True
        c.on_hotkey("window")
        self.assertEqual(self.uis[0].closed, 1, "in front: hidden")
        self.assertIsNone(c.ui)
        c.on_hotkey("overlay")  # no overlay in this core: nothing happens
        self.assertEqual(len(self.uis), 1)

    def test_closing_to_tray_or_quitting(self):
        c = self.make()
        c.open_window()
        c.ui_hello = True
        self.uis[0].close()  # the user closed the window
        self.assertTrue(c._check_ui(), "default: stays in the tray")
        c.handle("set_setting", ("close_to_tray", False))
        c.open_window()
        c.ui_hello = True
        self.uis[1].close()
        self.assertFalse(c._check_ui(), "off: closing the window quits")
        c.open_window()
        c.ui_hello = True
        c.close_window()  # the tray menu / hotkey hides it: never quits
        self.assertIsNone(c.ui)
        self.assertTrue(c._check_ui())

    def test_start_with_windows(self):
        c = self.make()
        out = c.handle("set_startup", (True,))
        self.assertTrue(out["ok"] and out["startup"]["on"], out)
        self.assertEqual(os.listdir(self.folder), [startup.LINK_NAME])
        self.assertTrue(c.handle("settings", ())["startup"]["on"])
        out = c.handle("set_startup", (False,))
        self.assertTrue(out["ok"])
        self.assertEqual(os.listdir(self.folder), [])
        self.assertFalse(c.handle("set_startup", ("yes",))["ok"])
        self.assertEqual(os.listdir(self.folder), [])

    def test_alerts_requests_and_notification(self):
        import test_step3 as s3
        r = s3.fake_readers()
        c = self.make(r)
        c.handle("set_setting", ("alert_seconds", 3))
        for i in range(5):
            c.alerts.add(snap(100 + i, gpu=95))
        v = c.handle("alerts", ())
        self.assertEqual(len(v["active"]), 1)
        self.assertEqual(self.tray.sent[-1][2:], (True, "settings"), "a warning; a click opens Settings")
        self.assertIs(c.handle("alerts_clear", ()), True)
        self.assertEqual(c.handle("alerts", ())["log"], [])
        r.stop()

    def test_readers_feed_alerts_and_a_broken_one_is_harmless(self):
        import test_step3 as s3

        class Broken:
            def add(self, s):
                raise RuntimeError("boom")
        r = s3.fake_readers()
        seen = []

        class Seen:
            def add(self, s):
                seen.append(s["t"])
        r.alerts = Seen()
        r.step(10.0)
        self.assertEqual(seen, [10.0])
        r.alerts = Broken()
        self.assertIsNotNone(r.step(11.0)["gpu"]["latest"])
        r.stop()

    def test_selftest_core_shows_but_changes_nothing(self):
        c = self.make(selftest=True)
        before = sorted(os.listdir(self.tmp)), sorted(os.listdir(self.folder))
        v = c.handle("settings", ())
        self.assertTrue(v["selftest"])
        out = c.handle("set_setting", ("alert_cpu_temp", 80))
        self.assertFalse(out["ok"])
        self.assertIn("self-test", out["error"])
        out = c.handle("set_startup", (True,))
        self.assertFalse(out["ok"])
        self.assertEqual(len(c.handle("alerts", ())["log"]), 2, "demo alerts")
        self.assertIs(c.handle("alerts_clear", ()), False)
        self.assertEqual((sorted(os.listdir(self.tmp)), sorted(os.listdir(self.folder))), before)
        self.assertEqual(self.tray.registered, [], "no hotkeys")

    def test_window_api(self):
        methods = {n for n in dir(uiwin.Api) if not n.startswith("_")}
        self.assertLessEqual({"settings", "set_setting", "set_startup", "alerts", "alerts_clear"}, methods)

        class Link:
            calls = []

            def call(self, name, *args):
                self.calls.append((name, args))
                return {"ok": True}
        api = uiwin.Api(Link())
        self.assertFalse(api.set_setting("alert_cpu_temp", [1])["ok"], "only plain values pass")
        self.assertFalse(api.set_setting(5, 1)["ok"])
        api.set_setting("hotkey_window", "x" * 500)
        self.assertEqual(len(Link.calls[-1][1][1]), 40)


# ------------------------------------------------------------------ the real tray's hotkeys
@unittest.skipIf(QUICK, "--quick")
class TestRealHotkeys(unittest.TestCase):
    """Two tray windows (no icon is needed for this) register an unusual combination; the second finds it
    taken. Both are unregistered at the end."""
    COMBO = "Ctrl+Alt+Shift+F23"

    def test_register_and_in_use(self):
        from vantage.tray import Tray
        a = Tray(class_name=f"VantageTrayTest-{uuid.uuid4().hex[:8]}")
        b = Tray(class_name=f"VantageTrayTest-{uuid.uuid4().hex[:8]}")
        try:
            self.assertTrue(a.start() and b.start())
            got = a.set_hotkeys({"window": self.COMBO, "overlay": "", "mini": ""})  # (a running Vantage holds Ctrl+Alt+O)
            self.assertEqual(got, {"window": "ok", "overlay": "off", "mini": "off"})
            self.assertEqual(b.set_hotkeys({"window": self.COMBO})["window"], "in use")
            a.set_hotkeys({"window": ""})  # gives it back
            self.assertEqual(b.set_hotkeys({"window": self.COMBO})["window"], "ok")
            self.assertEqual(b.set_hotkeys({"window": "Win+V"})["window"], "bad")
        finally:
            a.stop()
            b.stop()
        self.assertEqual(a.set_hotkeys({"window": self.COMBO})["window"], "no tray")


# ------------------------------------------------------------------ the page
class TestPage(unittest.TestCase):
    def setUp(self):
        self.html, self.js = read(os.path.join(UI, "index.html")), read(os.path.join(UI, "app.js"))
        a = self.html.index('data-screen="settings"')
        self.section = self.html[a:self.html.index("</section>", a)]

    def test_settings_is_live_now(self):
        self.assertNotIn("Most settings arrive in step 5", self.section)
        self.assertNotIn('class="card disabled"', self.section, "the caps card is live from step 11")
        for id_ in ("set-state", "al-list", "al-clear", "al-test", "set-startup", "hk-rows", "set-temp-unit",
                    "set-net-unit", "quit-note", "startup-note"):
            self.assertIn(f'id="{id_}"', self.section, id_)
        keys = set(re.findall(r'data-key="(\w+)"', self.section))
        self.assertEqual(keys - set(settings.EDITABLE), set())
        self.assertEqual((set(settings.LIMITS) | set(settings.BOOLS)) - keys, set(),
                         "every number and switch setting is on the screen")
        units = re.findall(r'data-v="(\w+)"', self.section)
        self.assertEqual(units, ["C", "F", "Mbps", "MBps", "glow", "flat"])

    def test_every_id_and_call_exists(self):
        ids = set(re.findall(r'\bid="([\w-]+)"', self.html))
        used = set(re.findall(r'\$\("([\w-]+)"\)', self.js)) | set(re.findall(r'getElementById\("([\w-]+)"\)', self.js))
        self.assertEqual(sorted(used - ids), [])
        called = set(re.findall(r"\bapi\.(\w+)\(", self.js))
        self.assertLessEqual({"settings", "set_setting", "set_startup", "alerts", "alerts_clear"}, called)
        self.assertEqual(sorted(called - {n for n in dir(uiwin.Api) if not n.startswith("_")}), [])

    def test_alert_text_is_escaped(self):
        render = self.js[self.js.index("function renderAlerts"):]
        render = render[:render.index("\n}\n")]
        self.assertIn("esc(unitText(e.title))", render)
        self.assertIn("esc(unitText(e.text))", render)

    def test_units_used_everywhere_temperatures_show(self):
        self.assertNotRegex(self.js, r"\} °C`", "every shown temperature goes through tempTxt")
        self.assertNotIn("mbit(", self.js)


class TestReadOnly(unittest.TestCase):
    def test_alerts_only_look(self):
        src = read(os.path.join(ROOT, "vantage", "alerts.py"))
        for word in ("nvidia-smi", "powercfg", "schtasks", "subprocess", "ctypes", "nvml", "open(", "import os",
                     "winreg", "win32"):
            self.assertNotIn(word, src, word)

    def test_no_hardware_writes_anywhere_new(self):
        for name in ("alerts.py", "startup.py", "hotkeys.py", "settings.py", "core.py", "tray.py", "uiwin.py",
                     "readers.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            self.assertEqual(re.findall(r"nvml\w*Set\w*", src), [], name)
            self.assertNotIn("nvidia-smi", src, name)
            self.assertNotIn("powercfg", src, name)


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
