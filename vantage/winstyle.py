"""Window styling Windows does for us: taskbar identity, the title bar in the theme's colours, the theme's icon."""
import ctypes
import sys
import threading
from ctypes import wintypes

from . import icon, themes

APP_ID = "Vantage"  # the taskbar groups windows and shortcuts by this
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_BORDER_COLOR = 34  # Windows 11
DWMWA_CAPTION_COLOR = 35  # Windows 11
DWMWA_TEXT_COLOR = 36  # Windows 11
DWMWA_COLOR_DEFAULT = 0xFFFFFFFF
WM_SETICON, ICON_SMALL, ICON_BIG = 0x0080, 0, 1
SM_CXICON, SM_CXSMICON = 11, 49


def _colorref(rgb):
    r, g, b = rgb
    return r | (g << 8) | (b << 16)


def set_app_id():
    """Without this the taskbar files Vantage under Python, with Python's icon. Call before any window."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (OSError, AttributeError):
            pass


def title_ink(look):
    """The title's colour for Windows. Plain white on dark (black on light) is Windows' own: leaving it to Windows keeps
    its dimming of a window that isn't in front."""
    own = (0, 0, 0) if look["light"] else (255, 255, 255)
    return DWMWA_COLOR_DEFAULT if look["title"] == own else _colorref(look["title"])


def style(hwnd, theme=themes.DEFAULT):
    """Title bar in the page's background colour with the theme's text, its edge colour and its icon (title bar and
    taskbar). Windows draws the minimize / maximize / close signs itself, white or black: they follow the theme's
    scheme (dark or light). Older Windows ignores what it can't do."""
    if not hwnd or sys.platform != "win32":
        return
    look = themes.native(theme)
    for attr, value in ((DWMWA_USE_IMMERSIVE_DARK_MODE, int(not look["light"])),
                        (DWMWA_CAPTION_COLOR, _colorref(look["bg"])), (DWMWA_TEXT_COLOR, title_ink(look)),
                        (DWMWA_BORDER_COLOR, _colorref(look["frame"]))):
        v = ctypes.c_uint(value)
        try:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attr, ctypes.byref(v),
                                                       ctypes.sizeof(v))
        except (OSError, AttributeError):
            pass
    set_icon(hwnd, theme)


_icons = {}  # (hwnd, which) -> HICON in use
_icon_lock = threading.Lock()


def set_icon(hwnd, theme):
    """The window's two icons (title bar and Alt+Tab / taskbar), drawn for its screen's scaling."""
    user32 = ctypes.windll.user32
    user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT,
                                           wintypes.UINT, ctypes.c_void_p]
    try:
        dpi = user32.GetDpiForWindow(wintypes.HWND(hwnd)) or 96
        with _icon_lock:
            for which, metric in ((ICON_SMALL, SM_CXSMICON), (ICON_BIG, SM_CXICON)):
                handle = icon.make(user32.GetSystemMetricsForDpi(metric, dpi), theme)
                if not handle:
                    continue
                if user32.SendMessageTimeoutW(hwnd, WM_SETICON, which, handle, 2, 2000, None):  # SMTO_ABORTIFHUNG
                    old, _icons[hwnd, which] = _icons.get((hwnd, which)), handle
                    icon.destroy(old)
    except (OSError, AttributeError):
        pass
