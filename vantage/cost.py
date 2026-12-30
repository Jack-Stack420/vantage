"""What Vantage itself costs (step 12): python vantage.py --cost [seconds]

Watches the running Vantage's own processes for a while (default 60 s, once a second) and reports their CPU and
memory, by part:
- core: vantage.py (or --tray) - tray, readers, history, alerts, mini panel, overlay
- window: vantage.py --ui (only while the window is open) and its WebView2 processes
- sensor reader: the elevated task Vantage-Sensors (its pid comes from its own sensors.json)
- FPS reader: the elevated task Vantage-FPS and its PresentMon (only during a game; pid from fps.json)

Read only: it opens processes for their CPU times and memory and nothing else, starts nothing, changes nothing, and
loads nothing (one look a second). Command lines are only matched against Vantage's own path, never printed or saved;
programs are reported by part, not by name or title. The report is printed and saved in data\\logs\\cost-<time>.txt.
A part the user can't read without admin (rare) is shown as "not readable".
"""
import json
import os
import sys
import time

from . import FROZEN, LINUX, LOGS, ROOT

SCRIPT = os.path.normcase(os.path.join(ROOT, "vantage.py"))
EXE = os.path.normcase(os.path.abspath(sys.executable)) if FROZEN else None  # the packaged Vantage.exe
PARTS = ("core", "window", "sensor reader", "FPS reader")
PRESENTMON = "presentmon-2.6.1-x64.exe"
PYTHONS = ("vantage.exe",) if FROZEN else ("python.exe", "pythonw.exe")  # what Vantage runs as
WEBVIEW = ("msedgewebview2.exe",)
if LINUX:
    PYTHONS = ("python", "python3", "python%d.%d" % sys.version_info[:2])
    WEBVIEW = ("webkitwebprocess", "webkitnetworkprocess", "webkitgpuprocess")
SECONDS = (10, 600)  # what --cost accepts; default 60


