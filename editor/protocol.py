"""Framing en berichten tussen PC en MCU (protocol: zie protocol_version in shared/nodes.json).

Frame op de draad:  COBS( cmd | payload | crc8 ) + 0x00
CRC-8: polynoom 0x07, startwaarde 0, over cmd+payload. Alle getallen little-endian.
Celwaarden zijn float32; celadressen, programma-/meta-offsets en -lengtes u16.

PC -> MCU:  PING, RESET, SETTINGS(report_hz, cells_div), MEM_WRITE(addr, n, n x float32), PROG_WRITE(offset, bytes), PROG_COMMIT(len, watch_n),
            SAVE, META_WRITE(offset, bytes) (ondoorzichtige PC-gegevens: posities, de complete patch), DUMP(kind, first, count),
            LEARN(aan)
MCU -> PC:  PONG, ERROR(code, detail), STATS, CELLS(first, n, n x float32), COMMITTED(len), SAVED, DUMP(kind, ...), LEARNED, ACTIVITY
"""
import json
import struct
import sys
from pathlib import Path

# In een gebundelde app (PyInstaller) staan de bestanden in sys._MEIPASS, met shared/nodes.json daaronder (zie direk.spec)
_ROOT = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
SPEC_PATH = _ROOT / "shared" / "nodes.json"


def load_spec(path=SPEC_PATH):
    """Leest nodes.json en vult standaardwaarden in, zodat de rest van de code ze niet hoeft te controleren."""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    for n in spec["nodes"]:
        n.setdefault("aliases", [])
        n.setdefault("legacy", [])          # oude namen: een patch met die naam laadt nog, maar ze staan niet in de keuzelijst
        n.setdefault("targets", ["mcu"])    # ["pc"] = bestaat alleen in de editor (patcher, inlet, outlet)
        n.setdefault("kind", "op")          # "op", "const" (geen instructie, waarde in een cel), "delay" (instructie aan het eind van de sample)
        n.setdefault("args", [n["arg"]] if "arg" in n else [])   # argumenten van een const-achtige box
        n.setdefault("imm", None)
        n.setdefault("state", 0)
        n.setdefault("strs", [])            # leidende tekstargumenten (bijv. buffernaam, modus)
        n.setdefault("nums", [])            # extra getalargumenten die de compiler zelf verwerkt (geen ingang)
        n.setdefault("immlen", 0)           # extra ruwe bytes achter de instructie
        n.setdefault("outs", [])            # meerdere uitgangen (midi.in): elk een eigen cel, dst, dst+1, ...
        n.setdefault("states", False)       # toggle en toggles: getallen achteraan zijn de standen (toggle 0 5 7)
        n.setdefault("count", None)         # "in"/"out": het getal in de box is het aantal (signaal)ingangen of uitgangen (selector, gate)
        for i in n["inputs"]:
            i.setdefault("arg", False)
    return spec


SPEC = load_spec()
BOARD = json.loads(SPEC_PATH.with_name("boards.json").read_text(encoding="utf-8"))["dxc-mother"]   # deze compiler rekent altijd met dit bord
CMD = SPEC["commands"]
EVT = SPEC["events"]
ERR = SPEC["errors"]
ERR_NAMES = {v: k for k, v in ERR.items()}


