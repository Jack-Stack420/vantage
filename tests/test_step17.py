"""The release zip (tools\\build-release.py): file times in UTC whatever the PC's time zone, and nothing personal in it.

    python tests\\test_step17.py            everything (a few seconds)
    python tests\\test_step17.py --quick    the same: no real windows here

Builds from the last commit into a temp folder only; release\\ isn't touched.
"""
import getpass
import importlib.util
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("build_release", os.path.join(ROOT, "tools", "build-release.py"))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

NAME = "Vantage-test"
NOTE = "tools/presentmon/PUT-PRESENTMON-HERE.txt"
ZONES = (None, "UTC", "EST5EDT", "JST-9", "NPT-5:45")  # None = as this PC is set


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def commit_utc():
    t = datetime.fromtimestamp(int(git("log", "-1", "--format=%ct", "HEAD")), timezone.utc)
    return (t.year, t.month, t.day, t.hour, t.minute, t.second // 2 * 2)


def built(folder, zone=None):
    path = os.path.join(folder, "test.zip")
    with mock.patch.dict(os.environ):
        os.environ.pop("TZ", None)
        if zone:
            os.environ["TZ"] = zone
        release.build(path, NAME)
    return path


class TestTimes(unittest.TestCase):
    def test_utc_in_every_time_zone(self):
        files = set()
        for zone in ZONES:
            with self.subTest(zone=zone), tempfile.TemporaryDirectory() as tmp:
                path = built(tmp, zone)
                with zipfile.ZipFile(path) as z:
                    self.assertEqual({e.date_time for e in z.infolist()}, {commit_utc()})
                with open(path, "rb") as f:
                    files.add(f.read())
        self.assertEqual(len(files), 1, "the same commit gives the same zip, byte for byte, in every zone")

    def test_local_times_are_refused(self):
        real = release.git

        def local(*args):
            if args[0] != "archive":
                return real(*args)
            return subprocess.run(["git", *args], cwd=ROOT, env={**os.environ, "TZ": "JST-9"}, capture_output=True, text=True,
                                  check=True).stdout
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(release, "git", local):
            path = os.path.join(tmp, "test.zip")
            with self.assertRaises(SystemExit):
                release.build(path, NAME)
            self.assertFalse(os.path.exists(path), "a zip with local times must not be left behind")


class TestNothingPersonal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.zip = zipfile.ZipFile(built(tmp.name))
        cls.addClassCleanup(cls.zip.close)
        cls.files = {e.filename[len(NAME) + 1:]: cls.zip.read(e) for e in cls.zip.infolist() if not e.is_dir()}

    def test_only_the_chosen_committed_files(self):
        committed = set(git("ls-tree", "-r", "-z", "--name-only", "HEAD", "--", *release.INCLUDE).split("\0")) - {""}
        self.assertEqual(set(self.files), committed | {NOTE})
        for e in self.zip.infolist():
            self.assertTrue(e.filename.startswith(NAME + "/"), e.filename)

    def test_no_notes_data_or_logs(self):
        for name in self.files:
            self.assertNotRegex(name, r"(?i)(^|/)(HANDOFF\.md|CLAUDE\.md|history\.md|data|logs|tests|release|\.git[^/]*|"
                                      r"__pycache__)(/|$)|\.(log|db|csv|env|pem|key|exe|pyc)$")

    def test_no_names_or_folders_of_this_pc(self):
        home = os.path.expanduser("~")
        private = {home, home.replace("\\", "/"), getpass.getuser(), socket.gethostname()}
        for name, data in [*self.files.items(), ("the zip's comment", self.zip.comment)]:
            for word in private:
                for encoding in ("utf-8", "utf-16-le"):
                    pattern = rb"(?i)(?<!\w)" + re.escape(word.encode(encoding)) + rb"(?!\w)"
                    # the word itself stays out of the message
                    self.assertIsNone(re.search(pattern, data), f"{name} holds a name or folder of this PC")
            self.assertNotRegex(data, rb"(?i)[a-z]:[\\/]+Users[\\/]+\w", name)

    def test_no_hidden_details(self):
        """Nothing beside the files: no entry comments, and no extra fields but git's UTC time stamp ("UT")."""
        self.assertRegex(self.zip.comment, rb"^[0-9a-f]{40}$")  # git's: the commit
        stamp = int(git("log", "-1", "--format=%ct", "HEAD"))
        for e in self.zip.infolist():
            self.assertEqual(e.comment, b"", e.filename)
            self.assertIn(e.extra, (b"", struct.pack("<2sHBI", b"UT", 5, 1, stamp)), e.filename)

    def test_pictures_carry_no_notes(self):
        pictures = [n for n in self.files if n.endswith(".png")]
        self.assertTrue(pictures)
        for name in pictures:
            data, at, kinds = self.files[name], 8, set()
            while at < len(data):
                size, kind = struct.unpack(">I4s", data[at:at + 8])
                kinds.add(kind)
                at += size + 12
            self.assertFalse(kinds & {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"}, name)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
