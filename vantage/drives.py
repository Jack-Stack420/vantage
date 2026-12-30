"""The drives in one order with one name each, the same on every screen, in the sensor table and in alerts:

    Main drive (C:) · SSD          the drive the running Windows is on
    Second drive (D:) · SSD        then the other drives inside the computer: NVMe, SATA SSD, hard drive, type not known
    Third drive (E:) · USB drive   USB and other external drives last

Within a kind they go by drive letter. Nothing depends on Windows' disk numbers, which say nothing about which drive matters and
can change at any start.

The same on Linux, with other facts (linux/disks.py). There a drive has no letters: "letters" are the folders it is used at, which aren't
part of its name ("Main drive · SSD"), and within a kind the drives go by their own number, so mounting one doesn't move it.

- arrange(): the list, from what the readers know. Plain logic: nothing is asked here.
- space(): how full a drive is, in words, for every place that shows it. Only its volumes with a letter can be asked.
- Register: which drive is which. Each gets a number of its own ("key") that stays with it: its history ("disk.<key>.temp"), its
  min / max and its alerts. A drive is known by a salted hash of its model, size and serial number (data\\drives.json), so none of
  these are written anywhere.
- Names.apply(snapshot, facts): puts the list into a snapshot as snapshot["drives"]; listed(snapshot) gives it to everyone else.

Facts come from winperf.WindowsSource.facts() and linux/perf.LinuxSource.facts(): {disk number: {"model", "size", "ssd" (None: not known), "nvme", "bus" (its name),
"external", "main", "ident", Linux also "maker" (PCI number) and "part_of" (the folder of a volume that spans several drives and is
counted on another one)}}, each of them missing or None where the drive doesn't tell. The ident goes no further than the hash.
"""
import hashlib
import json
import os
import secrets
import time

from . import DATA, LINUX, names

