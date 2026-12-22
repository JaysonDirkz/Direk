"""De tekst in een box als hij meer dan een node of haakjes heeft: [wrap(adc(0) + 5, change(), )], [clip(, 0, 1)],
en de code achter de naam van een nieuwe subpatch: [echo wrap(in(0), , 100) * 0.5]. Zonder GUI.

    clip(, 0, 1)                een lege plek is een open ingang (pin), net als alles wat aan het einde ontbreekt
    change                      een naam zonder haakjes is de node met al zijn ingangen open
    wrap(, , 100)               een regel zonder = gaat naar de volgende vrije uitgang van de box
    out(1) = change(out(0))     kiest de uitgang; out(n) rechts van = leest wat er naar uitgang n gaat
    v = wrap(, , 100)           een naam die alleen in de box bestaat; lezen voor hij een waarde heeft: de vorige sample
    svf(, 440).band             een andere uitgang van een node dan de eerste

box_from_text leest een box, box_to_text schrijft hem; expr_graph maakt de nodes van een expressiebox en code_subpatch die
van een subpatch. Zelfde tekst -> zelfde graph (zelfde uid's), zodat de MCU zijn toestand houdt."""
import difflib
import math
import re

from graph import Graph, delay_late
from nodespec import (MAXCH, BANK, BANK_MAX, EXPR, GraphError, LOOKUP, LOOKUP_NODE, OLD_NOTE, SYSEX_TEXT, TYPES, arg_slots, is_expr, macro_error,
    mc_args_error, mc_role, n_outlets_of, port_nr, ports_of)


# ---- namen -----------------------------------------------------------------------------------------------------------------
DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
KEYWORDS = {"sub", "for", "in", "return", "blk", "out", "if"}      # geen naam voor een waarde in een box
PREFIXES = {"dsy", "midi", "bus"}                      # voorvoegsels van nodenamen: geen naam voor een variabele
TEXT_ALIAS = {"bus.==": "bus.eq", "?": "if"}             # nodenamen die geen geldige functienaam zijn; if(c, a, b) kiest (de if-box is iets anders)
BINARY = {"||": 2, "&&": 3, "|": 4, "^": 5, "&": 6, "==": 7, "!=": 7, "<": 8, ">": 8, "<=": 8, ">=": 8,
          "<<": 9, ">>": 9, "+": 10, "-": 10, "*": 11, "/": 11, "%": 11}
UNARY = {"-": "neg", "!": "!", "~": "~"}               # tekst -> node
P_TERNARY, P_UNARY, P_POSTFIX = 1, 12, 13
SINKS = {"dac", "bus.dac", "midi.ccout", "midi.noteout", "midi.nrpnout", "write", "outlet"}   # de eerste ingang staat niet tussen de haakjes: dac(3)
SYMOPS = {"+", "-", "*", "/", "%"}                     # rekenen met een parameter of loopvariabele geeft een argument (i + 2)
FOLD = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b,
        "/": lambda a, b: a / b, "%": lambda a, b: math.fmod(a, b)}


class TextError(Exception):
    """Fout in de tekst; `line` is het regelnummer (vanaf 1) of None, `unknown` de naam die hier niet bestaat (of None)."""
    def __init__(self, msg, line=None, unknown=None):
        super().__init__(msg)
        self.line, self.unknown = line, unknown

    def __str__(self):
        return f"regel {self.line}: {self.args[0]}" if self.line else self.args[0]


def text_name(spec):
    """De functienaam van een node in de tekst."""
    name = TEXT_ALIAS.get(spec["name"], spec["name"])
    if DOTTED.match(name):
        return name
    for a in spec["aliases"]:                          # + -> add
        if DOTTED.match(a):
            return a
    raise ValueError(f"geen tekstnaam voor {spec['name']}")


FUNCS = {k: sp for k, sp in LOOKUP.items() if DOTTED.match(k)}       # functienaam (kleine letters) -> node-spec
FUNCS.update({v: LOOKUP[k] for k, v in TEXT_ALIAS.items()})


