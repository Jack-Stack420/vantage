"""Readings kept over time.

- extract(snapshot) picks the numbers worth keeping from one readers snapshot: {metric: value}.
- Recent: the last 10 minutes of 1-second points, in memory only (the Overview's graphs).
- Store: SQLite (stdlib) at data\\history.db. One row per metric per minute with its average, minimum,
  maximum and how many seconds went into it. Rows older than `days` (default 30) are deleted. Metric
  names live in their own table, so a row is small.
- Recorder: adds up each minute in memory and writes it to the Store in one transaction when the minute
  ends (and at quit). It runs on the readers thread; any database error only shows in info() and the
  minute is tried again with the next one. It never stops the readers.
- Sessions (step 7): one row per game played (games.py writes it when the play ends), kept for good:
  Store.add_session() / Store.sessions(). Step 8: Store.games(), the Gaming screen's game library (time played
  and frame rates per game, added up from the sessions). Step 10: Store.peaks() (highest per bucket of several
  metrics in one pass) and Store.plays() (sessions overlapping a time range) for the History screen.
  Store.session() and Store.minutes(): one play and its minutes, for the Session view.

Only Vantage's own core writes here (single instance). Nothing here touches hardware.
"""
import collections
import os
import sqlite3
import threading
import time

from . import DATA, drives

PATH = os.path.join(DATA, "history.db")
SCHEMA = 2  # 2: the session table (step 7); a version-1 file just gains it
DAYS = 30            # minutes older than this are deleted
RECENT_SECS = 600    # the Overview's 10-minute graphs
PRUNE_SECS = 3600    # how often old minutes are deleted
MAX_METRICS = 120    # per sample; a runaway sensor list can't fill the database
GB = 1024 ** 3

# What the Overview graphs use, one list each in Recent (all plain numbers or None).
RECENT_KEYS = ("cpu.load", "cpu.temp", "gpu.load", "gpu.temp", "gpu.power", "ram.used", "gpu.vram",
               "net.down", "net.up", "game.fps", "game.frame_ms", "game.frame_p99",
               *(f"gpu{n}.{what}" for n in (2, 3, 4) for what in ("load", "temp")))  # more than one graphics card
DISK_TOTALS = ("disk.read", "disk.write")  # Linux: all drives together, for the Overview's graph (not in the history)
SESSION_COLUMNS = ("start", "end", "game", "exe", "seconds", "avg_fps", "low1_fps", "max_cpu", "max_gpu",
                   "avg_gpu_util", "fps_seconds", "present_mode")
SESSION_TEXT = ("game", "exe", "present_mode")


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return float(value)


def _name(text):
    """A sensor name as part of a metric name: short, no dots (dots separate the parts)."""
    return str(text).replace(".", "_").strip()[:40] or "?"