PATH = os.path.join(DATA, "drives.json")
FIRST_NEW = 100  # keys of drives that come later: never one of Windows' disk numbers, which older history used
PLACES = ("Main", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth", "Ninth", "Tenth")


def _join(*parts):
    return " · ".join(p for p in parts if p)


def _place(i, main):
    """"Main drive", "Second drive", ... "Drive 11". Without a known main drive the first is only the "First drive"."""
    if i >= len(PLACES):
        return f"Drive {i + 1}"
    return f"{PLACES[i] if i or main else 'First'} drive"


def _type(ssd, fact):
    kind = {True: "SSD", False: "hard drive"}.get(ssd)
    if fact.get("external"):
        return f"{'USB' if fact.get('bus') == 'USB' else 'External'} {kind or 'drive'}"
    return {"hard drive": "Hard drive"}.get(kind, kind or "")


def arrange(disks, infos=None, facts=None, keys=None, kinds=None):
    """The drives, main one first: [{"n" (Windows' disk number, as in the readings), "key", "main", "letters", "what", "type", "head",
    "detail", "size" (bytes or None), "name", "raw", "bus", "part_of"}]. disks: Windows' readings, infos: the sensor reader's, both by disk number as text. keys: {n:
    key}. kinds: {key: (ssd, nvme)} the sensor reader told before, for drives that don't tell Windows; it is added to."""
    infos, facts, keys, kinds = infos or {}, facts or {}, keys or {}, {} if kinds is None else kinds
    found = []
    for n in {**disks, **infos}:
        fact, info, key = facts.get(n) or {}, infos.get(n) or {}, str(keys.get(n, n))
        ssd, nvme, health = fact.get("ssd"), bool(fact.get("nvme")), info.get("health")
        if not fact.get("external"):  # a USB case answers for itself, not for the drive in it
            if health:
                kinds[key] = (bool(health.get("ssd") or health.get("nvme")), bool(health.get("nvme")))
            told = kinds.get(key, (None, False))
            ssd, nvme = told[0] if ssd is None else ssd, nvme or told[1]  # behind a RAID driver only the sensor reader sees NVMe
        letters = sorted((disks.get(n) or {}).get("letters") or [])
        shown = [x for x in letters if not x.startswith("/")]  # a folder (Linux) is no name for a drive
        main = bool(fact.get("main"))
        speed = 0 if nvme else {True: 1, False: 2}.get(ssd, 3)
        external = bool(fact.get("external"))
        order = (not main, n not in disks, external, 0 if external else speed, shown[0] if shown else "~",
                 (0, int(key), "") if key.isdigit() else (1, 0, key))
        found.append((order, n, key, main, letters, shown, ssd, fact, info))
    found.sort(key=lambda f: f[0])
    out = []
    for i, (_, n, key, main, letters, shown, ssd, fact, info) in enumerate(found):
        raw = " ".join(str(fact.get("model") or info.get("name") or "").split())[:80]
        product = " ".join(names.drive(raw, fact.get("maker"))).strip()
        what = _place(i, main) + (f" ({' '.join(shown)})" if shown else "")
        kind = _type(ssd, fact)
        out.append({"n": n, "key": key, "main": main, "letters": letters, "what": what, "type": kind, "head": _join(what, kind),
                    "detail": _join(product, names.size(fact.get("size"))), "size": fact.get("size"), "name": _join(what, kind, product), "raw": raw,
                    "bus": fact.get("bus") or "", "part_of": fact.get("part_of")})
    return out


def _amount(count):
    """(number, unit) as people read it, never rounded down to 0 when there is something: ("20", "MB"), ("1.5", "GB"), ("1,100", "GB")."""
    for size, unit in ((1e9, "GB"), (1e6, "MB"), (1e3, "KB")):
        if count >= size * (0.9995 if unit != "KB" else 0):  # 999.9 MB is 1 GB
            value = count / size
            if unit == "GB" and value < 9.95:
                return f"{value:.1f}".removesuffix(".0"), unit
            return f"{max(1, value) if count else 0:,.0f}", unit


def _of(used, total):
    """"429 of 537 GB", "20 of 500 MB", "300 MB of 8 GB"."""
    (a, unit), (b, whole) = _amount(used), _amount(total)
    return f"{a} of {b} {whole}" if unit == whole or not used else f"{a} {unit} of {b} {whole}"


def space(drive, volumes, there=True):
    """{"text", "note", "percent"} for one of arrange()'s drives. text: "20 of 500 MB", or why there is no number; note: what the numbers
    leave out, or ""; percent: how full, None (so no bar) when it isn't known. volumes: {letter: {"total", "free"}} of those Windows could
    read. there False: Windows hasn't told its letters, so nothing is said."""
    letters = drive["letters"]
    if not there:
        return {"text": "", "note": "", "percent": None}
    if not letters and LINUX:
        if drive.get("part_of"):
            return {"text": "Counted on another drive", "percent": None,
                    "note": f"It holds a part of {drive['part_of']}, which spans several drives and is counted once."}
        return {"text": "Not mounted", "note": "Its space can be read once the drive is opened, for example in Files.", "percent": None}
    if not letters:
        return {"text": "No drive letter", "note": "Windows gives it no letter, so its space can't be shown.", "percent": None}
    read = {x: volumes[x] for x in letters if (volumes.get(x) or {}).get("total")}
    failed = " and ".join(x for x in letters if x not in read)
    if not read:
        return {"text": "Space can't be read", "percent": None,
                "note": f"Linux can't read {failed}. It may be damaged, or open to another user only." if LINUX else f"Windows can't read {failed}. The drive may be locked, not formatted, or made for another system."}
    total = sum(v["total"] for v in read.values())
    used = min(total, max(0, total - sum(v.get("free") or 0 for v in read.values())))
    note, whole = "", drive.get("size")
    if failed:
        note = f"Without {failed}, which {'Linux' if LINUX else 'Windows'} can't read."
    elif names.size(whole) and total < whole / 2:
        number, unit = _amount(total)
        if LINUX:
            return {"text": _of(used, total), "note": f"Only {number} {unit} of this {names.size(whole)} drive is mounted. The rest isn't counted.",
                    "percent": used / total * 100}
        some = " and ".join(letters)
        note = f"{some} {'is' if len(letters) == 1 else 'are'} only {number} {unit} of this {names.size(whole)} drive. The rest has no drive letter."
    return {"text": _of(used, total), "note": note, "percent": used / total * 100}


def _with_space(snap, found):
    """The list with each drive's "space" in it."""
    latest = (snap.get("windows") or {}).get("latest")
    disks, volumes = (latest or {}).get("disks") or {}, (latest or {}).get("volumes") or {}
    there = {str(n) for n in disks}
    for drive in found:
        drive["space"] = space(drive, volumes, drive["n"] in there)
    return found


def _parts(snap):
    """(Windows' readings by disk number or None, the sensor reader's by disk number) of a snapshot."""
    latest = (snap.get("windows") or {}).get("latest")
    reading = (snap.get("sensors") or {}).get("reading") or {}
    return (None if latest is None else {str(n): d for n, d in (latest.get("disks") or {}).items()},
            {str(n): d or {} for n, d in (reading.get("drives") or {}).items()})


def listed(snap):
    """The snapshot's drives in order (see arrange), also for one Names hasn't seen."""
    if not isinstance(snap, dict):
        return []
    found = snap.get("drives")
    if isinstance(found, list):
        return found
    disks, infos = _parts(snap)
    return _with_space(snap, arrange(disks or {}, infos))


class Register:
    """The drives' keys. path None: only in memory (--readings, tests)."""

    def __init__(self, path=None):
        self.path = path
        self.salt, self.next, self.drives = secrets.token_hex(16), None, {}
        self._changed = False
        try:
            with open(path or "", encoding="utf-8") as f:
                data = json.load(f)
            # {"n": number, ...}: the Linux version up to 0.22.0. The numbers are what its history uses, so they stay
            drives = {str(k): int(v["n"] if isinstance(v, dict) else v) for k, v in data["drives"].items()}
            start = FIRST_NEW if any(isinstance(v, dict) for v in data["drives"].values()) else data["next"]
            self.salt, self.next, self.drives = str(data["salt"]), max([int(start), *(v + 1 for v in drives.values())]), drives
        except FileNotFoundError:
            pass  # none yet
        except OSError:
            self.path = None  # there, but it can't be read now: never written over
        except (ValueError, KeyError, TypeError, AttributeError):
            try:  # damaged: kept aside, as history.db is
                os.replace(path, f"{path}.broken-{time.strftime('%Y%m%d-%H%M%S')}")
            except OSError:
                pass

    def keys(self, idents):
        """{disk number: key} for {disk number: ident}. The drives there when the register is made keep their disk number as their
        key, which is what the history had until then. Any later drive gets a number no drive ever had."""
        out, seen = {}, {}
        if not idents:
            return out
        first, self.next = self.next is None, FIRST_NEW if self.next is None else self.next
        for n, ident in sorted(idents.items(), key=lambda kv: (len(kv[0]), kv[0])):
            seen[ident] = seen.get(ident, 0) + 1
            if seen[ident] > 1:
                ident = f"{ident}|{seen[ident]}"  # two that call themselves the same (cheap USB cases)
            code = hashlib.sha256(f"{self.salt}|{ident}".encode()).hexdigest()[:32]
            if code not in self.drives:
                if first and n.isdigit() and int(n) < FIRST_NEW:
                    self.drives[code] = int(n)
                else:
                    self.drives[code], self.next = self.next, self.next + 1
                self._changed = True
            out[n] = self.drives[code]
        self._save()
        return out

    def _save(self):
        if not self._changed or not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".new", "w", encoding="utf-8") as f:
                json.dump({"salt": self.salt, "next": self.next, "drives": self.drives}, f, indent=1)
            os.replace(self.path + ".new", self.path)
            self._changed = False
        except OSError:
            pass  # tried again when the drives are next asked


