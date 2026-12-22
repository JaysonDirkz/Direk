"""Code editor: van de boom uit textparse.py naar een Graph (text_to_graph), met dezelfde uid's als de vorige keer,
de plaatsing van nieuwe boxes, wat er veranderde (text_changes), en de tekst in een box: [wrap(adc(0) + 5, change(), )] of code lezen (box_from_text,
expr_graph, code_subpatch; die gebruiken dezelfde _Builder, en die gebruikt ze weer) en schrijven (box_to_text)."""
import re

from nodespec import can_force
from compiler import (ADC_MULTI, DAC_MULTI, BANK, BANK_MAX, COMMENT, Device, EXPR, Graph, GraphError, LOOKUP, LOOKUP_NODE, LOOP, MAX_LOOP, OLD_NOTE,
    PARAM, SYSEX_TEXT, SYSTEM_CONSTS, TYPES, arg_slots, copy_def, delay_late, flatten, macro_error, mc_args_error, mc_role,
    n_outlets_of, port_nr, ports_of, sub_name, walk_patchers)
from textparse import (Assign, BINARY, Call, Comment, FOLD, FUNCS, For, KEYWORDS, Member, Multi, Name, Node, Num, Op, PREFIXES, Param,
    Parser, Return, SINKS, SYMOPS, Sink, Str, SubDef, TextError, UNARY, anchor_key, arg_ast, assigns, children, first_reads,
    out_names, parse, print_expr, reads, sub_params, text_name)


# ---- tekst -> graph ----------------------------------------------------------------------------------------------------------
KEEP = ("pos", "w", "h", "val", "learn", "synced")             # wat een box van zijn oude versie overneemt


class Built:
    """Resultaat van text_to_graph: de graph, sleutel -> uid, uid -> regel (voor foutmeldingen), de nieuwe boxes (in het
    hoofdpatch) en de namen van subs die nergens gebruikt worden (die verdwijnen in de nodes)."""
    def __init__(self, graph, keys, lines, new, unused=()):
        self.graph, self.keys, self.lines, self.new, self.unused = graph, keys, lines, new, list(unused)


class _Shared:
    """Wat de builders van het hoofdpatch en van de subs delen."""
    def __init__(self, old_root, old_keys, defs):
        self.old_root = old_root or Graph()
        self.old_keys = old_keys or {}
        self.defs = defs                         # naam -> SubDef
        self.built = {}                          # naam -> Graph (de inhoud van de sub)
        self.stack = []
        self.keys = {}
        self.old_defs = {}                       # naam -> de oude inhoud (van de eerste subpatch-box met die naam)
        self.real = {k[1]: v for k, v in self.old_keys.items() if isinstance(k, tuple) and k[:1] == ("subname",)}
        alias = {v: k for k, v in self.real.items()}
        self.keys.update({("subname", k): v for k, v in self.real.items()})
        for _p, _g, n in walk_patchers(self.old_root):
            nm = sub_name(n)
            nm = alias.get(nm, nm)                     # de naam in de tekst (metro -> metro1: metro is een functie)
            if nm and nm not in self.old_defs:
                self.old_defs[nm] = n["sub"]

    def build(self, name, line):
        if name in self.built:
            return self.built[name]
        if name in self.stack:
            raise TextError(f"sub {name} gebruikt zichzelf", line)
        d = self.defs[name]
        self.stack.append(name)
        b = _Builder(self, self.old_defs.get(name), sub=name)
        b.boxing = getattr(self, "boxing", True)
        b.block = d.body
        b.loopvars = sub_params(d, getattr(self, "params", ()))
        for k, p in enumerate(d.params):
            uid = b.inlet(k, d.line)
            b.g.nodes[uid]["name"] = p
            b.env[p] = ("node", uid)
        for st in d.body:
            b.statement(st)
        g = b.finish()
        place_new(g, [u for u in b.new if TYPES[g.nodes[u]["type"]]["kind"] not in ("port", "comment")])
        place_ports(g, b.inlets, b.outlets, b.new)
        place_comments(g, b)
        if self.old_defs.get(name) is None:
            to_corner(g)
        apply_places(g, b)
        self.stack.pop()
        self.built[name] = g
        return g


def _multi_chans(e, name):
    """De kanalen van een adc(...)/dac(...) met meerdere getallen (adc(0, 2, 4) of dac(1, 3)), anders None (een enkel kanaal is
    de gewone box). Alleen vaste getallen; de code editor telt vanaf 0."""
    if e.fn.lower() != name or len(e.args) < 2 or any(not isinstance(a, Num) or a.v != int(a.v) for a in e.args):
        return None
    return [float(a.v) for a in e.args]


