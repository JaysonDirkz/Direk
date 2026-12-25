#!/usr/bin/env python3
"""De if-box: de inhoud rekent alleen als de voorwaarde niet 0 is; anders houden de uitgangen hun laatste waarde (block-rate en
audio) en staat de toestand stil. Kern, compiler, canvas, bestand en overnemen van de MCU."""
import json
import os
import random
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "editor"))

import protocol as proto                                                       # noqa: E402
from canvas import Canvas                                                      # noqa: E402
from compiler import (Device, PATCH_OFF, FLAT_BASE, Graph, GraphError, IF_HOLD, IF_SKIP, TYPES, n_inputs_of, n_outlets_of, pack_patch,   # noqa: E402
                      unpack_patch)
import patchfile                                                                # noqa: E402
from sim7 import Harness7                                                      # noqa: E402
from test_daisy import close, connect, get_dump, setup                                # noqa: E402

PASS = FAIL = 0


def ok(name, cond, info=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"FAIL: {name} {info}")


def box(g, name, *ins, args=(), rate=None):
    """Een box met zijn ingangen: uid, (uid, uitgang) of None."""
    u = g.add_node(name, list(args))
    if rate:
        g.nodes[u]["rate"] = rate
    for k, s in enumerate(ins):
        if s is not None:
            g.connect(s[0] if isinstance(s, tuple) else s, u, k, s[1] if isinstance(s, tuple) else 0)
    return u


def new_if(g, *ins):
    """(uid, inhoud) van een if-box; de inhoud heeft al [in 0 aan]."""
    u = g.add_node("if")
    s = g.nodes[u]["sub"]
    for k in range(1, len(ins)):
        s.add_node("inlet", [float(k)])
    for k, src in enumerate(ins):
        if src is not None:
            g.connect(src, u, k)
    return u, s


def inl(s, k):
    return next(u for u, n in s.nodes.items() if TYPES[n["type"]]["name"] == "inlet" and float(k) in n["args"])


def toggle(g, v=0.0):
    u = g.add_node("toggle")
    g.nodes[u]["val"] = v
    return u


class Run:
    """Een patch op de gesimuleerde MCU; set() zet een toggle en stuurt het verschil."""
    def __init__(self, g):
        self.g = g
        self.h, self.dev, self.c = setup(g)

    def set(self, u, v):
        self.g.nodes[u]["val"] = v
        self.c = self.dev.compile(self.g)
        self.h.send_all(self.dev.frames(self.c))

    def run(self, n=4):
        r = self.h.run(n)
        return [list(x) for x in r]


def err(g):
    try:
        Device().compile(g)
    except GraphError as e:
        return str(e)
    return None


def test_block():
    """Block-rate inhoud: telt alleen als hij aan is, houdt zijn waarde, en gaat verder waar hij was."""
    g = Graph()
    t = toggle(g)
    f, s = new_if(g, t)
    ct = box(s, "counter", box(s, "const", args=[1.0]), args=[0, 100])
    box(s, "outlet", ct, args=[0.0])
    box(g, "dac", f, args=[0])
    always = box(g, "counter", toggle(g, 1.0), args=[0, 100])
    box(g, "dac", always, args=[1])
    r = Run(g)
    ok("uit vanaf het begin: 0, en erbuiten loopt alles door", [r.run()[0:2] for _ in range(2)][-1] == [[0.0] * 4, [2.0] * 4])
    r.set(t, 1.0)
    got = [r.run()[0][0] for _ in range(3)]
    ok("aan: telt een keer per tick", got == [1.0, 2.0, 3.0], got)
    r.set(t, 0.0)
    got = [r.run()[0] for _ in range(3)]
    ok("uit: houdt 3 vast", got == [[3.0] * 4] * 3, got)
    r.set(t, 1.0)
    ok("weer aan: gaat verder met 4 (de toestand stond stil)", r.run()[0] == [4.0] * 4)
    ok("geen fouten", not r.h.errors(), r.h.errors())
    r.h.close()


