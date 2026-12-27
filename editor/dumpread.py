"""De graph uit de MCU ophalen, in stukken die elk gecontroleerd worden.

Onderweg kan er iets wegvallen zonder dat iemand het meldt: het Windows-stuurprogramma voor seriele poorten (usbser.sys) gooit een half
gevulde leesopdracht weg als er zo'n 13 kB ongelezen klaarstaat (zie DESIGN.md, "Uitlezen"). Daarom vraagt DumpReader steeds een
stuk dat ruim onder die grens blijft, en het volgende pas als het vorige compleet is en de CRC klopt. Anders vraagt hij het opnieuw."""
import struct
import zlib

import protocol as proto

CHUNK = 4096                          # bytes per stuk
WAIT = 0.5                            # seconden zonder nieuw bericht: opnieuw vragen
TRIES = 8                             # zo vaak vragen we hetzelfde stuk; daarna is het ophalen mislukt


class DumpReader:
    """start() geeft het eerste frame; geef elk DUMP-bericht aan feed() en roep tick() regelmatig aan: beide geven het frame dat nu
    gestuurd moet worden, of None. Klaar als `done`, mislukt als `failed`; `retries` telt wat er opnieuw gevraagd is."""

    def __init__(self, prog_bytes, cells, meta_bytes):
        self.buf = {proto.DUMP_PROG: bytearray(prog_bytes), proto.DUMP_CELLS: bytearray(4 * cells), proto.DUMP_META: bytearray(meta_bytes)}
        self.plen = self.watch = self.ctrl = self.ovl = self.rate = self.block = 0
        self.usb = (0, 0)
        self.done = self.failed = False
        self.retries = 0
        self._todo = []                                     # stukken die nog komen: (soort, eerste, aantal)
        self._cur = (proto.DUMP_HEAD, 0, 0)
        self._have = set()                                  # bytes (offsets) van het huidige stuk die binnen zijn
        self._tries, self._deadline = 0, 0.0

    @property
    def prog(self):
        return bytes(self.buf[proto.DUMP_PROG][:self.plen])

    @property
    def meta(self):
        return bytes(self.buf[proto.DUMP_META])

    @property
    def cells(self):
        b = self.buf[proto.DUMP_CELLS]
        return list(struct.unpack(f"<{len(b) // 4}f", b))

    def start(self, now):
        return self._ask(now)

    def _ask(self, now):
        if self._tries >= TRIES:
            self.failed = True
            return None
        self._tries += 1
        self._have = set()
        self._deadline = now + WAIT
        return proto.msg_dump(*self._cur)

    def _again(self, now):
        self.retries += 1
        return self._ask(now)

    def _next(self, now):
        if not self._todo:
            self.done = True
            return None
        self._cur, self._tries = self._todo.pop(0), 0
        return self._ask(now)

    def tick(self, now):
        return None if self.done or self.failed or now < self._deadline else self._again(now)

    def feed(self, kind, data, now):
        if self.done or self.failed:
            return None
        cur, first, count = self._cur
        if kind == proto.DUMP_HEAD:
            if cur != proto.DUMP_HEAD:
                return None                                 # een dubbele kop, van een herhaalde vraag
            self.plen, self.watch, self.ctrl, self.ovl, meta_len, self.rate, self.block, *usb = data
            self.usb = tuple(usb)
            for k, n in ((proto.DUMP_PROG, self.plen), (proto.DUMP_CELLS, len(self.buf[proto.DUMP_CELLS])), (proto.DUMP_META, meta_len)):
                if n > len(self.buf[k]):
                    self.failed = True                      # past niet bij wat de MCU in PONG meldde
                    return None
                self._todo += [(k, o, min(CHUNK, n - o)) for o in range(0, n, CHUNK)]
            return self._next(now)
        if kind == proto.DUMP_END:
            if data[:3] != self._cur:
                return None                                 # van een eerdere vraag
            whole = len(self._have) == count and zlib.crc32(self.buf[cur][first:first + count]) == data[3]
            return self._next(now) if whole else self._again(now)
        at, b = data
        if kind == cur and first <= at and at + len(b) <= first + count:
            self.buf[kind][at:at + len(b)] = b
            self._have.update(range(at, at + len(b)))
            self._deadline = now + WAIT                     # er komt nog iets: een drukke MCU mag er langer over doen
        return None
