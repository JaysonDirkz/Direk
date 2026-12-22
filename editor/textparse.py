"""Code editor, de taal zelf: tokenizer, parser (tekst naar een boom van Node's), printer (boom naar tekst) en wat
een stuk van de boom leest en toewijst (reads, assigns, ...). Zie textmode.py voor de taal."""
import math
import re

from compiler import LOOKUP, TYPES, is_expr, ports_of


# ---- namen ---------------------------------------------------------------------------------------------------------------
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")


KEYWORDS = {"sub", "for", "in", "return", "blk", "out", "if"}


PREFIXES = {"dsy", "midi", "mc"}                       # voorvoegsels van nodenamen: geen naam voor een variabele


TEXT_ALIAS = {"mc.==": "mc.eq"}                        # nodenamen die geen geldige functienaam zijn


BINARY = {"||": 2, "&&": 3, "|": 4, "^": 5, "&": 6, "==": 7, "!=": 7, "<": 8, ">": 8, "<=": 8, ">=": 8,
          "<<": 9, ">>": 9, "+": 10, "-": 10, "*": 11, "/": 11, "%": 11}


UNARY = {"-": "neg", "!": "!", "~": "~"}               # tekst -> node


UNARY_OF = {v: k for k, v in UNARY.items()}            # node -> tekst


P_TERNARY, P_UNARY, P_POSTFIX = 1, 12, 13


SINKS = {"dac", "mc.dac", "midi.ccout", "midi.noteout", "midi.nrpnout", "write", "outlet"}   # schrijft de tekst als dac(0) = x


SYMOPS = {"+", "-", "*", "/", "%"}                  # rekenen met een loopvariabele geeft een argument (i + 2)


FOLD = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b,
        "/": lambda a, b: a / b, "%": lambda a, b: math.fmod(a, b)}


class TextError(Exception):
    """Fout in de tekst; `line` is het regelnummer (vanaf 1) of None."""
    def __init__(self, msg, line=None):
        super().__init__(msg)
        self.line = line

    def __str__(self):
        return f"regel {self.line}: {self.args[0]}" if self.line else self.args[0]


def text_name(spec):
    """De functienaam van een node in de tekst."""
    name = TEXT_ALIAS.get(spec["name"], spec["name"])
    if DOTTED.match(name):
        return name
    for a in spec["aliases"]:                          # + -> add, ? -> if
        if DOTTED.match(a):
            return a
    raise ValueError(f"geen tekstnaam voor {spec['name']}")


FUNCS = {}                                             # functienaam (kleine letters) -> node-spec


for _k, _sp in LOOKUP.items():
    if DOTTED.match(_k):
        FUNCS[_k] = _sp


for _k, _v in TEXT_ALIAS.items():
    FUNCS[_v] = LOOKUP[_k]


def fmt_num(v):
    v = float(v)
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return repr(v)


# ---- syntaxboom ------------------------------------------------------------------------------------------------------------
class Node:
    line = 0
    key = None
    uid = None             # alleen in de boom van de generator: de box waar dit stuk uit komt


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


class Assign(Node):
    def __init__(self, targets, expr, line=0):
        self.targets, self.expr, self.line = list(targets), expr, line


class Param(Assign):
    """param fb = 0.5: een parameterbox; de naam is overal (ook in subs) een vast getal."""
    def __init__(self, name, expr, line=0):
        super().__init__([name], expr, line)
        self.name = name


class Multi(Node):
    """a, b: een lijst van waarden (alleen rechts van dac(0, 1) = a, b)."""
    def __init__(self, items, line=0):
        self.items, self.line = items, line


class Sink(Node):
    """F(...) = expr: de expressie gaat naar de eerste ingang van F."""
    def __init__(self, call, expr, line=0):
        self.call, self.expr, self.line = call, expr, line


class Bare(Node):
    def __init__(self, call, line=0):
        self.call, self.line = call, line


class Comment(Node):
    """// tekst: een commentaarbox in de nodes."""
    def __init__(self, text, line=0):
        self.text, self.line = text, line