def test_audio():
    """Audio: de laatste waarde blijft staan, ook als de lezer een andere keten is, en de fase staat stil."""
    g = Graph()
    t, a = toggle(g, 1.0), g.add_node("adc", [0])
    f, s = new_if(g, t, a)
    x2 = box(s, "*", inl(s, 1), args=[2.0])
    ph = box(s, "phasor", args=[480.0])
    box(s, "outlet", x2, args=[0.0])
    box(s, "outlet", ph, args=[1.0])
    box(g, "dac", box(g, "+", (f, 0), a), args=[0])           # buiten: gehouden waarde + doorlopende audio
    box(g, "dac", (f, 1), args=[1])
    box(s, "dac", x2, args=[2])                               # een dac in de if
    r = Run(g)
    r.h.adc(0, [0.25, 0.5, 0.75, 1.0])
    o = r.run()
    ok("aan: gewone audio", o[0] == [0.75, 1.5, 2.25, 3.0] and o[2] == [0.5, 1.0, 1.5, 2.0], o)
    ph0 = o[1][-1]
    r.set(t, 0.0)
    o = [r.run() for _ in range(3)][-1]
    ok("uit: de laatste waarde (2) + de lopende adc", o[0] == [2.25, 2.5, 2.75, 3.0], o[0])
    ok("uit: phasor staat stil", o[1] == [ph0] * 4, o[1])
    ok("uit: een dac in de if zwijgt", o[2] == [0.0] * 4, o[2])
    o = r.run(150)
    ok("uit: ook over stukken van een blok heen", o[1] == [ph0] * 150, o[1][:3])
    r.set(t, 1.0)
    o = r.run()
    ok("weer aan: de fase gaat verder", abs(o[1][0] - ph0 - 0.01) < 1e-5, (ph0, o[1]))
    ok("geen fouten", not r.h.errors(), r.h.errors())
    r.h.close()


def test_nested():
    """Een if in een if: alleen aan als beide aan zijn; subpatches, loops en parameters erin."""
    g = Graph()
    t1, t2 = toggle(g, 1.0), toggle(g, 0.0)
    a = g.add_node("adc", [0])
    f, s = new_if(g, t1, a, t2)
    f2, s2 = new_if(s, inl(s, 2), inl(s, 1))
    box(s2, "outlet", box(s2, "+", inl(s2, 1), args=[1.0]), args=[0.0])
    box(s, "outlet", f2, args=[0.0])
    p = s.add_node("patcher", ["halveer"])
    ps = s.nodes[p]["sub"]
    box(ps, "outlet", box(ps, "*", ps.add_node("inlet", [0.0]), args=[0.5]), args=[0.0])
    s.connect(inl(s, 1), p, 0)
    box(s, "outlet", p, args=[1.0])
    box(g, "dac", (f, 0), args=[0])
    box(g, "dac", (f, 1), args=[1])
    r = Run(g)
    want = {(1, 0): None, (1, 1): None, (0, 1): None, (0, 0): None}
    adc, last0, last1 = 0.0, 0.0, 0.0
    for k, (x, y) in enumerate(list(want) + [(1, 1), (1, 0), (0, 1), (1, 1)]):
        r.set(t1, float(x)); r.set(t2, float(y))
        adc = (k + 1) / 16.0
        r.h.adc(0, [adc])
        if x:
            last1 = adc * 0.5
            if y:
                last0 = adc + 1.0
        o = r.run()
        ok(f"genest: buiten {x}, binnen {y}", o[0] == [last0] * 4 and o[1] == [last1] * 4, (o[0], o[1], last0, last1))
    ok("geen fouten", not r.h.errors(), r.h.errors())
    r.h.close()


def test_const_cond():
    """Een vaste voorwaarde: 1 = altijd aan, niets aangesloten = uit."""
    for v, want in ((1.0, [1.0, 1.0]), (0.0, [0.0, 0.0]), (None, [0.0, 0.0]), (-0.5, [1.0, 1.0])):
        g = Graph()
        f, s = new_if(g, None if v is None else box(g, "const", args=[v]))
        box(s, "outlet", box(s, "+", s.add_node("adc", [0]), args=[1.0]), args=[0.0])
        box(g, "dac", f, args=[0])
        r = Run(g)
        ok(f"voorwaarde {v}", r.run(2)[0] == want)
        r.h.close()


def test_buffer():
    """Een buffer in een if: de grootte is er ook als de if nog nooit aan is geweest."""
    g = Graph()
    f, s = new_if(g, toggle(g, 0.0))
    box(s, "outlet", s.add_node("buffer", ["q", 37]), args=[0.0])
    box(g, "dac", box(g, "*", f, args=[1.0]), args=[0])
    r = Run(g)
    ok("buffergrootte is er ook als de if nog nooit aan was", r.run(4)[0] == [37.0] * 4)
    r.h.close()


