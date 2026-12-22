"""Code editor: van een Graph naar tekst (graph_to_text), met de @(x, y)-plekken, en welke regel bij welke box hoort."""
import heapq
import re

from compiler import (ADC_MULTI, DAC_MULTI, multi_channels, BANK, FLAT_BASE, Graph, GraphError, LOOP_MUL, SYSEX_TEXT, TYPES, arg_slots, delay_late, flatten, mc_role,
    n_inputs_of, n_outlets_of, port_name, ports_of, sub_name)
from textparse import (Assign, BINARY, Bare, Call, Comment, FUNCS, For, IDENT, KEYWORDS, Member, Name, Num, Op, PLACE_W,
    PREFIXES, Multi, Param, Return, SINKS, Sink, Str, SubDef, TextError, UNARY_OF, anchor_key, arg_ast, children, out_names, parse,
    print_program, text_name)


# ---- graph -> tekst ----------------------------------------------------------------------------------------------------------
def _ident(s):
    s = re.sub(r"[^A-Za-z0-9_]", "", s or "")
    return s if s and not s[0].isdigit() else "x" + s


ORDERED = ("op", "mc", "delay", "sub", "loop")                 # boxes met een plek in de volgorde (een subpatch als geheel)


def _levels(root):
    """Volgorde en vertraagde draden per graph: het hoofdpatch en de eerste subpatch-box van elke naam. De platte graph
    (zoals de MCU hem krijgt) bepaalt welke draden een sample vertraagd zijn; een subpatch staat op een plek in de volgorde.
    Geeft ({id(graph): (volgorde, vertraagde draden)}, [(naam of None, inhoud, eerste box)])."""
    prov = {}
    flat, _owner = flatten(root, prov)
    an = flat.analyze()
    fpos = {u: k for k, u in enumerate(an.order)}
    delayed = {}
    for fl, path in prov.items():
        if fl in an.broken:
            for gid, l in path:
                delayed.setdefault(gid, set()).add(l)
    info, defs, seen = {}, [], set()

    def first_pos(G, base):
        out = []
        for u, n in G.nodes.items():
            f = u if base is None else (base + 1) * FLAT_BASE + u
            if n.get("sub") is not None:                       # een loop: de eerste kopie
                out += first_pos(n["sub"], f * LOOP_MUL if TYPES[n["type"]]["kind"] == "loop" else f)
            elif f in fpos:
                out.append(fpos[f])
        return out

    def visit(G, base):
        fid = (lambda u: u) if base is None else (lambda u: (base + 1) * FLAT_BASE + u)
        kind = {u: TYPES[n["type"]]["kind"] for u, n in G.nodes.items()}
        key = {}
        for u, n in G.nodes.items():
            if kind[u] == "sub":
                key[u] = min(first_pos(n["sub"], fid(u)), default=10 ** 12)
            elif kind[u] == "loop":
                key[u] = min(first_pos(n["sub"], fid(u) * LOOP_MUL), default=10 ** 12)
            elif kind[u] in ORDERED:
                key[u] = fpos.get(fid(u), 10 ** 12)
        bad = delayed.get(id(G), set())
        succ, indeg = {u: [] for u in key}, {u: 0 for u in key}
        for l in G.links:
            s, d = l[0], l[1]
            if s in key and d in key and s != d and l not in bad and l not in G.block_delays and not delay_late(G, l) \
                    and kind[s] != "delay" and kind[d] != "delay":
                succ[s].append(d)
                indeg[d] += 1
        heap = [(key[u], u) for u in key if indeg[u] == 0]
        heapq.heapify(heap)
        order, left = [], set(key)
        while left:
            if not heap:                                    # een lus zonder vertraging door een subpatch: kan niet als tekst
                u = min(left, key=lambda u: (key[u], u))
                indeg[u] = 0
                heap = [(key[u], u)]
            _k, u = heapq.heappop(heap)
            if u not in left:
                continue
            left.discard(u)
            order.append(u)
            for d in succ[u]:
                indeg[d] -= 1
                if indeg[d] == 0 and d in left:
                    heapq.heappush(heap, (key[d], d))
        pos = {u: k for k, u in enumerate(order)}
        broken = set(bad) | {l for l in G.links if l[0] in pos and l[1] in pos and pos[l[0]] >= pos[l[1]]
                             and kind[l[0]] != "delay" and kind[l[1]] != "delay" and not delay_late(G, l)
                             and l not in G.block_delays}
        info[id(G)] = (order, broken)
        for u in sorted(G.nodes):
            n = G.nodes[u]
            if n.get("sub") is None:
                continue
            if kind[u] == "loop":                              # de inhoud van een loop: zoals de eerste kopie
                visit(n["sub"], fid(u) * LOOP_MUL)
                continue
            nm = sub_name(n)
            ident = nm if nm else ("anon", id(n["sub"]))
            if ident in seen:
                continue
            seen.add(ident)
            defs.append((nm, n["sub"], n))
            visit(n["sub"], fid(u))
    visit(root, None)
    return info, defs


