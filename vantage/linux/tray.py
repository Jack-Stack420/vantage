"""The tray icon and the notifications on Linux, in the place of ../tray.py and with the same methods. Both go over the
desktop's own message bus (D-Bus), through GLib, which python3-gi brings along; nothing extra is installed.

- The icon is a StatusNotifierItem with a com.canonical.dbusmenu menu: what KDE and most desktops show by themselves, and
  GNOME with the AppIndicator extension (part of Ubuntu's desktop). `alive` is true only while something really shows such
  icons: a watcher that took ours, with a host registered. Without one, closing the window quits Vantage (core.py).
  If the desktop's side goes away and comes back (the extension restarted), the icon is offered again.
- Notifications go to org.freedesktop.Notifications and work without a tray icon too. A click opens Vantage.

Everything here runs on one thread with its own GLib loop. What the user does goes on `actions`: ("open",), ("open", place),
("close",), ("toggle",), ("mini",), ("overlay",), ("quit",), and before them ("token", text): the desktop's permission to put a window in front (Wayland).
"""
import html
import os
import queue
import threading

from .. import NAME, VERSION, icon, themes

ITEM, MENU = "/StatusNotifierItem", "/MenuBar"
WATCHER, WATCHER_PATH = "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher"
NOTES, NOTES_PATH = "org.freedesktop.Notifications", "/org/freedesktop/Notifications"
SIZES = (16, 22, 24, 32, 48)
OPEN, CLOSE, LINE, QUIT, MINI, OVERLAY, LINE2 = range(1, 8)  # the menu's items
KEEP = 50  # notifications whose click is still understood

ITEM_XML = """<node><interface name="org.kde.StatusNotifierItem">
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="WindowId" type="i" access="read"/><property name="IconThemePath" type="s" access="read"/>
<property name="IconName" type="s" access="read"/><property name="IconPixmap" type="a(iiay)" access="read"/>
<property name="OverlayIconName" type="s" access="read"/><property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
<property name="AttentionIconName" type="s" access="read"/><property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
<property name="AttentionMovieName" type="s" access="read"/><property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
<property name="ItemIsMenu" type="b" access="read"/><property name="Menu" type="o" access="read"/>
<method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="XAyatanaSecondaryActivate"><arg type="u" direction="in"/></method>
<method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
<method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
<signal name="NewTitle"/><signal name="NewIcon"/><signal name="NewToolTip"/><signal name="NewStatus"><arg type="s"/></signal>
</interface></node>"""
MENU_XML = """<node><interface name="com.canonical.dbusmenu">
<property name="Version" type="u" access="read"/><property name="TextDirection" type="s" access="read"/>
<property name="Status" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
<method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
<arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
<method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/><arg type="a(ia{sv})" direction="out"/></method>
<method name="GetProperty"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>
<method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/><arg type="u" direction="in"/></method>
<method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
<method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
<method name="AboutToShowGroup"><arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/></method>
<signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})"/><arg type="a(ias)"/></signal>
<signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
</interface></node>"""


def pixmaps(theme):
    """The icon in a few sizes, as the desktop wants it: (width, height, alpha-red-green-blue bytes)."""
    return [(s, s, bytes(v for row in icon._pixels(s, theme) for r, g, b, a in row for v in (a, r, g, b))) for s in SIZES]


