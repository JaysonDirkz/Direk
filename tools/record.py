#!/usr/bin/env python3
"""Neemt op wat de compiler van de editor doet, om de TypeScript-versie (web/src/core) ermee te vergelijken.

    record.py <suite> <uit.jsonl.gz>     draait test/test_<suite>.py en schrijft elke buitenste aanroep van de compiler op
    record.py rand:<seed> <uit>          willekeurige patches, boxteksten en berichten (zie rand_* hieronder)
    record.py patches:<map> <uit>        alle .direk-bestanden in een map

Elke regel is {"op", ...invoer, "out" of "err"}. Hij staat op zichzelf: bij Device staat de complete toestand van voor en van na de
aanroep. Grote stukken die vaker voorkomen staan er een keer in ({"def": nr, "v": ...}) en verder als {"$r": nr}.
web/test/compare.ts doet dezelfde aanroepen in TypeScript en vergelijkt."""
import collections
import copy
import functools
import gzip
import json
import math
import random
import runpy
import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / "editor"), str(ROOT / "test")]

BIG = 1 << 53


# ---- opschrijven -------------------------------------------------------------------------------------------------------
class Out:
    def __init__(self, path):
        self.f = gzip.open(path, "wt", encoding="utf-8", compresslevel=3)
        self.ids, self.depth, self.seen, self.count = {}, 0, set(), collections.Counter()

    def text(self, x):
        return json.dumps(plain(x), ensure_ascii=False, separators=(",", ":"))

    def ref(self, x):
        """Een groot stuk: een keer opschrijven, daarna alleen het nummer."""
        t = self.text(x)
        k = self.ids.get(t)
        if k is None:
            k = self.ids[t] = len(self.ids)
            self.f.write(f'{{"def":{k},"v":{t}}}\n')
        return {"$r": k}

    def rec(self, op, **kw):
        t = self.text(dict(op=op, **kw))
        if t not in self.seen:                         # dezelfde aanroep met hetzelfde antwoord hoeft maar een keer
            self.seen.add(t)
            self.f.write(t + "\n")
            self.count[op, kw["err"]["type"] if "err" in kw else "goed"] += 1


def plain(x):
    """Naar JSON: wat JSON (of een getal in JavaScript) niet aankan wordt {"$n": tekst}, bytes worden hex."""
    if isinstance(x, bool) or x is None or isinstance(x, str):
        return x
    if isinstance(x, int):
        return x if abs(x) < BIG else {"$n": str(x)}
    if isinstance(x, float):
        return x if math.isfinite(x) else {"$n": "nan" if x != x else "inf" if x > 0 else "-inf"}
    if isinstance(x, (bytes, bytearray)):
        return bytes(x).hex()
    if isinstance(x, dict):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, (set, frozenset)):
        return [plain(v) for v in sorted(x)]
    return [plain(v) for v in x]


OUT = None


def pairs(d):
    return [[k, v] for k, v in sorted(d.items())]


def graph(g):
    """Het model zelf (to_dict laat weg wat alleen tijdens het draaien bestaat)."""
    nodes = []
    for u, n in g.nodes.items():
        m = {k: v for k, v in n.items() if k != "sub"}
        if n.get("sub") is not None:
            m["sub"] = graph(n["sub"])
        nodes.append([u, m])
    return {"nodes": nodes, "links": g.links, "fixed": g.fixed_delays, "block": g.block_delays,
            "outlets": [[*l, o] for l, o in sorted(g.outlets.items())], "next": g._next_uid}


def spans(cells):
    out = []
    for c in sorted(cells):
        if out and out[-1][1] == c:
            out[-1][1] = c + 1
        else:
            out.append([c, c + 1])
    return out


def state(s):
    return {"out": [[u, *v] for u, v in sorted(s.out.items())], "chs": [[u, v] for u, v in sorted(s.chs.items())], "blocks": [[u, *v] for u, v in sorted(s.blocks.items())],
            "consts": [[c, r] for r, c in sorted(s.consts.items(), key=lambda t: t[1])], "free": spans(s.free), "pend": s.pend, "shadow": pairs(s.shadow),
            "bufs": [[k, *v] for k, v in sorted(s.bufs.items())], "dsp": [[u, *v] for u, v in sorted(s.dsp.items())], "binds": [[u, *v] for u, v in sorted(s.binds.items())],
            "bw": [[l, *v] for l, v in sorted(s.bw.items())], "holds": pairs(s.holds), "seen": sorted(s.seen_holds)}


