# Vantage 0.19.0: release notes

Vantage now reads **AMD and Intel graphics** as well as NVIDIA, and shows only what your computer has.

## Install
1. Download **`Vantage-0.19.0-windows.zip`**.
2. Right-click the zip > **Extract All** > **Extract**.
3. Open the extracted folder, then the `Vantage-0.19.0` folder in it.
4. Double-click **`Vantage.exe`**.

If Windows says "Windows protected your PC": click **More info**, then **Run anyway**. Vantage isn't code signed, so Windows doesn't
know it yet. With Windows 11's Smart App Control on, it may be blocked with no such choice.

CPU / board temperatures, fans and FPS need an optional one-time admin setup: see `READ ME FIRST.txt` in the download or README.md.
Everything else works without it.

## New in 0.19.0
- AMD and Intel graphics, separate and built into the processor, through the driver you already have. **Tested only with made-up
  readings so far**: if something is wrong or missing, please open an issue with what `.\Vantage.exe --graphics | Out-Host` prints.
- More than one graphics card: all are shown, and a game's numbers come from the card it draws with.
- No GPU card without a graphics card, a battery on laptops, and a reason wherever a reading is missing.

The full list of changes is in `CHANGELOG.md`. `Vantage-0.19.0.zip` is the source, for running Vantage with your own Python 3.15.

## Updating from an older version
Quit the old Vantage first (tray icon > Quit), then copy your old `data` folder (settings and history) into the new folder. If Start
with Windows was on, switch it off in the old version first and on again in the new one. The admin setup doesn't need to be run again.

## Known limits
- AMD and Intel graphics are not yet tried on a real computer. The GPU power cap needs an NVIDIA card.
- True exclusive fullscreen covers the overlay (borderless and windowed games don't).
- Tested on Windows 11 at 100 % display scaling; higher scaling and Windows 10 are less tested.
- Some anti-cheat systems have not been tried with the FPS reader (it only listens to Windows' own frame events).

## Check the download
The release page on GitHub shows each zip's SHA256 checksum. In PowerShell: `Get-FileHash .\Vantage-0.19.0-windows.zip`.
