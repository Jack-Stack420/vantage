# Changelog

One entry per version, newest first. The number is `VERSION` in `vantage\__init__.py`, and `tests\test_step14.py` fails if
the two don't match. Semantic versioning, below 1.0.0 until Vantage goes public: a new feature or build step raises the
middle number (0.13.1 -> 0.14.0), a fix the last one (0.14.0 -> 0.14.1). Commits that only change notes or tests get no version.

The versions up to 0.14.0 were worked out afterwards from the git history (the commit is in brackets); the app itself said
0.1.0 all that time.

## 0.24.0 - 2026-12-30
- **Vantage runs on Linux too**, from the same code as on Windows. Two downloads: the Windows zip as before, and `Vantage-<version>-linux.deb` for
  Ubuntu 24.04 (README: which other systems should work and which don't). Settings and history of earlier versions stay, on both.
- **The Linux version** was built separately until now, with its own numbers 0.19.0 to 0.23.0 that aren't the ones below. It has every screen: Overview,
  Gaming, Overlay, Hardware, History, Mini panel and Settings, a tray icon, alerts and hotkeys, all without admin rights. FPS comes from MangoHud, only if you
  switch that on. Not there yet: drive health, temperatures in the tray, starting with the system, power caps.
- **One set of rules for both**: the drives' order, names and space, graphics cards of any maker and any number, what is hidden when a computer
  doesn't have it, and the tidied names.
- Linux, new in this version: a **battery** card on laptops, "This computer" in Settings > About, `--graphics` for bug reports, a processor's
  name on the Hardware screen, and a reading that a graphics card never gives is left out of the overlay and the mini panel.
- Linux: waking the laptop from sleep is no longer written into the log as "the window has not answered". Run from the source, the launch option for FPS
  works again (`play.sh` had lost its permission to be started; the .deb was never affected).
- Windows: names of the mainboard and of AMD and Intel graphics are tidied: the maker once in front, no "(TM)" or "Co., Ltd.". Nothing else looks different.

## 0.20.1 - 2026-12-30
- **A small partition no longer shows "0 of 0 GB"**: small amounts are in MB (or KB), such as "20 of 500 MB", on a USB stick with only a small
  partition on it.
- **When the letters cover less than half of a drive**, a line says so: "F: is only 500 MB of this 64 GB drive. The rest has no drive letter."
- **Space that isn't known is said in words**: "Space can't be read" or "No drive letter", with the reason under it and no empty bar.
- The same words on the Overview, in drive health and in `--readings`.
- The space of a drive that was just plugged in is read at once, not up to 30 seconds later.

## 0.20.0 - 2026-12-30
- **Drives in order, the main one first**: the main drive is the one the running Windows is on, asked from Windows and never taken from a
  drive number, a letter or a name; an old copy of Windows on another drive doesn't count. Then the other drives inside the computer, the
  fastest kind first (NVMe, SATA SSD, hard drive), then USB and other external drives; within a kind by drive letter.
- **Clear names**: "Main drive (C:) · SSD", "Second drive (D:) · Hard drive", ... with brand, model and size under it. The same names in the same
  order on the Overview, in the Hardware screen's sensors and drive health, in alerts and in `--readings`. What the drive itself reports is
  in the tooltip.
- **It sorts itself**: adding, removing or swapping a drive changes the order within a second, with nothing to set.
- **A drive keeps what is its own** when its place or Windows' number for it changes: its history, its lowest and highest values and its
  alerts. Vantage knows it again by a salted hash in `data\drives.json`; no serial number is written anywhere.
- After a swap, the old drive's temperature and health are no longer shown for the new one. The new drive's come once Vantage is restarted.
- A drive whose kind can't be read is still listed; if Windows doesn't say which drive is the main one, the list starts with "First drive".
- An alert about a drive that is unplugged ends.

## 0.19.0 - 2026-12-28
- **AMD and Intel graphics**, separate and built into the processor: name, load, clocks, temperature, power, VRAM and fan, wherever
  the card gives them, through the driver already installed and Windows itself. Nothing extra to download. **Tested only with
  made-up readings so far, not on a real AMD or Intel computer.**
- **More than one graphics card**: each has its own card on the Overview and its own sensors, alert and history line. During a game
  the overlay, the mini panel, the tray and the saved session use the card the game draws with.
- **Only what the computer has**: no GPU card, rows, tray icon or settings without a graphics card, no empty fan card, and a
  battery on laptops. A reading a card doesn't give is left out, and the Hardware screen says why. Settings > About names the computer.
- A computer without a graphics driver opens and runs normally; the Hardware screen says what is missing. A graphics driver that
  hangs costs only that card's readings.
- AMD processors: the package, chiplet and hottest temperatures, power and core voltage from the sensor reader.
- `--graphics` prints what the drivers say about every graphics card, to send with a bug report.
- NVIDIA readings and the power caps work as before; there are no caps for AMD or Intel.

## 0.18.0 - 2026-12-23
- **Vantage.exe**: a Windows download that needs no Python and no packages: unpack it and double-click `Vantage.exe`. Everything
  works as before, also Start with Windows and the optional admin setup (`tools\setup-vantage.ps1`, in the download). It holds a
  short `READ ME FIRST.txt` and the licence texts of everything packed in.
- README: installing comes first, in four steps; the optional admin setup and running from the source are further down.
- `python tools\build-exe.py` builds it from the last commit with PyInstaller, every time in UTC, and searches every file for
  names and folders of the PC it was built on, also inside the packed parts.
- Running from the source with Python works as before.

## 0.17.2 - 2026-12-23
- Privacy: the release zip's file times are always the commit's time in UTC. `tools\build-release.py` used the PC's own time zone
  before; now it also checks the finished zip and deletes it if a time is off. The same commit gives the same zip on any PC.
  Vantage itself looks and works the same.

## 0.17.1 - 2026-12-22
- README screenshots of the Overview and Overlay screens (`docs\screenshots\`), from the self-test's made-up demo readings. The
  release zip has them too, so its README shows them.
- The sensor reader no longer looks for one particular other program's reader by default: it reads once a second on its own clock.
  It can still be given another reader's file to fall between (`-Other`). Takes effect after running the setup again.
- Notes in the code about where parts came from are worded generally. Nothing looks different.

## 0.17.0 - 2026-12-20
- Ready to share: an MIT `LICENSE`, `THIRD-PARTY-NOTICES.md` (the bundled fonts and the programs Vantage works with), and a
  README written for new users (install, the one-time admin setup, uninstall, reporting bugs).
- Release zip: `python tools\build-release.py` builds `release\Vantage-<version>.zip` from the last commit, with only what is
  needed to run Vantage.
- The power caps' "isn't set up yet" hint now shows the setup command for the folder Vantage is in, wherever it was unpacked.
  The setup's messages say where to get PawnIO and PresentMon. Nothing else looks or works differently.

## 0.16.4 - 2026-12-20
- Day-to-day work and finished versions are kept apart. Nothing looks or works differently.

## 0.16.3 - 2026-12-19
- Privacy: the git history is cleaned too. Every older version now holds only general or made-up values, also for the PC's specs in
  the self-test's demo and the tests, so the commit numbers in brackets below are new ones. Nothing looks or works differently.

## 0.16.2 - 2026-12-19
- Opens sooner: the window starts while the rest of Vantage is still loading, and the screen that comes up first is filled first.
- Uses less CPU: only the network adapter that is shown is read, the page gets one answer a second instead of two, and only
  what changed is written to the page. Nothing looks or works differently.

## 0.16.1 - 2026-12-19
- Privacy: nothing personal is left in the code, the notes or the test data; the self-test's demo drives use made-up numbers.

## 0.16.0 - 2026-12-19
- Card glow: with Glow on, every card on every screen glows the same, not just the stat cards.

## 0.15.0 - 2026-12-19
- Card glow: Settings > Appearance, Glow (default) or No glow, on top of any theme. With Glow every stat card glows the same;
  before, only the CPU card and the Gaming screen's FPS card did.
- The cards on Overview and Gaming open what they show: CPU, GPU and Memory on Hardware, the frame times, the game in the library.
  A Back button returns to where you were.
- Hardware has a Memory card: RAM, VRAM and the programs using the most memory.
- A past session opens its own view: FPS, frame times, temperatures, power and duration.

## 0.14.1 - 2026-12-19
- Fixed: the version number, stuck at 0.1.0 since the first build, is now the real one. The window's title and the tray
  icon's hover text show it too.
- Added this changelog.

## 0.14.0 - 2026-12-19
- The title bar, the brand text and every Vantage icon (window, taskbar, tray, desktop shortcut) follow the theme. (dc81d4d)

## 0.13.1 - 2026-12-19
- Fixed: the overlay and the mini panel no longer flicker from their stay-on-top timers. (2e06572)

## 0.13.0 - 2026-12-18
- Themes: 11 looks in Settings > Appearance, live in the window, the overlay and the mini panel. (6731a81)

## 0.12.1 - 2026-12-18
- Fixed: the overlay sits on the game's monitor and follows it, instead of the monitor of the window in front. (ec005f2)

## 0.12.0 - 2026-12-18
- Step 12: `python vantage.py --cost` shows Vantage's own CPU and memory. (bcfa14e)

## 0.11.0 - 2026-12-18
- Step 11: power caps (GPU power limit, CPU maximum state, reset), opt-in, each press through a Windows admin prompt. (78bbaee)

## 0.10.0 - 2026-12-17
- Step 10: the History screen, with temperatures and gaming time over 24 hours, 7 days or 30 days. (97fc01f)

## 0.9.0 - 2026-12-17
- Step 9: the in-game overlay (corner, contents, size, background, Ctrl+Alt+O). (dc2dbf1)

## 0.8.0 - 2026-12-17
- Step 8: the Gaming screen (live FPS and frame times, game library, past sessions, Always / Never lists). (2c0e782)

## 0.7.0 - 2026-12-17
- Step 7: the FPS reader and game detection. (ede49fe)

## 0.6.0 - 2026-12-17
- Step 6: the mini panel and the temperatures in the tray. (669692c)

## 0.5.0 - 2026-12-17
- Step 5: Settings and alerts (limits, notifications, start with Windows, hotkeys, units). (53b2a13)

## 0.4.0 - 2026-12-16
- Step 4: the Hardware screen (every sensor with min / max, why the GPU slows down, drive health). (4dca46b)

## 0.3.0 - 2026-12-16
- Step 3: the live Overview and the history database. (fa6f898)

## 0.2.0 - 2026-12-16
- Step 2: the GPU and Windows readers and Vantage's own sensor task. (016b97e)

## 0.1.0 - 2026-12-16
- Step 1: the window, theme, sidebar, tray icon, single instance and self-test. (2d4b623)
