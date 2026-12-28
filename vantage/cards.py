"""Every graphics card in the computer, whatever its maker, read only and without admin rights: NVIDIA through its own library
(gpu.py), AMD (amd.py) and Intel (intel.py) through theirs, and for these two and any other maker what Windows itself says
(wingpu.py) for whatever the maker's library doesn't give.

Cards is the readers' GPU part. data() is that of the main card (a separate card before one built into the processor, then the one
with the most memory), plus
    "all": [{"id", "latest", "detail", "error"}] every card, the main one first
    "game": the id of the card the running game draws with, or None (no game, only one card, or it can't be told)
What a card doesn't tell is None, and detail["notes"] says what is missing. Which cards there are is looked up at the start and
again every SCAN_SECS, so a card that comes, goes or gets a new driver is noticed. Nothing here changes a setting.

An NVIDIA card's numbers are exactly what readers.GpuReader gives. A driver library of another maker is only ever asked on a
thread of its own (Patient): one that hangs costs that card's readings, not Vantage.
"""
import queue
import re
import threading
import time

from . import amd, gpu, intel, wingpu

SCAN_SECS = 30.0
PLAY_SECS = 10.0  # how often it is looked up which card the game draws with
FIRST_WAIT, WAIT = 1.5, 0.5  # seconds a sample waits for a maker's library: the first time, later
STUCK_SECS = 10.0  # after this long without an answer it is said to be stuck
LOOKS = 5  # samples before a reading a card never gave is called missing
KEYS = ("temp", "power", "limit", "gfx", "mem", "fan", "util", "vram_used", "reasons")
LIBRARIES = {"AMD": amd.Adl, "Intel": intel.Igcl}
NONE_FOUND = "No graphics card found."
GONE = "The card doesn't answer now. Its driver may be being updated."
NO_DRIVER = "{} own driver isn't installed or doesn't run, so there are no readings."
NAMES = {"temp": "temperature", "power": "power", "gfx": "core clock", "mem": "memory clock", "fan": "fan", "util": "load",
         "vram_used": "memory in use"}
MORE = {"hotspot": ("Hot spot", "°C", 0), "memtemp": ("Memory temperature", "°C", 0), "volt": ("Core voltage", "V", 3),
        "video": ("Video engine load", "%", 0)}
IN_PROCESSOR = re.compile(r"Radeon(?!.*\bPro\b).*\bGraphics$|Radeon(?:\s*\(TM\))?\s+\d{3}M$", re.I)
GB = 1024 ** 3


def looks_integrated(card):
    """Whether a card is part of the processor, as far as Windows, its place and its name tell. Its maker's library knows better."""
    if card.vendor == wingpu.NVIDIA or card.flags & wingpu.HYBRID_SEPARATE:
        return False
    if card.flags & wingpu.HYBRID_BUILTIN:
        return True
    if card.vendor == wingpu.INTEL:
        return card.place == (0, 2, 0)  # where Intel's built-in graphics always are
    return card.vendor == wingpu.AMD and bool(IN_PROCESSOR.search(card.name))


class Late(Exception):
    """No answer yet; args[0]: seconds waited so far."""


class Patient:
    """Calls make() once and then its result's read() per ask(), on a thread of its own. ask() raises Late instead of waiting
    longer than told; the answer is then given to a later ask(). An error in make() is raised by every ask()."""

    def __init__(self, make, clock=time.monotonic):
        self.make, self.clock = make, clock
        self.asked, self.answers = queue.Queue(), queue.Queue()
        self.since = None  # when the question still open was asked
        self.made = None
        self.failed = None
        threading.Thread(target=self._run, daemon=True, name="graphics driver").start()

    def _run(self):
        try:
            made = self.make()
        except Exception as e:  # whatever the driver does, Vantage goes on
            self.failed = e if isinstance(e, amd.DriverError) else amd.DriverError(f"{type(e).__name__}: {e}")
            made = None
        self.made = made
        while self.asked.get():
            try:
                self.answers.put(made.read() if made else {})
            except Exception:
                self.answers.put({})
        if made:
            made.close()

    def ask(self, wait):
        if self.since is None:
            self.since = self.clock()
            self.asked.put(True)
        try:
            answer = self.answers.get(timeout=wait)
        except queue.Empty:
            raise Late(self.clock() - self.since) from None
        self.since = None
        if self.failed:
            raise self.failed
        return answer

    def close(self):
        self.asked.put(False)  # a stuck one ends with Vantage