class _Builder:
    def __init__(self, shared, old, sub=None):
        self.sh = shared
        self.old = old or Graph()
        self.sub = sub                       # de naam van de sub die hier gebouwd wordt, of None (hoofdpatch)
        self.g = Graph()
        self.g._next_uid = max(1, self.old._next_uid)
        self.lines, self.used, self.new = {}, set(), []
        self.env = {}                 # naam -> binding: ("node", uid) | ("out", uid, uitgang) | ("pend", naam, attr)
        self.wires = []               # (bron-waarde, doel-uid, ingang, regel)
        self.inlets, self.outlets = {}, {}   # nummer -> uid (alleen in een sub)
        self.assigned = set()                # uitgangen die al een waarde kregen
        self.cur, self.groups = None, []     # de boxes die elke regel maakt (om commentaar bij te plaatsen)
        self.comments = []                   # (uid, nummer van de regel eronder in groups)
        self.boxing = False                  # een expressie met meerdere nodes wordt een expressiebox (tekst -> nodes)
        self.loopvars = []                   # de loopvariabelen hier (in een loop-box)
        self.block = []                      # de regels van dit blok (om te zien welke namen een loop doorgeeft)
        self.placed = []                     # (plek, anker-uid, uids van de regel): @(x, y) achter een regel

    # -- boxes
    def make(self, spec, args, key, line):
        cand = self.sh.old_keys.get(key)
        on = self.old.nodes.get(cand) if cand is not None else None
        if on is not None and on["type"] == spec["id"] and cand not in self.used and cand not in self.g.nodes:
            uid = cand
            self.used.add(uid)
        else:
            uid, on = self.g._next_uid, None
            self.new.append(uid)
        self.g._next_uid = max(self.g._next_uid, uid + 1)
        n = {"type": spec["id"], "args": list(args), "pos": (0, 0)}
        if on is not None:
            n.update({k: on[k] for k in KEEP if on.get(k) is not None})
            if on.get("sub") is not None:
                n["sub"] = on["sub"]                         # voor de standen in deze subpatch-box (copy_def)
        self.g.nodes[uid] = n
        if self.cur is not None:
            self.cur.append(uid)
        if key is not None:
            self.sh.keys[key] = uid
        self.lines[uid] = line
        return uid

    def inlet(self, k, line):
        if k not in self.inlets:
            for j in range(k + 1):
                if j not in self.inlets:
                    self.inlets[j] = self.make(LOOKUP["inlet"], [float(j)], ("sub", self.sub, "in", j), line)
        return self.inlets[k]

    def outlet_port(self, k, line, name=None):
        if not self.sub:
            raise TextError("out(n) en return kunnen alleen in een sub", line)
        if k in self.assigned:
            raise TextError(f"uitgang {k} krijgt twee keer een waarde", line)
        self.assigned.add(k)
        for j in range(k + 1):                             # lagere nummers bestaan ook (open), anders schuift de telling
            if j not in self.outlets:
                self.outlets[j] = self.make(LOOKUP["outlet"], [float(j)], ("sub", self.sub, "out", j), line)
        uid = self.outlets[k]
        if name:
            self.g.nodes[uid]["name"] = name
        return uid

    # -- waarden
    def value(self, e):
        """("lit", v) | ("str", s) | ("node", uid) | ("out", uid, uitgang) | ("pend", naam, attr) | ("blk", waarde)."""
        if self.boxing and isinstance(e, (Call, Op, Member)):
            b = self.boxed(e)
            if b is not None:
                return b
        if isinstance(e, Num):
            return ("lit", e.v)
        if isinstance(e, Str):
            return ("str", e.s)
        if isinstance(e, Name):
            if e.name in self.loopvars:                    # loopvariabele: een vast getal per kopie
                return ("sym", Name(e.name))
            if e.name in self.env:
                return self.env[e.name]
            return ("pend", e.name, None)
        if isinstance(e, Member):
            if isinstance(e.base, Name) and e.base.name not in self.env:
                return ("pend", e.base.name, e.attr)
            b = self.value(e.base)
            if b[0] == "pend":
                if b[2] is not None:
                    raise TextError("een uitgang van een uitgang kan niet", e.line)
                return ("pend", b[1], e.attr)
            if b[0] != "node":
                raise TextError("alleen een box met meerdere uitgangen heeft .naam of [nummer]", e.line)
            return ("out", b[1], self.outlet(b[1], e.attr, e.line))
        if isinstance(e, Call):
            fn = e.fn.lower()
            if fn == "blk":
                if len(e.args) != 1 or e.args[0] is None or e.named:
                    raise TextError("blk(x) heeft precies een ingang", e.line)
                v = self.value(e.args[0])
                if v[0] not in ("node", "out", "pend"):
                    raise TextError("blk() werkt alleen op een draad", e.line)
                return ("blk", v)
            if fn == "in" and e.fn not in self.sh.defs:
                if not self.sub:
                    raise TextError("in(n) kan alleen in een sub", e.line)
                if len(e.args) != 1 or not isinstance(e.args[0], Num) or e.args[0].v != int(e.args[0].v) or e.args[0].v < 0:
                    raise TextError("in(n): n is het nummer van de ingang (0, 1, ...)", e.line)
                return ("node", self.inlet(int(e.args[0].v), e.line))
            return ("node", self.call(e))
        if isinstance(e, Op):
            vals = [self.value(o) for o in e.operands]
            if e.op in FOLD and all(v[0] == "lit" for v in vals):
                try:
                    r = FOLD[e.op](vals[0][1], vals[1][1])
                except (ZeroDivisionError, ValueError):
                    raise TextError("delen door 0", e.line)
                return ("lit", r)
            if all(v[0] in ("lit", "sym") for v in vals) and (e.op in SYMOPS or e.op == "u-"):
                return ("sym", Op(e.op, [Num(v[1]) if v[0] == "lit" else v[1] for v in vals]))   # rekenen met i: argument
            name = "?" if e.op == "?:" else (e.op if e.op in BINARY else UNARY[e.op[1]])
            spec = LOOKUP[name]
            return ("node", self.node_from(spec, [(o, v) for o, v in zip(e.operands, vals)], {}, e))
        raise TextError("onbekende expressie", e.line)

    def boxed(self, e):
        """De grootste expressie vanaf e met meerdere nodes als een expressiebox, of None. Wat er niet in mag (een naam,
        een bedieningsbox, een subpatch, blk(), in(n), ...) wordt een pin met een draad van buiten."""
        def blk(x):                                         # blk(...) direct op een ingang: die node blijft los
            return isinstance(x, Call) and x.fn.lower() == "blk"

        def conv(x):
            if x is None or isinstance(x, (Num, Str)):
                return x
            if isinstance(x, Call) and any(blk(a) for a in list(x.args) + list(x.named.values())) or \
                    isinstance(x, Op) and any(blk(o) for o in x.operands):
                return _Ext(x)
            if isinstance(x, Name):
                return x if x.name in self.loopvars else _Ext(x)
            if isinstance(x, Call):
                fn = x.fn.lower()
                spec = FUNCS.get(fn)
                if x.fn in self.sh.defs or fn in ("in", "out", "blk") or spec is None or not expr_ok(spec):
                    return _Ext(x)
                c = Call(x.fn, [None if a is None else conv(a) for a in x.args], {k: conv(v) for k, v in x.named.items()}, x.line)
                args, pins = _pin_args(c, spec)
                if any(isinstance(a, _Ext) and i not in pins for i, a in enumerate(args)) \
                        or any(isinstance(v, _Ext) for v in c.named.values()):
                    return _Ext(x)                         # een draad waar geen pin kan: de gewone weg (en zijn melding)
                return c
            if isinstance(x, Op):
                ops = [conv(o) for o in x.operands]
                if any(isinstance(o, _Ext) for o in ops):   # een draad op een operator: de functievorm (add(, 5))
                    name = "?" if x.op == "?:" else (x.op if x.op in BINARY else UNARY[x.op[1]])
                    return Call(text_name(LOOKUP[name]), ops, {}, x.line)
                return Op(x.op, ops, x.line)
            if isinstance(x, Member) and isinstance(x.base, Call):
                b = conv(x.base)
                if not isinstance(b, _Ext):
                    return Member(b, x.attr, x.line)
            return _Ext(x)

        def fixed(x):                                       # wordt een getal (argument), geen node
            return isinstance(x, Num) or (isinstance(x, Name) and x.name in self.loopvars) or \
                (isinstance(x, Op) and (x.op in FOLD or x.op == "u-") and all(fixed(o) for o in x.operands))

        def count(x):
            if isinstance(x, Call):
                return 1 + sum(count(a) for a in x.args if a is not None) + sum(count(v) for v in x.named.values())
            if isinstance(x, Op):
                return (0 if fixed(x) else 1) + sum(count(o) for o in x.operands)
            if isinstance(x, Member):
                return count(x.base)
            return 0
        t = conv(e)
        if isinstance(t, _Ext) or count(t) < 2:
            return None
        text = print_expr(_strip_ext(t))
        try:
            sub = expr_graph(text, self.loopvars)
        except TextError as err:
            raise TextError(err.args[0], e.line)
        uid = self.make(EXPR, [text], e.key, e.line)
        self.g.nodes[uid]["sub"] = sub
        for k, a in enumerate(_pin_order(t)):
            if isinstance(a, _Ext):
                v = self.value(a.e)
                if v[0] in ("lit", "sym"):
                    v = ("node", self.make(LOOKUP["const"], [self.num(v)], a.e.key, a.line))
                elif v[0] == "str":
                    raise TextError("tekst kan niet als ingang", a.line)
                self.wires.append((v, uid, k, a.line))
        return ("node", uid)

    @staticmethod
    def num(v):
        """Een getal of een uitdrukking in loopvariabelen als argument van een box."""
        return v[1] if v[0] == "lit" else {"expr": print_expr(v[1]).replace(" ", "")}

    def outlet(self, uid, attr, line):
        n = self.g.nodes[uid]
        spec = TYPES[n["type"]]
        k = n_outlets_of(n, spec)
        if isinstance(attr, int):
            if not 0 <= attr < k:
                raise TextError(f"{self.fn_name(n)} heeft {k} uitgang(en)", line)
            return attr
        names = out_names(n)
        if attr not in names:
            known = [x for x in names if x]
            raise TextError(f"{self.fn_name(n)} heeft geen uitgang '{attr}'" + (f" (wel: {', '.join(known)})" if known else ""), line)
        return names.index(attr)

    @staticmethod
    def fn_name(n):
        sp = TYPES[n["type"]]
        return sub_name(n) or "subpatch" if sp["kind"] == "sub" else text_name(sp)

    # -- een box uit een aanroep
    def call(self, e, first=None):
        if e.fn in self.sh.defs:
            return self.instance(e, first)
        fn = e.fn.lower()
        if fn in ("in", "out", "blk"):
            raise TextError(f"{fn}(...) kan hier niet", e.line)
        spec = FUNCS.get(fn)
        if spec is None:
            raise TextError(f"onbekende functie '{e.fn}'", e.line)
        if spec["name"] in ("adc", "dac") and _multi_chans(e, spec["name"]) is not None:
            return self.make(ADC_MULTI if spec["name"] == "adc" else DAC_MULTI, _multi_chans(e, spec["name"]), e.key, e.line)
        if spec["name"] in OLD_NOTE:                         # midi.gate/pitch/vel: nu een uitgang van midi.note
            raise TextError(f"{spec['name']} is nu een uitgang van midi.note: gate, pitch, vel = midi.note(ch)", e.line)
        args = list(e.args)
        if first is not None:                              # F(...) = x: x gaat naar de eerste ingang (na de tekstargumenten)
            k = 0
            while k < len(args) and isinstance(args[k], Str):
                k += 1
            args.insert(k, first)
        pairs = [(a, None if a is None else self.value(a)) for a in args]
        named = {k: (v, self.value(v)) for k, v in e.named.items()}
        return self.node_from(spec, pairs, named, e)

    def instance(self, e, first=None):
        """Een aanroep van een sub: een subpatch-box met (een kopie van) de inhoud van de sub."""
        name = e.fn
        defg = self.sh.build(name, e.line)
        params = self.sh.defs[name].params
        n_in = len(ports_of(defg, "inlet"))
        args = ([first] if first is not None else []) + list(e.args)
        if len(args) > n_in:
            raise TextError(f"{name} heeft {n_in} ingang(en)", e.line)
        ins = [(a, None if a is None else self.value(a)) for a in args] + [(None, None)] * (n_in - len(args))
        values = {}
        for k, v in e.named.items():
            if k not in params:                                # geen ingang: een parameter van deze subpatch-box
                pv = self.value(v)
                if pv[0] not in ("lit", "sym"):
                    raise TextError(f"{name}: {k} is een parameter, die krijgt een vaste waarde", e.line)
                values[k] = self.num(pv)
                continue
            i = params.index(k)
            if ins[i][1] is not None:
                raise TextError(f"ingang '{k}' staat er twee keer", e.line)
            ins[i] = (v, self.value(v))
        uid = self.make(LOOKUP["patcher"], [self.sh.real.get(name, name)], e.key, e.line)
        node = self.g.nodes[uid]
        node.setdefault("sub", Graph())
        copy_def(defg, node)
        if values:
            node["params"] = values
        else:
            node.pop("params", None)
        for i, (ex, v) in enumerate(ins):
            if v is None:
                continue
            if v[0] == "str":
                raise TextError(f"{name}: tekst kan niet als ingang", e.line)
            if v[0] in ("lit", "sym"):
                cu = self.make(LOOKUP["const"], [self.num(v)], ex.key, ex.line)
                v = ("node", cu)
            self.wires.append((v, uid, i, ex.line if ex is not None else e.line))
        return uid

    def sysex_node(self, spec, pairs, named, e):
        """midi.sysexout("abc", , 65, x): tekst, vaste bytes en ingangen door elkaar."""
        line = e.line
        if named:
            raise TextError("midi.sysexout: geen ingangen bij naam", line)
        args, wires = [], []
        for ex, v in pairs:
            if v is not None and v[0] == "str":
                args.append(v[1])
            elif v is not None and v[0] in ("lit", "sym"):
                args.append(self.num(v))
            else:
                if v is not None:
                    wires.append((sum(1 for a in args if a is None), ex, v))
                args.append(None)
        err = macro_error(spec, args)
        if err:
            raise TextError(err, line)
        uid = self.make(spec, args, e.key, line)
        for i, ex, v in wires:
            self.wires.append((v, uid, i, ex.line if ex is not None else line))
        return uid

    def node_from(self, spec, pairs, named, e):
        line = e.line
        kind, role = spec["kind"], mc_role(spec)
        tn = text_name(spec)
        if kind in ("sub", "port"):
            raise TextError(f"{tn}: schrijf een subpatch als sub naam(...) {{ }}, in(n) en out(n) = x", line)
        if spec is SYSEX_TEXT:
            return self.sysex_node(spec, pairs, named, e)
        strs = []
        while pairs and pairs[0][1] is not None and pairs[0][1][0] == "str":
            strs.append(pairs.pop(0)[1][1])
        if strs and not spec["strs"]:
            raise TextError(f"{tn} heeft geen tekstargumenten", line)
        if any(v is not None and v[0] == "str" for _, v in pairs):
            raise TextError(f"{tn}: tekst (\"...\") alleen vooraan", line)
        inputs = spec["inputs"]
        if spec is BANK:                                   # bank("seq", 8, a, b): grootte, dan de ingangen (de rest open)
            if named:
                raise TextError("bank: geen ingangen bij naam", line)
            size = pairs[0][1] if pairs else None
            if size is None or size[0] != "lit" or size[1] != int(size[1]) or not 1 <= size[1] <= BANK_MAX:
                raise TextError(f"bank: eerst de naam en de grootte (1 t/m {BANK_MAX}), bijv. bank(\"seq\", 8, a, b)", line)
            n_in = int(size[1])
            if len(pairs) - 1 > n_in:
                raise TextError(f"bank: {n_in} plekken, maar {len(pairs) - 1} ingangen", line)
            ins, rest = pairs[1:], []
        elif role == "combine":
            n_in = len(pairs)
            if not 1 <= n_in <= 16:
                raise TextError("mc.combine: 1 t/m 16 ingangen", line)
            ins, rest = pairs, []
        else:
            n_in = len(inputs)
            ins, rest = pairs[:n_in], pairs[n_in:]
        ins = ins + [(None, None)] * (n_in - len(ins))
        for k, (ex, v) in named.items():                   # ingangen bij naam
            idx = next((i for i, inp in enumerate(inputs) if inp["name"] == k), None) if role != "combine" else None
            if idx is None:
                raise TextError(f"{tn} heeft geen ingang '{k}'", line)
            if ins[idx][1] is not None:
                raise TextError(f"ingang '{k}' staat er twee keer", line)
            ins[idx] = (ex, v)
        nums = []                                          # getallen achter de ingangen: imm en nums, of de kanalen
        for ex, v in rest:
            if v is None or v[0] not in ("lit", "sym"):
                raise TextError(f"{tn} heeft {n_in} ingang(en); daarna komen alleen getallen", line)
            nums.append(self.num(v))
        args = list(strs)
        lits, consts = {}, []
        for i, (ex, v) in enumerate(ins):
            if v is None:
                continue
            if v[0] in ("lit", "sym"):
                if role is None and spec is not BANK and inputs[i]["arg"]:
                    lits[i] = self.num(v)
                elif not spec.get("hidden_inputs"):
                    consts.append((i, ex, self.num(v)))             # een getal op een ingang zonder argument: een const-box
            elif spec.get("hidden_inputs"):
                raise TextError(f"{tn}: {inputs[i]['name']} moet een getal zijn", line)
        if role == "combine":
            args = [float(n_in)]
            if nums:
                raise TextError("mc.combine: alleen ingangen", line)
        elif spec is BANK:
            args += [float(n_in)]
        elif spec is LOOKUP_NODE:                          # lookup(idx, 4, 5, 8, 3): de waarden achter de ingang
            args += nums
        elif role is not None:
            args += nums
        else:
            slots = arg_slots(spec)
            last = max([k for k, i in enumerate(slots) if i in lits], default=-1)
            if nums:
                last = len(slots) - 1
            for k in range(last + 1):
                i = slots[k]
                args.append(lits.get(i))                   # None: een lege plek (de ingang houdt zijn pin)
            n_tail = (1 if spec["imm"] else 0) + len(spec["nums"])
            if len(nums) > n_tail:
                raise TextError(f"{tn}: te veel argumenten", line)
            args += nums
        uid = self.make(spec, args, e.key, line)
        n = self.g.nodes[uid]
        try:
            err = mc_args_error(spec, n["args"])
            if err:
                raise GraphError(err)
            if role is None:
                self.g.resolve_args(uid)
        except GraphError as ge:
            raise TextError(str(ge), line)
        for i, ex, val in consts:
            cu = self.make(LOOKUP["const"], [val], ex.key, ex.line)
            self.wires.append((("node", cu), uid, i, ex.line))
        for i, (ex, v) in enumerate(ins):
            if v is not None and v[0] not in ("lit", "str", "sym"):
                self.wires.append((v, uid, i, ex.line if ex is not None else line))
        return uid

    def port_value(self, ex, line):
        """De waarde voor een outlet: een getal wordt een const-box."""
        v = self.value(ex)
        if v[0] in ("lit", "sym"):
            v = ("node", self.make(LOOKUP["const"], [self.num(v)], ex.key, ex.line))
        elif v[0] == "str":
            raise TextError("tekst kan niet naar een uitgang", line)
        elif v[0] == "blk":
            raise TextError("blk() kan niet naar een uitgang van een sub", line)
        return v

    # -- regels
    def statement(self, st):
        n0 = len(self.groups)
        self._statement(st)
        if getattr(st, "rate", None) and not isinstance(st, Comment):
            self.force_rate(st, list(self.groups[n0]) if len(self.groups) > n0 else [])
        if getattr(st, "pos", None) is None:
            return
        if isinstance(st, Comment):
            uids = [self.sh.keys.get(st.key)]
        else:
            uids = list(self.groups[n0]) if len(self.groups) > n0 else []
        k = anchor_key(st)
        anchor = self.sh.keys.get(k) if k is not None else None
        if anchor not in uids:
            anchor = uids[-1] if uids else None
        if anchor is not None:
            self.placed.append((st.pos, anchor, [u for u in uids if u is not None]))

    def force_rate(self, st, uids):
        """@block / @sample achter een regel: geldt voor de box(en) die de regel maakt (een expressie is een box; constanten
        hebben geen rate). Fout als geen enkele box van de regel naar die rate kan."""
        ok = [u for u in uids if u in self.g.nodes and can_force(TYPES[self.g.nodes[u]["type"]], st.rate)]
        if not ok:
            raise TextError(f"@{st.rate}: deze regel kan niet naar {st.rate}-rate (MIDI is altijd block-rate; DaisySP en "
                            "adc/dac altijd sample-rate)", st.line)
        for u in ok:
            self.g.nodes[u]["rate"] = st.rate

    def _statement(self, st):
        if isinstance(st, Comment):
            self.cur = None
            uid = self.make(COMMENT, [st.text] if st.text else [], st.key, st.line)
            self.comments.append((uid, len(self.groups)))
            return
        self.cur = []
        self.groups.append(self.cur)
        if isinstance(st, For):
            self.forloop(st)
            return
        if isinstance(st, Return):
            if not self.sub:
                raise TextError("return kan alleen in een sub", st.line)
            for k, ex in enumerate(st.exprs):
                if ex is None:
                    self.outlet_port(k, st.line)
                    continue
                v = self.port_value(ex, st.line)
                o = self.outlet_port(k, st.line, ex.name if isinstance(ex, Name) else None)
                self.wires.append((v, o, 0, st.line))
            return
        if isinstance(st, Param):
            v = self.value(st.expr)
            if v[0] not in ("lit", "sym"):
                raise TextError(f"param {st.name}: een vaste waarde (getallen, andere parameters, samplerate, + - * /)", st.line)
            if any(TYPES[n["type"]]["kind"] == "param" and n["args"][:1] == [st.name] for n in self.g.nodes.values()):
                raise TextError(f"parameter '{st.name}' staat er twee keer", st.line)
            self.make(PARAM, [st.name, self.num(v)], st.key, st.line)
            if st.name not in self.loopvars:                   # vanaf hier (en in een sub) een vast getal
                self.loopvars.append(st.name)
            return
        if isinstance(st, Assign):
            for t in st.targets:
                if t is not None and t in self.loopvars:
                    raise TextError(f"'{t}' is een parameter of loopvariabele: die krijgt hier geen waarde", st.line)
            if len(st.targets) == 1:
                t = st.targets[0]
                v = self.value(st.expr)
                made = v[0] in ("lit", "sym")
                if made:
                    v = ("node", self.make(LOOKUP["const"], [self.num(v)], st.expr.key, st.line))
                elif v[0] in ("str", "blk"):
                    raise TextError("blk() en tekst kunnen alleen als ingang" if v[0] == "blk" else "tekst kan niet in een naam",
                                    st.line)
                if v[0] == "node" and (made or isinstance(st.expr, (Num, Call, Op, Member))) and \
                        TYPES[self.g.nodes[v[1]]["type"]]["kind"] != "port":      # een box die op deze regel ontstaat
                    self.g.nodes[v[1]]["name"] = t
                elif v[0] == "out" and isinstance(st.expr, Member) and isinstance(st.expr.base, Call):
                    self.g.nodes[v[1]]["name"] = "," * v[2] + t
                self.env[t] = v
                return
            v = self.value(st.expr)
            if v[0] != "node" or not isinstance(st.expr, Call):
                raise TextError("meerdere namen links van = vragen om een box met meerdere uitgangen", st.line)
            uid = v[1]
            k = n_outlets_of(self.g.nodes[uid], TYPES[self.g.nodes[uid]["type"]])
            if len(st.targets) > k:
                raise TextError(f"{st.expr.fn} heeft maar {k} uitgang(en)", st.line)
            self.g.nodes[uid]["name"] = ",".join(t or "" for t in st.targets)
            for j, t in enumerate(st.targets):
                if t is not None:
                    self.env[t] = ("out", uid, j)
            return
        if isinstance(st, Sink):
            if isinstance(st.expr, Multi):                     # dac(0, 1) = a, b: een dac-box met een ingang per kanaal
                chans = _multi_chans(st.call, "dac")
                if chans is None or len(chans) != len(st.expr.items):
                    raise TextError("dac(0, 1) = a, b: een waarde per kanaal (dac met meer kanalen, zelfde aantal)", st.line)
                uid = self.make(DAC_MULTI, chans, st.call.key, st.line)
                for k, ex in enumerate(st.expr.items):
                    self.wires.append((self.port_value(ex, st.line), uid, k, st.line))
                return
            if st.call.fn.lower() == "out" and st.call.fn not in self.sh.defs:
                c = st.call
                if len(c.args) != 1 or not isinstance(c.args[0], Num) or c.args[0].v != int(c.args[0].v) or c.args[0].v < 0:
                    raise TextError("out(n) = x: n is het nummer van de uitgang (0, 1, ...)", st.line)
                v = self.port_value(st.expr, st.line)
                o = self.outlet_port(int(c.args[0].v), st.line)
                self.wires.append((v, o, 0, st.line))
                return
            self.call(st.call, first=st.expr)
            return
        self.call(st.call)

    def forloop(self, st):
        """for i in a..b { }: een loop-box. Namen van buiten die de loop leest worden inlets; namen die hij een waarde geeft
        en die erbuiten bestaan of gebruikt worden, outlets (met dezelfde naam: doorgeven naar de volgende kopie)."""
        rng = []
        for ex in (st.lo, st.hi):
            v = self.value(ex)
            if v[0] not in ("lit", "sym"):
                raise TextError("for: van en tot zijn vaste getallen (of rekenen met een loopvariabele)", st.line)
            rng.append(float(v[1]) if v[0] == "lit" else self.num(v))
        if st.var in self.loopvars:
            raise TextError(f"loopvariabele '{st.var}' wordt al gebruikt", st.line)
        if all(isinstance(x, float) for x in rng) and rng[1] - rng[0] > MAX_LOOP:
            raise TextError(f"for: hoogstens {MAX_LOOP} keer", st.line)
        rest = [x for x in self.block if x is not st]
        known = set(self.env) | {t for x in rest if isinstance(x, Assign) for t in x.targets if t}   # namen van dit blok
        ins = [n for n in first_reads(st.body, set(self.loopvars) | {st.var}) if n in known]
        later = set(reads(rest))
        outs = [n for n in assigns(st.body) if n in known or n in later]
        cand = self.sh.old_keys.get(st.key)
        on = self.old.nodes.get(cand) if cand is not None else None
        old_body = on["sub"] if on is not None and on["type"] == LOOP["id"] and on.get("sub") is not None else None
        child = _Builder(self.sh, old_body)
        child.loopvars, child.block, child.boxing = self.loopvars + [st.var], st.body, self.boxing
        for k, name in enumerate(ins):
            u = child.make(LOOKUP["inlet"], [name, float(k)], st.key + ("in", name), st.line)
            child.inlets[k] = u
            child.env[name] = ("node", u)
        for s2 in st.body:
            child.statement(s2)
        for j, name in enumerate(outs):
            o = child.make(LOOKUP["outlet"], [name, float(j)], st.key + ("out", name), st.line)
            child.outlets[j] = o
            child.wires.append((child.env[name], o, 0, st.line))
        body = child.finish()
        place_new(body, [u for u in child.new if TYPES[body.nodes[u]["type"]]["kind"] not in ("port", "comment")])
        place_loop_ports(body, child.inlets, child.outlets, child.new)
        place_comments(body, child)
        if old_body is None:
            to_corner(body)
        apply_places(body, child)
        self.cur = self.groups[-1]
        uid = self.make(LOOP, [st.var] + rng, st.key, st.line)
        self.g.nodes[uid]["sub"] = body
        for k, name in enumerate(ins):
            self.wires.append((self.value(Name(name, st.line)), uid, k, st.line))
        for j, name in enumerate(outs):
            self.env[name] = ("out", uid, j)

    def resolve(self, v, line, seen=()):
        """Een waarde -> (bron-uid, uitgang, vooruit?)."""
        fwd = False
        while v[0] == "pend":
            name, attr = v[1], v[2]
            if name in seen:
                raise TextError(f"'{name}' verwijst naar zichzelf zonder box ertussen", line)
            seen = seen + (name,)
            if name not in self.env:
                raise TextError(f"'{name}' bestaat niet", line)
            fwd = True
            b = self.env[name]
            if attr is not None:
                if b[0] == "node":
                    b = ("out", b[1], self.outlet(b[1], attr, line))
                elif b[0] == "pend" and b[2] is None:
                    b = ("pend", b[1], attr)
                else:
                    raise TextError(f"'{name}' heeft geen uitgang '{attr}'", line)
            v = b
        if v[0] == "node":
            n = self.g.nodes[v[1]]
            if n_outlets_of(n, TYPES[n["type"]]) == 0:
                raise TextError(f"{self.fn_name(n)} heeft geen uitgang", line)
            return v[1], 0, fwd
        return v[1], v[2], fwd

    def finish(self):
        g, forward = self.g, set()
        todo = []
        for v, dst, slot, line in self.wires:
            blk = v[0] == "blk"
            if blk:
                v = v[1]
            todo.append((self.resolve(v, line), blk, dst, slot, line))
        # vooruitverwijzingen als laatste: de analyse breekt een lus op de laatst gemaakte draad
        for (src, outlet, fwd), blk, dst, slot, line in sorted(todo, key=lambda t: t[0][2] and not t[1]):
            try:
                g.connect(src, dst, slot, outlet)
            except GraphError as e:
                raise TextError(str(e), line)
            link = (src, dst, slot)
            if blk:
                why = g.block_delay_ok(link)
                if why:
                    raise TextError(why, line)
                g.block_delays.add(link)
            elif fwd:
                forward.add(link)
        kind = {u: TYPES[n["type"]]["kind"] for u, n in g.nodes.items()}
        want = {l for l in forward if kind[l[0]] in ("op", "mc") and kind[l[1]] in ("op", "mc") and not delay_late(g, l)}
        edge = {l for l in forward if kind[l[0]] in ("sub", "port", "loop", "expr") or kind[l[1]] in ("sub", "port", "loop", "expr")}
        try:
            g.fixed_delays = set()
            if _delayed(g) != want:
                g.fixed_delays = set(want)
                if _delayed(g) != want:
                    raise TextError("de volgorde van de regels geeft een lus die niet klopt")
        except GraphError as e:
            raise TextError(str(e), self.lines.get(e.uid))
        g.fixed_delays |= edge                              # de analyse van de platte graph ziet ze (flatten)
        return g


