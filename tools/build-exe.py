"""Builds the Windows download with Vantage.exe, which needs no Python: python tools\\build-exe.py

Once, to make the packaging environment (.venv-build, git-ignored; it uses the pywebview, pywin32 and psutil already installed):

    python -m venv --system-site-packages .venv-build
    .venv-build\\Scripts\\python.exe -m pip install pyinstaller

Makes release\\Vantage-<version>-windows.zip (and a .sha256 file) from the last commit only: the committed files are unpacked into a
work folder and PyInstaller packs them there, so nothing uncommitted, no data\\ folder and no log can end up in it. In the zip is
one folder: Vantage.exe, _internal\\ (Python and the libraries), tools\\ (the optional admin setup), licenses\\ and the texts for
users. A folder and not one big .exe: that one would unpack itself into the temp folder at every start (slower, and what virus
scanners distrust most), and Vantage needs its tools\\ and data\\ folders beside it.

Every time in it is the commit's in UTC (also inside Vantage.exe). Before the zip is written, every file is searched for this PC's
user name, name and folders, also inside the packed archives, where a plain search sees only compressed data; developer notes,
logs and the like are refused too. If anything turns up nothing is written. It changes nothing in git and sends nothing anywhere.
"""
import getpass
import hashlib
import importlib.metadata
import importlib.util
import io
import marshal
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("build_release", os.path.join(ROOT, "tools", "build-release.py"))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
git, commit_time = release.git, release.commit_time

PYTHON = os.path.join(ROOT, ".venv-build", "Scripts", "python.exe")
# beside Vantage.exe, as committed
BESIDE = ["tools/setup-vantage.ps1", "tools/sensor-reader.ps1", "tools/fps-reader.ps1", "tools/power-helper.ps1", "README.md",
          "LICENSE", "THIRD-PARTY-NOTICES.md", "CHANGELOG.md", "docs/screenshots"]
# never needed by Vantage, only pulled in "just in case"
EXCLUDE = ["tkinter", "_tkinter", "unittest", "pydoc", "pydoc_data", "test", "pip", "setuptools", "pkg_resources", "PIL", "numpy",
           "PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy", "gi", "cefpython3", "pythonwin", "win32ui", "adodbapi", "PyInstaller",
           "vantage.linux"]  # the last one: only Linux uses it (its own download: build-deb.py)
# whose licence texts go into licenses\ (the libraries packed into _internal\, and PyInstaller's starter in Vantage.exe)
LIBRARIES = ["pywebview", "pythonnet", "clr_loader", "bottle", "proxy_tools", "pywin32", "psutil", "cffi", "pycparser",
             "typing_extensions", "pyinstaller"]
# licence texts their packages leave out, from the makers: tools\licenses\<name>.txt (proxy_tools: its GitHub repository;
# webview2-sdk: the Microsoft.Web.WebView2 1.0.3856.49 page on nuget.org, the version inside pywebview)
OWN_TEXTS = ["proxy_tools", "webview2-sdk"]
UNWANTED = re.compile(r"(?i)(^|/)(HANDOFF\.md|CLAUDE\.md|history\.md|data|logs|tests|release|\.git[^/]*|__pycache__|direct_url\.json)"
                      r"(/|$)|\.(log|db|csv|env|pem|key|py|pdb)$")
CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <runtime>
    <!-- Windows marks downloaded files; without this .NET refuses to load the marked libraries in _internal -->
    <loadFromRemoteSources enabled="true"/>
  </runtime>
</configuration>
"""
READ_ME = """VANTAGE {version}

START
  1. Unpack the whole zip first, into a folder you own, for example C:\\Apps\\Vantage
     (not C:\\Program Files: Vantage keeps its settings in a "data" folder beside Vantage.exe).
  2. Double-click Vantage.exe. You don't need Python or anything else.
     Vantage.exe needs the "_internal" folder beside it: don't move it out on its own.
     For a desktop icon, make a shortcut to it.

  Vantage isn't code signed, so Windows may say "Windows protected your PC". If you got the zip from
  https://github.com/Jack-Stack420/vantage/releases and its SHA256 matches the one shown there, choose
  More info > Run anyway. If Smart App Control is on, it may block Vantage with no such choice.

