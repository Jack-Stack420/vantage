"""Which drives there are and what they say about themselves, from /sys and the udev database: read only, without root. The order
and the names are made from it in ../drives.py, the same as on Windows; this file only collects.

A drive is recognised by the ID the kernel has for it (wwid), or where there is none by its model, size and place. That ID goes
into drives.Register's hash and nowhere else.
"""
import os
import re

from .perf import _read, physical_drives

HIDDEN = re.compile(r"mmcblk\d+(boot\d+|rpmb|gp\d+)")  # parts of a built-in memory chip that only the firmware uses


def _unescape(text):
    """udev writes a space as \\x20."""
    return re.sub(rb"\\x([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]), text.encode()).decode("utf-8", "replace")


class Drives:
    """The number and the facts of every real drive. Used by perf.LinuxSource and hwmon.Sensors, on the readers' one thread. The
    numbers only hold while Vantage runs, as Windows' disk numbers do: what stays with a drive goes by its key (drives.Register)."""

    def __init__(self, sys="/sys", run="/run"):
        self.sys, self.run = sys, run
        self._seen = None   # [(name, diskseq)] the numbers below are for
        self._given = {}    # {(name, diskseq): number}, also of drives that are gone
        self._numbers = []  # [(drive number, name)]
        self._facts = {}    # name: facts without "main"

    def _file(self, name, *path):
        return _read(os.path.join(self.sys, "block", name, *path)).strip()

    def numbered(self):
        """[(drive number, name)]: first their places in the list; one plugged in later gets a new number. The kernel gives every
        drive that is plugged in a new diskseq, so one that took another's name isn't mistaken for it."""
        seen = [(n, self._file(n, "diskseq")) for n in physical_drives(self.sys)]
        if seen != self._seen:
            self._facts = {n: self._ask(n) for n, _ in seen}
            for drive in seen:
                self._given.setdefault(drive, len(self._given))
            self._numbers = [(self._given[drive], drive[0]) for drive in seen if not HIDDEN.fullmatch(drive[0])]
            self._seen = seen
        return self._numbers

    def _ask(self, name):
        device = os.path.realpath(os.path.join(self.sys, "block", name, "device"))
        card = self._file(name, "device/type")  # of a memory chip: "MMC" is built in, "SD" a card
        bus = ("USB" if re.search(r"/usb\d", device) else "NVMe" if name.startswith("nvme") else {"SD": "SD card", "MMC": "eMMC"}.get(card, "")
               if name.startswith("mmcblk") else "FireWire" if re.search(r"/fw\d", device) else "SATA" if re.search(r"/ata\d", device)
               else "Virtual" if name.startswith(("vd", "xvd")) else "")
        maker, usb = None, bus == "USB"
        if name.startswith("mmcblk"):
            model = self._file(name, "device/name")
        else:
            model = " ".join(self._file(name, "device/model").split())
            vendor = self._file(name, "device/vendor")
            if name.startswith("nvme"):
                try:
                    maker = int(_read(os.path.join(device, "device/vendor")).strip(), 16)
                except ValueError:
                    pass
            else:
                # The kernel cuts a SATA drive's model after 16 letters; udev has all of it
                m = re.search(r"^E:ID_MODEL_ENC=(.*)$", _read(os.path.join(self.run, "udev/data", "b" + self._file(name, "dev"))), re.M)
                whole = " ".join(_unescape(m.group(1)).split()) if m else ""
                model = whole if model and whole.startswith(model) else model
                if vendor and vendor != "ATA" and not vendor.startswith("0x") and not model.lower().startswith(vendor.lower()):
                    model = f"{vendor} {model}"
        serial = self._file(name, "device/serial")
        if len(serial) > 3:
            model = model.replace(serial, " ")
        sectors = self._file(name, "size")
        size = int(sectors) * 512 if sectors.isdigit() else None
        wwid = self._file(name, "wwid") or self._file(name, "device/wwid") or self._file(name, "device/cid")
        place = re.sub(r"/(nvme|host|ata\d|target|mmc_host)[^/]*(?=/|$).*", "", device) if not wwid else ""
        return {"model": model, "maker": maker, "size": size, "ssd": True if bus == "eMMC" else self._solid(name, usb), "nvme": bus == "NVMe", "bus": bus,
                "external": bus in ("USB", "FireWire", "SD card") or self._file(name, "removable") == "1" or self._plugged_in(device),
                "ident": f"{wwid or place}|{model}|{size}"}

    def _plugged_in(self, device):
        """Is it behind a socket on the outside, such as an NVMe case on Thunderbolt? The kernel says so for the PCI devices on the way."""
        top = os.path.realpath(self.sys)
        while device.startswith(top + os.sep):
            if _read(os.path.join(device, "removable")).strip() == "removable":
                return True
            device = os.path.dirname(device)
        return False

    def _solid(self, name, usb):
        """True: SSD, False: hard drive, None: can't be known (USB sticks and memory cards, virtual drives)."""
        spins = self._file(name, "queue/rotational")
        if name.startswith("nvme"):
            return True
        if not name.startswith("sd") or spins not in ("0", "1") or self._file(name, "removable") == "1":
            return None
        if not usb:
            return spins == "0"
        if spins == "0":
            return True
        try:  # Linux says "spins" of every USB drive that doesn't tell; the drive's own page B1 has its speed
            with open(os.path.join(self.sys, "block", name, "device/vpd_pgb1"), "rb") as f:
                page = f.read(6)
        except OSError:
            return None
        return False if len(page) == 6 and int.from_bytes(page[4:6], "big") > 0x400 else None

    def facts(self, mounts, parts=None):
        """{drive number: facts}, "main" for the one the running system (/) is on. mounts: {name: [the folders it is used at]}, parts: {name:
        the folder of a volume it is only a part of} (perf.LinuxSource has both)."""
        numbered = self.numbered()
        main = next((name for _, name in numbered if "/" in mounts.get(name, [])), None)
        return {n: dict(self._facts[name], main=name == main, letters=mounts.get(name, []), part_of=(parts or {}).get(name)) for n, name in numbered}
