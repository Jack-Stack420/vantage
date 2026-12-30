"""Drive names people can read: brand and model from what a drive reports about itself.

A name is only cleaned up, never guessed: a part code becomes a product name only if it is in CODES, and every line there was
checked in the maker's or a distributor's parts list. Otherwise the code itself is shown, without what follows it (a computer
maker's own version of the part, firmware). What the drive reported stays available as "raw" (drives.py).
"""
import re

SPACES = re.compile(r"[\s_]+")
KEEP = {"QVO", "OCZ", "PNY", "XPG", "SK", "WD", "HP", "PC", "MSI", "ROG", "TUF", "MAG", "MPG", "MEG", "AORUS", "OEM", "SE", "DC", "NV",
        "USB", "ITX", "ATX", "LTS", "RAID", "IBM", "ASUS", "AMD", "RTX", "GTX", "ARC", "QEMU", "VBOX", "II", "III", "IV", "VI", "VII", "VIII"}
SPELL = {"WIFI": "WiFi", "KIOXIA": "KIOXIA", "EVO": "Evo", "NVME": "NVMe", "AORUS": "Aorus"}


def _clean(text, limit=60):
    """Printable, single spaces, not too long."""
    return SPACES.sub(" ", "".join(c if c.isprintable() else " " for c in str(text or ""))).strip()[:limit]


def capitals(text):
    """"980 PRO" -> "980 Pro": words all in capitals, except those that are written that way, and codes with digits."""
    def one(word):
        if word.upper() in SPELL:
            return SPELL[word.upper()]
        if word in KEEP or not word.isalpha() or not word.isupper() or len(word) < 3 or not re.search("[AEIOUY]", word):
            return word
        return word.capitalize()
    text = re.sub(r"\bWI-FI\b", "Wi-Fi", text)
    return " ".join("-".join(one(part) for part in word.split("-")) for word in text.split(" "))


# ---------------------------------------------------------------- drives
# The brand as it is written in the model -> as people know it. Longest first where one begins with another.
BRANDS = [(r"western digital|wdc|wd(?=[ -])", "WD"), (r"sk ?hynix|hynix", "SK hynix"), (r"samsung", "Samsung"), (r"micron", "Micron"),
          (r"crucial", "Crucial"), (r"san ?disk", "SanDisk"), (r"kioxia", "KIOXIA"), (r"toshiba", "Toshiba"), (r"seagate", "Seagate"),
          (r"hgst", "HGST"), (r"hitachi", "Hitachi"), (r"kingston", "Kingston"), (r"intel", "Intel"), (r"solidigm", "Solidigm"),
          (r"corsair", "Corsair"), (r"a-?data", "ADATA"), (r"sabrent", "Sabrent"), (r"transcend", "Transcend"), (r"lexar", "Lexar"),
          (r"pny", "PNY"), (r"patriot", "Patriot"), (r"team ?group|team(?= )", "TeamGroup"), (r"silicon power", "Silicon Power"),
          (r"gigabyte", "Gigabyte"), (r"lite-?on", "Lite-On"), (r"plextor", "Plextor"), (r"ocz", "OCZ"), (r"apple", "Apple"),
          (r"netac", "Netac"), (r"union ?memory", "Union Memory"), (r"verbatim", "Verbatim"), (r"lacie", "LaCie"), (r"maxtor", "Maxtor")]
# How a maker's part codes begin, for models without a brand in them
PREFIXES = [(r"MZ-?[A-Z0-9]{5,}", "Samsung"), (r"MTFD[A-Z0-9]{5,}", "Micron"), (r"CT\d+\w*SSD\d", "Crucial"),
            (r"ST\d{3,}[A-Z]{2}", "Seagate"), (r"WD[A-Z]*\d+[A-Z0-9]{3,}", "WD"), (r"H[FM]S\d{3}G", "SK hynix"),
            (r"HFM\d{3}G", "SK hynix"), (r"SSD(PE|SC)[A-Z0-9]{5,}", "Intel"), (r"SDSSD\w+", "SanDisk")]
