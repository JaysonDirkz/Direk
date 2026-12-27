"""MIDI-poorten van Windows (winmm), met alleen de standaardbibliotheek: zo kan de simulator met een echte Daisy praten."""
import ctypes
import queue
import sys
import threading
import time

MIM_DATA, MIM_LONGDATA, CALLBACK_FUNCTION = 0x3C3, 0x3C4, 0x30000
MHDR_DONE = 1
BUFFERS, BUFFER_BYTES = 8, 256             # voor sysex die binnenkomt
LENGTH = {0x80: 3, 0x90: 3, 0xA0: 3, 0xB0: 3, 0xC0: 2, 0xD0: 2, 0xE0: 3}


class MidiError(Exception):
    pass


class _Caps(ctypes.Structure):
    _fields_ = [("mid", ctypes.c_ushort), ("pid", ctypes.c_ushort), ("version", ctypes.c_uint), ("name", ctypes.c_wchar * 32),
                ("rest", ctypes.c_byte * 64)]


class _Hdr(ctypes.Structure):
    """MIDIHDR"""
    _fields_ = [("data", ctypes.c_void_p), ("size", ctypes.c_uint), ("used", ctypes.c_uint), ("user", ctypes.c_size_t),
                ("flags", ctypes.c_uint), ("next", ctypes.c_void_p), ("reserved", ctypes.c_size_t), ("offset", ctypes.c_uint),
                ("more", ctypes.c_size_t * 8)]


def split(data):
    """Bytes -> hele kanaalberichten (met statusbyte) en sysex (F0 ... F7); de rest (realtime, losse databytes) valt weg."""
    out, cur = [], []
    for b in data:
        if b >= 0xF8:
            continue
        if b == 0xF7 and cur[:1] == [0xF0]:
            out.append(bytes(cur + [b]))
            cur = []
            continue
        if b & 0x80:
            cur = [b]
        elif cur:
            cur.append(b)
        if cur and len(cur) == LENGTH.get(cur[0] & 0xF0):
            out.append(bytes(cur))
            cur = cur[:1]                                   # running status
    return out


def _winmm():
    if sys.platform != "win32":
        raise MidiError("--midi werkt alleen op Windows; kies de MIDI-poorten elders in Chrome of Edge")
    w = ctypes.WinDLL("winmm")
    vp, u, sz = ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t
    for d in ("In", "Out"):
        getattr(w, f"midi{d}GetDevCapsW").argtypes = [sz, ctypes.POINTER(_Caps), u]
        getattr(w, f"midi{d}Open").argtypes = [ctypes.POINTER(vp), u, vp, sz, u]
        for f in ("Reset", "Close"):
            getattr(w, f"midi{d}{f}").argtypes = [vp]
    for f in ("midiInPrepareHeader", "midiInUnprepareHeader", "midiInAddBuffer", "midiOutPrepareHeader", "midiOutUnprepareHeader",
              "midiOutLongMsg"):
        getattr(w, f).argtypes = [vp, ctypes.POINTER(_Hdr), u]
    w.midiInStart.argtypes = [vp]
    w.midiOutShortMsg.argtypes = [vp, u]
    return w


def names(w=None):
    """(ingangen, uitgangen): de namen van de poorten, op volgorde."""
    w, out = w or _winmm(), []
    for d in ("In", "Out"):
        row = []
        for i in range(getattr(w, f"midi{d}GetNumDevs")()):
            c = _Caps()
            getattr(w, f"midi{d}GetDevCapsW")(i, ctypes.byref(c), ctypes.sizeof(c))
            row.append(c.name)
        out.append(row)
    return out


