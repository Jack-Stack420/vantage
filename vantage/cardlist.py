"""What reading the graphics cards has in common on Windows (cards.py) and Linux (linux/gpus.py), which only look for the cards and
ask them in their own way.

CardList is the readers' GPU part, in the place of readers.GpuReader, for any number of cards of any maker. data() is that of the
main card, plus
    "all": [{"id", "latest", "detail", "error"}] every card, the main one first
    "game": the id of the card the running game draws with, or None (no game, only one card, or it can't be told)
What a card doesn't tell is None. detail always has "name", "integrated", "maker" ("NVIDIA", "AMD", "Intel" or "") and "notes" (what
is missing and why); "absent" lists the readings it never gave.
"""
SCAN_SECS = 30.0  # which cards there are is looked up again this often: one may come, go or get a new driver
LOOKS = 5  # samples before a reading a card never gave is called missing
KEYS = ("temp", "power", "limit", "gfx", "mem", "fan", "util", "vram_used", "reasons")
NAMES = {"temp": "temperature", "power": "power", "gfx": "core clock", "mem": "memory clock", "fan": "fan", "util": "load",
         "vram_used": "memory in use"}
NONE_FOUND = "No graphics card found."
GB = 1024 ** 3


class Given:
    """Which readings a card has ever given."""

    def __init__(self):
        self.given, self.looks = set(), 0

    def saw(self, reading, *more):
        self.given |= {k for k, v in reading.items() if k in KEYS and v is not None} | set(more)
        self.looks += 1

    def absent(self):
        """The readings this card never gave, once it has been asked often enough."""
        return [k for k in NAMES if k not in self.given] if self.looks >= LOOKS else []


class CardList:
    """The systems' Cards fill in scan() (sets self.cards), and ask() if a card's step() takes more than the time. A card has
    step(t, ...), fail(text, t), data() and close()."""

    def __init__(self):
        self.cards = {}  # key -> card
        self.game_pid = None  # the running game, set by the readers before each step
        self.latest, self.error = None, None
        self.scan_due = None

    def scan(self):
        raise NotImplementedError

    def shown(self):
        """The cards to show, the main one first."""
        return list(self.cards.values())

    def ask(self, t):
        self.each(t)

    def each(self, t, *more):
        """One reading of every card. One card's trouble doesn't take the others away."""
        for card in self.cards.values():
            try:
                card.step(t, *more)
            except Exception as e:
                card.fail(f"{type(e).__name__}: {e}", t)

    def find_game(self, t, shown):
        pass

    def game(self, shown):
        return None

    def keep(self, new):
        """Take over the cards of a scan; those that are gone are closed. True if anything changed."""
        gone = set(self.cards) - set(new)
        changed = set(new) != set(self.cards)
        for key in gone:
            self.cards[key].close()
        self.cards = new
        return changed

    # ---- the readers thread
    def step(self, t):
        if self.scan_due is None or not 0 <= self.scan_due - t <= SCAN_SECS:
            self.scan()
            self.scan_due = t + SCAN_SECS
        self.ask(t)
        shown = self.shown()
        self.find_game(t, shown)
        main = shown[0].data() if shown else {"latest": None, "error": NONE_FOUND}
        self.latest, self.error = main["latest"], main["error"]

    def _fail(self, text, t):
        self.latest, self.error = None, text
        self.scan_due = None

    def data(self):
        shown = self.shown()
        found = [card.data() for card in shown]
        return {"latest": self.latest, "detail": found[0]["detail"] if found else {}, "error": self.error, "all": found,
                "game": self.game(shown)}

    def close(self):
        for card in self.cards.values():
            card.close()
        self.cards, self.scan_due = {}, None


def shows(cards, wait):
    """Lines for the end of --graphics: what Vantage makes of the cards. cards: a CardList; it is closed."""
    import time

    from .hardware import gpu_cards
    try:
        for i in range(LOOKS + 1):
            cards.step(round(time.time(), 1))
            if i < LOOKS:
                wait(1.0)
        data = cards.data()
    finally:
        cards.close()
    lines = ["", "Vantage shows:"] if data["all"] else ["", NONE_FOUND]
    for card in gpu_cards(data):
        lines.append(f"{card['group']}: {card['title']}{' - ' + card['text'] if card['text'] else ''}")
        lines += [f"  {label}: {text}" for label, text in card["facts"]] + [f"  ({note})" for note in card["notes"]]
    return lines
