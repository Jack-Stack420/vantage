"""A made-up desktop for the Linux tests: a private message bus with a tray (StatusNotifierWatcher) and a notification service
that only write down what they are told, so nothing ever reaches the real desktop.

    with Desktop() as d:           a bus with nothing on it
        d.tray(host=True)          the tray turns up; d.tray_gone() takes it away
        d.notes()                  the notification service turns up
        d.ask(item, path, ...)     call the program's own icon or menu, as the desktop does

    python tests/fake_desktop.py COMMAND ...    runs COMMAND with such a desktop and prints what reaches it (for a look by hand)
"""
import os
import subprocess
import sys
import tempfile
import threading
import time

from gi.repository import Gio, GLib

CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:tmpdir=%s</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>"""
WATCHER = """<node><interface name="org.kde.StatusNotifierWatcher">
<method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
<property name="IsStatusNotifierHostRegistered" type="b" access="read"/><property name="ProtocolVersion" type="i" access="read"/>
<property name="RegisteredStatusNotifierItems" type="as" access="read"/>
<signal name="StatusNotifierHostRegistered"/><signal name="StatusNotifierHostUnregistered"/></interface></node>"""
NOTES = """<node><interface name="org.freedesktop.Notifications">
<method name="GetCapabilities"><arg type="as" direction="out"/></method>
<method name="GetServerInformation"><arg type="s" direction="out"/><arg type="s" direction="out"/><arg type="s" direction="out"/><arg type="s" direction="out"/></method>
<method name="Notify"><arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/><arg type="s" direction="in"/>
<arg type="s" direction="in"/><arg type="as" direction="in"/><arg type="a{sv}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="out"/></method>
<signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal><signal name="ActivationToken"><arg type="u"/><arg type="s"/></signal>
<signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal></interface></node>"""


class Desktop:
    def __init__(self, say=lambda *_: None):
        self.say = say
        self.items, self.shown = [], []  # names that offered an icon; (title, text, actions, hints)
        self.host = True
        self._tray = self._notes = None

    def __enter__(self):
        self.folder = tempfile.TemporaryDirectory()
        config = os.path.join(self.folder.name, "bus.conf")
        with open(config, "w") as f:
            f.write(CONFIG % self.folder.name)
        self.daemon = subprocess.Popen(["dbus-daemon", "--config-file=" + config, "--print-address", "--nofork"], stdout=subprocess.PIPE, text=True)
        self.address = self.daemon.stdout.readline().strip()
        self.context = GLib.MainContext.new()
        self.loop = GLib.MainLoop.new(self.context, False)
        ready = threading.Event()

        def run():
            self.context.push_thread_default()
            self.bus = self.connect()
            for path, xml, call, get in (("/StatusNotifierWatcher", WATCHER, self._watcher, self._watcher_value),
                                         ("/org/freedesktop/Notifications", NOTES, self._note, None)):
                self.bus.register_object(path, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0], call, get, None)
            ready.set()
            self.loop.run()
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        ready.wait(5)
        return self

    def __exit__(self, *_):
        self.loop.quit()
        self.thread.join(3)
        self.daemon.terminate()
        self.daemon.wait(5)
        self.daemon.stdout.close()
        self.folder.cleanup()

    def connect(self):
        return Gio.DBusConnection.new_for_address_sync(
            self.address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)

    def _name(self, method, *args):
        self.ask("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", method, GLib.Variant("(su)" if len(args) > 1 else "(s)", args))

    def ask(self, name, path, interface, method, args=None):
        return self.bus.call_sync(name, path, interface, method, args, None, Gio.DBusCallFlags.NONE, 3000, None).unpack()

    def tray(self, host=True):
        self.host = host
        self._name("RequestName", "org.kde.StatusNotifierWatcher", 4)

    def tray_gone(self):
        self.items.clear()
        self._name("ReleaseName", "org.kde.StatusNotifierWatcher")

    def set_host(self, host):
        self.host = host
        self.signal("/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher", "StatusNotifierHostRegistered" if host else "StatusNotifierHostUnregistered")

    def notes(self):
        self._name("RequestName", "org.freedesktop.Notifications", 4)

    def signal(self, path, interface, name, args=None):
        self.bus.emit_signal(None, path, interface, name, args)

    def click_note(self, number, token=""):
        if token:
            self.signal("/org/freedesktop/Notifications", "org.freedesktop.Notifications", "ActivationToken", GLib.Variant("(us)", (number, token)))
        self.signal("/org/freedesktop/Notifications", "org.freedesktop.Notifications", "ActionInvoked", GLib.Variant("(us)", (number, "default")))

    def menu(self):
        """{label: number} of the icon's menu now."""
        _, (_, _, children) = self.ask(self.items[-1], "/MenuBar", "com.canonical.dbusmenu", "GetLayout", GLib.Variant("(iias)", (0, -1, [])))
        return {p.get("label", "-"): n for n, p, _ in children}

    def click(self, label):
        self.ask(self.items[-1], "/MenuBar", "com.canonical.dbusmenu", "Event", GLib.Variant("(isvu)", (self.menu()[label], "clicked", GLib.Variant("i", 0), 0)))

    def _watcher(self, bus, sender, path, interface, method, args, call):
        self.items.append(args.unpack()[0])
        self.say("tray icon of", self.items[-1])
        call.return_value(None)

    def _watcher_value(self, bus, sender, path, interface, name):
        return {"IsStatusNotifierHostRegistered": GLib.Variant("b", self.host), "ProtocolVersion": GLib.Variant("i", 0),
                "RegisteredStatusNotifierItems": GLib.Variant("as", self.items)}[name]

    def _note(self, bus, sender, path, interface, method, args, call):
        if method == "GetCapabilities":
            call.return_value(GLib.Variant("(as)", (["actions", "body", "body-markup"],)))
            return
        if method == "GetServerInformation":
            call.return_value(GLib.Variant("(ssss)", ("made up", "nobody", "1", "1.2")))
            return
        _, _, _, title, text, actions, hints, _ = args.unpack()
        self.shown.append((title, text, actions, hints))
        self.say("notification:", title, "|", text)
        call.return_value(GLib.Variant("(u)", (len(self.shown),)))


def wait(what, seconds=5.0):
    """True as soon as what() is."""
    end = time.time() + seconds
    while time.time() < end:
        if what():
            return True
        time.sleep(0.02)
    return bool(what())


if __name__ == "__main__":
    with Desktop(say=lambda *a: print(*a, flush=True)) as d:
        d.tray()
        d.notes()
        sys.exit(subprocess.call(sys.argv[1:], env=dict(os.environ, DBUS_SESSION_BUS_ADDRESS=d.address)))