def extract(snap):
    """{metric: number} from one snapshot. Metric names: cpu.load, cpu.temp (package), cpu.hottest,
    cpu.power, cpu.clock (MHz), gpu.load, gpu.temp, gpu.power (W), gpu.clock, gpu.vram (bytes), gpu.fan (%),
    ram.used (bytes), net.down / net.up (bytes/s), disk.N.busy (%), disk.N.read / disk.N.write (bytes/s),
    disk.N.temp (N: the drive's own number, drives.Register), dimm.N.temp, board.<name> (°C), fan.<name> (rpm), and during a game game.fps,
    game.frame_ms and game.frame_p99 (that second's). The other graphics cards are gpu2.load, ... gpu4.*; while a game draws with
    one of them, gamegpu.temp and gamegpu.power are that card's. A value not read is left out."""
    out = {}

    def put(key, value):
        value = _num(value)
        if value is not None and len(out) < MAX_METRICS:
            out[key] = value

    if not isinstance(snap, dict):
        return out
    g = (snap.get("gpu") or {}).get("latest")
    if g:
        for key, name in (("util", "load"), ("temp", "temp"), ("power", "power"), ("gfx", "clock"),
                          ("vram_used", "vram"), ("fan", "fan")):
            put(f"gpu.{name}", g.get(key))
    every, game_card = (snap.get("gpu") or {}).get("all") or [], (snap.get("gpu") or {}).get("game")
    for n, card in enumerate(every[1:4], 2):
        for key, name in (("util", "load"), ("temp", "temp"), ("power", "power"), ("gfx", "clock"), ("vram_used", "vram"), ("fan", "fan")):
            put(f"gpu{n}.{name}", (card.get("latest") or {}).get(key))
        if game_card and card.get("id") == game_card:
            for name in ("temp", "power"):
                put(f"gamegpu.{name}", (card.get("latest") or {}).get(name))
    w = (snap.get("windows") or {}).get("latest")
    if w:
        put("cpu.load", w["cpu"].get("total"))
        put("cpu.clock", w["cpu"].get("clock"))
        put("ram.used", w["memory"].get("used"))
        put("net.down", w["net"].get("down"))
        put("net.up", w["net"].get("up"))
        for drive in drives.listed(snap):
            d = (w.get("disks") or {}).get(drive["n"]) or {}
            for key in ("busy", "read", "write"):
                put(f"disk.{drive['key']}.{key}", d.get(key))
    r = (snap.get("sensors") or {}).get("reading")
    if r:
        cpu = r.get("cpu") or {}
        put("cpu.temp", cpu.get("package"))
        put("cpu.hottest", cpu.get("hottest"))
        put("cpu.power", cpu.get("power"))
        infos = {str(n): d for n, d in (r.get("drives") or {}).items()}
        for drive in drives.listed(snap):
            put(f"disk.{drive['key']}.temp", (infos.get(drive["n"]) or {}).get("temp"))
        for slot, temp in r.get("dimms") or []:
            put(f"dimm.{slot}.temp", temp)
        for name, value in r.get("temps") or []:
            put(f"board.{_name(name)}", value)
        for name, value in r.get("fans") or []:
            put(f"fan.{_name(name)}", value)
    now = ((snap.get("game") or {}).get("play") or {}).get("now")
    if isinstance(now, dict):
        put("game.fps", now.get("fps"))
        put("game.frame_ms", now.get("ms"))
        put("game.frame_p99", now.get("p99"))
    return out


def disk_totals(values):
    """{"disk.read", "disk.write"}: the drives' rates in extract()'s answer added up; None if none was read."""
    out = {}
    for key in DISK_TOTALS:
        found = [v for k, v in values.items() if k.startswith("disk.") and k.endswith(key[4:]) and k != key]
        out[key] = sum(found) if found else None
    return out


class Recent:
    """The last `seconds` of points, oldest first."""

    def __init__(self, seconds=RECENT_SECS, keys=RECENT_KEYS):
        self.keys = keys
        self.points = collections.deque(maxlen=int(seconds))
        self.lock = threading.Lock()

    def add(self, t, values):
        with self.lock:
            if self.points and t <= self.points[-1][0]:
                self.points.clear()  # the clock went back: start again rather than draw a zigzag
            self.points.append((t, tuple(values.get(k) for k in self.keys)))

    def data(self, since=None):
        """Columns, plain data: {"t": [...], "cpu.load": [...], ...}. since: only points after this time
        (the page asks for what's new); everything if the clock went back past it."""
        with self.lock:
            points = list(self.points)
        if since is not None and points and points[-1][0] >= since:
            points = [p for p in points if p[0] > since]
        out = {"t": [p[0] for p in points]}
        for i, key in enumerate(self.keys):
            out[key] = [p[1][i] for p in points]
        return out