class Tray:
    def __init__(self, theme=themes.DEFAULT, actions=None, address=None):
        """actions: a queue that is also safe to fill from a signal handler (queue.SimpleQueue). address: another message bus, in tests."""
        self._address = address
        self.actions = actions if actions is not None else queue.SimpleQueue()
        self.theme = theme
        self.alive = False    # the icon can be seen
        self.closed = False   # the desktop's session is over: nothing can come back
        self._panels = {"mini": None, "overlay": None}
        self.bus = None
        self._open = False
        self._revision = 1
        self._hosted = self._taken = False
        self._pixmaps = None
        self._loop = self._context = None
        self._notes = {}      # notification number: where its click leads
        self._markup = None   # does the desktop read <b> and & in a notification
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="tray")

    # ---- called from other threads
    def start(self, wait=5.0):
        """True if there is an icon now. One that only turns up later still counts from then on."""
        self._thread.start()
        self._ready.wait(wait)
        return self.alive

    def stop(self):
        if self._loop is not None:
            self._later(self._loop.quit)
        if self._thread.is_alive():
            self._thread.join(timeout=3)

    @property
    def window_open(self):
        return self._open

    @window_open.setter
    def window_open(self, is_open):
        if bool(is_open) != self._open:
            self._open = bool(is_open)
            self._later(self._menu_changed)

    def _panel(name):
        """For the menu, as on Windows: None, or {"shown", ...}."""
        def put(self, now):
            before, self._panels[name] = self._panels[name], now
            if (before and before["shown"]) != (now and now["shown"]):
                self._later(self._menu_changed)
        return property(lambda self: self._panels[name], put)
    mini, overlay = _panel("mini"), _panel("overlay")
    del _panel

    def set_icon(self, theme):
        if theme != self.theme:
            self.theme, self._pixmaps = theme, None
            self._later(lambda: self._signal(ITEM, "org.kde.StatusNotifierItem", "NewIcon"))

    def notify(self, title, text, warning=False, place=None):
        """A desktop notification; False if the desktop shows none. A click on it opens the window, at `place` if given.
        warning changes nothing: "critical" ones stay on the screen until they are clicked away."""
        from gi.repository import GLib
        if self.bus is None or self.bus.is_closed():
            return False
        try:
            if self._markup is None:
                self._markup = "body-markup" in self._ask(NOTES, NOTES_PATH, NOTES, "GetCapabilities", wait=1500)[0]
            hints = {"image-data": GLib.Variant("(iiibiiay)", self._picture()), "urgency": GLib.Variant("y", 1)}
            number = self._ask(NOTES, NOTES_PATH, NOTES, "Notify", GLib.Variant("(susssasa{sv}i)", (
                NAME, 0, "", str(title)[:100], html.escape(str(text)[:400], quote=False) if self._markup else str(text)[:400],
                ["default", f"Open {NAME}"], hints, -1)), wait=1500)[0]
        except GLib.Error:
            return False
        with self._lock:
            self._notes[number] = place
            while len(self._notes) > KEEP:
                del self._notes[next(iter(self._notes))]
        return True

    # ---- helpers
    def _ask(self, name, path, interface, method, args=None, wait=3000):
        """Waits for the answer, `wait` ms at most: never on a main thread."""
        from gi.repository import Gio
        return self.bus.call_sync(name, path, interface, method, args, None, Gio.DBusCallFlags.NONE, wait, None).unpack()

    def _picture(self, size=48):
        rows = icon._pixels(size, self.theme)
        return size, size, size * 4, True, 8, 4, bytes(v for row in rows for px in row for v in px)

    def _later(self, what):
        """Run what() on the tray's thread."""
        from gi.repository import GLib
        if self._context is None:
            return
        def once(*_):
            what()
            return False
        source = GLib.idle_source_new()
        source.set_callback(once)
        source.attach(self._context)

    def _signal(self, path, interface, name, args=None):
        from gi.repository import GLib
        try:
            self.bus.emit_signal(None, path, interface, name, args)
        except (GLib.Error, AttributeError):
            pass

    # ---- the tray's thread
    def _run(self):
        try:
            from gi.repository import Gio, GLib
            self._context = GLib.MainContext.new()
            self._context.push_thread_default()
            self._loop = GLib.MainLoop.new(self._context, False)
            address = self._address or Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
            # A connection of its own: the shared one ends the whole program when the bus goes away
            self.bus = Gio.DBusConnection.new_for_address_sync(
                address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
            self.bus.connect("closed", self._bus_closed)
            for path, xml, call, get in ((ITEM, ITEM_XML, self._item_call, self._item_value), (MENU, MENU_XML, self._menu_call, self._menu_value)):
                self.bus.register_object(path, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0], call, get, None)
            self._name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
            self._ask("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "RequestName", GLib.Variant("(su)", (self._name, 4)))
            self.bus.signal_subscribe(NOTES, NOTES, None, NOTES_PATH, None, Gio.DBusSignalFlags.NONE, self._note_signal)
            self.bus.signal_subscribe(WATCHER, WATCHER, None, WATCHER_PATH, None, Gio.DBusSignalFlags.NONE, self._watcher_signal)
            Gio.bus_watch_name_on_connection(self.bus, WATCHER, Gio.BusNameWatcherFlags.NONE, self._watcher_there, self._watcher_gone)
            self._pixmaps = pixmaps(self.theme)
        except Exception as e:  # no session bus, no python3-gi: no icon and no notifications, the rest of Vantage works
            print(f"No tray icon: {type(e).__name__}: {e}", flush=True)
            self._ready.set()
            return
        self._loop.run()
        self.alive = False
        try:
            self.bus.close_sync(None)  # takes the icon away
        except GLib.Error:
            pass
        self._context.pop_thread_default()

    def _bus_closed(self, *_):
        self.alive, self.closed = False, True

    def _watcher_there(self, bus, name, owner):
        """Offer the icon. Not waiting for the answer here: the desktop may ask for the icon first."""
        from gi.repository import Gio, GLib

        def taken(bus, result):
            try:
                bus.call_finish(result)
                self._taken = True
            except GLib.Error:
                self._taken = False
            self._look_for_host()
        self._taken = False
        bus.call(WATCHER, WATCHER_PATH, WATCHER, "RegisterStatusNotifierItem", GLib.Variant("(s)", (self._name,)), None,
                 Gio.DBusCallFlags.NONE, 5000, None, taken)

    def _look_for_host(self):
        from gi.repository import Gio, GLib

        def answered(bus, result):
            try:
                self._hosted = bool(bus.call_finish(result).unpack()[0])
            except GLib.Error:
                self._hosted = False
            self._judge()
        self.bus.call(WATCHER, WATCHER_PATH, "org.freedesktop.DBus.Properties", "Get",
                      GLib.Variant("(ss)", (WATCHER, "IsStatusNotifierHostRegistered")), None, Gio.DBusCallFlags.NONE, 5000, None, answered)

    def _watcher_gone(self, *_):
        self._taken = self._hosted = False
        self._judge()

    def _watcher_signal(self, bus, sender, path, interface, name, args):
        if name in ("StatusNotifierHostRegistered", "StatusNotifierHostUnregistered"):
            self._look_for_host()
        elif name == "StatusNotifierItemUnregistered" and args.unpack()[0].startswith((self._name, self.bus.get_unique_name())):
            self._taken = False
            self._judge()

    def _judge(self):
        self.alive = self._taken and self._hosted
        self._ready.set()

    # ---- the icon
    def _item_value(self, bus, sender, path, interface, name):
        from gi.repository import GLib
        if name == "IconPixmap":
            self._pixmaps = self._pixmaps or pixmaps(self.theme)
            return GLib.Variant("a(iiay)", self._pixmaps)
        if name == "ToolTip":
            return GLib.Variant("(sa(iiay)ss)", ("", [], f"{NAME} {VERSION}", "Running"))
        if name.endswith("Pixmap"):
            return GLib.Variant("a(iiay)", [])
        kind, value = {"Category": ("s", "ApplicationStatus"), "Id": ("s", "vantage"), "Title": ("s", NAME), "Status": ("s", "Active"),
                       "WindowId": ("i", 0), "ItemIsMenu": ("b", False), "Menu": ("o", MENU)}.get(name, ("s", ""))
        return GLib.Variant(kind, value)

    def _item_call(self, bus, sender, path, interface, method, args, call):
        if method == "ProvideXdgActivationToken":
            self.actions.put(("token", args.unpack()[0]))
        elif method == "Activate":  # a click where the desktop gives one; GNOME opens the menu and does this on a double click
            self.actions.put(("toggle",))
        call.return_value(None)

    # ---- the menu
    def items(self):
        """[(number, properties, what it does)], as the right-click menu on Windows."""
        out = [(OPEN, {"label": f"Open {NAME}"}, ("open",))]
        if self._open:
            out.append((CLOSE, {"label": "Close window"}, ("close",)))
        panels = [(number, {"label": label, "toggle-type": "checkmark", "toggle-state": int(bool(self._panels[name]["shown"]))}, (name,))
                  for number, label, name in ((MINI, "Mini panel", "mini"), (OVERLAY, "Overlay", "overlay")) if self._panels[name]]
        if panels:
            out += [(LINE2, {"type": "separator"}, None)] + panels
        return out + [(LINE, {"type": "separator"}, None), (QUIT, {"label": f"Quit {NAME}"}, ("quit",))]

    def _menu_changed(self):
        from gi.repository import GLib
        self._revision += 1
        self._signal(MENU, "com.canonical.dbusmenu", "LayoutUpdated", GLib.Variant("(ui)", (self._revision, 0)))

    def _menu_value(self, bus, sender, path, interface, name):
        from gi.repository import GLib
        return {"Version": GLib.Variant("u", 3), "TextDirection": GLib.Variant("s", "ltr"), "Status": GLib.Variant("s", "normal"),
                "IconThemePath": GLib.Variant("as", [])}[name]

    def _menu_call(self, bus, sender, path, interface, method, args, call):
        from gi.repository import GLib

        def variant(v):
            return GLib.Variant("i" if isinstance(v, int) else "s", v)

        def props(found, wanted=()):
            return {k: variant(v) for k, v in found.items() if not wanted or k in wanted}
        args, items = args.unpack(), {n: (p, does) for n, p, does in self.items()}
        items_all = {0: ({"children-display": "submenu"}, None), **items}
        if method == "GetLayout":
            parent, depth, wanted = args
            children = [GLib.Variant("(ia{sv}av)", (n, props(p, wanted), [])) for n, (p, _) in items.items()] if parent == 0 and depth != 0 else []
            call.return_value(GLib.Variant("(u(ia{sv}av))", (self._revision, (parent, props(items_all.get(parent, ({},))[0], wanted), children))))
        elif method == "GetGroupProperties":
            ids, wanted = args
            call.return_value(GLib.Variant("(a(ia{sv}))", ([(n, props(items_all[n][0], wanted)) for n in (ids or items_all) if n in items_all],)))
        elif method == "GetProperty":
            call.return_value(GLib.Variant("(v)", (variant(items_all.get(args[0], ({},))[0].get(args[1], "")),)))
        elif method in ("Event", "EventGroup"):
            for number, event, *_ in [args] if method == "Event" else args[0]:
                does = items.get(number, (None, None))[1]
                if event == "clicked" and does:
                    self.actions.put(does)
            call.return_value(None if method == "Event" else GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            call.return_value(GLib.Variant("(b)", (False,)))
        else:
            call.return_value(GLib.Variant("(aiai)", ([], [])))

    # ---- a click on a notification
    def _note_signal(self, bus, sender, path, interface, name, args):
        args = args.unpack()
        with self._lock:
            if args[0] not in self._notes:
                return  # another program's
            place = self._notes[args[0]]
            if name == "NotificationClosed":
                del self._notes[args[0]]
        if name == "ActivationToken":
            self.actions.put(("token", args[1]))
        elif name == "ActionInvoked":
            self.actions.put(("open", place) if place else ("open",))