class Return(Node):
    """return a, , c: de uitgangen van een sub (een lege plek laat die uitgang open)."""
    def __init__(self, exprs, line=0):
        self.exprs, self.line = list(exprs), line


class For(Node):
    """for i in a..b { ... }: een loop-box; i loopt van a tot (zonder) b."""
    def __init__(self, var, lo, hi, body, line=0):
        self.var, self.lo, self.hi, self.body, self.line = var, lo, hi, list(body), line


class SubDef(Node):
    """sub naam(a, b) { ... }: een subpatch; de parameters zijn de inlets, return (of out(n) = x) de outlets."""
    def __init__(self, name, params, body, line=0):
        self.name, self.params, self.body, self.line = name, list(params), list(body), line


def children(e):
    """De deelexpressies van e, met hun plek (voor de sleutels)."""
    if isinstance(e, Call):
        out = [(i, a) for i, a in enumerate(e.args) if a is not None]
        out += [(f"={k}", v) for k, v in sorted(e.named.items())]
        return out
    if isinstance(e, Op):
        return list(enumerate(e.operands))
    if isinstance(e, Member):
        return [("m", e.base)]
    if isinstance(e, Multi):
        return list(enumerate(e.items))
    return []


def assign_keys(stmts, prefix=()):
    """Geeft elke regel en elk stuk expressie een sleutel. Parser en generator gebruiken dezelfde regels, zodat een box na
    heen en weer schakelen dezelfde sleutel heeft. Regels in een sub krijgen ("sub", naam) ervoor."""
    seen = {}
    for st in stmts:
        if isinstance(st, SubDef):
            st.key = ("sub", st.name)
            assign_keys(st.body, ("sub", st.name))
            continue
        if isinstance(st, For):
            base = prefix + ("for", st.var)
            n = seen.get(base, 0)
            seen[base] = n + 1
            st.key = base + (n,)
            assign_keys(st.body, st.key)
            continue
        if isinstance(st, Comment):
            base = prefix + ("//", st.text)
            n = seen.get(base, 0)
            seen[base] = n + 1
            st.key = base + (n,)
            continue
        if isinstance(st, Return):
            base = prefix + ("ret",)
            exprs = list(st.exprs)
        elif isinstance(st, Assign):
            base = prefix + ("=", ",".join(t or "" for t in st.targets))
            exprs = [st.expr]
        elif isinstance(st, Sink):
            base = prefix + ("<-", print_expr(st.call))
            exprs = [st.call, st.expr]
        else:
            base = prefix + ("()", print_expr(st.call))
            exprs = [st.call]
        n = seen.get(base, 0)
        seen[base] = n + 1
        st.key = base + (n,)

        def walk(e, path):
            e.key = (st.key, path)
            for k, c in children(e):
                walk(c, path + (k,))
        for i, e in enumerate(exprs):
            if e is not None:
                walk(e, (i,) if isinstance(st, (Sink, Return)) else ())


# ---- lezen: tekst -> syntaxboom ----------------------------------------------------------------------------------------------
TOKEN = re.compile(r"""
    (?P<ws>[ \t\r]+) | (?P<comment>//[^\n]*) | (?P<nl>\n)
  | (?P<rate>@[ \t]*(?:block|sample)\b)
  | (?P<pos>@[ \t]*\([ \t]*-?\d+(?:\.\d+)?[ \t]*,[ \t]*-?\d+(?:\.\d+)?[ \t]*\))
  | (?P<num>\d+(?:\.\d+)?(?:[eE][-+]?\d+)? | \.\d+(?:[eE][-+]?\d+)?)
  | (?P<str>"[^"\n]*")
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)
  | (?P<op>\.\.|==|!=|<=|>=|&&|\|\||<<|>>|[-+*/%<>!&|^~?:=(),\[\]{}.])
""", re.VERBOSE)


PLACE_W = len("@(000, 000)")                    # zo breed is de kolom met @(x, y) minstens (zie add_places)


POS_TAIL = re.compile(r"\s*@\s*\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)\s*$")


def _pos_of(val):
    m = POS_TAIL.search(val)
    return (float(m.group(1)), float(m.group(2))) if m else None


