"""Step 25: games, FPS through MangoHud, the overlay, the mini panel and their hotkeys on Linux (0.22.0).

    python tests/test_step25.py [--quick]     (--quick leaves out the hidden GNOME desktop, about 25 s)

MangoHud isn't needed: a stand-in writes logs exactly as MangoHud's source does (0.6.9 and 0.8.1; every game, number and name is made
up). TestDesktop shows the real windows in a real GNOME on Wayland nobody sees (hidden_wayland.py), above a fullscreen window.
"""
import json
import os
import queue
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import vantage  # noqa: E402
from vantage import core, cost, games, minitext, settings, store, themes  # noqa: E402
if vantage.LINUX:
    from gi.repository import Gio  # noqa: E402
    import hidden_wayland  # noqa: E402
    from vantage.linux import app, mangohud, panels, panelwin, shortcut, tray  # noqa: E402
    from vantage.linux import games as linux_games  # noqa: E402

LINUX = unittest.skipUnless(vantage.LINUX, "Linux only")
QUICK = "--quick" in sys.argv
OLD = "fps,frametime,cpu_load,gpu_load,cpu_temp,gpu_temp,gpu_core_clock,gpu_mem_clock,gpu_vram_used,gpu_power,ram_used,elapsed"
NEW = "fps,frametime,cpu_load,cpu_power,gpu_load,cpu_temp,gpu_temp,gpu_core_clock,gpu_mem_clock,gpu_vram_used,gpu_power,ram_used,swap_used,process_rss,elapsed"
HEAD = "os,cpu,gpu,ram,kernel,driver,cpuscheduler\nMade-up OS,Made-up CPU,Made-up GPU,16000000,6.0,,none\n"


def rows(times, columns=OLD, start=1000.0):
    """Lines as MangoHud writes them: one per frame; elapsed in ns."""
    out, now = "", start
    for ms in times:
        now += ms
        cells = {"fps": f"{1000 / ms:g}", "frametime": f"{ms:g}", "elapsed": str(int(now * 1e6))}
        out += ",".join(cells.get(name, "7") for name in columns.split(",")) + "\n"
    return out


def until(what, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.05)
    return bool(what())


class Folder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="vantage-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def file(self, name, text="", mode=0o644):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def hud(self, version="0.6.9", installed=True):
        script = self.file("bin/mangohud", '#!/bin/sh\n' + ('[ "$1" = "--version" ] && exit 0\n' if version != "0.6.9" else "") + 'echo "with MangoHud: $*, $MANGOHUD_CONFIGFILE"\n', 0o755)
        return mangohud.MangoHud(os.path.join(self.dir, "config", "vantage", "MangoHud.conf"), os.path.join(self.dir, "logs"),
                                 which=lambda name: script if installed else None)

    def writer(self, path):
        """A program that has a log open, as a game with MangoHud has, until the test is over."""
        p = subprocess.Popen([sys.executable, "-c", "import sys, time; f = open(sys.argv[1], 'a'); print('open', flush=True); time.sleep(60)", path], stdout=subprocess.PIPE)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        p.stdout.readline()
        return p