def _delayed(g):
    return set(g.analyze().broken)


def text_to_graph(text, old=None, old_keys=None, boxes=True):
    """Leest de tekst. old/old_keys: de vorige graph en zijn sleutels (uit graph_to_text of een vorige text_to_graph),
    zodat boxes hun uid, plek, stand en MIDI-learn houden. boxes: een expressie met meerdere nodes wordt een expressiebox
    (False: losse boxes). Gooit TextError."""
    stmts = parse(text)
    defs, main = {}, []
    for st in stmts:
        if isinstance(st, SubDef):
            if st.name in defs:
                raise TextError(f"sub {st.name} staat er twee keer", st.line)
            defs[st.name] = st
        elif isinstance(st, Return):
            raise TextError("return kan alleen in een sub", st.line)
        else:
            main.append(st)
    sh = _Shared(old, old_keys, defs)
    sh.boxing = boxes
    sh.params = [st.name for st in main if isinstance(st, Param)] + list(SYSTEM_CONSTS)
    b = _Builder(sh, old)
    b.boxing = boxes
    b.loopvars = list(sh.params)
    b.block = main
    for st in main:
        b.statement(st)
    g = b.finish()
    place_new(g, [u for u in b.new if TYPES[g.nodes[u]["type"]]["kind"] != "comment"])
    place_comments(g, b)
    apply_places(g, b)
    flat_check(g)
    return Built(g, sh.keys, b.lines, b.new, [n for n in defs if n not in sh.built])


