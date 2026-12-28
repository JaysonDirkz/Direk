"""Maakt het schijfbeeld voor platform/daisy/DaisyUsbDrive.h: een kleine FAT-schijf DIREK met de editor erop.

    py -3 tools/usb_image.py uit.img [bestand ...]        (standaard: dist/Direk.html en packaging/Lees mij.txt)

Het beeld bevat alleen het gebruikte deel van de schijf; de rest is vrije ruimte en hoeft niet geflasht te worden.
"""
import math
import os
import struct
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECTOR, CLUSTER = 512, 8                     # bytes per sector, sectoren per cluster (4 kB)
ROOM = 0x73F000                              # zoveel past er in de QSPI vanaf 0x900C0000 (8 MB in totaal, zonder de laatste 4 kB: DaisyUsbDrive.h)
ROOT_ENTRIES = 64


def short_name(name, used):
    """Een 8.3-naam bij een lange naam."""
    base, ext = os.path.splitext(name.upper())
    clean = lambda s: "".join(ch for ch in s if ch.isascii() and (ch.isalnum() or ch in "_-"))
    base, ext = clean(base), clean(ext)[:3]
    for k in range(1, 100):
        b = base[:8] if k == 1 and len(base) <= 8 else f"{base[:6]}~{k}"
        s = f"{b:<8}{ext:<3}".encode()
        if s not in used:
            used.add(s)
            return s
    raise ValueError(name)


def dir_entries(name, short, cluster, size, stamp):
    """De mapregels van een bestand: de lange naam (van achter naar voor) en de korte."""
    check = 0
    for ch in short:
        check = (((check & 1) << 7) + (check >> 1) + ch) & 0xFF
    u = name.encode("utf-16-le")
    n = math.ceil(len(u) / 26)
    u = (u + b"\0\0" + b"\xff" * 26)[:26 * n] if len(u) % 26 else u
    out = b""
    for k in range(n, 0, -1):
        p = u[26 * (k - 1):26 * k]
        out += struct.pack("<B10sBBB12sH4s", k | (0x40 if k == n else 0), p[:10], 0x0F, 0, check, p[10:22], 0, p[22:])
    t = time.localtime(stamp)
    d, h = (t.tm_year - 1980) << 9 | t.tm_mon << 5 | t.tm_mday, t.tm_hour << 11 | t.tm_min << 5 | t.tm_sec // 2
    return out + struct.pack("<11sBBBHHHHHHHI", short, 0x01, 0, 0, h, d, d, 0, h, d, cluster, size)


def build(files, room=ROOM):
    """[(naam, bytes, tijd)] -> het beeld (FAT12)."""
    total = room // SECTOR
    fat_len = math.ceil((total // CLUSTER + 2) * 1.5 / SECTOR)
    data_at = 1 + fat_len + ROOT_ENTRIES * 32 // SECTOR
    clusters = (total - data_at) // CLUSTER
    assert total < 65536 and clusters < 4085
    boot = bytearray(SECTOR)
    boot[0:62] = struct.pack("<3s8sHBHBHHBHHHIIBBBI11s8s", b"\xeb\x3c\x90", b"DIREK   ", SECTOR, CLUSTER, 1, 1, ROOT_ENTRIES, total, 0xF8,
                             fat_len, 32, 2, 0, 0, 0x80, 0, 0x29, 0x44495245, b"DIREK      ", b"FAT12   ")
    boot[510:] = b"\x55\xaa"
    fat, root, data = [0xFF8, 0xFFF], struct.pack("<11sB20x", b"DIREK      ", 0x08), b""
    used = set()
    for name, body, stamp in files:
        first, n = len(fat), math.ceil(len(body) / (SECTOR * CLUSTER))
        root += dir_entries(name, short_name(name, used), first if n else 0, len(body), stamp)
        fat += [first + k + 1 for k in range(n - 1)] + ([0xFFF] if n else [])
        data += body + b"\0" * (n * SECTOR * CLUSTER - len(body))
    if len(fat) - 2 > clusters or len(root) > ROOT_ENTRIES * 32:
        raise ValueError(f"past niet: {len(data)} bytes, er is plaats voor {clusters * CLUSTER * SECTOR}")
    packed = bytearray(fat_len * SECTOR)
    for k, v in enumerate(fat):
        at = k * 3 // 2
        w = v << 4 if k & 1 else v
        packed[at] |= w & 0xFF
        packed[at + 1] |= w >> 8
    return bytes(boot) + bytes(packed) + root.ljust(ROOT_ENTRIES * 32, b"\0") + data


def main():
    out, paths = sys.argv[1], sys.argv[2:] or [os.path.join(ROOT, "dist", "Direk.html"), os.path.join(ROOT, "packaging", "Lees mij.txt")]
    files = []
    for p in paths:
        with open(p, "rb") as f:
            files.append((os.path.basename(p), f.read(), os.path.getmtime(p)))
    img = build(files)
    with open(out, "wb") as f:
        f.write(img)
    print(f"{out}: {len(img) / 1048576:.2f} MB van {ROOM / 1048576:.2f} ({', '.join(n for n, _, _ in files)})")


if __name__ == "__main__":
    main()