class NvidiaCard:
    """readers.GpuReader does the reading. bus: its PCI address if there are several NVIDIA cards, else the first is read."""
    integrated = False

    def __init__(self, found, bus=None, open_device=gpu.Nvml):
        from .readers import GpuReader
        self.found, self.bus, self.index = found, bus, None

        def opened():
            device = open_device(bus=bus) if bus else open_device()
            self.index = device.index() if hasattr(device, "index") else None
            return device
        self.reader = GpuReader(opened)

    @property
    def usable(self):
        return self.found.usable

    def step(self, t, memory):
        self.reader.step(t)

    def fail(self, text, t):
        self.reader._fail(text, t)

    def data(self):
        out = self.reader.data()
        detail = out["detail"] or {"name": self.found.name if self.usable and self.found.name else "NVIDIA graphics card"}
        return {"id": self.found.id, "latest": out["latest"], "error": out["error"],
                "detail": dict(detail, integrated=False, maker="NVIDIA", notes=[], index=self.index)}

    def close(self):
        self.reader.close()


class SilentCard:
    """A card only Microsoft's stand-in driver runs: it is there, but nothing can be read."""
    usable = integrated = False

    def __init__(self, found):
        self.found = found

    def step(self, t, memory):
        pass

    def fail(self, text, t):
        pass

    def data(self):
        maker = self.found.maker
        return {"id": self.found.id, "latest": None, "error": NO_DRIVER.format(f"{maker}'s" if maker else "Its"),
                "detail": {"name": f"{maker} graphics" if maker else "Graphics card", "integrated": self.found.place == (0, 2, 0),
                           "maker": maker, "notes": []}}

    def close(self):
        pass


class Card:
    """An AMD, Intel or other card."""
    usable = True

    def __init__(self, found, library=None, windows=wingpu.Readings, clock=time.monotonic):
        """library: called with the card's place, gives its maker's library (amd.Adl, intel.Igcl), or None."""
        self.found, self.integrated = found, looks_integrated(found)
        self.windows = windows(found.place)
        self.patient = Patient(lambda: library(found.place), clock) if library else None
        self.first, self.known, self.problem = True, False, None
        self.latest, self.error, self.detail = None, None, {}
        self.given, self.looks = set(), 0

    def _library(self):
        """What the maker's library says now, {} if nothing; self.problem says why."""
        if self.patient is None:
            return {}
        wait, self.first = FIRST_WAIT if self.first else WAIT, False
        if self.patient.since is not None:
            wait = 0.02  # already late: only look whether the answer has come
        try:
            out = self.patient.ask(wait)
        except Late as e:
            self.problem = f"{self.found.maker}'s driver library isn't answering." if e.args[0] >= STUCK_SECS else None
            return {}
        except amd.DriverError as e:
            self.problem = str(e)
            self.patient.close()
            self.patient = None
            return {}
        self.problem = None
        if not self.known:
            self.known = True
            if self.patient.made.integrated is not None:
                self.integrated = self.patient.made.integrated
        return out

    def step(self, t, memory):
        """memory: wingpu.Memory.read()"""
        if self.windows.card is None:
            self.latest, self.error = None, GONE
            return
        own, given = self.windows.read(), self._library()
        for key, most in (("gfx", "max_gfx"), ("mem", "max_mem")):  # one source for a pair of numbers: they may not count alike
            if key in given:
                own.pop(most, None)
        if "fan" in given or "rpm" in given:
            own.pop("fan", None), own.pop("rpm", None)
        busy = self.windows.load()
        now = {"util": busy, **own, **given}
        if self.integrated and not now.get("fan") and not now.get("rpm"):  # it has none of its own
            now.pop("fan", None), now.pop("rpm", None)
        card = self.found
        has_memory = bool(card.memory) and not (self.integrated and card.vendor == wingpu.INTEL)
        used, shared = (part.get(card.counter) for part in memory)
        out = dict.fromkeys(KEYS)
        out.update({k: now.get(k) for k in ("temp", "power", "gfx", "mem", "fan", "util")})
        out["vram_used"] = used if has_memory else None
        more = [(key, name, now[key], unit, digits) for key, (name, unit, digits) in MORE.items()
                if now.get(key) is not None and (key != "hotspot" or now[key] != now.get("temp"))]
        if self.integrated and shared is not None:
            more.append(("shared", "Shared RAM used", shared / GB, "GB", 2))
        if not more and all(v is None for v in out.values()):
            self.latest, self.error = None, GONE if self.given else self.problem or "Its driver gives no readings."
            self.detail = self._details(now, has_memory)
            return
        self.given |= {k for k, v in out.items() if v is not None}
        if now.get("rpm") is not None:
            self.given.add("fan")
        self.looks += 1
        self.latest = dict(out, more=more, reason_names=[], hardware_slowdown=None)
        self.error, self.detail = None, self._details(now, has_memory)

    def _details(self, now, has_memory):
        card, made = self.found, self.patient.made if self.patient and self.known else None
        rpms = now.get("rpms") or ([now["rpm"]] if now.get("rpm") is not None else [])
        fans = [[now.get("fan") if i == 0 else None, rpm] for i, rpm in enumerate(rpms)] or (
            [[now["fan"], None]] if now.get("fan") is not None else [])
        return {"name": card.name or f"{card.maker} graphics".strip().capitalize(), "vram": card.memory if has_memory else None,
                "driver": made.version if made else None, "max_gfx": now.get("max_gfx"), "max_mem": now.get("max_mem"),
                "default_limit": None, "min_limit": None, "max_limit": None, "slow_temp": self.windows.slow_temp, "pcie_max": None,
                "fans": len(fans), "link": None, "fan_speeds": fans, "integrated": self.integrated, "maker": card.maker,
                "shared": card.shared or None, "notes": self._notes(has_memory), "absent": self._absent()}

    def _absent(self):
        """The readings this card never gave, once it has been asked often enough."""
        return [k for k in NAMES if k not in self.given] if self.looks >= LOOKS else []

    def _notes(self, has_memory):
        out, absent = [self.problem] if self.problem else [], self._absent()
        if self.integrated and not has_memory:
            out.append("It has no memory of its own: it uses the computer's RAM.")
        if self.integrated and "fan" in absent:
            out.append("No fan of its own: the computer's fan cools it.")
        missing = [NAMES[k] for k in absent if not (self.integrated and (k == "fan" or k == "vram_used" and not has_memory))]
        if missing:
            out.append(f"Not given by its driver or by Windows: {', '.join(missing)}.")
        return out

    def fail(self, text, t):
        self.latest, self.error = None, text

    def data(self):
        return {"id": self.found.id, "latest": self.latest, "detail": dict(self.detail) or {
            "name": self.found.name, "integrated": self.integrated, "maker": self.found.maker, "notes": []}, "error": self.error}

    def close(self):
        if self.patient:
            self.patient.close()
            self.patient = None
        self.windows.close()