class Store:
    """data\\history.db. Thread safe (one connection, one lock)."""

    def __init__(self, path=PATH, days=DAYS):
        self.path, self.days = path, days
        self.lock = threading.Lock()
        self.db = None
        self.ids = {}

    def open(self):
        with self.lock:
            if self.db is None:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                try:
                    self._connect()
                except sqlite3.DatabaseError:
                    # Not a database (or damaged): keep the old file aside, start a new one.
                    self._close()
                    aside = f"{self.path}.broken-{time.strftime('%Y%m%d-%H%M%S')}"
                    os.replace(self.path, aside)
                    self._connect()
        return self

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5, check_same_thread=False, isolation_level=None)
        self.db = db
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS metric (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS minute (t INTEGER NOT NULL, m INTEGER NOT NULL, avg REAL, "
                   "min REAL, max REAL, n INTEGER NOT NULL, PRIMARY KEY (t, m)) WITHOUT ROWID")
        db.execute("CREATE TABLE IF NOT EXISTS session (id INTEGER PRIMARY KEY, start REAL NOT NULL, end REAL NOT NULL, "
                   "game TEXT NOT NULL, exe TEXT NOT NULL, seconds REAL, avg_fps REAL, low1_fps REAL, max_cpu REAL, "
                   "max_gpu REAL, avg_gpu_util REAL, fps_seconds INTEGER, present_mode TEXT)")
        db.execute("CREATE INDEX IF NOT EXISTS session_start ON session (start)")
        db.execute("INSERT OR REPLACE INTO meta VALUES ('schema', ?)", (str(SCHEMA),))
        self.ids = dict((name, i) for i, name in db.execute("SELECT id, name FROM metric"))

    def _id(self, name):
        i = self.ids.get(name)
        if i is None:
            self.db.execute("INSERT OR IGNORE INTO metric (name) VALUES (?)", (name,))
            i = self.db.execute("SELECT id FROM metric WHERE name = ?", (name,)).fetchone()[0]
            self.ids[name] = i
        return i

    def write(self, minute, sums):
        """sums: {metric: [total, min, max, n]} for the minute starting at `minute` (epoch seconds).
        A minute written twice (Vantage restarted within it) is merged, not replaced."""
        self.open()
        with self.lock:
            db = self.db
            db.execute("BEGIN")
            try:
                for name, (total, lo, hi, n) in sorted(sums.items()):
                    db.execute(
                        "INSERT INTO minute VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (t, m) DO UPDATE SET "
                        "avg = (avg * n + excluded.avg * excluded.n) / (n + excluded.n), "
                        "min = MIN(min, excluded.min), max = MAX(max, excluded.max), n = n + excluded.n",
                        (int(minute), self._id(name), total / n, lo, hi, n))
                db.execute("COMMIT")
            except BaseException:
                try:
                    db.execute("ROLLBACK")
                    self.ids = dict((name, i) for i, name in db.execute("SELECT id, name FROM metric"))
                except sqlite3.Error:
                    self.ids = {}
                raise

    def prune(self, now):
        """Delete minutes older than `days`. Returns how many rows went."""
        self.open()
        with self.lock:
            return self.db.execute("DELETE FROM minute WHERE t < ?", (int(now - self.days * 86400),)).rowcount

    def metrics(self):
        self.open()
        with self.lock:
            return sorted(name for (name,) in self.db.execute(
                "SELECT name FROM metric WHERE id IN (SELECT DISTINCT m FROM minute)"))

    def names(self):
        """Every metric ever stored, also one with no minutes left (metrics() looks through all minutes for that)."""
        self.open()
        with self.lock:
            return sorted(self.ids)

    def series(self, metric, since, until, step=60):
        """[(bucket start, avg, min, max)] for `metric` in [since, until), in buckets of `step` seconds
        (60 = the stored minutes; 3600 = hours, and so on). Buckets with no data are left out."""
        self.open()
        step = max(60, int(step))
        with self.lock:
            row = self.db.execute("SELECT id FROM metric WHERE name = ?", (metric,)).fetchone()
            if row is None:
                return []
            i = row[0]
            rows = self.db.execute(
                "SELECT (t / ?) * ? AS b, SUM(avg * n) / SUM(n), MIN(min), MAX(max) FROM minute "
                "WHERE m = ? AND t >= ? AND t < ? GROUP BY b ORDER BY b",
                (step, step, i, int(since), int(until))).fetchall()
        return [tuple(r) for r in rows]

    def peaks(self, metrics, since, until, step):
        """{metric: [(bucket start, highest)]} for each of `metrics` in [since, until), buckets of `step` seconds
        (the History screen's temperatures, step 10). One pass over the minutes for all of them; buckets with no
        data are left out, an unknown metric gives []."""
        self.open()
        step = max(60, int(step))
        out = {m: [] for m in metrics}
        with self.lock:
            ids = {i: name for name, i in self.ids.items() if name in out}
            if not ids:
                return out
            rows = self.db.execute(
                f"SELECT m, (t / ?) * ? AS b, MAX(max) FROM minute WHERE t >= ? AND t < ? "
                f"AND m IN ({', '.join('?' * len(ids))}) GROUP BY m, b ORDER BY m, b",
                (step, step, int(since), int(until), *ids)).fetchall()
        for i, b, hi in rows:
            out[ids[i]].append((b, hi))
        return out

    def plays(self, since, until):
        """Every session that overlaps [since, until), oldest first: dicts with start, end, game, exe (the History
        screen's gaming time; no limit, a play is one small row)."""
        self.open()
        with self.lock:
            rows = self.db.execute("SELECT start, end, game, exe FROM session WHERE end > ? AND start < ? "
                                   "ORDER BY start, id", (float(since), float(until))).fetchall()
        return [dict(zip(("start", "end", "game", "exe"), r)) for r in rows]

    def add_session(self, session):
        """One game played (games.GameWatcher.finish): a dict with SESSION_COLUMNS. Numbers that aren't numbers
        are stored as empty; texts are cut short. Returns the row's id."""
        row = []
        for key in SESSION_COLUMNS:
            value = session.get(key)
            row.append(str(value or "")[:80] if key in SESSION_TEXT else _num(value))
        if row[0] is None or row[1] is None:
            raise ValueError("a session needs its start and end")
        self.open()
        with self.lock:
            return self.db.execute(f"INSERT INTO session ({', '.join(SESSION_COLUMNS)}) VALUES "
                                   f"({', '.join('?' * len(row))})", row).lastrowid

    def sessions(self, since=None, limit=200):
        """The latest sessions first (at most `limit`), as dicts with "id" and SESSION_COLUMNS."""
        self.open()
        with self.lock:
            rows = self.db.execute(f"SELECT id, {', '.join(SESSION_COLUMNS)} FROM session WHERE start >= ? "
                                   "ORDER BY start DESC, id DESC LIMIT ?",
                                   (float(since or 0), max(1, int(limit)))).fetchall()
        return [dict(zip(("id",) + SESSION_COLUMNS, r)) for r in rows]

    def session(self, sid):
        """One session by its id, as sessions() gives it, or None."""
        self.open()
        with self.lock:
            row = self.db.execute(f"SELECT id, {', '.join(SESSION_COLUMNS)} FROM session WHERE id = ?", (int(sid),)).fetchone()
        return dict(zip(("id",) + SESSION_COLUMNS, row)) if row else None

    def minutes(self, metrics, since, until):
        """[(minute, metric, avg, min, max, n)] of `metrics` for every stored minute touching [since, until), oldest
        first (the Session view). Unknown metrics are left out."""
        self.open()
        with self.lock:
            ids = {i: name for name, i in self.ids.items() if name in metrics}
            if not ids:
                return []
            rows = self.db.execute(
                f"SELECT t, m, avg, min, max, n FROM minute WHERE t >= ? AND t < ? AND m IN ({', '.join('?' * len(ids))}) "
                "ORDER BY t", (int(since // 60) * 60, float(until), *ids)).fetchall()
        return [(t, ids[m], avg, lo, hi, n) for t, m, avg, lo, hi, n in rows]

    def games(self, limit=100):
        """The game library: one dict per game (by exe name, case ignored), most played first: {"game" (the
        latest play's name), "exe", "seconds" (time played), "plays", "avg_fps" / "low1_fps" (each play's
        weighted by its seconds with frame rates; None without any), "last" (the latest play's start)}."""
        self.open()
        with self.lock:
            rows = self.db.execute(
                "SELECT k, SUM(seconds), COUNT(*), "
                "SUM(avg_fps * fps_seconds) / SUM(CASE WHEN avg_fps IS NOT NULL THEN fps_seconds END), "
                "SUM(low1_fps * fps_seconds) / SUM(CASE WHEN low1_fps IS NOT NULL THEN fps_seconds END), MAX(start) "
                "FROM (SELECT *, COALESCE(NULLIF(lower(exe), ''), 'name:' || game) AS k FROM session) GROUP BY k ORDER BY SUM(seconds) DESC, k LIMIT ?",
                (max(1, int(limit)),)).fetchall()
            out = []
            for key, seconds, plays, fps, low, last in rows:
                game, exe = self.db.execute(
                    "SELECT game, exe FROM session WHERE COALESCE(NULLIF(lower(exe), ''), 'name:' || game) = ? "
                    "ORDER BY start DESC, id DESC LIMIT 1", (key,)).fetchone()
                out.append({"game": game, "exe": exe.lower(), "seconds": seconds or 0.0, "plays": plays,
                            "avg_fps": fps, "low1_fps": low, "last": last})
        return out

    def info(self):
        """{"minutes": distinct minutes stored, "first", "last" (epoch), "bytes"} (the file and its journal)."""
        self.open()
        with self.lock:
            first, last, minutes = self.db.execute("SELECT MIN(t), MAX(t), COUNT(DISTINCT t) FROM minute").fetchone()
        size = 0
        for suffix in ("", "-journal", "-wal"):
            try:
                size += os.path.getsize(self.path + suffix)
            except OSError:
                pass
        return {"minutes": minutes, "first": first, "last": last, "bytes": size}

    def _close(self):
        if self.db is not None:
            try:
                self.db.close()
            finally:
                self.db = None
                self.ids = {}

    def close(self):
        with self.lock:
            self._close()


class Recorder:
    """Adds up each minute of samples and writes it to `store` when the minute is over."""

    def __init__(self, store, clock=time.time):
        self.store = store
        self.clock = clock
        self.minute = None
        self.sums = {}
        self.pending = []     # [(minute, sums)] that couldn't be written yet (database busy or broken)
        self.error = None
        self.written = 0      # minutes written since start
        self._prune_due = 0.0

    def add(self, t, values):
        minute = int(t // 60) * 60
        if self.minute is not None and minute != self.minute:
            self._finish()
        self.minute = minute
        for key, value in values.items():
            s = self.sums.get(key)
            if s is None:
                self.sums[key] = [value, value, value, 1]
            else:
                s[0] += value
                s[1] = min(s[1], value)
                s[2] = max(s[2], value)
                s[3] += 1

    def _finish(self):
        if self.sums:
            self.pending.append((self.minute, self.sums))
            del self.pending[:-60]  # an hour at most waits in memory
        self.sums = {}
        self.flush()

    def flush(self):
        """Write what's waiting. Errors are kept in .error, never raised."""
        try:
            while self.pending:
                minute, sums = self.pending[0]
                self.store.write(minute, sums)
                self.pending.pop(0)
                self.written += 1
            now = self.clock()
            if now >= self._prune_due:
                self._prune_due = now + PRUNE_SECS
                self.store.prune(now)
            self.error = None
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"

    def close(self):
        """At quit: write the minute so far, then close the database."""
        if self.sums:
            self.pending.append((self.minute, self.sums))
            self.sums = {}
        self.flush()
        self.store.close()

    def info(self):
        """For the window's About card: {"path", "minutes", "first", "last", "bytes", "days", "error"}."""
        out = {"path": self.store.path, "days": self.store.days, "error": self.error,
               "minutes": 0, "first": None, "last": None, "bytes": 0}
        try:
            out.update(self.store.info())
        except Exception as e:
            out["error"] = out["error"] or f"{type(e).__name__}: {e}"
        return out