def device(d):
    from nodespec import SYSTEM_CONSTS
    return {"conf": OUT.ref({"out_cells": d.out_cells, "cells": d.cells, "prog_bytes": d.prog_bytes, "meta_bytes": d.meta_bytes, "supported": d.supported,
                             "pool_fast": d.pool_fast, "pool_big": d.pool_big, "dsp_size": pairs(d.dsp_size)}),
            "audio": [SYSTEM_CONSTS["samplerate"], SYSTEM_CONSTS["blocksize"]], "s": OUT.ref(state(d._s)), "reset": d._need_reset, "sent": d._sent}


def subs(g):
    """Alle (sub)graphs, op een vaste volgorde."""
    yield g
    for _u, n in sorted(g.nodes.items()):
        if n.get("sub") is not None:
            yield from subs(n["sub"])


def compiled(c, g):
    all_ = list(subs(g))
    return {"program": c.program, "order": c.order, "out_cell": pairs(c.out_cell), "watch_n": c.watch_n, "delays": c.delays, "writes": c.writes, "fresh": c.fresh,
            "offsets": pairs(c.offsets), "views": pairs(c.views), "chan": pairs(c.chan), "ctrl_len": c.ctrl_len, "ctrl": c.ctrl, "owner": pairs(c.owner),
            "delay_wires": [c.delay_wires.get(id(x), []) for x in all_], "mcu_sets": c.mcu_sets, "wires": [[c.wire(id(x), l) for l in x.links] for x in all_],
            "used": [c.boxes_used, c.cells_used]}


def error(e):
    """Een fout die bij het werk hoort: melding en plek. Iets anders is een fout in de editor zelf."""
    return {"type": type(e).__name__, "msg": str(e), "uid": getattr(e, "uid", None), "inner": getattr(e, "inner_uid", None), "line": getattr(e, "line", None),
            "unknown": getattr(e, "unknown", None)}


def tap(owner, name, op, before, after):
    """Vervangt owner.name door een versie die de buitenste aanroepen opschrijft. before(*args) -> de invoer, after(uitkomst, *args) -> uitvoer."""
    fn = getattr(owner, name)

    @functools.wraps(fn)
    def run(*a, **k):
        if OUT.depth:
            return fn(*a, **k)
        OUT.depth += 1
        try:
            inp = before(*a, **k)
            try:
                r = fn(*a, **k)
            except Exception as e:
                OUT.rec(op, **inp, err=error(e), post=after(None, *a, **k) if op in POST else None)
                raise
            OUT.rec(op, **inp, out=after(r, *a, **k))
            return r
        finally:
            OUT.depth -= 1
    setattr(owner, name, run)


POST = {"recall"}                                      # hier telt ook na een fout de toestand


def install():
    """Module voor module, want wie een functie bij naam importeert moet de vervangen versie krijgen."""
    import graph as gr
    from nodespec import TYPES
    ref = OUT.ref
    tap(gr, "share_subpatches", "share", lambda root, edited=(), renamed=(): {"g": graph(root), "edited": list(edited), "renamed": list(renamed)},
        lambda r, root, *a, **k: {"msgs": r, "g": graph(root)})
    tap(gr, "rename_name", "rename", lambda g, old, new, keep=frozenset(): {"g": graph(g), "old": old, "new": new, "keep": keep}, lambda r, g, *a: {"n": r, "g": graph(g)})
    tap(gr, "def_key", "def_key", lambda sub: {"g": graph(sub)}, lambda r, sub: None)
    import boxtext as bt
    tap(bt, "box_from_text", "box_from", lambda t, lv=(): {"t": t, "lv": list(lv)}, lambda r, *a: [r[0]["id"], r[1]])
    tap(bt, "expr_graph", "expr_graph", lambda t, lv=(): {"t": t, "lv": list(lv)}, lambda r, *a: graph(r))
    tap(bt, "code_subpatch", "code", lambda t, lv=(): {"t": t, "lv": list(lv)}, lambda r, *a: graph(r))
    tap(bt, "box_to_text", "box_to", lambda spec, args: {"id": spec["id"], "args": args}, lambda r, *a: r)
    import patchfile as pf
    tap(pf, "dumps", "dumps", lambda d: {"d": d}, lambda r, *a: r)
    tap(pf, "loads", "loads", lambda t: {"t": t}, lambda r, *a: r)
    import subfiles as sf
    tap(sf, "content_hash", "hash", lambda g: {"g": graph(g)}, lambda r, *a: r)
    import patchpack as pp
    tap(pp, "pack_patch", "pack", lambda root, c, bufs, extra=None: {"g": graph(root), "chan": pairs(c.chan), "bufs": pairs(bufs), "extra": extra or {}},
        lambda r, *a, **k: zlib.decompress(r[8:]).decode("utf-8"))
    tap(pp, "unpack_patch", "unpack", lambda meta: {"meta": ref(bytes(meta))}, lambda r, *a: r)
    import device as dv
    D = dv.Device
    tap(D, "compile", "compile", lambda self, g, dry=False: {"dev": device(self), "g": ref(graph(g)), "dry": dry}, lambda r, self, g, dry=False: {"c": compiled(r, g), "s": ref(state(self._s))})
    tap(D, "frames", "frames", lambda self, c: {"dev": device(self), "c": {"program": c.program, "watch_n": c.watch_n, "ctrl_len": c.ctrl_len, "writes": c.writes}}, lambda r, *a: r)
    tap(D, "adopt", "adopt", lambda self, plen, watch, prog, cells, meta=b"", ctrl=0: {"dev": device(self), "plen": plen, "watch": watch, "prog": ref(bytes(prog)), "cells": ref(cells),
                                                                                       "meta": ref(bytes(meta)), "ctrl": ctrl},
        lambda r, self, *a, **k: {"g": graph(r), "has_if": r.has_if, "s": ref(state(self._s)), "sent": self._sent})
    tap(D, "recall", "recall", lambda self, rec, prog, cells: {"dev": device(self), "rec": ref(rec), "prog": ref(bytes(prog)), "cells": ref(cells)},
        lambda r, self, *a: {"g": graph(r) if r else None, "s": ref(state(self._s))})
    tap(dv, "build_mc_table", "mc_table", lambda g, c, cap: {"g": graph(g), "chan": pairs(c.chan), "cap": cap}, lambda r, *a: r)
    assert TYPES