def find(cards=wingpu.cards, listed=wingpu.listed):
    """[wingpu.Found] of every graphics card, also one without its own driver. None: this Windows doesn't say."""
    found = cards()
    if found is None:
        return None
    vendors = {c.vendor for c in found}
    for i, (vendor, name) in enumerate(listed()):  # there, but Windows doesn't run it with a driver of its own
        if vendor in wingpu.MAKERS and vendor not in vendors and name.startswith("Microsoft"):
            found.append(wingpu.Found((0, 0, i), vendor, name, flags=0))
    return [c for c in found if c.usable or c.vendor in wingpu.MAKERS]


class Cards:
    """In the place of readers.GpuReader, for any number of cards of any maker."""

    def __init__(self, find=find, open_nvidia=gpu.Nvml, libraries=None, windows=wingpu.Readings, memory=None, playing=None):
        self.find, self.open_nvidia, self.windows = find, open_nvidia, windows
        self.libraries = LIBRARIES if libraries is None else libraries
        self.memory, self.playing = memory or wingpu.Memory(), playing or wingpu.Playing()
        self.cards = {}  # key -> card
        self.game_pid = None  # the running game, set by the readers before each step
        self.latest, self.error = None, None
        self._scan_due = self._play_due = None
        self._played, self._game = None, None  # (the pid looked up, the counter name of its card)

    # ---- which cards there are
    def _scan(self):
        found = self.find()
        if found is None or not any(c.vendor == wingpu.NVIDIA for c in found):
            # Windows names no NVIDIA card: its library is still asked, as it always was
            found = list(found or []) + [wingpu.Found((0, 0, 0), wingpu.NVIDIA, "", flags=0)]
            hidden = True
        else:
            hidden = False
        several = sum(c.vendor == wingpu.NVIDIA for c in found) > 1
        new = {}
        for c in found:
            nvidia = c.vendor == wingpu.NVIDIA
            # another card gets a new LUID with every driver update; NVIDIA's reader finds its card again by itself
            key = (c.vendor, c.place, several, hidden) if nvidia else (c.vendor, c.place, c.luid, c.usable)
            if key in self.cards:
                new[key] = self.cards[key]
            elif nvidia:
                new[key] = NvidiaCard(c, "0000" + c.id if several and c.usable else None, self.open_nvidia)
                new[key].hidden = hidden
            elif not c.usable:
                new[key] = SilentCard(c)
            else:
                new[key] = Card(c, self.libraries.get(c.maker), self.windows)
        changed = set(new) != set(self.cards)
        for key in set(self.cards) - set(new):
            self.cards[key].close()
        self.cards = new
        if changed and any(isinstance(c, Card) for c in new.values()):
            try:
                self.memory.rebuild()
            except Exception:
                self.memory.close()

    def _shown(self):
        """The cards to show, the main one first. An NVIDIA card Windows doesn't name counts only while its driver answers."""
        cards = [c for c in self.cards.values() if not getattr(c, "hidden", False) or c.reader.latest]
        return sorted(cards, key=lambda c: (not c.usable and not c.data()["latest"], c.integrated, -c.found.memory, c.found.place))

    def _find_game(self, t, shown):
        """The card the running game draws with. Only looked up with more than one card: with one it is that one."""
        if self.game_pid is None or len(shown) < 2:
            self._game = self._played = None
            self.playing.close()
            return
        if self._played != self.game_pid:
            self._played, self._game, self._play_due = self.game_pid, None, t
        if t < self._play_due <= t + PLAY_SECS:
            return
        second = self.playing.pid == self.game_pid
        found = self.playing.card(self.game_pid)  # the first look only starts the count
        self._game = found or self._game
        self._play_due = t + (1.0 if not second else PLAY_SECS if found else 3.0)
        if second:
            self.playing.close()  # looked for anew next time: a game starts more parts of a card as it goes

    # ---- the readers thread
    def step(self, t):
        if self._scan_due is None or not 0 <= self._scan_due - t <= SCAN_SECS:
            self._scan()
            self._scan_due = t + SCAN_SECS
        memory = self.memory.read() if any(isinstance(c, Card) for c in self.cards.values()) else ({}, {})
        for card in self.cards.values():
            try:
                card.step(t, memory)
            except Exception as e:  # one card's trouble doesn't take the others away
                card.fail(f"{type(e).__name__}: {e}", t)
        shown = self._shown()
        self._find_game(t, shown)
        main = shown[0].data() if shown else {"latest": None, "error": NONE_FOUND}
        self.latest, self.error = main["latest"], main["error"]

    def _fail(self, text, t):
        self.latest, self.error = None, text
        self._scan_due = None

    def data(self):
        shown = self._shown()
        found = [card.data() for card in shown]
        game = next((c.found.id for c in shown if self._game and c.found.counter == self._game), None)
        return {"latest": self.latest, "detail": found[0]["detail"] if found else {}, "error": self.error, "all": found, "game": game}

    def close(self):
        for card in self.cards.values():
            card.close()
        self.cards, self._scan_due = {}, None
        self.memory.close()
        self.playing.close()


