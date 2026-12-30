"""Builds the Linux download, one .deb for Ubuntu 24.04 or newer: python3 tools/build-deb.py [--uncommitted]

Makes release/Vantage-<version>-linux.deb and a .sha256 file from the last commit. --uncommitted takes the project's files as they
are now instead, to try a change: not for a release. It needs dpkg-deb, the .venv of requirements-linux.txt (three small Python
libraries are copied from it) and a screen (DISPLAY) for the self-test.

In it: /usr/lib/vantage (the program and those libraries), /usr/bin/vantage, the menu entry, the icons and the licences. Python,
GTK, WebKitGTK and the rest are Ubuntu's own packages: named under Depends, so Ubuntu's installer fetches what is missing, and
kept up to date by Ubuntu. Nothing in it writes to its own folder; settings, history and logs are in the user's own folders
(vantage/linux/__init__.py) and no part of this file ever touches them.

Every time in it is the commit's (--uncommitted: now) in UTC, and the same commit gives the same file. Every file is searched for
this PC's user name, name and folders. Then the .deb is unpacked (not installed) into a new read-only folder and must pass its
self-test there with the system's Python, a home folder and a D-Bus of its own. If anything is wrong no .deb is left. Nothing is
installed, and nothing is changed in git or sent anywhere.
"""
import base64
import csv
import gzip
import hashlib
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("build_exe", os.path.join(ROOT, "tools", "build-exe.py"))
exe = importlib.util.module_from_spec(_spec)  # for what both downloads share: git in UTC, the search for private words
_spec.loader.exec_module(exe)
OUT = exe.release.OUT

LIBRARIES = {"pywebview": "6.2.1", "bottle": "0.13.5", "proxy_tools": "0.1.0"}  # not in Ubuntu, or too old there
# what they bring for other systems: Microsoft's DLLs, Android's jar, the other windows pywebview can draw
LEFT_OUT = re.compile(r"webview/(lib/|__pyinstaller/|platforms/(android/|(cef|cocoa|edgechromium|mshtml|qt|win32|winforms)\.py$))")
PROGRAM = re.compile(r"vantage\.py|assets/vantage\.ico|vantage/([\w-]+/)*[\w-]+\.(py|sh|txt|html|css|js|ttf|svg|png)")
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)
MAINTAINER = "The Vantage authors <347958100+Jack-Stack420@users.noreply.github.com>"
CONTROL = """Package: vantage
Version: {version}
Architecture: all
Maintainer: {maintainer}
Installed-Size: {size}
Depends: python3 (>= 3.12), python3-gi, python3-psutil, python3-typing-extensions, gir1.2-glib-2.0, gir1.2-gtk-3.0,
 gir1.2-webkit2-4.1, libnotify-bin, procps, pkexec | policykit-1
Recommends: gnome-shell-extension-appindicator | gnome-shell-extension-appindicators
Section: utils
Priority: optional
Homepage: https://github.com/Jack-Stack420/vantage
Description: Gaming-first system monitor
 Shows temperatures, fans, load, memory, drives and the network at a glance,
 keeps a history, warns when something gets too hot, and counts time played.
 Everything stays on this computer.
"""
LAUNCHER = """#!/bin/sh
# Ubuntu's own Python and its packages, whatever other Python is on the PATH
exec /usr/bin/python3 -sE "$(dirname "$(dirname "$(readlink -f "$0")")")/lib/vantage/vantage.py" "$@"
"""
MENU = """[Desktop Entry]
Type=Application
Name=Vantage
GenericName=System Monitor
Comment=Temperatures, load and gaming at a glance
Exec=vantage
TryExec=vantage
Icon=vantage
Terminal=false
Categories=System;Monitor;
Keywords=temperature;fan;CPU;GPU;memory;drive;FPS;overlay;
StartupWMClass=vantage
Actions=uninstall;

[Desktop Action uninstall]
Name=Uninstall Vantage
Exec=vantage --uninstall
"""
# py3compile: compiled once here, as nobody can write to the program's folder later
POSTINST = """#!/bin/sh
set -e
if [ "$1" = configure ] && command -v py3compile >/dev/null; then
    py3compile -q /usr/lib/vantage || true
fi
"""
# An open Vantage is asked to quit, for an update too: it would open its window with the new version's files. Only the installed one,
# never a copy in another folder. A removal also takes the hotkeys of whoever is signed in; settings and history stay.
PRERM = r"""#!/bin/sh
set -e
running='^/usr/bin/python3 -sE /usr/lib/vantage/vantage\.py( --tray)?$'
if [ "$1" = remove ] || [ "$1" = upgrade ]; then
    if pkill -TERM -f "$running"; then
        for i in 1 2 3 4 5 6 7 8 9 10; do
            pgrep -f "$running" >/dev/null || break
            sleep 1
        done
    fi
fi
if [ "$1" = remove ]; then
    for run in /run/user/*; do
        id=${run##*/}
        [ -S "$run/bus" ] && [ "$id" != 0 ] || continue
        entry=$(getent passwd "$id") || continue
        name=$(echo "$entry" | cut -d: -f1)
        home=$(echo "$entry" | cut -d: -f6)
        timeout 10 runuser -u "$name" -- env HOME="$home" XDG_RUNTIME_DIR="$run" DBUS_SESSION_BUS_ADDRESS="unix:path=$run/bus" \
            /usr/bin/vantage --forget >/dev/null 2>&1 || true
    done
fi
find /usr/lib/vantage -type d -name __pycache__ -prune -exec rm -rf {} + || true
"""
COPYRIGHT = """Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: Vantage
Source: https://github.com/Jack-Stack420/vantage
Comment: The fonts and the libraries that come with it have their own licences: THIRD-PARTY-NOTICES.md in this folder, the texts in
 licenses/ and, for the fonts, in /usr/lib/vantage/vantage/fonts (OFL-*.txt).

Files: *
Copyright: The Vantage authors
License: Expat
"""