def _reader_pid(path):
    """The pid an elevated reader wrote in its file (tools\\sensor-reader.ps1 / fps-reader.ps1, from step 12)."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            pid = json.load(f).get("pid")
    except (OSError, ValueError, AttributeError):
        return None
    return pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else None


def reader_pids():
    from . import games, sensors
    return {"sensor reader": _reader_pid(sensors.FILE), "FPS reader": _reader_pid(games.FILE)}


def vantage_role(args):
    """"core" / "window" for a command line running this Vantage: its Vantage.exe, or python with its own
    vantage.py (an absolute path: _processes resolves a relative one against that process's own folder), else None. --cost,
    --readings and --selftest runs are tools, not Vantage (the self-test's window is a window)."""
    args = [str(a) for a in args or []]
    if EXE:
        script = 0 if args and os.path.normcase(os.path.normpath(args[0])) == EXE else None
    else:
        script = next((i for i, a in enumerate(args)
                       if a.lower().endswith(".py") and os.path.isabs(a) and os.path.normcase(os.path.normpath(a)) == SCRIPT), None)
    if script is None:
        return None
    flags = set(args[script + 1:])
    if "--ui" in flags:
        return "window"
    if flags <= {"--tray"} or (LINUX and flags == {"--panels"}):  # Linux: the overlay and the mini panel, which are in the core on Windows
        return "core"
    return None


def find(processes, readers):
    """{pid: part} of Vantage's processes. processes: [(pid, ppid, name lower case, args or None)]; readers:
    {"sensor reader": pid or None, "FPS reader": pid or None}. WebView2 and PresentMon count with their parent part."""
    parts = {}
    children = {}
    for pid, ppid, name, args in processes:
        children.setdefault(ppid, []).append(pid)
        if name in PYTHONS and args is not None:
            role = vantage_role(args)
            if role:
                parts[pid] = role
    names = {pid: name for pid, _, name, _ in processes}
    for part, pid in readers.items():
        if pid in names and names[pid] == "powershell.exe":
            parts[pid] = part
    # everything started under the window (WebView2) or the FPS reader (PresentMon), all the way down
    todo = [pid for pid, part in parts.items() if part in ("window", "FPS reader")]
    while todo:
        pid = todo.pop()
        for child in children.get(pid, []):
            if child not in parts and names.get(child) in WEBVIEW + (PRESENTMON,):
                parts[child] = parts[pid]
                todo.append(child)
    return parts


class Watch:
    """Adds up CPU time and memory per part between looks. look() takes {pid: part} and {pid: (cpu seconds, private
    bytes) or None (not readable)}."""

    def __init__(self):
        self.first = {}   # pid: cpu seconds at the first look
        self.last = {}    # pid: cpu seconds at the latest look
        self.part = {}    # pid: part
        self.peak_mem = {}  # part: highest private bytes added up over its processes
        self.mem = {}     # part: at the latest look
        self.unreadable = set()
        self.peak_cpu = {}  # part: highest share of one core in one interval
        self.looks = 0
        self.t0 = self.t1 = None

    def look(self, t, parts, usage):
        mem = {}
        step = {}
        for pid, part in parts.items():
            u = usage.get(pid)
            if u is None:
                self.unreadable.add(part)
                continue
            cpu, private = u
            self.part[pid] = part
            if pid in self.last:
                step[part] = step.get(part, 0.0) + max(0.0, cpu - self.last[pid])
            else:  # first seen now (also one started during the watch): its time counts from here
                self.first[pid] = cpu
            self.last[pid] = cpu
            if private is not None:
                mem[part] = mem.get(part, 0) + private
        if self.t1 is not None and t > self.t1:
            for part, used in step.items():
                self.peak_cpu[part] = max(self.peak_cpu.get(part, 0.0), used / (t - self.t1))
        self.mem = mem
        for part, b in mem.items():
            self.peak_mem[part] = max(self.peak_mem.get(part, 0), b)
        self.t0 = t if self.t0 is None else self.t0
        self.t1 = t
        self.looks += 1

    def report(self, threads):
        """{part: {"cpu_core" (% of one core, average), "cpu_all" (% of the whole CPU), "peak_core", "mem" (MB now),
        "peak_mem", "seen", "unreadable"}} and "total"."""
        span = (self.t1 - self.t0) if self.t0 is not None and self.t1 > self.t0 else None
        out = {}
        for part in PARTS:
            used = sum(self.last[p] - self.first[p] for p, x in self.part.items() if x == part)
            seen = any(x == part for x in self.part.values())
            core = 100.0 * used / span if span and seen else None
            out[part] = {"seen": seen, "unreadable": part in self.unreadable and not seen,
                         "cpu_core": core, "cpu_all": None if core is None else core / max(1, threads),
                         "peak_core": 100.0 * self.peak_cpu[part] if part in self.peak_cpu else None,
                         "mem": self.mem.get(part, 0) / 2 ** 20 if seen else None,
                         "peak_mem": self.peak_mem.get(part, 0) / 2 ** 20 if seen else None}
        seen = [v for v in out.values() if v["seen"]]
        core = sum(v["cpu_core"] or 0.0 for v in seen) if seen and span else None
        out["total"] = {"seen": bool(seen), "unreadable": False, "cpu_core": core,
                        "cpu_all": None if core is None else core / max(1, threads),
                        "peak_core": None, "mem": sum(v["mem"] or 0.0 for v in seen) if seen else None,
                        "peak_mem": None}
        return out


def lines(report, seconds, threads, when):
    """The report as text (no program names, titles or command lines)."""
    f = lambda v, d=1, u="": "—" if v is None else f"{v:.{d}f}{u}"  # noqa: E731
    out = [f"Vantage's own cost, {when}, watched {seconds:.0f} s ({threads} CPU threads)",
           f"{'part':<14}{'CPU avg':>12}{'of all CPU':>12}{'CPU peak':>11}{'memory':>10}{'peak':>9}"]
    for part in PARTS + ("total",):
        r = report[part]
        if not r["seen"]:
            out.append(f"{part:<14}" + ("  not readable without admin" if r["unreadable"] else "  not running"))
            continue
        out.append(f"{part:<14}{f(r['cpu_core'], 2, ' %'):>12}{f(r['cpu_all'], 3, ' %'):>12}{f(r['peak_core'], 1, ' %'):>11}"
                   f"{f(r['mem'], 0, ' MB'):>10}{f(r['peak_mem'], 0, ' MB'):>9}")
    out.append("CPU avg / peak: share of one CPU thread (100 % = one thread busy). Memory: private bytes.")
    return out


def _processes(psutil):
    out = []
    for p in psutil.process_iter(["pid", "ppid", "name"]):
        name = (p.info["name"] or "").lower()
        args = None
        if name in PYTHONS:
            try:
                args = p.cmdline()
                if any(a.lower().endswith(".py") and not os.path.isabs(a) for a in args):
                    cwd = p.cwd()
                    args = [os.path.join(cwd, a) if a.lower().endswith(".py") and not os.path.isabs(a) else a
                            for a in args]
            except (psutil.Error, OSError):
                args = None
        out.append((p.info["pid"], p.info["ppid"], name, args))
    return out


def _usage(psutil, pids):
    out = {}
    for pid in pids:
        try:
            p = psutil.Process(pid)
            t = p.cpu_times()
            try:
                private = p.memory_full_info().uss if LINUX else p.memory_info().private  # both: its own memory only
            except (psutil.Error, OSError, AttributeError):
                private = None
            out[pid] = (t.user + t.system, private)
        except (psutil.Error, OSError):
            out[pid] = None
    return out


def run(seconds=60, write=True, out=print):
    """python vantage.py --cost [seconds]: watch, print the report, save it in data\\logs. Returns 0, or 1 when
    Vantage isn't running."""
    import psutil
    threads = psutil.cpu_count() or 1
    watch = Watch()
    start = time.time()
    out(f"Watching Vantage's own processes for {seconds} s (read only; leave Vantage as you want it measured)...")
    while True:
        now = time.time()
        parts = find(_processes(psutil), reader_pids())
        watch.look(now, parts, _usage(psutil, parts))
        if watch.looks == 1 and "core" not in parts.values():
            out("Vantage isn't running (its core wasn't found). Start it, then run this again.")
            return 1
        if now - start >= seconds:
            break
        time.sleep(max(0.05, 1.0 - (time.time() - now)))
    report = watch.report(threads)
    if not report["core"]["seen"]:
        out("Vantage isn't running (its core wasn't found). Start it, then run this again.")
        return 1
    text = lines(report, watch.t1 - watch.t0, threads, time.strftime("%Y-%m-%d %H:%M"))
    for line in text:
        out(line)
    if write:
        os.makedirs(LOGS, exist_ok=True)
        path = os.path.join(LOGS, f"cost-{time.strftime('%Y%m%d-%H%M%S')}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(text) + "\n")
        out(f"Saved in {path}")
    return 0


def seconds_arg(argv):
    """The seconds after --cost (default 60), kept within SECONDS; ValueError for something that isn't a number."""
    i = argv.index("--cost")
    if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
        return 60
    value = int(argv[i + 1])
    return max(SECONDS[0], min(SECONDS[1], value))