def fmt_num(v):
    v = float(v)
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return repr(v)


# ---- syntaxboom ------------------------------------------------------------------------------------------------------------


class Node:
    line = 0


class Num(Node):
    def __init__(self, v, line=0):
        self.v, self.line = float(v), line


class Str(Node):
    def __init__(self, s, line=0):
        self.s, self.line = s, line


class Name(Node):
    def __init__(self, name, line=0):
        self.name, self.line = name, line


class Member(Node):
    """base.attr of base[index]: een uitgang van een box met meerdere uitgangen."""
    def __init__(self, base, attr, line=0):
        self.base, self.attr, self.line = base, attr, line


class Call(Node):
    def __init__(self, fn, args, named=None, line=0):
        self.fn, self.args, self.named, self.line = fn, list(args), dict(named or {}), line


class Op(Node):
    """Operator: op is een binaire operator, 'u-'/'u!'/'u~' (unair) of '?:'."""
    def __init__(self, op, operands, line=0):
        self.op, self.operands, self.line = op, list(operands), line


def children(e):
    """De deelexpressies van e."""
    if isinstance(e, Call):
        return [a for a in e.args if a is not None] + [v for _k, v in sorted(e.named.items())]
    if isinstance(e, Op):
        return list(e.operands)
    if isinstance(e, Member):
        return [e.base]
    return []


# ---- lezen: tekst -> syntaxboom --------------------------------------------------------------------------------------------
TOKEN = re.compile(r"""
    (?P<ws>[ \t\r]+) | (?P<nl>\n)
  | (?P<num>\d+(?:\.\d+)?(?:[eE][-+]?\d+)? | \.\d+(?:[eE][-+]?\d+)?)
  | (?P<str>"[^"\n]*")
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)
  | (?P<op>==|!=|<=|>=|&&|\|\||<<|>>|[-+*/%<>!&|^~?:=(),\[\].])
""", re.VERBOSE)


def tokenize(text):
    """[(soort, tekst, regel)]; een regeleinde binnen haakjes telt niet (een expressie mag doorlopen)."""
    out, line, depth, pos = [], 1, 0, 0
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise TextError(f"onbekend teken '{text[pos]}'", line)
        pos = m.end()
        kind, val = m.lastgroup, m.group()
        if kind == "nl":
            if depth == 0:
                out.append((kind, val, line))
            line += 1
        elif kind != "ws":
            if kind == "op" and val in "([":
                depth += 1
            elif kind == "op" and val in ")]":
                depth = max(0, depth - 1)
            out.append((kind, val, line))
    return out + [("end", "", line)]


