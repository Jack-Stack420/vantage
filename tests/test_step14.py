"""The version: one number in vantage\\__init__.py, the same as CHANGELOG.md's newest entry, and shown from there by the
sidebar, Settings > About, the window's title and the tray icon.

    python tests\\test_step14.py            everything (under 1 s)
    python tests\\test_step14.py --quick    the same: no real windows here

Writes nothing.
"""
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vantage import NAME, VERSION, core, tray, uiwin  # noqa: E402

ENTRY = re.compile(r"^## (\d+)\.(\d+)\.(\d+) - (\d{4}-\d\d-\d\d)$", re.M)


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


class TestChangelog(unittest.TestCase):
    def setUp(self):
        self.text = read("CHANGELOG.md")
        self.entries = [((int(a), int(b), int(c)), day) for a, b, c, day in ENTRY.findall(self.text)]

    def test_newest_entry_is_the_version_in_code(self):
        newest = ".".join(map(str, self.entries[0][0]))
        self.assertEqual(VERSION, newest, "VERSION in vantage\\__init__.py and the newest CHANGELOG.md entry must match: "
                                          "every commit that changes the app bumps one and adds the other")

    def test_every_heading_is_an_entry_with_text(self):
        self.assertEqual(len(re.findall(r"^## ", self.text, re.M)), len(self.entries), "## x.y.z - yyyy-mm-dd")
        for part in re.split(r"^## .*$", self.text, flags=re.M)[1:]:
            self.assertRegex(part, r"(?m)^- \S")

    def test_each_version_is_one_step_up(self):
        order = self.entries[::-1]
        self.assertEqual(order[0][0], (0, 1, 0))
        for (old, day), (new, later) in zip(order, order[1:]):
            if (old, new) == ((0, 20, 1), (0, 24, 0)):
                continue  # the Linux version, joined here, had used 0.21 to 0.23 for itself
            major, minor, patch = old
            self.assertIn(new, ((major, minor, patch + 1), (major, minor + 1, 0), (major + 1, 0, 0)), f"after {old}")
            self.assertLessEqual(day, later, new)


class TestOnePlace(unittest.TestCase):
    def test_only_init_holds_the_number(self):
        files = [("vantage.py",)] + [("vantage", n) for n in os.listdir(os.path.join(ROOT, "vantage")) if n.endswith(".py")] \
            + [("vantage", "ui", n) for n in os.listdir(os.path.join(ROOT, "vantage", "ui"))]
        for path in files:
            text = read(*path)
            if path == ("vantage", "__init__.py"):
                self.assertEqual(text.count(f'VERSION = "{VERSION}"'), 1)
                continue
            self.assertNotIn(VERSION, text, path)
            self.assertNotRegex(text, r"(?m)^\s*(?:APP_|__)?VERSION(?:__)?\s*=", path)

    def test_core_tells_the_window(self):
        c = core.Core(selftest=True)
        try:
            hello = c.handle("hello", ())
        finally:
            c.link.close()
        self.assertEqual((hello["name"], hello["version"]), (NAME, VERSION))

    def test_sidebar_and_about(self):
        js = read("vantage", "ui", "app.js")
        self.assertIn('getElementById("version").textContent = `${info.name || "Vantage"} ${info.version || ""}`', js)
        self.assertIn('getElementById("about-version").textContent = info.version', js)

    def test_window_title(self):
        self.assertEqual(uiwin.title({"name": NAME, "version": VERSION}), f"{NAME} {VERSION}")
        self.assertIn("create_window(title(api._hello)", read("vantage", "uiwin.py"))

    def test_core_finds_its_window_whatever_the_version(self):
        def found(text, pid=7):
            with mock.patch.object(core, "win32gui") as gui, mock.patch.object(core, "win32process") as process:
                gui.error = OSError
                gui.EnumWindows.side_effect = lambda each, extra: each(99, extra)
                gui.GetWindowText.return_value = text
                process.GetWindowThreadProcessId.return_value = (1, pid)
                return core.window_of(7)
        self.assertEqual(found(f"{NAME} {VERSION}"), 99)
        self.assertEqual(found(f"{NAME} 99.0.0"), 99, "the files were updated while Vantage runs")
        self.assertEqual(found("Something else"), 0)
        self.assertEqual(found(f"{NAME} {VERSION}", pid=8), 0, "another process")

    def test_tray_hover_text(self):
        t = tray.Tray()
        with mock.patch.object(tray.win32gui, "Shell_NotifyIcon") as notify:
            t._icon(tray.NIM_ADD)
        self.assertEqual(notify.call_args[0][1][-1], f"{NAME} {VERSION} · Running")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a != "--quick"])