@LINUX
class TestMangoHud(Folder):
    def test_off_until_it_is_asked_for(self):
        self.assertIs(settings.DEFAULTS["mangohud"], False)
        self.assertIs(settings.clean({})["mangohud"], False)
        self.assertIs(settings.clean({"mangohud": "yes"})["mangohud"], False)
        hud = self.hud()
        hud.start(False)
        self.assertFalse(os.path.exists(hud.conf), "nothing is written for someone who doesn't use it")
        self.assertEqual(hud.read(1), {})

    def options(self, hud):
        with open(hud.conf, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(len(text), mangohud.SIZE)
        lines = text.rstrip("\n").split("\n")
        return lines[0], dict(line.partition("=")[::2] for line in lines[2:])

    def test_what_it_is_told(self):
        for version in ("0.6.9", "0.8.1"):
            hud = self.hud(version)
            hud.start(True)
            first, on = self.options(hud)
            self.assertEqual(first, "# vantage: on")
            self.assertEqual((on["autostart_log"], on["log_interval"], on["output_folder"]), ("1", "0", hud.folder))
            for key in mangohud.KEYS:
                self.assertEqual(on[key], "", "MangoHud's own keys do nothing")
            if version == "0.6.9":
                self.assertIn("no_display", on)
            else:  # with no_display it would never start a log
                self.assertNotIn("no_display", on)
                self.assertEqual((on["alpha"], on["fps"], on["offset_x"]), ("0", "0", "30000"))
            hud.stop()
            first, quiet = self.options(hud)
            self.assertEqual(first, "# vantage: on", "Vantage quit; the setting stays")
            self.assertIn("no_display", quiet)
            self.assertNotIn("autostart_log", quiet)
            hud.apply(False)
            first, off = self.options(hud)
            self.assertEqual(first, "# vantage: off")
            self.assertIn("no_display", off)
            os.unlink(hud.conf)

    def test_one_change_is_one_write(self):
        """MangoHud reads its settings again at every change, and starts a new log each time."""
        hud = self.hud()
        hud.start(True)
        with mock.patch.object(os, "pwrite", side_effect=AssertionError("written again")):
            hud.apply(True)
        inode = os.stat(hud.conf).st_ino
        hud.apply(False)
        self.assertEqual(os.stat(hud.conf).st_ino, inode, "the same file: MangoHud watches it")

    def test_the_launch_script(self):
        hud, env = self.hud(), {"HOME": self.dir, "XDG_CONFIG_HOME": os.path.join(self.dir, "config"), "PATH": os.path.join(self.dir, "bin") + ":/usr/bin:/bin", "MANGOHUD_CONFIG": "full"}

        def play(**more):
            return subprocess.run([mangohud.PLAY, "sh", "-c", 'echo "game: $1 $MANGOHUD_CONFIG"', "x", "a b"], env=dict(env, **more), capture_output=True, text=True).stdout.strip()
        self.assertTrue(os.stat(mangohud.PLAY).st_mode & stat.S_IXUSR)
        self.assertEqual(play(), "game: a b full", "no settings yet: the game as it is")
        hud.start(True)
        self.assertTrue(play().startswith("with MangoHud: sh -c"), play())
        self.assertTrue(play().endswith(hud.conf))
        self.assertEqual(play(PATH="/usr/bin:/bin") if not shutil.which("mangohud") else "game: a b full", "game: a b full", "not installed")
        hud.apply(False)
        self.assertEqual(play(), "game: a b full", "switched off: nothing is loaded")

    def test_reading_a_log(self):
        for columns in (OLD, NEW):
            path = self.file("logs/game.csv", HEAD + columns + "\n" + rows([10.0] * 5, columns))
            log = mangohud.Log(path, 0)
            self.assertEqual(log.read(1), [10.0] * 5)
            self.assertEqual(log.read(2), [])
            with open(path, "a") as f:
                f.write(rows([20.0], columns) + "50,2")  # half a line
            self.assertEqual(log.read(3), [20.0])
            with open(path, "a") as f:
                f.write(rows([20.0], columns)[4:])
            self.assertEqual(log.read(4), [20.0])

    def test_only_frames_of_this_log_count(self):
        path = self.file("logs/game.csv", HEAD + OLD + "\n" + rows([500.0], start=-499.0) + "x,y\n" + "0,0,1,1,1,1,1,1,1,1,1,99\n" + rows([8.0]))
        self.assertEqual(mangohud.Log(path, 0).read(1), [8.0], "a frame that began before the log, rubbish and a zero are left out")

    def test_a_long_log_is_emptied(self):
        path = self.file("logs/game.csv", HEAD + OLD + "\n" + rows([10.0] * 200))
        log = mangohud.Log(path, 0)
        with mock.patch.object(mangohud, "EMPTY_AT", 1000):
            self.assertEqual(len(log.read(1)), 200)
        self.assertEqual(os.path.getsize(path), 0)
        with open(path, "a") as f:
            f.write(rows([5.0]))
        self.assertEqual(log.read(2), [5.0], "the columns are still known")

    def test_whose_log_it_is_and_cleaning_up(self):
        hud = self.hud()
        left = self.file("logs/old.csv", "left over")
        other = self.file("logs/notes.txt", "not a log")
        hud.start(True)
        self.assertFalse(os.path.exists(left))
        path = self.file("logs/game.csv", HEAD + OLD + "\n" + rows([10.0] * 3))
        p = self.writer(path)
        self.assertEqual(hud.read(10), {p.pid: [10.0] * 3})
        self.assertEqual(hud.read(11), {p.pid: []})
        summary = self.file("logs/game_summary.csv", "sums")
        hud.read(12)
        self.assertFalse(os.path.exists(summary))
        hud.read(60)
        self.assertTrue(os.path.exists(path), "still open: a game that is paused")
        p.kill()
        p.wait()
        hud.read(61)
        self.assertFalse(os.path.exists(path))
        self.assertTrue(os.path.exists(other))

    def test_how_to_get_it(self):
        self.assertEqual(mangohud.install_command(lambda name: name == "apt"), "sudo apt install mangohud")
        self.assertEqual(mangohud.install_command(lambda name: None), "")
        self.assertTrue(mangohud.launch_option().endswith("play.sh %command%"))
        with mock.patch.object(mangohud, "PLAY", "/a folder/play.sh"):
            self.assertEqual(mangohud.launch_option(), "'/a folder/play.sh' %command%")


@LINUX
class TestWhichGame(Folder):
    """A made-up /proc."""

    def process(self, pid, exe, cmdline="", start=100, gpu=False, memory=10, maps="", state="S"):
        base = os.path.join(self.dir, "proc", str(pid))
        os.makedirs(base + "/fd")
        os.symlink(exe, base + "/exe")
        os.symlink("/", base + "/cwd")
        os.symlink("/dev/dri/renderD128" if gpu else "/dev/null", base + "/fd/3")
        for name, text in (("stat", f"{pid} (a) b) {state} " + " ".join(["0"] * 18) + f" {start} 0"), ("cmdline", cmdline + "\0--secret\0"), ("statm", f"1 {memory} 0"), ("maps", maps)):
            self.file(f"proc/{pid}/{name}", text)

    def find(self, always=(), never=(), logging=()):
        found = linux_games.Processes(os.path.join(self.dir, "proc")).find(set(always), set(never), set(logging))
        return found and found[:2]

    def test_a_game_of_a_library(self):
        game = "/home/x/.steam/steam/steamapps/common/Demo Game/bin/demo"
        self.process(10, "/usr/bin/browser", gpu=True, memory=900)
        self.process(11, "/home/x/.steam/steam/steamapps/common/Proton 9.0/files/bin/thing", gpu=True, memory=900)
        self.process(12, game.replace("demo", "crash-reporter"), memory=900)
        self.assertIsNone(self.find())
        self.process(13, game, gpu=True)
        self.assertEqual(self.find(), (13, game))
        self.assertIsNone(self.find(never=["demo"]))
        self.assertEqual(linux_games.Processes.title(game), "Demo Game")

    def test_a_windows_game(self):
        """Wine: the program is Wine's; the game is the .exe in its command line, and where that is says its map of memory."""
        exe = "/home/x/steamapps/common/Sample Racer/Racer.exe"
        self.process(20, "/home/x/steamapps/common/Proton 9.0/files/bin/wine64-preloader", "S:\\common\\Sample Racer\\Racer.exe", gpu=True,
                     maps=f"1-2 r--p 0 0:1 9    /usr/lib/x.so\n3-4 r--p 0 0:1 9    {exe}\n")
        self.process(21, "/home/x/steamapps/common/Proton 9.0/files/bin/wine64-preloader", "C:\\windows\\system32\\services.exe", gpu=True, memory=99)
        self.assertEqual(self.find(), (20, exe))
        self.assertEqual((games.exe_name(exe), linux_games.Processes.title(exe)), ("racer.exe", "Sample Racer"))

    def test_the_lists_and_a_log(self):
        self.process(30, "/opt/thing/player")
        self.assertIsNone(self.find())
        self.assertEqual(self.find(always=["player"]), (30, "/opt/thing/player"))
        self.assertEqual(self.find(logging=[30]), (30, "/opt/thing/player"))
        self.assertIsNone(self.find(never=["player"], logging=[30]))
        self.process(31, "/opt/thing/bigger", memory=500)
        self.assertEqual(self.find(always=["bigger"], logging=[30])[0], 30, "the one with a log")

    def test_one_that_ended(self):
        self.process(40, "/x/games/a/a", gpu=True, state="Z")
        self.assertIsNone(self.find())
        p = linux_games.Processes(os.path.join(self.dir, "proc"))
        self.process(41, "/x/games/a/a", gpu=True, start=5)
        self.assertEqual((p.alive(41, 5), p.alive(41, 6), p.alive(99, 5)), (True, False, False))

    def test_names_for_the_lists(self):
        for name in ("game", "My Game.x86_64", "racer.exe"):
            self.assertTrue(games.valid_name(name), name)
        for name in ("a/b", "", "x", " game", "a\nb", None, "y" * 81):
            self.assertFalse(games.valid_name(name), name)
        with self.assertRaises(ValueError):
            games.change_list({}, "steam", "always")


@LINUX
class TestAPlay(Folder):
    def setUp(self):
        super().setUp()
        self.values, self.now = {"games_always": ["demo"], "games_never": [], "mangohud": True}, 1000.0
        self.store = store.Store(os.path.join(self.dir, "history.db"))
        self.addCleanup(self.store.close)
        self.source = mock.Mock()
        self.source.find.return_value = None
        self.source.alive.return_value = True
        self.source.path.return_value = ""
        self.source.title = linux_games.Processes.title

    def watcher(self, **hud):
        w = linux_games.Watcher(store=self.store, settings=lambda: self.values, readings=lambda: (60, 55, 90), hud=self.hud(**hud), source=self.source, clock=lambda: self.now)
        w.cleanup()
        return w

    def step(self, w, seconds=1):
        for _ in range(seconds):
            self.now += 1
            w.step(self.now)
        return w.view()

    def test_frames_become_fps_and_a_session(self):
        w = self.watcher()
        path = self.file("logs/demo.csv", HEAD + OLD + "\n")
        p = self.writer(path)
        self.source.find.return_value = (p.pid, "/x/games/Demo Game/demo", 5)
        self.step(w, 2)
        self.assertEqual(w.events.get_nowait(), ("started", "Demo Game"))
        for i in range(10):
            with open(path, "a") as f:
                f.write(rows([10.0] * 99 + [40.0], start=1000 + i * 1030))
            view = self.step(w)
        self.assertEqual((view["state"], view["hud"]), ("on", True))
        self.assertAlmostEqual(view["play"]["now"]["fps"], 100 * 1000 / 1030, 3)
        self.assertAlmostEqual(view["play"]["fps"], 100 * 1000 / 1030, 3)
        self.assertNotIn("quiet", view["play"])
        self.source.alive.return_value = False
        self.source.find.return_value = None
        view = self.step(w)
        self.assertEqual((view["play"], view["state"]), (None, "off"))
        session = self.store.sessions()[0]
        self.assertEqual((session["game"], session["exe"], session["max_cpu"], session["fps_seconds"]), ("Demo Game", "demo", 60, 10))
        self.assertAlmostEqual(session["avg_fps"], 97.087, 2)

    def test_no_numbers_without_mangohud(self):
        """The play counts; FPS stays empty and says why."""
        self.source.find.return_value = (77, "/x/games/Demo Game/demo", 5)
        for change, installed, state in (({"mangohud": False}, True, "off"), ({}, False, "missing"), ({}, True, "missing")):
            self.values = dict(self.values, mangohud=True, **{}) | change
            w = self.watcher(installed=installed)
            view = self.step(w, 30)
            self.assertEqual(view["state"], state)
            self.assertTrue(view["detail"])
            self.assertTrue(view["play"]["quiet"])
            self.assertIsNone(view["play"]["now"])
            self.assertIsNone(view["play"]["fps"])
            self.assertEqual(minitext.fps_pieces(view), [("—", "dim")])
            session = w.finish(self.now)
            self.assertIsNone(session["avg_fps"])
            self.assertGreater(session["seconds"], 20)
        self.assertEqual(minitext.fps_pieces({"play": {"now": None}}), [("waiting", "dim")], "as on Windows")

    def test_a_game_that_draws_in_another_process(self):
        w = self.watcher()
        path = self.file("logs/real.csv", HEAD + OLD + "\n")
        p = self.writer(path)
        self.source.find.return_value = (77, "/x/games/Demo Game/launcher", 5)
        self.source.path.side_effect = lambda pid: "/x/games/Demo Game/real" if pid == p.pid else ""
        self.step(w, 2)
        with open(path, "a") as f:
            f.write(rows([10.0] * 100))
        self.assertAlmostEqual(self.step(w)["play"]["now"]["fps"], 100)
        self.source.path.side_effect = lambda pid: "/x/games/Another/real"
        with open(path, "a") as f:
            f.write(rows([10.0] * 100))
        self.assertIsNone(self.step(w)["play"]["now"], "another game's frames aren't this one's")

    def test_switching_off_during_a_game(self):
        w = self.watcher()
        self.source.find.return_value = (77, "/x/games/Demo Game/demo", 5)
        self.step(w, 2)
        self.values = dict(self.values, mangohud=False)
        self.assertEqual(self.step(w)["state"], "off")
        with open(w.hud.conf) as f:
            self.assertEqual(f.readline().strip(), "# vantage: off")

    def test_a_folder_that_cant_be_written(self):
        w = self.watcher()
        self.source.find.return_value = (77, "/x/games/Demo Game/demo", 5)
        with mock.patch.object(w.hud, "apply", side_effect=PermissionError):
            view = self.step(w, 2)
        self.assertEqual((view["state"], view["play"]["title"]), ("error", "Demo Game"))


@LINUX
class TestHotkeys(unittest.TestCase):
    def setUp(self):
        self.backend = Gio.memory_settings_backend_new()
        self.s = shortcut.Shortcut(self.backend, "ubuntu:GNOME")
        self.main = self.s._settings(shortcut.KEYS)
        self.other = shortcut.FOLDER + "other-program/"
        self.main.set_strv("custom-keybindings", [self.other])
        entry = self.s._entry(self.other)
        self.kept = {"name": "Another program", "command": "/opt/other --go", "binding": "<Control><Alt>p"}
        for key, value in self.kept.items():
            entry.set_string(key, value)

    def others(self):
        entry = self.s._entry(self.other)
        return {key: entry.get_string(key) for key in self.kept}

    def test_three_of_them(self):
        self.assertIsNone(self.s.set("Ctrl+Alt+V"))
        self.assertIsNone(self.s.set("Ctrl+Alt+O", "overlay"))
        self.assertIsNone(self.s.set("Ctrl+Alt+M", "mini"))
        self.assertEqual(self.main.get_strv("custom-keybindings"), [self.other] + list(shortcut.PATHS.values()))
        self.assertEqual(self.s.status()["keys"], {"window": {"on": True, "text": "Ctrl+Alt+V"}, "overlay": {"on": True, "text": "Ctrl+Alt+O"}, "mini": {"on": True, "text": "Ctrl+Alt+M"}})
        self.assertTrue(self.s._entry(shortcut.PATHS["mini"]).get_string("command").endswith("vantage.py --toggle mini"))
        self.assertIn("already used", self.s.set("Ctrl+Alt+P", "overlay"))
        self.assertIn("already used", self.s.set("Ctrl+Alt+V", "overlay"), "Vantage's own window has it")
        self.assertIsNone(self.s.set("", "overlay"))
        self.assertEqual(self.main.get_strv("custom-keybindings"), [self.other, shortcut.PATHS["window"], shortcut.PATHS["mini"]])
        self.assertEqual(self.others(), self.kept, "another program's shortcut")

    def test_through_the_core(self):
        with tempfile.TemporaryDirectory() as folder:
            c = core.Core(settings_path=os.path.join(folder, "settings.json"), shortcut=self.s)
            self.addCleanup(c.link.close)
            view = c.handle("settings", ())
            self.assertEqual({n: k["text"] for n, k in view["shortcut"]["keys"].items()}, {"window": "Ctrl+Alt+V", "overlay": "Ctrl+Alt+O", "mini": "Ctrl+Alt+M"})
            self.assertEqual(view["hotkeys"]["overlay"]["state"], "off")
            self.assertTrue(c.handle("set_shortcut", (True, "overlay"))["ok"])
            self.assertTrue(c.handle("set_setting", ("hotkey_overlay", "Ctrl+Shift+F9"))["ok"])
            self.assertEqual(self.s.status()["keys"]["overlay"], {"on": True, "text": "Ctrl+Shift+F9"})
            self.assertEqual((c.handle("overlay", ())["hotkey"], c.handle("overlay", ())["hotkey_state"]), ("Ctrl+Shift+F9", "ok"))
            self.assertFalse(c.handle("set_shortcut", (True, "nothing"))["ok"])
            self.assertEqual(self.main.get_strv("custom-keybindings"), [self.other, shortcut.PATHS["overlay"]])

    def test_what_a_hotkey_asks(self):
        with tempfile.TemporaryDirectory() as folder:
            one, actions = app.Instance(os.path.join(folder, "lock"), os.path.join(folder, "sock")), queue.SimpleQueue()
            self.assertTrue(one.claim())
            self.addCleanup(one.close)
            one.listen(actions)
            with mock.patch.object(app, "Instance", lambda: app_instance), mock.patch.dict(os.environ, XDG_ACTIVATION_TOKEN="tok"):
                app_instance = one
                for words in (["--toggle", "overlay"], ["--toggle", "mini"]):
                    self.assertEqual(app.run(words), 0)
            self.assertEqual([actions.get(timeout=2) for _ in range(2)], [("hotkey", "overlay"), ("hotkey", "mini")])


class FakeProcess:
    """In the place of panelwin.py: keeps what it is told."""

    def __init__(self, lines=(), code=None):
        self.told, self.code = [], code
        reader, self._writer = os.pipe()
        self.stdout = open(reader, "rb")
        for line in lines:
            self.say(line)
        self.stdin = mock.Mock(write=lambda data: self.told.append(json.loads(data)), close=self.end)

    def say(self, what):
        os.write(self._writer, json.dumps(what).encode() + b"\n")

    def end(self):
        if self._writer is not None:
            os.close(self._writer)
            self._writer, self.code = None, 0 if self.code is None else self.code

    def poll(self):
        return self.code

    def wait(self, seconds=None):
        return self.code

    terminate = kill = end


@LINUX
class TestPanels(unittest.TestCase):
    def make(self, launch):
        p = panels.Panels(launch)
        self.assertTrue(p.start())
        self.addCleanup(p.stop)
        return p

    def test_a_process_only_while_something_shows(self):
        made = []
        p = self.make(lambda: made.append(FakeProcess([{"ready": "x11"}])) or made[-1])
        mini, over = panels.MiniPanel(p, 5, 6, 70, True), panels.Overlay(p, "top-left", "l", "bare")
        mini.set_theme("daylight")
        time.sleep(0.2)
        self.assertEqual(made, [])
        mini.set_rows([("CPU", [("48 °C", "ink")])])
        mini.show(True)
        self.assertTrue(until(lambda: made and made[0].told and p.backend == "x11"))
        told = made[0].told[-1]
        self.assertEqual((told["theme"], told["mini"], told["overlay"]["show"]), ("daylight", {"show": True, "x": 5, "y": 6, "opacity": 70, "through": True, "rows": [["CPU", [["48 °C", "ink"]]]]}, False))
        over.show(True)
        self.assertTrue(until(lambda: made[0].told[-1]["overlay"]["show"]))
        self.assertEqual(made[0].told[-1]["overlay"]["corner"], "top-left")
        made[0].say({"moved": [40, 50]})
        self.assertEqual(mini.actions.get(timeout=2), ("moved", 40, 50))
        made[0].say({"hide": "mini"})
        self.assertEqual(mini.actions.get(timeout=2), ("hide",))
        mini.show(False)
        over.show(False)
        self.assertTrue(until(lambda: p.proc is None and made[0].code == 0))
        self.assertEqual(len(made), 1)

    def test_one_that_keeps_ending(self):
        made = []
        with mock.patch.object(panels, "AGAIN", 0.05):
            p = self.make(lambda: made.append(FakeProcess(code=1)) or made[-1])
            over = panels.Overlay(p)
            over.show(True)
            self.assertTrue(until(lambda: p.failed))
            self.assertEqual(len(made), panels.TRIES)
            self.assertIn("could not start", over.problem())
            time.sleep(0.3)
            self.assertEqual(len(made), panels.TRIES, "it rests")

    def test_the_core_never_waits(self):
        class Stuck(FakeProcess):
            def __init__(self):
                super().__init__()
                self.stdin.write = lambda data: time.sleep(1.5)
        p = self.make(Stuck)
        over = panels.Overlay(p)
        over.show(True)
        time.sleep(0.2)
        start = time.monotonic()
        for i in range(50):
            over.set_rows([("fps", "FPS", [(str(i), "ink")])])
        self.assertLess(time.monotonic() - start, 0.2)

    def test_the_core_with_the_real_facades(self):
        made = []
        p = panels.Panels(lambda: made.append(FakeProcess([{"ready": "x11"}])) or made[-1])
        with tempfile.TemporaryDirectory() as folder:
            t = tray.Tray()
            c = core.Core(tray=t, settings_path=os.path.join(folder, "settings.json"), make_mini=lambda *a: panels.MiniPanel(p, *a), make_overlay=lambda *a: panels.Overlay(p, *a))
            self.addCleanup(c.close)
            c.start_mini()
            c.start_overlay()
            c._sync_mini()
            self.assertEqual([item[1]["label"] for item in t.items() if "label" in item[1]][1:3], ["Mini panel", "Overlay"])
            self.assertTrue(c.handle("overlay_show", (True,))["ok"])
            c.toggle_mini()
            c._sync_mini()
            self.assertEqual([item[1].get("toggle-state") for item in t.items() if item[2] in (("mini",), ("overlay",))], [1, 1])
            self.assertTrue(until(lambda: made and made[0].told and made[0].told[-1]["mini"]["show"]))
            made[0].say({"moved": [40, 50]})
            self.assertTrue(until(lambda: c.mini.actions.qsize()))
            c._sync_mini()
            self.assertEqual(settings.spot(c.settings), (40, 50))
            p.backend = "wayland"
            c._sync_mini()
            self.assertFalse(c.overlay_on)
            answer = c.handle("overlay_show", (True,))
            self.assertFalse(answer["ok"])
            self.assertIn("XWayland", answer["error"])
            self.assertEqual(c.handle("mini", ())["backend"], "wayland")

    def test_every_theme_and_only_themes(self):
        for theme in themes.IDS:
            look = themes.native(theme)
            for back in ("box", "see", "bare"):
                text = panelwin.css(theme, "Sans", "l", back)
                self.assertIn(panelwin.css_colour(look["mini"]["back"]), text)
                self.assertNotIn("#", text)
                if back == "bare":
                    self.assertIn(f"1px 0px {panelwin.css_colour(look['overlay']['outline'])}", text)
                else:
                    self.assertIn(panelwin.css_colour(look["overlay"]["box"][back][0], panelwin.SEE if back == "see" else 1), text)
        with open(panelwin.__file__, encoding="utf-8") as f:
            self.assertNotRegex(f.read(), r"#[0-9a-fA-F]{6}\b")

    def test_corners(self):
        area = (66, 32, 1534, 968)
        self.assertEqual([panelwin.corner_spot(area, 100, 50, c) for c in settings.CHOICES["overlay_corner"]], [(78, 44), (1488, 44), (78, 938), (1488, 938)])

    def test_cost_counts_it(self):
        self.assertEqual(cost.vantage_role(["python3", cost.SCRIPT, "--panels"]), "core")


@LINUX
class TestSetting(unittest.TestCase):
    def test_the_screen_gets_what_it_shows(self):
        with tempfile.TemporaryDirectory() as folder:
            c = core.Core(settings_path=os.path.join(folder, "settings.json"))
            self.addCleanup(c.link.close)
            self.assertIs(c.handle("games", ())["mangohud"]["on"], False)
            self.assertIs(c._game_settings()["mangohud"], False)
            self.assertTrue(c.handle("set_setting", ("mangohud", True))["ok"])
            self.assertIs(c.handle("games", ())["mangohud"]["on"], True)
            self.assertIs(c._game_settings()["mangohud"], True)
            self.assertIn("%command%", c.handle("games", ())["mangohud"]["option"])


GAME = """import gi, sys
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk
w = Gtk.Window(title="Made-up game")
w.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
w.connect("button-press-event", lambda *_: print("pressed", flush=True))
w.fullscreen()
w.show_all()
print("up", flush=True)
Gtk.main()"""


@LINUX
@unittest.skipIf(QUICK, "--quick")
class TestDesktop(unittest.TestCase):
    """The real windows in GNOME on Wayland, above a fullscreen window: they stay on top, in place, and let clicks through."""

    @classmethod
    def setUpClass(cls):
        why = hidden_wayland.missing() or (None if shutil.which("Xwayland") else "Xwayland is not installed")
        if why:
            raise unittest.SkipTest(why)
        cls.h = hidden_wayland.Hidden(x11=True)
        cls.h.__enter__()
        cls.addClassCleanup(cls.h.__exit__)
        with mock.patch.dict(os.environ, cls.h.env, clear=True), mock.patch.object(panels.uiproc, "UI_LOG", os.path.join(cls.h.folder, "ui.log")):
            cls.p = panels.Panels()
            cls.p.start()
            cls.addClassCleanup(cls.p.stop)
            cls.mini, cls.over = panels.MiniPanel(cls.p, 300, 200), panels.Overlay(cls.p, "top-right", "m", "see")
            cls.mini.set_rows([("CPU", [("48 °C", "ink"), (" · ", "dim"), ("12%", "ink")]), ("FPS", [("—", "dim")])])
            cls.over.set_rows([("fps", "FPS", [("144", "ink")]), ("cpu", "CPU", [("61°", "hot")])])
            cls.mini.show(True)
            cls.over.show(True)
            until(lambda: len(cls.windows()) == 2, 15)

    @classmethod
    def windows(cls):
        """{title: (layer, above, focus, x, y, width, height)}, the lowest first."""
        found = cls.h.eval("global.get_window_actors().map(a => a.meta_window).map(w => [w.get_title(), w.get_layer(), w.is_override_redirect(), w.has_focus(), "
                           "...['x', 'y', 'width', 'height'].map(k => w.get_frame_rect()[k])])") or []
        return {title: rest for title, *rest in found}

    def game(self):
        p = subprocess.Popen([sys.executable, "-c", GAME], env=dict(self.h.env, GDK_BACKEND="wayland"), stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        self.assertEqual(p.stdout.readline(), "up\n")
        self.assertTrue(until(lambda: "Made-up game" in self.windows()))
        return p

    def test_1_where_they_are(self):
        self.assertEqual(self.p.backend, "x11")
        now = self.windows()
        self.assertEqual(now["Vantage mini panel"][3:6], [300, 200, 250])
        x, y, w, _ = now["Vantage overlay"][3:]
        left, top, width, _ = self.h.eval("(a => [a.x, a.y, a.width, a.height])(Main.layoutManager.getWorkAreaForMonitor(0))")
        self.assertEqual((x + w, y), (left + width - panelwin.MARGIN, top + panelwin.MARGIN))

    def test_2_above_a_fullscreen_game(self):
        p = self.game()
        order = list(self.windows())
        self.assertLess(order.index("Made-up game"), min(order.index("Vantage mini panel"), order.index("Vantage overlay")))
        self.assertTrue(until(lambda: self.windows()["Made-up game"][2], 5), f"the game keeps the focus: {self.windows()}")
        x, y, w, h = self.windows()["Vantage overlay"][3:]
        self.h.click(800, 800)  # the first press of a new mouse gets lost
        self.h.click(800, 800)
        self.assertEqual(p.stdout.readline(), "pressed\n")
        time.sleep(0.5)
        os.set_blocking(p.stdout.fileno(), False)
        while p.stdout.readline():
            pass
        self.h.click(x + w // 2, y + h // 2)
        self.assertTrue(until(lambda: "pressed" in (p.stdout.readline() or ""), 3), "a click goes through the overlay to the game")
        self.assertTrue(self.windows()["Made-up game"][2])
        while p.stdout.readline():
            pass
        self.h.click(400, 230)
        time.sleep(0.5)
        self.assertFalse(p.stdout.readline(), "the mini panel keeps its clicks")
        self.assertTrue(self.windows()["Made-up game"][2], "a click on the mini panel leaves the focus with the game")
        self.mini.set_through(True)
        time.sleep(0.7)
        self.h.click(800, 800)  # GNOME looks again at what is below the pointer when it moves
        time.sleep(0.5)
        while p.stdout.readline():
            pass
        self.h.click(400, 230)
        self.assertTrue(until(lambda: "pressed" in (p.stdout.readline() or ""), 3), "unless clicks go through it")

    def test_2b_dragging(self):
        self.mini.set_through(False)
        time.sleep(0.7)
        self.h.click(800, 800)
        self.h.click(800, 800)
        self.h.drag(400, 230, 120, 80)
        self.assertEqual(self.mini.actions.get(timeout=5), ("moved", 420, 280))
        self.assertTrue(until(lambda: self.windows()["Vantage mini panel"][3:5] == [420, 280]), self.windows())
        self.mini.show(False)
        self.assertTrue(until(lambda: "Vantage mini panel" not in self.windows()))
        self.mini.show(True)
        self.assertTrue(until(lambda: self.windows().get("Vantage mini panel", [0] * 5)[3:5] == [420, 280]), "shown again where it was")

    def test_3_changes(self):
        self.over.set_look("bottom-left", "l", "bare")
        self.over.set_theme("daylight")
        left, top, _, height = self.h.eval("(a => [a.x, a.y, a.width, a.height])(Main.layoutManager.getWorkAreaForMonitor(0))")
        self.assertTrue(until(lambda: self.windows()["Vantage overlay"][3] == left + panelwin.MARGIN), self.windows())
        self.assertTrue(until(lambda: sum(self.windows()["Vantage overlay"][4:7:2]) == top + height - panelwin.MARGIN), self.windows())
        self.over.set_rows([])
        self.assertTrue(until(lambda: "Vantage overlay" not in self.windows()), "nothing chosen: nothing shown")
        self.mini.show(False)
        self.over.show(False)
        self.assertTrue(until(lambda: self.p.proc is None))
        self.assertTrue(until(lambda: self.windows() == {}), self.windows())
        with open(os.path.join(self.h.folder, "ui.log")) as f:
            self.assertNotIn("Traceback", f.read())


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
