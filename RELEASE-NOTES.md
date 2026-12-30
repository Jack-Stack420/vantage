# Vantage 0.24.0: release notes

Vantage now runs on **Windows and Linux**, with a download for each.

## Install on Windows
1. Download **`Vantage-0.24.0-windows.zip`**.
2. Right-click the zip > **Extract All** > **Extract**.
3. Open the extracted folder, then the `Vantage-0.24.0` folder in it.
4. Double-click **`Vantage.exe`**.

If Windows says "Windows protected your PC": click **More info**, then **Run anyway**. Vantage isn't code signed, so Windows doesn't
know it yet. With Windows 11's Smart App Control on, it may be blocked with no such choice.

CPU / board temperatures, fans and FPS need an optional one-time admin setup: see `READ ME FIRST.txt` in the download or README.md.
Everything else works without it.

## Install on Linux
For Ubuntu 24.04. Download **`Vantage-0.24.0-linux.deb`** and, in a terminal in the folder it is in:

```bash
sudo apt install ./Vantage-0.24.0-linux.deb
```
Or right-click the file > **Open With** > **App Center** > **Install** (a double-click can open Archive Manager instead). Then open Vantage from the
apps menu. README.md lists the systems that work, are untested or don't work.

## New in 0.24.0
- **Linux**: the same Vantage, in its own download. What isn't there yet: drive health, temperatures in the tray, starting with the system, power caps.
- Both systems now come from one codebase, so drives, graphics cards and names work the same on each.
- Windows: mainboard and AMD / Intel graphics names are tidied. Everything else works as before.
- Linux: a battery card on laptops and `vantage --graphics` for bug reports.

## Also new since 0.18.0 (Windows)
- Drives in order, the main one first, with clear names, and their space in plain words (0.20.0 and 0.20.1).
- AMD and Intel graphics, more than one graphics card, a battery on laptops (0.19.0).

The full list of changes is in `CHANGELOG.md`. `Vantage-0.24.0.zip` is the source, for running Vantage with your own Python 3.15.

## Updating from an older version
Linux: install the new .deb over the old one; settings and history stay. Windows:

Quit the old Vantage first (tray icon > Quit), then copy your old `data` folder (settings and history) into the new folder. If Start
with Windows was on, switch it off in the old version first and on again in the new one. The admin setup doesn't need to be run again.

## Known limits
- Not yet tried on a real computer: AMD and Intel graphics on Windows; NVIDIA, Intel and separate AMD cards on Linux. The GPU power cap needs an NVIDIA card.
- True exclusive fullscreen covers the overlay (borderless and windowed games don't).
- Tested on Windows 11 at 100 % display scaling; higher scaling and Windows 10 are less tested.
- Linux: FPS needs MangoHud, which loads into the game; games with anti-cheat may object to it.
- Windows: some anti-cheat systems have not been tried with the FPS reader (it only listens to Windows' own frame events).

## Check the download
The release page on GitHub shows each zip's SHA256 checksum. In PowerShell: `Get-FileHash .\Vantage-0.24.0-windows.zip`.
