"""A real GNOME on Wayland that nobody sees, for the tests: gnome-shell --headless (GNOME 46 and later have it) with its own
message bus (also in place of the system's), its own runtime folder and its own settings. It draws into memory; the real desktop,
its settings and the screen are never touched. The hidden X11 screen can't show what only happens on Wayland.

    with Hidden() as h:   h.env for the programs started in it;  h.windows() = [(process, title, has the focus)]
    with Hidden(x11=True) as h:   with XWayland too, as on the real desktop. GNOME starts part of that through systemd; a stand-in on
                                  the hidden bus says "done" (`python hidden_wayland.py systemd` is that program)
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

LEAVE_OUT = ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "GDK_BACKEND", "GSETTINGS_BACKEND", "DBUS_SESSION_BUS_ADDRESS",
             "XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID", "SESSION_MANAGER", "INVOCATION_ID", "XDG_SESSION_ID")
START = """export DBUS_SYSTEM_BUS_ADDRESS=$DBUS_SESSION_BUS_ADDRESS
gsettings set org.gnome.shell enabled-extensions "['ubuntu-appindicators@ubuntu.com']"
echo "$DBUS_SESSION_BUS_ADDRESS" > "$XDG_RUNTIME_DIR/bus-address"
exec gnome-shell --headless --wayland --no-x11 --unsafe-mode --virtual-monitor 1600x1000 --wayland-display wl-hidden"""


def missing():
    """Why it can't be used here, or None."""
    for program in ("gnome-shell", "dbus-run-session", "gsettings", "gdbus"):
        if not shutil.which(program):
            return f"{program} is not installed"
    return None if "--headless" in subprocess.run(["gnome-shell", "--help"], capture_output=True, text=True).stdout else "gnome-shell has no --headless"


def systemd():
    """The stand-in for systemd: every unit asked for is started at once."""
    from gi.repository import Gio, GLib
    one = '<arg type="s" direction="in"/>'
    xml = f"""<node><interface name="org.freedesktop.systemd1.Manager">
<method name="StartUnit">{one}{one}<arg type="o" direction="out"/></method><method name="StopUnit">{one}{one}<arg type="o" direction="out"/></method>
<signal name="JobRemoved"><arg type="u"/><arg type="o"/><arg type="s"/><arg type="s"/></signal></interface></node>"""
    path, name, job = "/org/freedesktop/systemd1", "org.freedesktop.systemd1", "/org/freedesktop/systemd1/job/1"
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)

    def call(bus, sender, at, interface, method, args, answer):
        answer.return_value(GLib.Variant("(o)", (job,)))
        done = GLib.Variant("(uoss)", (1, job, args.unpack()[0], "done"))
        GLib.timeout_add(50, lambda: bus.emit_signal(None, path, name + ".Manager", "JobRemoved", done) and False)
    bus.register_object(path, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0], call, None, None)
    for own in (name, "org.gnome.SettingsDaemon.XSettings"):
        Gio.bus_own_name_on_connection(bus, own, Gio.BusNameOwnerFlags.NONE, None, None)
    GLib.MainLoop().run()


