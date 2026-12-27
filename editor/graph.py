"""Het graph-model zonder MCU: nodetypes (ook de editor-eigen types zoals comment, for, lookup en bank), argumenten en
in-/uitgangen, de analyse (volgorde, feedback, blokken), de Graph zelf, flatten(), het delen van subpatches en Compiled
(het resultaat van een compilatie). Geen GUI-afhankelijkheden. Zie compiler.py voor het geheugenmodel van de MCU."""
import heapq
import json
import math
import re
from dataclasses import dataclass, field

from nodespec import (GRID_IN, GRID_INDEX_OUT, GRID_VALUE_OUT, grid_nums, grid_shape, grid_words, states_of, widget_limits, renumber_cells, cells_dict, kept_val, grid_cells, grid_limits, is_level, BUF_MAX, GraphError, IO, LOOKUP, LOOKUP_NODE, LOOP_MUL, MAX_LOOP, SYSEX_MAX, SYSEX_TEXT,
    SYSTEM_CONSTS, TYPES, arg_slots, arg_value, bank_size, clear_arg, delay_late, drop_wired_args, is_expr,
    lookup, macro_error, max_args, mc_args_error, mc_role, count_error, n_inputs_of, n_outlets_of, n_outs, number_ports, port_name,
    port_problem, ports_of, split_args, strs_error, to_raw, visible_inputs)


RATES = ("block", "sample")                         # waarden van het node-veld "rate" (met de hand geforceerd)


def macro_sub(node, fid=0):
    """De nodes waar een lookup- of bank-box uit bestaat, als subpatch (inlets/outlets op nummer). De waarden van lookup moeten al
    uitgerekend zijn (flatten); in walk_fids telt alleen het aantal nodes. lookup gebruikt een eigen buffer (lookup.<fid>):
    een write per waarde (vaste plek en waarde: die draaien een keer per blok) en een read met clip."""
    spec = TYPES[node["type"]]
    g = Graph()
    if spec is LOOKUP_NODE:
        vals = [a if isinstance(a, (int, float)) else 0.0 for a in node["args"] if not isinstance(a, str)] or [0.0]
        name = f"lookup.{fid}"
        inl, o0, o1 = g.add_node("inlet", [0.0]), g.add_node("outlet", [0.0]), g.add_node("outlet", [1.0])
        b = g.add_node("buffer", [name, float(len(vals))])
        g.connect(b, o1, 0)
        for k, v in enumerate(vals):
            w = g.add_node("write", [name])
            g.connect(g.add_node("const", [float(k)]), w, 0)
            g.connect(g.add_node("const", [float(v)]), w, 1)
        r = g.add_node("read", [name])
        g.connect(inl, r, 0)
        g.connect(r, o0, 0)
    elif spec is SYSEX_TEXT:                           # eigen buffer sysex.<fid> van 2n: het bericht, en de kopie die de MCU bijhoudt
        name = f"sysex.{fid}"
        items = []
        for a in node["args"]:
            if isinstance(a, str):
                items += [float(ord(ch)) for ch in a]
            else:
                items.append(a if a is None else (float(a) if isinstance(a, (int, float)) else 0.0))
        items = items[:SYSEX_MAX] or [None]
        g.add_node("buffer", [name, float(2 * len(items))])
        so = g.add_node("midi.sysexoutbuf", [name, "verandering"])   # verstuurt als een byte verandert (en de eerste keer)
        g.connect(g.add_node("const", [1.0]), so, 0)
        k = 0
        for p, v in enumerate(items):                  # vaste bytes: een keer per blok; ingangen: elke sample (afronden doet de MCU)
            w = g.add_node("write", [name])
            g.connect(g.add_node("const", [float(p)]), w, 0)
            if v is None:
                g.connect(g.add_node("inlet", [float(k)]), w, 1)
                k += 1
            else:
                g.connect(g.add_node("const", [v]), w, 1)
    else:                                              # bank naam n: buffer naam n, ingang k schrijft op plek k
        name = next((a for a in node["args"] if isinstance(a, str)), "")
        n = bank_size(node)
        o = g.add_node("outlet", [0.0])
        g.connect(g.add_node("buffer", [name, float(n)]), o, 0)
        for k in range(n):
            inl = g.add_node("inlet", [float(k)])
            w = g.add_node("write", [name])
            g.connect(g.add_node("const", [float(k)]), w, 0)
            g.connect(inl, w, 1)
    return g




































# ---------------------------------------------------------------------------------------------
@dataclass
class Analysis:
    order: list                              # uid's van instructies in uitvoervolgorde (z-nodes laatst)
    broken: set = field(default_factory=set)  # links (src, dst, slot) die automatisch een sample vertraging kregen


