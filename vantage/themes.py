"""The themes: themes.txt read into tokens, CSS variables for the page and plain colours for the Win32 windows.

A theme is data only (one line in themes.txt, TOKENS in order). Everything on screen uses tokens, so a new theme is a
new line and a new feature gets every theme for free. Nothing here (or anywhere) may look at which theme is on.

css_vars(id)  {"--bg": "#09080f", ...}: every token in kebab-case (accentInk -> --accent-ink), the extra shades
              (EXTRAS) and what is worked out from them (--ov-dim, --ov-hot). ui\\app.js sets them on the page.
native(id)    the same look for the overlay, the mini panel, the title bar and the icon (icon.py): (r, g, b) colours, font names, sizes.

`python -m vantage.themes` writes Vantage Purple's variables into the marked block of ui\\app.css, which the page uses
until it is connected (a test checks the block is current).
"""
import ctypes
import functools
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "themes.txt")
FONTS = os.path.join(HERE, "fonts")
FONT_CSS = os.path.join(HERE, "ui", "fonts.css")
APP_CSS = os.path.join(HERE, "ui", "app.css")
DEFAULT = "purple"
TOKENS = tuple("""scheme page bg tex side surface surface2 line line2 text dim mute accent accentInk accentSoft
    accentText c1 c2 ok warn hot navOn navOnInk fontUi fontHead fontNum headWeight headCase headTrack headStyle numWeight
    lblCase lblTrack radius radiusSm barR borderW shadow cardBlur cardTex clip glow grid fillOp lineW ovText ovOutline
    ovLabel ovOutlineW ovGlow""".split())
FONT_TOKENS = ("fontUi", "fontHead", "fontNum")
LENGTHS = ("headTrack", "lblTrack", "radius", "radiusSm", "barR", "borderW")  # "0" needs a unit inside calc()
SHADOWS = ("shadow", "ovGlow")  # used next to other shadows, where "none" isn't allowed
GENERIC = ("system-ui", "sans-serif", "serif", "monospace")
BRACKET = "#D2C08A"
SPLIT = " / "

# Extra shades a token may carry after " / ": token -> ((name, default from the other tokens), ...)
EXTRAS = {
    "surface": (("card", lambda t: t["surface"]),),  # a card's own background (it may be a gradient)
    "line2": (("panelEdge", lambda t: hexed(mix(t["line2"], t["accent"], 0.3, t))),  # the mini panel's edge
              ("frameEdge", lambda t: t["panelEdge"])),  # the window's and the logo's edge
    "accent": (("accentHover", lambda t: hexed(mix(t["accent"], t["accentInk"], 0.1, t))),),
    "accentText": (("titleInk", lambda t: t["accentText"]),),  # the title bar's text
    "c2": (("c3", lambda t: t["c1"]),),  # the third graph colour
    "navOnInk": (("navOnIcon", lambda t: t["navOnInk"]),),
    "fontHead": (("fontBrand", lambda t: t["fontHead"]),),  # the name beside the logo
    "headTrack": (("brandTrack", lambda t: t["headTrack"]),),
    "fontNum": (("fontPlain", lambda t: t["fontNum"]),),  # graph axes, the overlay and the mini panel
    "glow": (("neon", lambda t: "0" if t["glow"] == "none" else "1"),),  # 0-1: accent glow of buttons, lines, dots
    "clip": (("clipped", lambda t: "0" if t["clip"] == "none" else "1"),),  # 1: cards are cut to a shape, and what is outside it too
    "ovOutline": (("ovSee", lambda t: t["ovOutline"]),  # the See-through box (ovOutline itself: the solid Box)
                  ("ovStroke", lambda t: t["ovOutline"])),  # the outline around Numbers only
    "ovLabel": (("ovLabelBare", lambda t: t["ovLabel"]),),  # labels without a box
}


# ---- colours
def rgba(text):
    """(r, g, b, alpha 0-1) of "#rgb", "#rrggbb" or "rgb(a)(...)"."""
    text = text.strip()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", text):
        text = "#" + "".join(c * 2 for c in text[1:])
    if re.fullmatch(r"#[0-9a-fA-F]{6}", text):
        return tuple(int(text[i:i + 2], 16) for i in (1, 3, 5)) + (1.0,)
    m = re.fullmatch(r"rgba?\(([^)]*)\)", text)
    parts = [float(p) for p in m.group(1).split(",")] if m else []
    if len(parts) not in (3, 4):
        raise ValueError(f"not a colour: {text!r}")
    return tuple(round(p) for p in parts[:3]) + (parts[3] if len(parts) == 4 else 1.0,)


