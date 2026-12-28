"""Step 11: power & temperature caps (opt-in; each press runs the helper through a Windows admin prompt).

    python tests\\test_step11.py            everything (about 15 s: runs a copy of tools\\power-helper.ps1 about 15
                                            times, NOT elevated, against fake nvidia-smi and powercfg scripts)
    python tests\\test_step11.py --quick    without those runs (under 1 s)

Fakes only. Nothing here runs the real nvidia-smi or powercfg, anything elevated, or a UAC prompt: the helper copy
has its three paths pointed at a temp folder (checked before it runs), and the elevated launcher is replaced by a
fake that runs that copy as a normal process. No hardware or power setting changes. Settings files are in temp
folders, never in data\\.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from vantage import core, hotkeys, link, power, readers, settings, uiwin  # noqa: E402
import test_step7 as s7  # noqa: E402  (its fake readers)

QUICK = "--quick" in sys.argv
UI = os.path.join(ROOT, "vantage", "ui")
HELPER = os.path.join(ROOT, "tools", "power-helper.ps1")
SETUP = os.path.join(ROOT, "tools", "setup-vantage.ps1")
SCHEME = "381b4222-f694-41f0-9685-ff5bb260df2e"
OTHER = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
NOW = 1_800_000_000.0


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def code_lines(text):
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


QUERY_EN = f"""Power Scheme GUID: {SCHEME}  (Balanced)
  GUID Alias: SCHEME_BALANCED
  Subgroup GUID: 54533251-82be-4824-96c1-47b60b740d00  (Processor power management)
    GUID Alias: SUB_PROCESSOR
    Power Setting GUID: bc5038f7-23e0-4960-96da-33abaf5935ec  (Maximum processor state)
      GUID Alias: PROCTHROTTLEMAX
      Minimum Possible Setting: 0x00000000
      Maximum Possible Setting: 0x00000064
      Possible Settings increment: 0x00000001
      Possible Settings units: %
    Current AC Power Setting Index: 0x{{ac:08x}}
    Current DC Power Setting Index: 0x{{dc:08x}}
