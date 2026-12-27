"""Het touchscreen: de bediening van een patch als layout voor een los scherm (800 x 480) dat via MIDI met de Daisy praat. Zonder GUI.

  assign(root)        geeft elke bedieningsbox op een pagina een MIDI-adres (in de patch, dus ongedaan te maken en bewaard)
  layout(root)        de layout: een dict die als JSON naar het scherm gaat (of in een bestand)
  pack(layout)        ingepakt voor de meta-ruimte van de Daisy (add_to_meta): het scherm haalt hem daar zelf op, via MIDI
  upload(port, root)  stuurt hem rechtstreeks naar het scherm, over USB-serieel (of socket://localhost:7433 voor de simulator)

Pagina's: elke subpatch op het hoogste niveau met een naam die met "touch" begint (touch.mixer heet daar "mixer"), van boven naar onder.
Zijn die er niet, dan is alle bediening van de hoofdpatch (met die van zijn subpatches) een pagina.

MIDI (details in touch/README.md):
  scherm -> Daisy   de MIDI-learn van de box. Heeft hij die niet, dan maakt assign() er een met "auto": 1: een NRPN op kanaal 16, of
                    een noot (kanaal 16, 15, ...) voor een toggle of trigger.
  Daisy -> scherm   het veld "fb" van de box: een NRPN op kanaal 16 die flatten() verstuurt (graph.add_feedback)."""
import json
import struct
import time
import zlib

import protocol as proto
from canvas import Canvas
from graph import TOUCH_CH, TOUCH_SCAN, TOUCH_SYNC, fb_range, sub_name
from patchpack import PATCH_MAGIC, patch_offset
from nodespec import (LEARN_WIDGETS, TYPES, const_value, grid_cells, grid_shape, grid_words, is_stepped, midi_bind,
                      state_index, states_of, widget_limits)

FORMAT, VERSION = "direk-touch", 1
SCREEN = (800, 480)
TAB_H = 44                             # de balk met pagina's bovenin
MARGIN = 10                            # rand van de pagina
MAX_ZOOM = 6.0                         # een patch met een enkele knop vult niet het hele scherm
MIN_TOUCH = 44                         # kleiner is met een vinger lastig te raken (4,3 inch: ~5 mm)
FIRST_NRPN = 8192                      # automatische nummers beginnen hier: ver van wat een patch zelf gebruikt
MAX_NRPN = 240                         # de MCU onthoudt 256 NRPN's
PUSH = ("trigger", "momentary")         # drukknoppen: aan zolang je drukt, zonder stand om te melden
SHOWN = ("slider", "knob", "num", "toggle") + PUSH


class TouchError(Exception):
    """De layout of het versturen lukt niet; de tekst is voor de gebruiker."""


# ---- de pagina's --------------------------------------------------------------------------------------------------------
def pages(root):
    """[(naam, pad van de subpatch, graph)]"""
    found = []
    for u, n in root.nodes.items():
        name = sub_name(n) if TYPES[n["type"]]["kind"] == "sub" else None
        if name and (name.lower() == "touch" or name.lower().startswith(("touch.", "touch_", "touch-", "touch "))):
            found.append((n["pos"][1], n["pos"][0], u, name[6:].strip() or "touch", n["sub"]))
    if not found:
        return [("direk", (), root)]
    return [(name, (u,), g) for _, _, u, name, g in sorted(found, key=lambda x: x[:3])]


def _placed(cv, g, at, texts):
    """((breedte, hoogte), [(pad, rechthoek)]) van een pagina zoals hij in de patch staat."""
    return cv.arrange(g, at, texts) or ((0, 0), [])


def _items(root):
    """Alle bediening op de pagina's: [(canvas, pad)], een matrix voor zijn cellen."""
    cv = Canvas(root)
    return cv, [p for _, at, g in pages(root) for p, _ in _placed(cv, g, at, False)[1]]


# ---- adressen -----------------------------------------------------------------------------------------------------------
def _all_nodes(g):
    for n in g.nodes.values():
        yield n
        if TYPES[n["type"]].get("grid"):
            yield from grid_cells(n)
        if n.get("sub") is not None:
            yield from _all_nodes(n["sub"])


def linked(root) -> bool:
    """Heeft de patch adressen voor het touchscreen (van assign)?"""
    return any(n.get("fb") is not None or (n.get("learn") or {}).get("auto") for n in _all_nodes(root))


