"""Compilatie naar het MCU-programma: Device houdt de celindeling en de pool bij (zie compiler.py) en maakt de berichten
die alleen de verschillen sturen. De compilatie zelf staat in stappen in devcompile.py; het overnemen van wat er al op de MCU
staat in adopt.py (DeviceAdopt)."""
import copy
import struct

import protocol as proto
from protocol import SPEC, msg_mem_write, msg_prog_commit, msg_prog_write, msg_reset
from adopt import DeviceAdopt
from devcommon import _State, _size_txt
from devcompile import Compilation
from graph import Compiled, Graph, flatten
from nodespec import GraphError, LIM, NBUF, TYPES, ZB_WORDS, mc_role, split_args
from patchpack import VREF


class Device(DeviceAdopt):
    """Beheert de celindeling en de bijbehorende berichten voor een MCU."""

    def __init__(self):
        self.out_cells = LIM["out_cells"]
        self.cells = LIM["cells"]
        self.prog_bytes = LIM["prog_bytes"]
        self.meta_bytes = LIM["meta_bytes"]
        self.supported = None            # None = alles; anders set van type-id's (uit PONG)
        self.pool_fast = LIM["pool_fast_bytes"]   # de pool van de MCU (bytes): snel deel (begint met de cellen) en groot deel
        self.pool_big = LIM["pool_big_bytes"]
        self.dsp_size = {n["id"]: n["dsp"]["size"] for n in SPEC["nodes"] if n.get("dsp")}   # bytes per DaisySP-object (PONG)
        self._s = _State(self.out_cells, self.cells)
        self._need_reset = True
        self._sent = None

    def configure(self, pong: dict):
        """Pas limieten en ondersteunde nodetypes aan op wat de MCU in PONG meldt."""
        self.out_cells, self.cells, self.prog_bytes = pong["out_cells"], pong["cells"], pong["prog_bytes"]
        self.meta_bytes = pong.get("meta_bytes", LIM["meta_bytes"])
        self.supported = set(pong["supported"])
        self.pool_fast, self.pool_big = pong.get("pool_fast", self.pool_fast), pong.get("pool_big", self.pool_big)
        if "dsp_size" in pong:
            self.dsp_size = dict(pong["dsp_size"])
        self.reset()

    def reset(self):
        """Vergeet alles wat de MCU zou hebben (nieuwe sessie): het volgende frames() begint met RESET."""
        self._s = _State(self.out_cells, self.cells)
        self._need_reset = True
        self._sent = None                # (programma, watch_n) dat de MCU nu heeft

    # ---- compileren -------------------------------------------------------
    def compile(self, graph: Graph, dry=False) -> Compiled:
        s = copy.deepcopy(self._s)
        prov = {}
        flat, owner = flatten(graph, prov)            # subpatches opengeklapt: de MCU ziet alleen gewone boxes
        try:
            c = self._compile(flat, s)
        except GraphError as e:
            if e.uid in owner:                        # een fout in een box binnen een subpatch: meld hem op de patcher-box
                e.inner_uid, e.uid = e.uid, owner[e.uid]
            raise
        c.owner = owner
        for fl in c.delays:                           # de vertraagde draden terug naar de (sub)graphs: ook daar oranje
            for gid, l in prov.get(fl, ()):
                c.delay_wires.setdefault(gid, set()).add(l)
        flat_wire = c.wire
        flat_of = {}                                  # getekende draad -> de (eerste) platte draad waar hij in zit
        for fl, parts in prov.items():
            for key in parts:
                flat_of.setdefault(key, fl)
        c.wire = lambda gid, l: flat_wire(flat_of[gid, l]) if (gid, l) in flat_of else []
        unused = s.free | s.pend                      # pend: net vrijgekomen, dit programma gebruikt ze niet meer
        c.cells_used = self.cells - len(unused)
        c.boxes_used = self.out_cells - sum(1 for x in unused if x < self.out_cells)
        if not dry:
            self._s = s
        return c

    # ---- de pool --------------------------------------------------------------------
    def dsp_words(self, type_id) -> int:
        """Woorden (4 bytes, even aantal) die een DaisySP-object van dit type op de MCU inneemt."""
        return (self.dsp_size.get(type_id, 0) + 7) // 8 * 2

    def regions(self, s=None):
        """[(adres, woorden)] van alles wat de indeling `s` (standaard de huidige) in de pool zet, na de cellen."""
        s = s or self._s
        return [tuple(v) for v in s.bufs.values()] + [(a, self.dsp_words(t)) for (t, a, _b) in s.dsp.values()] + \
            [(a, ZB_WORDS) for (_c, a) in s.bw.values()]

    def mem_usage(self):
        """(bytes in gebruik, bytes in de pool): cellen, objecten en buffers."""
        return 4 * (self.cells + sum(n for _a, n in self.regions())), self.pool_fast + self.pool_big

    def _place(self, busy: list, n: int, fast_first: bool):
        """Laagste vrije, even adres voor n woorden in het snelle of grote deel (voorkeur eerst), buiten de cellen en buiten `busy`
        [(begin, eind)]; None als het nergens past."""
        f = self.pool_fast // 4
        parts = [((self.cells + 1) & ~1, f), (f, f + self.pool_big // 4)]
        for lo, hi in (parts if fast_first else parts[::-1]):
            at = lo
            for a, e in sorted(busy):
                if e <= at:
                    continue
                if a >= at + n:
                    break
                at = (e + 1) & ~1
            if at + n <= hi:
                return at
        return None

    def _alloc(self, busy, n, fast_first, what, uid):
        at = self._place(busy, n, fast_first)
        if at is None:
            used, cap = self.mem_usage()
            raise GraphError(f"the memory of the device is full: {what} ({_size_txt(4 * n)}) does not fit "
                             f"({_size_txt(used)} of {_size_txt(cap)} in use)", uid)
        busy.append((at, at + n))
        return at

    def _buffers(self, g, real, spec_of, s, busy):
        """Plaatst de buffers in de pool: (naam -> id, naam -> (adres, grootte)). Een buffer houdt zijn plek en inhoud
        zolang zijn grootte gelijk blijft."""
        decl = {}
        for u in real:
            if spec_of[u]["name"] != "buffer":
                continue
            name = g.nodes[u]["args"][0]
            if name in decl:
                raise GraphError(f"buffer '{name}' is already declared", u)
            nums = split_args(g.nodes[u]["args"])[1]
            decl[name] = (u, int(nums[0]) if nums else int(spec_of[u]["nums"][0]["default"]))
        if len(decl) > NBUF:
            raise GraphError(f"at most {NBUF} buffers")
        layout = {}
        for name, (u, size) in decl.items():
            prev = s.bufs.get(name)
            if prev and prev[1] == size:
                layout[name] = prev
        for name, (u, size) in sorted(decl.items()):
            if name not in layout:
                layout[name] = (self._alloc(busy, size, False, f"buffer '{name}'", u), size)
        s.bufs = layout
        return {n: i for i, n in enumerate(sorted(decl))}, layout

    @staticmethod
    def _lowest(pool: set, n=1, below=None):
        for base in sorted(pool):
            if below is not None and base >= below:
                return None
            if all(base + k in pool for k in range(n)):
                return base
        return None

    @staticmethod
    def _highest(pool: set, n=1):
        for base in sorted(pool, reverse=True):
            if all(base + k in pool for k in range(n)):
                return base
        return None

    def _compile(self, g: Graph, s: _State) -> Compiled:
        return Compilation(self, g, s).run()             # de stappen staan in devcompile.py

    # ---- berichten --------------------------------------------------------
    def frames(self, c: Compiled) -> list:
        """Bytes om te versturen, in volgorde. Roep dit direct na compile() aan, en alleen als de verbinding er is."""
        out = []
        if self._need_reset:
            out.append(msg_reset())
            self._need_reset = False
        # cellen die de editor beheert (constanten, standen van knoppen/sliders/getalboxen, triggers: shadow) bewaart de MCU bij SAVE;
        # de rest zet hij alleen op een beginwaarde (uitgangen en toestand van nieuwe boxes): keep=False
        keep = self._s.shadow
        run = []
        for addr, raw in c.writes:
            k = addr in keep
            if run and (addr != run[-1][0] + 1 or len(run) >= proto.MEM_WRITE_MAX or k != run[-1][2]):
                out.append(msg_mem_write(run[0][0], [r for _, r, _k in run], run[0][2]))
                run = []
            run.append((addr, raw, k))
        if run:
            out.append(msg_mem_write(run[0][0], [r for _, r, _k in run], run[0][2]))
        if self._sent != (c.program, c.watch_n, c.ctrl_len):          # alleen een programmawissel als er echt iets veranderd is
            # De MCU heeft een enkele programmabuffer en staat stil tussen de eerste PROG_WRITE en de COMMIT:
            # stuur dus alleen de stukken die veranderd zijn.
            old = self._sent[0] if self._sent else b""
            for off in range(0, len(c.program), proto.PROG_CHUNK):
                new = c.program[off:off + proto.PROG_CHUNK]
                if old[off:off + proto.PROG_CHUNK] != new:
                    out.append(msg_prog_write(off, new))
            out.append(msg_prog_commit(len(c.program), c.watch_n, c.ctrl_len))
            self._sent = (c.program, c.watch_n, c.ctrl_len)
        return out


def build_mc_table(g: Graph, c: Compiled, cap: int):
    """Bytes voor de mc-tabel in de meta-ruimte van de MCU (zodat multikanaals boxes bij laden uit de MCU terugkomen, ook als de complete patch er niet in past),
    b"" als er geen mc-boxen zijn, of None als het niet in `cap` bytes past."""
    spec_of = {u: TYPES[n["type"]] for u, n in g.nodes.items()}
    virtual = sorted(u for u, sp in spec_of.items() if sp["kind"] == "virtual")
    chan = sorted(u for u, sp in spec_of.items() if mc_role(sp) == "chan" and sp["mc"].get("param") != "buf")
    if not virtual and not chan:
        return b""
    vidx = {u: VREF + i for i, u in enumerate(virtual)}

    def ref(u):
        return vidx[u] if u in vidx else c.chan[u][0]
    out = bytearray()
    for u in virtual:
        x, y = g.nodes[u]["pos"]
        args = [max(0, min(255, int(a))) for a in g.nodes[u]["args"]]
        out += bytes([1, spec_of[u]["id"], len(args)] + args + [max(1, min(255, round(x / 16))), max(1, min(255, round(y / 16)))])
    for u in chan:
        out += bytes([2, spec_of[u]["id"], len(c.chan[u])]) + struct.pack(f"<{len(c.chan[u])}H", *c.chan[u])
    special = set(virtual) | set(chan)
    for src, dst, slot in g.links:
        if src in special or dst in special:
            out += bytes([3]) + struct.pack("<HBHB", ref(src), g.outlet_of((src, dst, slot)), ref(dst), slot)
    return bytes(out) if len(out) <= cap else None