# ---- willekeurig -------------------------------------------------------------------------------------------------------
NAMES = ["a", "b", "seq", "fb", "x1"]


def rand_num(r):
    return float(r.choice([0, 1, 2, 3, 4, 5, 8, -1, 0.5, 0.1, 100, 440, 1e-5, 48000, r.random(), r.randint(-20, 300), round(r.uniform(-2, 2), 2)]))


def rand_expr(r, names, depth=0):
    k = r.random()
    if depth > 2 or k < .35:
        return r.choice(names) if names and r.random() < .7 else r.choice(["1", "2", "0.5", "3", "1e3", "07", "x", "1_000", ".5"][:9 if r.random() < .1 else 4])
    if k < .9:
        return f"{rand_expr(r, names, depth + 1)}{r.choice([' ', ''])}{r.choice(['+', '-', '*', '/', '%', '+', '*', '//', '**', '<', ' and '][:7 if r.random() < .95 else 11])} {rand_expr(r, names, depth + 1)}"
    return r.choice(["({})", "-{}", "+{}", "-({})", "abs({})", "[{}]", "{},"][:4 if r.random() < .9 else 7]).format(rand_expr(r, names, depth + 1))


def rand_args(r, spec, names, depth):
    from nodespec import EXPR, LOOP, PARAM, arg_slots, count_max, is_dsp, mc_role
    if spec["kind"] == "comment":
        return ["tekst"]
    if spec is LOOP:
        return [r.choice(["i", "k"]), 0.0, float(r.choice([0, 1, 2, 3, 3]))]
    if spec is PARAM:
        return [r.choice(NAMES), {"expr": rand_expr(r, names)} if r.random() < .4 else rand_num(r)]
    if spec["kind"] == "port":
        return [r.choice(NAMES)] * (r.random() < .3) + [float(r.randint(0, 2))] * (r.random() < .9)
    if spec is EXPR:
        return [rand_text(r, names)]
    args = []
    for d in spec["strs"]:
        if d.get("choices"):
            if r.random() < .5:
                args.append(r.choice(d["choices"]))
        elif not d.get("optional") or r.random() < .5:
            args.append(r.choice(NAMES[2:]))
    num = lambda: {"expr": rand_expr(r, names)} if names and r.random() < .12 else None if r.random() < .15 else rand_num(r)  # noqa: E731
    role = mc_role(spec)
    if role == "combine":
        return [float(r.randint(1, 5))] * (r.random() < .9)
    if role or spec["kind"] == "macro":
        return args + [float(r.randint(0, 6)) if r.random() < .9 else num() for _ in range(r.randint(0, 5))]
    if spec.get("grid"):
        return args + [r.choice(["row", "col"])] * (r.random() < .3) + [float(r.randint(1, 4)) for _ in range(r.randint(0, 2))] + [rand_num(r) for _ in range(r.choice([0, 0, 0, 2, 3]))]
    if spec["count"]:
        return [float(r.randint(1, count_max(spec)))] * (r.random() < .8)
    if spec["states"]:
        return [rand_num(r) for _ in range(r.choice([0, 0, 2, 3, 5]))]
    n = len(arg_slots(spec)) + (1 if spec["imm"] else 0) + len(spec["nums"])
    args += [num() for _ in range(r.randint(0, n))]
    if spec["name"] == "buffer":
        args = [args[0], float(r.choice([1, 8, 64, 1000, 48000]))]
    if spec["imm"] and len(args) == n:
        args[-len(spec["nums"]) - 1] = float(r.randint(0, 3))
    return args