class _Gen:
    def __init__(self, g, level, defname, info=None, taken=None):
        self.g = g
        self.info = info or {}
        self.order, self.broken = level
        self.defname = defname                           # id(inhoud van een subpatch-box) -> naam van de sub
        self.pos = {u: k for k, u in enumerate(self.order)}
        self.out = {}
        self.inp = {}
        for l in g.links:
            self.out.setdefault(l[0], []).append(l)
            self.inp[(l[1], l[2])] = l
        self.inline = {u for u in g.nodes if self._can_inline(u)}
        self.names = {}                                  # uid -> naam, of [naam per uitgang]
        self.taken = set() if taken is None else taken   # een loop deelt de namen met het blok eromheen

    def spec(self, u):
        return TYPES[self.g.nodes[u]["type"]]

    def _can_inline(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        if sp.get("widget") or sp.get("viewer") or n.get("name") or sp["kind"] in ("port", "loop", "param"):
            return False
        links = self.out.get(u, [])
        if len(links) != 1:
            return False
        link = links[0]
        grp = n.get("_expr")                             # een losse box is een eigen regel: alleen nodes uit dezelfde
        if grp is None or self.g.nodes[link[1]].get("_expr") != grp:   # expressiebox komen samen op een regel
            return False
        if link in self.g.block_delays or link in self.broken:
            return False
        d, slot = link[1], link[2]
        dsp = self.spec(d)
        if dsp["kind"] == "loop":                        # wat een loop leest heeft een naam
            return False
        if sp["kind"] == "const":
            if dsp["kind"] in ("sub", "port"):
                return True
            return not (mc_role(dsp) is None and dsp["inputs"][slot]["arg"]) and not dsp.get("hidden_inputs")
        if sp["kind"] in ("op", "mc", "sub"):
            no_late_in = not any(l in self.broken for l in self.g.links if l[1] == u)
            if dsp["kind"] == "port":                    # in return: de box komt aan het eind van de sub
                return no_late_in
            return dsp["kind"] in ("op", "mc", "sub") and d in self.pos and self.pos[u] < self.pos[d] and no_late_in
        return True                                      # z, mc.combine, mc.split: de plek maakt niet uit

    def fresh(self, stem, numbered=True):
        """Een vrije naam. Zelf bedachte namen krijgen altijd een nummer (knob1), zodat ze niet op een functie lijken."""
        stem = _ident(stem) or "x"
        if numbered or stem in KEYWORDS or stem in PREFIXES or stem in self.taken or stem.lower() in FUNCS:
            k = 1
            while f"{stem}{k}" in self.taken:
                k += 1
            stem = f"{stem}{k}"
        self.taken.add(stem)
        return stem

    def free(self, n):
        return n and IDENT.fullmatch(n) and n not in self.taken and n not in KEYWORDS and n not in PREFIXES

    def stem(self, u):
        sp = self.spec(u)
        if sp["kind"] == "const":
            return "c"
        if sp["kind"] == "sub":
            return self.defname[id(self.g.nodes[u]["sub"])]
        if sp["kind"] == "loop":
            return "uit"
        return text_name(sp).split(".")[-1]

    def name_of(self, u):
        if u in self.names:
            return self.names[u]
        sp, n = self.spec(u), self.g.nodes[u]
        if sp["kind"] == "loop":                         # de namen van de outlets (die de loop een waarde geeft)
            body = n["sub"]
            ins = {port_name(body, i): k for k, i in enumerate(ports_of(body, "inlet"))}
            names = []
            for o in ports_of(body, "outlet"):
                pn = port_name(body, o)
                link = self.inp.get((u, ins[pn])) if pn in ins else None
                src = link[0] if link else None
                if src is not None and all(l[1] == u for l in self.out.get(src, [])) and \
                        n_outlets_of(self.g.nodes[src], self.spec(src)) == 1 and src not in self.names \
                        and not self.g.nodes[src].get("name") and self.free(pn):
                    self.names[src] = pn                # doorgeven: wat erin gaat heet zoals de poort (mix = 0)
                    names.append(self._take(pn))
                elif src is not None and all(l[1] == u for l in self.out.get(src, [])) and \
                        isinstance(self.name_of(src), str):
                    names.append(self.name_of(src))     # doorgeven: zelfde naam als wat erin gaat (mix = mix + ...)
                elif self.free(pn):
                    names.append(self._take(pn))
                else:
                    names.append(self.fresh(pn or "uit"))
            self.names[u] = names if len(names) != 1 else names[0]
            return self.names[u]
        k = n_outlets_of(n, sp)
        stored = n.get("name") if isinstance(n.get("name"), str) else None
        if k > 1:
            used = sorted({self.g.outlet_of(l) for l in self.out.get(u, [])})
            parts = stored.split(",") if stored else []
            outn = out_names(n)
            names = []
            for j in range(max(used, default=-1) + 1):
                want = parts[j] if j < len(parts) and parts[j] else None
                if j in used or want:
                    if self.free(want):
                        names.append(self._take(want))
                    elif want:
                        names.append(self.fresh(want))
                    else:
                        on = outn[j] if j < len(outn) else None
                        names.append(self.fresh(on, numbered=False) if on else self.fresh(f"{self.stem(u)}_{j}"))
                else:
                    names.append(None)
            if not any(names):                           # geen uitgang in gebruik: een naam voor de hele box
                first = parts[0] if parts else ""
                names = [self._take(first) if self.free(first) else self.fresh(first or self.stem(u))]
            self.names[u] = names
        else:
            want = stored.split(",")[-1] if stored else None
            self.names[u] = self._take(want) if self.free(want) else self.fresh(want or self.stem(u))
        return self.names[u]

    def _take(self, n):
        self.taken.add(n)
        return n

    # -- expressies
    def ref(self, link):
        src, outlet = link[0], self.g.outlet_of(link)
        if src in self.inline:
            e = self.expr(src)
            if n_outlets_of(self.g.nodes[src], self.spec(src)) > 1:
                outs = out_names(self.g.nodes[src])
                e = Member(e, outs[outlet] if outlet < len(outs) and outs[outlet] else outlet)
        else:
            nm = self.name_of(src)
            if isinstance(nm, list):
                e = Name(nm[outlet]) if outlet < len(nm) and nm[outlet] else Member(Name(nm[0]), outlet)
            else:
                e = Name(nm)
        if link in self.g.block_delays:
            e = Call("blk", [e])
        return e

    def input_exprs(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        role = mc_role(sp)
        k = n_inputs_of(n, sp) if not sp.get("hidden_inputs") else len(sp["inputs"])
        if sp["kind"] == "sub":
            return [], [self.ref(self.inp[(u, i)]) if (u, i) in self.inp else None for i in range(k)], []
        if sp is SYSEX_TEXT:                                # tekst, bytes en ingangen in de volgorde van de box
            parts, i = [], 0
            for a in n["args"]:
                if a is None:
                    parts.append(self.ref(self.inp[(u, i)]) if (u, i) in self.inp else None)
                    i += 1
                else:
                    parts.append(Str(a) if isinstance(a, str) else arg_ast(a))
            return [], parts, []
        strs = [a for a in n["args"] if isinstance(a, str)]
        nums = [a for a in n["args"] if not isinstance(a, str)]       # getallen, of uitdrukkingen in loopvariabelen
        out = []
        if role is None:
            slots = arg_slots(sp)
            argv = {slots[j]: nums[j] for j in range(min(len(slots), len(nums))) if nums[j] is not None}
            tail = nums[len(slots):]
        else:
            argv, tail = {}, ([] if role == "combine" else nums)
        for i in range(k):
            link = self.inp.get((u, i))
            if link is not None:
                out.append(self.ref(link))
            elif i in argv:
                out.append(arg_ast(argv[i]))
            else:
                out.append(None)
        if sp is BANK:                                      # bank("seq", 8, a, b): de grootte staat voor de ingangen
            return [Str(s) for s in strs] + [arg_ast(float(k))], out, []
        return [Str(s) for s in strs], out, [arg_ast(v) for v in tail]

    def expr(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        if sp["kind"] == "const":
            e = arg_ast(n["args"][0] if n["args"] else sp["args"][0]["default"])
            e.uid = u
            return e
        if sp is ADC_MULTI or sp is DAC_MULTI:          # adc(0, 2) en dac(0, 2): de kanalen; dac-waarden staan in de regel
            c = Call("adc" if sp is ADC_MULTI else "dac", [arg_ast(float(ch)) for ch in multi_channels(n)])
            c.uid = u
            return c
        strs, ins, tail = self.input_exprs(u)
        name = sp["name"]
        op = None
        if sp["kind"] != "sub" and not strs and not tail and all(x is not None for x in ins) \
                and not all(isinstance(x, Num) for x in ins):
            if name in BINARY and len(ins) == 2:
                op = Op(name, ins)
            elif name == "?" and len(ins) == 3:
                op = Op("?:", ins)
            elif name in UNARY_OF and len(ins) == 1:
                op = Op("u" + UNARY_OF[name], ins)
        if op is not None:
            op.uid = u
            return op
        args = strs + ins + tail
        while args and args[-1] is None and sp is not SYSEX_TEXT:
            args.pop()
        c = Call(self.stem(u) if sp["kind"] == "sub" else text_name(sp), args,
                 {k: arg_ast(v) for k, v in (n.get("params") or {}).items()} if sp["kind"] == "sub" else None)
        c.uid = u
        return c

    # -- regels
    def statements(self):
        g = self.g
        named = [u for u in g.nodes if u not in self.inline and self.spec(u)["kind"] not in ("port", "comment")]
        for u in sorted(named, key=lambda u: (u not in self.pos, self.pos.get(u, 0), u)):   # parameters: hun eigen naam
            if self.spec(u)["kind"] == "param":
                self.names[u] = self._take(g.nodes[u]["args"][0])
        for u in sorted(named, key=lambda u: (u not in self.pos, self.pos.get(u, 0), u)):   # gekozen namen eerst vastleggen
            if g.nodes[u].get("name"):
                self.name_of(u)
        for u in sorted(named, key=lambda u: (u not in self.pos, self.pos.get(u, 0), u)):    # loops: namen van wat erin gaat
            if self.spec(u)["kind"] == "loop":
                self.name_of(u)
        params = sorted(u for u in named if self.spec(u)["kind"] == "param")          # in de volgorde waarin ze gemaakt zijn
        consts = sorted(u for u in named if self.spec(u)["kind"] == "const")
        ops = [u for u in self.order if u in set(named) and u not in set(params)]
        rest = sorted(u for u in named if u not in set(consts) and u not in set(ops) and u not in set(params))   # mc.combine/split
        seq = params + consts + ops
        for u in rest:                                      # na de laatste regel waar een bron in staat
            srcs = self._sources(u)
            at = max((seq.index(s) for s in srcs if s in seq), default=len(consts) - 1)
            seq.insert(at + 1, u)
        out = []
        for u in seq:
            st = self.statement(u)
            out += st if isinstance(st, list) else [st]
        return out

    def add_comments(self, stmts):
        """Zet de commentaarboxen als // regel boven de regel van de box die er het dichtst onder staat."""
        g = self.g
        cs = sorted((u for u in g.nodes if self.spec(u)["kind"] == "comment"), key=lambda u: (g.nodes[u]["pos"][1], g.nodes[u]["pos"][0], u))
        if not cs:
            return stmts
        owner = {}

        def walk(e, i):
            if e is None:
                return
            if getattr(e, "uid", None) is not None:
                owner.setdefault(e.uid, i)
            for _k, c in children(e):
                walk(c, i)
        for i, st in enumerate(stmts):
            if getattr(st, "uid", None) is not None:
                owner.setdefault(st.uid, i)
            for e in ([st.expr] if isinstance(st, Assign) else [st.call, st.expr] if isinstance(st, Sink)
                      else list(st.exprs) if isinstance(st, Return) else [st.call] if isinstance(st, Bare) else []):
                walk(e, i)
        at = {}
        for c in cs:
            cx, cy = g.nodes[c]["pos"]
            best = min(((g.nodes[u]["pos"][1] - cy) + 3 * abs(g.nodes[u]["pos"][0] - cx), owner[u])
                       for u in owner if u in g.nodes and g.nodes[u]["pos"][1] >= cy) if any(
                u in g.nodes and g.nodes[u]["pos"][1] >= cy for u in owner) else (0, len(stmts))
            args = g.nodes[c]["args"]
            st = Comment(args[0] if args and isinstance(args[0], str) else "")
            st.uid = c
            at.setdefault(best[1], []).append(st)
        out = []
        for i in range(len(stmts) + 1):
            out += at.get(i, [])
            if i < len(stmts):
                out.append(stmts[i])
        return out

    def _sources(self, u, seen=None):
        seen = seen or set()
        res = set()
        for l in self.g.links:
            if l[1] == u and l[0] not in seen:
                seen.add(l[0])
                res |= self._sources(l[0], seen) if l[0] in self.inline else {l[0]}
        return res

    def loop_statement(self, u):
        """Een loop-box: [namen die erin gaan (als nodig)] + for i in a..b { ... }."""
        n = self.g.nodes[u]
        body = n["sub"]
        var = n["args"][0] if n["args"] and isinstance(n["args"][0], str) else "i"
        lo, hi = (arg_ast(a) for a in (list(n["args"][1:3]) + [0.0, 0.0])[:2])
        outs = ports_of(body, "outlet")
        onames = self.name_of(u)
        onames = onames if isinstance(onames, list) else [onames]
        inner = _Gen(body, self.info[id(body)], self.defname, self.info, self.taken)
        pre, ports = [], {}
        for k, i in enumerate(ports_of(body, "inlet")):
            pn = port_name(body, i)
            link = self.inp.get((u, k))
            if link is None:
                raise TextError("een loop-box met een losse inlet kan niet als tekst")
            if link in self.g.block_delays:
                raise TextError("een draad met blokvertraging naar een loop-box kan niet als tekst")
            e = self.ref(link)
            j = next((j for j, o in enumerate(outs) if pn and port_name(body, o) == pn), None)
            if j is not None:                                 # doorgeven: binnen heet hij zoals de outlet buiten
                nm = onames[j]
                if not (isinstance(e, Name) and e.name == nm):
                    pre.append(Assign([nm], e))
            elif isinstance(e, Name) and (not pn or pn == e.name or not self.free(pn)):
                nm = e.name
            else:
                nm = self._take(pn) if self.free(pn) else self.fresh(pn or "x")
                pre.append(Assign([nm], e))
            inner.names[i] = nm
            ports[("in", nm)] = i
        tail = []
        for j, o in enumerate(outs):
            nm = onames[j]
            ports[("out", nm)] = o
            link = inner.inp.get((o, 0))
            if link is None:
                continue
            src = link[0]
            carried = next((i for i in ports_of(body, "inlet") if port_name(body, o) and port_name(body, i) == port_name(body, o)), None)
            if carried is not None and src in inner.pos and src not in inner.names and inner.spec(src)["kind"] != "port"                     and n_outlets_of(body.nodes[src], inner.spec(src)) == 1                     and all(l[1] == src or (l[1] in inner.pos and inner.pos[l[1]] < inner.pos[src]) for l in inner.out.get(carried, [])):
                inner.names[src] = nm                          # mix = mix + ...: wat de oude waarde leest staat ervoor
                inner.inline.discard(src)
            elif carried is None and src not in inner.inline and src not in inner.names and inner.spec(src)["kind"] != "port" \
                    and n_outlets_of(body.nodes[src], inner.spec(src)) == 1:
                inner.names[src] = nm                          # de box zelf krijgt de naam van de outlet
            else:
                tail.append((o, nm))
        stmts = inner.statements()
        for o, nm in tail:
            e = inner.ref(inner.inp[(o, 0)])
            if not (isinstance(e, Name) and e.name == nm):
                stmts.append(Assign([nm], e))
        st = For(var, lo, hi, inner.add_comments(stmts))
        st.rate = self.g.nodes[u].get("rate")
        st.uid, st.ports = u, ports
        return pre + [st]

    def statement(self, u):
        n, sp = self.g.nodes[u], self.spec(u)
        if sp["kind"] == "loop":
            return self.loop_statement(u)
        if sp["kind"] == "param":
            st = Param(n["args"][0], arg_ast(n["args"][1] if len(n["args"]) > 1 else 0.0))
            st.uid = u
            return st
        used = bool(self.out.get(u)) or sp.get("widget") or sp.get("viewer") or n.get("name") or sp["kind"] == "const"
        if sp is DAC_MULTI:                              # dac(0, 2) = a, b: een waarde per kanaal
            _s, ins, _t = self.input_exprs(u)
            vals = [x if x is not None else arg_ast(0.0) for x in ins]
            st = Sink(self.expr(u), Multi(vals))
            st.uid = u
            st.rate = n.get("rate")
            return st
        e = self.expr(u)
        if not used and sp["name"] in SINKS and isinstance(e, Call) and e.args and e.args[0] is not None \
                and not isinstance(e.args[0], (Str, Num)) and not sp["strs"]:
            first = e.args[0]                                # dac(3) = x
            c = Call(e.fn, e.args[1:])
            while c.args and c.args[-1] is None:
                c.args.pop()
            c.uid = u
            st = Sink(c, first)
        elif not used and isinstance(e, Call) and (sp["name"] in SINKS or sp["strs"] or sp["kind"] == "sub" or sp is SYSEX_TEXT):
            st = Bare(e)                                     # write("buf", i, x), buffer("buf", 100), verb(x)
        else:
            nm = self.name_of(u)
            st = Assign(nm if isinstance(nm, list) else [nm], e)
        st.uid = u
        st.rate = n.get("rate")                          # met de hand geforceerd: @block / @sample achter de regel
        return st


def inline_exprs(g):
    """Een kopie van g waarin elke expressiebox (ook in subpatches en loops) vervangen is door zijn nodes, met de draden
    van en naar de box op de pinnen en uitgangen erin. Zo schrijft de code editor een expressiebox als gewone expressie.
    Elke node die uit een expressiebox komt krijgt "_expr": de uid van die box (alleen zulke nodes worden samen een regel)."""
    if not any(n.get("sub") is not None for n in g.nodes.values()):
        return g
    g = Graph.from_dict(g.to_dict())
    _inline_exprs(g)
    return g


def _inline_exprs(g):
    for n in g.nodes.values():
        if n.get("sub") is not None and TYPES[n["type"]]["kind"] != "expr":
            _inline_exprs(n["sub"])
    for u, n in list(g.nodes.items()):
        if TYPES[n["type"]]["kind"] != "expr":
            continue
        sub = n["sub"]
        ins, outs = ports_of(sub, "inlet"), ports_of(sub, "outlet")
        out_link = {j: next((l for l in sub.links if l[1] == o and l[2] == 0), None) for j, o in enumerate(outs)}
        first = out_link.get(0)
        outer = first[0] if first is not None and first[0] not in ins else None   # de buitenste node houdt de uid van de box
        into = {l[2]: (l[0], g.outlet_of(l), l in g.fixed_delays) for l in g.links if l[1] == u}
        out_of = [(l[1], l[2], g.outlet_of(l), l in g.fixed_delays) for l in g.links if l[0] == u and l[1] != u]
        g.remove_node(u)
        new = {}
        for v, sn in sorted(sub.nodes.items()):
            if TYPES[sn["type"]]["kind"] == "port":
                continue
            if v == outer:
                new[v] = u
            else:
                new[v] = g._next_uid
                g._next_uid += 1
            g.nodes[new[v]] = {"type": sn["type"], "args": list(sn["args"]), "pos": tuple(n["pos"]), "_expr": u,
                               **({"rate": n["rate"]} if n.get("rate") else {})}   # de rate van de box: van de hele regel
        if outer is not None and n.get("name"):
            g.nodes[u]["name"] = n["name"]                   # de naam uit de code editor (x = ...)

        def inner(s_, o, seen):
            """(box, uitgang, vertraagd) in g voor bron s_ (uitgang o) in de expressie, of None (een open pin)."""
            if s_ in new:
                return new[s_], o, False
            return ext(ins.index(s_), seen) if s_ in ins else None

        def ext(k, seen):
            """Wat er van buiten op pin k komt; een draad van de box naar zichzelf (feedback) gaat via zijn uitgang."""
            if k not in into or k in seen:
                return None
            s_, o, fx = into[k]
            if s_ != u:
                return s_, o, fx
            r = out_src(o, seen | {k})
            return r and (r[0], r[1], r[2] or fx)

        def out_src(j, seen=frozenset()):
            l = out_link.get(j)
            return inner(l[0], sub.outlet_of(l), seen) if l else None
        for l in sub.links:
            s_, d, slot = l
            if d in new:
                src = inner(s_, sub.outlet_of(l), frozenset())
                if src is not None:
                    g.connect(src[0], new[d], slot, src[1])
                    if src[2]:
                        g.fixed_delays.add((src[0], new[d], slot))
        for d, slot, j, fixed in out_of:
            src = out_src(j)
            if src is not None:
                g.connect(src[0], d, slot, src[1])
                if fixed or src[2]:
                    g.fixed_delays.add((src[0], d, slot))


def graph_to_text(g, places=False):
    """(tekst, sleutel -> uid). Gooit TextError als de graph niet als tekst kan. places: achter elke regel met een box
    @(x, y), de plek van die box (zie anchor_key); de code editor toont dat."""
    g = inline_exprs(g)
    try:
        info, defs = _levels(g)
    except GraphError as e:
        raise TextError(str(e))
    defname, used, ports, stmts = {}, set(), {}, []
    for nm, sub, _n in defs:                             # namen van de subs (een subpatch zonder naam krijgt er een)
        ok = nm and IDENT.fullmatch(nm) and nm not in KEYWORDS and nm not in PREFIXES and nm.lower() not in FUNCS \
            and nm not in used
        if not ok:
            k = 1
            stem = _ident(nm) if nm else "sub"
            while f"{stem}{k}" in used or f"{stem}{k}".lower() in FUNCS:
                k += 1
            nm = f"{stem}{k}"
        used.add(nm)
        defname[id(sub)] = nm
        if nm != sub_name(_n) and sub_name(_n):
            ports[("subname", nm)] = sub_name(_n)       # de echte naam, voor de weg terug

    def name_subs(G):                                    # alle subpatch-boxes (ook de tweede, derde, ...) -> naam
        for n in G.nodes.values():
            if n.get("sub") is not None:
                if id(n["sub"]) not in defname:
                    nm = sub_name(n)
                    defname[id(n["sub"])] = next((v for (x, s, _m) in defs if x == nm for v in [defname[id(s)]]), nm)
                name_subs(n["sub"])
    name_subs(g)
    for nm, sub, _n in defs:
        name = defname[id(sub)]
        gen = _Gen(sub, info[id(sub)], defname, info)
        params = []
        for k, u in enumerate(ports_of(sub, "inlet")):
            p = sub.nodes[u].get("name")
            p = gen._take(p) if gen.free(p) and p.lower() not in FUNCS else gen.fresh("in")
            gen.names[u] = p
            params.append(p)
            ports[("sub", name, "in", k)] = u
        body = gen.statements()
        outs = ports_of(sub, "outlet")
        if outs:
            exprs = [gen.ref(gen.inp[(o, 0)]) if (o, 0) in gen.inp else None for o in outs]
            for k, o in enumerate(outs):
                ports[("sub", name, "out", k)] = o
            body.append(Return(exprs))
        stmts.append(SubDef(name, params, gen.add_comments(body)))
    gen = _Gen(g, info[id(g)], defname, info)
    stmts += gen.add_comments(gen.statements())
    text = print_program(stmts)
    # de sleutels zoals de parser ze geeft: lees de tekst terug en koppel de bomen stuk voor stuk
    back = parse(text)
    keys = dict(ports)

    def pair(a, b):
        if a is None or b is None:
            return
        if getattr(a, "uid", None) is not None and b.key is not None:
            keys[b.key] = a.uid
        for (_, x), (_, y) in zip(children(a), children(b)):
            pair(x, y)

    def pair_stmts(A, B):
        for a, b in zip(A, B):
            if isinstance(a, SubDef):
                pair_stmts(a.body, b.body)
            elif isinstance(a, (Comment, Param)):
                if getattr(a, "uid", None) is not None:
                    keys[b.key] = a.uid
            elif isinstance(a, For):
                keys[b.key] = a.uid
                for k, v in a.ports.items():
                    keys[b.key + k] = v
                pair_stmts(a.body, b.body)
            elif isinstance(a, Return):
                for x, y in zip(a.exprs, b.exprs):
                    pair(x, y)
            elif isinstance(a, Assign):
                pair(a.expr, b.expr)
            elif isinstance(a, Sink):
                pair(a.call, b.call)
                pair(a.expr, b.expr)
            else:
                pair(a.call, b.call)
    pair_stmts(stmts, back)
    if places:
        text = add_places(text, back, keys, g, {defname[id(sub)]: sub for _nm, sub, _n in defs})
    return text, keys


def add_places(text, stmts, keys, g, subs):
    """Zet @(x, y) vooraan de regels van `stmts` (geparst uit `text`), in een kolom van vaste breedte: de plek van de box
    van elke regel. Regels zonder box krijgen spaties, zodat de code recht onder elkaar blijft staan."""
    lines = text.split("\n")
    tags = {}

    def walk(sts, G):
        for st in sts:
            if isinstance(st, SubDef):
                if st.name in subs:
                    walk(st.body, subs[st.name])
                continue
            k = anchor_key(st)
            u = keys.get(k) if k is not None else None
            n = G.nodes.get(u) if u is not None else None
            if n is not None and 0 < st.line <= len(lines):
                x, y = n["pos"]
                tags[st.line - 1] = f"@({round(x)}, {round(y)})"
            if isinstance(st, For) and n is not None and n.get("sub") is not None:
                walk(st.body, n["sub"])
    walk(stmts, g)
    if not tags:
        return text
    w = max(PLACE_W, *(len(t) for t in tags.values())) + 2
    return "\n".join((tags.get(i, "").ljust(w) + ln) if ln.strip() or i in tags else ln for i, ln in enumerate(lines))


def line_boxes(text, keys):
    """{regelnummer: [(scope, uid)]}: de boxes die elke regel maakt. scope None = het hoofdpatch, ("sub", naam) = in de sub
    met die naam. De regels in een for-loop horen bij de loop-box. Een tekst die niet klopt geeft {}."""
    try:
        stmts = parse(text)
    except TextError:
        return {}
    idx = {}
    for k, u in keys.items():
        sk = k[0] if isinstance(k, tuple) and k and isinstance(k[0], tuple) else k
        idx.setdefault(sk, []).append(u)
    out = {}

    def walk(sts, scope, loop=None):
        for st in sts:
            if isinstance(st, SubDef):
                walk(st.body, ("sub", st.name))
                continue
            if loop is not None:
                us = [loop]
            else:
                us = list(idx.get(st.key, []))
            if us:
                out.setdefault(st.line, []).extend((scope, u) for u in us)
            if isinstance(st, For):
                walk(st.body, scope, loop if loop is not None else keys.get(st.key))
    walk(stmts, None)
    return out


def main_key(k):
    """True voor de sleutel van een box in het hoofdpatch (niet in een sub)."""
    head = k[0] if isinstance(k, tuple) and k else None
    return not (head in ("sub", "subname") or (isinstance(head, tuple) and head[:1] == ("sub",)))