def clear(root) -> int:
    """Haalt de terugmelding en de automatische adressen uit de hele patch; geeft het aantal boxes dat veranderde."""
    count = 0
    for n in _all_nodes(root):
        had = n.pop("fb", None) is not None
        if (n.get("learn") or {}).get("auto"):
            n.pop("learn")
            had = True
        count += had
    return count


def assign(root) -> int:
    """Geeft elke box op een pagina zijn adressen en haalt ze weg bij de rest. Wat al een goed adres heeft houdt het, zodat het scherm bij
    een kleine wijziging niet opnieuw geladen hoeft te worden. Geeft het aantal NRPN's dat in gebruik is."""
    cv, items = _items(root)
    nodes = [(p, cv.node(p)) for p in items]
    keep = {id(n) for _, n in nodes}
    learned = set()                                        # adressen die de gebruiker zelf koos
    for n in _all_nodes(root):
        if id(n) not in keep:
            n.pop("fb", None)
            if (n.get("learn") or {}).get("auto"):
                n.pop("learn")
        lr = n.get("learn")
        if lr and not lr.get("auto"):
            learned.add((lr["kind"], int(lr.get("ch", 1)), int(lr.get("num", 0))))
    used = {num for kind, ch, num in learned if kind == "nrpn" and ch == TOUCH_CH}
    notes = {(ch, num) for kind, ch, num in learned if kind in ("note", "pat")}

    def room(first, count):
        return first + count <= 16384 and not any(k in used for k in range(first, first + count))

    wanted = []
    for p, n in nodes:                                     # eerst wie zijn nummer kan houden
        spec = cv.kind_of(p)
        if cv.is_cell(p):
            continue
        if (spec.get("grid") or spec.get("widget")) not in SHOWN or (spec.get("grid") or spec.get("widget")) in PUSH:
            n.pop("fb", None)                              # een trigger heeft geen stand om te melden
            continue
        rows, cols = grid_shape(n) if cv.is_grid(p) else (1, 1)
        if n.get("fb") is not None and n["fb"] >= FIRST_NRPN and room(n["fb"], rows * cols):
            used.update(range(n["fb"], n["fb"] + rows * cols))
        else:
            wanted.append((n, rows * cols))
    for n, count in wanted:
        first = FIRST_NRPN
        while not room(first, count):
            first += 1
        n["fb"] = first
        used.update(range(first, first + count))
    todo = []
    for p, n in nodes:                                     # dan de kant van het scherm naar de Daisy
        w = cv.kind_of(p).get("widget")
        if w not in LEARN_WIDGETS or cv.is_level(p):
            continue
        lr = n.get("learn")
        if lr and not lr.get("auto") and midi_bind(n, TYPES[n["type"]]) is not None:
            continue
        if w in PUSH or w == "toggle" and not is_stepped(n, TYPES[n["type"]]):
            if lr and lr.get("auto") and lr["kind"] == "note" and (lr["ch"], lr["num"]) not in notes:
                notes.add((lr["ch"], lr["num"]))
            else:
                todo.append(n)
        else:
            num = cv.node(cv.grid_of(p)[0])["fb"] + p[-1] if cv.is_cell(p) else n["fb"]
            n["learn"] = {"kind": "nrpn", "ch": TOUCH_CH, "num": num, "auto": 1}
    free = ((ch, num) for ch in range(16, 0, -1) for num in range(128) if (ch, num) not in notes)
    for n in todo:
        ch, num = next(free, (None, None))
        if ch is None:
            raise TouchError("te veel toggles en triggers voor het touchscreen")
        n["learn"] = {"kind": "note", "ch": ch, "num": num, "auto": 1}
    count = sum(1 for k in used if k >= FIRST_NRPN)
    if count > MAX_NRPN:
        raise TouchError(f"te veel bediening voor het touchscreen: {count} waarden, hoogstens {MAX_NRPN}. Zet alleen wat je nodig hebt in "
                         "subpatches met een naam als touch.mixer")
    return count


# ---- de layout ------------------------------------------------------------------------------------------------------------
def _scale(size, area):
    """Vergroting (x, y): de pagina vult het vlak, maar wordt nooit meer dan twee keer zo breed als hoog uitgerekt (of andersom)."""
    sx, sy = area[0] / max(1.0, size[0]), area[1] / max(1.0, size[1])
    return min(sx, 2 * sy, MAX_ZOOM), min(sy, 2 * sx, MAX_ZOOM)