class Hidden:
    def __init__(self, x11=False):
        self.x11 = x11

    def __enter__(self):
        self.folder = tempfile.mkdtemp(prefix="vantage-hidden-")
        self.env = {k: v for k, v in os.environ.items() if k not in LEAVE_OUT}
        for name in ("RUNTIME_DIR", "CONFIG_HOME", "DATA_HOME", "STATE_HOME", "CACHE_HOME"):
            self.env["XDG_" + name] = os.path.join(self.folder, name[:3].lower())
            os.mkdir(self.env["XDG_" + name], 0o700)
        self.env.update(XDG_CURRENT_DESKTOP="ubuntu:GNOME", XDG_SESSION_TYPE="wayland", GIO_USE_VFS="local", NO_AT_BRIDGE="1", VANTAGE_HIDDEN=self.folder)
        self.shell = subprocess.Popen(["dbus-run-session", "--", "bash", "-c", START.replace(" --no-x11", "") if self.x11 else START], env=self.env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        address = os.path.join(self.env["XDG_RUNTIME_DIR"], "bus-address")

        def bus_address():
            try:
                with open(address) as f:
                    return f.read().strip()
            except OSError:
                return ""
        try:
            self._until(bus_address)
            bus = bus_address()
            self.env.update(DBUS_SESSION_BUS_ADDRESS=bus, DBUS_SYSTEM_BUS_ADDRESS=bus, WAYLAND_DISPLAY="wl-hidden", GDK_BACKEND="wayland")
            self._until(lambda: self.eval("Main.layoutManager._startingUp") is False)
            self.eval("Main.overview.hide()")
            if self.x11:
                subprocess.Popen([sys.executable, os.path.abspath(__file__), "systemd"], env=self.env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._until(lambda: "org.gnome.SettingsDaemon.XSettings" in self._names())
                for name in ("DISPLAY", "XAUTHORITY"):
                    self.env[name] = self.eval(f"imports.gi.GLib.getenv('{name}')")
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        """Ends what was started in here, and only that: what has this test's own mark in its environment."""
        mark = f"VANTAGE_HIDDEN={self.folder}".encode()
        for how in (signal.SIGTERM, signal.SIGKILL):
            for pid in filter(str.isdigit, os.listdir("/proc")):
                try:
                    with open(f"/proc/{pid}/environ", "rb") as f:
                        if int(pid) != os.getpid() and mark in f.read().split(b"\0"):
                            os.kill(int(pid), how)
                except OSError:
                    pass
            time.sleep(0.7)
        self.shell.wait(5)
        for name in ("doc", "gvfs"):  # what the desktop's own services mounted in there and may have left
            mounted = os.path.join(self.env["XDG_RUNTIME_DIR"], name)
            if os.path.ismount(mounted) or name == "doc":
                subprocess.run(["fusermount3", "-u", "-z", mounted], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(self.folder, ignore_errors=True)

    def _names(self):
        return subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus", "--object-path", "/org/freedesktop/DBus",
                               "--method", "org.freedesktop.DBus.ListNames"], env=self.env, capture_output=True, text=True, timeout=20).stdout

    @staticmethod
    def _until(what, seconds=25.0):
        end = time.time() + seconds
        while time.time() < end:
            if what():
                return
            time.sleep(0.1)
        raise RuntimeError("the hidden desktop did not come up")

    def eval(self, script):
        """What a line of the shell's own JavaScript gives, or None if it doesn't answer."""
        out = subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.Shell", "--object-path", "/org/gnome/Shell", "--method",
                              "org.gnome.Shell.Eval", f"JSON.stringify({script}) ?? 'null'"], env=self.env, capture_output=True, text=True, timeout=20).stdout
        if not out.startswith("(true, "):
            return None
        text = out.strip()[len("(true, "):-1]
        text = json.loads(text) if text.startswith('"') else text.strip("'").replace("\\\\", "\\").replace("\\'", "'")
        text = json.loads(text) if text else None
        return json.loads(text) if isinstance(text, str) else text

    def windows(self):
        return [tuple(w) for w in self.eval("global.get_window_actors().map(a => a.meta_window).map(w => [w.get_pid(), w.get_title(), w.has_focus()])") or []]

    def drag(self, x, y, dx, dy):
        """Press there, move in steps, let go."""
        self.click(x, y, (1,))
        for i in range(1, 6):
            self.eval(f"(() => {{ mouse.notify_absolute_motion(imports.gi.GLib.get_monotonic_time(), {x + dx * i // 5}, {y + dy * i // 5}); return 1 }})()")
            time.sleep(0.05)
        time.sleep(0.2)
        self.eval("(() => { mouse.notify_button(imports.gi.GLib.get_monotonic_time(), 1, 0); return 1 })()")

    def click(self, x, y, downs=(1, 0)):
        """A press and release of the left button there, with a mouse only the hidden desktop has."""
        self.eval("(() => { const C = imports.gi.Clutter; globalThis.mouse ??= C.get_default_backend().get_default_seat()"
                  f".create_virtual_device(C.InputDeviceType.POINTER_DEVICE); mouse.notify_absolute_motion(imports.gi.GLib.get_monotonic_time(), {x}, {y}); return 1 }})()")
        time.sleep(0.3)
        for down in downs:
            self.eval(f"(() => {{ mouse.notify_button(imports.gi.GLib.get_monotonic_time(), 1, {down}); return 1 }})()")
            time.sleep(0.1)

    def picture(self, path):
        subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.Shell", "--object-path", "/org/gnome/Shell/Screenshot", "--method",
                        "org.gnome.Shell.Screenshot.Screenshot", "false", "false", path], env=self.env, capture_output=True, timeout=20)


if __name__ == "__main__" and sys.argv[1:] == ["systemd"]:
    systemd()