def rand_node(r, g, names, depth):
    from nodespec import IF, LEARN_WIDGETS, LOOKUP, LOOP, SPEC, TYPES
    pool = rand_node.pool = getattr(rand_node, "pool", None) or [t for t in TYPES.values() if not t.get("internal")]
    common = rand_node.common = getattr(rand_node, "common", None) or [LOOKUP[k] for k in (
        "adc dac + * - z delay write read buffer slider knob toggle trigger num meter counter sah change wrap clip const midi.cc midi.ccout patcher for if expr param lookup bank "
        "bus.join bus.split selector gate knobs toggles sin noise").split() if k in LOOKUP]
    assert SPEC
    spec = r.choice(common if r.random() < .7 else pool)
    if depth > 2 and spec["kind"] in ("sub", "loop", "if", "expr"):
        spec = LOOKUP["+"]
    u = g.add_node(spec["name"], rand_args(r, spec, names, depth), (float(r.randint(0, 60) * 10), float(r.randint(0, 60) * 10)))
    n = g.nodes[u]
    w = spec.get("widget")
    if r.random() < .2:
        n["rate"] = r.choice(["block", "sample"])
    if w and r.random() < .6:
        n["val"] = r.choice([0.0, 1.0, rand_num(r)])
    if w in LEARN_WIDGETS and r.random() < .3:
        n["learn"] = {"kind": r.choice(["note"] if w in ("toggle", "trigger", "momentary") else ["cc", "bend", "nrpn", "note", "at"]), "ch": r.randint(1, 16), "num": r.randint(0, 127)}
    if spec.get("grid"):
        n["cells"] = [{"val": rand_num(r), **({"learn": {"kind": "note", "ch": 1, "num": k}} if r.random() < .2 else {})} for k in range(r.randint(0, 6))]
        if r.random() < .3:
            n["touch"] = r.randint(0, 5)
    if w == "trigger" and r.random() < .4:
        n["hits"] = r.randint(0, 5)
    if r.random() < .1:
        n["w"], n["h"] = 60.0, 30.0
    if r.random() < .05:
        n["flip"] = True
    if spec["kind"] == "expr":
        import boxtext
        try:
            n["sub"] = boxtext.expr_graph(n["args"][0], names)
        except boxtext.TextError:
            g.remove_node(u)
            return
    elif n.get("sub") is not None:
        if spec is IF or r.random() < .95:
            inner = names + ([n["args"][0]] if spec is LOOP else [])
            n["sub"] = rand_graph(r, r.randint(1, 6), inner, depth + 1, r.randint(1 if spec is IF else 0, 2), r.randint(0, 2))
        if spec["kind"] == "sub" and r.random() < .3:
            n["params"] = {r.choice(NAMES): {"expr": rand_expr(r, names)} if r.random() < .4 else rand_num(r)}


def rand_wire(r, g):
    from nodespec import GraphError, n_inputs_of, n_outlets_of, TYPES
    srcs = [u for u, n in g.nodes.items() if n_outlets_of(n, TYPES[n["type"]])]
    dsts = [u for u, n in g.nodes.items() if n_inputs_of(n, TYPES[n["type"]])]
    if not srcs or not dsts:
        return
    s, d = r.choice(srcs), r.choice(dsts)
    if s > d and r.random() < .6:
        s, d = (d, s) if d in srcs and s in dsts else (s, d)
    try:
        g.connect(s, d, r.randrange(n_inputs_of(g.nodes[d], TYPES[g.nodes[d]["type"]])), r.randrange(n_outlets_of(g.nodes[s], TYPES[g.nodes[s]["type"]])))
    except GraphError:
        return
    if r.random() < .08:
        g.toggle_block_delay(g.links[-1])


