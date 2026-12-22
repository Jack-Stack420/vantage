"""Vantage's icon (a V on a rounded square, the window's logo) in a theme's colours (themes.native(id)["icon"]), drawn here
so nothing needs installing. (The drawing code comes from an earlier monitor; the shapes are new.)

make(size, id)  a Windows icon handle: the window's and the tray's icon
file(id)        the .ico for shortcuts, drawn when it isn't there yet. Vantage Purple's is assets\\vantage.ico, in git;
                redraw it with  python -m vantage.icon. The others are kept in data\\icons, with their colours in the
                name: Explorer remembers icons by their path, so a file that changed would go on showing its old picture.
"""
import ctypes
import functools
import os
import struct
import zlib

from . import ASSETS, DATA, themes

FOLDER = os.path.join(DATA, "icons")
ICON = os.path.join(ASSETS, "vantage.ico")
SIZES = (16, 20, 24, 32, 40, 48, 64, 256)
SAMPLES = 4  # per pixel and axis, for smooth edges
# Painted in order on a 64x64 grid: (kind, geometry, which of the theme's icon colours)
SHAPES = (("rect", (0, 0, 64, 64, 14), "edge"),
          ("rect", (2, 2, 60, 60, 12), "back"),
          ("poly", [(13, 15), (24, 15), (32, 39), (40, 15), (51, 15), (37, 51), (27, 51)], "left"),
          ("poly", [(40, 15), (51, 15), (37, 51), (32, 39)], "right"))
PARTS = tuple(part for _, _, part in SHAPES)


def colours(theme=themes.DEFAULT):
    """The (r, g, b) of each of PARTS."""
    look = themes.native(theme)["icon"]
    return tuple(look[part] for part in PARTS)


def _inside(kind, g, x, y):
    if kind == "poly":  # a ray to the right crosses the edge an odd number of times
        inside = False
        for (ax, ay), (bx, by) in zip(g, g[1:] + g[:1]):
            if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
                inside = not inside
        return inside
    left, top, w, h, r = g
    if not (left <= x <= left + w and top <= y <= top + h):
        return False
    dx = max(left + r - x, 0, x - (left + w - r))
    dy = max(top + r - y, 0, y - (top + h - r))
    return dx * dx + dy * dy <= r * r


def _on_top(x, y):
    """The topmost shape at (x, y), as its place in SHAPES, or None."""
    for i in range(len(SHAPES) - 1, -1, -1):
        kind, geom, _ = SHAPES[i]
        if _inside(kind, geom, x, y):
            return i
    return None


@functools.lru_cache(maxsize=None)
def _cover(size):
    """Rows (top first) of how many of a pixel's samples each shape has: the slow part, the same in every theme."""
    step = 64 / size / SAMPLES
    corners = (0, SAMPLES - 1)
    rows = []
    for py in range(size):
        ys = [(py * SAMPLES + s + 0.5) * step for s in range(SAMPLES)]
        row = []
        for px in range(size):
            xs = [(px * SAMPLES + s + 0.5) * step for s in range(SAMPLES)]
            hits = [0] * len(SHAPES)
            if size >= 256:  # most pixels lie within one shape: their corners tell
                seen = {_on_top(xs[i], ys[j]) for i in corners for j in corners}
                if len(seen) == 1:
                    top = seen.pop()
                    if top is not None:
                        hits[top] = SAMPLES ** 2
                    row.append(tuple(hits))
                    continue
            for y in ys:
                for x in xs:
                    top = _on_top(x, y)
                    if top is not None:
                        hits[top] += 1
            row.append(tuple(hits))
        rows.append(row)
    return rows


def _pixels(size, theme=themes.DEFAULT):
    """Rows (top first) of (r, g, b, a)."""
    inks, known = colours(theme), {}

    def colour(hits):
        hit = sum(hits)
        if not hit:
            return 0, 0, 0, 0
        return tuple(sum(n * ink[c] for n, ink in zip(hits, inks)) // hit for c in range(3)) + (255 * hit // SAMPLES ** 2,)
    return [[known[h] if h in known else known.setdefault(h, colour(h)) for h in row] for row in _cover(size)]


def _png(rows):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    size = len(rows)
    raw = b"".join(b"\x00" + bytes(v for px in row for v in px) for row in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _dib(rows):
    """The classic bitmap form of an icon image; older loaders want it for small sizes."""
    size = len(rows)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    colour = b"".join(bytes(v for r, g, b, a in row for v in (b, g, r, a)) for row in reversed(rows))
    mask = bytes((size + 31) // 32 * 4 * size)  # unused: the alpha channel does the work
    return header + colour + mask


def write(path=ICON, theme=themes.DEFAULT):
    images = [(s, _png(_pixels(s, theme)) if s >= 256 else _dib(_pixels(s, theme))) for s in SIZES]
    offset = 6 + 16 * len(images)
    directory, data = [struct.pack("<HHH", 0, 1, len(images))], []
    for size, blob in images:
        directory.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(blob), offset))
        data.append(blob)
        offset += len(blob)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part = f"{path}.{os.getpid()}.tmp"  # never half a file under the real name
    with open(part, "wb") as f:
        f.write(b"".join(directory + data))
    os.replace(part, path)


def path_for(theme, folder=FOLDER):
    """Where the theme's .ico is or will be."""
    inks = colours(theme)
    if inks == colours():
        return ICON
    return os.path.join(folder, f"vantage-{theme}-{zlib.crc32(repr((SHAPES, inks)).encode()):08x}.ico")


def existing(theme, folder=FOLDER):
    """The theme's .ico if it has been drawn, else Vantage's own."""
    path = path_for(theme, folder)
    return path if os.path.isfile(path) else ICON


def file(theme, folder=FOLDER):
    """The theme's .ico, drawn first if it isn't there (under a second)."""
    path = path_for(theme, folder)
    if not os.path.isfile(path):
        write(path, theme)
    return path


def handle(rows):
    """A Windows icon handle (HICON) of square pixel rows; free it with destroy(). 0 if Windows refused."""
    data, size = _dib(rows), len(rows)
    user32 = ctypes.windll.user32
    user32.CreateIconFromResourceEx.restype = ctypes.c_void_p
    user32.CreateIconFromResourceEx.argtypes = [ctypes.c_char_p, ctypes.c_uint, ctypes.c_int, ctypes.c_uint,
                                                ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    return user32.CreateIconFromResourceEx(data, len(data), True, 0x00030000, size, size, 0) or 0


def make(size, theme=themes.DEFAULT):
    """The theme's icon as a Windows icon handle; free it with destroy(). 0 if Windows refused."""
    return handle(_pixels(size, theme))


def destroy(icon_handle):
    if icon_handle:
        ctypes.windll.user32.DestroyIcon(ctypes.c_void_p(icon_handle))


if __name__ == "__main__":
    write()
    print(ICON)