class Parser:
    def __init__(self, text):
        self.toks = tokenize(text)
        self.i = 0

    def peek(self, k=0):
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def next(self):
        t = self.toks[self.i]
        self.i += 1
        return t

    def at(self, val, k=0):
        t = self.peek(k)
        return t[0] == "op" and t[1] == val

    def expect(self, val):
        t = self.next()
        if not (t[0] == "op" and t[1] == val):
            raise TextError(f"'{val}' verwacht, niet '{t[1].strip() or 'einde van de regel'}'", t[2])
        return t

    def expr(self):
        return self.ternary()

    def ternary(self):
        c = self.binary(2)
        if self.at("?"):
            t = self.next()
            a = self.expr()
            self.expect(":")
            b = self.ternary()
            return Op("?:", [c, a, b], t[2])
        return c

    def binary(self, prec):
        if prec > 11:
            return self.unary()
        left = self.binary(prec + 1)
        while True:
            t = self.peek()
            if t[0] == "op" and BINARY.get(t[1]) == prec:
                self.next()
                right = self.binary(prec + 1)
                left = Op(t[1], [left, right], t[2])
            else:
                return left

    def unary(self):
        t = self.peek()
        if t[0] == "op" and t[1] in UNARY:
            self.next()
            e = self.unary()
            if t[1] == "-" and isinstance(e, Num):
                return Num(-e.v, t[2])                    # een negatief getal
            return Op("u" + t[1], [e], t[2])
        return self.postfix()

    def postfix(self):
        e = self.primary()
        while True:
            t = self.peek()
            if t[0] == "op" and t[1] == ".":
                self.next()
                n = self.next()
                if n[0] != "name" or "." in n[1]:
                    raise TextError("naam van een uitgang verwacht na de punt", n[2])
                e = Member(e, n[1], t[2])
            elif t[0] == "op" and t[1] == "[":
                self.next()
                n = self.next()
                if n[0] != "num" or float(n[1]) != int(float(n[1])):
                    raise TextError("nummer van een uitgang verwacht tussen [ ]", n[2])
                self.expect("]")
                e = Member(e, int(float(n[1])), t[2])
            else:
                return e

    def primary(self):
        t = self.next()
        kind, val, line = t
        if kind == "num":
            return Num(float(val), line)
        if kind == "str":
            return Str(val[1:-1], line)
        if kind == "op" and val == "(":
            e = self.expr()
            self.expect(")")
            return e
        if kind == "name":
            if self.at("("):
                return self.call(val, line)
            if "." in val:                                 # f.band: een uitgang van naam f
                parts = val.split(".")
                e = Name(parts[0], line)
                for p in parts[1:]:
                    e = Member(e, p, line)
                return e
            return Name(val, line)
        raise TextError(f"onverwacht '{val.strip() or 'einde van de regel'}'", line)

    def call(self, fn, line):
        self.expect("(")
        args, named = [], {}
        if self.at(")"):
            self.next()
            return Call(fn, args, named, line)
        while True:
            if self.at(",") or self.at(")"):
                args.append(None)                          # open ingang
            elif self.peek()[0] == "name" and self.at(":", 1):
                n = self.next()[1]
                self.next()
                if n in named:
                    raise TextError(f"'{n}' staat er twee keer", line)
                named[n] = self.expr()
            else:
                if named:
                    raise TextError("na een ingang bij naam (naam: waarde) komen alleen nog ingangen bij naam", line)
                args.append(self.expr())
            if self.at(","):
                self.next()
                continue
            self.expect(")")
            break
        while args and args[-1] is None and fn.lower() != "midi.sysexout":   # midi.sysexout("abc", ): de lege plek is een ingang
            args.pop()
        return Call(fn, args, named, line)


# ---- schrijven: syntaxboom -> tekst ----------------------------------------------------------------------------------------


def prec_of(e):
    if isinstance(e, Op):
        if e.op == "?:":
            return P_TERNARY
        if e.op.startswith("u"):
            return P_UNARY
        return BINARY[e.op]
    if isinstance(e, Num) and e.v < 0:
        return P_UNARY
    return P_POSTFIX


def print_expr(e, need=0):
    s = _print(e)
    return f"({s})" if prec_of(e) < need else s


def _print(e):
    if isinstance(e, Num):
        return fmt_num(e.v)
    if isinstance(e, Str):
        return f'"{e.s}"'
    if isinstance(e, Name):
        return e.name
    if isinstance(e, Member):
        b = print_expr(e.base, P_POSTFIX)
        return f"{b}[{e.attr}]" if isinstance(e.attr, int) else f"{b}.{e.attr}"
    if isinstance(e, Call):
        parts = ["" if a is None else print_expr(a) for a in e.args]
        parts += [f"{k}: {print_expr(v)}" for k, v in e.named.items()]
        return f"{e.fn}({', '.join(parts)})"
    if isinstance(e, Op):
        if e.op == "?:":
            c, a, b = e.operands
            return f"{print_expr(c, P_TERNARY + 1)} ? {print_expr(a)} : {print_expr(b, P_TERNARY)}"
        if e.op.startswith("u"):
            return f"{e.op[1]}{print_expr(e.operands[0], P_UNARY)}"
        p = BINARY[e.op]
        a, b = e.operands
        return f"{print_expr(a, p)} {e.op} {print_expr(b, p + 1)}"
    raise TypeError(e)