def _tarjan(nodes, edges):
    succ = {u: [] for u in nodes}
    for s, d, _ in edges:
        succ[s].append(d)
    index, low, on, stack, out = {}, {}, set(), [], []
    counter = [0]

    def enter(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        return v, iter(succ[v])

    def visit(root):                         # met een eigen stapel: een keten van 1000 boxen past niet in Pythons recursielimiet
        todo = [enter(root)]
        while todo:
            v, it = todo[-1]
            for w in it:
                if w not in index:
                    todo.append(enter(w))
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            else:
                todo.pop()
                if todo:
                    low[todo[-1][0]] = min(low[todo[-1][0]], low[v])
                if low[v] == index[v]:
                    comp = []
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        comp.append(w)
                        if w == v:
                            break
                    out.append(comp)

    for v in sorted(nodes):
        if v not in index:
            visit(v)
    return out


MIDI_OUTS = {"midi.ccout", "midi.nrpnout", "midi.noteout", "midi.sysexoutbuf"}   # hun berichten moeten in de volgorde van de samples blijven


def group_order(units, edges, pos, cond):
    """Volgorde van `units` waarin elke draad uit `edges` (a voor b) klopt: steeds de kleinste pos die kan, maar liefst een unit met
    dezelfde if (cond: unit -> poort) als de vorige, zodat een if zo min mogelijk stukken heeft. None bij een lus."""
    indeg, succ = {u: 0 for u in units}, {u: [] for u in units}
    for a, b in edges:
        succ[a].append(b)
        indeg[b] += 1
    ready, out, cur = {u for u, k in indeg.items() if k == 0}, [], None
    while ready:
        u = min(ready, key=lambda u: (cond(u) != cur, pos(u)))
        ready.discard(u)
        cur = cond(u)
        out.append(u)
        for d in succ[u]:
            indeg[d] -= 1
            if indeg[d] == 0:
                ready.add(d)
    return out if len(out) == len(units) else None


def plan_blocks(sample, edges, together, pos, zset=frozenset(), cond=None):
    """Verdeelt het sampledeel in blokken en eilanden. sample: uid's in de volgorde van de analyse; edges: (bron, doel) tussen
    die boxen (alle draden, ook vertraagde en die uit een z); together: groepen die samen per sample moeten (vertraagde draden,
    gebruikers van een buffer die per sample beschreven wordt, MIDI-uit); pos: uid -> plaats in de analyse; zset: de z-boxen.
    Een lus (sterk samenhangend) wordt een eiland; groepen die elkaar via een pad buiten de groep raken worden samengevoegd tot
    de samengetrokken graph geen lus meer heeft (een eiland moet in een keer kunnen draaien). Geeft [(eiland, [uid, ...])] in
    uitvoervolgorde; binnen een eiland de volgorde van de analyse (dus dezelfde vertragingen als bij uitvoering per sample).
    cond: box -> poort van zijn if; dan komen de boxen van een if zoveel mogelijk bij elkaar."""
    parent = {u: u for u in sample}

    def find(u):
        while parent[u] != u:
            parent[u] = parent[parent[u]]
            u = parent[u]
        return u

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            lo, hi = sorted((ra, rb), key=pos.get)
            parent[hi] = lo
    marked = set()
    eset = set(edges)
    for comp in _tarjan(sample, [(a, b, 0) for a, b in eset]):
        if len(comp) > 1 or (comp[0], comp[0]) in eset:
            marked.update(comp)
            for x in comp[1:]:
                union(comp[0], x)
    for grp in together:
        grp = [u for u in grp if u in parent]
        marked.update(grp)
        for x in grp[1:]:
            union(grp[0], x)
    while True:
        cedges = {(find(a), find(b)) for a, b in eset if find(a) != find(b)}
        units = sorted({find(u) for u in sample}, key=pos.get)
        merged = False
        # een z in een eiland die door een ander eiland gelezen wordt: samen. Het andere eiland zou zijn cel met tmp.get
        # overschrijven met de vertraagde waarde, en dan mist de z zijn laatste ingang voor het volgende blok.
        for a, b in sorted(eset, key=lambda e: (pos[e[0]], pos[e[1]])):
            if a in zset and a in marked and b in marked and find(a) != find(b):
                union(a, b)
                merged = True
        if merged:
            continue
        for comp in _tarjan(units, [(a, b, 0) for a, b in cedges]):
            if len(comp) > 1:
                marked.update(u for u in sample if find(u) in comp)
                for x in comp[1:]:
                    union(comp[0], x)
                merged = True
        if not merged:
            break
    members = {}
    for u in sorted(sample, key=pos.get):
        members.setdefault(find(u), []).append(u)
    if cond:
        island = {find(u) for u in marked}
        same = {r: conds.pop() if len(conds := {cond.get(u) for u in us}) == 1 else None for r, us in members.items()}
        return [(r in island, members[r]) for r in group_order(list(members), cedges, lambda r: pos[members[r][0]], same.get)]
    indeg = {r: 0 for r in members}
    succ = {r: [] for r in members}
    for a, b in cedges:
        succ[a].append(b)
        indeg[b] += 1
    heap = [(pos[members[r][0]], r) for r, k in indeg.items() if k == 0]
    heapq.heapify(heap)
    out = []
    while heap:
        _k, r = heapq.heappop(heap)
        out.append((r in {find(u) for u in marked}, members[r]))
        for d in succ[r]:
            indeg[d] -= 1
            if indeg[d] == 0:
                heapq.heappush(heap, (pos[members[d][0]], d))
    return out


def new_sub(spec):
    """De inhoud van een nieuwe box met een subgraph: leeg, en bij een if de ingang voor de voorwaarde."""
    g = Graph()
    if spec["kind"] == "if":
        g.add_node("inlet", ["aan", 0.0], (20, 10))
    return g


class Graph:
    def __init__(self):
        self.nodes = {}     # uid -> {"type": int, "args": [float, ...], "pos": (x, y)}
        self.links = []     # (src_uid, dst_uid, slot), in volgorde van aanmaken
        self.fixed_delays = set()   # draden die vast een sample vertraging hebben (bij het laden uit de MCU)
        self.block_delays = set()   # draden met een blokvertraging (zelf gekozen): de lezer krijgt de bron van een blok eerder
        self.outlets = {}   # draad -> uitgangsnummer van de bron, alleen als dat niet 0 is (bus.split heeft er meer dan een)
        self._next_uid = 1

    # ---- bewerken ---------------------------------------------------------
    def add_node(self, type_name: str, args=None, pos=(0, 0), uid=None) -> int:
        spec = lookup(type_name)
        if spec is None:
            raise GraphError(f"onbekende node '{type_name}'")
        if uid is None:
            uid = self._next_uid
        self._next_uid = max(self._next_uid, uid + 1)
        self.nodes[uid] = {"type": spec["id"], "args": list(args or []), "pos": tuple(pos)}
        if spec["kind"] in ("sub", "loop", "expr", "if"):
            self.nodes[uid]["sub"] = new_sub(spec)
        return uid

    def remove_node(self, uid: int):
        self.nodes.pop(uid, None)
        self.links = [l for l in self.links if uid not in (l[0], l[1])]
        self.fixed_delays = {l for l in self.fixed_delays if uid not in (l[0], l[1])}
        self.block_delays = {l for l in self.block_delays if uid not in (l[0], l[1])}
        self._sync_outlets()

    def set_args(self, uid: int, args):
        self.nodes[uid]["args"] = list(args)

    def _sync_outlets(self):
        keep = set(self.links)
        self.outlets = {l: o for l, o in self.outlets.items() if l in keep}

    def outlet_of(self, link) -> int:
        return self.outlets.get(tuple(link), 0)

    def connect(self, src: int, dst: int, slot: int, outlet: int = 0):
        if src not in self.nodes or dst not in self.nodes:
            raise GraphError("onbekende node")
        if TYPES[self.nodes[src]["type"]]["kind"] == "comment":
            raise GraphError("commentaar heeft geen uitgang", src)
        if slot >= n_inputs_of(self.nodes[dst], TYPES[self.nodes[dst]["type"]]):
            raise GraphError("deze node heeft die ingang niet", dst)
        if outlet >= max(1, n_outlets_of(self.nodes[src], TYPES[self.nodes[src]["type"]])):
            raise GraphError("deze node heeft die uitgang niet", src)
        self.fixed_delays = {l for l in self.fixed_delays if not (l[1] == dst and l[2] == slot)}
        self.block_delays = {l for l in self.block_delays if not (l[1] == dst and l[2] == slot)}
        self.links = [l for l in self.links if not (l[1] == dst and l[2] == slot)]  # een draad per ingang
        self.links.append((src, dst, slot))
        clear_arg(self.nodes[dst], slot)                     # een ingang met een draad heeft geen getal in de box
        self._sync_outlets()
        if outlet:
            self.outlets[(src, dst, slot)] = outlet

    def disconnect(self, src: int, dst: int, slot: int):
        self.links = [l for l in self.links if l != (src, dst, slot)]
        self.fixed_delays.discard((src, dst, slot))
        self.block_delays.discard((src, dst, slot))
        self._sync_outlets()

    def prune_links(self) -> bool:
        """Draden naar ingangen of van uitgangen die (na een andere argumentenlijst) niet meer bestaan vervallen; een ingang
        met een getal in de box heeft geen pin, dus ook geen draad."""
        keep = [l for l in self.links
                if l[2] in visible_inputs(self.nodes[l[1]], TYPES[self.nodes[l[1]]["type"]])
                and self.outlet_of(l) < n_outlets_of(self.nodes[l[0]], TYPES[self.nodes[l[0]]["type"]])]
        changed = len(keep) != len(self.links)
        self.links = keep
        self.fixed_delays = {l for l in self.fixed_delays if l in set(keep)}
        self.block_delays = {l for l in self.block_delays if l in set(keep)}
        self._sync_outlets()
        return changed

    def block_delay_ok(self, link) -> str:
        """Waarom deze draad geen blokvertraging kan krijgen ('' = kan wel): alleen tussen twee gewone boxen met een kanaal."""
        src, dst, _slot = link
        for u in (src, dst):
            sp = TYPES[self.nodes[u]["type"]]
            if sp["kind"] in ("sub", "port", "virtual", "expr", "if") or mc_role(sp) == "chan" or n_outs(sp) > 1:
                return "blokvertraging kan alleen op een draad tussen twee gewone boxen (geen subpatch, expressiebox, bus of box met meer uitgangen)"
        return ""

    def toggle_block_delay(self, link) -> str:
        """Blokvertraging op een draad aan/uit. Geeft een melding."""
        link = tuple(link)
        if link not in self.links:
            return ""
        if link in self.block_delays:
            self.block_delays.discard(link)
            return "blokvertraging uit"
        why = self.block_delay_ok(link)
        if why:
            return why
        self.block_delays.add(link)
        self.fixed_delays.discard(link)
        return "blokvertraging aan: de draad levert de bron van een blok eerder (een lus erdoor rekent per blok)"

    # ---- analyse ----------------------------------------------------------
    def analyze(self) -> Analysis:
        """Uitvoervolgorde en feedback. Alleen draden tussen gewone nodes bepalen de volgorde; een draad uit een
        z-node leest per definitie de vorige sample. Lussen tussen gewone nodes worden automatisch doorbroken
        op de laatst gemaakte draad van de lus (die draad leest dan ook de vorige sample)."""
        ops = [u for u, n in self.nodes.items() if TYPES[n["type"]]["kind"] in ("op", "mc")]
        zs = [u for u, n in self.nodes.items() if TYPES[n["type"]]["kind"] == "delay"]
        opset = set(ops)
        # een draad met blokvertraging telt niet voor de volgorde (de lezer krijgt de bron van een blok eerder) en is nooit vertraagd
        indexed = [(i, l) for i, l in enumerate(self.links) if l[0] in opset and l[1] in opset and l not in self.block_delays]
        broken = {l for _, l in indexed if l in self.fixed_delays and not delay_late(self, l)}
        cut = set()                                      # draden naar in/feedback van een delay die een lus breken
        while True:
            active = [(i, l) for i, l in indexed if l not in broken and l not in cut]
            comps = _tarjan(ops, [l for _, l in active])
            bad = [set(c) for c in comps if len(c) > 1 or any(l[0] == l[1] == c[0] for _, l in active)]
            if not bad:
                break
            for comp in bad:
                cand = [(i, l) for i, l in active if l[0] in comp and l[1] in comp]
                dl = [x for x in cand if delay_late(self, x[1])]
                if dl:
                    cut.add(max(dl)[1])                  # een delay in de lus: die breekt hem (geen extra sample)
                else:
                    broken.add(max(cand)[1])
        active = [l for _, l in indexed if l not in broken and l not in cut]
        # een vaste vertraging (uit de MCU of uit een bestand) blijft vertraagd, ook als hij geen lus breekt: de lezer moet
        # dan voor de bron komen. Lukt dat niet (twee vaste draden die elkaar tegenspreken), dan alleen de gewone volgorde.
        rev = [(l[1], l[0], l[2]) for _, l in indexed
               if l in broken and l in self.fixed_delays and l[0] != l[1] and not delay_late(self, l)]
        # midi.sysexoutbuf leest zijn buffer zonder draad van de writes: die moeten eerst (anders een sample te laat, en bij
        # midi.sysexout een eerste bericht met nullen). Alleen een volgorde, geen draad; geeft het een lus, dan zonder.
        def bufname(u):
            return next((a for a in self.nodes[u]["args"] if isinstance(a, str)), None)
        sx = [u for u in ops if TYPES[self.nodes[u]["type"]]["name"] == "midi.sysexoutbuf"]
        after = [(w, u, -1) for u in sx for w in ops
                 if TYPES[self.nodes[w]["type"]]["name"] == "write" and bufname(w) == bufname(u)] if sx else []
        order = None
        for edges in ((active + rev + after), (active + rev), active):
            try:
                order = self._kahn(ops, edges)
                break
            except GraphError:
                continue
        if order is None:
            order = self._kahn(ops, active)
        # Een draad leest de vorige sample precies als zijn bron later in de volgorde staat dan de lezer (of dezelfde node is);
        # behalve een draad naar in/feedback van een delay: die delay schrijft pas na zijn bron (delay.rd ... delay.wr).
        pos = {u: k for k, u in enumerate(order)}
        broken = {l for _, l in indexed if pos[l[0]] >= pos[l[1]] and not delay_late(self, l)}
        # z-nodes: een z die uit een andere z leest moet eerst, anders ziet hij al de nieuwe waarde
        zset = set(zs)
        zedges = [(l[1], l[0], l[2]) for l in self.links if l[0] in zset and l[1] in zset]   # lezer vóór bron
        try:
            zorder = self._kahn(zs, zedges)
        except GraphError:
            stuck = min(zs)
            raise GraphError("een lus van alleen z-nodes kan niet; zet er een andere node tussen", stuck)
        return Analysis(order + zorder, broken)

    @staticmethod
    def _kahn(nodes, edges):
        indeg = {u: 0 for u in nodes}
        out = {u: [] for u in nodes}
        for s, d, _ in edges:
            indeg[d] += 1
            out[s].append(d)
        heap = [u for u, k in indeg.items() if k == 0]
        heapq.heapify(heap)               # kleinste uid eerst: stabiele volgorde
        order = []
        while heap:
            u = heapq.heappop(heap)
            order.append(u)
            for d in out[u]:
                indeg[d] -= 1
                if indeg[d] == 0:
                    heapq.heappush(heap, d)
        if len(order) != len(nodes):
            raise GraphError("lus in de graph")
        return order

    def resolve_args(self, uid: int):
        """Geeft (ingangswaarden-raw per slot, imm of None) voor ongekoppelde ingangen; controleert aantal en bereik."""
        n = self.nodes[uid]
        spec = TYPES[n["type"]]
        args = n["args"]
        if mc_role(spec):
            err = mc_args_error(spec, args)
            if err:
                raise GraphError(err, uid)
            return [to_raw(inp["default"]) for inp in spec["inputs"]], None
        if spec["kind"] == "macro":
            err = macro_error(spec, args)
            if err:
                raise GraphError(err, uid)
            return [to_raw(inp["default"]) for inp in spec["inputs"]], None
        if len(args) > max_args(spec):
            raise GraphError(f"'{spec['name']}' heeft maar {max_args(spec)} argument(en)", uid)
        strs, args = split_args(args)
        if spec["strs"]:
            err = strs_error(spec, strs)
            if err:
                raise GraphError(err, uid)
        raws = [to_raw(inp["default"]) for inp in spec["inputs"]]
        k = 0
        for i in arg_slots(spec):
            if k < len(args) and args[k] is not None:          # None: een lege plek (open ingang, standaardwaarde)
                raws[i] = to_raw(args[k])
            k += 1
        imm = None
        if spec["imm"]:
            v = args[k] if k < len(args) else spec["imm"]["default"]
            lim = IO[spec["imm"]["io"]]
            if v != int(v) or not 0 <= int(v) < lim:
                raise GraphError(f"{spec['name']} {spec['imm']['name']}: kies 0..{lim - 1}", uid)
            imm = int(v)
            k += 1
        err = count_error(spec, args)
        if err:
            raise GraphError(err, uid)
        if spec.get("grid") and len(spec["nums"]) > 2:         # min en max (niet bij toggles en triggers)
            raws[GRID_IN:] = [to_raw(v) for v in grid_limits(n, spec)]
        for j, d in enumerate(spec["nums"]):
            v = args[k + j] if k + j < len(args) else d["default"]
            if spec["name"] == "buffer" and (v != int(v) or not 1 <= v <= BUF_MAX):
                raise GraphError(f"buffer: grootte 1 t/m {BUF_MAX}", uid)
        return raws, imm

    # ---- opslaan / laden --------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "version": 2,
            "nodes": [dict({"uid": u, "type": TYPES[n["type"]]["name"], "args": list(n["args"]), "pos": list(n["pos"])},
                           **({"val": v} if (v := kept_val(n, TYPES[n["type"]])) is not None else {}),
                           **{k: n[k] for k in ("w", "h") if n.get(k) is not None},
                           **({"flip": True} if n.get("flip") else {}),           # ingangen links, uitgangen rechts
                           **({"learn": dict(n["learn"])} if n.get("learn") else {}),
                           **({"fb": n["fb"]} if n.get("fb") is not None else {}),   # NRPN van de terugmelding (touch.py)
                           **({"cells": cells_dict(n)} if any(cells_dict(n)) else {}),   # standen en MIDI-learn van een matrix
                           **({"params": dict(n["params"])} if n.get("params") else {}),   # [echo time_ms=6]
                           **({"synced": n["synced"]} if n.get("synced") else {}),  # versie die hij met zijn bestand deelt
                           **({"rate": n["rate"]} if n.get("rate") in RATES else {}),   # met de hand geforceerd: block of sample
                           **({"sub": n["sub"].to_dict()} if n.get("sub") is not None else {}))
                      for u, n in sorted(self.nodes.items())],
            "links": [list(l) for l in self.links],
            "outlets": [list(l) + [o] for l, o in sorted(self.outlets.items())],
            "fixed_delays": sorted(list(l) for l in self.fixed_delays),
            **({"block_delays": sorted(list(l) for l in self.block_delays)} if self.block_delays else {}),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Graph":
        g = cls()
        for n in data["nodes"]:
            args = n.get("args")
            if args is None:                       # patchbestand uit versie 1: een enkele waarde
                args = [] if n.get("value") is None else [n["value"]]
            uid = g.add_node(n["type"], args, n.get("pos", (0, 0)), uid=n["uid"])
            if n.get("val") is not None:
                g.nodes[uid]["val"] = float(n["val"])
            for k in ("w", "h"):
                if n.get(k) is not None:
                    g.nodes[uid][k] = float(n[k])
            if n.get("flip"):                                 # ingangen links, uitgangen rechts
                g.nodes[uid]["flip"] = True
            if isinstance(n.get("learn"), dict):              # MIDI-learn: aan welk bericht de box gekoppeld is
                g.nodes[uid]["learn"] = dict(n["learn"])
            if isinstance(n.get("fb"), int):                  # terugmelding naar het touchscreen (zie touch.py)
                g.nodes[uid]["fb"] = n["fb"]
            if isinstance(n.get("cells"), list) and TYPES[g.nodes[uid]["type"]].get("grid"):
                g.nodes[uid]["cells"] = [{k: (dict(c[k]) if k == "learn" else float(c[k])) for k in ("val", "learn") if c.get(k) is not None}
                                         for c in n["cells"]]
            if isinstance(n.get("params"), dict) and n["params"]:   # parameters van een subpatch-box
                g.nodes[uid]["params"] = dict(n["params"])
            if isinstance(n.get("synced"), str) and n["synced"]:     # subpatch-bestand: de laatst gedeelde versie
                g.nodes[uid]["synced"] = n["synced"]
            if n.get("rate") in RATES:                                # met de hand geforceerde rate
                g.nodes[uid]["rate"] = n["rate"]
            if n.get("sub") is not None:
                g.nodes[uid]["sub"] = Graph.from_dict(n["sub"])
        outs = {tuple(o[:3]): o[3] for o in data.get("outlets", [])}
        for s, d, slot in data["links"]:
            g.connect(s, d, slot, outs.get((s, d, slot), 0))
        g.fixed_delays = {tuple(l) for l in data.get("fixed_delays", []) if tuple(l) in set(g.links)}
        g.block_delays = {tuple(l) for l in data.get("block_delays", []) if tuple(l) in set(g.links)}
        drop_wired_args(g)
        number_ports(g, deep=False)                # oude patch: in- en uitgangen krijgen hun nummer (van links naar rechts)
        return g


FLAT_BASE = 100000


def cell_fid(f, k):
    """Nummer van cel k van matrix f in de platte graph (een cel is geen eigen node; het nummer is er voor MIDI-learn en terugmelden)."""
    return (f + 1) * FLAT_BASE + k + 1


def lamp_fid(f):
    """Nummer van de meter aan een trigger met een draad op zijn ingang (box f in de platte graph). Een puls is te kort om terug te
    melden; de meter houdt hem ~0,3 s vast, en zo licht de knop in de editor op bij een flank."""
    return (f + 1) * FLAT_BASE + 1


def has_lamp(g, u) -> bool:
    """Is box u een trigger met een draad op zijn ingang? Dan zet flatten er een meter aan (lamp_fid)."""
    return TYPES[g.nodes[u]["type"]].get("widget") == "trigger" and any(l[1] == u for l in g.links)




def flatten(root: "Graph", prov=None):
    """Klapt subpatches (patcher/inlet/outlet) open tot een gewone graph. Een box in een subpatch krijgt het nummer
    (patcher-nummer + 1) * 100000 + eigen nummer; boxes op het hoogste niveau houden hun nummer.
    Geeft (platte graph, {nummer van een box in een subpatch: nummer van de patcher-box op het hoogste niveau}).
    Een draad met een vaste vertraging blijft vertraagd, ook als hij via een inlet of outlet loopt.
    prov (een dict): vult platte draad -> [(id(graph), draad), ...]: de draden in de (sub)graphs waar hij uit bestaat.
    Een if-box wordt een poort met het nummer van de box: een && (voorwaarde, poort van de if eromheen) met "gate": True. Elke
    box erin krijgt "cond": het nummer van die poort."""
    if not any(TYPES[n["type"]]["kind"] in ("sub", "comment", "loop", "expr", "param", "macro", "if") or any(is_expr(a) for a in n["args"])
               or is_level(root, u) or has_lamp(root, u) or n.get("fb") is not None for u, n in root.nodes.items()):
        if prov is not None:
            for l in root.links:
                prov[l] = [(id(root), l)]
        return root, {}

    class Ctx:
        def __init__(self, g, base, parent, puid, top, env=None, copies=None, rate=None, cond=None):
            self.g, self.base, self.parent, self.puid, self.top, self.children = g, base, parent, puid, top, {}
            self.rate = rate                               # geforceerde rate van de box eromheen: geldt voor alles erin zonder eigen rate
            self.env = env or {}                           # loopvariabelen
            self.cond = cond if cond is not None else (parent.cond if parent is not None else None)   # de poort van de if eromheen
            self.copies = copies                           # in een loop: alle kopieen (deze is copies[k])
            self.k = len(copies) if copies is not None else 0

    def carried(g, u):
        """Een inlet van een loop met een outlet met dezelfde naam: de waarde komt uit de vorige kopie."""
        nm = port_name(g, u)
        return nm and next((o for o in ports_of(g, "outlet") if port_name(g, o) == nm), None)

    def fid(ctx, u):
        return u if ctx.base is None else (ctx.base + 1) * FLAT_BASE + u

    def first_copy(ctx):
        """Zit deze graph in geen enkele loop, of in de eerste kopie ervan? (De bediening in een loop heeft een stand voor alle kopieen.)"""
        return ctx is None or (ctx.k == 0 and first_copy(ctx.parent))

    flat, owner = Graph(), {}
    feedback = []                                          # (nummer, box, statusbalk) met een terugmelding (zie add_feedback)
    lamps = {}                                             # meter -> trigger met een draad (zie lamp_fid)

    def params(ctx):
        """De parameterboxen in deze graph erbij in de env (ze mogen elkaar gebruiken, in elke volgorde)."""
        todo = {}
        for u, n in ctx.g.nodes.items():
            if TYPES[n["type"]]["kind"] == "param":
                name = sub_name(n)
                if name in todo:
                    raise GraphError(f"twee parameters heten '{name}'", fid(ctx, u))
                todo[name] = u
        env = dict(ctx.env)
        while todo:
            done = {}
            for name, u in todo.items():
                v = ctx.g.nodes[u]["args"][1] if len(ctx.g.nodes[u]["args"]) > 1 else 0.0
                try:
                    done[name] = float(arg_value(v, env))
                except GraphError:
                    pass
            if not done:                                       # niets meer uit te rekenen: de eerste melding
                name, u = next(iter(todo.items()))
                try:
                    arg_value(ctx.g.nodes[u]["args"][1], dict(env, **{k: 0.0 for k in todo if k != name}))
                    msg = f"parameter '{name}' gebruikt zichzelf (via andere parameters)"
                except GraphError as e:
                    msg = f"parameter '{name}': {e}"
                raise GraphError(msg, fid(ctx, u))
            env.update(done)
            for name in done:
                del todo[name]
        ctx.env = env

    def build(ctx):
        params(ctx)
        for u, n in ctx.g.nodes.items():
            kind = TYPES[n["type"]]["kind"]
            top = ctx.top if ctx.top is not None else u
            if kind == "if" and not ports_of(n["sub"], "inlet"):
                raise GraphError("if: [in 0] ontbreekt; dat is de voorwaarde", fid(ctx, u))
            if kind in ("sub", "expr", "loop", "if") and port_problem(n["sub"]):
                name = sub_name(n) if kind == "sub" else kind
                raise GraphError(f"{name}: {port_problem(n['sub'])}", fid(ctx, u))
            if kind == "if":                                   # de poort: && van de voorwaarde (ingang 0) en de poort eromheen
                f = fid(ctx, u)
                flat.nodes[f] = {"type": LOOKUP["&&"]["id"], "args": [1.0], "pos": n["pos"], "gate": True}
                if ctx.cond is not None:
                    flat.links.append((ctx.cond, f, 1))
                    flat.nodes[f]["args"] = []
                if ctx.top is not None:
                    owner[f] = ctx.top
            if kind in ("sub", "expr", "if"):                  # een expressiebox en een if klappen open als een subpatch
                env = dict(ctx.env)
                for k, v in (n.get("params") or {}).items():   # [echo time_ms=6]: geldt binnen deze subpatch
                    try:
                        env[k] = float(arg_value(v, ctx.env))
                    except GraphError as e:
                        raise GraphError(f"{sub_name(n)}: {k}: {e}", fid(ctx, u))
                ctx.children[u] = Ctx(n["sub"], fid(ctx, u), ctx, u, top, env, rate=n.get("rate") or ctx.rate,
                                      cond=fid(ctx, u) if kind == "if" else None)
                try:
                    build(ctx.children[u])
                except GraphError as e:                        # een ontbrekende waarde: zeg in welke subpatch
                    if kind == "sub" and "geen waarde" in str(e) and not str(e).startswith(f"{sub_name(n)}:"):
                        raise GraphError(f"{sub_name(n)}: {e}", e.uid if e.uid is not None else fid(ctx, u))
                    raise
            elif kind == "loop":                               # uitrollen: een kopie per waarde van de loopvariabele
                try:
                    var = next((a for a in n["args"] if isinstance(a, str)), None)
                    lo, hi = int(arg_value(n["args"][1], ctx.env)), int(arg_value(n["args"][2], ctx.env))
                except (GraphError, IndexError) as e:
                    raise GraphError(f"loop: {e}" if isinstance(e, GraphError) else "loop: geef for naam van tot", fid(ctx, u))
                if not var:
                    raise GraphError("loop: geef de naam van de loopvariabele (for i 0 8)", fid(ctx, u))
                if hi - lo > MAX_LOOP:
                    raise GraphError(f"loop: hoogstens {MAX_LOOP} keer", fid(ctx, u))
                copies = []
                for k in range(lo, max(lo, hi)):
                    c = Ctx(n["sub"], fid(ctx, u) * LOOP_MUL + (k - lo), ctx, u, top, dict(ctx.env, **{var: k}), copies,
                            rate=n.get("rate") or ctx.rate)
                    copies.append(c)
                    build(c)
                ctx.children[u] = copies
            elif kind == "macro":                              # lookup/bank: klapt open tot buffer, write, read en constanten
                f = fid(ctx, u)
                try:
                    args = [arg_value(a, ctx.env) if is_expr(a) else a for a in n["args"]]
                except GraphError as e:
                    raise GraphError(f"{TYPES[n['type']]['name']}: {e}", f)
                err = macro_error(TYPES[n["type"]], args)
                if err:
                    raise GraphError(err, f)
                inner = macro_sub(dict(n, args=args), f)
                ctx.children[u] = Ctx(inner, f, ctx, u, top, ctx.env, rate=n.get("rate") or ctx.rate)
                build(ctx.children[u])
            elif kind == "param":                              # een parameter: een constante met zijn waarde (met een draad)
                if not any(l[0] == u for l in ctx.g.links):
                    continue
                f = fid(ctx, u)
                flat.nodes[f] = {"type": LOOKUP["const"]["id"], "args": [ctx.env[sub_name(n)]], "pos": n["pos"]}
                if ctx.top is not None:
                    owner[f] = ctx.top
            elif kind not in ("port", "comment"):              # commentaar gaat niet naar de MCU
                f = fid(ctx, u)
                if TYPES[n["type"]].get("grid"):
                    grid_cells(n)                              # (de kopie deelt de cellen van de box zelf)
                flat.nodes[f] = {k: (list(v) if k == "args" else v) for k, v in n.items()}
                if ctx.cond is not None:
                    flat.nodes[f]["cond"] = ctx.cond
                if ctx.rate and not n.get("rate"):
                    flat.nodes[f]["rate"] = ctx.rate
                if any(is_expr(a) for a in n["args"]):
                    try:
                        flat.nodes[f]["args"] = [arg_value(a, ctx.env) for a in n["args"]]
                    except GraphError as e:
                        raise GraphError(str(e), f)
                if n.get("fb") is not None and first_copy(ctx):
                    feedback.append((f, dict(flat.nodes[f]), is_level(ctx.g, u)))
                if has_lamp(ctx.g, u):
                    lamps[lamp_fid(f)] = f
                if is_level(ctx.g, u):                         # een slider of num met een draad toont het signaal; de stand telt dan niet
                    flat.nodes[f].update(type=LOOKUP["num"]["id"], args=[], follow=True)
                    for k in ("val", "learn"):
                        flat.nodes[f].pop(k, None)
                if ctx.top is not None:
                    owner[f] = ctx.top

    def resolve(ctx, u, out, seen):
        """De echte box (en uitgang) die uiteindelijk de waarde levert, door inlets en patcher-uitgangen heen, en de draden
        waar dat langs ging: (box, uitgang, [(ctx, draad), ...])."""
        sp = TYPES[ctx.g.nodes[u]["type"]]
        if sp["kind"] not in ("sub", "port", "loop", "expr", "macro", "if"):
            return (fid(ctx, u), out, [])
        if (id(ctx), u, out) in seen:
            return None
        seen.add((id(ctx), u, out))
        if sp["name"] == "inlet" and ctx.copies is not None and ctx.k > 0 and carried(ctx.g, u) is not None:
            prev, o = ctx.copies[ctx.k - 1], carried(ctx.g, u)          # doorgeven: de outlet van de vorige kopie
            return follow(prev, next((l for l in prev.g.links if l[1] == o and l[2] == 0), None), seen)
        if sp["name"] == "inlet" and ctx.parent is not None:
            k = ports_of(ctx.g, "inlet").index(u)
            return follow(ctx.parent, next((l for l in ctx.parent.g.links if l[1] == ctx.puid and l[2] == k), None), seen)
        if sp["kind"] in ("sub", "expr", "macro", "if"):
            child, outs = ctx.children[u], ports_of(ctx.children[u].g, "outlet")
            if out >= len(outs):
                return None
            return follow(child, next((l for l in child.g.links if l[1] == outs[out] and l[2] == 0), None), seen)
        if sp["kind"] == "loop":
            body, copies = ctx.g.nodes[u]["sub"], ctx.children[u]
            outs = ports_of(body, "outlet")
            if out >= len(outs):
                return None
            if not copies:                                    # 0 keer: een doorgegeven waarde komt er ongewijzigd uit
                nm = port_name(body, outs[out])
                ins = ports_of(body, "inlet")
                k = next((j for j, i in enumerate(ins) if nm and port_name(body, i) == nm), None)
                return follow(ctx, next((l for l in ctx.g.links if l[1] == u and l[2] == k), None) if k is not None else None, seen)
            last = copies[-1]
            return follow(last, next((l for l in last.g.links if l[1] == outs[out] and l[2] == 0), None), seen)
        return None

    def follow(ctx, link, seen):
        """resolve() langs draad `link` in ctx (None: geen draad, dan geen bron), met die draad erbij in het pad."""
        r = resolve(ctx, link[0], ctx.g.outlet_of(link), seen) if link else None
        return r and (r[0], r[1], r[2] + [(ctx, link)])

    def wire(ctx):
        for link in ctx.g.links:
            s, d, slot = link
            kind = TYPES[ctx.g.nodes[d]["type"]]["kind"]
            if kind in ("sub", "port", "loop", "expr", "macro", "if") and not (kind == "if" and slot == 0):
                continue                                      # (ingang 0 van een if gaat ook naar zijn poort)
            src = resolve(ctx, s, ctx.g.outlet_of(link), set())
            if src is None:
                continue
            fl = (src[0], fid(ctx, d), slot)
            flat.links.append(fl)
            if src[1]:
                flat.outlets[fl] = src[1]
            path = src[2] + [(ctx, link)]
            if any(l in c.g.fixed_delays for c, l in path):
                flat.fixed_delays.add(fl)
            if link in ctx.g.block_delays and src[0] == fid(ctx, s):
                flat.block_delays.add(fl)
            if prov is not None:
                prov[fl] = [(id(c.g), l) for c, l in path]
        for child in ctx.children.values():
            for c in (child if isinstance(child, list) else [child]):
                wire(c)

    top = Ctx(root, None, None, None, None, dict(SYSTEM_CONSTS))
    build(top)
    wire(top)
    for m, f in lamps.items():
        flat.nodes[m] = {"type": LOOKUP["meter"]["id"], "args": [], "pos": flat.nodes[f]["pos"]}
        if "cond" in flat.nodes[f]:
            flat.nodes[m]["cond"] = flat.nodes[f]["cond"]
        flat.links.append((f, m, 0))
        owner[m] = owner.get(f, f)
    if feedback:
        add_feedback(flat, owner, feedback)
    return flat, owner


# ---- terugmelding naar het touchscreen (touch.py) ----------------------------------------------------------------------------
# Een bedieningsbox met "fb": N meldt zijn waarde als NRPN N (14 bit, 0..16383 over zijn bereik) op TOUCH_CH, met gewone nodes die
# flatten erbij zet; de firmware hoeft er niets van te weten. Een matrix gebruikt N t/m N + cellen - 1: hij meldt de cel die het
# laatst gekozen is, en op verzoek een cel op nummer.
TOUCH_CH = 16
TOUCH_SYNC = 118                       # CC: 127 en daarna 0 = stuur alles opnieuw (de nrpnout's gaan even naar 7 bit en terug)
TOUCH_SCAN = 119                       # CC: het nummer van de cel die elke matrix nu meldt
FB_FID = 90000                         # nummers van deze nodes: na die van de box (cellen en meters zitten op 1, 2, ...)
FB_LEVEL_HZ = 25.0                     # zo vaak per seconde meldt een statusbalk zich, hoogstens ...
FB_LEVELS_HZ = 150.0                   # ... en alle statusbalken samen (MIDI haalt zo'n 260 NRPN's per seconde)


def fb_range(node, spec):
    """(laag, hoog): de waarden die als NRPN 0 en 16383 over de lijn gaan. Een getal zonder bovengrens gaat ruw (0..16383, zoals MIDI-learn)."""
    states = states_of(node, spec)
    if spec["states"]:
        return (min(states), max(states)) if states else (0.0, 1.0)
    if spec.get("grid"):
        node, spec = {"args": grid_nums(node)[2:4]}, LOOKUP[spec["grid"]]
    lims = widget_limits(node, spec)
    return (0.0, 16383.0) if lims is None or lims[1] == float("inf") else (float(lims[0]), float(lims[1]))


def add_feedback(flat, owner, items):
    """Zet voor elke (nummer, box, statusbalk) de terugmelding in de platte graph."""
    host = min(f for f, _, _ in items)                     # de gedeelde nodes hangen aan de eerste box

    def add(f, k, name, args, links=()):
        m = (f + 1) * FLAT_BASE + FB_FID + k
        flat.nodes[m] = {"type": LOOKUP[name]["id"], "args": args, "pos": flat.nodes[f]["pos"]}
        owner[m] = owner.get(f, f)
        for slot, src, out in links:
            flat.links.append((src, m, slot))
            if out:
                flat.outlets[(src, m, slot)] = out
        return m

    def send(f, k, src, out, lims, num):
        """Waarde (uitgang van src) -> 0..1 -> NRPN; num is een getal of (node, uitgang)."""
        if lims[0] == lims[1]:
            return
        if lims[0] == 0.0 and lims[1] != 1.0:              # (korter dan map: het programma is hoogstens 4 kB)
            src, out = add(f, k, "*", [1.0 / lims[1]], [(0, src, out)]), 0
        elif lims != (0.0, 1.0):
            src, out = add(f, k, "map", [lims[0], lims[1], 0.0, 1.0], [(0, src, out)]), 0
        wired = isinstance(num, tuple)
        add(f, k + 1, "midi.nrpnout", [float(TOUCH_CH), None if wired else float(num), None],
            [(0, src, out), (3, bits, 0)] + ([(2, *num)] if wired else []))

    cc = add(host, 20, "midi.cc", [float(TOUCH_CH), float(TOUCH_SYNC)])
    bits = add(host, 21, "map", [0.0, 1.0, 14.0, 7.0], [(0, cc, 0)])
    levels = sum(1 for _, _, level in items if level)
    if levels:                                             # statusbalken: het signaal een paar keer per seconde overnemen
        ph = add(host, 22, "phasor", [min(FB_LEVEL_HZ, FB_LEVELS_HZ / levels)])
        tick = add(host, 23, "<", [0.03], [(0, ph, 0)])
        flat.nodes[ph]["rate"] = flat.nodes[tick]["rate"] = "block"
    if any(TYPES[n["type"]].get("grid") for _, n, _ in items):
        cc2 = add(host, 24, "midi.cc", [float(TOUCH_CH), float(TOUCH_SCAN)])
        scan = add(host, 25, "*", [127.0], [(0, cc2, 0)])
    for f, n, level in items:
        spec, num = TYPES[n["type"]], n["fb"]
        lims = fb_range(n, spec)
        if level:
            hold = add(f, 0, "sah", [], [(0, tick, 0), (1, f, 0)])
            flat.nodes[hold]["rate"] = "block"
            send(f, 1, hold, 0, lims, num)
        elif not spec.get("grid"):
            send(f, 1, f, 0, lims, num)
        elif spec["grid"] != "trigger":
            if grid_words(n)[0] is None:                   # read vindt een matrix op naam
                flat.nodes[f]["args"] = [f"touch {f}"] + flat.nodes[f]["args"]
            name, last = grid_words(flat.nodes[f])[0], float(math.prod(grid_shape(n)) - 1)
            at = add(f, 0, "+", [float(num)], [(0, f, GRID_INDEX_OUT)])
            send(f, 1, f, GRID_VALUE_OUT, lims, (at, 0))
            cell = add(f, 3, "min", [last], [(0, scan, 0)])
            value = add(f, 4, "read", [name], [(0, cell, 0)])
            at = add(f, 5, "+", [float(num)], [(0, cell, 0)])
            send(f, 6, value, 0, lims, (at, 0))


# ---- subpatches met dezelfde naam delen hun inhoud ---------------------------------------------------------------------------
INSTANCE_KEYS = ("val", "learn", "cells", "fb")            # per subpatch-box eigen: stand en MIDI-learn van bedieningsboxen erin


def sub_name(node):
    """De naam van een patcher-box (het eerste tekstargument), of None."""
    return next((a for a in node["args"] if isinstance(a, str)), None)


def rename_name(g, old, new, keep=frozenset()):
    """Hernoemt een parameternaam overal waar hij in graph g gebruikt wordt: in uitdrukkingen ({"expr": ...}), waarden van
    parameterboxen en subpatch-boxen, de tekst van expressieboxen, en dieper in subpatches, loops en expressieboxen. Waar de
    naam iets anders betekent stopt het: een subpatch-box die zelf een waarde voor `old` geeft, een loop met `old` als
    variabele, of een graph met een eigen parameterbox `old`. In subpatches met een naam uit `keep` (een andere box van
    dezelfde subpatch geeft zelf een waarde voor `old`, dus de gedeelde inhoud moet blijven) krijgt de box `old=new`.
    Geeft het aantal gewijzigde plekken."""
    pat = re.compile(rf"(?<![\w.]){re.escape(old)}(?![\w(])")
    count = 0

    def ex(a):
        nonlocal count
        if is_expr(a) and pat.search(a["expr"]):
            count += 1
            return {"expr": pat.sub(new, a["expr"])}
        return a

    for n in g.nodes.values():
        kind = TYPES[n["type"]]["kind"]
        if kind == "param":
            n["args"] = n["args"][:1] + [ex(a) for a in n["args"][1:]]
        elif kind == "expr" and n["args"] and isinstance(n["args"][0], str):
            t = pat.sub(new, n["args"][0])
            if t != n["args"][0]:
                count += 1
                n["args"] = [t] + n["args"][1:]
        else:
            n["args"] = [ex(a) for a in n["args"]]
        if n.get("params"):
            n["params"] = {k: ex(v) for k, v in n["params"].items()}
        sub = n.get("sub")
        if kind == "sub" and sub_name(n) in keep and old not in (n.get("params") or {}):
            n["params"] = {**(n.get("params") or {}), old: {"expr": new}}
            count += 1
            continue
        if sub is None or old in (n.get("params") or {}) or kind == "loop" and n["args"][:1] == [old] \
                or any(TYPES[m["type"]]["kind"] == "param" and m["args"][:1] == [old] for m in sub.nodes.values()):
            continue
        count += rename_name(sub, old, new, keep)
    return count


def walk_patchers(g, path=()):
    """Alle patcher-boxes, ook geneste, diepte eerst: [(pad (uids), graph waar hij in staat, node)]."""
    out = []
    for u in sorted(g.nodes):
        n = g.nodes[u]
        if TYPES[n["type"]]["kind"] == "sub":
            out.append((path + (u,), g, n))
            out += walk_patchers(n["sub"], path + (u,))
        elif TYPES[n["type"]]["kind"] in ("loop", "if"):   # een loop- of if-box deelt niets, maar subpatches erin wel
            out += walk_patchers(n["sub"], path + (u,))
    return out


def def_key(sub) -> str:
    """De inhoud van een subpatch zonder wat per box eigen is (standen, MIDI-learn): gelijk = dezelfde definitie."""
    def strip(d):
        return dict(d, nodes=[{k: (strip(v) if k == "sub" else v) for k, v in n.items() if k not in INSTANCE_KEYS}
                              for n in d["nodes"]])
    return json.dumps(strip(sub.to_dict()), sort_keys=True)


def copy_def(src_sub, node):
    """Geeft patcher-box `node` de inhoud van `src_sub`; standen en MIDI-learn van boxes die er al in zaten blijven."""
    new = Graph.from_dict(src_sub.to_dict())

    def keep(old, new):
        for u, m in new.nodes.items():
            o = old.nodes.get(u)
            if o is None or o["type"] != m["type"]:
                for k in INSTANCE_KEYS:
                    m.pop(k, None)
                if m.get("sub") is not None:
                    keep(Graph(), m["sub"])
                continue
            for k in INSTANCE_KEYS:
                if o.get(k) is not None:
                    m[k] = o[k] if k != "cells" else [dict(c) for c in renumber_cells(o[k], o, m)]
                else:
                    m.pop(k, None)
            if m.get("sub") is not None and o.get("sub") is not None:
                keep(o["sub"], m["sub"])
    keep(node["sub"], new)
    node["sub"] = new


def share_subpatches(root, edited=(), renamed=()) -> list:
    """Houdt subpatches met dezelfde naam gelijk. edited: paden (uids) van subpatches waarin net iets veranderd is (van
    binnen naar buiten): hun inhoud gaat naar alle andere met die naam. renamed: paden van subpatches die net een andere
    naam kregen: bestaat die naam al, dan nemen ze die inhoud over. Daarna krijgen subpatches met dezelfde naam maar een
    andere inhoud (geplakt, oude patch) een eigen naam (naam_2). Geeft meldingen."""
    msgs = []

    def at(path):
        g = root
        for u in path[:-1]:
            g = g.nodes[u]["sub"]
        return g.nodes.get(path[-1])

    for path in edited:
        n = at(path)
        name = n and sub_name(n)
        if not name:
            continue
        for p, _g, m in walk_patchers(root):
            if m is not n and sub_name(m) == name and p[:len(path)] != path:     # niet in zichzelf
                if def_key(m["sub"]) != def_key(n["sub"]):
                    copy_def(n["sub"], m)
    renamed_nodes = [at(p) for p in renamed]
    for n in renamed_nodes:
        name = n and sub_name(n)
        src = next((m for _p, _g, m in walk_patchers(root) if m is not n and m not in renamed_nodes and sub_name(m) == name), None)
        if src is not None and def_key(src["sub"]) != def_key(n["sub"]):
            copy_def(src["sub"], n)
            msgs.append(f"'{name}' bestond al: dit subpatch heeft nu die inhoud (Ctrl+Z zet het terug)")
    first, used = {}, {sub_name(m) for _p, _g, m in walk_patchers(root)}
    for _p, _g, m in walk_patchers(root):
        name = sub_name(m)
        if not name:
            continue
        if name not in first:
            first[name] = def_key(m["sub"])
            continue
        if def_key(m["sub"]) != first[name]:
            k = 2
            while f"{name}_{k}" in used:
                k += 1
            new = f"{name}_{k}"
            used.add(new)
            m["args"] = [new if a == name else a for a in m["args"]]
            first[new] = def_key(m["sub"])
            msgs.append(f"twee subpatches heetten '{name}' met een andere inhoud: de tweede heet nu '{new}'")
    return msgs


# ---------------------------------------------------------------------------------------------
@dataclass
class Compiled:
    program: bytes
    order: list              # uid's in uitvoervolgorde
    out_cell: dict           # uid -> uitgangscel
    watch_n: int             # aantal uitgangscellen dat de MCU rapporteert
    delays: set              # automatisch vertraagde links
    writes: list             # [(adres, raw)] te schrijven voor de nieuwe programmawissel
    fresh: set               # cellen die voor het eerst in gebruik zijn
    offsets: dict = field(default_factory=dict)   # byte-offset van een instructie -> uid (voor foutmeldingen)
    views: dict = field(default_factory=dict)     # uid van een getalbox -> cel die hij toont
    chan: dict = field(default_factory=dict)      # uid -> cellen van alle kanalen van de box (een cel voor gewone boxes)
    ctrl_len: int = 0                             # bytes aan het begin van het programma die een keer per blok draaien
    ctrl: set = field(default_factory=set)        # de boxen in dat blokdeel (block-rate)
    owner: dict = field(default_factory=dict)     # box in een subpatch -> patcher-box op het hoogste niveau
    delay_wires: dict = field(default_factory=dict)   # id(graph) -> draden in die (sub)graph die bij een vertraagde draad horen
    mcu_sets: set = field(default_factory=set)    # bediening waarvan de MCU de stand zelf kan zetten (MIDI-learn, een draad): die stand gaat terug naar de editor
    wire: object = field(default=None, repr=False, compare=False)     # (id(graph), draad) -> de cellen met wat er door die draad gaat, een per kanaal (zie Device.compile)
    boxes_used: int = 0                           # bezette uitgangscellen (boxes) na dit programma
    cells_used: int = 0                           # bezette cellen in totaal

    def uid_of_cell(self) -> dict:
        return {c: u for u, c in self.out_cell.items()}
