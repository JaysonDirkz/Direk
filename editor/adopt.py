"""Device: overnemen wat er al op de MCU staat (adopt, recall), uit een DUMP van programma, cellen en meta."""
import math
import struct

from devcommon import OB_NONE, TMP_ADDR, _State
from graph import cell_fid, has_lamp, lamp_fid, Graph, flatten
from nodespec import (BINDC, GRID_READ, GRID_WRITE, GRID_IN, GRID_OUT, STATE_OUT, states_of, grid_shape, IDLE_SKIP, NO_LIMIT, grid_cells, BIND, BIND_SRC, DELAY_RD, DELAY_WR, GraphError, IF_HOLD, IF_SKIP, LEARN_WIDGETS, LOOKUP, TMP_GET, TMP_PUT, TYPES,
    VALUE_WIDGETS, ZB_RD, ZB_WR, ZS, arg_slots, count_max, delay_late, from_raw, holds_value, is_dsp, is_level, n_outs, to_raw)
from patchpack import VREF, patch_offset, walk_fids


class DeviceAdopt:
    """Device-deel: een DUMP van de MCU overnemen (adopt) en de bewaarde patch terugzetten (recall)."""

    # ---- overnemen van wat er al op de MCU staat ------------------------------------
    def _parse_mc_table(self, meta):
        """Leest de mc-tabel achter de posities in `meta`: ([(type, args, x, y)], [(type, cellen)], [(bron, uitgang, doel, ingang)])
        of None als er niets of iets onbegrijpelijks staat."""
        t = bytes(meta[2 * self.out_cells:patch_offset(len(meta)) or len(meta)])   # (daarna staat eventueel de patch zelf)
        vb, ch, ed, i = [], [], [], 0
        try:
            while i < len(t) and t[i]:
                kind = t[i]
                if kind == 1:
                    ty, n = t[i + 1], t[i + 2]
                    vb.append((ty, list(t[i + 3:i + 3 + n]), t[i + 3 + n], t[i + 4 + n]))
                    i += 5 + n
                elif kind == 2:
                    ty, k = t[i + 1], t[i + 2]
                    if i + 3 + 2 * k > len(t):
                        return None
                    ch.append((ty, list(struct.unpack_from(f"<{k}H", t, i + 3))))
                    i += 3 + 2 * k
                elif kind == 3:
                    src, out, dst, slot = struct.unpack_from("<HBHB", t, i + 1)
                    ed.append((src, out, dst, slot))
                    i += 7
                else:
                    return None
        except (IndexError, struct.error):
            return None
        return (vb, ch, ed) if (vb or ch or ed) else None

    def adopt(self, plen: int, watch: int, prog: bytes, cells: list, meta: bytes = b"", ctrl: int = 0) -> Graph:
        """Bouwt een Graph uit het programma en de cellen van de MCU en neemt diens celindeling over, zodat de
        volgende compilatie alleen verschillen stuurt (zonder RESET). Posities komen uit `meta`
        (per uitgangscel x/16 en y/16), anders worden de boxes automatisch gerangschikt. Een mc-tabel in `meta` brengt
        de multikanaals boxes en hun draden terug; klopt die niet met het programma, dan worden het gewone boxes."""
        try:
            return self._adopt(plen, watch, prog, cells, meta, self._parse_mc_table(meta) if len(meta) > 2 * self.out_cells else None, ctrl)
        except (GraphError, KeyError, IndexError, ValueError, TypeError):
            return self._adopt(plen, watch, prog, cells, meta, None, ctrl)

    def _adopt(self, plen, watch, prog, cells, meta, table, ctrl=0):
        a = _Adoption(self, bytes(prog[:plen]), cells, meta)
        a.read_program()
        a.merge_mc(table)
        a.make_boxes()
        a.connect()
        self._s = a.take_layout()
        self._need_reset = False
        self._sent = (a.prog, watch, ctrl)
        a.place()
        a.fold_lamps(self._s)
        a.g.has_if = a.has_if
        return a.g

    def recall(self, rec: dict, prog: bytes, cells: list) -> Graph:
        """Na adopt(): de complete patch uit de meta-ruimte (unpack_patch) terugzetten, met subpatches, namen en boxformaten.
        De celindeling van adopt() wordt overgezet op de nummers van de patch, zodat er niets opnieuw gestuurd hoeft te worden
        en de toestand op de MCU blijft. Klopt de patch niet met het programma dat draait (bijv. gewijzigd en nog niet
        bewaard), dan GraphError en blijft de indeling van adopt() staan."""
        a = self._s
        try:
            g = Graph.from_dict(rec["patch"])
            flat, _ = flatten(g)
            cell2au = {c: u for u, (c, _t) in a.out.items()}
            s = _State(self.out_cells, self.cells)
            s.consts, s.shadow, s.free, s.pend = dict(a.consts), dict(a.shadow), set(a.free), set(a.pend)
            s.bufs = {str(k): (int(v[0]), int(v[1])) for k, v in rec.get("bufs", {}).items()}
            used, au2f = set(), {}
            rec_cells = {int(x) for cl in rec["cells"].values() for x in cl}    # cellen die bij een box horen
            for key, cl in rec["cells"].items():
                f, cl = int(key), [int(x) for x in cl]
                n = flat.nodes.get(f)
                if n is None or not cl:
                    raise GraphError("the saved patch contradicts itself")
                au = cell2au.get(cl[0])
                if au is not None:                          # deze box staat in het programma (of is een gebruikte constante)
                    if a.out[au][1] != n["type"] or list(a.chs.get(au, [cl[0]])) != cl:
                        raise GraphError("the saved patch does not match the program on the device")
                    if au in a.blocks:
                        s.blocks[f] = a.blocks[au]
                    if au in a.dsp:
                        s.dsp[f] = a.dsp[au]
                    if au in a.binds:
                        s.binds[f] = a.binds[au]
                    for k in range(math.prod(grid_shape(n)) if TYPES[n["type"]].get("grid") else 0):
                        if cell_fid(au, k) in a.binds:
                            s.binds[cell_fid(f, k)] = a.binds[cell_fid(au, k)]
                    used.add(au)
                    au2f[au] = f
                else:                                       # een const-box (heeft geen instructie): niet aangesloten, of het programma
                    # leest zijn cel als ingang. adopt() zag die cel dan als anonieme constante (in consts, of in pend als
                    # die waarde al een cel had). Hij hoort bij de box: een andere waarde in de box mag geen andere ingang raken.
                    owned = {v: k for k, v in s.consts.items()}
                    if any(c not in s.free and c not in s.pend and c not in owned for c in cl) or not holds_value(n, TYPES[n["type"]]):
                        raise GraphError("the saved patch does not match the program on the device")
                    for c in cl:
                        if c in owned:                      # een andere cel met dezelfde waarde (uit pend) wordt de anonieme constante
                            raw = owned[c]
                            del s.consts[raw]
                            alt = sorted(x for x in s.pend if x not in cl and cells[x] == raw and x not in rec_cells)
                            if alt:
                                s.consts[raw] = alt[0]
                                s.pend.discard(alt[0])
                                s.shadow[alt[0]] = raw
                    s.free -= set(cl)
                    s.pend -= set(cl)
                    s.shadow[cl[0]] = cells[cl[0]]
                s.out[f], s.chs[f] = (cl[0], n["type"]), cl
            for z, copy, c in a.seen_holds:                 # de kopie van een z in een if: geen box in de patch
                used.add(copy)
                s.holds[au2f[z]] = c
            if set(a.out) - used:
                raise GraphError("the device has boxes that are not in the saved patch")
            s.bw = {(au2f[src], au2f[dst], slot): v for (src, dst, slot), v in a.bw.items()}   # blokdraden: zelfde cel en ring
            for f, n in walk_fids(g):                       # bedieningsboxen: de stand op de MCU telt
                if TYPES[n["type"]].get("grid") in VALUE_WIDGETS and f in s.out:
                    for k, cell in enumerate(grid_cells(n)):
                        cell["val"] = from_raw(cells[s.out[f][0] + GRID_OUT + k])
                if TYPES[n["type"]].get("widget") in VALUE_WIDGETS and f in s.out and not flat.nodes[f].get("follow"):
                    n["val"] = from_raw(cells[s.out[f][0] + (STATE_OUT if states_of(n, TYPES[n["type"]]) else 0)])
            self._s = s
            c = self.compile(g, dry=True)
            if c.program != bytes(prog):
                raise GraphError("the saved patch is older than the program on the device (not saved after the last change)")
            return g
        except (KeyError, ValueError, TypeError, IndexError, AttributeError) as e:
            self._s = a
            raise GraphError(f"the saved patch is unreadable: {e}") from e
        except GraphError:
            self._s = a
            raise

    @staticmethod
    def _layout(g, index):
        depth = {}
        for uid in sorted(g.nodes, key=lambda u: index[u]):
            ds = [depth[l[0]] + 1 for l in g.links if l[1] == uid and l[0] in depth and index[l[0]] < index[uid]]
            depth[uid] = max(ds, default=0)
        rows = {}
        for uid in sorted(g.nodes, key=lambda u: index[u]):
            if g.nodes[uid]["pos"] is None:
                col = rows.get(depth[uid], 0)
                rows[depth[uid]] = col + 1
                g.nodes[uid]["pos"] = (30.0 + 130 * col, 30.0 + 70 * depth[uid])