class Names:
    """Runs on the readers thread, once for each snapshot."""

    def __init__(self, register=None):
        self.register = register or Register()
        self._from, self._keys = None, {}  # what the keys were made from, {disk number: key}
        self._kinds = {}                   # see arrange()
        self._sensor = {}                  # disk number: (the drive's ident, the name the sensor reader gave it)

    def apply(self, snap, facts=None):
        """facts: the source's, a new dict whenever they were asked again."""
        disks, infos = _parts(snap)
        if disks is None and not facts:  # Windows hasn't been read yet: too early to say which drive is which
            snap["drives"] = _with_space(snap, arrange({}, infos))
            return snap
        known = {str(n): f or {} for n, f in (facts or {}).items()}
        if disks is None:  # Windows wasn't read this second: the drives are still there
            disks = {n: {"letters": f.get("letters")} for n, f in known.items()}
        idents = {n: known.get(n, {}).get("ident") or f"number {n}" for n in {**disks, **infos}}
        gone = self._not_theirs(snap, disks, infos, idents)
        if gone:
            reading = snap["sensors"]["reading"]
            left = {n: d for n, d in reading["drives"].items() if str(n) not in gone}
            snap["sensors"] = dict(snap["sensors"], reading=dict(reading, drives=left))
            infos = {n: d for n, d in infos.items() if n not in gone}
            idents = {n: ident for n, ident in idents.items() if n in disks or n in infos}
        made_from = (id(facts), idents)
        if made_from != self._from:
            self._from, self._keys = made_from, self.register.keys(idents)
        snap["drives"] = _with_space(snap, arrange(disks, infos, known, self._keys, self._kinds))
        return snap

    def _not_theirs(self, snap, disks, infos, idents):
        """The disk numbers whose sensor readings are of a drive that isn't there any more. The sensor reader finds the drives once,
        when it starts, so after a swap it still tells the old drive's numbers under the new one's disk number. On Linux the sensors
        use the same numbers as everything else, and no number is given twice while Vantage runs."""
        if LINUX:
            return {n for n in infos if n not in disks}
        if not infos and (snap.get("sensors") or {}).get("state") != "on":
            self._sensor = {}  # it was stopped: it looks again when it starts
        out = set()
        for n, info in infos.items():
            name, was = info.get("name"), self._sensor.get(n)
            if n not in disks:
                if was:
                    out.add(n)
            elif was and was[0] != idents[n] and was[1] == name:
                out.add(n)
            else:
                self._sensor[n] = (idents[n], name)
        return out