def crc8(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def cobs_encode(data: bytes) -> bytes:
    out = bytearray([0])
    code_idx, code = 0, 1
    for b in data:
        if b == 0:
            out[code_idx] = code
            code_idx, code = len(out), 1
            out.append(0)
        else:
            out.append(b)
            code += 1
            if code == 0xFF:
                out[code_idx] = code
                code_idx, code = len(out), 1
                out.append(0)
    out[code_idx] = code
    return bytes(out)


def cobs_decode(data: bytes) -> bytes:
    out = bytearray()
    r, n = 0, len(data)
    if n == 0:
        raise ValueError("empty COBS frame")
    while r < n:
        code = data[r]
        r += 1
        if code == 0:
            raise ValueError("zero in COBS frame")
        k = code - 1
        if r + k > n:
            raise ValueError("COBS frame too short")
        out += data[r:r + k]
        r += k
        if code != 0xFF and r < n:
            out.append(0)
    return bytes(out)


def encode_frame(cmd: int, payload: bytes = b"") -> bytes:
    body = bytes([cmd]) + payload
    body += bytes([crc8(body)])
    return cobs_encode(body) + b"\x00"


class FrameParser:
    """Voer ruwe bytes in; krijg (cmd, payload)-tuples terug. Slechte frames worden geteld."""
    MAX_FRAME = 4096      # langer zonder 0-byte is geen frame (ruis): weggooien, zodat de buffer niet eindeloos groeit

    def __init__(self):
        self.buf = bytearray()
        self.bad_frames = 0

    def feed(self, data: bytes):
        frames = []
        for b in data:
            if b != 0:
                if len(self.buf) >= self.MAX_FRAME:
                    self.buf = bytearray()
                    self.bad_frames += 1
                self.buf.append(b)
                continue
            if not self.buf:
                continue
            raw, self.buf = bytes(self.buf), bytearray()
            try:
                body = cobs_decode(raw)
            except ValueError:
                self.bad_frames += 1
                continue
            if len(body) < 2 or crc8(body[:-1]) != body[-1]:
                self.bad_frames += 1
                continue
            frames.append((body[0], body[1:-1]))
        return frames


# ---- waardeformaat ----------------------------------------------------------------
MEM_WRITE_MAX = 16    # cellen per MEM_WRITE-frame
PROG_CHUNK = 64       # bytes per PROG_WRITE-frame
CELLS_CHUNK = 16      # cellen per CELLS-bericht
META_CHUNK = 64       # bytes per META_WRITE-frame


def to_raw(value):
    """Gebruikerswaarde -> celwaarde: afgerond op float32 (wat de MCU er ook van maakt)."""
    return struct.unpack("<f", struct.pack("<f", max(-3.4e38, min(3.4e38, float(value)))))[0]


def u16(v):
    return int(v).to_bytes(2, "little")


def u16_at(b, i=0):
    return int.from_bytes(bytes(b[i:i + 2]), "little")


# ---- PC -> MCU ----------------------------------------------------------------
def msg_mem_write(addr: int, values, keep: bool = True) -> bytes:
    """keep=False (versie 25): toestand die alleen op een beginwaarde gezet wordt; de MCU bewaart die cellen niet bij SAVE."""
    values = list(values)
    assert 1 <= len(values) <= MEM_WRITE_MAX
    n = len(values) | (0 if keep else 0x80)
    return encode_frame(CMD["MEM_WRITE"], struct.pack(f"<HB{len(values)}f", addr, n, *values))


def msg_prog_write(offset: int, data: bytes) -> bytes:
    assert 1 <= len(data) <= PROG_CHUNK
    return encode_frame(CMD["PROG_WRITE"], u16(offset) + bytes(data))


def msg_prog_commit(length: int, watch_n: int, ctrl_len: int = 0) -> bytes:
    """ctrl_len: de eerste bytes van het programma die maar een keer per blok draaien (het blokdeel)."""
    return encode_frame(CMD["PROG_COMMIT"], u16(length) + u16(watch_n) + u16(ctrl_len))


def msg_save() -> bytes:
    return encode_frame(CMD["SAVE"])


def msg_meta_write(offset: int, data: bytes) -> bytes:
    assert 1 <= len(data) <= META_CHUNK
    return encode_frame(CMD["META_WRITE"], u16(offset) + bytes(data))


def msg_learn(on: bool, nrpn: bool = False, any_msg: bool = False) -> bytes:
    """Zet MIDI-learn aan: het eerstvolgende MIDI-bericht komt terug als LEARNED.
    nrpn: wacht alleen op een NRPN (CC 99/98 met daarna CC 6 of 38); losse CC's, noten en bends tellen dan niet.
    any_msg: ook aftertouch, program change en NRPN (als NRPN); een noot pas bij het loslaten, aftertouch ertussen gaat voor."""
    return encode_frame(CMD["LEARN"], bytes([(3 if any_msg else 2 if nrpn else 1) if on else 0]))


def msg_settings(cells_div: int) -> bytes:
    """cells_div: milliseconden tussen twee CELLS-berichten. Het eerste veld (report_hz) negeert de MCU."""
    return encode_frame(CMD["SETTINGS"], struct.pack("<HH", SPEC["report_hz"], cells_div))


def msg_dump(kind: int, first: int = 0, count: int = 0) -> bytes:
    """Vraagt een stuk van de graph op de MCU: DUMP_HEAD, of `count` bytes vanaf `first` van DUMP_PROG, _CELLS (4 per cel) of _META."""
    return encode_frame(CMD["DUMP"], struct.pack("<BHH", kind, first, count))


def msg_reset() -> bytes:
    return encode_frame(CMD["RESET"])


def msg_ping() -> bytes:
    return encode_frame(CMD["PING"])


# ---- MCU -> PC ----------------------------------------------------------------
def decode_cells(payload: bytes):
    first, n = struct.unpack_from("<HB", payload)
    return first, list(struct.unpack_from(f"<{n}f", payload, 3))


def decode_error(payload: bytes):
    detail = u16_at(payload, 1) if len(payload) >= 3 else payload[1]   # detail: celadres of offset in het programma (u16)
    return ERR_NAMES.get(payload[0], f"CODE_{payload[0]}"), detail


def decode_stats(payload: bytes):
    ver, overruns, max_load_us, prog_len, blocksize, rate = struct.unpack_from("<BHHHHI", payload)
    return {"version": ver, "overruns": overruns, "max_load_us": max_load_us, "prog_len": prog_len, "blocksize": blocksize,
            "sample_rate": rate}


def decode_activity(payload: bytes):
    """ACTIVITY: aantal in- en uitgangen, hun piek (0..255), het aantal MIDI-berichten in/uit sinds het vorige bericht, en het laatst ontvangen en het laatst verzonden MIDI-bericht (status, d1, d2), elk met een volgnummer dat
    bij elk bericht ophoogt."""
    nin, at = payload[0], 2 + payload[0] + payload[1]
    m = payload[at:]
    if len(m) < 10:
        raise ValueError("ACTIVITY too short")
    return {"in": list(payload[2:2 + nin]), "out": list(payload[2 + nin:at]), "midi_in": m[0], "midi_out": m[1],
            "last": tuple(m[2:5]), "last_seq": m[5], "last_out": tuple(m[6:9]), "last_out_seq": m[9]}


def msg_board(at: int) -> bytes:
    """De beschrijving van het bord vanaf deze byte (PONG-vlag bit 5)."""
    return encode_frame(CMD["BOARD"], struct.pack("<H", at))


def decode_board(payload: bytes):
    """(vanaf welke byte, hoe lang alles is, een stuk van de beschrijving)"""
    at, total = struct.unpack_from("<HH", payload)
    return at, total, payload[4:]


def decode_pong(payload: bytes):
    """ver, cells u16, out_cells u16, ntypes | prog_bytes u16, meta_bytes u16 | bitmap | prog_len u16, report_hz u16, cells_div u16, sample_rate u32, flags
    | pool_fast u32, pool_big u32 (bytes) | dsp_first, n | n x u16: grootte van elk DaisySP-object in eenheden van 8 bytes (0 = niet ingebouwd)
    | gekozen, kleinste en grootste blok (u16) | n | n x u32: de samplerates die de editor kan kiezen (geen: niet instelbaar)
    | vrije pinnen: digitaal u32, analog.in u16, analog.out u8 (een bit per nummer).
    Alleen de versie is zeker: een andere versie geeft alleen {"version": ...} (de editor meldt dat)."""
    ver = payload[0]
    if ver != SPEC["protocol_version"]:
        return {"version": ver}
    cells, out_cells, ntypes, prog_bytes, meta_bytes = struct.unpack_from("<HHBHH", payload, 1)
    nb = (ntypes + 7) // 8
    caps = {i for i in range(ntypes) if payload[10 + i // 8] >> (i % 8) & 1}
    at = 10 + nb
    prog_len, hz, div, sr, flags = struct.unpack_from("<HHHIB", payload, at)
    at += 11
    fast, big, first, n = struct.unpack_from("<IIBB", payload, at)
    sizes = struct.unpack_from(f"<{n}H", payload, at + 10)
    at += 10 + 2 * n
    block, lo, hi, k = struct.unpack_from("<HHHB", payload, at)
    rates = list(struct.unpack_from(f"<{k}I", payload, at + 7))
    gpio = struct.unpack_from("<IHB", payload, at + 7 + 4 * k)
    return {"version": ver, "block": block, "blocks": (lo, hi), "rates": rates, "cells": cells, "out_cells": out_cells, "prog_bytes": prog_bytes, "meta_bytes": meta_bytes,
            "ntypes": ntypes, "supported": caps, "prog_len": prog_len, "report_hz": hz, "cells_div": div,
            "sample_rate": sr, "flags": flags, "pool_fast": fast, "pool_big": big,
            "dsp_size": {first + k: 8 * v for k, v in enumerate(sizes) if v}, "gpio": gpio}


def msg_overload(mode: int) -> bytes:
    """Wat de audio doet als de patch te zwaar is: 0 rafelig, 1 stilte (PONG-vlag bit 2)."""
    return encode_frame(CMD["OVERLOAD"], bytes([mode & 0xFF]))


def msg_audio(rate: int, block: int) -> bytes:
    """Samplerate en blokgrootte (PONG-vlag bit 3; wat er kan staat in PONG)."""
    return encode_frame(CMD["AUDIO"], struct.pack("<IH", int(rate), int(block)))


def msg_usb_audio(n_in: int, n_out: int) -> bytes:
    """Kanalen USB-audio naar de patch (usb.in) en terug (usb.out): samen 8, of 0 en 0 (PONG-vlag bit 4)."""
    return encode_frame(CMD["USB_AUDIO"], bytes([n_in, n_out]))


def msg_profile(on: bool) -> bytes:
    """Rekentijd per box laten meten (de MCU stuurt dan elke seconde PROFILE) of dat stoppen."""
    return encode_frame(CMD["PROFILE"], bytes([1 if on else 0]))


def decode_profile(payload: bytes):
    """-> {'first', 'ninstr', 'total', 'rest', 'hits'}: steekproeven per instructie vanaf `first` (programmavolgorde) uit een venster van
    `total` steekproeven; `rest` daarvan viel in process() buiten de instructies. hits / total = deel van de rekentijd."""
    first, n, ninstr, total, rest = struct.unpack_from("<HBHII", payload, 0)
    return {"first": first, "ninstr": ninstr, "total": total, "rest": rest, "hits": list(struct.unpack_from(f"<{n}I", payload, 13))}


def decode_learned(payload: bytes):
    """-> (soort, kanaal, nummer): soort 0 = controller, 1 = noot, 2 = pitch bend, 3 = NRPN, 4 = kanaal-aftertouch,
    5 = polyfone aftertouch, 6 = program change; nummer = cc/nootnummer/programma (0 bij bend en kanaal-aftertouch), bij NRPN 0..16383 uit twee bytes (MSB, LSB: het bericht is dan 4 bytes lang)."""
    if payload[0] == 3 and len(payload) >= 4:
        return 3, payload[1], (payload[2] << 7) | payload[3]
    return payload[0], payload[1], payload[2]


def decode_committed(payload: bytes):
    return u16_at(payload) if payload else 0


DUMP_HEAD, DUMP_PROG, DUMP_CELLS, DUMP_META, DUMP_END = range(5)


def decode_dump(payload: bytes):
    """-> (soort, gegevens). HEAD: (plen, watch, blokdeel, overbelasting, meta_len, samplerate, blok, usb in, usb uit); PROG/CELLS/META: (offset in bytes, bytes);
    END: (soort, eerste, aantal, crc32) van het gevraagde stuk."""
    kind = payload[0]
    if kind == DUMP_HEAD:
        return kind, struct.unpack_from("<HHHBHIHBB", payload, 1)
    if kind in (DUMP_PROG, DUMP_CELLS, DUMP_META):
        return kind, (u16_at(payload, 1), bytes(payload[3:]))
    if kind == DUMP_END:
        return kind, struct.unpack_from("<BHHI", payload, 1)
    raise ValueError(f"unknown dump kind {kind}")
