# Vantage

A system monitor for Windows and Linux, built for gaming, that also works as an everyday monitor.

Vantage shows live FPS with 1% lows and frame times, a small in-game overlay, CPU / GPU / board / drive temperatures, fans,
memory, drives, network, a sensor history and drive health, in a dark window with a purple accent (or one of ten other
themes). It only reads: it never injects anything into a game (on Linux, FPS can come from MangoHud, a separate program that
does; it is off unless you switch it on), never overclocks, and never sends anything over the network.

**[Install on Windows](#install-on-windows)** · **[Install on Linux](#install-on-linux)** (each has its own download)

[![Looping preview of the Vantage promo video: the in-game overlay over a demo game, the Overview screen, why the GPU is slowing down, and a few of the 11 themes](https://raw.githubusercontent.com/Jack-Stack420/vantage/main/docs/vantage-promo-preview.webp)](https://youtu.be/i_E2KSm-R0Y)

[Watch the 30-second video (with sound)](https://youtu.be/i_E2KSm-R0Y)

## Install on Windows
1. Download **`Vantage-0.24.0-windows.zip`** from the
   **[Releases page](https://github.com/Jack-Stack420/vantage/releases/latest)**.
2. Right-click the zip > **Extract All** > **Extract**.
3. Open the extracted folder, then the `Vantage-0.24.0` folder in it.
4. Double-click **`Vantage.exe`**. Done: no Python, no installer.

**Windows says "Windows protected your PC"?** Click **More info**, then **Run anyway**. Windows shows this because Vantage isn't
code signed; do this only with the zip from the Releases page above.

CPU temperatures, fans and FPS on Windows need an optional [one-time admin setup](#one-time-admin-setup-temperatures-fans-and-fps). Everything
else works right away.

![The Overview screen: CPU, GPU, memory and FPS cards, temperatures, fans, drives and network](docs/screenshots/overview.png)

![The Overlay screen: the in-game overlay's corner, contents, size and background, with a preview over a game scene](docs/screenshots/overlay.png)

*Both screenshots show the self-test's made-up demo readings, on Windows.*

## Install on Linux
Download **`Vantage-0.24.0-linux.deb`** from the **[Releases page](https://github.com/Jack-Stack420/vantage/releases/latest)**.

**In a terminal** (the surest way). Go to the folder the file is in, then install it; Ubuntu fetches what is missing by itself:

```bash
cd ~/Downloads
```
```bash
sudo apt install ./Vantage-0.24.0-linux.deb
```

**Or with clicks**: right-click the file > **Open With** > **App Center** > **Install**, and type your password. Don't double-click it: on
Ubuntu 24.04 that can open Archive Manager, which only shows what is inside.

Then open **Vantage** from the apps menu.

| Works | Untested | Doesn't work |
|---|---|---|
| Ubuntu 24.04 with its normal desktop (GNOME) | newer Ubuntu versions; Ubuntu with another desktop (Kubuntu, Xubuntu, ...); Linux Mint 22; Pop!_OS 24.04; Debian 13 | Ubuntu 22.04, Linux Mint 21 and Debian 12 (their Python is too old); Fedora, Arch, openSUSE and SteamOS (they don't use .deb files) |

- **Update**: install the newer .deb the same way. It closes Vantage; open it again afterwards. Settings and history stay.
- **Uninstall**: right-click Vantage's icon in the apps menu > **Uninstall Vantage**, or `sudo apt remove vantage`. Settings and history
  stay in `~/.config/vantage` and `~/.local/share/vantage` (logs: `~/.local/state/vantage`); delete those folders too if you don't want them.
- **No admin setup**: temperatures, fans and graphics are read as a normal user. What Linux tells only an administrator is left out.
- **FPS** comes from [MangoHud](https://github.com/flightlessmango/MangoHud), if you install it and switch it on in **Gaming**, which also
  shows the launch option for the game. MangoHud loads into the game: some games with anti-cheat may object to it.
- **Hotkeys** are off until you switch them on in Settings > Hotkeys (on GNOME). On other desktops Settings says what to do.
- **Tray icon**: Ubuntu shows it as it is; plain GNOME needs the AppIndicator extension. Without a tray, closing the window quits Vantage.
- **Not on Linux yet**: drive health, temperatures in the tray, starting with the system, power caps.
- **Check the download**: `sha256sum Vantage-0.24.0-linux.deb` should show what is on the release page.

## Features
The same on Windows and Linux, except where it says so.
- **Overview**: CPU, every graphics card, memory, VRAM, drives, network, FPS and a laptop's battery at a glance, with 10-minute
  graphs. Click a card to open its details.
- **Gaming**: live FPS, 1% low and frame times of the game you are playing; a game library with time played; every play saved
  as a session (average FPS, 1% low, highest temperatures) you can open later. Games are found by themselves (Steam, Epic, GOG,
  Xbox, EA, Riot, Ubisoft, Battle.net or any `\Games\` folder; on Linux Steam, also with Proton, and folders called Games); you can mark any program as always or never a game.
- **Overlay**: a few numbers (FPS, 1% low, CPU / GPU temperature, GPU load, VRAM, clock) in a corner over your game. Clicks go
  through it and it never takes the focus. Ctrl+Alt+O shows or hides it.
- **Hardware**: every sensor with its minimum and maximum, why the GPU is slowing down (heat, power limit, ...), and drive
  health from the drives' own SMART counters (drive health: Windows only).
- **Drives in order**: the main drive (the one the running system is on) first, then the others inside the computer, fastest kind
  first, then USB drives; the same order and names on every screen. It sorts itself when a drive is added, removed or swapped.
  If a drive's space can't be read, or its letters cover only a small part of it, Vantage says so.
- **History**: the hottest CPU / GPU temperatures and your gaming time over the last 24 hours, 7 days or 30 days; on Linux also CPU,
  graphics, memory, drives and network.
- **Mini panel**: a small always-on-top panel with the key numbers (Ctrl+Alt+M), and CPU / GPU temperatures as tray icons (these on
  Windows only).
- **Alerts**: a notification when the CPU, GPU, drives or memory pass a limit you set, the GPU throttles itself, or a
  board fan stops.
- **Power caps (Windows only, optional, off by default)**: cap the NVIDIA GPU's power limit or the CPU's maximum state. Nothing changes until
  you press Apply, and each press asks for Windows admin permission. Reset puts everything back.
- **Themes**: 11 looks, with or without card glow. Hotkeys, °C / °F and Mb/s / MB/s are in Settings.

## System requirements
**Linux**: a 64-bit system from the "Works" column [above](#install-on-linux); everything else comes with the installation. **Windows**:
- Windows 11 64-bit (Windows 10 works, without the coloured title bar)
- No Python needed for the download with `Vantage.exe`. To run it from the source instead:
  [Python 3.15](https://www.python.org/downloads/windows/) (the version Vantage is tested with; older versions are untested) and
  the packages `pywebview`, `pywin32` and `psutil`
- Microsoft Edge WebView2 Runtime (already part of Windows 11; on Windows 10 get it from Microsoft if the window stays blank)
- A graphics card is optional. NVIDIA, AMD and Intel are read, with the driver you already have: see
  [Graphics cards](#graphics-cards)
- For CPU, board and drive temperatures and fans (optional): [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)
  and the [PawnIO](https://pawnio.eu/) driver
- For FPS (optional): Intel's [PresentMon](https://github.com/GameTechDev/PresentMon) 2.6.1 console program
- Administrator rights once, for the setup below

## Graphics cards
Vantage looks at every start what the computer has and shows only that: without a graphics card there is no GPU card, and a
reading a card doesn't give is left out, with the reason on the Hardware screen. It never guesses a number.

| | Read through | What you can expect |
|---|---|---|
| NVIDIA | NVIDIA's driver | load, clocks, temperature, power and its limit, VRAM, fans, why it slows down |
| AMD, separate | Windows: AMD's driver and Windows itself. Linux: the amdgpu driver | load, clocks, temperature, hot spot, power, VRAM, fan |
| AMD, built into the CPU | the same | load, clock, temperature, VRAM and shared RAM; power only if it is told for the graphics part alone |
| Intel Arc | Windows: Intel's driver and Windows itself. Linux: the i915 or xe driver | load, clocks, temperature, power, VRAM (Windows), fan speed |
| Intel, built into the CPU | the same | load, clock; on Windows also shared RAM, and temperature and power on newer ones |

- **Tried on real cards**: NVIDIA on Windows, and AMD graphics built into the CPU on Linux. **Everything else is tested only with made-up
  readings so far**: AMD and Intel on Windows; NVIDIA, Intel and separate AMD cards on Linux. If something is wrong or missing, please
  [report it](#reporting-bugs) with what this prints (it only reads, and shows no serial numbers or program names): on Windows
  `.\Vantage.exe --graphics | Out-Host`, on Linux `vantage --graphics`, from the source `python vantage.py --graphics`.
- **More than one graphics card**: all are shown, the separate one first. On Windows the overlay, the mini panel, the tray and the saved
  session use the card the game really draws with; on Linux they use the first one.
- **Intel on Linux**: the load counts your own programs only; the card's total needs administrator rights.
- **No graphics driver**: Vantage runs normally and says what is missing.
- The GPU power cap (Windows) is for NVIDIA cards only, the driver's first one.

## Good to know (Windows)
- **Where to keep it**: move the whole `Vantage-0.24.0` folder anywhere you own, for example to `C:\Apps\Vantage`, but not under
  `C:\Program Files`: Vantage keeps its settings and history in a `data` folder next to itself. Keep `_internal` beside `Vantage.exe`.
- **Desktop icon**: right-click `Vantage.exe` > Show more options > Send to > Desktop (create shortcut).
- **Checking the download**: `Get-FileHash .\Vantage-0.24.0-windows.zip` in PowerShell shows the SHA256, which should match the
  release page.
- **Smart App Control** (Windows 11), if it is on, may block programs that aren't code signed, with no "Run anyway". Then run
  Vantage from the source (below).
- **Updating**: quit the old Vantage first (tray icon > Quit), unpack the new version into a new folder and copy your old `data`
  folder into it. If **Start with Windows** was on, switch it off in the old version first and on again in the new one.
- **A drive added while Vantage runs** shows up in its place at once; its temperature and health come after a restart of Vantage.
- **One copy at a time**: two running copies share the sensor reader, and the one that quits stops it for the other.

## One-time admin setup (temperatures, fans and FPS)
Only on Windows; Linux needs none of this.

Reading the CPU and motherboard sensors needs a driver and admin rights, and so does listening to Windows' frame events for
FPS. Vantage itself never runs as admin. Instead, a setup script installs two small reader scripts that Windows' Task
Scheduler runs with admin rights, only while Vantage needs them.

1. **Install LibreHardwareMonitor and PawnIO** (in a normal PowerShell):

   ```powershell
   winget install LibreHardwareMonitor.LibreHardwareMonitor
   ```
   ```powershell
   winget install namazso.PawnIO
   ```
   Vantage uses LibreHardwareMonitor's library from where winget put it, and reads the chips through PawnIO. You don't need to
   run LibreHardwareMonitor itself.
2. **Download PresentMon** (for FPS): get `PresentMon-2.6.1-x64.exe` from
   https://github.com/GameTechDev/PresentMon/releases/tag/v2.6.1 and put it in Vantage's `tools\presentmon\` folder (make the
   folder if it isn't there). The setup checks its SHA256 checksum and Intel's digital signature before using it, so only that
   exact file is accepted.
3. **Quit Vantage** (right-click the tray icon > Quit).
4. **Run the setup** in an **admin** PowerShell (Start menu > type PowerShell > Run as administrator), in Vantage's folder:

   ```powershell
   cd C:\Apps\Vantage
   ```
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\tools\setup-vantage.ps1
   ```
   It ends with "Done. Nothing was started." Close the admin PowerShell and start Vantage again.

What the setup does, and nothing more:
- copies the reader scripts, the PresentMon file, the power-cap helper and LibreHardwareMonitor's library to
  `C:\Program Files\Vantage` (only administrators can change files there, so nothing a normal program can edit ever runs as admin);
- makes `C:\ProgramData\Vantage`, where the readers write their readings;
- registers two scheduled tasks, `Vantage-Sensors` and `Vantage-FPS`, for your user only, with no triggers: they never start on
  their own. Vantage starts the sensor reader while it runs and the FPS reader only while a game runs; both stop by themselves
  when Vantage quits or crashes.

The readers only read. PresentMon listens to Windows' own frame events; nothing is injected into or hooked onto a game.
Run the setup again after updating LibreHardwareMonitor or PawnIO.

## Run from the source, with Python
On Linux see [Development](#development).

You don't need this if you use `Vantage.exe`.
1. Install Python 3.15 from python.org (tick "Add python.exe to PATH" in the installer).
2. In a normal (not admin) PowerShell:

   ```powershell
   python -m pip install --user pywebview pywin32 psutil
   ```
3. Unpack the source zip (`Vantage-0.24.0.zip` on the Releases page) and double-click `Start Vantage.bat`.

## Using it
- **Ctrl+Alt+V** shows Vantage (or hides it if it is in front), even in a game. **Ctrl+Alt+O** toggles the overlay,
  **Ctrl+Alt+M** the mini panel. Change them in Settings > Hotkeys (on Linux also switch them on there).
- Closing the window keeps Vantage running in the tray; click the tray icon to open it again. The window really closes, so it
  uses no memory or VRAM while you game. Quit from the tray menu or Settings > Quit.
- **Start with Windows** (Windows only; Settings, off by default) adds a shortcut to your Startup folder; switching it off removes it.
- Games: a program started from a game library folder whose window fills the screen (Linux: that uses the graphics card). If a game isn't found, add its `.exe` on
  Gaming > Always a game. True exclusive fullscreen covers any overlay; borderless and windowed games don't.
- Everything Vantage writes stays in its own `data` folder (on Linux in the folders named [above](#install-on-linux)): settings, logs, `history.db` (each minute's readings for 30
  days, about 1-2 MB a day, and one row per game played), and `drives.json` (which drive is which, as scrambled codes without any serial
  number, so each keeps its own history).
- In PowerShell, in Vantage's folder, `.\Vantage.exe --selftest | Out-Host` (from the source: `python vantage.py --selftest`)
  opens the window, checks every screen and closes; it changes nothing. On Linux the same words follow `vantage`, such as
  `vantage --selftest`.
- `.\Vantage.exe --cost [seconds] | Out-Host` (from the source: `python vantage.py --cost [seconds]`; default 60) reports how much CPU and memory the running Vantage itself uses, by part.

## Uninstall (Windows)
Linux: see [Install on Linux](#install-on-linux).

1. In Settings, switch off **Start with Windows** (or delete `Vantage.lnk` from your Startup folder: Win+R, `shell:startup`).
2. Quit Vantage (tray icon > Quit).
3. If you ran the admin setup, in an **admin** PowerShell in Vantage's folder:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\tools\setup-vantage.ps1 -Remove
   ```
   This first puts back any power cap Vantage set, then deletes both scheduled tasks, `C:\Program Files\Vantage` and
   `C:\ProgramData\Vantage`. LibreHardwareMonitor and PawnIO stay installed; remove them with `winget uninstall` if you like.
4. Delete Vantage's folder (this also deletes its `data` folder: settings and history) and any desktop shortcut you made.

## Reporting bugs
Open an issue on this repository's **Issues** tab on GitHub with:
- the Vantage version (bottom left of the sidebar, or Settings > About) and your Windows version, or which Linux and desktop;
- what you did, what you expected, and what happened;
- if it helps, the last lines of `data\logs\ui.log` (Linux: `~/.local/state/vantage/ui.log`).

Before you attach a log or screenshot, check it for anything you'd rather keep private (your user name in folder paths, your
PC's name).

## Development
One codebase for both systems: `vantage/linux/` has what only Linux uses, everything else is shared or Windows' own part.
- Tests: `python tests\test_step1.py` to the last `tests\test_step*.py` (each also with `--quick`), then
  `python vantage.py --selftest`. They use fake readings and fake `nvidia-smi` / `powercfg`; none changes a hardware setting.
- Source zip: `python tools\build-release.py` builds `release\Vantage-<version>.zip` from the last commit.
- Windows download: `python tools\build-exe.py` builds `release\Vantage-<version>-windows.zip` with `Vantage.exe` from the last
  commit, with PyInstaller. The top of that file says how to set it up once.
- Linux, from the source: `python3 -m venv --system-site-packages .venv`, then `.venv/bin/pip install -r requirements-linux.txt`, then
  `.venv/bin/python vantage.py`. It uses the system's own GTK 3, WebKitGTK 4.1 and PyGObject. Tests that need the other system are skipped or
  can't start; 10, 17 and 20 to 27 are the ones for Linux.
- Linux download: `python3 tools/build-deb.py` builds `release/Vantage-<version>-linux.deb` from the last commit, with that `.venv`.
- What changed in each version: `CHANGELOG.md`.

## License
Vantage is released under the MIT License (`LICENSE`). Bundled fonts and the separately installed third-party programs it works
with are listed in `THIRD-PARTY-NOTICES.md`.