def _send(n, spec):
    """Wat het scherm stuurt: [soort, kanaal 1..16, nummer], met erachter "raw" als de waarde niet geschaald wordt (getal zonder grenzen)."""
    b = midi_bind(n, spec)
    if b is None:
        return None
    return [n["learn"]["kind"], b[0], b[1]] + (["raw"] if (int(b[2]) >> 3) & 3 == 3 else [])


def _num(v):
    v = round(float(v), 6)
    return int(v) if v.is_integer() else v


def _item(cv, p, r, fb, warn):
    """Een bedieningsbox (of cel) op plek r als onderdeel van de layout; fb: zijn nummer, None zonder terugmelding."""
    n, spec, w = cv.plain_node(p), cv.kind_of(p), cv.kind_of(p)["widget"]
    it = {"t": w, "x": r[0], "y": r[1], "w": r[2], "h": r[3]}
    level = cv.is_level(p)
    states = states_of(n, spec)
    if w == "toggle":
        if is_stepped(n, spec):
            it["t"] = "steps"
        it["v"] = state_index(n.get("val") or 0.0, max(2, len(states)))
        if states:
            it["states"] = [_num(s) for s in states]
    elif w in PUSH:
        it["t"] = "trigger"                                # op het scherm is een momentary gewoon een trigger die je kunt vasthouden
    else:
        lims = widget_limits(n, spec)
        lo, hi = fb_range(n, spec)
        it["lo"], it["hi"], it["v"] = _num(lo), _num(hi), _num(const_value(n, spec))
        if lims is None or lims[1] == float("inf"):
            it["int"] = 1
    if level:
        it["level"] = 1
        it.pop("v", None)
    else:
        it["tx"] = _send(cv.node(p), spec)
        if it["tx"] and it["tx"][0] not in ("nrpn", "cc") and w != "toggle" and w not in PUSH:
            warn.add("een slider, knob of num met MIDI-learn op iets anders dan een CC of NRPN is op het scherm minder precies")
    if fb is not None and w not in PUSH:
        it["rx"] = fb
    if min(r[2], r[3]) < MIN_TOUCH and not level:
        warn.add(f"sommige bediening is kleiner dan {MIN_TOUCH} pixels en lastig te raken; verdeel hem over meer pagina's (touch.a, touch.b)")
    return it


def layout(root, name="", screen=SCREEN):
    """(layout, [waarschuwingen]). Roep eerst assign() aan."""
    cv, warn, out = Canvas(root), set(), []
    pgs, cells = pages(root), 0
    top = TAB_H
    for title, at, g in pgs:
        size, placed = _placed(cv, g, at, bool(at))
        sx, sy = _scale(size, (screen[0] - 2 * MARGIN, screen[1] - top - 2 * MARGIN))
        ox, oy = (screen[0] - size[0] * sx) / 2, top + (screen[1] - top - size[1] * sy) / 2

        def box(r, ox=ox, oy=oy, sx=sx, sy=sy):
            """De rechthoek op het scherm."""
            x0, y0, x1, y1 = ox + r[0] * sx, oy + r[1] * sy, ox + (r[0] + r[2]) * sx, oy + (r[1] + r[3]) * sy
            return [round(x0), round(y0), round(x1) - round(x0), round(y1) - round(y0)]
        items = []
        for p, r in placed:
            n, spec = cv.node(p), cv.kind_of(p)
            if spec["kind"] == "comment":
                text = " ".join(str(a) for a in n["args"])
                x, y, w, h = box(r)
                items.append({"t": "text", "x": x, "y": y, "w": w, "h": h, "s": text})
                continue
            if cv.is_grid(p):
                if spec["grid"] not in PUSH:
                    cells = max(cells, len(grid_cells(n)))
                title_h = cv.title_h(n)
                if title_h:
                    x, y, w, h = box((r[0], r[1], r[2], title_h))
                    items.append({"t": "text", "x": x, "y": y, "w": w, "h": h, "s": grid_words(n)[0]})
                continue
            if spec.get("widget") not in SHOWN:
                warn.add(f"{spec['name']} kan het touchscreen nog niet tonen")
                continue
            if cv.is_cell(p):
                up = cv.node(cv.grid_of(p)[0])
                fb = up["fb"] + p[-1] if up.get("fb") is not None else None
            else:
                fb = n.get("fb")
            it = _item(cv, p, box(r), fb, warn)
            if it["t"] in ("slider", "steps"):             # de richting volgt de vorm in de patch, niet die op het scherm
                it["vert"] = 0 if r[2] > r[3] else 1
            items.append(it)
        out.append({"name": title, "items": items})
    if not any(i["t"] != "text" for pg in out for i in pg["items"]):
        raise TouchError("geen bediening gevonden voor het touchscreen: zet een slider, knob, toggle, trigger of num in de patch")
    return {"format": FORMAT, "version": VERSION, "name": name, "w": screen[0], "h": screen[1], "tab": top,
            "ch": TOUCH_CH, "sync": TOUCH_SYNC, "scan": TOUCH_SCAN, "cells": cells, "pages": out}, sorted(warn)


