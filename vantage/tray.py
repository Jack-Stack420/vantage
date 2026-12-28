"""Notification-area (tray) icon, using pywin32. (From an earlier monitor, trimmed for step 1;
the temperature icons came back in step 6.)

It runs on its own thread with its own message loop. The core reads what the user clicked from
`actions`:  ("toggle",) ("open",) ("open", place) ("quit",) ("hotkey", name) ("mini",) ("mini_through",)
("overlay",)
("open", place) comes from a click on a notification: `place` is what notify() was given.
("hotkey", name) comes from a global hotkey (hotkeys.py) registered on the tray's hidden window, so the
hotkeys work only while the tray icon is there, and stop with it.

set_temps() adds two more icons, the CPU and GPU temperatures (trayicons.py); None removes them. A click on
either does what a click on the main icon does. `mini` (set by the core) puts the mini panel in the menu,
`overlay` the in-game overlay (step 9).
"""
import ctypes
import queue
import threading

import win32api
import win32con
import win32gui

from . import NAME, VERSION, hotkeys, icon, themes, trayicons
from .instance import TRAY_CLASS, WM_SHOW_VANTAGE

WM_TRAY = win32con.WM_APP + 1
WM_BALLOON_CLICK = 0x0405  # NIN_BALLOONUSERCLICK
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 0x10
NIIF_INFO, NIIF_WARNING = 1, 2
WM_HOTKEY = 0x0312
WM_SET_HOTKEYS = win32con.WM_APP + 3
HOTKEY_BASE = 0x5600  # ids of our hotkeys: HOTKEY_BASE + position in hotkeys.NAMES
TEMP_IDS = {"cpu": 1, "gpu": 2}  # the main icon is 0


