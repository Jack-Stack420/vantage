"""Power & temperature caps (step 11): opt-in, and nothing changes unless the user presses Apply or Reset.

Vantage itself never runs as admin and never applies anything by itself (not at startup, not on a timer). Each
press runs ONE fixed action of tools\\power-helper.ps1, the copy the setup put in C:\\Program Files\\Vantage (only
administrators can change it), elevated through a Windows admin prompt (UAC):
  gpu-limit <W>, gpu-reset, cpu-max <%>, cpu-reset, reset-all.
The helper checks the value against the card's / Windows' own range, applies it, reads it back and writes the
outcome to C:\\ProgramData\\Vantage\\power.json, next to the CPU values it saved before its first change (which
cpu-reset puts back exactly).

What Vantage shows reads only: the GPU's limit, default and range come from the readers' snapshot (NVML Get calls,
already taken once a second); the plan's maximum processor state from `powercfg /query` (a read, no admin), at most
every CPU_KEEP seconds while the Settings screen asks. "Capped" = the GPU limit is not its default, or the maximum
processor state is under 100 %.

Not built (left for the user to decide): the GPU temperature target (no reliable way for the helper to check the
card's allowed range), Intel PL1 / PL2 or TjMax offsets (kernel-driver MSR writes: the BIOS is the place), boost mode
(99 % already turns off turbo).

Tests use a fake launcher, fake nvidia-smi / powercfg and temp folders (tests\\test_step11.py); they never run the
real programs, anything elevated or a UAC prompt.
"""
import json
import os
import re
import secrets
import subprocess
import threading
import time

from . import ROOT

SYSTEM32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
HELPER = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Vantage", "power-helper.ps1")
STATE = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Vantage", "power.json")
POWERCFG = os.path.join(SYSTEM32, "powercfg.exe")
POWERSHELL = os.path.join(SYSTEM32, "WindowsPowerShell", "v1.0", "powershell.exe")
# the setup command shown when the helper is missing: this copy of Vantage's own folder, wherever it was unpacked
SETUP = ('powershell -ExecutionPolicy Bypass -File "'
         + os.path.join(ROOT, "tools", "setup-vantage.ps1") + '"')
ACTIONS = ("gpu-limit", "gpu-reset", "cpu-max", "cpu-reset", "reset-all")
WITH_VALUE = ("gpu-limit", "cpu-max")
CPU_MIN = 50  # the lowest maximum processor state offered (the helper has the same floor)
CPU_PRESETS = (100, 99, 90, 80)  # 99 % turns off turbo
CPU_KEEP = 5.0  # seconds a plan read is kept
WAIT = 90.0  # seconds the helper may take once the admin prompt is answered
CANCELLED = 1223  # ERROR_CANCELLED: the user said no at the admin prompt
CREATE_NO_WINDOW = 0x08000000


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v not in (float("inf"), float("-inf"))


# ---- reading the plan (no admin)
def parse_scheme(text):
    """The GUID of the active plan from `powercfg /getactivescheme` (any language), or None."""
    m = re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", text or "")
    return m.group(0).lower() if m else None


def parse_state(text):
    """(plugged in %, on battery %) from `powercfg /query <plan> SUB_PROCESSOR PROCTHROTTLEMAX`: the last two hex
    numbers, which are the current AC and DC values in any Windows language. None if it isn't there."""
    found = [int(h, 16) for h in re.findall(r"0x([0-9a-fA-F]+)", text or "")]
    if len(found) < 2 or not all(0 <= v <= 100 for v in found[-2:]):
        return None
    return found[-2], found[-1]


class CpuPlan:
    """The active plan's maximum processor state, read with powercfg (kept CPU_KEEP s). `run` is for tests."""

    def __init__(self, exe=POWERCFG, run=None, clock=time.time):
        self.exe, self.clock = exe, clock
        self.run = run or self._run
        self.lock = threading.Lock()
        self.kept = None  # (time, result)

    def _run(self, args):
        done = subprocess.run([self.exe] + list(args), capture_output=True, timeout=5,
                              creationflags=CREATE_NO_WINDOW)
        return done.returncode, done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")

    def read(self, fresh=False):
        """{"scheme", "ac", "dc", "error"}; values None when they couldn't be read."""
        now = self.clock()
        with self.lock:
            if not fresh and self.kept and 0 <= now - self.kept[0] < CPU_KEEP:
                return dict(self.kept[1])
        out = {"scheme": None, "ac": None, "dc": None, "error": None}
        try:
            code, text = self.run(["/getactivescheme"])
            scheme = parse_scheme(text) if code == 0 else None
            if scheme is None:
                raise OSError("Windows did not say which power plan is active")
            code, text = self.run(["/query", scheme, "SUB_PROCESSOR", "PROCTHROTTLEMAX"])
            values = parse_state(text) if code == 0 else None
            if values is None:
                raise OSError("Windows did not give the maximum processor state")
            out.update(scheme=scheme, ac=values[0], dc=values[1])
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            out["error"] = str(e) or type(e).__name__
        with self.lock:
            self.kept = (now, out)
        return dict(out)

    def forget(self):
        with self.lock:
            self.kept = None