def test_loops():
    """Een lus door de rand van de if, en een if die zichzelf aan houdt (envelope die uitklinkt)."""
    g = Graph()
    t, a = toggle(g, 1.0), g.add_node("adc", [0])
    f, s = new_if(g, t, None)
    box(s, "outlet", box(s, "+", inl(s, 1), args=[1.0]), args=[0.0])
    m = box(g, "+", f, a)                                      # teller per sample door de rand heen
    g.connect(m, f, 1)
    box(g, "dac", m, args=[0])
    r = Run(g)
    o1 = r.run(4)[0]
    ok("lus door de rand: per sample", [y - x for x, y in zip(o1, o1[1:])] == [1.0] * 3, o1)
    r.set(t, 0.0)
    ok("uit: de lus staat stil", len(set(r.run(4)[0])) == 1)
    r.set(t, 1.0)
    o2 = r.run(4)[0]
    ok("weer aan: telt verder", o2 == [o1[-1] + 1 + k for k in range(4)], (o1, o2))
    ok("geen fouten", not r.h.errors(), r.h.errors())
    r.h.close()

    g = Graph()
    t = toggle(g, 1.0)
    o_ = box(g, "||", t)
    f, s = new_if(g, o_, t)
    sl = box(s, "slide", inl(s, 1), args=[1.0, 8.0])           # valt langzaam terug
    big = box(s, "*", sl, box(s, ">", sl, args=[0.01]))        # onder 0.01: 0
    box(s, "outlet", big, args=[0.0])
    gt = box(g, ">", f, args=[0.0], rate="block")
    g.connect(gt, o_, 1)
    box(g, "dac", f, args=[0])
    ct = s.add_node("counter", [0, 1000]); s.connect(box(s, "const", args=[1.0]), ct, 0)
    box(s, "outlet", ct, args=[1.0])
    box(g, "dac", (f, 1), args=[1])
    r = Run(g)
    r.run(16)
    r.set(t, 0.0)
    o = r.run(16)
    ok("de staart klinkt door als de toets los is", o[0][0] > o[0][-1] > 0.0, o[0])
    for _ in range(10):
        o = r.run(16)
    n = o[1][-1]
    ok("... en daarna gaat de if uit", o[0] == [0.0] * 16 and r.run(16)[1][-1] == n and r.run(16)[1][-1] == n, (o[0], n))
    r.set(t, 1.0)
    ok("nieuwe toets: weer aan", r.run(16)[1][-1] > n)
    r.h.close()


