"""Gedeeld door device.py, devcompile.py en adopt.py: de toestand van de celindeling (_State) en de codering van instructies."""
from nodespec import LIM


class _State:
    def __init__(self, out_cells, cells):
        self.out = {}            # uid -> (eerste uitgangscel, type)
        self.chs = {}            # uid -> alle uitgangscellen (kanalen) van de box
        self.blocks = {}         # uid -> (basis, n)  toestandscellen
        self.consts = {}         # raw -> cel in de pool
        self.free = set(range(cells))     # een cellenruimte: boxes nemen de laagste cel (< out_cells), toestand en constanten de hoogste
        self.pend = set()
        self.shadow = {}         # cel -> raw voor cellen die de PC zelf beheert (constanten)
        self.bufs = {}           # buffernaam -> (adres, grootte) in woorden in de pool; blijft staan zolang de grootte gelijk is
        self.dsp = {}            # uid -> (type, adres, buffer) van een DaisySP-box: het object op de MCU (buffer = (adres, grootte) of None)
        self.binds = {}          # uid van een bedieningsbox -> (cel van zijn midi.bind, (ch, num, modus, lo, hi, kromme, stap als raw, doelcel))
        self.bw = {}             # draad met blokvertraging -> (cel van zb.rd, adres van de ring in de pool): blijft zolang de draad blijft
        self.holds = {}          # uid van een z in een if -> cel van de kopie voor lezers buiten de if (zie Compilation.hold_z)
        self.seen_holds = []     # na adopt: [(uid van de z, uid van zijn kopie, cel)], voor recall


def _addr(x):
    """Een ingang uit de kanaallijsten: een cel (int) wordt ("a", cel); een gedeelde constante ("c", raw) blijft."""
    return ("a", x) if isinstance(x, int) else x


OB, OB_NONE, OB_ISLAND = 0x7F, 0x7F, 0x80     # ob-byte na dst: bit 7 = per sample (eiland), bit 0..6 = tijdelijke uitgangsbuffer


TMP_ADDR = 0xFF00                                # een ingang vanaf hier is tijdelijke buffer (adres - TMP_ADDR)


NTMP = LIM["tmp_bufs"]


def _enc_len(ins) -> int:
    """Lengte van een instructie in bytes: celadressen ("a"/"c") zijn u16, de rest een byte."""
    return sum(2 if isinstance(x, tuple) else 1 for x in ins)


def prep_words(spec) -> int:
    """Woorden van 4 bytes die een instructie van dit type in het voorbereide programma van de MCU kost (Engine::decode)."""
    extra = bool(spec["imm"] or spec["immlen"]) or spec["cname"] == "NOISE"
    return 3 + len(spec["inputs"]) + (2 if extra else 1 if spec["state"] else 0)


def prep_cap(prog_bytes: int) -> int:
    """Hoeveel woorden de MCU daarvoor heeft (kDecWords in Engine.h): 11/16 woord per byte programma. Patches gebruiken er 0,59 a 0,64."""
    return prog_bytes // 16 * 11


def _size_txt(b: int) -> str:
    return f"{b / 1048576:.1f} MB" if b >= 1048576 else (f"{b / 1024:.1f} kB" if b >= 1024 else f"{b} B")