def report(cards=None, wait=time.sleep):
    """Lines for --graphics: everything the drivers and Windows say about the graphics cards here, to send with a report about
    wrong readings. No serial numbers and no names of programs."""
    from .hardware import gpu_cards
    lines = []
    for c in find() or []:
        lines += [f"{c.name or '?'} (maker {c.vendor:04x}, place {c.id}, kind {c.flags:#x}): {c.memory / GB:.2f} GB of its own, "
                  f"{c.shared / GB:.2f} GB shared"]
        if c.maker not in LIBRARIES or not c.usable:
            continue
        own = wingpu.Readings(c.place)
        lines.append(f"  Windows: {own.read()}, slows down at {own.slow_temp}, top fan speed {own.top_rpm}")
        own.close()

        def look(card=c):
            library = LIBRARIES[card.maker](card.place)
            seen = {"built in": library.integrated, "driver": library.version}
            if hasattr(library, "sensors"):
                seen["sensors"] = library.sensors()
            library.close()
            return type("Seen", (), {"read": lambda self: seen, "close": lambda self: None})()
        patient = Patient(look)
        try:
            lines.append(f"  {c.maker}'s library: {patient.ask(5.0)}")
        except (Late, amd.DriverError) as e:
            lines.append(f"  {c.maker}'s library: {'no answer' if isinstance(e, Late) else e}")
        patient.close()
    cards = cards or Cards()
    try:
        for i in range(LOOKS + 1):
            cards.step(round(time.time(), 1))
            if i < LOOKS:
                wait(1.0)
        data = cards.data()
    finally:
        cards.close()
    lines += ["", "Vantage shows:"] if data["all"] else ["", NONE_FOUND]
    for card in gpu_cards(data):
        lines.append(f"{card['group']}: {card['title']}{' - ' + card['text'] if card['text'] else ''}")
        lines += [f"  {label}: {text}" for label, text in card["facts"]] + [f"  ({note})" for note in card["notes"]]
    return lines
