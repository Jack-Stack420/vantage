"""Hardware names people can read: brand and model from what a drive, a board, a processor or a graphics card reports about itself.

A name is only cleaned up, never guessed: a part code becomes a product name only if it is in CODES, and every line there was
checked in the maker's or a distributor's parts list. Otherwise the code itself is shown, without what follows it (a computer
maker's own version of the part, firmware). What the hardware reported stays available as "raw".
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
# Makers by their PCI number (pci.ids). Left out on purpose: makers of only the controller chip (Phison, Silicon Motion, Realtek,
# MAXIO, InnoGrit), which is in drives of many brands.
MAKERS = {0x144D: "Samsung", 0x1344: "Micron", 0xC0A9: "Crucial", 0x15B7: "SanDisk", 0x1C5C: "SK hynix", 0x1E0F: "KIOXIA",
          0x1179: "Toshiba", 0x8086: "Intel", 0x025E: "Solidigm", 0x2646: "Kingston", 0x1CC1: "ADATA", 0x1BB1: "Seagate",
          0x1D79: "Transcend", 0x14A4: "Lite-On", 0x1B96: "WD", 0x1F40: "Netac", 0x1CC4: "Union Memory", 0x1B1C: "Corsair"}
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


def drive(raw, maker=None):
    """(brand, model) of a drive from the model it reports and its PCI maker number; "" for what isn't known."""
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
        brand = next((name for pattern, name in PREFIXES if any(re.match(pattern, w) for w in words)), "") or MAKERS.get(maker, "")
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


# ---------------------------------------------------------------- boards and computers, processors, graphics cards
VENDORS = [(r"asus.*", "ASUS"), (r"micro-?star.*|msi", "MSI"), (r"giga-?byte.*", "Gigabyte"), (r"asrock.*", "ASRock"), (r"dell.*", "Dell"),
           (r"lenovo.*", "Lenovo"), (r"hp( inc\.?)?|hewlett.*", "HP"), (r"acer.*", "Acer"), (r"framework.*", "Framework"),
           (r"apple.*", "Apple"), (r"microsoft.*", "Microsoft"), (r"samsung.*", "Samsung"), (r"razer.*", "Razer"), (r"lg.*", "LG"),
           (r"toshiba.*", "Toshiba"), (r"dynabook.*", "Dynabook"), (r"fujitsu.*", "Fujitsu"), (r"huawei.*", "Huawei"), (r"intel.*", "Intel"),
           (r"biostar.*", "Biostar"), (r"supermicro.*", "Supermicro"), (r"system76.*", "System76"), (r"tuxedo.*", "Tuxedo")]
COMPUTERS = {"Dell", "Lenovo", "HP", "Acer", "Framework", "Apple", "Microsoft", "Samsung", "Razer", "LG", "Toshiba", "Dynabook", "Fujitsu",
             "Huawei", "System76", "Tuxedo"}  # their board's name is an internal code: the computer's name says more
BLANK = re.compile(r"(to be filled.*|default string|system (manufacturer|product name|version)|not (applicable|available|specified)|none|n/a|"
                   r"invalid|unknown|undefined|o\.?e\.?m\.?|type1.*|x\.x|notebook|\d(\.\d)*|0+)?", re.I)
SMALL_CASES = {"8", "9", "10", "11", "14", "30", "31", "32"}  # laptop, tablet, ... in chassis_type
BIG_CASES = {"3", "4", "5", "6", "7", "13", "15", "16", "24", "35", "36"}  # desktop, tower, all in one, mini PC, ...


def board(text):
    """A board's or a computer's name with its maker once in front: "ASUS ROG Strix B550-F Gaming"."""
    text = re.sub(r"\s*\((MS-\w+|[A-Z0-9-]{6,})\)", "", _clean(text, 80))
    text = re.sub(r",?\s*\b(co\.?,? ?ltd\.?|inc\.|computer inc\.?|technology|corporation|corp\.)(?=\s|$)", "", text, flags=re.I).strip(" ,")
    first, _, rest = text.partition(" ")
    maker = next((name for pattern, name in VENDORS if re.fullmatch(pattern, first, re.I)), None)
    if maker:
        rest = re.sub(rf"^(international )?({re.escape(maker)}|{re.escape(first)})\s+", "", re.sub(r"^international\s+", "", rest, flags=re.I), flags=re.I)
        return f"{maker} {capitals(rest)}".strip()
    return capitals(text)


def computer(dmi):
    """The name for the Board group from Linux' DMI values {"sys_vendor", "product_name", "product_version", "product_family",
    "board_vendor", "board_name", "chassis_type"}."""
    got = {k: "" if BLANK.fullmatch(_clean(v)) else _clean(v) for k, v in dmi.items()}
    def maker(text):
        return next((name for pattern, name in VENDORS if re.fullmatch(pattern, text, re.I)), text)
    vendor = maker(got.get("sys_vendor", ""))
    if vendor in COMPUTERS or got.get("chassis_type") in SMALL_CASES:
        order = ("product_version", "product_family", "product_name") if vendor == "Lenovo" else ("product_name", "product_family", "board_name")
        name = next((got[k] for k in order if got.get(k)), "")
        if name:
            return board(f"{vendor} {name}")[:60]
    if got.get("board_name"):
        return board(f"{maker(got.get('board_vendor', ''))} {got['board_name']}".strip())[:60]
    return board(f"{vendor} {got.get('product_name', '')}".strip())[:60]


def cpu(text):
    """"Intel Core i5-1234X @ 3.00GHz", without the legal words; "" if not known."""
    return " ".join(re.sub(r"\((?:R|TM)\)|\bCPU\b(?= @)", "", str(text or ""), flags=re.I).split())[:60]


def gpu(text):
    """"NVIDIA Corporation GeForce(R) ..." without the legal words, no word twice in a row."""
    text = re.sub(r"\((r|tm|c)\)|[®™]", " ", _clean(text, 80), flags=re.I)
    text = re.sub(r"\b(Corporation|Corp\.|Inc\.|Advanced Micro Devices,?)\s*", " ", text)
    out = []
    for word in text.split():
        if not out or out[-1].lower() != word.lower():
            out.append(word)
    return " ".join(out)
