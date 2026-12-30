"""The amdgpu driver's gpu_metrics file, read only. On AMD chips with built-in graphics it also holds the temperature of each
CPU core, which no other file gives a normal user. The layouts are the kernel's (include/kgd_pp_interface.h, gpu_metrics_v2_*
and v3_0); any other one is left alone. 65535 means "not supported" there.
"""
import struct

NONE = 0xFFFF
# (format, content): (core temperatures at, core clocks at, how many places for cores); temperatures in 1/100 °C, clocks in MHz
CORES = {(2, 1): (8, 88, 8), (2, 2): (8, 88, 8), (2, 3): (8, 88, 8), (2, 4): (8, 88, 8), (3, 0): (8, 190, 16)}


def metrics(data):
    """{"integrated": bool or None, "cores": [(°C or None, is it running)], "gfx_power": W or None, "mem": MHz or None}."""
    out = {"integrated": None, "cores": [], "gfx_power": None, "mem": None}
    if len(data) < 4:
        return out
    size, kind, content = struct.unpack_from("<HBB", data)
    if size != len(data):
        return out
    out["integrated"] = kind in (2, 3)
    if (kind, content) in CORES:
        temps_at, clocks_at, n = CORES[kind, content]
        if len(data) >= clocks_at + 2 * n:
            temps, clocks = struct.unpack_from(f"<{n}H", data, temps_at), struct.unpack_from(f"<{n}H", data, clocks_at)
            # 1-130 °C or it isn't in the unit this expects
            out["cores"] = [(t / 100 if 100 < t < 13000 else None, 0 < c < NONE) for t, c in zip(temps, clocks)]
    if (kind, content) == (3, 0) and len(data) >= 188:
        power, clock = struct.unpack_from("<I", data, 124)[0], struct.unpack_from("<H", data, 186)[0]
        out["gfx_power"] = power / 1000 if power < 1_000_000 else None  # milliwatts
        out["mem"] = clock if 0 < clock < NONE else None
    return out


def read(path):
    try:
        with open(path, "rb") as f:
            return metrics(f.read(4096))
    except OSError:
        return metrics(b"")