def tokenize_pos(text):
    """(tokens, {regel van een opdracht: (x, y)}, {regel van commentaar: (x, y)}, {regel van een opdracht: rate}): @(x, y)
    vooraan een regel (zo schrijft graph_to_text hem, in een kolom) of aan het einde is de plek van de box van die regel; hij
    komt niet in de tokens. @(x, y) vooraan een regel zonder opdracht of commentaar telt niet. @block / @sample aan het einde
    van een regel forceert de rate van de box(en) die de regel maakt."""
    out, line, depth, pos = [], 1, 0, 0
    start = 0                                          # waar de lopende opdracht begint in out
    places, cplaces, rates = {}, {}, {}
    after_rate = None                                  # na @block/@sample mag alleen nog @(x, y), commentaar of het einde
    cur = None                                         # de regel waar de lopende opdracht begint
    after_pos = None                                   # na @(x, y) mag alleen nog commentaar of het einde van de regel
    lead = None                                        # @(x, y) vooraan de regel: voor wat er op de regel begint
    line_tok = False                                   # staat er al iets (behalve @(x, y)) op deze regel?
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise TextError(f"onbekend teken '{text[pos]}'", line)
        pos = m.end()
        kind, val = m.lastgroup, m.group()
        if kind == "ws":
            continue
        if after_pos is not None and kind not in ("comment", "nl"):
            raise TextError("@(x, y) hoort vooraan of aan het einde van de regel", line)
        if after_rate is not None and kind not in ("comment", "nl", "pos"):
            raise TextError("een regel heeft hooguit een rate (@block of @sample)" if kind == "rate"
                            else "@block en @sample horen aan het einde van de regel", line)
        if kind == "rate":
            if cur is None or depth or not line_tok:
                raise TextError(f"{val.replace(' ', '')} hoort aan het einde van een regel met een opdracht", line)
            if cur in rates:
                raise TextError("een regel heeft hooguit een rate (@block of @sample)", line)
            rates[cur] = "block" if val.endswith("block") else "sample"
            after_rate = line
            continue
        if kind == "pos" and not line_tok and lead is None and depth == 0:
            lead = _pos_of(val)
            continue
        if kind == "pos":
            if cur is None or depth:
                raise TextError("@(x, y) hoort vooraan of aan het einde van een regel met een opdracht", line)
            places[cur] = _pos_of(val)
            after_pos = line
            continue
        if kind == "comment":                          # commentaar achter een opdracht komt er als eigen regel boven
            p = _pos_of(val)
            if p is not None:
                val = val[:POS_TAIL.search(val).start()]
                cplaces[line] = p
            elif lead is not None and not line_tok:
                cplaces[line] = lead
            lead, line_tok = None, True
            c = ("comment", val[2:].strip(), line)
            if len(out) > start:
                out[start:start] = [c, ("nl", "\n", line)]
            else:
                out.append(c)
            continue
        if kind == "nl":
            if depth == 0 and out and out[-1][0] != "nl":
                out.append(("nl", "\n", line))
            if depth == 0:
                start, cur = len(out), None
            line, after_pos, lead, line_tok, after_rate = line + 1, None, None, False, None
            continue
        if len(out) == start and cur is None:
            cur = line
        if lead is not None:
            if cur == line:
                places[line] = lead
            lead = None
        line_tok = True
        if kind == "op" and val in "([":
            depth += 1
        elif kind == "op" and val in ")]":
            depth = max(0, depth - 1)
        out.append((kind, val, line))
        if kind == "op" and val in "{}" and depth == 0:   # sub a(x) { en } zijn een regel op zich voor commentaar
            start = len(out)
    if out and out[-1][0] != "nl":
        out.append(("nl", "\n", line))
    out.append(("end", "", line))
    return out, places, cplaces, rates


