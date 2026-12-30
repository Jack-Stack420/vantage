# Vantage 0.20.1: release notes

Vantage now shows your **drives in order, the main one first**, with clear names, the same on every screen.

## Install
1. Download **`Vantage-0.20.1-windows.zip`**.
2. Right-click the zip > **Extract All** > **Extract**.
3. Open the extracted folder, then the `Vantage-0.20.1` folder in it.
4. Double-click **`Vantage.exe`**.

If Windows says "Windows protected your PC": click **More info**, then **Run anyway**. Vantage isn't code signed, so Windows doesn't
know it yet. With Windows 11's Smart App Control on, it may be blocked with no such choice.

CPU / board temperatures, fans and FPS need an optional one-time admin setup: see `READ ME FIRST.txt` in the download or README.md.
Everything else works without it.

## New in 0.20.1
- A small partition shows its space in MB, not "0 of 0 GB", and a line says when a drive's letters cover only a small part of it.
- When a drive's space can't be read, or it has no letter, Vantage says so in words.

## New in 0.20.0
- The main drive is the one the running Windows is on; an old Windows on another drive doesn't count. Then the other drives inside the
  computer (NVMe, SATA SSD, hard drive), then USB drives.
- Names such as "Main drive (C:) · SSD", with brand, model and size under them, also in alerts.
- The order corrects itself when a drive is added, removed or swapped, and each drive keeps its own history and alerts.

## Also new since 0.18.0
- AMD and Intel graphics, more than one graphics card, a battery on laptops (0.19.0). **Tested only with made-up readings so far**: if
  something is wrong or missing, please open an issue with what `.\Vantage.exe --graphics | Out-Host` prints.

The full list of changes is in `CHANGELOG.md`. `Vantage-0.20.1.zip` is the source, for running Vantage with your own Python 3.15.

## Updating from an older version
Quit the old Vantage first (tray icon > Quit), then copy your old `data` folder (settings and history) into the new folder. If Start
with Windows was on, switch it off in the old version first and on again in the new one. The admin setup doesn't need to be run again.

## Known limits
- AMD and Intel graphics are not yet tried on a real computer. The GPU power cap needs an NVIDIA card.
- True exclusive fullscreen covers the overlay (borderless and windowed games don't).
- Tested on Windows 11 at 100 % display scaling; higher scaling and Windows 10 are less tested.
- Some anti-cheat systems have not been tried with the FPS reader (it only listens to Windows' own frame events).

## Check the download
The release page on GitHub shows each zip's SHA256 checksum. In PowerShell: `Get-FileHash .\Vantage-0.20.1-windows.zip`.
