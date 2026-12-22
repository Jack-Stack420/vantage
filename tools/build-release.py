"""Builds the release zip: python tools\\build-release.py

Makes release\\Vantage-<version>.zip (and a .sha256 file next to it) from the last commit only, through `git archive`, so
nothing that isn't committed can end up in it: no data\\ folder, no logs, no PresentMon download, no local files. Only what a
user needs to run Vantage goes in (no tests, no notes for developers). It refuses to build from a working tree with uncommitted
changes, so the zip always matches a commit. It changes nothing in git and sends nothing anywhere.
"""
import hashlib
import os
import subprocess
import sys
import zipfile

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
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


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
    git("archive", "--format=zip", f"--prefix={name}/", "-o", path, "HEAD", "--", *INCLUDE)
    with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{name}/tools/presentmon/PUT-PRESENTMON-HERE.txt", PRESENTMON_NOTE)
        names = z.namelist()
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    with open(path + ".sha256", "w", encoding="ascii", newline="\n") as f:
        f.write(f"{digest}  {name}.zip\n")
    commit = git("rev-parse", "--short", "HEAD").strip()
    print(f"Built {os.path.relpath(path, ROOT)} from commit {commit}: {len(names)} entries, "
          f"{os.path.getsize(path) // 1024} KB, SHA256 {digest}")


if __name__ == "__main__":
    main()