class Parser:
    def __init__(self, text):
        self.toks, self.places, self.cplaces, self.rates = tokenize_pos(text)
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

    def program(self):
        stmts = []
        while self.peek()[0] != "end":
            if self.peek()[0] == "nl":
                self.next()
                continue
            if self.at("}"):
                raise TextError("'}' zonder sub ervoor", self.peek()[2])
            if self.peek()[0] == "name" and self.peek()[1] == "sub" and self.peek(1)[0] == "name":
                stmts.append(self.subdef())
            else:
                stmts.append(self.statement())
        return stmts

    def subdef(self):
        line = self.next()[2]
        name = self.next()[1]
        if "." in name or name in KEYWORDS or name in PREFIXES or name.lower() in FUNCS:
            raise TextError(f"'{name}' kan geen naam van een sub zijn", line)
        self.expect("(")
        params = []
        while not self.at(")"):
            t = self.next()
            if t[0] != "name" or "." in t[1] or t[1] in KEYWORDS or t[1] in PREFIXES:
                raise TextError("naam van een ingang verwacht", t[2])
            if t[1] in params:
                raise TextError(f"ingang '{t[1]}' staat er twee keer", t[2])
            params.append(t[1])
            if self.at(","):
                self.next()
            elif not self.at(")"):
                raise TextError("',' of ')' verwacht", self.peek()[2])
        self.expect(")")
        self.expect("{")
        body = []
        while True:
            t = self.peek()
            if t[0] == "end":
                raise TextError(f"sub {name}: '}}' ontbreekt", line)
            if t[0] == "nl":
                self.next()
                continue
            if self.at("}"):
                self.next()
                self.end_of_line()
                break
            if t[0] == "name" and t[1] == "sub" and self.peek(1)[0] == "name":
                raise TextError("een sub in een sub kan niet; zet hem erbuiten", t[2])
            body.append(self.statement())
        return SubDef(name, params, body, line)

    def end_of_line(self):
        if self.at("}"):                                   # het einde van een sub mag direct na een regel komen
            return
        t = self.next()
        if t[0] not in ("nl", "end"):
            raise TextError(f"onverwacht '{t[1]}' (een opdracht per regel)", t[2])

    def forloop(self):
        line = self.next()[2]
        t = self.next()
        if t[0] != "name" or "." in t[1] or t[1] in KEYWORDS or t[1] in PREFIXES:
            raise TextError("for: naam van de loopvariabele verwacht (for i in 0..8 {)", t[2])
        var = t[1]
        t = self.next()
        if not (t[0] == "name" and t[1] == "in"):
            raise TextError("for i in van..tot { verwacht", t[2])
        lo = self.expr()
        self.expect("..")
        hi = self.expr()
        self.expect("{")
        body = []
        while True:
            t = self.peek()
            if t[0] == "end":
                raise TextError("for: '}' ontbreekt", line)
            if t[0] == "nl":
                self.next()
                continue
            if self.at("}"):
                self.next()
                self.end_of_line()
                break
            if t[0] == "name" and t[1] == "sub" and self.peek(1)[0] == "name":
                raise TextError("een sub in een loop kan niet; zet hem erbuiten", t[2])
            body.append(self.statement())
        return For(var, lo, hi, body, line)

    def statement(self):
        line = self.peek()[2]
        if self.peek()[0] == "name" and self.peek()[1] == "for":
            return self.forloop()
        if self.peek()[0] == "comment":
            t = self.next()
            self.end_of_line()
            return Comment(t[1], line)
        if self.peek()[0] == "name" and self.peek()[1] == "param" and self.peek(1)[0] == "name" \
                and self.peek(2)[0] == "op" and self.peek(2)[1] == "=":
            self.next()
            name = self.next()[1]
            if "." in name or name in KEYWORDS or name in PREFIXES or LOOKUP.get(name.lower()) is not None:
                raise TextError(f"'{name}' kan geen naam van een parameter zijn", line)
            self.next()
            e = self.expr()
            self.end_of_line()
            return Param(name, e, line)
        if self.peek()[0] == "name" and self.peek()[1] == "return":
            self.next()
            exprs = []
            if self.peek()[0] not in ("nl", "end") and not self.at("}"):
                while True:
                    if self.at(",") or self.peek()[0] in ("nl", "end") or self.at("}"):
                        exprs.append(None)
                    else:
                        exprs.append(self.expr())
                    if self.at(","):
                        self.next()
                        continue
                    break
            if not self.at("}"):
                self.end_of_line()
            return Return(exprs, line)
        # doelen: naam? (, naam?)* =      (een lege plek slaat een uitgang over)
        j, names, ok, want_name = 0, [], False, True
        while True:
            t = self.peek(j)
            if want_name:
                if t[0] == "name" and "." not in t[1] and not (self.peek(j + 1)[0] == "op" and self.peek(j + 1)[1] == "("):
                    names.append(t[1])
                    j, want_name = j + 1, False
                    continue
                if t[0] == "op" and t[1] == ",":
                    names.append(None)
                    j += 1
                    continue
                break
            if t[0] == "op" and t[1] == ",":
                j, want_name = j + 1, True
                continue
            if t[0] == "op" and t[1] == "=":
                ok = True
            break
        if ok:
            targets = names
            self.i += j + 1
            for n in targets:
                if n is not None and (n in KEYWORDS or n in PREFIXES):
                    raise TextError(f"'{n}' kan geen naam zijn", line)
            if all(n is None for n in targets):
                raise TextError("geef een naam voor het =-teken", line)
            e = self.expr()
            self.end_of_line()
            return Assign(targets, e, line)
        e = self.expr()
        if not isinstance(e, Call):
            raise TextError("een regel begint met een naam (x = ...) of een uitgang (dac(0) = ...)", line)
        if self.at("="):
            self.next()
            v = self.expr()
            if self.at(","):                              # dac(0, 1) = a, b: een waarde per kanaal
                vs = [v]
                while self.at(","):
                    self.next()
                    vs.append(self.expr())
                v = Multi(vs, line)
            self.end_of_line()
            return Sink(e, v, line)
        self.end_of_line()
        return Bare(e, line)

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


