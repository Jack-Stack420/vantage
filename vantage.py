"""Vantage: start here.

    python vantage.py              open Vantage (or show the one already running)
    python vantage.py --tray       start in the notification area, no window (Start with Windows uses this)
    python vantage.py --selftest   open the window, check every screen, close; changes nothing
    python vantage.py --readings   print what the readers see now (about 2 s); starts no task, changes nothing
    python vantage.py --graphics   print what the drivers and Windows say about every graphics card (about 6 s), to send with
                                   a report about wrong or missing readings; reads only
    python vantage.py --cost [s]   watch the running Vantage's own CPU and memory for s seconds (default 60), by
                                   part; read only, saved in data\\logs\\cost-<time>.txt
    python vantage.py --ui         the window process; the core starts it, not you

The packaged Vantage.exe (tools\\build-exe.py) takes the same words; add  | Out-Host  in PowerShell to see what it prints.
On Linux --toggle shows or hides the window of the running Vantage, --toggle overlay and --toggle mini those (GNOME's hotkeys run
them), --panels is the process with both, and logs go in ~/.local/state/vantage (vantage/linux). The installed package has the command
`vantage` for all this, and --uninstall, which asks first and then removes it (--forget is a part of that).
"""
import sys


def _quietly(module):
    try:
        __import__(module)
    except Exception:
        pass


def main(argv):
    if "--ui" in argv:
        # pywebview's plain Python modules are read while .NET starts (which lets other threads run). Whatever goes wrong
        # here goes wrong again in uiwin.problem(), which says so.
        import threading
        threading.Thread(target=_quietly, args=("webview",), daemon=True).start()
        if sys.platform == "win32":
            _quietly("clr")
        from vantage import uiwin
        return uiwin.run(selftest="--selftest" in argv)

    if "--cost" in argv:
        from vantage import cost
        try:
            seconds = cost.seconds_arg(argv)
        except ValueError:
            print("usage: python vantage.py --cost [seconds, 10-600]")
            return 2
        return cost.run(seconds)

    if "--readings" in argv:
        from vantage.readers import print_readings
        return print_readings()

    if "--graphics" in argv:
        if sys.platform.startswith("linux"):
            from vantage.linux.gpus import report
        else:
            from vantage.cards import report
        print("\n".join(report()))
        return 0

    if "--selftest" in argv:
        from vantage import uiwin
        from vantage.core import run_selftest
        why = uiwin.problem()
        if why:
            print("FAIL:", why)
            return 1
        report, code, output = run_selftest()
        ok = bool(report) and report.get("ok") and code == 0
        from vantage import FROZEN
        if FROZEN:  # also that everything Vantage loads only when needed is in the package
            from vantage import packaged
            missing = packaged.problems()
            print("package complete" if not missing else "package: " + "; ".join(missing))
            ok = ok and not missing
        from vantage import LAUNCHER
        if LAUNCHER:  # the same for the Linux package
            from vantage.linux import package
            missing = package.problems()
            print("package complete" if not missing else "package: " + "; ".join(missing))
            ok = ok and not missing
        if report:
            for line in report.get("lines", []):
                print(line)
            for error in report.get("errors", []):
                print("page error:", error)
        else:
            print("no report from the page")
        if output.strip():
            print("window process output:\n" + output.strip())
        print(f"window process exit code {code}")
        print("SELFTEST", "PASS" if ok else "FAIL")
        return 0 if ok else 1

    if sys.platform.startswith("linux"):
        if "--panels" in argv:  # the overlay and the mini panel; the core starts it, not you
            from vantage.linux import panelwin
            return panelwin.run()
        if "--uninstall" in argv or "--forget" in argv:
            from vantage.linux import package
            return package.forget() if "--forget" in argv else package.uninstall()
        from vantage.linux import app
        return app.run(argv)

    from vantage import instance
    handle, run_it = instance.claim()
    if not run_it:
        return 0  # the running one was asked to show its window
    server = window = None
    if "--tray" not in argv:  # the window process takes the longest: start it first, it waits for the core's answer
        import os
        from vantage import link, uiproc
        server = link.Server(None)
        window = uiproc.launch(dict(os.environ, **server.env()))
    from vantage import settings, winstyle
    from vantage.core import Core, UiProcess
    from vantage.readers import Readers
    from vantage.sensors import SensorSwitch
    from vantage.tray import Tray
    winstyle.set_app_id()
    values = settings.load()
    tray = Tray(theme=settings.clean(values)["theme"])
    tray.start()
    from vantage import drives, startup, store
    switch = SensorSwitch()  # off until Readers.start() switches it on (if the "sensors" setting is on)
    try:
        days = max(1, int(values.get("history_days", store.DAYS)))
    except (TypeError, ValueError):
        days = store.DAYS
    recorder = store.Recorder(store.Store(store.PATH, days=days))
    sensors_on = settings.clean(values)["sensors"]
    from vantage.games import GameWatcher
    from vantage.minipanel import MiniPanel
    from vantage.overlay import Overlay
    from vantage.power import Power

    def make_games(settings_fn, readings_fn):
        return GameWatcher(store=recorder.store, settings=settings_fn, readings=readings_fn)
    Core(tray=tray, readers=Readers(switch=switch, recorder=recorder, sensors_on=sensors_on,
                                    register=drives.Register(drives.PATH)),
         make_mini=MiniPanel, make_games=make_games, make_overlay=Overlay,
         power=Power(), icon_places=startup.icon_places(), server=server,
         first_ui=UiProcess(proc=window) if window else None).run(show="--tray" not in argv)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