class Port:
    """Een ingang en een uitgang (standaard met dezelfde naam). Wat binnenkomt staat in `received` (een bericht per keer)."""
    def __init__(self, name, out=None):
        out = out or name
        self.w, self.name, self.out, self.received = _winmm(), name, out, queue.Queue()
        ins, outs = names(self.w)
        for what, n, there in (("ingang", name, ins), ("uitgang", out, outs)):
            if n not in there:
                raise MidiError(f"MIDI-{what} '{n}' niet gevonden; er is: {', '.join(filter(None, there)) or 'geen'}")
        proto = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t)
        self._cb = proto(self._on_midi)                     # bewaren: Windows roept hem aan
        self.hin, self.hout = ctypes.c_void_p(), ctypes.c_void_p()
        if self.w.midiOutOpen(ctypes.byref(self.hout), outs.index(out), None, 0, 0):
            raise MidiError(f"MIDI-uitgang '{out}' openen mislukt: is hij in gebruik door een ander programma (of een tabblad)?")
        if self.w.midiInOpen(ctypes.byref(self.hin), ins.index(name), ctypes.cast(self._cb, ctypes.c_void_p), 0, CALLBACK_FUNCTION):
            self.w.midiOutClose(self.hout)
            raise MidiError(f"MIDI-ingang '{name}' openen mislukt: is hij in gebruik door een ander programma (of een tabblad)?")
        self.spent, self.bufs = queue.Queue(), []
        for _ in range(BUFFERS):
            mem = ctypes.create_string_buffer(BUFFER_BYTES)
            h = _Hdr(data=ctypes.addressof(mem), size=BUFFER_BYTES)
            self.bufs.append((h, mem))                      # bewaren: Windows schrijft erin
            self.w.midiInPrepareHeader(self.hin, ctypes.byref(h), ctypes.sizeof(h))
            self.w.midiInAddBuffer(self.hin, ctypes.byref(h), ctypes.sizeof(h))
        threading.Thread(target=self._refill, daemon=True).start()
        self.w.midiInStart(self.hin)

    def _refill(self):
        """Geeft gelezen sysex-buffers terug aan Windows; dat mag niet in de callback zelf."""
        while True:
            h = self.spent.get()
            if h is None:
                return
            self.w.midiInAddBuffer(self.hin, h, ctypes.sizeof(_Hdr))

    def _on_midi(self, _h, msg, _inst, p1, _p2):
        if msg == MIM_DATA:
            n = LENGTH.get(p1 & 0xF0)
            if n:
                self.received.put((p1 & 0xFFFFFF).to_bytes(3, "little")[:n])
        elif msg == MIM_LONGDATA:
            h = ctypes.cast(p1, ctypes.POINTER(_Hdr))
            used = h.contents.used
            if used:                                        # 0: midiInReset geeft een lege buffer terug
                self.received.put(ctypes.string_at(h.contents.data, used))
                self.spent.put(h)

    def send(self, data):
        for m in split(data):
            if m[0] == 0xF0:
                self._send_long(m)
            elif self.w.midiOutShortMsg(self.hout, int.from_bytes(m, "little")):
                raise OSError(f"sturen naar '{self.out}' mislukt")

    def _send_long(self, m):
        mem = ctypes.create_string_buffer(m, len(m))
        h = _Hdr(data=ctypes.addressof(mem), size=len(m), used=len(m))
        self.w.midiOutPrepareHeader(self.hout, ctypes.byref(h), ctypes.sizeof(h))
        bad = self.w.midiOutLongMsg(self.hout, ctypes.byref(h), ctypes.sizeof(h))
        end = time.monotonic() + 1
        while not bad and not h.flags & MHDR_DONE:          # pas daarna mag de buffer weg
            if time.monotonic() > end:
                self.w.midiOutReset(self.hout)              # geeft alle buffers terug
                break
            time.sleep(0.001)
        self.w.midiOutUnprepareHeader(self.hout, ctypes.byref(h), ctypes.sizeof(h))
        if bad:
            raise OSError(f"sturen naar '{self.out}' mislukt")

    def close(self):
        self.spent.put(None)
        self.w.midiInReset(self.hin)
        for h, _ in self.bufs:
            self.w.midiInUnprepareHeader(self.hin, ctypes.byref(h), ctypes.sizeof(h))
        self.w.midiInClose(self.hin)
        self.w.midiOutReset(self.hout)
        self.w.midiOutClose(self.hout)