def rand_graph(r, n, names=(), depth=0, n_in=0, n_out=0):
    from graph import Graph
    from nodespec import TYPES
    g, names = Graph(), list(names)
    for k in range(n_in):
        g.add_node("inlet", [r.choice(NAMES)] * (r.random() < .3) + [float(k)], (30.0 * k, 0.0))
    for _ in range(n):
        rand_node(r, g, names + [m["args"][0] for m in g.nodes.values() if TYPES[m["type"]]["kind"] == "param"], depth)
    for k in range(n_out):
        g.add_node("outlet", [r.choice(NAMES)] * (r.random() < .3) + [float(k)], (30.0 * k, 300.0))
    for _ in range(int(len(g.nodes) * r.uniform(.5, 2))):
        rand_wire(r, g)
    return g


def rand_edit(r, g):
    from nodespec import TYPES
    k = r.random()
    if k < .3:
        rand_node(r, g, [m["args"][0] for m in g.nodes.values() if TYPES[m["type"]]["kind"] == "param"], 0)
    elif k < .5 and g.nodes:
        g.remove_node(r.choice(list(g.nodes)))
    elif k < .75:
        rand_wire(r, g)
    elif k < .8 and g.links:
        g.disconnect(*r.choice(g.links))
    elif g.nodes:
        n = r.choice(list(g.nodes.values()))
        spec = TYPES[n["type"]]
        if spec.get("widget"):
            n["val"] = rand_num(r)
        elif spec["kind"] not in ("expr", "sub", "loop", "if"):
            n["args"] = rand_args(r, spec, [], 0)
            g.prune_links()


ATOMS = ["in(0)", "in(1)", "1", "0.5", "-2", "440", "a", "x1", "out(0)", "i", "", "audio.in(0)", "adc(0)", "noise()", "change", "\"seq\"", "v"]
FNS = ["wrap", "clip", "change", "sin", "slide", "counter", "svf", "read", "write", "min", "max", "abs", "if", "delay", "add", "bus.join", "bank", "lookup", "midi.cc", "midi.sysexout",
       "dac", "audio.out", "digital.in", "osc", "phasor", "sah", "z", "foo", "patcher", "slider", "in", "out", "const", "selector", "map", "scale", "module"]


def rand_term(r, names, depth=0):
    k = r.random()
    if depth > 3 or k < .3:
        return r.choice(ATOMS + list(names) * 3)
    if k < .6:
        args = [rand_term(r, names, depth + 1) for _ in range(r.randint(0, 4))]
        if r.random() < .08:
            args.append(f"{r.choice(['x', 'freq', 'in', 'lo', 'min'])}: {rand_term(r, names, depth + 1)}")
        return f"{r.choice(FNS)}({', '.join(args)})"
    if k < .88:
        return f"{rand_term(r, names, depth + 1)} {r.choice('+ - * / % < > <= >= == != && || & | ^ << >>'.split())} {rand_term(r, names, depth + 1)}"
    return r.choice(["({})", "-{}", "!{}", "~{}", "{}.band", "{}[1]", "{} ? 1 : 2", "{}.freq"]).format(rand_term(r, names, depth + 1))


def rand_text(r, names=()):
    lines = []
    for _ in range(r.choice([1, 1, 1, 2, 3])):
        t = rand_term(r, names)
        lines.append(r.choice(["{}"] * 5 + ["v = {}", "out(1) = {}", "out(0) = {}", "w={}"]).format(t))
    t = "\n".join(lines)
    if r.random() < .1:                                # een letter erbij, eraf of anders
        k = r.randrange(len(t) + 1)
        t = t[:k] + r.choice(["", "(", ")", ",", ".", "=", "?", "\n", "$", "e", " "]) + t[k + r.randint(0, 1):]
    return t


def attempt(f, *a, **k):
    """De uitkomst, of None bij een fout die erbij hoort."""
    try:
        return f(*a, **k)
    except (RecursionError, MemoryError):
        raise
    except Exception:
        return None


def rand_text_ops(r):
    import boxtext as bt
    from nodespec import LOOKUP, arg_value, eval_expr, is_expr, subst_expr, GraphError
    names = r.sample(["i", "a", "fb"], r.randint(0, 2))
    t = rand_text(r, names)
    got = attempt(bt.box_from_text, t, names)
    attempt(bt.expr_graph, t, names)
    attempt(bt.code_subpatch, t, names)
    if got:
        attempt(bt.box_to_text, *got)
    word = "".join(c for c in r.choice(list(LOOKUP)) if r.random() < .85) + r.choice(["", "", "s", "x"])
    attempt(bt.box_from_text, word)
    e, env = rand_expr(r, names), {n: rand_num(r) for n in names}
    for v in (env, None):
        try:
            OUT.rec("eval", t=e, env=None if v is None else pairs(v), out=eval_expr(e, v))
        except GraphError as x:
            OUT.rec("eval", t=e, env=None if v is None else pairs(v), err=error(x))
        except (OverflowError, SyntaxError):
            pass
    vals = {n: {"expr": rand_expr(r, ["k"])} if r.random() < .3 else rand_num(r) for n in names}
    out = attempt(subst_expr, {"expr": e}, vals)
    if out is not None:
        OUT.rec("subst", t=e, vals=pairs(vals), out=out)
    assert is_expr and arg_value