def put(folder, path, text, mode=0o644):
    full = os.path.join(folder, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(text if isinstance(text, bytes) else text.encode())
    os.chmod(full, mode)


def read(*path):
    with open(os.path.join(*path), "rb") as f:
        return f.read()


def sources(folder, uncommitted):
    """The project's files in `folder`: the last commit's, or as they are now."""
    if uncommitted:
        for path in exe.git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0"):
            if path and os.path.isfile(os.path.join(ROOT, path)):
                put(folder, path, read(ROOT, path))
        return
    data = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=ROOT, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        t.extractall(folder, filter="data")


def libraries(deb, src):
    """The libraries from .venv, each file as its maker published it (by the checksums that came with it), with their licences."""
    for name, version in LIBRARIES.items():
        info = f"{name}-{version}.dist-info"
        place = next((os.path.join(ROOT, ".venv", "lib", d, "site-packages") for d in sorted(os.listdir(os.path.join(ROOT, ".venv", "lib")))
                      if os.path.isdir(os.path.join(ROOT, ".venv", "lib", d, "site-packages", info))), None)
        if place is None:
            sys.exit(f"{name} {version} isn't in .venv: .venv/bin/python -m pip install {name}=={version}. Nothing was built.")
        texts = []
        for path, digest, _ in csv.reader(io.StringIO(read(place, info, "RECORD").decode())):
            if path.startswith(("..", "/")) or not digest or LEFT_OUT.match(path):
                continue
            licence = path.startswith(info) and re.search(r"(?i)/(licen[cs]e|copying)[^/]*$", path)
            if path.startswith(info) and not licence:
                continue
            data = read(place, path)
            if digest != "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode():
                sys.exit(f"{path} in .venv isn't what {name} {version} came with. Nothing was built.")
            if licence:
                texts.append(data)
            else:
                put(deb, f"usr/lib/vantage/{path}", data)
        texts = texts or [read(src, "tools", "licenses", f"{name}.txt")]
        put(deb, f"usr/share/doc/vantage/licenses/{name}.txt", f"{name} {version}\n\n".encode() + b"\n\n".join(texts))


def draw_icons(src):
    """{size: PNG}, drawn by our own code."""
    code = "import sys; from vantage import icon; sys.stdout.buffer.write(icon._png(icon._pixels(int(sys.argv[1]))))"
    drawing = {s: subprocess.Popen([sys.executable, "-B", "-c", code, str(s)], cwd=src, stdout=subprocess.PIPE) for s in ICON_SIZES}
    pictures = {s: p.communicate()[0] for s, p in drawing.items()}
    if any(p.returncode for p in drawing.values()):
        sys.exit("The icons couldn't be drawn. Nothing was built.")
    return pictures


def make(work, stamp, uncommitted):
    """The package's files in work/deb; returns (that folder, Vantage's version, the package's)."""
    src, deb = os.path.join(work, "src"), os.path.join(work, "deb")
    sources(src, uncommitted)
    version = re.search(r'^VERSION = "(\d+\.\d+\.\d+)"', read(src, "vantage", "__init__.py").decode(), re.M)[1]
    when = datetime.fromtimestamp(stamp, timezone.utc)
    full = f"{version}-{when:%Y%m%d.%H%M%S}"  # the time makes every later build of the same version an update
    left = []
    for path in sorted(exe.files_in(src)):
        if PROGRAM.fullmatch(path):
            put(deb, f"usr/lib/vantage/{path}", read(src, path), 0o755 if path.endswith(".sh") else 0o644)
        elif path.startswith("vantage/"):
            left.append(path)
    if left:
        sys.exit(f"Not known whether these belong in the download: {', '.join(left[:9])}. Nothing was built.")
    libraries(deb, src)
    put(deb, "usr/bin/vantage", LAUNCHER, 0o755)
    put(deb, "usr/share/applications/vantage.desktop", MENU)
    for size, png in draw_icons(src).items():
        put(deb, f"usr/share/icons/hicolor/{size}x{size}/apps/vantage.png", png)
    licence = "".join(f" {line.strip() or '.'}\n" for line in read(src, "LICENSE").decode().strip().splitlines())
    put(deb, "usr/share/doc/vantage/copyright", COPYRIGHT + licence)
    put(deb, "usr/share/doc/vantage/THIRD-PARTY-NOTICES.md", read(src, "THIRD-PARTY-NOTICES.md"))
    changes = (f"vantage ({full}) stable; urgency=medium\n\n  * See https://github.com/Jack-Stack420/vantage/releases\n\n"
               f" -- {MAINTAINER}  {when:%a, %d %b %Y %H:%M:%S} +0000\n")
    put(deb, "usr/share/doc/vantage/changelog.Debian.gz", gzip.compress(changes.encode(), 9, mtime=stamp))
    size = sum(os.path.getsize(f) for f in exe.files_in(deb).values())
    put(deb, "DEBIAN/control", CONTROL.format(version=full, size=size // 1024 + 1, maintainer=MAINTAINER))
    put(deb, "DEBIAN/postinst", POSTINST, 0o755)
    put(deb, "DEBIAN/prerm", PRERM, 0o755)
    for where, _, names in os.walk(deb, topdown=False):
        os.chmod(where, 0o755)
        for name in [*names, "."]:
            os.utime(os.path.join(where, name), (stamp, stamp))
    return deb, version, full


def check(deb, words):
    """The names of files that hold one of the private words."""
    pattern = exe.private_pattern(words)
    return [f"{name} holds a name or folder of this PC" for name, full in exe.files_in(deb).items() if pattern.search(read(full))]


def own_place(folder):
    """Environment for a Vantage that can't come near the real home folder, desktop settings or D-Bus."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PYTHON", "XDG_", "DBUS_", "VIRTUAL_ENV", "VANTAGE_")) and k != "WAYLAND_DISPLAY"}
    env.update(HOME=folder, PATH="/usr/bin:/bin", GSETTINGS_BACKEND="memory", GIO_USE_VFS="local", GDK_BACKEND="x11")
    for key, name in (("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
                      ("XDG_RUNTIME_DIR", "run")):
        env[key] = os.path.join(folder, name)
        os.makedirs(env[key], mode=0o700)
    return env


def selftest(path, folder):
    """Unpacks the .deb and runs its self-test there; returns (passed, what it said)."""
    root = os.path.join(folder, "root")
    os.makedirs(root)
    exe.run(["dpkg-deb", "-x", path, root])
    before = sorted(exe.files_in(root))
    subprocess.run(["chmod", "-R", "a-w", root], check=True)  # as it is for a user once installed
    try:
        done = subprocess.run(["dbus-run-session", "--", os.path.join(root, "usr/bin/vantage"), "--selftest"],
                              env=own_place(os.path.join(folder, "home")), cwd=folder, capture_output=True, text=True, errors="replace",
                              timeout=120)
        same = before == sorted(exe.files_in(root))
    finally:
        subprocess.run(["chmod", "-R", "u+w", root], check=True)
    said = (done.stdout + done.stderr).strip() + ("" if same else "\nIt wrote to its own folder.")
    return done.returncode == 0 and "SELFTEST PASS" in done.stdout and "package complete" in done.stdout and same, said


def main(argv):
    uncommitted = "--uncommitted" in argv
    if not uncommitted and exe.git("status", "--porcelain").strip():
        sys.exit("Uncommitted changes: commit first, or try them with --uncommitted. Nothing was built.")
    if not os.environ.get("DISPLAY"):
        sys.exit("No screen (DISPLAY) for the self-test. Nothing was built.")
    os.umask(0o022)
    stamp = int(time.time()) if uncommitted else int(exe.git("log", "-1", "--format=%ct", "HEAD"))
    os.makedirs(OUT, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="vantage-build-") as work:
        deb, version, full = make(work, stamp, uncommitted)
        wrong = check(deb, exe.private_words(work) - {tempfile.gettempdir()})  # /tmp is no name of this PC's
        if wrong:
            sys.exit("\n".join(wrong[:20]) + "\nNothing was built.")
        built, path = os.path.join(work, "built.deb"), os.path.join(OUT, f"Vantage-{version}-linux.deb")
        exe.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", deb, built], env={**os.environ, "SOURCE_DATE_EPOCH": str(stamp)})
        try:
            passed, said = selftest(built, os.path.join(work, "fresh"))
        except (SystemExit, OSError, subprocess.SubprocessError) as e:
            passed, said = False, str(e)
        if not passed:
            sys.exit(f"{said}\nThe unpacked program failed its self-test. Nothing was built.")
        shutil.copyfile(built, path)
    digest = hashlib.sha256(read(path)).hexdigest()
    with open(path + ".sha256", "w", encoding="ascii") as f:
        f.write(f"{digest}  {os.path.basename(path)}\n")
    what = "UNCOMMITTED files (not for a release)" if uncommitted else "commit " + exe.git("rev-parse", "--short", "HEAD").strip()
    print(f"Built {os.path.relpath(path, ROOT)} ({full}) from {what}: {os.path.getsize(path) / 1024:.0f} KB; nothing personal; "
          f"self-test passed. SHA256 {digest}")


if __name__ == "__main__":
    main(sys.argv[1:])