def over(text, under):
    """The solid (r, g, b) a colour gives on top of the solid (r, g, b) `under`."""
    r, g, b, a = rgba(text)
    return tuple(round(c * a + u * (1 - a)) for c, u in zip((r, g, b), under))


def blend(a, b, share):
    """(r, g, b): `share` of b in a."""
    return tuple(round(x * (1 - share) + y * share) for x, y in zip(a, b))


def mix(a, b, share, t):
    base = rgba(t["bg"])[:3]
    return blend(over(a, base), over(b, base), share)


def hexed(colour):
    return "#%02x%02x%02x" % tuple(colour[:3])


def contrast(a, b):
    """WCAG contrast of two (r, g, b): 1 to 21."""
    def light(c):
        parts = [v / 255 for v in c]
        parts = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    hi, lo = sorted((light(a), light(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def readable(colour, on, toward, least=4.5):
    """`colour`, moved toward `toward` only as far as it takes to read on `on`."""
    for step in range(0, 21):
        out = blend(colour, toward, step / 20)
        if contrast(out, on) >= least:
            return out
    return toward


# ---- reading themes.txt
def _brackets():
    def bar(at, size):
        return f"linear-gradient({BRACKET},{BRACKET}) {at}/{size} no-repeat"
    return ",".join(bar(at, size) for at in ("0 0", "100% 0", "0 100%", "100% 100%") for size in ("12px 2px", "2px 12px"))


def _family(text):
    """"Exo 2,Inter,~" -> '"Exo 2","Inter",system-ui,sans-serif'"""
    names = [n.strip() for n in text.replace("~", "system-ui,sans-serif").split(",")]
    return ",".join(n if n in GENERIC else f'"{n}"' for n in names if n)


def parse(text):
    """{id: {"name", "tokens": {token: text as written}}} in file order. ValueError for a line that doesn't fit."""
    out = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        tid, name, *values = line.split("|")
        if len(values) != len(TOKENS) or not all(v.strip() for v in values) or not name.strip():
            raise ValueError(f"theme {tid!r}: {len(values)} tokens, {len(TOKENS)} non-empty ones expected")
        if tid in out or not re.fullmatch(r"[a-z][a-z0-9]*", tid):
            raise ValueError(f"theme id {tid!r} is used twice or isn't plain lower case")
        out[tid] = {"name": name, "tokens": dict(zip(TOKENS, values))}
    return out


def _resolve(raw):
    """Every token and extra shade, ready to use (shorthands written out, families quoted)."""
    t, given = {}, {}
    for token, text in raw.items():
        parts = text.split(SPLIT) if token in EXTRAS else [text]
        if token in FONT_TOKENS:
            parts = [_family(p) for p in parts]
        t[token], given[token] = parts[0], parts[1:]
    if t["cardTex"] == "@BRACKETS":
        t["cardTex"] = _brackets()
    for token in LENGTHS:
        t[token] = "0px" if t[token] == "0" else t[token]
    for token, extras in EXTRAS.items():
        for i, (name, default) in enumerate(extras):
            t[name] = given[token][i] if i < len(given[token]) else default(t)
    return t


def _load():
    with open(PATH, encoding="utf-8") as f:
        return parse(f.read())


THEMES = _load()
IDS = tuple(THEMES)
NAMES = tuple((tid, theme["name"]) for tid, theme in THEMES.items())
_resolved = {tid: _resolve(theme["tokens"]) for tid, theme in THEMES.items()}


def tokens(tid):
    """All tokens of a theme (an unknown id: the default theme)."""
    return _resolved.get(tid) or _resolved[DEFAULT]


def _ov_colours(t):
    """(dim, hot) as they read on the overlay's background: themes choose them for the window, which may be light."""
    on, ink = rgba(t["ovOutline"])[:3], rgba(t["ovText"])[:3]
    return (readable(rgba(t["dim"])[:3], on, ink),
            readable(rgba(t["hot"])[:3], on, ink, 3.0))  # less for hot: it must stay plainly red


def css_vars(tid):
    t = tokens(tid)
    out = {}
    for name, value in t.items():
        if name in SHADOWS and value == "none":
            value = "0 0 transparent"
        out["--" + re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), name)] = value
    out["--ov-dim"], out["--ov-hot"] = (hexed(c) for c in _ov_colours(t))
    return out


# ---- the Win32 windows
def _px(text):
    return float(re.match(r"[\d.]+", text).group(0))


def _face(family):
    return re.match(r'"?([^",]+)', family).group(1)


def _glow(text):
    """(colour with its alpha) of a "0 0 12px rgba(...)" glow, or None."""
    m = re.search(r"#[0-9a-fA-F]{3,6}|rgba?\([^)]*\)", text)
    return rgba(m.group(0)) if m else None


def native(tid):
    """Plain values for overlay.py, minipanel.py and winstyle.py. Each get one flat colour where the page may have a
    see-through one (shown as it looks on the window's background)."""
    t = tokens(tid)
    bg = rgba(t["bg"])[:3]
    side, surface, text = over(t["side"], bg), over(t["surface"], bg), over(t["text"], bg)
    box, see = rgba(t["ovOutline"])[:3], rgba(t["ovSee"])[:3]
    stroke = rgba(t["ovStroke"])[:3]
    dim, hot = _ov_colours(t)
    glow = _glow(t["ovGlow"])
    label = rgba(t["ovLabel"])[:3]
    return {
        "light": t["scheme"] == "light", "bg": bg, "frame": over(t["frameEdge"], bg), "title": over(t["titleInk"], bg),
        # the logo, as ui\\index.html draws it: edge, square, the V and its lighter right half
        "icon": {"edge": over(t["frameEdge"], bg), "back": blend(side, surface, 1 / 3), "left": over(t["accent"], bg),
                 "right": over(t["c1"], bg)},
        "face": _face(t["fontPlain"]), "small_radius": _px(t["radiusSm"]) * 0.8, "panel_radius": _px(t["radius"]) * 6 / 7,
        "overlay": {
            "box": {"box": (box, over(t["line2"], box)), "see": (see, blend(surface, text, 0.1155))},  # (fill, edge)
            "colours": {"ink": rgba(t["ovText"])[:3], "dim": dim, "hot": hot},
            "label": {"box": label, "see": label, "bare": rgba(t["ovLabelBare"])[:3]},
            "outline": stroke, "outline_w": float(t["ovOutlineW"]),
            # GDI has no blur: the glow around Numbers only is one dim ring of its colour outside the outline
            "halo": blend(stroke, glow[:3], glow[3] * 0.6) if glow else None,
            # the see-through colour: a hair away from the outline, so smoothed edges melt into it
            "key": stroke[:2] + (stroke[2] + (1 if stroke[2] < 255 else -1),),
        },
        "mini": {"back": side, "edge": over(t["panelEdge"], side),
                 "colours": {"label": over(t["dim"], side), "ink": over(t["text"], side), "dim": over(t["mute"], side),
                             "hot": over(t["hot"], side)}},
    }


# ---- bundled fonts (OFL, in vantage\fonts; the page uses them through ui\fonts.css)
@functools.lru_cache(maxsize=1)
def font_files():
    """{family: [file names]} from ui\\fonts.css."""
    with open(FONT_CSS, encoding="utf-8") as f:
        found = re.findall(r'font-family: "([^"]+)";[^}]*?url\("\.\./fonts/([^"]+)"\)', f.read())
    out = {}
    for family, name in found:
        out.setdefault(family, []).append(name)
    return out


_added = set()


def gdi_face(face, weight):
    """The (face name, weight) to ask Windows for. A bundled font is first made known to this process only (nothing is
    installed); its semibold has a face of its own ("Sora SemiBold"), else Windows fakes a bold."""
    files = font_files().get(face)
    if not files:
        return face, weight
    if face not in _added:
        for name in files:
            ctypes.windll.gdi32.AddFontResourceExW(os.path.join(FONTS, name), 0x10, None)  # FR_PRIVATE
        _added.add(face)
    return (f"{face} SemiBold" if weight == 600 else face), weight


# ---- the fallback block in app.css
START, END = "/* themes.py: Vantage Purple, until the page is connected */", "/* end of themes.py */"


def css_block():
    return "\n".join([START, ":root {"] + [f"  {k}: {v};" for k, v in css_vars(DEFAULT).items()] + ["}", END])


def write_css(path=APP_CSS):
    with open(path, encoding="utf-8", newline="") as f:
        css = f.read()
    new = css_block().replace("\n", "\r\n" if "\r\n" in css else "\n")
    css = css[:css.index(START)] + new + css[css.index(END) + len(END):]
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(css)


if __name__ == "__main__":
    write_css()
    print(f"{len(IDS)} themes; ui\\app.css has Vantage Purple's variables")