def dumps(lay) -> bytes:
    return json.dumps(lay, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


# ---- in de Daisy ------------------------------------------------------------------------------------------------------------
# Achter de complete patch in de meta-ruimte (patchpack.py), of op zijn plek als die er niet in past: [NGT1][lengte u32][crc32 u32][zlib(JSON)].
# De firmware kent dit niet: het scherm leest stukken meta met een sysex-verzoek (Engine::metaOut) en zoekt hem zelf, zie find_in_meta.
LAYOUT_MAGIC = b"NGT1"


def pack(lay) -> bytes:
    """Zonder de standen: die vraagt het scherm toch op, en anders was de layout bij elke beweging van een slider een andere."""
    pgs = [dict(p, items=[{k: v for k, v in i.items() if k != "v"} for i in p["items"]]) for p in lay["pages"]]
    z = zlib.compress(dumps(dict(lay, pages=pgs)), 9)
    return LAYOUT_MAGIC + struct.pack("<II", len(z), zlib.crc32(z)) + z


def _meta_at(meta):
    """Waar de layout staat of hoort, of None als de meta-ruimte te klein is."""
    at = patch_offset(len(meta))
    if at is not None and bytes(meta[at:at + 4]) == PATCH_MAGIC:
        at += 8 + struct.unpack_from("<I", meta, at + 4)[0]
    return at


def add_to_meta(meta: bytearray, packed: bytes) -> bool:
    """Zet een ingepakte layout achter de patch in `meta`; False als hij er niet bij past."""
    at = _meta_at(meta)
    if at is None or at + len(packed) > len(meta):
        return False
    meta[at:at + len(packed)] = packed
    return True


def find_in_meta(meta):
    """De layout uit de meta-ruimte, of None. Zo doet het scherm het ook (panel.js), maar dan in stukken van 56 bytes."""
    at = _meta_at(meta)
    if at is None or at + 12 > len(meta) or bytes(meta[at:at + 4]) != LAYOUT_MAGIC:
        return None
    n, crc = struct.unpack_from("<II", meta, at + 4)
    z = bytes(meta[at + 12:at + 12 + n])
    return json.loads(zlib.decompress(z)) if len(z) == n and zlib.crc32(z) == crc else None


# ---- versturen ---------------------------------------------------------------------------------------------------------------
# Dezelfde frames als naar de Daisy (COBS + CRC-8), met eigen nummers, zodat een Daisy op de verkeerde poort ze weigert:
#   HELLO -> READY [versie u8][breedte u16][hoogte u16][hoogstens bytes u32]
#   BEGIN [lengte u32][crc32 u32], DATA [offset u32][bytes], END; het scherm antwoordt op elk met ACK [cmd u8][fout u8] (0 = goed)
HELLO, BEGIN, DATA, END = 0x40, 0x41, 0x42, 0x43
READY, ACK = 0xC0, 0xC1
CHUNK = 512
ACK_ERRORS = {1: "te groot voor het scherm", 2: "verkeerde volgorde", 3: "controlegetal klopt niet", 4: "layout niet te lezen"}


def open_port(port):
    """Een seriele poort, of een adres als socket://localhost:7433 (de simulator)."""
    try:
        import serial
    except ImportError as e:
        raise TouchError("pyserial ontbreekt: pip install pyserial") from e
    try:
        return serial.serial_for_url(port, proto.SPEC["baud"], timeout=0.05)
    except (serial.SerialException, OSError, ValueError) as e:
        raise TouchError(f"{port} openen mislukt: {e}") from e


class Uploader:
    """Praat met het scherm over `ser` (een pyserial-achtig object)."""

    def __init__(self, ser):
        self.ser, self.parser = ser, proto.FrameParser()

    def ask(self, cmd, payload, want, timeout=2.0):
        """Stuurt een frame en wacht op het antwoord."""
        try:
            self.ser.write(proto.encode_frame(cmd, payload))
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                for c, pl in self.parser.feed(self.ser.read(256)):
                    if c == want and (want != ACK or pl[:1] == bytes([cmd])):
                        return pl
        except OSError as e:                               # (ook serial.SerialException)
            raise TouchError(f"verbinding met het touchscreen weg: {e}") from e
        return None

    def hello(self):
        """(versie, breedte, hoogte, hoogstens zoveel bytes)."""
        for _ in range(3):                                 # een bord dat net wakker wordt mist soms de eerste
            r = self.ask(HELLO, b"", READY, 1.0)
            if r is not None and len(r) >= 9:
                ver, w, h, cap = struct.unpack_from("<BHHI", r)
                if ver != VERSION:
                    raise TouchError(f"het touchscreen kent layoutversie {ver}, deze editor {VERSION}: werk de firmware van het scherm bij")
                return ver, w, h, cap
        raise TouchError("geen antwoord van een touchscreen op deze poort")

    def send(self, data: bytes):
        def step(cmd, payload):
            r = self.ask(cmd, payload, ACK, 5.0)
            if r is None or len(r) < 2:
                raise TouchError("het touchscreen antwoordt niet meer")
            if r[1]:
                raise TouchError(f"het touchscreen weigert de layout: {ACK_ERRORS.get(r[1], f'fout {r[1]}')}")
        step(BEGIN, struct.pack("<II", len(data), zlib.crc32(data)))
        for off in range(0, len(data), CHUNK):
            step(DATA, struct.pack("<I", off) + data[off:off + CHUNK])
        step(END, b"")


def upload(port, root, name=""):
    """Maakt de layout op de maat van het scherm op `port` en stuurt hem. Geeft (bytes, waarschuwingen)."""
    ser = open_port(port)
    try:
        up = Uploader(ser)
        _, w, h, cap = up.hello()
        lay, warn = layout(root, name, (w, h))
        data = dumps(lay)
        if len(data) > cap:
            raise TouchError(f"layout te groot voor het scherm ({len(data)} bytes, hoogstens {cap})")
        up.send(data)
        return len(data), warn
    finally:
        ser.close()


class Receiver:
    """De kant van het scherm (de simulator, en het voorbeeld voor de firmware): voer bytes in, krijg antwoorden terug."""

    def __init__(self, on_layout, screen=SCREEN, cap=65536):
        self.on_layout, self.screen, self.cap = on_layout, screen, cap
        self.parser, self.buf, self.want, self.crc = proto.FrameParser(), None, 0, 0

    def feed(self, data: bytes) -> bytes:
        return b"".join(self._frame(c, pl) for c, pl in self.parser.feed(data))

    def _frame(self, cmd, pl):
        if cmd == HELLO:
            self.buf = None
            return proto.encode_frame(READY, struct.pack("<BHHI", VERSION, *self.screen, self.cap))
        if cmd not in (BEGIN, DATA, END):
            return b""
        return proto.encode_frame(ACK, bytes([cmd, self._step(cmd, pl)]))

    def _step(self, cmd, pl):
        if cmd == BEGIN:
            if len(pl) != 8:
                return 2
            self.want, self.crc = struct.unpack("<II", pl)
            self.buf = bytearray() if self.want <= self.cap else None
            return 0 if self.buf is not None else 1
        if self.buf is None:
            return 2
        if cmd == DATA:
            if len(pl) < 4 or struct.unpack_from("<I", pl)[0] != len(self.buf) or len(self.buf) + len(pl) - 4 > self.want:
                return 2
            self.buf += pl[4:]
            return 0
        data, self.buf = bytes(self.buf), None
        if len(data) != self.want or zlib.crc32(data) != self.crc:
            return 3
        try:
            lay = json.loads(data.decode("utf-8"))
            if lay["format"] != FORMAT or lay["version"] != VERSION or not isinstance(lay["pages"], list):
                return 4
        except (ValueError, KeyError, TypeError):
            return 4
        self.on_layout(lay)
        return 0