"""
QUERY_DE = QUERY_EN.replace("Current AC Power Setting Index", "Index der aktuellen Wechselstromeinstellung") \
    .replace("Current DC Power Setting Index", "Index der aktuellen Gleichstromeinstellung")


# ------------------------------------------------------------------ reading the plan
class TestParse(unittest.TestCase):
    def test_scheme(self):
        self.assertEqual(power.parse_scheme(f"Power Scheme GUID: {SCHEME.upper()}  (Balanced)"), SCHEME)
        self.assertIsNone(power.parse_scheme("nothing"))
        self.assertIsNone(power.parse_scheme(None))

    def test_state_any_language(self):
        for text in (QUERY_EN, QUERY_DE):
            self.assertEqual(power.parse_state(text.format(ac=99, dc=80)), (99, 80))
        self.assertIsNone(power.parse_state("0x00000064"), "two numbers are needed")
        self.assertIsNone(power.parse_state("0x00000000\n0x000001f4"), "not a percentage")

    def test_cpu_plan_reads_and_keeps(self):
        calls = []

        def run(args):
            calls.append(args)
            if args[0] == "/getactivescheme":
                return 0, f"Power Scheme GUID: {SCHEME}  (Balanced)"
            return 0, QUERY_EN.format(ac=100, dc=99)
        clock = [NOW]
        plan = power.CpuPlan(run=run, clock=lambda: clock[0])
        self.assertEqual(plan.read(), {"scheme": SCHEME, "ac": 100, "dc": 99, "error": None})
        self.assertEqual(calls[1], ["/query", SCHEME, "SUB_PROCESSOR", "PROCTHROTTLEMAX"])
        plan.read()
        self.assertEqual(len(calls), 2, "kept a few seconds")
        clock[0] += power.CPU_KEEP + 1
        plan.read()
        self.assertEqual(len(calls), 4)
        plan.forget()
        plan.read()
        self.assertEqual(len(calls), 6)
        only_reads = {a[0] for a in calls}
        self.assertEqual(only_reads, {"/getactivescheme", "/query"}, "Vantage itself only reads the plan")

    def test_cpu_plan_errors(self):
        plan = power.CpuPlan(run=lambda a: (1, "Access denied"))
        r = plan.read()
        self.assertEqual((r["ac"], r["dc"]), (None, None))
        self.assertIn("which power plan", r["error"])

        def broken(args):
            raise subprocess.TimeoutExpired("powercfg", 5)
        self.assertTrue(power.CpuPlan(run=broken).read()["error"])


# ------------------------------------------------------------------ checking a press
class TestCheck(unittest.TestCase):
    def setUp(self):
        self.snap = readers.demo_snapshot(NOW)  # 160 W now, default 250, range 100-250

    def test_values(self):
        self.assertEqual(power.check("gpu-limit", 160, self.snap), 160)
        self.assertEqual(power.check("gpu-limit", 199.6, self.snap), 200)
        self.assertEqual(power.check("cpu-max", 99, self.snap), 99)
        for action in ("gpu-reset", "cpu-reset", "reset-all"):
            self.assertIsNone(power.check(action, 123, self.snap))

    def test_refused(self):
        for action, value in (("gpu-limit", 99), ("gpu-limit", 251), ("gpu-limit", True), ("gpu-limit", "160"),
                              ("gpu-limit", float("nan")), ("cpu-max", 49), ("cpu-max", 101), ("fans", 50),
                              ("gpu-temp", 80), (None, None)):
            with self.assertRaises(ValueError, msg=(action, value)):
                power.check(action, value, self.snap)
        with self.assertRaises(ValueError):
            power.check("gpu-limit", 160, {})  # no GPU readings: the range isn't known

    def test_gpu_numbers_and_capped(self):
        self.assertEqual(power.gpu_numbers(self.snap), {"limit": 160.0, "default": 250.0, "min": 100.0, "max": 250.0, "none": False})
        self.assertTrue(power.demo_view(self.snap)["capped"])
        snap = readers.demo_snapshot(NOW)
        snap["gpu"]["latest"]["limit"] = 250.0
        self.assertFalse(power.demo_view(snap)["gpu"]["capped"])
        self.assertEqual(power.gpu_numbers(None)["limit"], None)


# ------------------------------------------------------------------ the elevated launcher (never run here)
class TestElevated(unittest.TestCase):
    def test_command_is_fixed_words(self):
        e = power.Elevated(helper=r"C:\Program Files\Vantage\power-helper.ps1")
        exe, args = e.command("gpu-limit", 160, "ab12")
        self.assertTrue(exe.lower().endswith(r"\system32\windowspowershell\v1.0\powershell.exe"))
        self.assertEqual(args, '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File '
                               '"C:\\Program Files\\Vantage\\power-helper.ps1" -Action gpu-limit -Id ab12 -Value 160')
        self.assertTrue(e.command("reset-all", None, "ff")[1].endswith("-Action reset-all -Id ff"))
        for bad in (("gpu-limit; calc", 1, "a"), ("gpu-limit", "160 -Action cpu-max", "a"), ("gpu-limit", 1.5, "a"),
                    ("gpu-limit", True, "a"), ("gpu-limit", 1, "a b"), ("gpu-limit", 1, "x" * 33)):
            with self.assertRaises(ValueError, msg=bad):
                e.command(*bad)

    def test_default_paths(self):
        self.assertTrue(power.HELPER.lower().endswith(r"\vantage\power-helper.ps1"))
        self.assertIn("program files", power.HELPER.lower())
        self.assertTrue(power.STATE.lower().endswith(r"\programdata\vantage\power.json"))
        self.assertTrue(power.POWERCFG.lower().endswith(r"\system32\powercfg.exe"))

    def test_only_power_py_elevates(self):
        for name in os.listdir(os.path.join(ROOT, "vantage")):
            if name.endswith(".py") and name != "power.py":
                src = read(os.path.join(ROOT, "vantage", name))
                for word in ("runas", "ShellExecuteEx", "power-helper"):
                    self.assertNotIn(word, src, name)
        src = read(os.path.join(ROOT, "vantage", "power.py"))
        self.assertEqual(src.count('lpVerb="runas"'), 1)
        self.assertEqual(src.count("self.launcher.run("), 1, "only a press runs it")


# ------------------------------------------------------------------ Power with a fake launcher
class FakeLauncher:
    def __init__(self, state_path, outcome=("ok", True, "done"), code=0, error=None):
        self.state_path, self.outcome, self.code, self.error = state_path, outcome, code, error
        self.calls = []

    def run(self, action, value, run_id, hwnd=0):
        self.calls.append((action, value, hwnd))
        if self.outcome:
            which, ok, message = self.outcome
            with open(self.state_path, "w", encoding="utf-8-sig") as f:  # as PowerShell 5 writes it, with a BOM
                json.dump({"saved": None, "last": {"id": run_id if which == "ok" else "other", "action": action,
                                                   "ok": ok, "message": message, "time": NOW}}, f)
        return self.code, self.error


class TestPower(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="vantage-step11-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.helper = os.path.join(self.dir, "power-helper.ps1")
        with open(self.helper, "w") as f:
            f.write("# stand-in: never run\n")
        self.state = os.path.join(self.dir, "power.json")
        self.reads = []

        def run(args):
            self.reads.append(args)
            return 0, f"Power Scheme GUID: {SCHEME}" if args[0] == "/getactivescheme" else QUERY_EN.format(ac=99, dc=99)
        self.cpu = power.CpuPlan(run=run)
        self.snap = readers.demo_snapshot(NOW)

    def make(self, **kw):
        launcher = FakeLauncher(self.state, **kw)
        return power.Power(helper=self.helper, state=self.state, cpu=self.cpu, launcher=launcher), launcher

    def test_view(self):
        p, _ = self.make()
        v = p.view(self.snap, enabled=False)
        self.assertEqual((v["enabled"], v["installed"], v["capped"], v["gpu"]["capped"]), (False, True, True, True))
        self.assertEqual(self.reads, [], "with the caps off the plan isn't read")
        v = p.view(self.snap, enabled=True)
        self.assertEqual((v["cpu"]["ac"], v["cpu"]["capped"], v["cpu"]["changed"]), (99, True, False))
        self.assertEqual(v["cpu"]["presets"], [100, 99, 90, 80])
        self.assertEqual(set(v), set(power.demo_view(self.snap)), "the demo has the real shape")
        self.assertEqual(set(v), set(power.unavailable_view(self.snap, True)))
        json.dumps(v)

    def test_apply_ok_and_its_outcome(self):
        p, launcher = self.make(outcome=("ok", True, "GPU power limit set to 160 W (was 250 W)."))
        r = p.apply("gpu-limit", 160.2, self.snap, hwnd=77)
        self.assertEqual(r, {"ok": True, "error": None, "message": "GPU power limit set to 160 W (was 250 W)."})
        self.assertEqual(launcher.calls, [("gpu-limit", 160, 77)])
        self.assertEqual(p.view(self.snap, True)["last"]["message"], "GPU power limit set to 160 W (was 250 W).")

    def test_apply_refused_before_any_prompt(self):
        p, launcher = self.make()
        self.assertFalse(p.apply("gpu-limit", 500, self.snap)["ok"])
        self.assertFalse(p.apply("fans", 1, self.snap)["ok"])
        os.remove(self.helper)
        r = p.apply("gpu-reset", None, self.snap)
        self.assertIn("isn't set up", r["error"])
        self.assertEqual(launcher.calls, [], "no admin prompt for a refused press")

    def test_reset_without_an_nvidia_card(self):
        p, launcher = self.make()
        self.snap["gpu"] = {"latest": None, "detail": {}, "error": "No graphics card found.", "all": [], "game": None}
        p.apply("reset-all", None, self.snap)
        self.assertEqual([call[0] for call in launcher.calls], ["cpu-reset"])
        self.assertFalse(p.apply("gpu-limit", 160, self.snap)["ok"])
        self.assertEqual(len(launcher.calls), 1)

    def test_said_no_failed_or_silent(self):
        p, _ = self.make(outcome=None, code=power.CANCELLED, error="You said no at the Windows admin prompt. Nothing was changed.")
        self.assertEqual(p.apply("reset-all", None, self.snap)["error"], "You said no at the Windows admin prompt. Nothing was changed.")
        p, _ = self.make(outcome=("ok", False, "nvidia-smi refused the power limit (Insufficient Permissions)."), code=1)
        r = p.apply("gpu-limit", 200, self.snap)
        self.assertEqual((r["ok"], r["error"]), (False, "nvidia-smi refused the power limit (Insufficient Permissions)."))
        p, _ = self.make(outcome=("stale", True, "an older press"), code=0)
        self.assertIn("did not report back", p.apply("cpu-max", 99, self.snap)["error"])

    def test_one_press_at_a_time(self):
        p, launcher = self.make()
        p.busy.acquire()
        try:
            self.assertIn("still waiting", p.apply("cpu-max", 99, self.snap)["error"])
        finally:
            p.busy.release()
        self.assertEqual(launcher.calls, [])

    def test_read_state_is_careful(self):
        for text in ("", "not json", "[]", '{"saved": {"scheme": 3, "ac": 1, "dc": 1}, "last": "x"}',
                     '{"saved": {"scheme": "a", "ac": true, "dc": 1}}'):
            with open(self.state, "w", encoding="utf-8") as f:
                f.write(text)
            self.assertEqual(power.read_state(self.state), {"saved": None, "last": None}, text)
        self.assertEqual(power.read_state(os.path.join(self.dir, "missing.json")), {"saved": None, "last": None})
        with open(self.state, "w", encoding="utf-8-sig") as f:
            json.dump({"saved": {"scheme": SCHEME, "ac": 100, "dc": 100}, "last": {"id": "a", "ok": True, "message": "m" * 999}}, f)
        st = power.read_state(self.state)
        self.assertEqual(st["saved"], {"scheme": SCHEME, "ac": 100, "dc": 100})
        self.assertEqual(len(st["last"]["message"]), 400)


# ------------------------------------------------------------------ the core and the Api
class FakePower:
    def __init__(self):
        self.applied = []

    def view(self, snap, enabled):
        return {"enabled": enabled, "fake": True}

    def apply(self, action, value, snap, hwnd=0):
        self.applied.append((action, value))
        return {"ok": True, "error": None, "message": "done"}


class TestCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vantage-step11-core-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "settings.json")

    def make(self, selftest=False, pw=None):
        c = core.Core(make_ui=lambda env: None, settings_path=self.path, selftest=selftest, readers=s7.FakeReaders(),
                      startup_folder=self.tmp, power=pw)
        self.addCleanup(c.link.close)
        return c

    def test_setting_is_opt_in(self):
        self.assertIs(settings.DEFAULTS["power_caps"], False)
        self.assertIn("power_caps", settings.BOOLS)
        self.assertIs(settings.check("power_caps", True), True)
        with self.assertRaises(ValueError):
            settings.check("power_caps", "yes")

    def test_apply_only_when_switched_on(self):
        pw = FakePower()
        c = self.make(pw=pw)
        r = c.handle("power_apply", ["gpu-limit", 160])
        self.assertEqual((r["ok"], r["error"], pw.applied), (False, "Switch on the caps first.", []))
        self.assertEqual(r["view"], {"enabled": False, "fake": True})
        self.assertTrue(c.handle("set_setting", ["power_caps", True])["ok"])
        r = c.handle("power_apply", ["gpu-limit", 160])
        self.assertEqual((r["ok"], r["message"], pw.applied), (True, "done", [("gpu-limit", 160)]))
        self.assertEqual(c.handle("power", []), {"enabled": True, "fake": True})
        self.assertNotIn("power_caps_applied", settings.load(self.path), "a press saves no setting")

    def test_selftest_and_no_power(self):
        c = self.make(selftest=True, pw=FakePower())
        self.assertIsNone(c.power, "the self-test core never has the caps")
        v = c.handle("power", [])
        self.assertTrue(v["selftest"] and v["capped"] and v["installed"])
        self.assertEqual(c.handle("power_apply", ["reset-all", None])["error"], "Not changed in the self-test.")
        c = self.make()
        c.handle("set_setting", ["power_caps", True])
        r = c.handle("power_apply", ["reset-all", None])
        self.assertEqual((r["ok"], r["view"]["installed"]), (False, False))
        json.dumps(r)

    def test_nothing_at_startup(self):
        src = read(os.path.join(ROOT, "vantage", "core.py"))
        self.assertEqual(src.count("self.power.apply("), 1)
        apply_at = src.index("def _power_apply")
        self.assertEqual([m.start() for m in re.finditer(r"self\.power\.apply\(", src)][0] > apply_at, True)
        self.assertEqual(src.count("_power_apply("), 2, "defined once, called once: from the power_apply request")
        main = read(os.path.join(ROOT, "vantage.py"))
        self.assertIn("power=Power()", main)
        self.assertNotIn("apply", main)

    def test_api(self):
        class Conn:
            made = []

            def __init__(self):
                self.calls, self.closed = [], False
                Conn.made.append(self)

            def call(self, name, *args):
                self.calls.append((name, args))
                return {"ok": True}

            def close(self):
                self.closed = True
        main = Conn()
        api = uiwin.Api(main, own_link=Conn)
        api.power()
        self.assertEqual(main.calls, [("power", ())])
        api.power_apply("gpu-limit", 160)
        own = Conn.made[-1]
        self.assertEqual((own.calls, own.closed), ([("power_apply", ("gpu-limit", 160))], True),
                         "a press waits on a connection of its own")
        for bad in (("gpu-limit", "160"), ("fans", 50), ("gpu-limit", True), (None, None)):
            self.assertFalse(api.power_apply(*bad)["ok"])
        self.assertEqual(len(Conn.made), 2)

        def unreachable():
            raise link.LinkError("no")
        self.assertFalse(uiwin.Api(main, own_link=unreachable).power_apply("reset-all")["ok"])

    def test_build_step(self):
        self.assertGreaterEqual(hotkeys.BUILD_STEP, 11)
        self.assertEqual(hotkeys.ACTIVE, ("window", "overlay", "mini"))


# ------------------------------------------------------------------ the helper itself, run as a copy with fakes
FAKE_NVSMI = r"""
$state = Join-Path $PSScriptRoot 'gpu.json'
$g = Get-Content -LiteralPath $state -Raw | ConvertFrom-Json
Add-Content -LiteralPath (Join-Path $PSScriptRoot 'calls.txt') ('nvidia-smi ' + ($args -join ' '))
$inv = [Globalization.CultureInfo]::InvariantCulture
if ($args -contains '-pl') {
    if ($g.refuse) { 'Insufficient Permissions'; exit 4 }
    $g.limit = [double]::Parse($args[[array]::IndexOf($args, '-pl') + 1], $inv)
    $g | ConvertTo-Json | Set-Content -LiteralPath $state
    "Power limit for GPU 00000000:01:00.0 was set to $($g.limit) W."
    exit 0
}
if ("$($args[0])" -like '--query-gpu=*') {
    [string]::Format($inv, '{0:F2}, {1:F2}, {2:F2}, {3:F2}', $g.limit, $g.default, $g.min, $g.max)
    exit 0
}
'unknown'
exit 9
"""
FAKE_POWERCFG = r"""
$state = Join-Path $PSScriptRoot 'plan.json'
$p = Get-Content -LiteralPath $state -Raw | ConvertFrom-Json
Add-Content -LiteralPath (Join-Path $PSScriptRoot 'calls.txt') ('powercfg ' + ($args -join ' '))
switch ($args[0]) {
    '/getactivescheme' { "Power Scheme GUID: $($p.active)  (Balanced)"; exit 0 }
    '/query' {
        $v = $p.($args[1])
        "Power Setting GUID: bc5038f7-23e0-4960-96da-33abaf5935ec  (Maximum processor state)"
        '      Minimum Possible Setting: 0x00000000'
        '      Maximum Possible Setting: 0x00000064'
        '      Possible Settings increment: 0x00000001'
        '    Current AC Power Setting Index: 0x{0:x8}' -f [int]$v.ac
        '    Current DC Power Setting Index: 0x{0:x8}' -f [int]$v.dc
        exit 0
    }
    '/setacvalueindex' { $p.($args[1]).ac = [int]$args[4]; $p | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $state; exit 0 }
    '/setdcvalueindex' { $p.($args[1]).dc = [int]$args[4]; $p | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $state; exit 0 }
    '/setactive' { exit 0 }
}
exit 9
"""


@unittest.skipIf(QUICK, "--quick")
class TestHelperScript(unittest.TestCase):
    """tools\\power-helper.ps1 from a copy whose nvidia-smi, powercfg and data folder are fakes in a temp folder."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="vantage-step11-ps-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.data = os.path.join(self.dir, "data")
        os.makedirs(self.data)
        nvsmi, pcfg = os.path.join(self.dir, "nvidia-smi.ps1"), os.path.join(self.dir, "powercfg.ps1")
        for path, text in ((nvsmi, FAKE_NVSMI), (pcfg, FAKE_POWERCFG)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        script = read(HELPER)
        swaps = {'$NVSMI = "$env:SystemRoot\\System32\\nvidia-smi.exe"': f"$NVSMI = '{nvsmi}'",
                 '$POWERCFG = "$env:SystemRoot\\System32\\powercfg.exe"': f"$POWERCFG = '{pcfg}'",
                 '$DATA = "$env:ProgramData\\Vantage"': f"$DATA = '{self.data}'"}
        for old, new in swaps.items():
            self.assertEqual(script.count(old), 1, old)
            script = script.replace(old, new)
        self.assertNotIn("System32\\nvidia-smi", script)
        self.assertNotIn("System32\\powercfg", script)
        self.script = os.path.join(self.dir, "power-helper.ps1")
        with open(self.script, "w", encoding="utf-8-sig") as f:
            f.write(script)
        self.gpu(limit=250.0)
        self.plan()

    def gpu(self, **values):
        g = {"limit": 250.0, "default": 250.0, "min": 100.0, "max": 250.0, "refuse": False}
        g.update(values)
        with open(os.path.join(self.dir, "gpu.json"), "w") as f:
            json.dump(g, f)

    def plan(self, active=SCHEME, ac=100, dc=100):
        with open(os.path.join(self.dir, "plan.json"), "w") as f:
            json.dump({"active": active, SCHEME: {"ac": ac, "dc": dc}, OTHER: {"ac": 100, "dc": 100}}, f)

    def run_helper(self, *args):
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                               self.script] + list(args), capture_output=True, text=True, timeout=60,
                              creationflags=0x08000000)
        return done.returncode

    def state(self):
        return power.read_state(os.path.join(self.data, "power.json"))

    def now(self):
        with open(os.path.join(self.dir, "gpu.json")) as f:
            g = json.load(f)
        with open(os.path.join(self.dir, "plan.json")) as f:
            p = json.load(f)
        return g["limit"], p[SCHEME]["ac"], p[SCHEME]["dc"]

    def calls(self):
        try:
            with open(os.path.join(self.dir, "calls.txt")) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def test_gpu_limit_set_checked_and_read_back(self):
        self.assertEqual(self.run_helper("-Action", "gpu-limit", "-Value", "160", "-Id", "a1"), 0)
        self.assertEqual(self.now()[0], 160.0)
        last = self.state()["last"]
        self.assertEqual((last["id"], last["ok"]), ("a1", True))
        self.assertEqual(last["message"], "GPU power limit set to 160 W (was 250 W).")
        self.assertIn("nvidia-smi -i 0 -pl 160", self.calls())
        self.assertEqual(self.run_helper("-Action", "gpu-reset", "-Id", "a2"), 0)
        self.assertEqual(self.now()[0], 250.0)
        self.assertEqual(self.state()["last"]["message"], "GPU power limit back to its default, 250 W.")

    def test_gpu_limit_outside_the_range_changes_nothing(self):
        for value in ("99", "400", "abc"):
            self.assertEqual(self.run_helper("-Action", "gpu-limit", "-Value", value, "-Id", "b1"), 1, value)
            self.assertFalse(self.state()["last"]["ok"])
            self.assertIn("Nothing was changed", self.state()["last"]["message"])
        self.assertFalse([c for c in self.calls() if "-pl" in c])
        self.assertEqual(self.now()[0], 250.0)

    def test_cpu_max_saves_old_values_once_and_reset_restores(self):
        self.plan(ac=100, dc=90)
        self.assertEqual(self.run_helper("-Action", "cpu-max", "-Value", "99", "-Id", "c1"), 0)
        self.assertEqual(self.now()[1:], (99, 99))
        self.assertEqual(self.state()["saved"], {"scheme": SCHEME, "ac": 100, "dc": 90})
        self.assertEqual(self.run_helper("-Action", "cpu-max", "-Value", "80", "-Id", "c2"), 0)
        self.assertEqual(self.now()[1:], (80, 80))
        self.assertEqual(self.state()["saved"], {"scheme": SCHEME, "ac": 100, "dc": 90}, "the first values are kept")
        self.assertIn(f"powercfg /setactive {SCHEME}", self.calls())
        self.assertEqual(self.run_helper("-Action", "cpu-reset", "-Id", "c3"), 0)
        self.assertEqual(self.now()[1:], (100, 90), "put back exactly")
        self.assertIsNone(self.state()["saved"])
        self.assertEqual(self.run_helper("-Action", "cpu-reset", "-Id", "c4"), 0)
        self.assertIn("left as it is", self.state()["last"]["message"])
        verbs = {c.split()[1] for c in self.calls() if c.startswith("powercfg")}
        self.assertEqual(verbs, {"/getactivescheme", "/query", "/setacvalueindex", "/setdcvalueindex", "/setactive"})
        for c in self.calls():
            if c.startswith("powercfg /set") and "/setactive" not in c:
                self.assertIn(f"{SCHEME} SUB_PROCESSOR PROCTHROTTLEMAX", c, "only the maximum processor state")

    def test_cpu_refusals(self):
        self.assertEqual(self.run_helper("-Action", "cpu-max", "-Value", "30", "-Id", "d1"), 1)
        self.plan(ac=100, dc=100)
        self.run_helper("-Action", "cpu-max", "-Value", "90", "-Id", "d2")
        self.plan(active=OTHER, ac=90, dc=90)  # the user switched plans since
        self.assertEqual(self.run_helper("-Action", "cpu-max", "-Value", "80", "-Id", "d3"), 1)
        self.assertIn("Another power plan", self.state()["last"]["message"])
        self.assertFalse([c for c in self.calls() if f"/setacvalueindex {OTHER}" in c], "the other plan is never touched")

    def test_reset_all_does_the_cpu_even_if_the_gpu_fails(self):
        self.plan(ac=100, dc=100)
        self.run_helper("-Action", "cpu-max", "-Value", "99", "-Id", "e1")
        self.gpu(limit=160.0, refuse=True)
        self.assertEqual(self.run_helper("-Action", "reset-all", "-Id", "e2"), 1)
        last = self.state()["last"]
        self.assertFalse(last["ok"])
        self.assertIn("refused the power limit", last["message"])
        self.assertIn("back to 100 % plugged in", last["message"])
        self.assertEqual(self.now(), (160.0, 100, 100))

    def test_bad_calls(self):
        self.assertEqual(self.run_helper(), 2)
        self.assertNotEqual(self.run_helper("-Action", "fans", "-Id", "f1"), 0)
        self.assertNotEqual(self.run_helper("-Action", "gpu-reset", "-Id", "x; calc"), 0)
        self.assertEqual(self.calls(), [], "nothing was run")
        self.assertFalse(os.path.exists(os.path.join(self.data, "power.json")))

    def test_python_side_end_to_end(self):
        """Power.apply with a launcher that runs the helper copy as a normal process (instead of elevated)."""
        test = self

        class Launcher:
            def run(self, action, value, run_id, hwnd=0):
                args = ["-Action", action, "-Id", run_id] + ([] if value is None else ["-Value", str(value)])
                return test.run_helper(*args), None
        p = power.Power(helper=self.script, state=os.path.join(self.data, "power.json"),
                        cpu=power.CpuPlan(run=lambda a: (0, "")), launcher=Launcher())
        snap = readers.demo_snapshot(NOW)
        r = p.apply("gpu-limit", 200, snap)
        self.assertEqual(r, {"ok": True, "error": None, "message": "GPU power limit set to 200 W (was 250 W)."})
        r = p.apply("reset-all", None, snap)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.now(), (250.0, 100, 100))