def parse(text):
    p = Parser(text)
    stmts = p.program()
    assign_keys(stmts)

    def place(sts):
        for st in sts:
            st.pos = None if isinstance(st, SubDef) else (p.cplaces if isinstance(st, Comment) else p.places).get(st.line)
            st.rate = None if isinstance(st, (SubDef, Comment)) else p.rates.get(st.line)
            if isinstance(st, (SubDef, For)):
                place(st.body)
    place(stmts)
    return stmts


def anchor_key(st):
    """De sleutel van de box die @(x, y) van een regel plaatst: de box die de regel maakt (bij x = a * b de *, bij
    dac(0) = x de dac); None als de regel er geen heeft."""
    if isinstance(st, (Comment, Param, For)):
        return st.key
    if isinstance(st, (Assign, Bare)):
        return (st.key, ())
    if isinstance(st, Sink):
        return (st.key, (0,))
    return None


# ---- schrijven: syntaxboom -> tekst --------------------------------------------------------------------------------------------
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
    if isinstance(e, Multi):
        return ", ".join(print_expr(x) for x in e.items)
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


def print_stmt(st, indent=""):
    if isinstance(st, SubDef):
        body = "".join(print_stmt(b, indent + "    ") + "\n" for b in st.body)
        return f"{indent}sub {st.name}({', '.join(st.params)}) {{\n{body}}}"
    if isinstance(st, Comment):
        return indent + ("// " + st.text if st.text else "//")
    rate = f" @{st.rate}" if getattr(st, "rate", None) in ("block", "sample") else ""
    if isinstance(st, For):
        body = "".join(print_stmt(b, indent + "    ") + "\n" for b in st.body)
        return f"{indent}for {st.var} in {print_expr(st.lo)}..{print_expr(st.hi)} {{{rate}\n{body}{indent}}}"
    if isinstance(st, Return):
        return indent + ("return " + ", ".join("" if e is None else print_expr(e) for e in st.exprs).strip()).rstrip()
    return indent + _print_stmt(st) + rate


def _print_stmt(st):
    if isinstance(st, Param):
        return f"param {st.name} = {print_expr(st.expr)}"
    if isinstance(st, Assign):
        return f"{', '.join(t or '' for t in st.targets).strip()} = {print_expr(st.expr)}"
    if isinstance(st, Sink):
        return f"{print_expr(st.call)} = {print_expr(st.expr)}"
    return print_expr(st.call)