def apply_places(g, b):
    """@(x, y) achter een regel: de box van die regel komt daar, de andere boxes van de regel schuiven even ver mee."""
    for (x, y), anchor, uids in b.placed:
        if anchor not in g.nodes:
            continue
        ax, ay = g.nodes[anchor]["pos"]
        dx, dy = x - ax, y - ay
        if dx or dy:
            for u in uids:
                if u in g.nodes:
                    px, py = g.nodes[u]["pos"]
                    g.nodes[u]["pos"] = (px + dx, py + dy)


def flat_check(g):
    """Een lus van alleen z's (ook door subpatches heen) is een fout in de tekst."""
    try:
        flatten(g)[0].analyze()
    except GraphError as e:
        raise TextError(str(e))


def place_ports(g, inlets, outlets, new):
    """In- en uitgangen van een nieuwe sub: inlets bovenaan, outlets onderaan, van links naar rechts op nummer (de
    volgorde van links naar rechts bepaalt welke ingang welke is). Bestaande poorten schuiven alleen op als de volgorde
    anders niet klopt."""
    for ports, top in ((inlets, True), (outlets, False)):
        if not ports:
            continue
        others = [n["pos"] for u, n in g.nodes.items() if TYPES[n["type"]]["kind"] not in ("port", "comment")]
        y = min((p[1] for p in others), default=70) - 60 if top else max((p[1] for p in others), default=0) + 80
        prev = None
        for k in sorted(ports):
            u = ports[k]
            x, yy = g.nodes[u]["pos"] if u not in new else (40 + 140 * k, y)
            if prev is not None and x <= prev:
                x = prev + 100
            g.nodes[u]["pos"] = (x, yy)
            prev = x