class Tray:
    def __init__(self, class_name=TRAY_CLASS, theme=themes.DEFAULT):
        self.theme = theme  # the main icon's colours
        self.class_name = class_name
        self.actions = queue.Queue()
        self.hwnd = None
        self.alive = False  # False: there is no icon, so the window must never be closed to it
        self.tip = "Running"
        self.window_open = False  # for the menu: "Open" or "Close window"
        self._ready = threading.Event()
        self._double = False
        self._place = None  # where a click on the last notification leads
        self._icon_handle = 0
        self._hk_lock = threading.Lock()
        self._hk_wanted = {}
        self._hk_done = threading.Event()
        self._hk_ids = set()
        self.hotkeys = {}  # name -> "ok" / "off" / "in use" / "later" / "bad" (what set_hotkeys did)
        self.mini = None  # for the menu: None, or {"shown", "through", "hotkey" (text or "")}
        self.overlay = None  # for the menu: None, or {"shown", "hotkey" (text or "")}
        self._lock = threading.Lock()
        self._temps = {}  # part -> (text, hot, tip) shown, or wanted before the icon is up
        self._temp_icons = {}  # part -> HICON
        self._thread = threading.Thread(target=self._run, daemon=True)

    # ---- called from other threads
    def start(self):
        self._thread.start()
        self._ready.wait(5)
        return self.alive

    def stop(self):
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except win32gui.error:
                pass
        self._thread.join(timeout=3)

    def set_hotkeys(self, wanted):
        """Register the hotkeys {name: "Ctrl+Alt+V" or ""} in place of the ones before. Returns {name: status}:
        "ok" registered, "off" none set, "in use" another program has it, "later" its screen comes in a later
        build step, "bad" it can't be read, "no tray" there is no tray icon."""
        if not self.alive or not self.hwnd:
            return {name: "no tray" for name in wanted}
        with self._hk_lock:
            self._hk_wanted = dict(wanted)
            self._hk_done.clear()
            try:
                win32gui.PostMessage(self.hwnd, WM_SET_HOTKEYS, 0, 0)
            except win32gui.error:
                return {name: "no tray" for name in wanted}
            if not self._hk_done.wait(3):
                return {name: "no tray" for name in wanted}
            return dict(self.hotkeys)

    def notify(self, title, text, warning=False, place=None):
        """A Windows notification. A click on it opens the window, at `place` (a screen id) if given."""
        if not self.alive:
            return False
        self._place = place
        data = (self.hwnd, 0, NIF_INFO, WM_TRAY, 0, "", text[:255], 10000, title[:63],
                NIIF_WARNING if warning else NIIF_INFO)
        try:
            win32gui.Shell_NotifyIcon(NIM_MODIFY, data)
            return True
        except win32gui.error:
            return False

    def set_icon(self, theme):
        """The main icon in this theme's colours. The temperature icons keep theirs: they must read on any taskbar."""
        if theme == self.theme:
            return
        self.theme = theme
        if not self.alive:
            return  # _run draws it
        handle = icon.make(win32api.GetSystemMetrics(win32con.SM_CXSMICON), theme)
        if handle:
            old, self._icon_handle = self._icon_handle, handle
            self._icon(NIM_MODIFY)
            icon.destroy(old)

    def set_temps(self, temps):
        """temps: {"cpu": (number shown or None, hot, tip), "gpu": ...}, or None for no temperature icons.
        An icon is only redrawn when its number, colour or hover text changes."""
        with self._lock:
            if temps is None:
                gone = list(self._temps)
                self._temps = {}
                changed = {}
            else:
                gone = [part for part in self._temps if part not in temps]  # e.g. the graphics card has no temperature
                for part in gone:
                    del self._temps[part]
                changed = {}
                for part, (value, hot, tip) in temps.items():
                    if part not in TEMP_IDS:
                        continue
                    shown = (trayicons.text_for(value), bool(hot), f"{NAME} · {tip}"[:127])
                    if self._temps.get(part) != shown:
                        changed[part] = (shown, part not in self._temps)
                        self._temps[part] = shown
        if not self.alive:
            return  # _run adds them once the icon is up
        for part in gone:
            self._temp_remove(part)
        for part, (shown, new) in changed.items():
            self._temp_icon(part, shown, NIM_ADD if new or part not in self._temp_icons else NIM_MODIFY)

    @property
    def temps_shown(self):
        """For tests and the core: part -> (text, hot, tip) of the temperature icons now."""
        with self._lock:
            return {p: v for p, v in self._temps.items() if p in self._temp_icons}

    def _temp_icon(self, part, shown, action):
        text, hot, tip = shown
        try:
            size = win32api.GetSystemMetrics(win32con.SM_CXSMICON)
            handle = trayicons.make_icon(size, text, part, hot)
        except OSError:
            handle = 0
        if not handle:
            return
        data = (self.hwnd, TEMP_IDS[part], NIF_MESSAGE | NIF_ICON | NIF_TIP, WM_TRAY, handle, tip)
        try:
            win32gui.Shell_NotifyIcon(action, data)
        except win32gui.error:
            if action == NIM_MODIFY:  # Explorer lost it: add it again
                try:
                    win32gui.Shell_NotifyIcon(NIM_ADD, data)
                except win32gui.error:
                    pass
        with self._lock:
            old, self._temp_icons[part] = self._temp_icons.get(part), handle
        trayicons.destroy_icon(old)

    def _temp_remove(self, part):
        try:
            win32gui.Shell_NotifyIcon(NIM_DELETE, (self.hwnd, TEMP_IDS[part]))
        except win32gui.error:
            pass
        with self._lock:
            handle = self._temp_icons.pop(part, None)
        trayicons.destroy_icon(handle)

    def _temps_again(self):
        """Add the temperature icons (again): at start, or after Explorer restarted."""
        with self._lock:
            shown = dict(self._temps)
        for part, value in shown.items():
            self._temp_icon(part, value, NIM_ADD)

    # ---- tray thread
    def _run(self):
        try:
            taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")  # Explorer restarted
            wc = win32gui.WNDCLASS()
            wc.hInstance = win32api.GetModuleHandle(None)
            wc.lpszClassName = self.class_name
            wc.lpfnWndProc = {
                WM_TRAY: self._on_tray,
                WM_SHOW_VANTAGE: lambda *a: self.actions.put(("open",)) or 0,
                taskbar_created: lambda *a: (self._icon(NIM_ADD), self._temps_again()) and 0,
                win32con.WM_CLOSE: self._on_close,
                WM_HOTKEY: self._on_hotkey,
                WM_SET_HOTKEYS: self._on_set_hotkeys,
                win32con.WM_DESTROY: lambda *a: win32gui.PostQuitMessage(0) or 0,
            }
            atom = win32gui.RegisterClass(wc)
            self.hwnd = win32gui.CreateWindow(atom, self.class_name, 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None)
            size = win32api.GetSystemMetrics(win32con.SM_CXSMICON)
            self._icon_handle = icon.make(size, self.theme)
            self.alive = self._icon(NIM_ADD)
            if self.alive:
                self._temps_again()
        except Exception:
            self.alive = False
        self._ready.set()
        if self.hwnd:
            win32gui.PumpMessages()
            win32gui.UnregisterClass(self.class_name, win32api.GetModuleHandle(None))

    def _icon(self, action):
        data = (self.hwnd, 0, NIF_MESSAGE | NIF_ICON | NIF_TIP, WM_TRAY, self._icon_handle,
                f"{NAME} {VERSION} · {self.tip}"[:127])
        try:
            win32gui.Shell_NotifyIcon(action, data)
            return True
        except win32gui.error:
            return False

    def _unregister(self):
        for ident in self._hk_ids:
            ctypes.windll.user32.UnregisterHotKey(self.hwnd, ident)
        self._hk_ids = set()

    def _on_set_hotkeys(self, hwnd, msg, wparam, lparam):
        self._unregister()
        done = {}
        for name, text in self._hk_wanted.items():
            if name not in hotkeys.NAMES:
                continue
            try:
                combo = hotkeys.parse(text)
            except ValueError:
                done[name] = "bad"
                continue
            if combo is None:
                done[name] = "off"
            elif name not in hotkeys.ACTIVE:
                done[name] = "later"
            else:
                ident = HOTKEY_BASE + hotkeys.NAMES.index(name)
                mods, vk = combo
                if ctypes.windll.user32.RegisterHotKey(hwnd, ident, mods | hotkeys.MOD_NOREPEAT, vk):
                    self._hk_ids.add(ident)
                    done[name] = "ok"
                else:
                    done[name] = "in use"
        self.hotkeys = done
        self._hk_done.set()
        return 0

    def _on_hotkey(self, hwnd, msg, wparam, lparam):
        index = wparam - HOTKEY_BASE
        if wparam in self._hk_ids and 0 <= index < len(hotkeys.NAMES):
            self.actions.put(("hotkey", hotkeys.NAMES[index]))
        return 0

    def _on_close(self, hwnd, msg, wparam, lparam):
        self._unregister()
        try:
            win32gui.Shell_NotifyIcon(NIM_DELETE, (hwnd, 0))
        except win32gui.error:
            pass
        for part in list(self._temp_icons):
            self._temp_remove(part)
        self.alive = False
        win32gui.DestroyWindow(hwnd)
        return 0

    def _on_tray(self, hwnd, msg, wparam, lparam):
        if lparam == win32con.WM_LBUTTONUP:
            if self._double:  # the second release of a double-click must not toggle back
                self._double = False
            else:
                self.actions.put(("toggle",))
        elif lparam == win32con.WM_LBUTTONDBLCLK:
            self._double = True
        elif lparam == win32con.WM_RBUTTONUP:
            self._menu()
        elif lparam == WM_BALLOON_CLICK:
            self.actions.put(("open", self._place) if self._place else ("open",))
        return 0

    def build_menu(self):
        """The right-click menu and what each of its item ids does."""
        commands = {}

        def add(menu, label, action=None, enabled=True, checked=False):
            item = len(commands) + 100
            commands[item] = action
            flags = win32con.MF_STRING | (0 if enabled else win32con.MF_GRAYED) | (win32con.MF_CHECKED if checked else 0)
            win32gui.AppendMenu(menu, flags, item, label.replace("&", "&&"))
            return item

        menu = win32gui.CreatePopupMenu()
        default = add(menu, f"Open {NAME}", ("open",))
        if self.window_open:
            add(menu, "Close window", ("close",))
        mini = self.mini
        if mini is not None:
            win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            add(menu, "Mini panel" + (f"\t{mini['hotkey']}" if mini.get("hotkey") else ""), ("mini",),
                checked=bool(mini.get("shown")))
            add(menu, "Mini panel click-through", ("mini_through",), enabled=bool(mini.get("shown")),
                checked=bool(mini.get("through")))
        overlay = self.overlay
        if overlay is not None:
            if mini is None:
                win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            add(menu, "Overlay" + (f"\t{overlay['hotkey']}" if overlay.get("hotkey") else ""), ("overlay",),
                checked=bool(overlay.get("shown")))
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        add(menu, f"Quit {NAME}", ("quit",))
        win32gui.SetMenuDefaultItem(menu, default, 0)
        return menu, commands

    def _menu(self):
        menu, commands = self.build_menu()
        try:
            x, y = win32gui.GetCursorPos()
            try:
                win32gui.SetForegroundWindow(self.hwnd)  # so the menu closes when clicking elsewhere
            except win32gui.error:
                pass
            item = win32gui.TrackPopupMenu(menu, win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY
                                           | win32con.TPM_RIGHTBUTTON, x, y, 0, self.hwnd, None)
            win32gui.PostMessage(self.hwnd, win32con.WM_NULL, 0, 0)
            if item and commands.get(item):
                self.actions.put(commands[item])
        finally:
            win32gui.DestroyMenu(menu)
