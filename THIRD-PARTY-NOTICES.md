# Third-party notices

Vantage itself is under the MIT License (`LICENSE`). This file lists everything from others that Vantage ships with or works
with, and under which terms.

## Shipped with Vantage: fonts
The themes' fonts are in `vantage\fonts`, unchanged, each with its full licence text next to it (`OFL-*.txt`). All are under the
**SIL Open Font License 1.1**, which allows bundling them with software as long as the licence goes with them and the fonts are
not sold on their own. Vantage never installs them; it only reads them from its own folder.

| Font | Files | Copyright | Licence file |
| --- | --- | --- | --- |
| Barlow | `Barlow-*.ttf` | 2017 The Barlow Project Authors | `OFL-barlow.txt` |
| Barlow Condensed | `BarlowCondensed-*.ttf` | 2017 The Barlow Project Authors | `OFL-barlowcondensed.txt` |
| Chakra Petch | `ChakraPetch-*.ttf` | 2018 The Chakra Petch Project Authors | `OFL-chakrapetch.txt` |
| Exo 2 | `Exo2.ttf` | 2013 The Exo 2 Project Authors | `OFL-exo2.txt` |
| IBM Plex Sans Condensed | `IBMPlexSansCondensed-*.ttf` | 2017 IBM Corp., Reserved Font Name "Plex" | `OFL-ibmplexsanscondensed.txt` |
| Inter | `Inter.ttf` | 2020 The Inter Project Authors | `OFL-inter.txt` |
| Inter Tight | `InterTight.ttf` | 2022 The Inter Project Authors | `OFL-intertight.txt` |
| Manrope | `Manrope.ttf` | 2018 The Manrope Project Authors | `OFL-manrope.txt` |
| Nunito | `Nunito.ttf` | 2014 The Nunito Project Authors | `OFL-nunito.txt` |
| Orbitron | `Orbitron.ttf` | 2018 The Orbitron Project Authors, Reserved Font Name "Orbitron" | `OFL-orbitron.txt` |
| Outfit | `Outfit.ttf` | 2021 The Outfit Project Authors | `OFL-outfit.txt` |
| Rajdhani | `Rajdhani-*.ttf` | 2014 Indian Type Foundry | `OFL-rajdhani.txt` |
| Saira | `Saira.ttf` | 2020 The Saira Project Authors | `OFL-saira.txt` |
| Sora | `Sora.ttf` | 2019 The Sora Project Authors | `OFL-sora.txt` |
| Titillium Web | `TitilliumWeb-*.ttf` | 2009-2011 Accademia di Belle Arti di Urbino and students of MA course of Visual design | `OFL-titilliumweb.txt` |

"Plex" and "Orbitron" are Reserved Font Names: Vantage uses those fonts unmodified and under their own names, as the licence
requires.

## Shipped in the Windows download only: Python and libraries
The download with `Vantage.exe` has these packed in, unchanged, so nobody has to install them. The
full licence text of each is in its `licenses` folder. The source zip has none of them.

| Program | Used for | Licence | Licence file |
| --- | --- | --- | --- |
| Python 3.15, with the libraries it comes with (OpenSSL, SQLite, libffi and others; Microsoft's Visual C++ runtime) | runs Vantage | PSF License; the others under their own licences | `Python.txt` |
| pywebview, with Microsoft's WebView2 SDK libraries (`Microsoft.Web.WebView2.*.dll`, `WebView2Loader.dll`) | the main window | BSD-3-Clause, both | `pywebview.txt`, `webview2-sdk.txt` |
| pythonnet, clr_loader, bottle | used by pywebview | MIT | `pythonnet.txt`, `clr_loader.txt`, `bottle.txt` |
| proxy_tools (2013 Armin Ronacher, 2014 Jonathan Tushman) | used by pywebview | BSD-2-Clause (its own licence file; its package page says MIT) | `proxy_tools.txt` |
| cffi, pycparser, typing_extensions | used by the above | MIT, BSD-3-Clause, PSF License | `cffi.txt`, `pycparser.txt`, `typing_extensions.txt` |
| pywin32 | tray, overlay, mini panel, Windows calls | PSF License | `pywin32.txt` |
| psutil | memory, processes, drives | BSD-3-Clause | `psutil.txt` |
| PyInstaller's starter program | `Vantage.exe` itself | GPL-2.0 with an exception that allows shipping it with any program | `pyinstaller.txt` |

## Shipped in the Linux download only: three Python libraries
The `.deb` has these in it, unchanged except that pywebview's parts for other systems are left out (among them Microsoft's DLLs). The licence texts are in
`/usr/share/doc/vantage/licenses`. Python, GTK, WebKitGTK, PyGObject, psutil and the rest are your system's own packages.

