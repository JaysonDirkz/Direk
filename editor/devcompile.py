"""Een compilatie naar het MCU-programma, stap voor stap (Device._compile in device.py): controle, de pool, de celindeling,
de volgorde, de blokplanning en de bytes van het programma."""
import copy

from devcommon import NTMP, OB, OB_ISLAND, OB_NONE, TMP_ADDR, _addr, _enc_len, prep_cap, prep_words
from graph import cell_fid, Compiled, Graph, MIDI_OUTS, _tarjan, group_order, plan_blocks
from nodespec import (BINDC, GRID_IN, GRID_READ, GRID_WRITE, grid_words, GRID_OUT, STATE_OUT, states_of, CHANGE_SKIP, CTRL_PURE, HOT, HOT_FREE, HOT_PASS, HOT_STOP, IDLE_OK, IDLE_SKIP, box_cells, grid_cells, grid_shape, BIND, DELAY_ID, DELAY_LATE, DELAY_RD, DELAY_WR, FAST_OBJ, GraphError, IF_FREE, IF_HOLD, IF_SKIP, LOOKUP, TMP_GET, TMP_PUT, TYPES,
    VALUE_WIDGETS, ZB_IDS, ZB_RD, ZB_WORDS, ZB_WR, ZS, buf_mode, const_value, control_rate, holds_value, is_dsp, mc_args_error,
    mc_channels, mc_role, midi_bind, n_inputs_of, n_outs, split_args, to_raw)


def _outs(x):
    """De cellen die instructie x schrijft."""
    if x["b"][0] in (DELAY_WR["id"], ZB_WR["id"]):
        return []                                        # schrijft alleen y terug in de cel van de delay (delay.rd maakt hem)
    return [x["b"][1][1] + k for k in range(max(1, len(TYPES[x["b"][0]]["outs"])))]


CONST = LOOKUP["const"]["id"]
CHANGE_MIN = 3                                           # zoveel instructies heeft een groep minstens: change.skip kost er zelf ook een


def idle_part(eg, an, ctrl_order, names, cond, never=()) -> list:
    """De boxen van het blokdeel die alleen veranderen als er MIDI of iets van de editor binnenkomt: een type uit IDLE_OK, niet in een if, en
    alle ingangen los, constant of van zo'n box (zonder vertraagde draad aan een van beide kanten). Ze komen vooraan, achter idle.skip.
    never: boxen die toch elke tick moeten draaien (een matrix waar een [write] in schrijft)."""
    late = {u for l in an.broken for u in l[:2]}
    ins = {}
    for l in eg.links:
        ins.setdefault(l[1], []).append(l)
    idle = {}
    for u in ctrl_order:
        if names(u) in IDLE_OK and u not in late and u not in never and cond.get(u) is None \
                and all((l[0] in idle or eg.nodes[l[0]]["type"] == CONST) and l not in eg.block_delays for l in ins.get(u, ())):
            idle[u] = True
    return list(idle)


def _inpos(x):
    """De plekken van de ingangen in de bytes van instructie x."""
    sp = TYPES[x["b"][0]]
    first = 3 + (1 if sp["state"] else 0)
    return range(first, first + len(sp["inputs"]))


def through_dacs(g):
    """De uitgang van een dac is dezelfde draad als zijn ingang: wie een dac leest, leest de bron ervan. (graph, omgelegde draad -> de
    getekende draad.) Een dac zonder draad erin geeft zijn eigen waarde; een draad met een vaste vertraging erin houdt de dac als bron."""
    dacs = {u for u, n in g.nodes.items() if TYPES[n["type"]]["name"] in ("dac", "usb.out")}
    into = {l[1]: l for l in g.links if l[1] in dacs and l not in g.block_delays and l not in g.fixed_delays}
    h, drawn = copy.copy(g), {}
    h.links, h.outlets = [], dict(g.outlets)
    h.block_delays, h.fixed_delays = set(g.block_delays), set(g.fixed_delays)
    for l in g.links:
        src, o, seen = l[0], g.outlet_of(l), set()
        while src in into and src not in seen:           # (dacs achter elkaar)
            seen.add(src)
            src, o = into[src][0], g.outlet_of(into[src])
        new = (src, l[1], l[2])
        if src in seen or new == l or l in g.block_delays and g.block_delay_ok(new):
            h.links.append(l)
            continue
        h.links.append(new)
        drawn[new] = l
        h.outlets.pop(l, None)
        if o:
            h.outlets[new] = o
        for d in (h.block_delays, h.fixed_delays):
            if l in d:
                d.discard(l)
                d.add(new)
    return (h, drawn) if drawn else (g, {})