def place_comments(g, b):
    """Een nieuwe commentaarbox komt boven de bovenste box van de regel eronder (meer commentaar: op een stapel)."""
    new = set(b.new)
    stacks = {}
    for uid, k in b.comments:
        stacks.setdefault(next((j for j in range(k, len(b.groups)) if b.groups[j]), None), []).append(uid)
    bottom = max((n["pos"][1] for n in g.nodes.values() if TYPES[n["type"]]["kind"] != "comment"), default=0) + 60
    for j, uids in stacks.items():
        if j is None:
            ax, ay = 40, bottom + 30 * len(uids)
        else:
            ax, ay = min((g.nodes[u]["pos"] for u in b.groups[j]), key=lambda p: (p[1], p[0]))
        for i, uid in enumerate(uids):
            if uid in new:
                g.nodes[uid]["pos"] = (ax, ay - 30 * (len(uids) - i))


def to_corner(g):
    """Een nieuwe inhoud (sub of loop) begint linksboven."""
    if not g.nodes:
        return
    x0 = min(n["pos"][0] for n in g.nodes.values())
    y0 = min(n["pos"][1] for n in g.nodes.values())
    for n in g.nodes.values():
        n["pos"] = (n["pos"][0] - x0 + 20, n["pos"][1] - y0 + 10)