| Program | Used for | Licence | Licence file |
| --- | --- | --- | --- |
| pywebview | the main window | BSD-3-Clause | `pywebview.txt` |
| bottle | used by pywebview | MIT | `bottle.txt` |
| proxy_tools (2013 Armin Ronacher, 2014 Jonathan Tushman) | used by pywebview | BSD-2-Clause (its own licence file; its package page says MIT) | `proxy_tools.txt` |

## Not shipped: installed or downloaded by you
Vantage does not include any of these (Python and its packages: only the source zip leaves them out). You install or download them yourself from their makers, under their own licences;
Vantage's setup only copies them, on your own PC, from where you put them to `C:\Program Files\Vantage`.

| Program | Used for | Licence | Where to get it |
| --- | --- | --- | --- |
| Intel PresentMon 2.6.1 (console exe) | FPS and frame times | MIT | https://github.com/GameTechDev/PresentMon |
| LibreHardwareMonitor library (`LibreHardwareMonitorLib.dll` and the DLLs that come with it: HidSharp, BlackSharp.Core, RAMSPDToolkit-NDD, DiskInfoToolkit, System.*) | CPU, board, memory and drive temperatures and fans | MPL-2.0 (the library); its bundled DLLs under their own licences (Apache-2.0, MIT and others) | https://github.com/LibreHardwareMonitor/LibreHardwareMonitor |
| PawnIO driver | the driver LibreHardwareMonitor reads the chips through | its own terms (the signed installer is listed as freeware) | https://pawnio.eu/ |
| Python 3.15 (source zip only) | runs Vantage | PSF License | https://www.python.org/ |
| pywebview (and pythonnet, clr_loader, bottle, proxy_tools, which it installs; source zip only) | the main window | BSD-3-Clause (pywebview); BSD-2-Clause (proxy_tools); MIT (the others) | https://pypi.org/project/pywebview/ |
| pywin32 (source zip only) | tray, overlay, mini panel, Windows calls | PSF License | https://pypi.org/project/pywin32/ |
| psutil (source zip only) | memory, processes, drives | BSD-3-Clause | https://pypi.org/project/psutil/ |
| Microsoft Edge WebView2 Runtime | draws the main window | Microsoft's terms | part of Windows 11 |
| NVIDIA driver (NVML, `nvidia-smi`) | GPU readings and the GPU power cap | NVIDIA's terms | your graphics driver |
| AMD driver (ADL, `atiadlxx.dll`) | AMD GPU readings | AMD's terms | your graphics driver |
| Intel graphics driver (`ControlLib.dll`) | Intel GPU readings | Intel's terms | your graphics driver |

None of these is changed or linked into Vantage's own code: Vantage calls them as separate programs or libraries already on
the PC (NVML through `ctypes`, LibreHardwareMonitor from a PowerShell script, PresentMon as a separate process), so their
licences don't change Vantage's MIT licence.

If a future release bundles any of them (for example PresentMon, which MIT allows), its licence text must ship alongside it and
this file must say so. The LibreHardwareMonitor DLLs may also be bundled under MPL-2.0 if their source stays available and
their licence ships with them. PawnIO should stay a separate install: its signed driver is not offered for redistribution.