def arg_ast(a):
    """Een argument als expressie: een getal, of een uitdrukking (i + 2)."""
    if is_expr(a):
        return Parser(a["expr"]).expr()
    return Num(a)


# ---- syntaxboom -> nodes ---------------------------------------------------------------------------------------------------


class _Builder:
    """Bouwt een graph uit expressies. ports: in(n) mag (een expressiebox of de code van een subpatch)."""
    def __init__(self, loopvars=(), ports=False):
        self.g = Graph()
        self.ports = ports
        self.loopvars = list(loopvars)       # de parameters en loopvariabelen hier: vaste getallen
        self.env = {}                        # naam in de box -> waarde (zie value)
        self.wires = []                      # (bron-waarde, doel-uid, ingang, regel)
        self.inlets, self.outlets = {}, {}   # nummer -> uid
        self.lines = {}                      # uid -> regel (voor foutmeldingen)

    def make(self, spec, args, line):
        uid = self.g._next_uid
        self.g._next_uid += 1
        self.g.nodes[uid] = {"type": spec["id"], "args": list(args), "pos": (0, 0)}
        self.lines[uid] = line
        return uid

    def inlet(self, k, line):
        if k not in self.inlets:
            for j in range(k + 1):
                if j not in self.inlets:
                    self.inlets[j] = self.make(LOOKUP["inlet"], [float(j)], line)
        return self.inlets[k]

    def outlet_port(self, k, line):
        self.outlets[k] = self.make(LOOKUP["outlet"], [float(k)], line)
        return self.outlets[k]

    def value(self, e):
        """("lit", v) | ("str", s) | ("node", uid) | ("out", uid, uitgang) | ("pend", naam, attr) (nog geen waarde)
        | ("sym", expressie) (rekenen met parameters en loopvariabelen: een argument)."""
        if isinstance(e, Num):
            return ("lit", e.v)
        if isinstance(e, Str):
            return ("str", e.s)
        if isinstance(e, Name):
            if e.name in self.loopvars:                    # parameter of loopvariabele: een vast getal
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
            if e.fn.lower() == "in":
                if not self.ports:
                    raise TextError("in(n) kan alleen in een box met meerdere nodes of de code van een subpatch", e.line)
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
        names = [o["name"] for o in spec["outs"]]
        if attr not in names:
            known = [x for x in names if x]
            raise TextError(f"{self.fn_name(n)} heeft geen uitgang '{attr}'" + (f" (wel: {', '.join(known)})" if known else ""), line)
        return names.index(attr)

    @staticmethod
    def fn_name(n):
        return text_name(TYPES[n["type"]])

    def call(self, e):
        fn = e.fn.lower()
        if fn in ("in", "out", "blk"):
            raise TextError(f"{fn}(...) kan hier niet", e.line)
        spec = FUNCS.get(fn)
        if spec is None:
            raise TextError(f"onbekende functie '{e.fn}'", e.line)
        if spec["name"] in OLD_NOTE:                         # midi.gate/pitch/vel: nu een uitgang van midi.note
            raise TextError(f"{spec['name']} is nu uitgang {OLD_NOTE[spec['name']] + 1} van midi.note", e.line)
        pairs = [(a, None if a is None else self.value(a)) for a in e.args]
        named = {k: (v, self.value(v)) for k, v in e.named.items()}
        return self.node_from(spec, pairs, named, e)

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
        uid = self.make(spec, args, line)
        for i, ex, v in wires:
            self.wires.append((v, uid, i, ex.line if ex is not None else line))
        return uid

    def node_from(self, spec, pairs, named, e):
        line = e.line
        kind, role = spec["kind"], mc_role(spec)
        tn = text_name(spec)
        if kind in ("sub", "port"):
            raise TextError(f"{tn} kan niet in een expressie", line)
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
                raise TextError(f"bus.join: 1 t/m {MAXCH} ingangen", line)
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
                raise TextError("bus.join: alleen ingangen", line)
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
        uid = self.make(spec, args, line)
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
            cu = self.make(LOOKUP["const"], [val], ex.line)
            self.wires.append((("node", cu), uid, i, ex.line))
        for i, (ex, v) in enumerate(ins):
            if v is not None and v[0] not in ("lit", "str", "sym"):
                self.wires.append((v, uid, i, ex.line if ex is not None else line))
        return uid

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
        todo = [(self.resolve(v, line), dst, slot, line) for v, dst, slot, line in self.wires]
        # vooruitverwijzingen als laatste: de analyse breekt een lus op de laatst gemaakte draad
        for (src, outlet, fwd), dst, slot, line in sorted(todo, key=lambda t: t[0][2]):
            try:
                g.connect(src, dst, slot, outlet)
            except GraphError as e:
                raise TextError(str(e), line)
            if fwd:
                forward.add((src, dst, slot))
        kind = {u: TYPES[n["type"]]["kind"] for u, n in g.nodes.items()}
        want = {l for l in forward if kind[l[0]] in ("op", "mc") and kind[l[1]] in ("op", "mc") and not delay_late(g, l)}
        edge = {l for l in forward if "port" in (kind[l[0]], kind[l[1]])}
        try:
            g.fixed_delays = set()
            if set(g.analyze().broken) != want:
                g.fixed_delays = set(want)
                if set(g.analyze().broken) != want:
                    raise TextError("de volgorde van de regels geeft een lus die niet klopt")
        except GraphError as e:
            raise TextError(str(e), self.lines.get(e.uid))
        g.fixed_delays |= edge                              # de analyse van de platte graph ziet ze (flatten)
        return g