def place_loop_ports(g, inlets, outlets, new):
    """Nieuwe in- en uitgangen van een loop: rechts naast de bestaande (die houden hun plek, en dus hun nummer)."""
    for ports, top in ((inlets, True), (outlets, False)):
        others = [n["pos"] for u, n in g.nodes.items() if TYPES[n["type"]]["kind"] not in ("port", "comment")]
        y = min((p[1] for p in others), default=70) - 60 if top else max((p[1] for p in others), default=0) + 80
        old = [g.nodes[u]["pos"][0] for u in ports.values() if u not in new]
        x = max(old, default=-100) + 140
        for k in sorted(ports):
            u = ports[k]
            if u in new:
                g.nodes[u]["pos"] = (max(40, x), y)
                x = max(40, x) + 140


def place_new(g, new):
    """Zet nieuwe boxes bij hun buren: boven de box waar ze in gaan, of onder hun bron."""
    if not new:
        return
    placed = {u for u in g.nodes if u not in set(new)}
    outs, ins = {}, {}
    for s, d, slot in g.links:
        outs.setdefault(s, []).append((d, slot))
        ins.setdefault(d, []).append(s)
    if placed:
        bottom = max(g.nodes[u]["pos"][1] for u in placed) + 80
    else:
        bottom = 40
    col = 40
    for u in reversed(new):                                 # gebruikers eerst (die zijn later gemaakt)
        dst = next(((d, slot) for d, slot in outs.get(u, ()) if d in placed), None)
        if dst is not None:
            p = g.nodes[dst[0]]["pos"]
            g.nodes[u]["pos"] = (p[0] + 45 * dst[1], p[1] - 50)
        else:
            src = next((s for s in ins.get(u, ()) if s in placed), None)
            if src is not None:
                p = g.nodes[src]["pos"]
                g.nodes[u]["pos"] = (p[0], p[1] + 50)
            else:
                g.nodes[u]["pos"] = (col, bottom)
                col += 160
        placed.add(u)


def program_of(g):
    """Het MCU-programma van een graph (om te vergelijken), of de foutmelding."""
    try:
        return Device().compile(g, dry=True).program
    except GraphError as e:
        return f"fout: {e}"


def graph_shape(g):
    """Wat een graph doet, zonder de nummers van de boxes: per box in de platte graph (type, args, wat er op elke ingang
    komt, en of die draad vertraagd is), recursief. Een expressiebox of subpatch die anders genummerd openklapt, geeft
    dezelfde vorm. Een graph die niet compileert: de foutmelding."""
    try:
        Device().compile(g, dry=True)
    except GraphError as e:
        return f"fout: {e}"
    f, _ = flatten(g)
    late = set(f.fixed_delays) | set(f.analyze().broken)      # vertraagd: zelf gekozen of door de analyse
    into = {}
    for l in f.links:
        into.setdefault(l[1], []).append(l)
    memo = {}

    const = LOOKUP["const"]["id"]

    def h(u, seen=()):
        if u in memo:
            return memo[u]
        if u in seen:
            return "lus"
        n, sp = f.nodes[u], TYPES[f.nodes[u]["type"]]
        args, links = list(n["args"]), list(into.get(u, ()))
        if mc_role(sp) is None and sp["kind"] != "const":   # een constante op een ingang = dat getal als argument
            strs = [a for a in args if isinstance(a, str)]
            nums = [a for a in args if not isinstance(a, str)]
            slots = arg_slots(sp)
            vals = [nums[j] if j < len(nums) and nums[j] is not None else sp["inputs"][i].get("default", 0)
                    for j, i in enumerate(slots)]
            for l in list(links):
                if l[2] in slots and f.nodes[l[0]]["type"] == const and l not in late and l not in f.block_delays:
                    vals[slots.index(l[2])] = f.nodes[l[0]]["args"][0] if f.nodes[l[0]]["args"] else 0.0
                    links.remove(l)
            args = strs + [float(v) for v in vals] + nums[len(slots):]
        ins = sorted((l[2], f.outlet_of(l), l in late, l in f.block_delays, h(l[0], seen + (u,))) for l in links)
        memo[u] = repr((n["type"], args, ins))
        return memo[u]
    return sorted(h(u) for u in f.nodes if f.nodes[u]["type"] != const)


def text_changes(g, text, keys):
    """True als de tekst iets anders doet dan de graph (een lus door een subpatch zonder vertraging kan niet als tekst:
    de tekst geeft daar een sample vertraging)."""
    try:
        g2 = text_to_graph(text, g, keys).graph
    except TextError:
        return True
    return graph_shape(g2) != graph_shape(g)


# ---- boxtekst in de notatie van de tekst (voor boxes met meerdere nodes op een regel) ----------------------------------------
# clip(, 0, 1): een lege plek is een open ingang (pin), net als alles wat aan het einde ontbreekt; een naam zonder haakjes is
# het object met al zijn ingangen open (clip, +, dsy.svf). Een uitgang (dac, midi.ccout, ...) zonder =: dac(3) = de eerste
# ingang is de pin, zoals dac(3) = x in de tekst. Een gewone box (een node) gebruikt de gewone notatie (clip 0 1).


def _box_sink(spec):
    return spec["name"] in SINKS and not spec["strs"] and spec["kind"] != "port"


OUT_NAME = re.compile(r"out\((\d+)\)$")       # out(n) gelezen in een box: intern een naam


