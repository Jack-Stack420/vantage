"""Builds the release zip: python tools\\build-release.py

Makes release\\Vantage-<version>.zip (and a .sha256 file next to it) from the last commit only, through `git archive`, so
nothing that isn't committed can end up in it: no data\\ folder, no logs, no PresentMon download, no local files. Only what a
user needs to run Vantage goes in (no tests, no notes for developers). It refuses to build from a working tree with uncommitted
changes, so the zip always matches a commit. It changes nothing in git and sends nothing anywhere.

Every file time in the zip is the commit's time in UTC, whatever the PC's time zone: zip times carry no zone, so local ones would
give the builder's zone away. The finished zip is checked for this, and deleted if any time is off.
"""
import hashlib
import os
import subprocess
import sys
import zipfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "release")
# what goes in, as git paths (everything else in the repo stays out)
INCLUDE = ["vantage.py", "Start Vantage.bat", "vantage", "assets", "tools/setup-vantage.ps1", "tools/sensor-reader.ps1",
           "tools/fps-reader.ps1", "tools/power-helper.ps1", "README.md", "LICENSE", "THIRD-PARTY-NOTICES.md",
           "CHANGELOG.md", "RELEASE-NOTES.md", "docs/screenshots"]  # the README's pictures
PRESENTMON_NOTE = ("Put PresentMon-2.6.1-x64.exe here, from\r\n"
                   "https://github.com/GameTechDev/PresentMon/releases/tag/v2.6.1\r\n"
                   "then run the setup (see README.md, \"One-time admin setup\"). It is not included: download it from Intel's\r\n"
                   "official release. The setup checks its SHA256 checksum and Intel's signature before using it.\r\n")


def git(*args):
    """Always in UTC: `git archive` writes the zip's file times in the time zone it runs in."""
    return subprocess.run(["git", *args], cwd=ROOT, env={**os.environ, "TZ": "UTC"}, capture_output=True, text=True,
                          check=True).stdout


def commit_time():
    """The last commit's time in UTC as a zip holds it (whole 2 seconds)."""
    t = datetime.fromtimestamp(int(git("log", "-1", "--format=%ct", "HEAD")), timezone.utc)
    return (t.year, t.month, t.day, t.hour, t.minute, t.second // 2 * 2)


def build(path, name):
    """Writes the last commit's release zip to `path`, everything in it under the folder `name`; returns the entries' names."""
    when = commit_time()
    git("archive", "--format=zip", f"--prefix={name}/", "-o", path, "HEAD", "--", *INCLUDE)
    note = zipfile.ZipInfo(f"{name}/tools/presentmon/PUT-PRESENTMON-HERE.txt", when)
    note.compress_type = zipfile.ZIP_DEFLATED
    note.external_attr = 0o644 << 16
    with zipfile.ZipFile(path, "a") as z:
        z.writestr(note, PRESENTMON_NOTE)
    with zipfile.ZipFile(path) as z:
        entries = z.infolist()
    wrong = [e.filename for e in entries if e.date_time != when]
    if wrong:
        os.remove(path)
        sys.exit(f"File times that aren't the commit's time in UTC: {', '.join(wrong[:5])}. The zip was deleted.")
    return [e.filename for e in entries]


def main():
    sys.path.insert(0, ROOT)
    from vantage import VERSION
    if git("status", "--porcelain", "--untracked-files=no").strip():
        sys.exit("Uncommitted changes: commit first, so the zip matches a commit. Nothing was built.")
    missing = [p for p in INCLUDE if not git("ls-files", "--", p).strip()]
    if missing:
        sys.exit(f"Not committed: {', '.join(missing)}. Nothing was built.")
    name = f"Vantage-{VERSION}"
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, name + ".zip")
    if os.path.exists(path):
        os.remove(path)
    names = build(path, name)
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    with open(path + ".sha256", "w", encoding="ascii", newline="\n") as f:
        f.write(f"{digest}  {name}.zip\n")
    commit = git("rev-parse", "--short", "HEAD").strip()
    print(f"Built {os.path.relpath(path, ROOT)} from commit {commit}: {len(names)} entries, "
          f"{os.path.getsize(path) // 1024} KB, SHA256 {digest}")


if __name__ == "__main__":
    main()