# ---- de tekst van een box --------------------------------------------------------------------------------------------------


def _box_sink(spec):
    return spec["name"] in SINKS and not spec["strs"] and spec["kind"] != "port"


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
                raise TextError(f"'{x.name}' is geen getal (namen hier: {', '.join(loopvars)})", x.line, x.name)
            raise TextError(f"'{x.name}': geen namen van buiten in een box; laat de plek leeg, dan komt er een pin voor een draad",
                            x.line, x.name)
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
    nested = isinstance(e, Member) or any(isinstance(c, (Call, Op, Member)) for c in children(e))
    b = _Builder(loopvars)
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


EXPR_NOT = ("sub", "port", "loop", "if", "comment", "virtual", "expr")


def expr_ok(spec):
    """Mag deze node in een expressiebox?"""
    return not (spec.get("widget") or spec.get("grid") or spec.get("viewer") or spec["kind"] in EXPR_NOT or mc_role(spec) or spec["name"] in SINKS or spec is SYSEX_TEXT
                or spec.get("internal"))


def _pin_args(x, spec):
    """(argumenten van aanroep x aangevuld tot al zijn ingangen, de plekken die een pin zijn): een lege plek op een ingang
    (niet op een tekstargument, een ingang bij naam of een getal achter de ingangen)."""
    nstr = 0
    while nstr < len(x.args) and isinstance(x.args[nstr], Str):
        nstr += 1
    n_in = 0 if spec.get("hidden_inputs") else len(spec["inputs"])
    named = {i for i, inp in enumerate(spec["inputs"]) if inp["name"] in x.named}
    args = list(x.args) + [None] * max(0, nstr + n_in - len(x.args))
    pins = {i for i, a in enumerate(args) if a is None and 0 <= i - nstr < n_in and i - nstr not in named}
    return args, pins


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
        for c in children(x):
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
    b = _Builder(loopvars, ports=True)
    fixed = {tg for kind, tg, _e in prog if kind == "out"}
    outs, nxt = {}, [0]

    def val(e):
        line = getattr(e, "line", 1)
        v = b.value(fill(e))
        if v[0] in ("lit", "sym"):
            v = ("node", b.make(LOOKUP["const"], [b.num(v)], line))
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