# ------------------------------------------------------------------ the scripts' rules
class TestScripts(unittest.TestCase):
    def setUp(self):
        self.helper, self.setup = read(HELPER), read(SETUP)

    def test_helper_changes_only_the_two_things(self):
        code = code_lines(self.helper)
        self.assertIn("ValidateSet('gpu-limit', 'gpu-reset', 'cpu-max', 'cpu-reset', 'reset-all')", code)
        self.assertEqual(len(re.findall(r"& \$NVSMI -i 0 -pl ", code)), 1)
        self.assertEqual(len(re.findall(r"& \$NVSMI", code)), 2, "the one query and the one -pl")
        for word in ("-lgc", "-lmc", "-ac ", "-gtt", "-rgc", "--persistence", "-pm ", "/change", "/setacvalueindex $scheme $SUB $MAXSTATE"):
            if word == "/setacvalueindex $scheme $SUB $MAXSTATE":
                self.assertIn(word, code)
            else:
                self.assertNotIn(word, code)
        self.assertEqual(set(re.findall(r"& \$POWERCFG (/\w+)", code)),
                         {"/getactivescheme", "/query", "/setacvalueindex", "/setdcvalueindex", "/setactive"})
        for word in ("Invoke-WebRequest", "Start-Process", "Set-ItemProperty", "reg add", "Remove-Item", "http"):
            self.assertNotIn(word, code)
        self.assertIn("$CPU_MIN = 50", code)
        self.assertEqual(power.CPU_MIN, 50)

    def test_no_case_insensitive_variable_clash(self):
        names = set(re.findall(r"\$([A-Za-z_][A-Za-z0-9_]*)", code_lines(self.helper)))
        lower = {}
        for n in names:
            lower.setdefault(n.lower(), set()).add(n)
        self.assertEqual({k: v for k, v in lower.items() if len(v) > 1}, {})

    def test_setup_installs_and_removes_it(self):
        self.assertIn("'fps-reader.ps1', $PRESENTMON, 'power-helper.ps1'", self.setup)
        self.assertIn("'power.json', 'power.json.tmp'", self.setup)
        self.assertIn("$powerHelper = Join-Path $PSScriptRoot 'power-helper.ps1'", self.setup)
        self.assertIn("+ $presentMonPath + $powerHelper", self.setup)
        remove = self.setup[self.setup.index("if ($Remove) {"):self.setup.index("$identity =")]
        self.assertLess(remove.index("& $helper -Action reset-all"), remove.index("Remove-Item"), "caps undone first")
        self.assertNotRegex(code_lines(self.setup), r"nvidia-smi|powercfg")

    def test_gpu_py_still_only_gets(self):
        src = read(os.path.join(ROOT, "vantage", "gpu.py"))
        called = set(re.findall(r'"(nvml\w+)"', src)) | set(re.findall(r"\.(nvml\w+)\(", src))
        self.assertTrue(called)
        self.assertEqual(sorted(n for n in called if "Get" not in n and n not in ("nvmlInit_v2", "nvmlShutdown")), [])