def print_program(stmts):
    out = []
    for k, s in enumerate(stmts):
        out.append(print_stmt(s) + "\n")
        if isinstance(s, SubDef) and k + 1 < len(stmts):
            out.append("\n")
    return "".join(out)


# ---- welke namen een stuk tekst leest en een waarde geeft (voor de in- en uitgangen van een loop) ---------------------------
def expr_reads(e, out):
    if e is None:
        return out
    if isinstance(e, Name):
        out.append(e.name)
    elif isinstance(e, Member):
        expr_reads(e.base, out)
    elif isinstance(e, Call):
        for a in list(e.args) + list(e.named.values()):
            expr_reads(a, out)
    elif isinstance(e, Op):
        for o in e.operands:
            expr_reads(o, out)
    return out


def stmt_exprs(st):
    if isinstance(st, Assign):
        return [st.expr]
    if isinstance(st, Sink):
        return [st.call, st.expr]
    if isinstance(st, Bare):
        return [st.call]
    if isinstance(st, Return):
        return list(st.exprs)
    if isinstance(st, For):
        return [st.lo, st.hi]
    return []


def sub_params(d, outer=()):
    """De parameternamen in sub d: die van het hoofdpatch, plus elke naam die de sub leest zonder dat hij er een waarde
    krijgt (geen ingang, geen naam = ..., geen loopvariabele, geen node): de subpatch-box geeft hem (echo(x, time_ms: 6))."""
    known = set(d.params) | set(assigns(d.body)) | set(loop_vars_in(d.body))
    out = list(outer)
    for nm in reads(d.body):
        if nm not in known and nm not in out and LOOKUP.get(nm.lower()) is None:
            out.append(nm)
    return out


def loop_vars_in(stmts):
    out = []
    for st in stmts:
        if isinstance(st, For):
            out += [st.var] + loop_vars_in(st.body)
    return out


def reads(stmts):
    out = []
    for st in stmts:
        for e in stmt_exprs(st):
            expr_reads(e, out)
        if isinstance(st, For):
            out += reads(st.body)
    return out


def assigns(stmts):
    out = []
    for st in stmts:
        names = [t for t in st.targets if t] if isinstance(st, Assign) else assigns(st.body) if isinstance(st, For) else []
        out += [n for n in names if n not in out]
    return out


def first_reads(stmts, skip):
    """Namen die gelezen worden voordat ze hier een waarde krijgen (op volgorde)."""
    done, out = set(), []
    for st in stmts:
        r = []
        for e in stmt_exprs(st):
            expr_reads(e, r)
        if isinstance(st, For):
            r += first_reads(st.body, skip | {st.var})
        out += [n for n in r if n not in done and n not in skip and n not in out]
        done |= set(assigns([st]))
    return out


def out_names(n):
    """De namen van de uitgangen van een box (None = zonder naam, alleen [nummer])."""
    sp = TYPES[n["type"]]
    if sp["kind"] == "sub":
        return [n["sub"].nodes[o].get("name") for o in ports_of(n["sub"], "outlet")]
    if sp["kind"] == "expr":                             # de namen van de buitenste aanroep (bij meer dan een uitgang)
        sub, outs = n["sub"], ports_of(n["sub"], "outlet")
        srcs = {l[0] for l in sub.links if l[1] in outs}
        src = next(iter(srcs)) if len(srcs) == 1 else None
        if len(outs) > 1 and src is not None and TYPES[sub.nodes[src]["type"]]["kind"] != "port":
            return [o["name"] for o in TYPES[sub.nodes[src]["type"]]["outs"]]
        return [None] * len(outs)
    return [o["name"] for o in sp["outs"]]


def arg_ast(a):
    """Een argument als expressie: een getal, of een uitdrukking in loopvariabelen (i + 2)."""
    if is_expr(a):
        p = Parser(a["expr"])
        return p.expr()
    return Num(a)
