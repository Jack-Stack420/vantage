# Vantage 0.17.2: release notes

A small release: only the way the release zip is built has changed, Vantage itself looks and works the same as 0.17.1. The full
list of changes is in `CHANGELOG.md`.

## New in 0.17.2
- The release zip's file times are always the commit's time in UTC, whatever PC builds it, and the build script checks this.
- A new test for the zip: UTC times, only the files meant to be in it, and nothing personal.

Updating from 0.17.1 is optional. To update: quit Vantage (tray icon > Quit), unpack this zip and copy your old `data` folder
(settings and history) into the new one. The admin setup doesn't need to be run again.

## What Vantage is
A Windows system monitor built for gaming: live FPS with 1% lows and frame times, an in-game overlay, temperatures, fans,
memory, drives, network, sensor history, drive health, alerts, a mini panel and tray temperatures, in 11 themes. It only reads,
injects nothing into games and uses no network.

## In the first public release (0.17.0 and 0.17.1)
- MIT licence and third-party notices.
- A README for new users: requirements, install, the one-time admin setup explained step by step, uninstall, how to report bugs.
- This zip, built from a commit with only what is needed to run Vantage.
- The power caps' setup hint shows the right command wherever Vantage was unpacked.
- README screenshots, from made-up demo readings.
- The sensor reader runs once a second on its own clock, without looking for another program's reader.

## Install in short
1. Install Python 3.15, then `python -m pip install --user pywebview pywin32 psutil`.
2. Unpack this zip into a folder you own (for example `C:\Apps\Vantage`, not `C:\Program Files`).
3. Double-click `Start Vantage.bat`.
4. Optional, for CPU / board temperatures, fans and FPS: install LibreHardwareMonitor and PawnIO, download PresentMon 2.6.1
   into `tools\presentmon\`, and run `tools\setup-vantage.ps1` once in an admin PowerShell. README.md explains each step.

## Known limits
- GPU readings and the GPU power cap need an NVIDIA card.
- True exclusive fullscreen covers the overlay (borderless and windowed games don't).
- Tested on Windows 11 with Python 3.15 at 100 % display scaling; higher scaling and Windows 10 are less tested.
- Some anti-cheat systems have not been tried with the FPS reader (it only listens to Windows' own frame events).
- PresentMon, LibreHardwareMonitor and PawnIO are not included; you download them from their makers.

## Check the download
The release page on GitHub shows the zip's SHA256 checksum. In PowerShell: `Get-FileHash .\Vantage-0.17.2.zip`.