OPTIONAL, ONCE: CPU AND BOARD TEMPERATURES, FANS, FPS
  Everything else works without this.
  1. In a normal PowerShell, one line at a time:
       winget install LibreHardwareMonitor.LibreHardwareMonitor
       winget install namazso.PawnIO
  2. Download PresentMon-2.6.1-x64.exe from
       https://github.com/GameTechDev/PresentMon/releases/tag/v2.6.1
     and put it in the tools\\presentmon folder here.
  3. Quit Vantage (right-click its icon beside the clock > Quit).
  4. Start menu > type PowerShell > Run as administrator. Go to this folder and run the setup, for example:
       cd C:\\Apps\\Vantage
       powershell -ExecutionPolicy Bypass -File .\\tools\\setup-vantage.ps1
     It ends with "Done. Nothing was started."
  5. Start Vantage again.

UPDATE     Quit Vantage, unpack the new version into a new folder and copy your "data" folder into it.
UNINSTALL  See README.md (any text editor opens it). It also explains what the setup does.
"""


def run(cmd, **kw):
    done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)
    if done.returncode:
        sys.exit((done.stdout + done.stderr)[-4000:] + f"\n{os.path.basename(cmd[0])} failed. Nothing was built.")
    return done.stdout


def version_info(version):
    """What Windows shows under Properties > Details."""
    numbers = tuple(int(n) for n in version.split(".")) + (0,)
    texts = {"CompanyName": "The Vantage authors", "FileDescription": "Vantage", "FileVersion": version, "InternalName": "Vantage",
             "LegalCopyright": "The Vantage authors, MIT License", "OriginalFilename": "Vantage.exe", "ProductName": "Vantage",
             "ProductVersion": version}
    strings = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in texts.items())
    return (f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}), kids=["
            f"StringFileInfo([StringTable('040904B0', [{strings}])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])")


def licences(folder, own):
    """The licence texts of everything packed in, from the installed packages themselves."""
    os.makedirs(folder)
    shutil.copyfile(os.path.join(sys.base_prefix, "LICENSE.txt"), os.path.join(folder, "Python.txt"))
    for name in LIBRARIES:
        dist = next(iter(importlib.metadata.distributions(name=name, path=package_paths())), None)
        if dist is None:
            sys.exit(f"{name} isn't installed. Nothing was built.")
        files = [f for f in dist.files or [] if re.search(r"(?i)^(licen[cs]e|copying|notice)", f.name)
                 and ".dist-info" in f.parts[0]]
        if not files and name not in OWN_TEXTS:
            sys.exit(f"{name} comes without a licence text: add it to tools\\licenses. Nothing was built.")
        text = "\n\n".join(f"---- {f.name}\n\n" + f.locate().read_text(encoding="utf-8", errors="replace") for f in files)
        if not files:
            continue
        with open(os.path.join(folder, f"{name}.txt"), "w", encoding="utf-8", newline="\r\n") as f:
            f.write(f"{name} {dist.version}\n\n{text}")
    for name in OWN_TEXTS:
        shutil.copyfile(os.path.join(own, f"{name}.txt"), os.path.join(folder, f"{name}.txt"))


def package_paths():
    return [p for p in run([PYTHON, "-c", "import sys; print('\\n'.join(sys.path[1:]))"]).splitlines() if p]


def make(work, version, stamp, commit="HEAD"):
    """Packs the (last) commit in the empty folder `work`; returns the finished folder."""
    src = os.path.join(work, "src")
    data = subprocess.run(["git", "archive", "--format=zip", commit], cwd=ROOT, env={**os.environ, "TZ": "UTC"},
                          capture_output=True, check=True).stdout
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(src)
    info = os.path.join(work, "version.txt")
    with open(info, "w", encoding="utf-8") as f:
        f.write(version_info(version))
    cmd = [PYTHON, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN", "--onedir", "--windowed", "--noupx",
           "--name", "Vantage", "--icon", os.path.join(src, "assets", "vantage.ico"), "--version-file", info,
           "--distpath", os.path.join(work, "dist"), "--workpath", os.path.join(work, "build"), "--specpath", work,
           "--collect-submodules", "vantage", "--hidden-import", "win32com.shell.shell",
           "--hidden-import", "win32com.shell.shellcon"]
    for path in ("vantage/ui", "vantage/fonts", "vantage/themes.txt", "assets"):
        at = os.path.dirname(path) if path.endswith(".txt") else path
        cmd += ["--add-data", f"{os.path.join(src, *path.split('/'))}{os.pathsep}{at}"]
    for name in EXCLUDE:
        cmd += ["--exclude-module", name]
    run(cmd + [os.path.join(src, "vantage.py")], cwd=src,
        env={**os.environ, "TZ": "UTC", "SOURCE_DATE_EPOCH": str(stamp), "PYTHONHASHSEED": "1"})
    out = os.path.join(work, "dist", "Vantage")
    for path in BESIDE:
        a, b = os.path.join(src, *path.split("/")), os.path.join(out, *path.split("/"))
        os.makedirs(os.path.dirname(b), exist_ok=True)
        (shutil.copytree if os.path.isdir(a) else shutil.copyfile)(a, b)
    os.makedirs(os.path.join(out, "tools", "presentmon"))
    for path, text in (("tools/presentmon/PUT-PRESENTMON-HERE.txt", release.PRESENTMON_NOTE), ("Vantage.exe.config", CONFIG),
                       ("READ ME FIRST.txt", READ_ME.format(version=version))):
        with open(os.path.join(out, *path.split("/")), "w", encoding="utf-8", newline="") as f:
            f.write(text.replace("\r\n", "\n").replace("\n", "\r\n"))
    licences(os.path.join(out, "licenses"), os.path.join(src, "tools", "licenses"))
    return out


def files_in(folder):
    """{path with /: full path} of every file under `folder`."""
    found = {}
    for where, _, names in os.walk(folder):
        for name in names:
            full = os.path.join(where, name)
            found[os.path.relpath(full, folder).replace("\\", "/")] = full
    return found


def contents(name, data):
    """(name, bytes) of a file and of everything packed in it: zips, and PyInstaller's archives in Vantage.exe."""
    yield name, data
    if data[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for e in z.infolist():
                yield f"{name}:{e.filename}", z.read(e)


def packed(exe):
    """The same for the archives in Vantage.exe, read by PyInstaller's own reader in the packaging environment."""
    code = ("import marshal, os, sys\n"
            "from PyInstaller.archive.readers import CArchiveReader\n"
            "a = CArchiveReader(sys.argv[1])\n"
            "out = []\n"
            "for name in a.toc:\n"
            "    if name.endswith('.pyz'):\n"
            "        z = a.open_embedded_archive(name)\n"
            "        out += [(name + ':' + n, z.extract(n, raw=True) or b'') for n in z.toc]\n"
            "    else:\n"
            "        out.append((name, a.extract(name)))\n"
            "marshal.dump(out, open(sys.argv[2], 'wb'))\n")
    with tempfile.TemporaryDirectory() as tmp:
        result = os.path.join(tmp, "packed")
        run([PYTHON, "-c", code, exe, result])
        with open(result, "rb") as f:
            return [(f"Vantage.exe:{n}", bytes(d)) for n, d in marshal.load(f)]


def private_words(*more):
    """What must not be in the download: this PC's user name and name, and the folders it was built from."""
    home = os.path.expanduser("~")
    words = {home, getpass.getuser(), os.path.basename(home), socket.gethostname(), os.environ.get("COMPUTERNAME", ""), ROOT,
             tempfile.gettempdir(), os.path.realpath(tempfile.gettempdir()),
             os.path.dirname(ROOT) if len(os.path.dirname(ROOT)) > 3 else "", *more}
    words |= {w.replace("\\", "/") for w in words} | {w.replace("\\", "\\\\") for w in words}
    return {w for w in words if w}


def private_pattern(words):
    parts = [re.escape(w.encode(enc)) for w in sorted(words) for enc in ("utf-8", "utf-16-le")]
    return re.compile(rb"(?i)(?<![0-9a-z_])(?:" + b"|".join(parts) + rb")(?![0-9a-z_])")


def check(folder, words):
    """What is wrong with the finished folder, as a list of texts that don't repeat the private word."""
    files, wrong, items = files_in(folder), [], []
    wrong += [f"{name} doesn't belong in the download" for name in files if UNWANTED.search(name)]
    for name, full in files.items():
        with open(full, "rb") as f:
            items += contents(name, f.read())
    items += packed(files["Vantage.exe"])
    pattern = private_pattern(words)
    wrong += [f"{name} holds a name or folder of this PC" for name, data in items if pattern.search(data)]
    return wrong, len(items)


def write_zip(folder, path, name, when):
    """The folder as a zip: sorted, every time the commit's, nothing beside the files."""
    with zipfile.ZipFile(path, "w") as z:
        for rel, full in sorted(files_in(folder).items()):
            entry = zipfile.ZipInfo(f"{name}/{rel}", when)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            with open(full, "rb") as f:
                z.writestr(entry, f.read())
    with zipfile.ZipFile(path) as z:
        wrong = [e.filename for e in z.infolist() if e.date_time != when or e.extra or e.comment]
    if wrong:
        os.remove(path)
        sys.exit(f"Times or details that don't belong in the zip: {', '.join(wrong[:5])}. The zip was deleted.")


def main():
    if not os.path.isfile(PYTHON):
        sys.exit("No packaging environment (.venv-build): see the top of tools\\build-exe.py. Nothing was built.")
    if git("status", "--porcelain", "--untracked-files=no").strip():
        sys.exit("Uncommitted changes: commit first, so the download matches a commit. Nothing was built.")
    began = time.time()
    sys.path.insert(0, ROOT)
    from vantage import VERSION
    name = f"Vantage-{VERSION}"
    os.makedirs(release.OUT, exist_ok=True)
    path = os.path.join(release.OUT, f"{name}-windows.zip")
    stamp = int(git("log", "-1", "--format=%ct", "HEAD"))
    with tempfile.TemporaryDirectory(prefix="vantage-build-") as work:
        folder = make(work, VERSION, stamp)
        wrong, looked = check(folder, private_words(work, sys.base_prefix))
        if wrong:
            sys.exit("\n".join(wrong[:20]) + f"\n{len(wrong)} problem(s). Nothing was built.")
        size = sum(os.path.getsize(f) for f in files_in(folder).values())
        for old in (path, path + ".sha256"):
            if os.path.exists(old):
                os.remove(old)
        write_zip(folder, path, name, commit_time())
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    with open(path + ".sha256", "w", encoding="ascii", newline="\n") as f:
        f.write(f"{digest}  {os.path.basename(path)}\n")
    commit = git("rev-parse", "--short", "HEAD").strip()
    print(f"Built {os.path.relpath(path, ROOT)} from commit {commit} in {time.time() - began:.0f} s: "
          f"{os.path.getsize(path) / 2 ** 20:.1f} MB, unpacked {size / 2 ** 20:.1f} MB; "
          f"{looked} files and packed parts checked, nothing personal. SHA256 {digest}")


if __name__ == "__main__":
    main()
