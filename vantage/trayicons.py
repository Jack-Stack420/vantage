"""The two temperature icons in the notification area: a number drawn on a small rounded square.
(From an earlier monitor; Vantage's colours, rounded corners and three-digit numbers for °F.)

Drawn here pixel by pixel (no fonts, nothing to install): digits from a 3x5 grid, scaled to the
icon size Windows asks for. White numbers on the Mini panel screen's squares: CPU purple, GPU pink; at or
above the part's alert limit the square turns red. "--" in grey on dark when there is no reading.
"""
from . import icon

DIGITS = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "001", "001", "001"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
    "-": ("000", "000", "111", "000", "000"),
}
BACKS = {"cpu": (0x5b, 0x2b, 0xd6), "gpu": (0xc2, 0x38, 0x9b)}  # the Mini panel screen's .trayicon colours
INK = (0xff, 0xff, 0xff)
HOT_BACK = (0xff, 0x4d, 0x6d)  # --hot
NONE_BACK = (0x24, 0x1f, 0x35)  # --line
NONE_INK = (0x90, 0x89, 0xa8)  # --muted


def text_for(value):
    """The whole number shown (in the unit already chosen): two digits, three from 100 (°F), at most 999,
    or "--" with no reading. The hover text has the real number."""
    if value is None:
        return "--"
    n = min(999, max(0, round(value)))
    return f"{n:02d}"


def _round_corner(x, y, size, r):
    """True if (x, y) is outside the rounded square's corner."""
    cx = r if x < r else size - 1 - r if x > size - 1 - r else None
    cy = r if y < r else size - 1 - r if y > size - 1 - r else None
    if cx is None or cy is None:
        return False
    return (x - cx) ** 2 + (y - cy) ** 2 > r * r + r * 0.6


def pixels(size, text, part, hot=False):
    """Rows (top first) of (r, g, b, a) for one icon."""
    empty = text.strip("-") == ""
    ink = NONE_INK if empty and not hot else INK
    back = HOT_BACK if hot else NONE_BACK if empty else BACKS[part]
    n = len(text)
    cells = 4 * n - 1  # n 3-wide digits with a gap of one between
    scale = max(1, size // cells)
    width, height = cells * scale, 5 * scale
    left, top = (size - width) // 2, (size - height) // 2
    radius = max(1, round(size / 8))  # small corners: the digits fill the square at 16 px
    rows = [[(0, 0, 0, 0) if _round_corner(x, y, size, radius) else back + (255,) for x in range(size)]
            for y in range(size)]
    for i, ch in enumerate(text):
        glyph = DIGITS.get(ch, DIGITS["-"])
        x0 = left + i * 4 * scale
        for gy, line in enumerate(glyph):
            for gx, on in enumerate(line):
                if on != "1":
                    continue
                for y in range(top + gy * scale, top + (gy + 1) * scale):
                    for x in range(x0 + gx * scale, x0 + (gx + 1) * scale):
                        if 0 <= x < size and 0 <= y < size:
                            rows[y][x] = ink + (255,)
    return rows


def make_icon(size, text, part, hot=False):
    """A Windows icon handle (HICON); free it with DestroyIcon. 0 if Windows refused."""
    return icon.handle(pixels(size, text, part, hot))


def destroy_icon(handle):
    icon.destroy(handle)