# Part codes whose product name is certain: (the whole code, the product)
CODES = [(r"MTFDKB[A-Z](256|512|1T0)TGW", "2650"),                       # Micron's part catalogue and technical specification
         (r"MTFDKB[A-Z](512|1T0|2T0)TGD", "3500"),                       # Micron's notice PCN 36268
         (r"MTFDKBA(256|512|1T0)TFK", "2450"), (r"MTFDKBA(512|1T0|2T0)TFH", "3400"),
         (r"MTFDKB[A-Z](512|1T0|2T0)QFM", "2400"), (r"MTFDKBA(256|512|1T0)TGE", "2550"), (r"MTFDKB[A-Z](512|1T0|2T0)QGN", "2500"),
         (r"MZVL2(256|512|1T0|2T0)HC\w\w", "PM9A1")]                     # Samsung's OEM drive related to the 980 Pro
CRUCIAL = re.compile(r"CT\d+T?(MX\d{3}|BX\d{3}|P\d)(P?)SSD\d", re.I)     # the product name is inside the code itself
NOISE = {"ssd", "hdd", "nvme", "nvme™", "m.2", "pcie", "pci-e", "sata", "sata3", "ata", "scsi", "disk", "drive", "device", "solid", "state", "hard",
         "internal", "2280", "2230", "2242", "gen3", "gen4", "gen5", "gen3x4", "gen4x4", "gen5x4", "nand", "tlc", "qlc", "usb", "3.0", "3.1", "3.2",
         "2.0", "flash", "mass", "storage", "generic", "general", "udisk", "external", "portable", "sd/mmc", "generic-", "card", "reader", "harddisk"}
SIZE = re.compile(r"\d+([.,]\d+)?(gb|tb|g|t)", re.I)
CODE = re.compile(r"(?=.*[A-Z])(?=[A-Z0-9]*\d)[A-Z0-9]{8,}(-[A-Z0-9-]+)?|[A-Z]{6,}(-[A-Z0-9]*\d[A-Z0-9]*)+")
BRIDGES = re.compile(r"\b(asmt|asmedia|jmicron|realtek|via labs|initio|asm\d+\w*|jms\d+\w*|rtl\d+\w*)\b", re.I)  # the case's chip, not the drive


def drive(raw):
    """(brand, model) of a drive from the model it reports; "" for what isn't known."""
    text = BRIDGES.sub(" ", _clean(raw, 120))
    brand = ""
    for pattern, name in BRANDS:
        found = re.search(rf"(?<![A-Za-z0-9]){pattern}(?![A-Za-z0-9])" if not pattern.endswith(")") else rf"(?<![A-Za-z0-9])(?:{pattern})", text, re.I)
        if found:
            brand = brand or name
            if name == brand:
                text = re.sub(rf"(?<![A-Za-z0-9])(?:{pattern})(?![A-Za-z0-9])", " ", text, flags=re.I)
    words, seen = [], set()
    for word in text.split():
        low = word.lower()
        if low in NOISE or low in seen or SIZE.fullmatch(word) or not re.search(r"[A-Za-z0-9]", word):
            continue
        seen.add(low)
        words.append(word.strip(",;"))
    if not brand:
        brand = next((name for pattern, name in PREFIXES if any(re.match(pattern, w) for w in words)), "")
    out = []
    for word in words:
        crucial = CRUCIAL.fullmatch(word)
        if crucial:
            out.append(crucial.group(1).upper() + (" Plus" if crucial.group(2) else ""))
            continue
        code = CODE.fullmatch(word)
        if not code:
            out.append(word)
            continue
        short = word.split("-")[0]
        product = next((name for pattern, name in CODES if re.fullmatch(pattern, short)), None)
        if product is None and any(re.search(r"\d", w) for w in out):
            continue  # "PC SN730 SDBQNTY-512G-1001": the name is there already
        if product not in out:
            out.append(product or short)
    model = capitals(" ".join(out))[:40].strip()
    if brand == "WD" and re.match(r"WD[A-Z]*\d", model):
        brand = "Western Digital"  # not "WD WD10..."
    return brand, model


def size(count):
    """"512 GB", "2 TB", as on the box; "" if not known."""
    if not count or count < 1e8:
        return ""
    if count < 0.9995e12:
        return f"{count / 1e9:.0f} GB"
    tb = count / 1e12
    if tb < 8.5 and round(tb) <= tb < round(tb) * 1.03:  # sold as 2 TB, holds 2.05
        return f"{round(tb)} TB"
    return f"{tb:.2f}".rstrip("0").rstrip(".") + " TB"