def test_z_hold():
    """z in een if die uitgaat: de uitgang houdt de laatst gehoorde waarde (niet de sample die z klaar had staan), in blokken en per sample."""
    no_blk = {n["id"] for n in proto.SPEC["nodes"] if n["name"] in ("tmp.get", "tmp.put", "z.blk")}
    rng = random.Random(5); adc = [rng.uniform(-1, 1) for _ in range(7)]
    for kind in ("los", "lus", "lus door de rand"):
        for blocks in (True, False):
            g = Graph(); t = toggle(g, 1.0); a = box(g, "adc", args=[0])
            u, s = new_if(g, t, a)
            z = s.add_node("z")
            if kind == "los":
                s.connect(inl(s, 1), z, 0)
            else:                                              # y = in + 0.5 * z(y)
                p = box(s, "+", inl(s, 1), box(s, "*", z, args=[0.5]))
                s.connect(p, z, 0)
            s.connect(z, s.add_node("outlet", [0.0]), 0)
            g.connect(box(g, "abs", u), g.add_node("dac", [0]), 0)
            g.connect(u, g.add_node("dac", [1]), 0)
            if kind == "lus door de rand":                      # de lezer buiten de if hoort bij de lus: een gemengd eiland
                g = Graph(); t = toggle(g, 1.0); a = box(g, "adc", args=[0])
                u, s = new_if(g, t, None)
                z = s.add_node("z"); s.connect(inl(s, 1), z, 0); s.connect(z, s.add_node("outlet", [0.0]), 0)
                g.connect(box(g, "+", a, box(g, "*", u, args=[0.5])), u, 1)
                g.connect(box(g, "abs", u), g.add_node("dac", [0]), 0)
                g.connect(u, g.add_node("dac", [1]), 0)
            g.connect(a, g.add_node("dac", [2]), 0)             # de ingang zelf, om mee te rekenen
            h = Harness7(); dev, _ = connect(h)
            if not blocks:
                dev.supported -= no_blk
            h.send_all(dev.frames(dev.compile(g))); h.adc(0, adc)
            y = heard = 0.0; good = True
            for n, on in ((60, 1), (5, 0), (48, 0), (3, 1), (47, 0), (100, 1), (1, 0), (50, 1)):
                g.nodes[t]["val"] = float(on)
                h.send_all(dev.frames(dev.compile(g)))
                o = h.run(n)
                for k in range(n):
                    if on:
                        heard = y
                        y = o[2][k] + (0.0 if kind == "los" else 0.5 * y)
                    good = good and close(o[1][k], heard, 1e-5) and close(o[0][k], abs(heard), 1e-5)
            ok(f"z in een if ({kind}, {'blokken' if blocks else 'per sample'}): uit = de laatst gehoorde waarde", good and not h.errors(), h.errors())
            c = dev.compile(g)                                 # terugladen van de MCU: de kopie hoort bij de z, het programma blijft gelijk
            d = get_dump(h); prog = bytes(d["prog"][:d["plen"]]); dev2, _ = connect(h); dev2.supported = dev.supported
            dev2.adopt(d["plen"], d["watch"], prog, d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
            meta = bytearray(dev.meta_bytes); pk = pack_patch(g, c, dev._s.bufs); meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
            back = dev2.recall(unpack_patch(bytes(meta)), prog, d["cells"])
            ok(f"z in een if ({kind}, {'blokken' if blocks else 'per sample'}): recall geeft hetzelfde programma", dev2.compile(back, dry=True).program == c.program == prog)
            h.close()


def test_dac_through():
    """Een dac geeft door: met een block-rate bron leest wat erachter hangt de bron zelf, dus in dezelfde tick (met of zonder sah)."""
    for kind in ("rechtstreeks", "twee dacs", "via change en sah"):
        g = Graph(); a = box(g, "adc", args=[0])
        nr, on = box(g, "*", a, args=[10.0], rate="block"), box(g, "+", a, args=[3.0], rate="block")      # samen veranderd
        d = box(g, "dac", on, args=[1])
        if kind == "twee dacs":
            d = box(g, "dac", d, args=[2])
        if kind == "via change en sah":
            nr = box(g, "sah", box(g, "change", d), nr)
        box(g, "midi.sysexout", nr, box(g, "num", d, rate="block"), args=["L", None, None])
        r = Run(g)
        for v in (1, 1, 2, 2, 5, 5, 3, 3):
            r.h.adc(0, [float(v)]); r.h.run(48)
        r.h.run(48); r.h.cmd("SXOUT")
        got = [tuple(m[2:4]) for m in r.h.sysex_out]
        ok(f"dac geeft door ({kind}): nummer en waarde samen", got[-4:] == [(10, 4), (20, 5), (50, 8), (30, 6)] and len(got) == 5, got)
        r.h.close()
    # hetzelfde programma als met de draad rechtstreeks uit de bron: audio, vaste waarde, tweede uitgang, blokvertraging, in een if
    def patch(kind, via):
        g = Graph(); a = box(g, "adc", args=[0]); src = a
        if kind == "tweede uitgang":
            src = box(g, "midi.note", args=[1])
        if kind == "in een if":
            u, s = new_if(g, toggle(g, 1.0), a)
            d = box(s, "dac", inl(s, 1), args=[1])
            s.connect(d if via else inl(s, 1), s.add_node("outlet", [0.0]), 0)
            box(g, "dac", u, args=[2])
            return g
        if kind == "vaste waarde":
            src = box(g, "const", args=[0.5])
        out = 1 if kind == "tweede uitgang" else 0
        d = box(g, "dac", (src, out), args=[1])
        n = box(g, "slide", d if via else (src, out), args=[5.0, 5.0])
        if kind == "blokvertraging":
            g.toggle_block_delay((d if via else src, n, 0))
        box(g, "dac", n, args=[2])
        return g
    for kind in ("audio", "vaste waarde", "tweede uitgang", "blokvertraging", "in een if"):
        p, q = (Device().compile(patch(kind, v), dry=True).program for v in (True, False))
        ok(f"dac geeft door ({kind}): zelfde programma als rechtstreeks", p == q, (p.hex(), q.hex()))
    g = Graph(); p = box(g, "+", None, args=[1.0], rate="block"); d = box(g, "dac", p, args=[1]); g.connect(d, p, 0)
    r = Run(g)
    ok("lus door een dac: de getekende draad is de vertraagde", r.c.delays == {(d, p, 0)}, r.c.delays)
    v = []
    for _ in range(4):
        r.h.run(48); v.append(r.h.cells[r.dev._s.out[p][0]])
    ok("lus door een dac: telt een per tick", [b - a for a, b in zip(v, v[1:])] == [1.0] * 3 and not r.h.errors(), v); r.h.close()
    g = Graph(); a = box(g, "dac", args=[1]); b = box(g, "dac", a, args=[2]); g.connect(b, a, 0); box(g, "num", b)
    ok("twee dacs in een kring: geen eindeloze lus", len(Device().compile(g, dry=True).program) > 0)


def test_errors():
    g = Graph()
    f, s = new_if(g, g.add_node("adc", [0]))
    box(s, "outlet", box(s, "abs"), args=[0.0])
    e = err(g)
    ok("voorwaarde op audio: duidelijke melding", e is not None and "block-rate" in e and "voorwaarde" in e, e)
    try:
        Device().compile(g)
    except GraphError as x:
        ok("... bij de if-box", x.uid == f, x.uid)
    g = Graph()
    f, s = new_if(g, None)
    box(s, "outlet", box(s, "+", toggle(s), args=[1.0]), args=[0.0])
    n = box(g, "==", f, args=[0.0])
    g.connect(n, f, 0)
    e = err(g)
    ok("voorwaarde uit de eigen inhoud, zonder vertraging: melding", e is not None and "voorwaarde" in e, e)
    g = Graph()
    f, s = new_if(g, None)
    for u in list(s.nodes):
        s.remove_node(u)
    box(s, "dac", s.add_node("adc", [0]), args=[0])
    e = err(g)
    ok("zonder [in 0]: melding", e is not None and "[in 0]" in e, e)
    g = Graph()
    f, s = new_if(g, toggle(g))
    dev = Device()
    dev.supported = {n["id"] for n in proto.SPEC["nodes"]} - {IF_SKIP["id"]}
    box(s, "dac", s.add_node("adc", [0]), args=[0])
    try:
        dev.compile(g); e = None
    except GraphError as x:
        e = str(x)
    ok("oude firmware: melding", e is not None and "firmware" in e, e)


def rand_graph(rng, n_if):
    """Willekeurige patch met if-boxen (soms genest). Geeft (graph, toggles)."""
    ops = ["+", "-", "*", "min", "max", "abs", "neg", "slide", "z", "counter", "sah", "wrap", "clip", "phasor", "latch", "read", "write"]
    g = Graph()
    g.add_node("buffer", ["b", 37])
    tgs = [toggle(g, float(rng.random() < 0.5)) for _ in range(n_if)]

    def fill(s, src, n, depth, left):
        boxes = []
        for _ in range(n):
            if left and rng.random() < 0.35:
                t = left.pop()
                u = s.add_node("if")
                sub = s.nodes[u]["sub"]
                k = rng.randint(1, 2)
                nsrc = [sub.add_node("inlet", [float(i + 1)]) for i in range(k)]
                inner = left if depth < 2 else []
                if inner:                                      # de voorwaarde voor een geneste if komt ook door een ingang binnen
                    nsrc.append(sub.add_node("toggle"))
                bs = fill(sub, nsrc, rng.randint(2, 5), depth + 1, [])
                if inner:
                    t2 = inner.pop()
                    c = sub.add_node("inlet", [float(k + 1)])
                    s.connect(t2, u, k + 1) if s is g else None
                    v = sub.add_node("if")
                    sub.connect(c, v, 0)
                    vs = sub.nodes[v]["sub"]
                    i1 = vs.add_node("inlet", [1.0])
                    b2 = fill(vs, [i1], rng.randint(1, 4), 3, [])
                    vs.connect(b2[-1], vs.add_node("outlet", [0.0]), 0)
                    sub.connect(rng.choice(bs), v, 1)
                    bs.append(v)
                for i in range(rng.randint(1, 2)):
                    sub.connect(rng.choice(bs), sub.add_node("outlet", [float(i)]), 0)
                s.connect(t, u, 0)
                boxes.append(u)
                continue
            name = rng.choice(ops)
            args = ["b", rng.choice(["wrap", "fold", "clip"])] if name in ("read", "write") else []
            if name == "counter":
                args = [0, rng.randint(2, 9)]
            if name == "slide":
                args = [rng.randint(1, 5), rng.randint(1, 5)]
            u = s.add_node(name, args)
            if name in ("+", "*", "abs", "counter", "z") and rng.random() < 0.2:
                s.nodes[u]["rate"] = "block"
            boxes.append(u)
        for k, u in enumerate(boxes):
            n_ = s.nodes[u]
            isif = TYPES[n_["type"]]["kind"] == "if"
            for slot in range(n_inputs_of(n_, TYPES[n_["type"]])):
                if (isif and (slot == 0 or any(l[1] == u and l[2] == slot for l in s.links))) or rng.random() > 0.8:
                    continue
                v = rng.choice(src + boxes[:k] if rng.random() < 0.75 else src + boxes)
                o = rng.randrange(max(1, n_outlets_of(s.nodes[v], TYPES[s.nodes[v]["type"]])))
                s.connect(v, u, slot, o)
        return boxes

    src = [g.add_node("adc", [k]) for k in range(3)] + tgs[:1]
    bs = fill(g, src, rng.randint(4, 10), 0, list(tgs))
    for ch in range(3):
        g.connect(rng.choice(bs), g.add_node("dac", [ch]), 0)
    return g, tgs


def test_diff(n_graphs=80):
    """Blokken en alles per sample geven met if-boxen sample voor sample hetzelfde, ook bij aan- en uitzetten."""
    rng = random.Random(99)
    no_blk = {n["id"] for n in proto.SPEC["nodes"] if n["name"] in ("tmp.get", "tmp.put", "z.blk")}
    same = skips = holds = islands = 0
    for gi in range(n_graphs):
        g, tgs = rand_graph(rng, rng.randint(1, 4))
        adc = [[rng.uniform(-1, 1) for _ in range(5 + ch)] for ch in range(3)]
        plan = [(n, [float(rng.random() < 0.5) for _ in tgs]) for n in (60, 1, 3, 47, 48, 7, 50)]
        outs = []
        try:
            for blocks in (True, False):
                h = Harness7()
                dev, _ = connect(h)
                if not blocks:
                    dev.supported -= no_blk
                g2 = Graph.from_dict(json.loads(json.dumps(g.to_dict())))
                c = dev.compile(g2)
                h.send_all(dev.frames(c))
                for ch in range(3):
                    h.adc(ch, adc[ch])
                o = []
                for n, vals in plan:
                    for u, v in zip(tgs, vals):
                        g2.nodes[u]["val"] = v
                    h.send_all(dev.frames(dev.compile(g2)))
                    o.append([list(x) for x in h.run(n)[:3]])
                outs.append((o, h.errors()))
                h.close()
                if blocks:
                    for off in c.offsets:
                        op, ob = c.program[off], c.program[off + 3]
                        skips += op == IF_SKIP["id"]
                        holds += op == IF_HOLD["id"]
                        islands += op == IF_SKIP["id"] and bool(ob & 0x80)
        except GraphError as e:
            ok(f"patch {gi}: alleen een nette weigering", "if" in str(e) or "lus" in str(e), str(e))
            continue
        eq = repr(outs[0][0]) == repr(outs[1][0])
        same += eq
        if not eq or outs[0][1] or outs[1][1]:
            ok(f"if: blok == per sample, patch {gi}", False, (outs[0][1], outs[1][1]))
    ok(f"if: blok == per sample: {same} van {n_graphs} patches ({skips} skips, {islands} in eilanden, {holds} holds)",
       same >= n_graphs * 0.8 and skips > n_graphs and holds > 10 and islands > 5, (same, skips, islands, holds))


def explode_all(g):
    """Dezelfde patch met alle if-boxen uitgeklapt (via het canvas, dus de inhoud is letterlijk dezelfde)."""
    cv = Canvas()
    cv.set_graph(Graph.from_dict(json.loads(json.dumps(g.to_dict()))))
    while True:
        u = next((u for u, n in cv.graph.nodes.items() if TYPES[n["type"]]["kind"] == "if"), None)
        if u is None:
            return cv.root
        cv.sel = {u}
        assert cv.explode(u), cv.msg


def test_always_on():
    """Altijd aan: zonder lussen dezelfde uitvoer als de patch zonder if-boxen."""
    rng = random.Random(5)
    n = 0
    for gi in range(25):
        g = Graph()
        t = toggle(g, 1.0)
        a = [g.add_node("adc", [k]) for k in range(2)]
        f, s = new_if(g, t, *a)
        bs = [inl(s, 1), inl(s, 2)]
        for _ in range(rng.randint(2, 7)):
            name = rng.choice(["+", "*", "z", "slide", "counter", "abs", "phasor", "max"])
            args = {"slide": [3, 2], "counter": [0, 7]}.get(name, [])
            u = s.add_node(name, args)
            for slot in range(min(2, n_inputs_of(s.nodes[u], TYPES[s.nodes[u]["type"]]))):
                if name != "slide" or slot == 0:
                    s.connect(rng.choice(bs), u, slot)
            bs.append(u)
        for k in range(2):
            box(s, "outlet", bs[-1 - k], args=[float(k)])
            box(g, "dac", (f, k), args=[k])
        outs = []
        for x in (g, explode_all(g)):
            r = Run(x)
            r.h.adc(0, [0.5, -0.25, 0.125]); r.h.adc(1, [1.0, 0.0])
            outs.append([r.run(k)[:2] for k in (50, 3, 48)])
            r.h.close()
        n += outs[0] == outs[1]
    ok("altijd aan == zonder if", n == 25, n)


def test_store():
    """Bestand (.pd), en overnemen van de MCU: met de bewaarde patch komt de if terug, zonder weten we dat hij er was."""
    g = Graph()
    t, a = toggle(g, 1.0), g.add_node("adc", [0])
    f, s = new_if(g, t, a)
    g.nodes[f]["args"] = ["stem"]
    box(s, "outlet", box(s, "*", inl(s, 1), args=[2.0]), args=[0.0])
    box(g, "dac", f, args=[0])
    back = Graph.from_dict(patchfile.loads(patchfile.dumps(g.to_dict())))
    ok(".direk heen en terug: zelfde programma", Device().compile(back, dry=True).program == Device().compile(g, dry=True).program)
    n = next(n for n in back.nodes.values() if TYPES[n["type"]]["kind"] == "if")
    ok(".direk: de naam blijft", n["args"] == ["stem"] and len(n["sub"].nodes) == len(s.nodes), n["args"])
    ok("json heen en terug", Graph.from_dict(json.loads(json.dumps(g.to_dict()))).to_dict() == g.to_dict())
    # een if in een subpatch die twee keer gebruikt wordt: de inhoud staat een keer in het bestand, de standen per box
    g3 = Graph(); p1 = g3.add_node("patcher", ["x"]); f3, s3 = new_if(g3.nodes[p1]["sub"], None)
    k3 = s3.add_node("knob", []); s3.nodes[k3]["val"] = 0.25
    p2 = g3.add_node("patcher", ["x"]); g3.nodes[p2]["sub"] = Graph.from_dict(g3.nodes[p1]["sub"].to_dict())
    g3.nodes[p2]["sub"].nodes[f3]["sub"].nodes[k3]["val"] = 0.75
    text = patchfile.dumps(g3.to_dict())
    ok(".direk: een if in een gedeelde subpatch, met eigen standen", Graph.from_dict(patchfile.loads(text)).to_dict() == g3.to_dict()
       and text.count('"type": "if"') == 1, text)
    r = Run(g)
    d = get_dump(r.h)
    prog = bytes(d["prog"][:d["plen"]])
    dev2, _ = connect(r.h)
    flat = dev2.adopt(d["plen"], d["watch"], prog, d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    ok("adopt zonder patch: gemeld dat er een if in zat", flat.has_if)
    pk = pack_patch(g, r.c, r.dev._s.bufs)
    meta = bytearray(r.dev.meta_bytes)
    meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
    rec = unpack_patch(bytes(meta))
    g2 = dev2.recall(rec, prog, d["cells"])
    ok("recall: de if komt terug, zelfde programma", dev2.compile(g2, dry=True).program == r.c.program
       and any(TYPES[n["type"]]["kind"] == "if" for n in g2.nodes.values()))
    r.h.close()


def test_validation():
    """De MCU weigert een if.skip of if.hold die niet klopt (en draait dan het oude programma door)."""
    op = {n["name"]: n["id"] for n in proto.SPEC["nodes"]}
    u16 = lambda x: struct.pack("<H", x)                       # noqa: E731
    TMP, CELLS = 0xFF00, proto.SPEC["limits"]["cells"]
    add = lambda isl=False: bytes([op["+"]]) + u16(11) + bytes([0xFF if isl else 0x7F]) + u16(20) + u16(21)     # noqa: E731
    skip = lambda n, ob=0x7F, gate=10: bytes([op["if.skip"]]) + u16(10) + bytes([ob]) + u16(gate) + u16(n)       # noqa: E731
    hold = lambda ob=0, gate=10: bytes([op["if.hold"]]) + u16(11) + bytes([ob]) + u16(gate)                      # noqa: E731
    n = len(add())
    cases = [
        ("goed: springt over een instructie", skip(n) + add() + add(), 0, True),
        ("goed: tot het einde van het programma", skip(2 * n) + add() + add(), 0, True),
        ("goed: in het blokdeel, tot de grens", skip(n) + add() + add(), len(skip(n)) + n, True),
        ("goed: if.skip in een eiland", skip(n, 0xFF) + add(True) + add(True), 0, True),
        ("goed: if.hold", add() + hold(), 0, True),
        ("sprong midden in een instructie", skip(n - 1) + add() + add(), 0, False),
        ("sprong voorbij het einde", skip(3 * n) + add() + add(), 0, False),
        ("sprong uit het blokdeel", skip(2 * n) + add() + add(), len(skip(n)) + n, False),
        ("if.skip in een if.skip", skip(n + len(skip(n))) + skip(n) + add() + add(), 0, False),
        ("if.skip in een eiland springt eruit", skip(2 * n, 0xFF) + add(True) + add(), 0, False),
        ("voorwaarde uit een tijdelijke buffer", skip(n, 0x7F, TMP) + add(), 0, False),
        ("voorwaarde buiten de cellen", skip(n, 0x7F, CELLS) + add(), 0, False),
        ("if.skip met een uitgangsbuffer", skip(n, 0) + add(), 0, False),
        ("if.hold zonder buffer", add() + hold(0x7F), 0, False),
        ("if.hold in een eiland", add() + hold(0xFF), 0, False),
        ("if.hold in het blokdeel", hold() + add(), len(hold()), False),
        ("if.hold met een voorwaarde uit een buffer", add() + hold(0, TMP), 0, False),
    ]
    h = Harness7()
    connect(h)
    for name, prog, ctl, good in cases:
        h.send(proto.msg_reset())
        h.events.clear()
        for m in (proto.msg_prog_write(0, prog), proto.msg_prog_commit(len(prog), 0, ctl)):
            h.send(m)
        h.run(4)
        ok("controle: " + name, (not h.errors()) == good, h.errors())
    # de sprong zelf, met een voorwaarde die de cel is: 0 = overslaan
    h.send(proto.msg_reset()); h.events.clear()
    prog = skip(n) + add()
    h.send(proto.msg_mem_write(20, [1.0, 2.0])); h.send(proto.msg_prog_write(0, prog)); h.send(proto.msg_prog_commit(len(prog), 0, 0))
    h.run(4); a = h.cells[11]
    h.send(proto.msg_mem_write(10, [1.0])); h.run(4)
    ok("sprong: 0 slaat over, 1 rekent", (a, h.cells[11]) == (0.0, 3.0), (a, h.cells[11]))
    h.close()


def test_canvas():
    """Een if maken door te typen, een selectie erin zetten, uitklappen, ongedaan maken."""
    from canvas import parse_box_text
    from canvas_base import BoxTextError
    cv = Canvas()
    ok("[if stem]: een if met een naam", (lambda r: (r[0]["kind"], r[1]))(parse_box_text("if stem")) == ("if", ["stem"]))
    for txt in ("if 1 2", "if 1", "if a b"):
        try:
            parse_box_text(txt); e = None
        except BoxTextError as x:
            e = str(x)
        ok(f"[{txt}]: verwijst naar ?", e is not None and "?" in e, e)
    ok("if(c, a, b) met haakjes blijft kiezen", parse_box_text("if(, 1, 5)")[0]["name"] == "?")
    cv.new_box(40, 40)
    cv.commit_edit("if")
    u = next(u for u, n in cv.graph.nodes.items() if TYPES[n["type"]]["kind"] == "if")
    ok("nieuwe if: een ingang, de voorwaarde", n_inputs_of(cv.graph.nodes[u], TYPES[cv.graph.nodes[u]["type"]]) == 1)
    ok("openen en terug", cv.enter(u) is not False and cv.path == [u] and cv.leave())
    cv = Canvas(); g = cv.graph
    a, k = g.add_node("adc", [0], (10, 10)), g.add_node("knob", [], (200, 10))
    m, c = g.add_node("*", [], (10, 90)), g.add_node("abs", [], (10, 150))
    d = g.add_node("dac", [0], (10, 260))
    g.nodes[m]["rate"] = "sample"
    g.connect(a, m, 0); g.connect(k, m, 1); g.connect(m, c, 0); g.connect(c, d, 0)
    before = json.dumps(g.to_dict(), sort_keys=True)
    cv.sel = {m, c}
    ok("selectie in een if", cv.menu_do("encapsulate_if"), cv.msg)
    f = next(u for u, n in cv.graph.nodes.items() if TYPES[n["type"]]["kind"] == "if")
    g = cv.graph
    ok("... ingang 0 is vrij, de andere schuiven op", sorted((l[0], l[2]) for l in g.links if l[1] == f) == [(a, 1), (k, 2)], g.links)
    ok("... de rate van een box gaat mee", any(n.get("rate") == "sample" for n in g.nodes[f]["sub"].nodes.values()))
    ok("... compileert (staat uit)", err(g) is None, err(g))
    g.connect(k, f, 0)
    ok("menu van een if: openen, uitklappen, naam", [w for w, _ in cv.menu_items(cv.rect(f)[0] + 5, cv.rect(f)[1] + 10)][:3]
       == ["enter", "explode", "rename"])
    ok("uitklappen", cv.menu_do("explode"), cv.msg)
    ok("... dezelfde boxen en draden", len(cv.graph.nodes) == 5 and len(cv.graph.links) == 4, cv.graph.links)
    cv.undo(); cv.undo()
    ok("Ctrl+Z zet alles terug", json.dumps(cv.graph.to_dict(), sort_keys=True) == before)


def main():
    for t in (test_block, test_audio, test_nested, test_const_cond, test_buffer, test_loops, test_z_hold, test_dac_through, test_errors, test_diff, test_always_on,
              test_store, test_validation, test_canvas):
        try:
            t()
        except Exception as e:                                       # noqa: BLE001
            import traceback
            traceback.print_exc()
            ok(f"{t.__name__} zonder uitzondering", False, repr(e))
    print(f"{PASS} geslaagd, {FAIL} mislukt")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