class Compilation:
    """Een compilatie van de opengeklapte graph `g` voor Device `dev`, met de indeling `s` (die hij bijwerkt). run() doet de
    stappen in volgorde; elke stap legt zijn resultaat vast als attributen voor de volgende."""

    def __init__(self, dev, g: Graph, s):
        g, self.drawn = through_dacs(g)
        self.dev, self.g, self.s = dev, g, s
        self.nodes = g.nodes
        self.spec_of = {u: TYPES[n["type"]] for u, n in g.nodes.items()}
        self.fresh, self.writes = set(), {}              # nieuwe cellen; cel -> ruwe beginwaarde die de MCU moet schrijven
        self.memo = {}                                   # kanaallijsten per (box, uitgang)
        # if-boxen: de poorten (uid -> poort van de if eromheen of None), en box -> poort van zijn if (vaste waarden draaien altijd)
        self.gates = {u: next((l[0] for l in g.links if l[1] == u and l[2] == 1), None) for u, n in g.nodes.items() if n.get("gate")}
        self.cond = {u: n["cond"] for u, n in g.nodes.items() if n.get("cond") is not None and self.spec_of[u]["name"] not in IF_FREE}

    def run(self) -> Compiled:
        self.check()
        self.place_pool()
        self.analyze()
        self.find_grids()
        self.place_boxes()
        self.place_block_delays()
        self.place_binds()
        self.order()
        self.order_ctrl()
        self.split_idle()
        self.group_changes()
        self.plan_segments()
        self.build_plan()
        self.place_consts()
        self.write_values()
        return self.result()

    # ---- controle en de pool --------------------------------------------------------
    def check(self):
        """Kent de MCU elk type, kloppen de argumenten, past het aantal boxes. Legt vast welke boxes echt zijn (virtual:
        bus.join/bus.split, alleen draadwerk), hun aantal kanalen (nch) en hun argumenten (resolved)."""
        g, nodes, spec_of, dev = self.g, self.nodes, self.spec_of, self.dev
        for uid, n in nodes.items():
            sp = spec_of[uid]
            tid = LOOKUP[sp["mc"]["base"]]["id"] if sp["kind"] == "mc" else n["type"]
            if dev.supported is not None and sp["kind"] != "virtual" and tid not in dev.supported:
                raise GraphError(f"de MCU-firmware kent '{spec_of[uid]['name']}' niet", uid)
            err = mc_args_error(spec_of[uid], n["args"])
            if err:
                raise GraphError(err, uid)
        for src, dst, slot in g.links:
            if spec_of[src].get("viewer"):
                raise GraphError("een meter heeft geen uitgang", src)
        virtual = self.virtual = {u for u, sp in spec_of.items() if sp["kind"] == "virtual"}
        real = self.real = sorted(u for u in nodes if u not in virtual)
        nch = self.nch = {u: (len(mc_channels(nodes[u], spec_of[u])) if mc_role(spec_of[u]) == "chan" else box_cells(nodes[u], spec_of[u]))
                          for u in real}
        if sum(nch.values()) + len(g.block_delays) > dev.out_cells:   # een draad met blokvertraging telt als een box (een uitgangscel)
            raise GraphError(f"te veel nodes: {sum(nch.values()) + len(g.block_delays)} (max {dev.out_cells})")
        self.resolved = {uid: g.resolve_args(uid) for uid in real}
        if self.gates and dev.supported is not None and not {IF_SKIP["id"], IF_HOLD["id"]} <= dev.supported:
            raise GraphError("de MCU-firmware kent de if-box niet (firmware bijwerken)", min(self.gates))

    def place_pool(self):
        """Buffers en DaisySP-objecten in de pool."""
        dev, s, nodes, spec_of = self.dev, self.s, self.nodes, self.spec_of
        # De pool: wat het draaiende programma gebruikt blijft bezet tot de wissel (de MCU start nieuwe objecten en wist nieuwe
        # buffers voordat het oude programma stopt), dus geheugen dat nu vrijkomt wordt pas bij een volgende compilatie weer uitgedeeld.
        self.busy = [(a, a + n) for a, n in dev.regions(s)]
        self.bufid, self.bufs = dev._buffers(self.g, self.real, spec_of, s, self.busy)
        # DaisySP-objecten: een box houdt zijn adres (en dus zijn toestand op de MCU) zolang type en buffer gelijk blijven; de MCU
        # start een object opnieuw als het niet met hetzelfde type op hetzelfde adres in het draaiende programma zat.
        for uid in list(s.dsp):
            t, _a, b = s.dsp[uid]
            if uid not in nodes or uid in self.virtual or nodes[uid]["type"] != t or self.dsp_buffer(uid) != b:
                del s.dsp[uid]
        for uid in self.real:
            sp = spec_of[uid]
            if not is_dsp(sp) or uid in s.dsp:
                continue
            n = dev.dsp_words(sp["id"])
            at = dev._alloc(self.busy, n, 4 * n <= FAST_OBJ, f"'{sp['name']}'", uid)
            s.dsp[uid] = (sp["id"], at, self.dsp_buffer(uid))

    def dsp_buffer(self, uid):
        """(begin, grootte) van de buffer van een DaisySP-box (looper, granular), of None."""
        if not self.spec_of[uid]["strs"]:
            return None
        name = split_args(self.nodes[uid]["args"])[0][0]
        if name not in self.bufid:
            raise GraphError(f"buffer '{name}' bestaat niet: maak hem met 'buffer {name} grootte'", uid)
        return tuple(self.bufs[name])

    def bufbytes(self, uid):
        """Ruwe bytes achter een buffer/read/write-instructie: id (en adres+grootte, of modus); bij DaisySP: adres (en buffer-id)."""
        n, sp, bufid = self.nodes[uid], self.spec_of[uid], self.bufid
        strs, nums = split_args(n["args"])
        if is_dsp(sp):
            return list(self.s.dsp[uid][1].to_bytes(3, "big")) + ([bufid[strs[0]]] if sp["strs"] else [])
        name = strs[0]
        if sp["name"] == "buffer":
            off, size = self.bufs[name]
            return [bufid[name]] + list(off.to_bytes(3, "big")) + list(size.to_bytes(3, "big"))
        if name not in bufid:
            raise GraphError(f"buffer '{name}' bestaat niet: maak hem met 'buffer {name} grootte'", uid)
        return [bufid[name], buf_mode(sp, strs)]

    # ---- de graph van de echte boxes ------------------------------------------------
    def analyze(self):
        """Volgorde en feedback op de echte boxes (eg, an): een draad via bus.join/bus.split telt als draad van de echte bron."""
        g, nodes, virtual, dev = self.g, self.nodes, self.virtual, self.dev
        self.by_dst = {(d, slot): (src, g.outlet_of((src, d, slot))) for src, d, slot in g.links}
        eg = self.eg = Graph()
        eg.nodes = {u: nodes[u] for u in self.real}
        seen_links = set()
        for src, dst, slot in g.links:
            if dst in virtual:
                continue
            for rs in sorted(self.real_sources(src, set())):
                if (rs, dst, slot) not in seen_links:
                    seen_links.add((rs, dst, slot))
                    eg.links.append((rs, dst, slot))
        eg.fixed_delays = {l for l in g.fixed_delays if l in seen_links}
        for l in g.block_delays:
            why = g.block_delay_ok(l)
            if why:
                raise GraphError(why, l[1])
        eg.block_delays = {l for l in g.block_delays if l in seen_links}
        if eg.block_delays and dev.supported is not None and not {ZB_RD["id"], ZB_WR["id"]} <= dev.supported:
            raise GraphError("de MCU-firmware kent blokvertraging op een draad niet (firmware bijwerken)", min(eg.block_delays)[1])
        self.an = eg.analyze()

    def real_sources(self, u, seen):
        if u not in self.virtual:
            return {u}
        if u in seen:
            return set()
        seen.add(u)
        out = set()
        for (d, _), (src, _o) in self.by_dst.items():
            if d == u:
                out |= self.real_sources(src, seen)
        return out

    def find_grids(self):
        """Matrices met een naam (knobs steps 4 2) en de read- en writeboxen erop: grid_of (box -> matrix) en grid_written."""
        nodes, spec_of, by_dst, dev = self.nodes, self.spec_of, self.by_dst, self.dev
        named, self.grid_of, self.grid_written = {}, {}, set()
        for u in self.real:
            if not spec_of[u].get("grid"):
                continue
            if (u, 3) in by_dst and ((u, 0) in by_dst or (u, 1) in by_dst):
                raise GraphError(f"{spec_of[u]['name']}: kies een cel met index, of met row en col, niet met allebei", u)
            name = grid_words(nodes[u])[0]
            if name is None:
                continue
            if name in named or name in self.bufid:
                raise GraphError(f"de naam '{name}' is al van een andere {'matrix' if name in named else 'buffer'}", u)
            named[name] = u
        for u in self.real:
            what = self.unit_spec(u)["name"]
            m = named.get(split_args(nodes[u]["args"])[0][0]) if what in ("read", "write") else None
            if m is None:
                continue
            kind = spec_of[m]["name"]
            if spec_of[m]["grid"] == "trigger":
                raise GraphError(f"{what}: triggers hebben geen stand om te lezen of te schrijven", u)
            if dev.supported is not None and not {GRID_READ["id"], GRID_WRITE["id"]} <= dev.supported:
                raise GraphError(f"de MCU-firmware kent {what} op een matrix niet (firmware bijwerken)", u)
            if what == "write":
                if (m, 2) in by_dst or (m, 4) in by_dst:
                    raise GraphError(f"write: er zit een draad op {'waarde' if (m, 2) in by_dst else 'stand'} van '{kind} "
                                     f"{grid_words(nodes[m])[0]}'; die schrijft al in de cellen", u)
                self.grid_written.add(m)
            self.grid_of[u] = m

    # ---- de celindeling -------------------------------------------------------------
    def take_cell(self, cell, write=True):
        """Neemt een vrije cel in gebruik: nieuw, en (write) op 0 te zetten."""
        self.s.free.discard(cell)
        self.fresh.add(cell)
        if write:
            self.writes[cell] = 0

    def lowest_cell(self, what, uid):
        """De laagste vrije uitgangscel, in gebruik genomen."""
        cell = self.dev._lowest(self.s.free, below=self.dev.out_cells)
        if cell is None:
            raise GraphError(f"geen vrije cel voor {what}", uid)
        self.take_cell(cell)
        return cell

    def release_node(self, uid):
        s = self.s
        cell, _ = s.out.pop(uid)
        for c in s.chs.pop(uid, [cell]):
            s.pend.add(c)
            s.shadow.pop(c, None)
        if uid in s.blocks:
            base, n = s.blocks.pop(uid)
            s.pend.update(range(base, base + n))

    def place_boxes(self):
        """Uitgangscellen (een per kanaal; aaneengesloten bij meerdere uitgangen) en toestandscellen. Een box houdt zijn cellen
        zolang zijn type en aantal kanalen gelijk blijven."""
        s, nodes, spec_of, nch, dev = self.s, self.nodes, self.spec_of, self.nch, self.dev
        # cellen die vorige keer vrijkwamen zijn nu pas herbruikbaar
        s.free |= s.pend
        s.pend = set()
        for uid in list(s.out):
            if uid not in nodes or uid in self.virtual or s.out[uid][1] != nodes[uid]["type"] \
                    or len(s.chs.get(uid, [0])) != nch[uid]:
                self.release_node(uid)
        for uid in self.real:
            spec = spec_of[uid]
            if uid in s.out:
                continue
            cells = []
            multi = spec["outs"] or states_of(nodes[uid], spec)
            if multi:                                    # meerdere uitgangen (of standen): aaneengesloten cellen (de MCU schrijft dst, dst+1, ...)
                base = dev._lowest(s.free, nch[uid], below=dev.out_cells - nch[uid] + 1)
                if base is None:
                    raise GraphError("geen vrije cellen voor een box", uid)
                cells = list(range(base, base + nch[uid]))
                for cell in cells:
                    self.take_cell(cell)
            for _ in range(0 if multi else nch[uid]):
                cell = dev._lowest(s.free, below=dev.out_cells)
                if cell is None:
                    raise GraphError("geen vrije cel voor een box", uid)
                self.take_cell(cell, spec["kind"] != "const")
                cells.append(cell)
            s.out[uid] = (cells[0], nodes[uid]["type"])
            s.chs[uid] = cells
            if spec["state"]:
                base = dev._highest(s.free, spec["state"])
                if base is None:
                    raise GraphError("geheugen voor toestand is vol", uid)
                for k in range(spec["state"]):
                    self.take_cell(base + k)
                s.blocks[uid] = (base, spec["state"])

    def place_block_delays(self):
        """Draden met blokvertraging: een uitgangscel voor zb.rd (telt als een box) en een ring in de pool (gedeeld met zb.wr;
        de MCU wist hem als hij nieuw is); beide blijven zolang de draad blijft."""
        s, eg = self.s, self.eg
        for l in list(s.bw):
            if l not in eg.block_delays:
                s.pend.add(s.bw.pop(l)[0])               # de ring komt vrij met de volgende compilatie (busy is al gemaakt)
        for l in sorted(eg.block_delays):
            if l in s.bw:
                continue
            c = self.lowest_cell("een draad met blokvertraging", l[1])
            s.bw[l] = (c, self.dev._alloc(self.busy, ZB_WORDS, True, "blokvertraging", l[1]))
        self.bw_id = {}                                  # draad -> (nummer zb.rd, nummer zb.wr) in deze compilatie (negatief)
        self.bw_of = {}                                  # nummer -> (draad, 'rd'/'wr')
        for k, l in enumerate(sorted(eg.block_delays)):
            self.bw_id[l] = (-(ZB_IDS + 2 * k), -(ZB_IDS + 2 * k + 1))
            self.bw_of[self.bw_id[l][0]], self.bw_of[self.bw_id[l][1]] = (l, "rd"), (l, "wr")
        self.bw_in = {(l[1], l[2]): s.bw[l][0] for l in eg.block_delays}   # (lezer, ingang) -> cel van zb.rd

    def place_binds(self):
        """MIDI-learn op bedieningsboxen: per box een midi.bind-instructie met een eigen cel (de laatst geziene MIDI-waarde + 1).
        Een nieuwe of gewijzigde koppeling krijgt een nieuwe cel (0), zodat de box pas bij het volgende bericht meegaat."""
        s, nodes, spec_of, dev = self.s, self.nodes, self.spec_of, self.dev
        binds = {}
        self.bind_box = {}                               # koppeling -> de box (bij een cel van een matrix: de matrix)
        for uid in self.real:
            if spec_of[uid].get("grid"):                 # per cel; key: ..., de cel van de stand, en waar de matrix ziet welke cel het was
                base, touch = s.out[uid][0] + GRID_OUT, s.blocks[uid][0] + 2
                for k, c in enumerate(grid_cells(nodes[uid])):
                    b = midi_bind(c, TYPES[c["type"]])
                    if b is not None:
                        f = cell_fid(uid, k)
                        self.bind_box[f] = uid
                        binds[f] = tuple(to_raw(x) for x in (b[0], b[1], b[2] + 32 * k, b[3], b[4])) + (base + k, touch)
                continue
            b = midi_bind(nodes[uid], spec_of[uid])
            if b is None:
                continue
            if dev.supported is not None and BIND["id"] not in dev.supported:
                raise GraphError("de MCU-firmware kent MIDI-learn op bedieningsboxen niet (firmware bijwerken)", uid)
            target = s.blocks[uid][0] if spec_of[uid]["widget"] == "trigger" else self.value_cell(uid)
            binds[uid] = tuple(to_raw(x) for x in b) + (target,)
            self.bind_box[uid] = uid
        for uid in list(s.binds):
            if binds.get(uid) != s.binds[uid][1]:
                s.pend.add(s.binds.pop(uid)[0])
        for uid in sorted(binds):
            if uid not in s.binds:
                s.binds[uid] = (self.lowest_cell("MIDI-learn", uid), binds[uid])

    def value_cell(self, uid):
        """De cel met de stand van een bedieningsbox: zijn uitgang, of bij een toggle met standen de cel erachter."""
        return self.s.out[uid][0] + (STATE_OUT if states_of(self.nodes[uid], self.spec_of[uid]) else 0)

    # ---- kanaallijsten en instructies -----------------------------------------------
    def cells_of(self, u):
        return self.s.chs.get(u) or [self.s.out[u][0]]

    def chan(self, u, outlet=0, stack=()):
        """Kanaallijst van een box (uitgang): de cellen van zijn kanalen; ("c", raw) is een gedeelde constante."""
        key = (u, outlet)
        if key in self.memo:
            return self.memo[key]
        nodes, spec_of, by_dst = self.nodes, self.spec_of, self.by_dst
        if u not in self.virtual:
            r = list(self.cells_of(u))
            if spec_of[u]["outs"]:                       # node met meerdere uitgangen: elke uitgang is een eigen cel
                r = r[outlet:outlet + 1]
            elif states_of(nodes[u], spec_of[u]):        # (de cellen achter de uitgang van een toggle met standen zijn geen kanalen)
                r = r[:1]
        elif key in stack:
            r = []                                       # een lus die alleen uit draadwerk bestaat levert niets
        elif mc_role(spec_of[u]) == "combine":
            r = []
            for slot in range(n_inputs_of(nodes[u], spec_of[u])):
                w = by_dst.get((u, slot))
                r += self.chan(w[0], w[1], stack + (key,)) if w else [("c", 0)]
        else:                                            # split
            w = by_dst.get((u, 0))
            full = self.chan(w[0], w[1], stack + (key,)) if w else []
            sizes = [int(a) for a in nodes[u]["args"]]
            if outlet < len(sizes):
                start = sum(sizes[:outlet])
                r = full[start:start + sizes[outlet]]
            else:
                r = full[sum(sizes):]
        self.memo[key] = r
        return r

    def inlist(self, u, slot, n, default_raw):
        """De n kanalen voor een ingang: te veel kanalen vallen af, te weinig: het laatste wordt herhaald."""
        if (u, slot) in self.bw_in:                      # draad met blokvertraging: de cel van zb.rd
            return [self.bw_in[(u, slot)]] * n
        w = self.by_dst.get((u, slot))
        full = self.chan(w[0], w[1]) if w else []
        if not full:
            return [("c", default_raw)] * n
        return [full[k] if k < len(full) else full[-1] for k in range(n)]

    # programma als lijst instructies met symbolische constanten: eerst MIDI-learn en het blokdeel (een keer per blok), dan het
    # sampledeel in blokken (een box rekent een heel stuk achter elkaar, via tijdelijke buffers) en eilanden (lussen e.d., per sample)
    def state_of(self, uid, n):
        """De toestandscellen (eerste) van een box waarvan het type er zelf geen heeft (z per blok, write op een matrix)."""
        s = self.s
        if uid not in s.blocks:
            st = self.dev._highest(s.free, n)
            if st is None:
                raise GraphError("geheugen voor toestand is vol", uid)
            for k in range(n):
                self.take_cell(st + k)
            s.blocks[uid] = (st, n)
        return s.blocks[uid][0]

    def buf_ins(self, uid, base, cell, ins):
        """read of write (het type `base`) van box uid met uitgang cell en ingangen ins: op een buffer, of op de cellen van een matrix."""
        m = self.grid_of.get(uid)
        if m is None:
            return [base["id"], ("a", cell), OB] + ins + self.bufbytes(uid)
        n, spec = self.nodes[m], self.spec_of[m]
        first = ("a", self.s.out[m][0] + GRID_OUT)
        tail = [buf_mode(self.spec_of[uid], split_args(self.nodes[uid]["args"])[0]), len(grid_cells(n)),
                (len(states_of(n, spec)) or 1) if spec["grid"] in ("toggle", "momentary") else 0]
        if base["name"] == "read":
            return [GRID_READ["id"], ("a", cell), OB] + ins + [first] + tail
        lims = [("c", 0), ("c", 0)] if spec["grid"] in ("toggle", "momentary") else [("c", r) for r in self.resolved[m][0][GRID_IN:GRID_IN + 2]]
        return [GRID_WRITE["id"], ("a", cell), OB, ("a", self.state_of(uid, GRID_WRITE["state"]))] + ins + [first] + lims + tail

    def emit(self, uid, zs=False):
        """De instructie(s) van een box (een per kanaal bij een multikanaals box); zs: een z die buiten een lus per blok draait.
        -uid (negatief): het schrijfdeel van een gesplitste delay; bw_of: lees/schrijfdeel van een draad met blokvertraging."""
        s, by_dst, inlist = self.s, self.by_dst, self.inlist
        if uid in self.bw_of:
            l, part = self.bw_of[uid]
            c, at = s.bw[l]
            adr = list(at.to_bytes(3, "big"))
            if part == "rd":
                return [[ZB_RD["id"], ("a", c), OB] + adr]
            w = by_dst[(l[1], l[2])]
            return [[ZB_WR["id"], ("a", c), OB, _addr(self.chan(w[0], w[1])[0])] + adr]
        if uid < 0 or uid in self.split:
            d = -uid if uid < 0 else uid
            raws_d = self.resolved[d][0]
            cell = self.cells_of(d)[0]

            def inp(slot):
                return _addr(inlist(d, slot, 1, raws_d[slot])[0]) if (d, slot) in by_dst else ("c", raws_d[slot])
            if uid < 0:               # delay.wr: in, feedback, y (de cel van de delay)
                return [[DELAY_WR["id"], ("a", cell), OB, inp(0), inp(2), ("a", cell)] + self.bufbytes(d)]
            return [[DELAY_RD["id"], ("a", cell), OB, inp(1)] + self.bufbytes(d)]
        n, spec = self.nodes[uid], self.spec_of[uid]
        raws, imm = self.resolved[uid]
        cells = self.cells_of(uid)
        if mc_role(spec) == "chan":
            base = LOOKUP[spec["mc"]["base"]]
            param, args = spec["mc"]["param"], mc_channels(n, spec)
            ins_all = inlist(uid, 0, len(cells), to_raw(spec["inputs"][0]["default"])) if spec["inputs"] else None
            out = []
            for k, cell in enumerate(cells):
                ins = []
                for i in range(len(base["inputs"])):
                    ins.append(("c", to_raw(args[k])) if param == i else _addr(ins_all[k]))
                out.append(self.buf_ins(uid, base, cell, ins) if param == "buf" else
                           [base["id"], ("a", cell), OB] + ins + ([int(args[k])] if param == "imm" else []))
            return out
        if zs:
            st = self.state_of(uid, 1)                   # een z krijgt pas toestand als hij per blok draait
            return [[ZS["id"], ("a", cells[0]), OB, ("a", st), _addr(inlist(uid, 0, 1, raws[0])[0]) if (uid, 0) in by_dst else ("c", raws[0])]]
        ins_bytes = [spec["id"], ("a", cells[0]), OB]
        if spec["state"]:
            ins_bytes.append(("a", s.blocks[uid][0]))
        for i, raw in enumerate(raws):
            ins_bytes.append(_addr(inlist(uid, i, 1, raw)[0]) if (uid, i) in by_dst else ("c", raw))
        if spec["name"] in ("read", "write"):
            return [self.buf_ins(uid, spec, cells[0], ins_bytes[3:])]
        if spec["name"] == "num" and holds_value(n, spec):   # getalbox zonder draad: hij leest zijn eigen cel (daar staat de stand)
            ins_bytes[-1] = ("a", cells[0])
        if spec["imm"]:
            ins_bytes.append(imm)
        if spec.get("grid"):                             # welke ingangen een draad hebben: de andere veranderen niets
            ins_bytes += [sum(1 << i for i in range(n_inputs_of(n, spec)) if (uid, i) in by_dst) + (128 if grid_words(n)[1] == "col" else 0), *grid_shape(n)]
            if spec["states"]:
                ins_bytes.append(len(states_of(n, spec)))
        elif spec["states"]:                             # toggle: hoeveel standen, en of index een draad heeft
            ins_bytes.append(len(states_of(n, spec)) + (128 if (uid, 1) in by_dst else 0))
        elif spec["immlen"]:
            ins_bytes += self.bufbytes(uid)
        return [ins_bytes]

    # ---- volgorde en blokplanning ---------------------------------------------------
    def order(self):
        """Blokdeel (ctrl) en sampledeel; delays in een lus gesplitst; met de lees/schrijfdelen van gesplitste delays en blokdraden
        erbij: sample_x, met hun plek in apos."""
        eg, an, spec_of, dev = self.eg, self.an, self.spec_of, self.dev
        ctrl = self.ctrl = control_rate(eg, an, self.nodes, spec_of)
        sample = self.sample = [u for u in an.order if u not in ctrl]
        apos = self.apos = {u: k for k, u in enumerate(an.order)}
        sset = self.sset = set(sample)
        # Een delay waarvan in/feedback uit een box komt die later rekent (een lus door de delay): delay.rd op zijn plek (leest
        # eerst) en delay.wr (-uid) na de laatste bron van in/feedback. Anders gewoon delay (lezen en schrijven samen).
        # Ook een lus via een z (de bron rekent eerder, maar hangt via de z van de delay af): gesplitst kan die lus per blok.
        split = self.split = {}
        comp_of = {}
        if any(spec_of[u]["id"] == DELAY_ID for u in sample):
            for k, comp in enumerate(_tarjan(sample, [l for l in eg.links if l[0] in sset and l[1] in sset and l not in eg.block_delays])):
                for x in comp:
                    comp_of[x] = k
        for u in sample:
            if spec_of[u]["id"] != DELAY_ID:
                continue
            late = [l[0] for l in eg.links if l[1] == u and l[2] in DELAY_LATE and l[0] in sset and l not in eg.block_delays]
            # een z telt niet voor de plek: die rekent per sample als laatste, zijn cel is tot dan de vorige sample
            late_nz = [x for x in late if spec_of[x]["kind"] != "delay"]
            if not any(apos[x] >= apos[u] for x in late_nz) and not any(comp_of[x] == comp_of[u] for x in late):
                continue
            if dev.supported is not None and not {DELAY_RD["id"], DELAY_WR["id"]} <= dev.supported:
                raise GraphError("de MCU-firmware kent een delay in een lus niet (firmware bijwerken)", u)
            split[u] = max(late_nz + [u], key=apos.get)  # delay.wr komt direct na deze box (voor de z's)
        # het sampledeel met de schrijfdelen erbij; blokdraden: zb.rd vooraan (voor alles, dus ook voor zijn zb.wr), zb.wr na de bron
        sample_x = self.sample_x = []
        for k, l in enumerate(sorted(eg.block_delays)):
            sample_x.append(self.bw_id[l][0])
            apos[self.bw_id[l][0]] = -1.0 - (len(eg.block_delays) - k) * 1e-3
        for u in sample:
            sample_x.append(u)
            for d, after in sorted(split.items(), key=lambda kv: apos[kv[0]]):
                if after == u:
                    sample_x.append(-d)
                    apos[-d] = apos[u] + 0.5
        for k, l in enumerate(sorted(eg.block_delays)):
            wid = self.bw_id[l][1]
            if l[0] in sset:                             # na de bron (en voor de z's)
                at = sample_x.index(l[0]) + 1
                apos[wid] = apos[l[0]] + 0.25
            else:                                        # bron uit het blokdeel of een constante: direct na de zb.rd's
                at = len(eg.block_delays)
                apos[wid] = -0.5 + k * 1e-3
            sample_x.insert(at, wid)

    def ctrl_edges(self, base, grids=False):
        """De paren (a, b) uit het blokdeel (base, in volgorde) waarvan a voor b moet blijven. grids: ook een matrix met een naam en de reads en
        writes erop."""
        apos, inb, last = self.apos, set(base), {}
        edges = {(l[0], l[1]) if apos[l[0]] < apos[l[1]] else (l[1], l[0]) for l in self.eg.links
                 if l[0] != l[1] and l[0] in inb and l[1] in inb}
        for u in base:
            name = self.unit_spec(u)["name"]
            if self.spec_of[u].get("grid"):
                strs = [grid_words(self.nodes[u])[0]] if grids and grid_words(self.nodes[u])[0] else []
            else:
                strs = split_args(self.nodes[u]["args"])[0] if self.unit_spec(u)["strs"] else []
            for key in ([("buf", strs[0])] if strs else []) + ([("midi",)] if name in MIDI_OUTS else []):
                if key in last:
                    edges.add((last[key], u))
                last[key] = u
        return edges | {(c, u) for u, c in self.cond.items() if u in inb and c in inb}

    def order_ctrl(self):
        """De volgorde van het blokdeel (ctrl_order). Met if-boxen: elke poort voor zijn inhoud, en de inhoud bij elkaar. Boxen met
        een draad ertussen, een gedeelde buffer of MIDI-uit houden hun onderlinge volgorde (dus ook hun vertragingen)."""
        an, ctrl, apos, cond = self.an, self.ctrl, self.apos, self.cond
        base = self.ctrl_order = [u for u in an.order if u in ctrl]
        if not self.gates:
            return
        for u in sorted(self.gates):
            if u not in ctrl:
                raise GraphError("if: de voorwaarde (eerste ingang) moet block-rate zijn, want de if beslist een keer per tick. Zet de "
                                 "box die hem levert op block-rate (selecteer hem en druk R)", u)
        edges = self.ctrl_edges(base)
        order = group_order(base, edges, apos.get, cond.get)
        if order is None:                                # een box in een if bepaalt (in dezelfde tick) de voorwaarde van die if
            raise GraphError("if: de voorwaarde hangt af van de inhoud van de if zelf; zet er een [z] tussen (dan telt de vorige tick)",
                             min(self.gates))
        self.ctrl_order = order

    def split_idle(self):
        """Het stuk van het blokdeel dat alleen draait na MIDI of een wijziging in de editor (self.idle), vooraan in ctrl_order."""
        dev = self.dev
        self.idle, self.use_idle = [], False
        if dev.supported is None or IDLE_SKIP["id"] in dev.supported:
            idle = idle_part(self.eg, self.an, self.ctrl_order, lambda u: self.unit_spec(u)["name"], self.cond, self.grid_written)
            if len(idle) + len(self.s.binds) > 1:        # (overslaan kost zelf ook een instructie)
                self.idle, self.use_idle = idle, True
                self.ctrl_order = idle + [u for u in self.ctrl_order if u not in set(idle)]

    def group_changes(self):
        """change.skip: verdeelt de boxen zonder toestand achter idle.skip in groepen met dezelfde bronnen (self.cgroup: box -> groep, self.csrc:
        groep -> hoogstens drie cellen) en zet elke groep bij elkaar. Een bron is een cel die uit zichzelf verandert: van een box met toestand,
        een box in een if, of een vergelijking achter iets dat elke tick verandert. Wat van de bediening of MIDI komt telt niet: na een
        gebeurtenis draait elke groep. Een box aan een vertraagde draad of een audio-draad doet niet mee en draait gewoon elke tick."""
        self.cgroup, self.csrc = {}, {}
        dev, eg, apos, cond = self.dev, self.eg, self.apos, self.cond
        if dev.supported is not None and CHANGE_SKIP["id"] not in dev.supported:
            return
        name = lambda u: self.unit_spec(u)["name"]                       # noqa: E731
        still = set(idle_part(eg, self.an, self.ctrl_order, name, cond, self.grid_written))
        rest = self.ctrl_order[len(self.idle):]
        late = {u for l in eg.links if l in self.an.broken or l in eg.block_delays or apos.get(l[0], -1) >= apos[l[1]] for u in l[:2]}   # (const: -1)
        owner = {c: u for u in self.real for c in self.cells_of(u)}      # cel -> box
        slots, linked = {}, set()
        for (d, slot), (src, o) in self.by_dst.items():
            slots.setdefault(d, []).append((slot, [c for c in self.chan(src, o) if isinstance(c, int)]))
        for u in self.cond.values():
            linked.add(u)                                                # de poort van een if blijft waar hij is
        srcs, hot = {}, {}                                               # box -> zijn bronnen (cellen; None: doet niet mee); verandert hij steeds?
        for u in sorted(rest, key=self.ctrl_order.index):
            nm, cells = name(u), [c for _s, cs in slots.get(u, ()) for c in cs]
            cells = [c for c in cells if owner[c] not in still and self.spec_of[owner[c]]["kind"] != "const"]
            inhot = any(hot.get(owner[c], True) for c in cells)          # (een box uit het sampledeel staat er niet in: die verandert steeds)
            free = nm in HOT_FREE and not any(s == 0 for s, _c in slots.get(u, ()))
            hot[u] = nm in HOT or free or inhot and nm in HOT_PASS and nm not in HOT_STOP
            srcs[u] = None
            if nm not in CTRL_PURE or u in late or u in linked or cond.get(u) is not None or inhot or any(owner[c] not in srcs for c in cells):
                continue
            srcs[u] = frozenset().union(*[srcs[owner[c]] if srcs[owner[c]] is not None else (c,) for c in cells])
        groups = {}
        for u in rest:
            if srcs[u] and len(srcs[u]) <= len(CHANGE_SKIP["inputs"]):
                groups.setdefault(srcs[u], []).append(u)
        # een groepje dat te klein is voor een eigen change.skip gaat bij een groep waarvan de bronnen de zijne bevatten, of andersom
        for k in sorted(groups, key=lambda k: (len(groups[k]), sorted(k))):
            if k not in groups or len(groups[k]) >= CHANGE_MIN:           # (al samengevoegd, of groot genoeg)
                continue
            to = [j for j in groups if j < k or j > k]
            if to:
                j = max(to, key=lambda j: (len(j & k), len(groups[j]), sorted(j)))
                us = groups.pop(k) + groups.pop(j)
                groups.setdefault(j | k, []).extend(us)
        for i, (k, us) in enumerate(sorted(groups.items(), key=lambda kv: min(map(apos.get, kv[1])))):
            if len(us) >= CHANGE_MIN:
                self.csrc[i] = sorted(k)
                self.cgroup.update((u, i) for u in us)
        if not self.cgroup:
            return
        edges = self.ctrl_edges(rest, grids=True)
        # wat een groep nodig heeft komt voor de hele groep, dan blijft hij heel. Geeft dat een lus, dan valt een groep in stukken uiteen
        # (elk met een eigen change.skip): dat scheelt alleen snelheid
        members = {}
        for u, i in self.cgroup.items():
            members.setdefault(i, []).append(u)
        whole = edges | {(a, v) for a, b in edges if b in self.cgroup and self.cgroup.get(a) != self.cgroup[b] for v in members[self.cgroup[b]]}
        key = lambda u: ("g", self.cgroup[u]) if u in self.cgroup else cond.get(u)   # noqa: E731
        order = group_order(rest, whole, apos.get, key) or group_order(rest, edges, apos.get, key)
        if order is None:                                                # (kan niet: apos zelf voldoet, op de if-boxen na)
            self.cgroup = {}
            return
        self.ctrl_order = self.ctrl_order[:len(self.idle)] + order

    def add_change_skips(self, L):
        """Zet voor elke reeks instructies van dezelfde groep (group_changes) een change.skip; te korte stukken draaien gewoon altijd."""
        out, i = [], 0
        while i < len(L):
            g, j = L[i].get("cg"), i + 1
            while j < len(L) and L[j].get("cg") == g and L[j]["mode"] == "ctrl":
                j += 1
            run, i = L[i:j], j
            if g is not None and len(run) >= CHANGE_MIN:
                n = sum(_enc_len(x["b"]) for x in run)
                a = [("a", c) for c in self.csrc[g]]
                a += a[:1] * (len(CHANGE_SKIP["inputs"]) - len(a))
                out.append({"b": [CHANGE_SKIP["id"], ("a", 0), OB, *a, n & 255, n >> 8], "uid": run[0]["uid"], "mode": "ctrl"})
            out += run
        return out

    def cond_of(self, u):
        """De poort van box u in het sampledeel (ook van de delen van een gesplitste delay of een draad met blokvertraging: die
        hoort bij een if als beide kanten erin zitten), of None."""
        if u in self.bw_of:
            a, b = (self.cond.get(x) for x in self.bw_of[u][0][:2])
            return a if a == b else None
        return self.cond.get(abs(u))

    def inside(self, c, gate):
        """Zit de if met poort c in (of is het) de if met poort `gate`?"""
        while c is not None and c != gate:
            c = self.gates[c]
        return c is not None

    def unit_spec(self, u):
        return LOOKUP[self.spec_of[u]["mc"]["base"]] if mc_role(self.spec_of[u]) == "chan" else self.spec_of[u]

    def sx_change(self, u):
        """midi.sysexoutbuf in modus verandering kijkt alleen naar het eind van het blok: zijn buffer en hijzelf hoeven niet
        per sample (geen eiland); de writes in die buffer komen in blokken voor hem."""
        return self.unit_spec(u)["name"] == "midi.sysexoutbuf" and split_args(self.nodes[u]["args"])[0][1:2] == ["verandering"]

    def fixed_place(self, u):
        l = next((l for l in self.eg.links if l[1] == u and l[2] == 0), None)
        return l is not None and self.spec_of[l[0]]["kind"] == "const" and self.nodes[l[0]]["args"][:1]

    def order_free(self, v):
        """Maakt de volgorde tussen de writes v niet uit: een write, of elke write op een eigen vaste plek."""
        if len(v) == 1:
            return True
        if not all(self.fixed_place(u) for u in v):
            return False
        at = [self.nodes[next(l for l in self.eg.links if l[1] == u and l[2] == 0)[0]]["args"][0] for u in v]
        return len(set(at)) == len(at)

    def plan_segments(self):
        """Het sampledeel in segs = [(eiland, [box])]: blokken (een box rekent een heel stuk achter elkaar) en eilanden (lussen
        e.d., per sample)."""
        dev, eg, an, nodes, spec_of = self.dev, self.eg, self.an, self.nodes, self.spec_of
        sample, sset, split = self.sample, self.sset, self.split
        blocks_ok = dev.supported is None or {TMP_GET["id"], TMP_PUT["id"], ZS["id"]} <= dev.supported
        self.segs = [(True, self.sample_x)]              # zonder blokuitvoering (oude firmware): alles per sample, als vroeger
        if not (blocks_ok and sample):
            return
        edges = set()
        for l in eg.links:
            if l in eg.block_delays:                     # blokdraad: bron -> zb.wr, zb.rd -> lezer, zb.rd voor zb.wr
                rd_, wr_ = self.bw_id[l]
                edges |= {(rd_, l[1] if l[1] not in split or l[2] not in DELAY_LATE else -l[1]), (rd_, wr_)}
                if l[0] in sset:
                    edges.add((l[0], wr_))
            elif l[0] in sset and l[1] in sset:
                edges.add((l[0], -l[1] if l[1] in split and l[2] in DELAY_LATE else l[1]))
        edges |= {(d, -d) for d in split}
        together = [{l[0], l[1]} for l in an.broken if l[0] in sset and l[1] in sset]
        # een delay.rd per blok leest een heel stuk vooruit: dat kan alleen met een vaste vertraging (blokdeel of constante);
        # wordt time per sample berekend, dan lezen en schrijven samen per sample (een eiland)
        together += [{d, -d} for d in split if any(l[1] == d and l[2] == 1 and l[0] in sset for l in eg.links)]
        sx_change, unit_spec = self.sx_change, self.unit_spec
        lazy = {split_args(nodes[u]["args"])[0][0] for u in sample if sx_change(u)}
        for u in sample:
            if unit_spec(u)["name"] == "write" and split_args(nodes[u]["args"])[0][0] in lazy:
                edges |= {(u, x) for x in sample if sx_change(x) and split_args(nodes[x]["args"])[0][0] == split_args(nodes[u]["args"])[0][0]}
        users, written, readers = {}, set(), set()
        for u in sample:
            bs = unit_spec(u)
            if bs["name"] in ("read", "write", "midi.sysexoutbuf") or (is_dsp(bs) and bs["strs"]):
                strs = split_args(nodes[u]["args"])[0]
                if strs:
                    users.setdefault(strs[0], []).append(u)
                    if bs["name"] not in ("read", "midi.sysexoutbuf"):
                        written.add(strs[0])
                    if bs["name"] != "write":
                        readers.add(strs[0])
        # alleen writes op een buffer (bijv. een bank die alleen buiten dit sampledeel gelezen wordt): geen eiland nodig, als
        # de volgorde tussen de writes niet uitmaakt
        together += [set(v) for k, v in users.items()
                     if k in written and len(v) > 1 and k not in lazy and (k in readers or not self.order_free(v))]
        midi = {u for u in sample if unit_spec(u)["name"] in MIDI_OUTS and not sx_change(u)}
        if len(midi) > 1:
            together.append(midi)
        self.segs = plan_blocks(self.sample_x, edges, together, self.apos, {u for u in sample if spec_of[u]["kind"] == "delay"},
                                {u: self.cond_of(u) for u in self.sample_x} if self.gates else None)

    # ---- het programma --------------------------------------------------------------
    def build_plan(self):
        """Het programma als lijst instructies (plan) met de box op elke byte-offset; zijn er te veel tijdelijke buffers
        tegelijk nodig, dan alles per sample (werkt altijd)."""
        F = self.layout(self.segs)
        if F is None:
            self.segs = [(True, self.sample_x)]
            F = self.layout(self.segs)
        self.seq = self.ctrl_order + [u for _i, us in self.segs for u in us if u > 0]
        plan, offsets, pos, ctrl_len = [], {}, 0, None
        for x in F:
            if x["mode"] != "ctrl" and ctrl_len is None:
                ctrl_len = pos
            offsets[pos] = x["uid"]
            plan.append(x)
            pos += _enc_len(x["b"])
        if ctrl_len is None:
            ctrl_len = pos
        if pos > self.dev.prog_bytes:
            raise GraphError(f"programma te groot: {pos} bytes (max {self.dev.prog_bytes})")
        words, cap = sum(prep_words(TYPES[x["b"][0]]) for x in plan), prep_cap(self.dev.prog_bytes)
        if words > cap:                                    # zeldzaam: heel veel boxes met weinig ingangen (adc, read, ...)
            raise GraphError(f"programma te groot: voorbereid {4 * words} bytes op de MCU (max {4 * cap})")
        self.plan, self.offsets, self.ctrl_len = plan, offsets, ctrl_len

    def layout(self, segs):
        """Instructies met hun soort ('ctrl', 'blk', 'isl'), tmp.get/tmp.put en tijdelijke buffers; None als er meer
        buffers tegelijk nodig zijn dan de MCU heeft."""
        L = self.instructions(segs)
        F = self.tmp_links(L)
        return self.tmp_buffers(L, self.add_skips(L, F) if self.gates else F)

    def instructions(self, segs):
        """Alle instructies in volgorde: MIDI-learn, het blokdeel, dan de segmenten van het sampledeel."""
        s, spec_of, bw_of = self.s, self.spec_of, self.bw_of
        L = []
        for uid in sorted(s.binds, key=lambda u: s.binds[u][0]):   # eerst MIDI-learn (op celvolgorde: adopt geeft hetzelfde programma)
            cell, key = s.binds[uid]
            L.append({"b": [(BINDC if len(key) > 6 else BIND)["id"], ("a", cell), OB] + [("c", r) for r in key[:5]] + [("a", c) for c in key[5:]],
                      "uid": self.bind_box[uid], "mode": "ctrl"})
        for k, uid in enumerate(self.ctrl_order):        # een z in het blokdeel: met toestand, een tick vertraging
            if k == len(self.idle):
                self.skip_idle(L)
            L += [{"b": b, "uid": uid, "mode": "ctrl", "cond": self.cond.get(uid), "cg": self.cgroup.get(uid)} for b in self.emit(uid, spec_of[uid]["name"] == "z")]
        if len(self.idle) == len(self.ctrl_order):
            self.skip_idle(L)
        if self.cgroup:
            L = self.add_change_skips(L)
        for k, (isl, us) in enumerate(segs):
            conds = {self.cond_of(u) for u in us}
            whole = isl and len(conds) == 1              # een eiland helemaal in een if: in een keer over te slaan
            for uid in us:
                zs = not isl and uid > 0 and spec_of[uid]["kind"] == "delay"
                box = (bw_of[uid][0][1] if bw_of[uid][1] == "rd" else bw_of[uid][0][0]) if uid in bw_of else (-uid if uid < 0 else uid)
                L += [{"b": b, "uid": box, "mode": "isl" if isl else "blk", "seg": k, "cond": self.cond_of(uid), "whole": whole} for b in self.emit(uid, zs)]
        return self.hold_z(L)

    def hold_z(self, L):
        """Een if die uit is houdt de laatst gehoorde waarde vast. Bij een z per sample (in een eiland) staat in zijn cel dan al de volgende:
        hij draait na zijn lezers. Lezers buiten de if krijgen daarom een kopie: een sah aan het begin van het eiland, die volgt zolang de
        poort aan is. (Een z per blok, z.blk, houdt zelf al de goede waarde.)"""
        zs = {x["b"][1][1]: x for x in L if x["mode"] == "isl" and x["b"][0] == LOOKUP["z"]["id"] and x["cond"] is not None} if self.gates else {}
        copies, held = {}, set()                         # eiland -> [sah];  de boxen met een kopie
        for cell, z in zs.items():
            readers = [(x, k) for x in L if not self.inside(x.get("cond"), z["cond"]) for k in _inpos(x) if x["b"][k] == ("a", cell)]
            if not readers:
                continue
            u = z["uid"]
            if u not in self.s.holds:
                self.s.holds[u] = self.lowest_cell("een z in een if", u)
            held.add(u)
            c = ("a", self.s.holds[u])                   # uitgang en toestand in een: daaraan herkent recall hem
            for x, k in readers:
                x["b"][k] = c
            copies.setdefault(z["seg"], []).append(
                {**z, "b": [LOOKUP["sah"]["id"], c, OB, c, ("a", self.cells_of(z["cond"])[0]), ("a", cell)], "cond": z["cond"] if z["whole"] else None})
        for u in set(self.s.holds) - held:               # niet meer nodig
            c = self.s.holds.pop(u)
            self.s.pend.add(c)
            self.s.shadow.pop(c, None)
        out = []
        for x in L:
            out += copies.pop(x.get("seg"), []) if x["mode"] == "isl" else []
            out.append(x)
        return out

    def skip_idle(self, L):
        """Zet idle.skip voor de instructies die er nu staan (MIDI-learn en self.idle)."""
        n = sum(_enc_len(x["b"]) for x in L)
        if self.use_idle:
            L.insert(0, {"b": [IDLE_SKIP["id"], ("a", 0), OB, n & 255, n >> 8], "uid": L[0]["uid"], "mode": "ctrl"})

    @staticmethod
    def tmp_links(L):
        """Waar een waarde tussen blokken en eilanden gaat: een blok schrijft in een tijdelijke uitgangsbuffer (ob), een eiland
        haalt een buffer op (tmp.get) en zet zijn waarde erin (tmp.put); een ingang die zo leest wordt ("t", sleutel, cel).
        Geeft de instructies met tmp.get/tmp.put erbij."""
        ncs = len([x for x in L if x["mode"] == "ctrl"])
        prod = {}
        for i, x in enumerate(L):
            if x["mode"] != "ctrl":
                for c in _outs(x):
                    prod[c] = i
        gets, puts = {}, {}                              # eiland -> [(sleutel, cel)];  instructie -> [cel]
        for i, x in enumerate(L):
            if x["mode"] == "ctrl":
                continue
            for k in _inpos(x):
                a = x["b"][k]
                if not (isinstance(a, tuple) and a[0] == "a" and a[1] in prod):
                    continue
                p, c = prod[a[1]], a[1]
                if p == i:                               # een getalbox zonder draad leest zijn eigen cel
                    continue
                P = L[p]
                if P["mode"] == "isl" and x["mode"] == "isl" and P["seg"] == x["seg"]:
                    continue                             # in hetzelfde eiland: gewoon de cel
                if P["mode"] == "blk":
                    P["ob"] = True
                    key = ("ob", p)
                else:
                    puts.setdefault(p, [])
                    if c not in puts[p]:
                        puts[p].append(c)
                    key = ("put", p, c)
                if x["mode"] == "blk":
                    x["b"][k] = ("t", key, c)
                else:
                    gl = gets.setdefault(x["seg"], [])
                    if (key, c) not in gl:
                        gl.append((key, c))
        F, done = L[:ncs], set()
        for i, x in enumerate(L[ncs:], ncs):
            if x["mode"] == "isl" and x["seg"] not in done:
                done.add(x["seg"])
                for key, c in gets.get(x["seg"], []):
                    F.append({"b": [TMP_GET["id"], ("a", c), OB, ("t", key, c)], "uid": L[key[1]]["uid"], "mode": "isl", "seg": x["seg"], "whole": x["whole"], "cond": x["cond"] if x["whole"] else None})
            pl = [{"b": [TMP_PUT["id"], ("a", c), OB, ("a", c)], "uid": x["uid"], "mode": "isl", "make": ("put", i, c), "base": c, "n": 1,
                   "seg": x["seg"], "whole": x["whole"], "cond": x["cond"] if x["whole"] else None}   # in een gemengd eiland: altijd
                  for c in puts.get(i, [])]
            if x["b"][0] == LOOKUP["z"]["id"]:
                F += pl                                  # z in een lus: de cel is nog de vorige sample (z draait na zijn lezers)
            if x.get("ob"):
                x["make"], x["base"], x["n"] = ("ob", i), x["b"][1][1], len(_outs(x))
            F.append(x)
            if x["b"][0] != LOOKUP["z"]["id"]:
                F += pl
        return F

    def add_skips(self, L, F):
        """De if-boxen: voor elke reeks instructies van dezelfde if een if.skip (die hem overslaat als de poort 0 is), en erna een
        if.hold voor elke tijdelijke buffer die iets buiten de if leest: die krijgt dan de laatste waarde. In een eiland met boxen
        van buiten de if staat de if.skip in het eiland (per sample); een tmp.put houdt daar vanzelf de laatste waarde vast."""
        readers = {}                                     # tijdelijke buffer (maker, cel) -> de poorten van de lezers
        for x in F:
            for a in x["b"]:
                if isinstance(a, tuple) and a[0] == "t":
                    readers.setdefault(a[1:], set()).add(x.get("cond"))
        out, i = [], 0
        while i < len(F):
            c = F[i].get("cond")
            level = lambda x: x["mode"] if x["mode"] != "isl" else ("blk" if x["whole"] else ("isl", x["seg"]))   # noqa: E731
            j = i + 1
            while j < len(F) and F[j].get("cond") == c and level(F[j]) == level(F[i]):
                j += 1
            run, lv = F[i:j], level(F[i])
            i = j
            if c is None:
                out += run
                continue
            gate = ("a", self.cells_of(c)[0])
            n = sum(_enc_len(x["b"]) for x in run)
            out.append({"b": [IF_SKIP["id"], gate, OB, gate, n & 255, n >> 8], "uid": c, "mode": lv if isinstance(lv, str) else "isl"})
            out += run
            for x in run:
                for key, cell in sorted(k for k in readers if k[0] == x.get("make")) if "make" in x else ():
                    if not all(self.inside(r, c) for r in readers[(key, cell)]):
                        out.append({"b": [IF_HOLD["id"], ("a", cell), OB, gate], "uid": c, "mode": "blk", "hold": (key, cell - x["base"])})
        return out

    @staticmethod
    def tmp_buffers(L, F):
        """Tijdelijke buffers: van de maker tot de laatste lezer; daarna weer vrij (pas voor een latere maker). Zet ("t", sleutel,
        cel) om in ("t", adres van de buffer van die cel); None als ze niet passen."""
        last = {}
        for j, x in enumerate(F):
            for a in x["b"]:
                if isinstance(a, tuple) and a[0] == "t":
                    last[a[1]] = j
            if "hold" in x:
                last[x["hold"][0]] = j
        free, ids, base = [True] * NTMP, {}, {}
        for j, x in enumerate(F):
            if "make" in x and x["make"] in last:
                n = x["n"]
                at = next((k for k in range(NTMP - n + 1) if all(free[k:k + n])), None)
                if at is None:
                    return None
                for k in range(at, at + n):
                    free[k] = False
                ids[x["make"]], base[x["make"]] = at, x["base"]
                x["obid"] = at
            if "hold" in x:                              # if.hold vult de buffer van een overgeslagen box
                x["obid"] = ids[x["hold"][0]] + x["hold"][1]
            for key, lj in last.items():
                if lj == j and key in ids:
                    for k in range(ids[key], ids[key] + (len(_outs(L[key[1]])) if key[0] == "ob" else 1)):
                        free[k] = True
        for x in F:
            x["b"] = [("t", TMP_ADDR + ids[a[1]] + a[2] - base[a[1]]) if isinstance(a, tuple) and a[0] == "t" else a for a in x["b"]]
        return F

    # ---- waarden in de cellen -------------------------------------------------------
    def place_consts(self):
        """Constante-cellen voor losse ingangen (gedeeld per waarde)."""
        s, writes = self.s, self.writes
        needed = []
        for x in self.plan:
            for b in x["b"]:
                if isinstance(b, tuple) and b[0] == "c" and b[1] not in needed:
                    needed.append(b[1])
        for raw in list(s.consts):
            if raw not in needed:
                cell = s.consts.pop(raw)
                s.pend.add(cell)
                s.shadow.pop(cell, None)
        for raw in needed:
            if raw not in s.consts:
                cell = self.dev._highest(s.free)
                if cell is None:
                    raise GraphError("geheugen voor constanten is vol")
                self.take_cell(cell, False)
                s.consts[raw] = cell
        for raw, cell in s.consts.items():
            if s.shadow.get(cell) != raw:
                writes[cell] = raw
                s.shadow[cell] = raw

    def write_values(self):
        """Const-nodes en sliders: waarde in de eigen uitgangscel; triggers: de klikteller."""
        s, writes = self.s, self.writes
        for uid in self.real:
            n, spec = self.nodes[uid], self.spec_of[uid]
            if spec.get("grid"):
                self.write_grid(uid, n, spec)
            elif holds_value(n, spec):
                cell = self.value_cell(uid)
                if spec["kind"] == "const" and len(n["args"]) > len(spec["args"]):
                    raise GraphError(f"'{spec['name']}' heeft maar {len(spec['args'])} argument(en)", uid)
                states = states_of(n, spec)
                if states:                               # de uitgang zelf is van de MCU
                    s.shadow.pop(s.out[uid][0], None)
                for cell, raw in [(cell, to_raw(const_value(n, spec)))] + [(cell + 1 + k, to_raw(v)) for k, v in enumerate(states)]:
                    if s.shadow.get(cell) != raw:
                        writes[cell] = raw
                        s.shadow[cell] = raw
            else:
                for c in self.cells_of(uid):
                    s.shadow.pop(c, None)
            if spec.get("widget") == "trigger" and n.get("hits") is not None:
                # trigger: de klikteller in toestandscel 0; de MCU geeft een sample lang 1 als hij verandert. Een nieuwe box
                # krijgt de teller in beide cellen (toestandscel 1 = wat de MCU al gezien heeft), dan komt er geen puls bij het maken.
                base = s.blocks[uid][0]
                raw = to_raw(float(n["hits"]))
                for c in ((base, base + 1) if base in self.fresh else (base,)):
                    if s.shadow.get(c) != raw:
                        writes[c] = raw
                        s.shadow[c] = raw

    def write_grid(self, uid, n, spec):
        """Matrix: de stand van elke cel, en welke cel de editor het laatst aanraakte (node["touch"])."""
        s = self.s
        base = s.out[uid][0] + GRID_OUT
        for c in range(s.out[uid][0], base):             # rij, kolom, waarde en index zijn van de MCU
            s.shadow.pop(c, None)
        vals = []
        for k, c in enumerate(grid_cells(n)):            # (bij triggers een teller van de MCU)
            if spec["grid"] in VALUE_WIDGETS:
                vals.append((base + k, to_raw(const_value(c, TYPES[c["type"]]))))
        vals += [(base + len(n["cells"]) + k, to_raw(v)) for k, v in enumerate(states_of(n, spec))]
        if n.get("touch") is not None:
            vals.append((s.blocks[uid][0], to_raw(float(n["touch"]))))
        for cell, raw in vals:
            if s.shadow.get(cell) != raw:
                self.writes[cell] = s.shadow[cell] = raw

    def wire_cells(self, l):
        """De cellen met wat er door de platte draad l gaat, een per kanaal."""
        l = next((new for new, old in self.drawn.items() if old == l), l)     # (uit een dac: de bron ervan)
        src = self.by_dst.get(l[1:])
        return [c if isinstance(c, int) else self.s.consts.get(c[1]) for c in self.chan(*src)] if src else []

    def result(self) -> Compiled:
        """De bytes van het programma en wat de editor erbij moet weten."""
        s, real, spec_of = self.s, self.real, self.spec_of
        prog = bytearray()
        for ins in self.plan:                            # celadressen (een box-cel of een gedeelde constante) als u16, de rest als byte
            ob = ins.get("obid", OB_NONE)                # ob: bit 7 = eiland, bit 0..6 = tijdelijke uitgangsbuffer (0x7F = geen)
            for k, x in enumerate(ins["b"]):
                if k == 2:
                    prog.append(ob | (OB_ISLAND if ins["mode"] == "isl" else 0))
                elif isinstance(x, tuple):
                    prog += (s.consts[x[1]] if x[0] == "c" else x[1]).to_bytes(2, "little")
                else:
                    prog.append(x)
        out_cell = {u: s.out[u][0] for u in real}
        views = {u: out_cell[u] for u in real if spec_of[u].get("viewer") or self.nodes[u].get("follow")}   # meter, en num met een draad
        mcu_sets = set()
        for u in s.binds:                                # MIDI-learn: de editor leest de stand terug die de MCU zet
            if self.bind_box[u] == u and spec_of[u].get("widget") in VALUE_WIDGETS:
                views[u] = self.value_cell(u)
                mcu_sets.add(u)
        wired = {l[1:] for l in self.eg.links}
        for u in real:                                   # matrix: de cellen die de MCU kan zetten, en als er een draad aan zit welke cel er gekozen is
            if not spec_of[u].get("grid"):
                continue
            if any(u in l[:2] for l in self.eg.links):
                views[u] = out_cell[u]
            for k in range(len(grid_cells(self.nodes[u]))):
                f = cell_fid(u, k)
                if (u, 2) in wired or (u, 4) in wired or u in self.grid_written or f in s.binds:
                    views[f] = out_cell[u] + GRID_OUT + k
                    mcu_sets.add(f)
        for u in real:                                   # een toggle of momentary met een draad zet de MCU ook zelf om
            if spec_of[u].get("widget") in ("toggle", "momentary") and any(l[1] == u for l in self.eg.links):
                views[u] = self.value_cell(u)
                mcu_sets.add(u)
        watch_n = max(c + (2 if spec_of.get(u, {}).get("grid") else 1) for u, c in views.items()) if views else 0
        return Compiled(bytes(prog), self.seq, out_cell, watch_n, {self.drawn.get(l, l) for l in self.an.broken}, sorted(self.writes.items()), self.fresh,
                        self.offsets, views, {u: list(self.cells_of(u)) for u in real}, self.ctrl_len, self.ctrl, mcu_sets=mcu_sets, wire=self.wire_cells)