# ------------------------------------------------------------------ the page
class TestPage(unittest.TestCase):
    def setUp(self):
        self.html, self.js = read(os.path.join(UI, "index.html")), read(os.path.join(UI, "app.js"))
        a = self.html.index('id="pw-card"')
        self.card = self.html[a:self.html.index('<div class="card"><h3>About', a)]

    def test_card_is_live_and_like_the_mockup(self):
        self.assertNotIn('class="card disabled"', self.html, "no disabled preview card is left")
        self.assertNotIn("step 11", self.card)
        for text in ("Power &amp; temperature caps", "opt-in · needs admin", "GPU power limit", "CPU maximum state",
                     "Reset everything to default", "Only changes when you press Apply, with a Windows admin prompt. Resets at reboot.",
                     'data-key="power_caps"', ">Capped<"):
            self.assertIn(text, self.card, text)
        for id_ in ("pw-capped", "pw-tag", "pw-body", "pw-setup", "pw-gpu", "pw-gpu-v", "pw-gpu-note", "pw-gpu-presets",
                    "pw-gpu-apply", "pw-cpu", "pw-cpu-note", "pw-cpu-apply", "pw-reset", "pw-last"):
            self.assertIn(f'id="{id_}"', self.card, id_)

    def test_every_id_and_call_exists(self):
        ids = set(re.findall(r'\bid="([\w-]+)"', self.html))
        used = set(re.findall(r'\$\("([\w-]+)"\)', self.js)) | set(re.findall(r'getElementById\("([\w-]+)"\)', self.js))
        self.assertEqual(sorted(used - ids), [])
        called = set(re.findall(r"\bapi\.(\w+)\(", self.js))
        self.assertLessEqual({"power", "power_apply"}, called)
        self.assertEqual(sorted(called - {n for n in dir(uiwin.Api) if not n.startswith("_")}), [])

    def test_only_a_click_applies(self):
        self.assertEqual(len(re.findall(r"api\.power_apply\(", self.js)), 1)
        press = self.js[self.js.index("async function pressPower("):]
        press = press[:press.index("\n}\n")]
        self.assertIn("api.power_apply(action, value)", press)
        callers = re.findall(r"pressPower\(([^)]*)\)", self.js.replace(press, ""))
        self.assertEqual(sorted(callers), sorted(['"gpu-limit", PW.gpu', '"cpu-max", PW.cpu', '"reset-all", null']))
        setup = self.js[self.js.index("function setupPower("):]
        setup = setup[:setup.index("\n}\n")]
        self.assertEqual(setup.count('addEventListener("click", () => pressPower('), 3, "each from a button's click")

    def test_selftest_checks_the_card(self):
        self.assertIn('pwShown.presets.join("|") === "160 W|200 W|250 W (default)"', self.js)
        self.assertIn("toggles.length === 8", self.js)


class TestReadOnly(unittest.TestCase):
    def test_no_hardware_words_outside_power(self):
        for name in ("core.py", "uiwin.py", "readers.py", "settings.py", "store.py", "history.py", "games.py"):
            src = read(os.path.join(ROOT, "vantage", name))
            for word in ("nvidia-smi", "powercfg", "runas"):
                self.assertNotIn(word, src, name)
        self.assertNotRegex(read(os.path.join(UI, "app.js")), r"https?://")


if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--quick"]
    unittest.main(argv=argv, verbosity=1)