def _box_program(t, loopvars):
    """Leest de tekst van een box: een of meer regels, elk ("bare", None, e) (de volgende vrije uitgang), ("name", naam, e)
    (een naam in de box) of ("out", k, e) (out(k) = e). Een naam zonder haakjes in een argument wordt een aanroep met alle
    ingangen open (change -> change()); andere namen mogen alleen als ze in de box een waarde krijgen, of een loopvariabele
    zijn. out(n) rechts van = leest wat er naar uitgang n gaat. Gooit TextError."""
    p = Parser(t)
    prog = []
    while True:
        while p.peek()[0] == "nl":
            p.next()
        if p.peek()[0] == "end":
            break
        line = p.peek()[2]
        e = p.expr()
        if p.at("="):
            p.next()
            v = p.expr()
            if isinstance(e, Name) and "." not in e.name:
                if e.name in KEYWORDS or e.name in PREFIXES or e.name in loopvars:
                    raise TextError(f"'{e.name}' kan geen naam zijn", line)
                prog.append(("name", e.name, v))
            elif isinstance(e, Call) and e.fn.lower() == "out" and len(e.args) == 1 and isinstance(e.args[0], Num) \
                    and e.args[0].v == int(e.args[0].v) and e.args[0].v >= 0 and not e.named:
                prog.append(("out", int(e.args[0].v), v))
            else:
                raise TextError("links van = staat een naam of out(n)", line)
        else:
            prog.append(("bare", None, e))
        if p.peek()[0] not in ("nl", "end"):
            if len(prog) == 1 and prog[0][0] == "bare" and isinstance(e, Name):
                raise TextError(f"schrijf de argumenten tussen haakjes met komma's, bijv. {e.name}(, 0, 1)", line)
            raise TextError(f"na de expressie staat nog '{p.peek()[1]}'", line)
    if not prog:
        raise TextError("lege tekst", 1)
    if len(prog) == 1 and prog[0][0] == "bare" and isinstance(prog[0][2], Name) and prog[0][2].name not in loopvars:
        import difflib
        nm = prog[0][2].name
        close = difflib.get_close_matches(nm.lower(), [k for k in LOOKUP if k.isidentifier() or "." in k], n=3, cutoff=0.5)
        raise TextError(f"onbekende node '{nm}'" + (f" - bedoel je: {', '.join(close)}?" if close else ""), 1)
    names = {tg for kind, tg, _e in prog if kind == "name"}
    seen = [n for kind, n, _e in prog if kind == "name"]
    dup = next((n for n in seen if seen.count(n) > 1), None)
    if dup is not None:
        raise TextError(f"'{dup}' krijgt twee keer een waarde", 1)

    def calls(x):
        if isinstance(x, Name) and (x.name in loopvars or x.name in names):
            return x
        if isinstance(x, Call) and x.fn.lower() == "in":             # in(n): deze plek is ingang n (een lege plek telt door)
            if len(x.args) != 1 or not isinstance(x.args[0], Num) or x.args[0].v != int(x.args[0].v) or x.args[0].v < 0 or x.named:
                raise TextError("in(n): n is het nummer van de ingang (0, 1, ...)", x.line)
            return x
        if isinstance(x, Call) and x.fn.lower() == "out":            # out(n) lezen: wat er naar uitgang n gaat
            if len(x.args) != 1 or not isinstance(x.args[0], Num) or x.args[0].v != int(x.args[0].v) or x.args[0].v < 0 or x.named:
                raise TextError("out(n): n is het nummer van de uitgang (0, 1, ...)", x.line)
            return Name(f"out({int(x.args[0].v)})", x.line)
        if isinstance(x, Name) and x.name.lower() in FUNCS:
            return Call(x.name, [], {}, x.line)
        if isinstance(x, Name):
            if loopvars:
                raise TextError(f"'{x.name}' is geen getal (loopvariabele: {', '.join(loopvars)})", x.line)
            raise TextError(f"'{x.name}': geen namen van buiten in een box; laat de plek leeg, dan komt er een pin voor een draad",
                            x.line)
        if isinstance(x, Call):
            return Call(x.fn, [None if a is None else calls(a) for a in x.args], {k: calls(v) for k, v in x.named.items()}, x.line)
        if isinstance(x, Op):
            return Op(x.op, [calls(o) for o in x.operands], x.line)
        if isinstance(x, Member):
            return Member(calls(x.base), x.attr, x.line)
        return x
    return [(kind, tg, calls(e)) for kind, tg, e in prog]


def program_text(prog):
    """De tekst van een box uit _box_program (de vaste schrijfwijze, een regel per opdracht)."""
    lines = []
    for kind, tg, e in prog:
        lines.append(print_expr(e) if kind == "bare" else f"{tg} = {print_expr(e)}" if kind == "name"
                     else f"out({tg}) = {print_expr(e)}")
    return "\n".join(lines)


def box_from_text(text, loopvars=()):
    """Boxtekst met haakjes -> (node-spec, args). Is het een node, dan die node (met lege plekken als None); zijn het er
    meer, dan een expressiebox (EXPR, [expressie]) waarvan expr_graph de inhoud maakt. loopvars: de loopvariabelen op
    deze plek (in een loop-box). Gooit TextError."""
    t = text.strip()
    if not t:
        raise TextError("lege tekst", 1)
    sp = LOOKUP.get(t.lower())
    if sp is not None and not sp.get("internal") and sp["kind"] != "expr":   # een naam zonder haakjes: alle ingangen open
        return sp, []
    prog = _box_program(t, loopvars)
    if len(prog) > 1 or prog[0][0] != "bare":                  # meerdere regels of out(n)/naam =: altijd een expressiebox
        expr_graph(t, loopvars)
        return EXPR, [program_text(prog)]
    e = prog[0][2]
    one = e
    if isinstance(e, Call):
        spec = FUNCS.get(e.fn.lower())
        if spec is not None and _box_sink(spec):
            one = Call(e.fn, [None] + e.args, e.named, e.line)  # dac(3): de eerste ingang is de pin
    nested = isinstance(e, Member) or any(isinstance(c, (Call, Op, Member)) for _k, c in children(e))
    b = _Builder(_Shared(None, None, {}), None)
    b.loopvars = list(loopvars)
    try:
        v = b.value(one)
    except TextError:
        if not nested:
            raise                                            # een node: zijn eigen melding
        v = ("expr",)
    if v[0] in ("lit", "sym"):
        return LOOKUP["const"], [b.num(v)]
    if v[0] == "node" and len(b.g.nodes) == 1 and not b.wires:
        n = b.g.nodes[v[1]]
        return TYPES[n["type"]], list(n["args"])
    expr_graph(t, loopvars)                                  # meerdere nodes: controleren
    return EXPR, [print_expr(e)]


EXPR_NOT = ("sub", "port", "loop", "comment", "virtual", "expr")


def expr_ok(spec):
    """Mag deze node in een expressiebox?"""
    return not (spec.get("widget") or spec.get("viewer") or spec["kind"] in EXPR_NOT or mc_role(spec) or spec["name"] in SINKS or spec is SYSEX_TEXT
                or spec.get("internal"))


class _Ext(Node):
    """Een plek in een expressiebox die een draad van buiten krijgt (een naam, een bedieningsbox, een subpatch, ...)."""
    def __init__(self, e):
        self.e, self.line = e, e.line


def _pin_args(x, spec):
    """(argumenten van aanroep x aangevuld tot al zijn ingangen, de plekken die een pin zijn): een lege plek of een _Ext op een
    ingang (niet op een tekstargument, een ingang bij naam of een getal achter de ingangen). Zelfde volgorde als expr_graph."""
    nstr = 0
    while nstr < len(x.args) and isinstance(x.args[nstr], Str):
        nstr += 1
    n_in = 0 if spec.get("hidden_inputs") else len(spec["inputs"])
    if spec["cname"] == "GATE" and nstr < len(x.args):       # selector n: alleen de n signaal-ingangen zijn pinnen (niet de rest)
        n_arg = x.args[nstr]
        n_in = 2 + min(8, max(1, int(n_arg.v))) if isinstance(n_arg, Num) else n_in
    named = {i for i, inp in enumerate(spec["inputs"]) if inp["name"] in x.named}
    args = list(x.args) + [None] * max(0, nstr + n_in - len(x.args))
    pins = {i for i, a in enumerate(args) if (a is None or isinstance(a, _Ext)) and 0 <= i - nstr < n_in and i - nstr not in named}
    return args, pins


def _pin_order(e):
    """Wat er op elke pin van een expressiebox staat, op volgorde: None (open) of een _Ext."""
    out = []

    def walk(x):
        if isinstance(x, Call):
            args, pins = _pin_args(x, FUNCS[x.fn.lower()])
            for i, a in enumerate(args):
                if i in pins:
                    out.append(a)
                elif a is not None:
                    walk(a)
            for v in x.named.values():
                walk(v)
        elif isinstance(x, Op):
            for o in x.operands:
                walk(o)
        elif isinstance(x, Member):
            walk(x.base)
    walk(e)
    return out