class _Adoption:
    """Een adopt (DeviceAdopt._adopt) in stappen: het programma `prog` en de cellen van de MCU terug naar een Graph (g) en de
    celindeling. Elke stap legt zijn resultaat vast als attributen voor de volgende."""

    def __init__(self, dev, prog, cells, meta):
        self.dev, self.prog, self.cells, self.meta = dev, prog, cells, meta
        self.grid_refs = set()                        # eerste cel van de matrices waar een read of write op werkt
        self.has_if = False                           # er staan if-boxen in het programma: de graph van adopt mist die

    # ---- het programma lezen ---------------------------------------------------------
    def read_program(self):
        """De instructies (instrs) als boxes: tijdelijke buffers vervangen door hun cel, delay.rd/delay.wr weer een delay,
        zb.rd/zb.wr weer een draad (zb_src), MIDI-learn apart (bind_ins)."""
        prog = self.prog
        instrs, pc = [], 0
        tmp_cell = {}                                 # tijdelijke buffer -> de cel die hij per sample draagt (blokuitvoering)
        rd_at = {}                                    # delay in een lus: objectadres -> de delay (delay.rd), delay.wr vult in/feedback
        zb_rd, zb_wr = {}, {}                         # blokdraad: adres van de ring -> cel van zb.rd / bronscel van zb.wr
        while pc < len(prog):
            spec = TYPES.get(prog[pc])
            if spec is None or spec["kind"] in ("const", "mc", "virtual"):
                raise GraphError("unknown node type in the program on the device")
            nin = len(spec["inputs"])
            ib = 4 + (2 if spec["state"] else 0)
            ia = ib + 2 * nin                         # na de celadressen (u16)
            il = ia + (1 if spec["imm"] else 0) + spec["immlen"]
            if pc + il > len(prog):
                raise GraphError("the program on the device is cut off")
            u = lambda i: prog[i] | (prog[i + 1] << 8)  # noqa: E731
            ins = [u(pc + ib + 2 * k) for k in range(nin)]
            if any(a >= TMP_ADDR and a - TMP_ADDR not in tmp_cell for a in ins):
                raise GraphError("temporary buffer without a source in the program on the device")
            ins = [tmp_cell[a - TMP_ADDR] if a >= TMP_ADDR else a for a in ins]
            obuf = prog[pc + 3] & OB_NONE
            if spec is TMP_GET or spec is TMP_PUT:    # alleen vervoer tussen blokken en eilanden, geen box
                if spec is TMP_PUT:
                    tmp_cell[obuf] = ins[0]
                pc += il
                continue
            if spec is IDLE_SKIP:                     # de compiler zet hem er vanzelf weer in
                pc += il
                continue
            if spec is IF_SKIP or spec is IF_HOLD:    # een if-box: alleen terug te halen met de bewaarde patch (recall)
                self.has_if = True
                pc += il
                continue
            if spec is ZB_RD or spec is ZB_WR:        # draad met blokvertraging: wordt weer een draad (met die markering)
                at = int.from_bytes(bytes(prog[pc + ia:pc + ia + 3]), "big")
                if spec is ZB_RD:
                    zb_rd[at] = u(pc + 1)
                    if obuf != OB_NONE:                   # zb.rd vult ook een tijdelijke buffer voor een blok erna
                        tmp_cell[obuf] = u(pc + 1)
                else:
                    zb_wr[at] = ins[0]
                pc += il
                continue
            if spec is DELAY_WR:                      # schrijfdeel van een delay in een lus: in en feedback horen bij de delay
                r = rd_at.get(bytes(prog[pc + ia:pc + ia + 3]))
                if r is None:
                    raise GraphError("delay.wr without delay.rd in the program on the device")
                r["ins"][0], r["ins"][2] = ins[0], ins[1]
                pc += il
                continue
            if obuf != OB_NONE:
                for k in range(max(1, len(spec["outs"]))):
                    tmp_cell[obuf + k] = u(pc + 1) + k
            if spec is DELAY_RD:                      # leesdeel: de delay zelf (time); in en feedback komen van delay.wr
                ins = [None, ins[0], None]
            if spec is GRID_READ or spec is GRID_WRITE:   # read of write op een matrix: de naam is m<eerste cel van zijn standen>
                k = 1 if spec is GRID_READ else 2
                self.grid_refs.add(ins[k])
                instrs.append({"spec": LOOKUP["read" if spec is GRID_READ else "write"], "dst": u(pc + 1), "st": u(pc + 4) if spec["state"] else None,
                               "nst": spec["state"], "ins": ins[:k], "imm": None, "raw": [ins[k], prog[pc + ia]], "buf": "m", "limits": ins[k + 1:]})
                pc += il
                continue
            instrs.append({"spec": LOOKUP["z"] if spec is ZS else (LOOKUP["delay"] if spec is DELAY_RD else spec), "dst": u(pc + 1),
                           "st": u(pc + 4) if spec["state"] else None,
                           "nst": spec["state"], "ins": ins, "imm": prog[pc + ia] if spec["imm"] else None,
                           "raw": list(prog[pc + ia:pc + il]) if spec["immlen"] else None})
            if spec is DELAY_RD:
                rd_at[bytes(prog[pc + ia:pc + ia + 3])] = instrs[-1]
            pc += il
        if any(c is None for i in instrs for c in i["ins"]):
            raise GraphError("dsy.delay.rd without delay.wr in the program on the device")
        if set(zb_rd) != set(zb_wr):
            raise GraphError("zb.rd without zb.wr (or the other way round) in the program on the device")
        self.zb_src = {zb_rd[b]: (zb_wr[b], b) for b in zb_rd}   # cel van zb.rd -> (bronscel, adres van de ring)
        self.zb_links = {}                            # (bron, lezer, ingang) -> (cel van zb.rd, adres van de ring)
        self.bind_ins = [i for i in instrs if i["spec"] is BIND or i["spec"] is BINDC]     # MIDI-learn: horen bij een bedieningsbox, zijn geen eigen box
        self.instrs = [i for i in instrs if i["spec"] is not BIND and i["spec"] is not BINDC]

    def merge_mc(self, table):
        """Multikanaals boxes uit de mc-tabel: de instructies van hun kanalen weer samenvoegen."""
        self.vboxes, self.edges = [], []
        if not table:
            return
        instrs = self.instrs
        self.vboxes, chans, self.edges = table
        by_dst_i = {ins["dst"]: ins for ins in instrs}
        for ty, ccells in chans:
            mspec = TYPES[ty]
            base = LOOKUP[mspec["mc"]["base"]]
            members = [by_dst_i.get(c) for c in ccells]
            if mspec["kind"] != "mc" or not ccells or any(m is None or m["spec"] is not base for m in members):
                raise GraphError("the mc table does not match the program")
            first = min(instrs.index(m) for m in members)
            merged = {"spec": mspec, "mc_cells": ccells, "members": members, "dst": ccells[0], "st": None, "ins": [], "imm": None}
            ids = {id(m) for m in members}
            instrs = [x for x in instrs if id(x) not in ids]
            instrs.insert(first, merged)
        self.instrs = instrs

    # ---- boxes en draden -------------------------------------------------------------
    def make_boxes(self):
        """Een box per instructie (by_cell: uitgangscel -> box) en de virtuele boxes uit de mc-tabel (vref)."""
        g = self.g = Graph()
        by_cell, index, first_cell = self.by_cell, self.index, self.first_cell = {}, {}, {}
        for k, ins in enumerate(self.instrs):
            ccells = ins.get("mc_cells", [ins["dst"]])
            if "mc_cells" not in ins and self.n_cells(ins) > 1:
                ccells = list(range(ins["dst"], ins["dst"] + self.n_cells(ins)))
            if any(c in by_cell for c in ccells):
                raise GraphError("two nodes on the device share an output cell")
            args = [float(count_max(ins["spec"]))] if ins["spec"]["count"] else None
            if ins["spec"]["states"]:                     # (nu al: het aantal standen bepaalt de ingangen)
                args = (self.grid_head(ins) if ins["spec"].get("grid") else []) + self.states(ins)
            uid = g.add_node(ins["spec"]["name"], args)
            ins["uid"] = uid
            for c in ccells:
                by_cell[c] = uid
            first_cell[uid] = ccells[0]
            index[uid] = k
        self.vref = {}
        for vi, (ty, args, x, y) in enumerate(self.vboxes):
            if TYPES[ty]["kind"] != "virtual":
                raise GraphError("the mc table does not match the program")
            uid = g.add_node(TYPES[ty]["name"], args, (x * 16.0, y * 16.0))
            self.vref[VREF + vi] = uid
            index[uid] = -1
        self.consts = {}                              # pool-cel -> raw waarde
        # Een cel onder out_cells kan een const-box zijn of (als de pool overliep) een gedeelde constante. De posities
        # in `meta` zijn alleen voor boxes; ontbreken ze helemaal, dan gaan we uit van een const-box.
        meta, out_cells = self.meta, self.dev.out_cells
        self.have_meta = len(meta) >= 2 * out_cells and any(meta[:2 * out_cells])

    def grid_head(self, ins):
        """De eerste argumenten van een matrix: een naam als een read of write hem gebruikt, col, en het aantal rijen en kolommen."""
        first = ins["dst"] + GRID_OUT
        return ([f"m{first}"] if first in self.grid_refs else []) + (["col"] if ins["raw"][0] & 128 else []) + [float(v) for v in ins["raw"][1:3]]

    @staticmethod
    def n_cells(ins):
        """Zoveel uitgangscellen heeft instructie ins (een matrix: ook een per cel; [draden][rijen][kolommen] staat erachter), met de standen
        van een toggle erbij."""
        k = _Adoption.n_states(ins)
        if ins["spec"].get("grid"):
            return GRID_OUT + ins["raw"][1] * ins["raw"][2] + k
        return n_outs(ins["spec"]) + (STATE_OUT + k if k else 0)

    @staticmethod
    def n_states(ins):
        """Hoeveel standen een toggle (of matrix van toggles) in het programma heeft; 0 = gewoon 0 en 1."""
        return ins["raw"][-1] & 127 if ins["spec"]["states"] else 0

    def states(self, ins):
        """De waarden van die standen: ze staan in de laatste uitgangscellen."""
        end = ins["dst"] + self.n_cells(ins)
        return [from_raw(v) for v in self.cells[end - self.n_states(ins):end]]

    def is_box(self, c):
        meta = self.meta
        return c < self.dev.out_cells and (not self.have_meta or bool(meta[2 * c] or meta[2 * c + 1]))

    def box_at(self, c):
        """Box met uitgangscel c; een uitgangscel zonder instructie is een const-box."""
        if c >= self.dev.cells:
            raise GraphError("address outside the memory")
        if c not in self.by_cell:
            if not self.is_box(c):
                raise GraphError("reference to an unknown box")
            uid = self.g.add_node("const", [from_raw(self.cells[c])])
            self.by_cell[c] = uid
            self.first_cell[uid] = c
            self.index[uid] = -1
        return self.by_cell[c]

    def ref_uid(self, r):
        return self.vref[r] if r >= VREF else self.box_at(r)

    def connect(self):
        """De draden en argumenten van elke box, de draden naar bus.join/bus.split, en welke draden vertraagd zijn."""
        g, index = self.g, self.index
        edge_in = {(d, slot): (src, out) for src, out, d, slot in self.edges}
        for ins in self.instrs:
            if "members" in ins:
                self.connect_mc(ins, edge_in)
            else:
                self.connect_box(ins, edge_in)
        for src, out, d, slot in self.edges:          # draden naar bus.join / bus.split
            if d >= VREF:
                g.connect(self.ref_uid(src), self.vref[d], slot, out)
        g.block_delays = set(self.zb_links)
        for l in g.links:                             # achterwaartse draden tussen gewone nodes waren vertraagd
            if l in g.block_delays:
                continue
            sk, dk = index[l[0]], index[l[1]]
            if sk >= 0 and dk >= 0 and TYPES[g.nodes[l[0]]["type"]]["kind"] in ("op", "mc") \
                    and TYPES[g.nodes[l[1]]["type"]]["kind"] in ("op", "mc") and sk >= dk and not delay_late(g, l):
                g.fixed_delays.add(l)

        for u, n in g.nodes.items():                      # selector/gate: het aantal staat niet in het programma, dus tot de laatste draad
            spec = TYPES[n["type"]]
            if spec["count"] == "in":
                n["args"] = [float(max([l[2] for l in g.links if l[1] == u] + [2]))]
            elif spec["count"] == "out":
                n["args"] = [float(max([g.outlet_of(l) + 1 for l in g.links if l[0] == u] + [2]))]

    def connect_mc(self, ins, edge_in):
        """Multikanaals box: draden uit de tabel, argumenten uit de kanalen."""
        g, cells, consts = self.g, self.cells, self.consts
        spec = ins["spec"]
        mc = spec["mc"]
        members = ins["members"]
        if mc["param"] == "imm":
            args = [float(m["imm"]) for m in members]
        else:
            p = mc["param"]
            args = []
            for m in members:
                consts[m["ins"][p]] = cells[m["ins"][p]]
                args.append(from_raw(cells[m["ins"][p]]))
        if spec["inputs"]:
            w = edge_in.get((ins["dst"], 0))
            if w is not None:
                g.connect(self.ref_uid(w[0]), ins["uid"], 0, w[1])
                for m in members:                     # constante-cellen die via draadwerk (combine/split) in gebruik zijn
                    c0 = m["ins"][0]
                    if c0 not in self.by_cell and not self.is_box(c0):
                        consts.setdefault(c0, cells[c0])
            else:
                for m in members:                     # ongekoppeld: de ingang staat op de gedeelde constante
                    consts[m["ins"][0]] = cells[m["ins"][0]]
        g.nodes[ins["uid"]]["args"] = args

    def connect_box(self, ins, edge_in):
        """Gewone box: elke ingang wordt een draad (van een box of een blokdraad) of een waarde (een gedeelde constante)."""
        g, cells, consts, by_cell, is_box, box_at = self.g, self.cells, self.consts, self.by_cell, self.is_box, self.box_at
        vals, links = [], []
        if ins["spec"]["name"] == "num" and ins["ins"] == [ins["dst"]]:   # een getalbox zonder draad leest zijn eigen cel
            return
        for slot, c in enumerate(ins["ins"]):
            if c in self.zb_src:                      # leest een blokdraad: de draad komt van de bron van zb.wr
                c_rd, (c, b) = c, self.zb_src[c]
                if c >= self.dev.cells or not (by_cell.get(c) is not None or is_box(c)):
                    raise GraphError("block wire without a source box in the program on the device")
                src = box_at(c)
                links.append((src, ins["uid"], slot, c - self.first_cell[src] if TYPES[g.nodes[src]["type"]]["outs"] else 0))
                vals.append(None)
                self.zb_links[(src, ins["uid"], slot)] = (c_rd, b)
                continue
            if c >= self.dev.cells:
                raise GraphError("address outside the memory")
            w = edge_in.get((ins["dst"], slot))
            if w is not None:
                links.append((self.ref_uid(w[0]), ins["uid"], slot, w[1]))
                vals.append(None)
                if c not in by_cell and not is_box(c):
                    consts.setdefault(c, cells[c])
            elif c in by_cell or is_box(c):
                src = box_at(c)                       # bij een node met meerdere uitgangen bepaalt de cel de uitgang
                links.append((src, ins["uid"], slot, c - self.first_cell[src] if TYPES[g.nodes[src]["type"]]["outs"] else 0))
                vals.append(None)
            else:
                consts[c] = cells[c]
                vals.append(cells[c])
        for c in ins.get("limits", ()):               # write op een matrix: zijn grenzen, de gedeelde constanten van die matrix
            consts[c] = cells[c]
        for l in links:
            g.connect(*l)
        if ins["spec"]["states"]:                         # toggle, toggles: al gedaan in make_boxes
            pass
        elif ins["spec"].get("grid"):
            lims = [from_raw(v) for v in vals[GRID_IN:]]
            if len(lims) == 2 and lims[0] == lims[1]:             # geen grenzen
                lims = []
            elif len(lims) == 2 and lims[1] >= NO_LIMIT * 0.99:
                lims = lims[:1]
            g.nodes[ins["uid"]]["args"] = self.grid_head(ins) + lims
        elif not ins["spec"]["count"]:
            g.nodes[ins["uid"]]["args"] = self.box_args(ins, vals)

    @staticmethod
    def box_args(ins, vals):
        """De argumenten van een box uit de waarden op zijn ingangen (None: een draad) en de bytes achter de instructie."""
        spec = ins["spec"]
        args = []
        for slot in arg_slots(spec):
            args.append(vals[slot])
        if spec["imm"]:
            args.append(ins["imm"])
        defaults = [to_raw(spec["inputs"][i]["default"]) for i in arg_slots(spec)] + ([spec["imm"]["default"]] if spec["imm"] else [])
        while args and (args[-1] is None or args[-1] == defaults[len(args) - 1]):
            args.pop()
        out = []
        for k, a in enumerate(args):                  # een ingang met de standaardwaarde wordt een lege plek (een pin)
            if k < len(arg_slots(spec)):
                out.append(None if a is None or a == defaults[k] else from_raw(a))
            else:
                out.append(defaults[k] if a is None else a)
        if is_dsp(spec):                             # DaisySP: [adres u24][buffer-id?]; de buffernaam wordt b<id>
            out = ([f"b{ins['raw'][3]}"] if spec["strs"] else []) + out
        elif spec["name"] == "digital.in":
            out = [ins["imm"]] + ([] if ins["raw"][1] == 1 else [ins["raw"][1] - 256 if ins["raw"][1] > 127 else ins["raw"][1]])
        elif spec["immlen"]:                         # buffers: de namen zijn niet op de MCU bewaard, b<id> neemt hun plaats in
            raw = ins["raw"]
            out = [f"{ins.get('buf', 'b')}{raw[0]}"]
            if spec["name"] == "buffer":
                out.append(float(int.from_bytes(bytes(raw[4:7]), "big")))
            elif len(raw) > 1 and raw[1]:
                if raw[1] >= len(spec["strs"][1]["choices"]):
                    raise GraphError(f"{spec['name']}: unknown mode in the program on the device")
                out.append(spec["strs"][1]["choices"][raw[1]])
        return out

    # ---- de celindeling overnemen ----------------------------------------------------
    def take_layout(self):
        """De celindeling van de MCU als _State: boxes, pool, toestand, blokdraden, MIDI-learn en constanten."""
        s = _State(self.dev.out_cells, self.dev.cells)
        self.take_boxes(s)
        self.take_pool(s)
        self.take_binds(s)
        for c, raw in self.consts.items():
            s.free.discard(c)
            if raw in s.consts:
                s.pend.add(c)
            else:
                s.consts[raw] = c
                s.shadow[c] = raw
        return s

    def take_boxes(self, s):
        """Uitgangscellen van de boxes; bedieningsboxen krijgen hun stand."""
        cells = self.cells
        for uid, n in self.g.nodes.items():
            if uid in self.vref.values():
                continue
            c = self.first_cell[uid]
            s.out[uid] = (c, n["type"])
            s.free.discard(c)
            ins_ = next((i for i in self.instrs if i["uid"] == uid), None)
            if ins_ is not None and "mc_cells" in ins_:
                s.chs[uid] = list(ins_["mc_cells"])
                s.free -= set(ins_["mc_cells"])
            elif ins_ is not None and self.n_cells(ins_) > 1:
                s.chs[uid] = list(range(c, c + self.n_cells(ins_)))
                s.free -= set(s.chs[uid])
            if max(s.chs.get(uid, [c])) >= self.dev.out_cells:
                raise GraphError("address outside the memory")
            if TYPES[n["type"]].get("grid"):
                for k, cell in enumerate(grid_cells(n)):
                    if TYPES[cell["type"]]["widget"] in VALUE_WIDGETS:
                        s.shadow[c + GRID_OUT + k] = cells[c + GRID_OUT + k]
                        cell["val"] = from_raw(cells[c + GRID_OUT + k])
            k = len(states_of(n, TYPES[n["type"]]))
            for x in s.chs[uid][-k:] if k else ():
                s.shadow[x] = cells[x]
            if holds_value(n, TYPES[n["type"]]) and not is_level(self.g, uid):
                c += STATE_OUT if k else 0
                s.shadow[c] = cells[c]
                if TYPES[n["type"]].get("widget") in VALUE_WIDGETS:
                    n["val"] = from_raw(cells[c])

    def take_pool(self, s):
        """Buffers, DaisySP-objecten, toestandscellen en blokdraden."""
        instrs = self.instrs
        bufdef = {i["raw"][0]: (int.from_bytes(bytes(i["raw"][1:4]), "big"), int.from_bytes(bytes(i["raw"][4:7]), "big"))
                  for i in instrs if i["spec"]["name"] == "buffer"}
        s.bufs = {f"b{k}": v for k, v in bufdef.items()}   # de buffers houden hun plek (en inhoud) bij de volgende compilatie
        for ins in instrs:
            sp = ins["spec"]
            if is_dsp(sp):                            # de DaisySP-instanties die op de MCU draaien
                s.dsp[ins["uid"]] = (sp["id"], int.from_bytes(bytes(ins["raw"][0:3]), "big"), bufdef.get(ins["raw"][3]) if sp["strs"] else None)
        for ins in instrs:
            if ins["st"] is not None:
                n = ins["nst"]                        # z.blk: een z met een toestandscel
                if ins["st"] + n > self.dev.cells:
                    raise GraphError("state cells outside the memory")
                s.blocks[ins["uid"]] = (ins["st"], n)
                s.free -= set(range(ins["st"], ins["st"] + n))
        by_dst = {ins["dst"]: ins["uid"] for ins in instrs}
        s.seen_holds = [(by_dst[ins["ins"][1]], ins["uid"], ins["dst"]) for ins in instrs
                        if ins["spec"]["name"] == "sah" and ins["st"] == ins["dst"] and ins["ins"][1] in by_dst]
        for l, (c, at) in self.zb_links.items():     # blokdraden houden hun cel en hun ring (en de inhoud daarvan)
            s.bw[l] = (c, at)
            s.free.discard(c)

    def take_binds(self, s):
        """MIDI-learn: de koppeling terug op de bedieningsbox (learn), met zijn cel."""
        g, cells = self.g, self.cells
        for ins in self.bind_ins:
            cl = ins["ins"]
            if ins["dst"] >= self.dev.out_cells or any(c >= self.dev.cells for c in cl):
                raise GraphError("address outside the memory")
            t = cl[7]
            uid = self.by_cell.get(t)
            if ins["spec"] is BINDC:                                  # een cel van een matrix
                k = t - self.first_cell[uid] - GRID_OUT if uid is not None and TYPES[g.nodes[uid]["type"]].get("grid") else -1
                if k < 0 or s.blocks[uid][0] + 2 != cl[8]:
                    raise GraphError("MIDI learn without a matrix in the program on the device")
                self.take_bind(s, ins, grid_cells(g.nodes[uid])[k], cell_fid(uid, k))
                continue
            if uid is None:                                           # trigger: het doel is zijn eerste toestandscel
                uid = next((u for u, (b, _n) in s.blocks.items() if b == t), None)
            if uid is None or TYPES[g.nodes[uid]["type"]].get("widget") not in LEARN_WIDGETS:
                raise GraphError("MIDI learn without a control in the program on the device")
            raw = self.take_bind(s, ins, g.nodes[uid], uid)
            if TYPES[g.nodes[uid]["type"]].get("widget") == "num" and int(raw[2]) >> 3 == 0:
                g.nodes[uid]["args"] = [from_raw(raw[3]), from_raw(raw[4])]   # de grenzen staan alleen hier in het programma

    def take_bind(self, s, ins, node, key):
        """Een koppeling: learn op de box (of cel) node, en zijn cel onder nummer key in de indeling. Geeft de ruwe waarden."""
        cl, cells = ins["ins"], self.cells
        raw = [cells[c] for c in cl[:7]]
        kind = {**{v: k for k, v in BIND_SRC.items()}, 3: "note"}.get(int(raw[2]) & 7)
        if kind is None:
            raise GraphError("unknown MIDI learn in the program on the device")
        node["learn"] = {"kind": kind, "ch": int(raw[0]), "num": int(raw[1])}
        s.binds[key] = (ins["dst"], tuple(raw) + tuple(cl[7:]))
        s.free.discard(ins["dst"])
        for c in cl[:7]:
            self.consts[c] = cells[c]
        return raw

    def fold_lamps(self, s):
        """De meter die flatten aan een trigger met een draad zet is geen eigen box: weg uit de patch, met behoud van zijn cel."""
        g = self.g
        for u in [u for u in g.nodes if has_lamp(g, u)]:
            m = next((l[1] for l in g.links if l[0] == u and TYPES[g.nodes[l[1]]["type"]]["name"] == "meter"), None)
            if m is not None:
                g.remove_node(m)
                for d in (s.out, s.chs, s.blocks):
                    if m in d:
                        d[lamp_fid(u)] = d.pop(m)

    # ---- posities --------------------------------------------------------------------
    def place(self):
        """Posities uit `meta` (per uitgangscel x/16 en y/16); boxes zonder positie worden automatisch gerangschikt."""
        g, meta = self.g, self.meta
        have = len(meta) >= 2 * self.dev.out_cells
        real = [u for u in g.nodes if u not in self.vref.values()]
        for uid in real:
            c = self.first_cell[uid]
            if have and (meta[2 * c] or meta[2 * c + 1]):
                g.nodes[uid]["pos"] = (meta[2 * c] * 16.0, meta[2 * c + 1] * 16.0)
            else:
                g.nodes[uid]["pos"] = None
        if any(g.nodes[u]["pos"] is None for u in real):
            self.dev._layout(g, self.index)