# ---- the helper's file
def read_state(path=STATE):
    """{"saved": {"scheme", "ac", "dc"} or None, "last": the last outcome or None} from power.json (written by the
    elevated helper; PowerShell 5 writes it with a BOM). Anything odd reads as nothing."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {"saved": None, "last": None}
    if not isinstance(data, dict):
        return {"saved": None, "last": None}
    saved, last = data.get("saved"), data.get("last")
    if not (isinstance(saved, dict) and isinstance(saved.get("scheme"), str)
            and all(isinstance(saved.get(k), int) and not isinstance(saved.get(k), bool) for k in ("ac", "dc"))):
        saved = None
    if not isinstance(last, dict):
        last = None
    else:
        last = {"id": str(last.get("id") or "")[:32], "action": str(last.get("action") or "")[:20],
                "ok": last.get("ok") is True, "message": str(last.get("message") or "")[:400],
                "time": last.get("time") if _num(last.get("time")) else None}
    return {"saved": saved, "last": last}


# ---- checking a press (the helper checks again)
def capped_card(snap):
    """The card the caps are for: the NVIDIA driver's first one (the helper's `nvidia-smi -i 0`). {} if there is none."""
    g = (snap or {}).get("gpu") or {}
    if g.get("all") is None:
        return g
    cards = [c for c in g["all"] if (c.get("detail") or {}).get("maker") == "NVIDIA"]
    if len(cards) == 1 and cards[0]["detail"].get("index") in (None, 0):
        return cards[0]
    return next((c for c in cards if c["detail"].get("index") == 0), {})


def gpu_numbers(snap):
    """{"limit", "default", "min", "max"} (W) from the readers' snapshot; None for what wasn't read. "none": True if the computer
    has no card that can be capped (only NVIDIA's can)."""
    g = capped_card(snap)
    latest, detail = g.get("latest") or {}, g.get("detail") or {}
    pick = lambda d, k: d.get(k) if _num(d.get(k)) else None  # noqa: E731
    return {"limit": pick(latest, "limit"), "default": pick(detail, "default_limit"),
            "min": pick(detail, "min_limit"), "max": pick(detail, "max_limit"), "none": bool(snap) and not g}


def check(action, value, snap):
    """The value to send for `action` (an int, or None for the resets), or ValueError with the reason."""
    if action not in ACTIONS:
        raise ValueError("not an action Vantage knows")
    if action not in WITH_VALUE:
        return None
    if not _num(value):
        raise ValueError("expected a number")
    value = int(round(value))
    if action == "cpu-max":
        if not CPU_MIN <= value <= 100:
            raise ValueError(f"between {CPU_MIN} and 100 %")
        return value
    g = gpu_numbers(snap)
    if g["min"] is None or g["max"] is None:
        raise ValueError("the GPU's power range isn't known (no GPU readings)")
    if not g["min"] <= value <= g["max"]:
        raise ValueError(f"between {g['min']:g} and {g['max']:g} W (the card's own range)")
    return value


# ---- running the helper elevated
class Elevated:
    """Runs the helper through a Windows admin prompt. Only Power.apply calls run(); tests replace this whole class."""

    def __init__(self, helper=HELPER, powershell=POWERSHELL):
        self.helper, self.powershell = helper, powershell

    def command(self, action, value, run_id):
        """(program, its arguments): fixed words only, checked before (action from ACTIONS, an int, a hex id)."""
        if action not in ACTIONS or not (value is None or (isinstance(value, int) and not isinstance(value, bool))) \
                or not (isinstance(run_id, str) and run_id.isalnum() and len(run_id) <= 32):
            raise ValueError("not a helper command")
        args = f'-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "{self.helper}" ' \
               f"-Action {action} -Id {run_id}"
        if value is not None:
            args += f" -Value {value}"
        return self.powershell, args

    def run(self, action, value, run_id, hwnd=0, wait=WAIT):
        """(exit code or None, error text or None). The admin prompt shows here; saying no gives CANCELLED."""
        import pywintypes
        import win32con
        import win32event
        import win32process
        from win32com.shell import shell, shellcon
        exe, args = self.command(action, value, run_id)
        try:
            info = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS | shellcon.SEE_MASK_FLAG_NO_UI,
                                        hwnd=hwnd or 0, lpVerb="runas", lpFile=exe, lpParameters=args,
                                        nShow=win32con.SW_HIDE)
        except pywintypes.error as e:
            if e.winerror == CANCELLED:
                return CANCELLED, "You said no at the Windows admin prompt. Nothing was changed."
            return None, f"The admin prompt could not start ({e.strerror})."
        handle = info.get("hProcess")
        if not handle:
            return None, "The helper did not start."
        try:
            if win32event.WaitForSingleObject(handle, int(wait * 1000)) != win32event.WAIT_OBJECT_0:
                return None, "The helper is taking too long; it may still finish."
            return win32process.GetExitCodeProcess(handle), None
        finally:
            handle.Close()