class FakeMcu:
    """Wat er op de MCU zou staan na de frames van een Device: programma, cellen en meta."""
    def __init__(self, dev):
        self.cells, self.meta = [0.0] * dev.cells, bytearray(dev.meta_bytes)

    def take(self, c):
        for a, v in c.writes:
            self.cells[a] = v
        self.c = c

    def save(self, dev, g, flat, r):
        import device as dv
        import patchpack as pp
        from graph import cell_fid
        self.meta[:] = bytes(len(self.meta))
        for u, cell in self.c.out_cell.items():
            if r.random() < .95 and flat.nodes[u].get("pos"):
                self.meta[2 * cell:2 * cell + 2] = bytes(max(1, min(255, round(v / 16))) for v in flat.nodes[u]["pos"])
        table = dv.build_mc_table(flat, self.c, pp.PATCH_OFF - 2 * dev.out_cells)
        if table:
            self.meta[2 * dev.out_cells:2 * dev.out_cells + len(table)] = table
        patch = pp.pack_patch(g, self.c, dev._s.bufs)
        if pp.PATCH_OFF + len(patch) <= len(self.meta) and r.random() < .9:
            self.meta[pp.PATCH_OFF:pp.PATCH_OFF + len(patch)] = patch
        assert cell_fid


def damage(r, prog, cells, meta):
    """Een kapotte of vreemde dump: er mag van alles uitkomen, als beide versies het maar hetzelfde zien."""
    prog, cells, meta = bytearray(prog), list(cells), bytearray(meta)
    for _ in range(r.randint(1, 4)):
        k = r.random()
        if k < .5 and prog:
            prog[r.randrange(len(prog))] = r.choice([0, 1, 255, r.randrange(256)])
        elif k < .6 and prog:
            del prog[r.randrange(len(prog)):]
        elif k < .8:
            cells[r.randrange(len(cells))] = rand_num(r)
        else:
            meta[2048 + r.randrange(40)] = r.randrange(256)
    return bytes(prog), cells, bytes(meta)


def rand_device(r):
    import device as dv
    import patchpack as pp
    from graph import Graph, flatten
    from nodespec import LIM
    dev = dv.Device()
    if r.random() < .1:
        pong = {"out_cells": 64, "cells": 256, "prog_bytes": 1024, "supported": range(256), "pool_fast": 65536, "pool_big": 1 << 20}
        dev.configure(pong)
    g = rand_graph(r, r.choice([2, 5, 10, 20, 40]))
    mcu = FakeMcu(dev)
    for _ in range(r.randint(1, 8)):
        c = attempt(dev.compile, g)
        if c:
            dev.frames(c)
            mcu.take(c)
            mcu.good = copy.deepcopy(g.to_dict())
        for _k in range(r.randint(1, 3)):
            rand_edit(r, g)
    attempt(dev.compile, g, dry=True)
    if not getattr(mcu, "good", None):
        return
    g = Graph.from_dict(mcu.good)
    flat, _ = flatten(g)
    if set(flat.nodes) - set(mcu.c.chan) - {u for u in flat.nodes if flat.nodes[u]["type"] < 0}:
        return
    mcu.save(dev, g, flat, r)
    states = [(mcu.c.program, mcu.cells, bytes(mcu.meta))] + [damage(r, mcu.c.program, mcu.cells, mcu.meta) for _ in range(3)]
    for prog, cells, meta in states:
        for m in (meta, bytes(len(meta))) if r.random() < .5 else (meta,):
            d = dv.Device()
            d.out_cells, d.cells, d.prog_bytes, d.pool_fast, d.pool_big = dev.out_cells, dev.cells, dev.prog_bytes, dev.pool_fast, dev.pool_big
            d.reset()
            a = attempt(d.adopt, len(prog), mcu.c.watch_n, prog, cells, m, mcu.c.ctrl_len)
            if a is None:
                continue
            rec = pp.unpack_patch(m)
            back = attempt(d.recall, rec, prog, cells) if rec else None
            h = back or a
            for _ in range(2):
                c = attempt(d.compile, h)
                if c:
                    d.frames(c)
                rand_edit(r, h)
    assert LIM


