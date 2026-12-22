"""The screens in the sidebar, in order. The page (ui\\index.html) has one <section data-screen=ID> for
each; tests check the two agree. `step` is the build step that fills the screen with real readings."""

SCREENS = (
    ("overview", "Overview", 3),
    ("gaming", "Gaming", 8),
    ("overlay", "Overlay", 9),
    ("hardware", "Hardware", 4),
    ("history", "History", 10),
    ("mini", "Mini panel", 6),
    ("settings", "Settings", 5),
)
SCREEN_IDS = tuple(s[0] for s in SCREENS)
DEFAULT_SCREEN = "overview"


def valid(screen):
    return screen if screen in SCREEN_IDS else DEFAULT_SCREEN