class Power:
    """The Settings card's state and its presses. One press at a time."""

    def __init__(self, helper=HELPER, state=STATE, cpu=None, launcher=None, clock=time.time):
        self.helper, self.state, self.clock = helper, state, clock
        self.cpu = cpu or CpuPlan()
        self.launcher = launcher or Elevated(helper)
        self.busy = threading.Lock()
        self.pressing = None  # the action waiting for its admin prompt / helper, for the page

    def installed(self):
        return os.path.isfile(self.helper)

    def view(self, snap, enabled):
        """Plain data for the page: {"enabled", "installed", "setup", "gpu": {...limit / default / min / max /
        capped}, "cpu": {"ac", "dc", "scheme", "error", "changed" (Vantage saved the old values), "capped",
        "presets", "min"}, "capped", "last", "busy", "selftest"}. With the caps off, the plan isn't read."""
        g = gpu_numbers(snap)
        g["capped"] = g["limit"] is not None and g["default"] is not None and abs(g["limit"] - g["default"]) > 1
        st = read_state(self.state)
        cpu = self.cpu.read() if enabled else {"scheme": None, "ac": None, "dc": None, "error": None}
        cpu["changed"] = st["saved"] is not None
        cpu["capped"] = any(_num(cpu.get(k)) and cpu[k] < 100 for k in ("ac", "dc"))
        cpu.update(presets=list(CPU_PRESETS), min=CPU_MIN)
        return {"enabled": bool(enabled), "installed": self.installed(), "setup": SETUP, "gpu": g, "cpu": cpu,
                "capped": g["capped"] or cpu["capped"], "last": st["last"], "busy": self.pressing,
                "selftest": False}

    def apply(self, action, value, snap, hwnd=0):
        """One press: {"ok", "error", "message"}. Checked here, then run elevated; the outcome is what the helper
        wrote for this press's id."""
        try:
            value = check(action, value, snap)
        except ValueError as e:
            return {"ok": False, "error": str(e), "message": None}
        if action == "reset-all" and gpu_numbers(snap)["none"]:
            action = "cpu-reset"  # no NVIDIA card: its part would only report an error
        if not self.installed():
            return {"ok": False, "error": "The power helper isn't set up yet: run the setup again in an admin "
                                          "PowerShell.", "message": None}
        if not self.busy.acquire(blocking=False):
            return {"ok": False, "error": "Another change is still waiting for its admin prompt.", "message": None}
        try:
            self.pressing = action
            run_id = secrets.token_hex(8)
            code, error = self.launcher.run(action, value, run_id, hwnd=hwnd)
            self.cpu.forget()
            if error:
                return {"ok": False, "error": error, "message": None}
            last = read_state(self.state)["last"]
            if not last or last["id"] != run_id:
                return {"ok": False, "error": f"The helper did not report back (exit code {code}).", "message": None}
            return {"ok": last["ok"], "error": None if last["ok"] else last["message"],
                    "message": last["message"] if last["ok"] else None}
        finally:
            self.pressing = None
            self.busy.release()


def demo_view(snap):
    """The card for the self-test (made-up plan, no file read, nothing run): the GPU capped as in the demo snapshot."""
    g = gpu_numbers(snap)
    g["capped"] = g["limit"] is not None and g["default"] is not None and abs(g["limit"] - g["default"]) > 1
    cpu = {"scheme": "381b4222-f694-41f0-9685-ff5bb260df2e", "ac": 100, "dc": 100, "error": None, "changed": False,
           "capped": False, "presets": list(CPU_PRESETS), "min": CPU_MIN}
    return {"enabled": True, "installed": True, "setup": SETUP, "gpu": g, "cpu": cpu, "capped": g["capped"],
            "last": None, "busy": None, "selftest": True}


def unavailable_view(snap, enabled):
    """The card when this Vantage has no caps (tests' cores): the GPU numbers only, nothing to press."""
    g = gpu_numbers(snap)
    g["capped"] = g["limit"] is not None and g["default"] is not None and abs(g["limit"] - g["default"]) > 1
    cpu = {"scheme": None, "ac": None, "dc": None, "error": None, "changed": False, "capped": False,
           "presets": list(CPU_PRESETS), "min": CPU_MIN}
    return {"enabled": bool(enabled), "installed": False, "setup": SETUP, "gpu": g, "cpu": cpu, "capped": g["capped"],
            "last": None, "busy": None, "selftest": False}