def rand_file(r):
    """Bestanden: schrijven, lezen, en lezen van een kapot bestand."""
    import graph as gr
    import patchfile as pf
    import subfiles
    g = rand_graph(r, r.choice([1, 4, 12]))
    paths = [p for p, _g, _n in gr.walk_patchers(g)]
    k = min(len(paths), r.randint(0, 2))
    attempt(gr.share_subpatches, g, r.sample(paths, k), r.sample(paths, min(len(paths), r.randint(0, 1))))
    attempt(gr.rename_name, g, r.choice(NAMES), r.choice(["nieuw", "b"]), set(r.sample(NAMES, 2)))
    d = dict(g.to_dict(), **({"update_hz": 10} if r.random() < .5 else {}), **({"samplerate": 96000, "blocksize": 16, "usb_in": 2, "usb_out": 2} if r.random() < .2 else {}), **({"board": r.choice(["seed", "eigen één", ""])} if r.random() < .3 else {}))
    attempt(subfiles.content_hash, g)
    text = pf.dumps(d)
    attempt(pf.loads, text)
    f = json.loads(text)
    for _ in range(4):
        x = copy.deepcopy(f)
        for _ in range(r.randint(1, 2)):
            at = x
            while True:                                # een willekeurige plek in de boom: weg, of iets anders
                keys = list(at) if isinstance(at, dict) else range(len(at))
                if not keys:
                    break
                k = r.choice(keys)
                if isinstance(at[k], (dict, list)) and at[k] and r.random() < .85:
                    at = at[k]
                    continue
                if isinstance(at, dict) and r.random() < .3:
                    del at[k]
                else:
                    at[k] = r.choice([None, 0, 1, -1, 2.5, "x", "", [], {}, True, [1, 0, 2, 0], {"expr": "i"}, 5, "echo", "bus.knob", "block"])
                break
        attempt(pf.loads, json.dumps(x))