def _strip_ext(x):
    """Dezelfde expressie met elke _Ext als lege plek (om te printen)."""
    if isinstance(x, _Ext):
        return None
    if isinstance(x, Call):
        return Call(x.fn, [None if a is None else _strip_ext(a) for a in x.args], {k: _strip_ext(v) for k, v in x.named.items()}, x.line)
    if isinstance(x, Op):
        return Op(x.op, [_strip_ext(o) for o in x.operands], x.line)
    if isinstance(x, Member):
        return Member(_strip_ext(x.base), x.attr, x.line)
    return x


def expr_graph(text, loopvars=()):
    """De inhoud van een expressiebox: de nodes van de regels, een inlet per lege plek (van links naar rechts en van boven
    naar onder, ook de ingangen die aan het einde van een aanroep ontbreken) en de outlets: out(k) = x gaat naar uitgang k,
    een regel zonder = naar de volgende vrije uitgang(en) (alle uitgangen van zijn buitenste aanroep). Een naam (x = ...)
    blijft in de box; out(n) rechts van = leest wat er naar uitgang n gaat. Zelfde tekst -> zelfde graph (zelfde uid's), zodat de MCU zijn
    objecten houdt. Gooit TextError."""
    prog = _box_program(text.strip(), loopvars)
    count = [0]
    forced = set()                                       # ingangen die in(n) zelf kiest: een lege plek slaat ze over

    def walk_in(x):
        if isinstance(x, Call) and x.fn.lower() == "in":
            forced.add(int(x.args[0].v))
        for _k, c in children(x):
            walk_in(c)
    for _kind, _tg, e in prog:
        walk_in(e)

    def fill(x):
        if isinstance(x, Call):
            fn = x.fn.lower()
            if fn == "in":
                return x
            if fn in ("out", "blk"):
                raise TextError(f"{fn}(...) kan niet in een box", x.line)
            spec = FUNCS.get(fn)
            if spec is None:
                raise TextError(f"onbekende functie '{x.fn}'", x.line)
            if not expr_ok(spec):
                raise TextError(f"{text_name(spec)} kan niet in een box met meerdere nodes", x.line)
            args, pins = _pin_args(x, spec)
            new = []
            for i, a in enumerate(args):
                if i in pins:
                    while count[0] in forced:
                        count[0] += 1
                    new.append(Call("in", [Num(count[0])], {}, x.line))     # een lege plek: een pin
                    count[0] += 1
                else:
                    new.append(None if a is None else fill(a))
            return Call(x.fn, new, {k: fill(v) for k, v in x.named.items()}, x.line)
        if isinstance(x, Op):
            return Op(x.op, [fill(o) for o in x.operands], x.line)
        if isinstance(x, Member):
            return Member(fill(x.base), x.attr, x.line)
        return x
    b = _Builder(_Shared(None, None, {}), None, sub="expr")
    b.loopvars = list(loopvars)
    fixed = {tg for kind, tg, _e in prog if kind == "out"}
    outs, nxt = {}, [0]

    def val(e):
        line = getattr(e, "line", 1)
        v = b.value(fill(e))
        if v[0] in ("lit", "sym"):
            v = ("node", b.make(LOOKUP["const"], [b.num(v)], None, line))
        elif v[0] == "pend":
            raise TextError(f"'{v[1]}' heeft hier (nog) geen waarde: geef het een waarde voor je het leest", line)
        elif v[0] not in ("node", "out"):
            raise TextError("geen geldige expressie voor een box", line)
        return v

    def put(j, v, line):
        if j in outs:
            raise TextError(f"uitgang {j} krijgt twee keer een waarde", line)
        outs[j] = v
        b.env[f"out({j})"] = v
    for kind, tg, e in prog:
        line = getattr(e, "line", 1)
        v = val(e)
        if kind == "name":
            b.env[tg] = v
        elif kind == "out":
            put(tg, v, line)
        else:
            n = b.g.nodes[v[1]] if v[0] == "node" else None
            k = n_outlets_of(n, TYPES[n["type"]]) if n is not None else 1
            for j, vj in enumerate([v] if k <= 1 else [("out", v[1], j) for j in range(k)]):
                while nxt[0] in fixed or nxt[0] in outs:
                    nxt[0] += 1
                put(nxt[0], vj, line)
    if not outs:
        raise TextError("de box heeft geen uitgang: schrijf een regel zonder = of out(n) = ...", 1)
    missing = [j for j in range(max(outs) + 1) if j not in outs]
    if missing:
        raise TextError(f"uitgang {missing[0]} heeft geen waarde", 1)
    for j in sorted(outs):
        b.wires.append((outs[j], b.outlet_port(j, 1), 0, 1))
    g = b.finish()
    for k, u in b.inlets.items():
        g.nodes[u]["pos"] = (20 * k, 0)
    for j, u in b.outlets.items():
        g.nodes[u]["pos"] = (20 * j, 200)
    return g


def code_subpatch(code, loopvars=()):
    """De inhoud van een subpatch uit [naam code]: dezelfde regels als een expressiebox (lege plekken en in(n) zijn de
    ingangen, regels zonder = en out(n) = de uitgangen, namen blijven binnen), maar als losse boxen met [in n] en [out n],
    netjes neergezet. Gooit TextError."""
    g = expr_graph(code, loopvars)
    inner = [u for u, n in g.nodes.items() if TYPES[n["type"]]["kind"] != "port"]
    level = {u: 0 for u in inner}
    late = set(g.analyze().broken) | set(g.fixed_delays)
    for _ in range(len(inner)):                          # laag = langste weg vanaf de ingangen (zonder terugkoppeling)
        for l in g.links:
            if l[0] in level and l[1] in level and l not in late:
                level[l[1]] = max(level[l[1]], level[l[0]] + 1)
    x_at = {}
    for u in sorted(inner, key=lambda u: (level[u], u)):
        n = g.nodes[u]
        w = 8 * len(text_name(TYPES[n["type"]]) + "".join(f" {a}" for a in n["args"])) + 30
        x = x_at.get(level[u], 20)
        n["pos"] = (x, 70 + 50 * level[u])
        x_at[level[u]] = x + max(w, 60)
    bottom = 70 + 50 * (max(level.values(), default=-1) + 1)
    for kind, y in (("inlet", 10), ("outlet", bottom)):
        for u in ports_of(g, kind):
            g.nodes[u]["pos"] = (20 + 70 * port_nr(g.nodes[u]), y)
    return g


def box_to_text(spec, args):
    """(node-spec, args) -> boxtekst, de omgekeerde van box_from_text."""
    if spec is SYSEX_TEXT:                                   # midi.sysexout("abc", , 65, ): ook een lege plek aan het eind
        return print_expr(Call(spec["name"], [Str(a) if isinstance(a, str) else (None if a is None else arg_ast(a)) for a in args]))
    if not args:
        return spec["name"]
    strs = [a for a in args if isinstance(a, str)]
    nums = [a for a in args if not isinstance(a, str)]
    ins = [None] * len(spec["inputs"])
    tail = []
    if mc_role(spec) is None:
        slots = arg_slots(spec)
        for k, a in enumerate(nums[:len(slots)]):
            ins[slots[k]] = None if a is None else arg_ast(a)
        tail = [arg_ast(a) for a in nums[len(slots):]]
    else:
        tail = [arg_ast(a) for a in nums]
    if _box_sink(spec):
        ins = ins[1:]
    parts = [Str(s) for s in strs] + ins + tail
    while parts and parts[-1] is None:
        parts.pop()
    return print_expr(Call(text_name(spec), parts))
