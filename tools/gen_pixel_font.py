"""Maakt shared/DirekPixel.ttf: de displayletters van 5 x 7 punten voor de kleurmodi die een pixelscherm nadoen (alleen nog in de branch python-editor).

    python3 tools/gen_pixel_font.py

De letters zijn die van het touchscreen (GLYPHS in touch/panel.js, de bekende 5 x 7 displayletters zoals in Adafruit GFX): per teken vanaf
de spatie 5 kolommen, laagste bit boven. Elk punt is een vierkantje; het raster ertussen tekent de editor. Een teken is precies even breed
als in DejaVuSansMono op dezelfde maat: de boxen houden hun grootte.
"""
import struct
from pathlib import Path

GLYPHS = (
    "000000000000005F00000007000700147F147F14242A7F2A12231308646236495620500008070300001C2241000041221C00"
    "2A1C7F1C2A08083E080800807030000808080808000060600020100804023E5149453E00427F400072494949462141494D33"
    "1814127F1027454545393C4A49493141211109073649494936464949291E0000140000004034000000081422411414141414"
    "004122140802015909063E415D594E7C1211127C7F494949363E414141227F4141413E7F494949417F090909013E41415173"
    "7F0808087F00417F41002040413F017F081422417F404040407F021C027F7F0408107F3E4141413E7F090909063E4151215E"
    "7F09192946264949493203017F01033F4040403F1F2040201F3F4038403F631408146303047804036159494D43007F414141"
    "0204081020004141417F04020102044040404040000307080020545478407F284444383844444428384444287F3854545418"
    "00087E090218A4A49C787F0804047800447D40002040403D007F1028440000417F40007C047804787C080404783844444438"
    "FC1824241818242418FC7C08040408485454542404043F44243C4040207C1C2040201C3C4030403C44281028444C9090907C"
    "4464544C440008364100000077000000413608000201020402"
)
OUT = Path(__file__).resolve().parent.parent / "shared" / "DirekPixel.ttf"
EM, ADVANCE = 2048, 1233                             # de maten van DejaVuSansMono
ASCENT, DESCENT = 1901, -483
DOT = ADVANCE / 6                                    # een punt, met de ruimte ernaast
BASE = 7                                             # rij 7 (de staart van g, j, p, ...) valt onder de basislijn


def glyph(cols):
    """Een glyf-tabel: per punt een vierkant (met de klok mee)."""
    squares = [(c, r) for c, bits in enumerate(cols) for r in range(8) if bits >> r & 1]
    if not squares:
        return b""
    pts, ends = [], []
    for c, r in squares:
        x0, x1, y0, y1 = (round(v * DOT) for v in (c, c + 1, BASE - r - 1, BASE - r))
        pts += [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]
        ends.append(len(pts) - 1)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    deltas = lambda v: b"".join(struct.pack(">h", b - a) for a, b in zip([0] + v, v))
    data = (struct.pack(">hhhhh", len(ends), min(xs), min(ys), max(xs), max(ys)) + struct.pack(f">{len(ends)}H", *ends)
            + struct.pack(">H", 0) + bytes([1]) * len(pts) + deltas(xs) + deltas(ys))
    return data + bytes(-len(data) % 4)


def build():
    chars = [[int(GLYPHS[10 * k + 2 * c:10 * k + 2 * c + 2], 16) for c in range(5)] for k in range(len(GLYPHS) // 10)]
    glyphs = [glyph(chars[ord("?") - 32])] + [glyph(c) for c in chars]           # 0 = een teken dat er niet is
    n, loca = len(glyphs), [0]
    for g in glyphs:
        loca.append(loca[-1] + len(g))
    points = max(bin(sum(b << 8 * i for i, b in enumerate(c))).count("1") for c in chars)
    cmap = struct.pack(">HHHHHHH", 4, 32, 0, 4, 4, 1, 0) + struct.pack(">HHHHHhhHH", 126, 0xFFFF, 0, 32, 0xFFFF, -31, 1, 0, 0)
    name = "Direk Pixel".encode("utf-16-be")
    records = [(1, name), (2, "Regular".encode("utf-16-be")), (4, name), (6, "DirekPixel".encode("utf-16-be"))]
    names, at = b"", 0
    for nid, text in records:
        names += struct.pack(">HHHHHH", 3, 1, 0x409, nid, len(text), at)
        at += len(text)
    tables = {
        b"OS/2": struct.pack(">HhHHH", 3, ADVANCE, 400, 5, 0) + struct.pack(">10h", *[0] * 10) + struct.pack(">h", 0) + bytes(10)
        + struct.pack(">4I", 1, 0, 0, 0) + b"DIRK" + struct.pack(">HHH", 0x40, 32, 126)
        + struct.pack(">hhhHH", ASCENT, DESCENT, 0, ASCENT, -DESCENT) + struct.pack(">2I", 1, 0) + struct.pack(">hhHHH", round(5 * DOT), round(7 * DOT), 0, 32, 0),
        b"cmap": struct.pack(">HHHHI", 0, 1, 3, 1, 12) + cmap,
        b"glyf": b"".join(glyphs),
        b"head": struct.pack(">IIIIHHQQhhhhHHhhh", 0x10000, 0x10000, 0, 0x5F0F3CF5, 3, EM, 0, 0, 0, -round(DOT), ADVANCE, round(BASE * DOT), 0, 6, 2, 1, 0),
        b"hhea": struct.pack(">IhhhHhhhhhhhhhhhH", 0x10000, ASCENT, DESCENT, 0, ADVANCE, 0, 0, ADVANCE, 1, 0, 0, 0, 0, 0, 0, 0, n),
        b"hmtx": struct.pack(">Hh", ADVANCE, 0) * n,
        b"loca": struct.pack(f">{n + 1}I", *loca),
        b"maxp": struct.pack(">IHHHHHHHHHHHHHH", 0x10000, n, 4 * points, points, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0),
        b"name": struct.pack(">HHH", 0, len(records), 6 + len(names)) + names + b"".join(t for _, t in records),
        b"post": struct.pack(">IIhhIIIII", 0x30000, 0, 0, 0, 1, 0, 0, 0, 0),
    }
    total = lambda b: sum(struct.unpack(f">{(len(b) + 3) // 4}I", b + bytes(-len(b) % 4))) & 0xFFFFFFFF
    k = len(tables).bit_length() - 1
    head = struct.pack(">IHHHH", 0x10000, len(tables), 16 << k, k, 16 * len(tables) - (16 << k))
    at, body = 12 + 16 * len(tables), b""
    for tag, data in sorted(tables.items()):
        head += tag + struct.pack(">III", total(data), at + len(body), len(data))
        body += data + bytes(-len(data) % 4)
    font = bytearray(head + body)
    where = at + sum(len(d) + -len(d) % 4 for t, d in sorted(tables.items()) if t < b"head") + 8
    font[where:where + 4] = struct.pack(">I", (0xB1B0AFBA - total(bytes(font))) & 0xFFFFFFFF)
    return bytes(font)


if __name__ == "__main__":
    OUT.write_bytes(build())
    print("geschreven:", OUT)