def rand_proto(r):
    import protocol as proto
    from dumpread import DumpReader

    def say(name, args, f):
        try:
            OUT.rec("proto", name=name, args=args, out=f(*args))
        except (IndexError, struct.error, KeyError, ValueError, AssertionError):
            pass
    blob = lambda n: bytes(r.choice([0, 0, 1, 255, r.randrange(256)]) for _ in range(n))  # noqa: E731
    data = blob(r.choice([0, 1, 5, 60, 253, 254, 255, 256, 600]))
    say("crc8", [data], proto.crc8)
    say("encode_frame", [r.randrange(1, 256), data], proto.encode_frame)
    say("cobs_decode", [data], lambda d: attempt(proto.cobs_decode, d))
    raw = proto.encode_frame(3, data) + blob(r.randint(0, 30)) + b"\0" + proto.encode_frame(9, blob(20))
    p = proto.FrameParser()
    OUT.rec("parser", data=raw, out=[[c, b] for c, b in p.feed(raw)], bad=p.bad_frames)
    vals = [proto.to_raw(rand_num(r)) for _ in range(r.randint(1, 16))]
    for v in (rand_num(r) / 3, 1e39, -1e39, float("nan"), 1e-50, float("inf")):
        say("to_raw", [v], proto.to_raw)
    say("mem_write", [r.randrange(4096), vals, r.random() < .5], proto.msg_mem_write)
    say("prog_write", [r.randrange(65536), data[:64]], proto.msg_prog_write)
    say("prog_commit", [r.randrange(65536), r.randrange(1024), r.randrange(65536)], proto.msg_prog_commit)
    say("meta_write", [r.randrange(65536), data[:64]], proto.msg_meta_write)
    say("learn", [r.random() < .5, r.random() < .5, r.random() < .5], proto.msg_learn)
    say("settings", [r.randrange(65536)], proto.msg_settings)
    say("dump", [r.randrange(4), r.randrange(65536), r.randrange(65536)], proto.msg_dump)
    say("overload", [r.randrange(5)], proto.msg_overload)
    say("audio", [r.choice([16000, 48000, 96000]), r.choice([8, 48, 128])], proto.msg_audio)
    say("usb_audio", [r.randrange(9), r.randrange(9)], proto.msg_usb_audio)
    say("profile", [r.random() < .5], proto.msg_profile)
    for name in ("save", "reset", "ping"):
        say(name, [], getattr(proto, f"msg_{name}"))
    n = r.randint(0, 16)
    say("d_cells", [blob(2) + bytes([n]) + struct.pack(f"<{n}f", *(vals * 16)[:n])], proto.decode_cells)
    say("d_error", [blob(r.randint(2, 4))], proto.decode_error)
    say("d_stats", [blob(13)], proto.decode_stats)
    nin, nout = r.randint(0, 31), r.randint(0, 31)
    say("d_activity", [bytes([nin, nout]) + blob(nin + nout + 10)], proto.decode_activity)
    say("board", [r.randrange(4096)], proto.msg_board)
    say("d_learned", [bytes([r.randrange(7), 1, r.randrange(128), r.randrange(128)][:r.choice([3, 4])])], proto.decode_learned)
    say("d_committed", [blob(8)], proto.decode_committed)
    n = r.randint(0, 20)
    say("d_profile", [blob(2) + bytes([n]) + blob(10 + 4 * n)], proto.decode_profile)
    nt, k, m = r.randint(1, 200), r.randint(0, 9), r.randint(0, 6)
    say("d_pong", [bytes([proto.SPEC["protocol_version"] if r.random() < .9 else 3]) + blob(4) + bytes([nt]) + blob(4 + (nt + 7) // 8 + 11 + 9) + bytes([k]) + blob(2 * k + 6)
                   + bytes([m]) + blob(4 * m + 7)], proto.decode_pong)
    # uitlezen, met berichten die wegvallen of dubbel komen
    pb, nc, mb = 5000, r.choice([64, 1500]), 9000
    mem = {1: blob(pb), 2: struct.pack(f"<{nc}f", *(rand_num(r) for _ in range(nc))), 3: blob(mb)}
    rd, now, loss, steps = DumpReader(pb, nc, mb), 0.0, r.choice([0, 0, .01, .3]), []
    ask = rd.start(now)
    while not rd.done and not rd.failed and len(steps) < 4000:
        msgs = []
        if ask:
            _c, q = proto.FrameParser().feed(ask)[0]
            kind, first, count = struct.unpack("<BHH", q)
            if kind == 0:
                msgs = [struct.pack("<BHHHBHIHBB", 0, r.choice([0, 3000, pb]), 5, 7, 2, r.choice([mb, 100]), 48000, 48, 2, 4)]
            else:
                b = mem[kind][first:first + count]
                msgs = [struct.pack("<BH", kind, first + o) + b[o:o + 60] for o in range(0, count, 60)] + [struct.pack("<BBHHI", 4, kind, first, count, zlib.crc32(b))]
            msgs = [m for m in msgs if r.random() >= loss for _ in range(2 if r.random() < .02 else 1)]
        ask = None
        for m in msgs:
            now += .001
            a = rd.feed(*proto.decode_dump(m), now)
            steps.append([now, m, a])
            ask = a or ask
        if not ask:
            now += .3
            ask = rd.tick(now)
            steps.append([now, None, ask])
    OUT.rec("dumpread", size=[pb, nc, mb], steps=steps, out=[rd.done, rd.failed, rd.retries, rd.plen, rd.prog, rd.meta, list(rd.usb), rd.rate, rd.block, rd.watch, rd.ctrl, rd.ovl])


def rand_all(seed):
    r = random.Random(seed)
    for k in range(150):
        rand_device(r)
        rand_file(r)
        for _ in range(25):
            rand_text_ops(r)
        if k % 10 == 0:
            rand_proto(r)


def patches(folder):
    import patchfile as pf
    from device import Device
    from graph import Graph
    for p in sorted(Path(folder).rglob("*.direk")):
        d = attempt(pf.loads, p.read_text(encoding="utf-8"))
        if d:
            pf.dumps(d)
            dev, g = Device(), Graph.from_dict(d)
            c = attempt(dev.compile, g)
            if c:
                dev.frames(c)


def main():
    global OUT
    what, path = sys.argv[1:3]
    OUT = Out(path)
    install()
    code = 0
    try:
        if what.startswith("rand:"):
            rand_all(int(what[5:]))
        elif what.startswith("patches:"):
            patches(what[8:])
        else:
            sys.argv = [f"test_{what}.py"]
            runpy.run_path(str(ROOT / "test" / f"test_{what}.py"), run_name="__main__")
    except SystemExit as e:
        code = e.code or 0
    OUT.f.close()
    print(f"{what}: {sum(OUT.count.values())} aanroepen opgenomen;", ", ".join(f"{op} {how} {n}" for (op, how), n in sorted(OUT.count.items())))
    return code


if __name__ == "__main__":
    sys.exit(main())
