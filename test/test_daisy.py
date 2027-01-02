"""Systeemtest voor de Daisy-bibliotheek: echte C++-kern (op de PC) gestuurd met de echte Python-compiler en het v7-protocol.
Draaien:  python3 test/test_daisy.py
"""
import json
import math
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sim7 import Harness7, ref_op7, ref_bufidx, f32, SR                         # noqa: E402
import protocol as proto                                            # noqa: E402
from dumpread import DumpReader                                     # noqa: E402
from devcommon import prep_cap                                      # noqa: E402
from compiler import from_raw, IDLE_SKIP, Graph, GraphError, Device, LOOKUP, TYPES, build_mc_table, flatten, grid_cells  # noqa: E402

PASS = FAIL = 0


def ok(name, cond, info=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"FAIL: {name} {info}")


def connect(h):
    """PING -> PONG -> Device geconfigureerd zoals de editor dat doet."""
    h.events.clear()
    h.send(proto.msg_ping())
    pong = proto.decode_pong(h.of("PONG")[-1])
    dev = Device()
    dev.configure(pong)
    return dev, pong


def setup(g, h=None):
    h = h or Harness7()
    dev, pong = connect(h)
    c = dev.compile(g)
    h.send_all(dev.frames(c))
    return h, dev, c


def close(a, b, tol=1e-4):
    return abs(a - b) <= tol + 2e-5 * abs(b)


# ---- 1. protocol -------------------------------------------------------------------------------------
def test_protocol():
    h = Harness7()
    dev, p = connect(h)
    L = proto.SPEC["limits"]
    ok("PONG: versie", p["version"] == proto.SPEC["protocol_version"], str(p["version"]))
    ok("PONG: limieten", (p["cells"], p["out_cells"], p["prog_bytes"], p["meta_bytes"]) == (L["cells"], L["out_cells"], L["prog_bytes"], L["meta_bytes"]), str(p))
    ok("PONG: samplerate", p["sample_rate"] == 48000 and p["flags"] & 1, str(p))
    names = {TYPES[i]["name"] for i in p["supported"]}
    ok("PONG: alleen-editor-nodes niet ondersteund", not names & {"module", "inlet", "outlet"}, str(names & {"module", "inlet", "outlet"}))
    ok("PONG: adc/dac/midi ondersteund", {"audio.in", "audio.out", "bus.audio.in", "bus.audio.out", "scale", "midi.cc", "midi.noteout", "mtof", "+", "const", "bus.join"} <= names)
    ok("Device: limieten uit PONG", (dev.cells, dev.out_cells, dev.prog_bytes, dev.meta_bytes) == (L["cells"], L["out_cells"], L["prog_bytes"], L["meta_bytes"]))
    # celwaarden zijn float32
    ok("to_raw is float32", proto.to_raw(0.1) == f32(0.1) and proto.to_raw(1234.5678) == f32(1234.5678))
    h.send(proto.msg_mem_write(5, [0.25, -3.5, 1e6]))
    ok("MEM_WRITE float", h.cells[5:8] == [0.25, -3.5, 1e6], str(h.cells[5:8]))
    h.events.clear()
    h.send(proto.msg_settings(20))
    ok("SETTINGS zonder fout", not h.errors())
    h.send(proto.msg_settings(0))
    ok("SETTINGS div 0 -> BAD_VALUE", ("BAD_VALUE", 0) in h.errors(), str(h.errors()))
    h.events.clear()
    h.send(proto.msg_mem_write(L["cells"] - 1, [1.0]))
    h.send(bytes([0]))   # lege frame
    ok("MEM_WRITE laatste cel kan", not h.errors() or h.errors()[0][0] != "BAD_ADDR", str(h.errors()))
    h.events.clear()
    h.send(proto.encode_frame(proto.CMD["MEM_WRITE"], struct.pack("<HB1f", L["cells"], 1, 1.0)))
    ok("MEM_WRITE buiten geheugen", ("BAD_ADDR", L["cells"]) in h.errors(), str(h.errors()))
    h.events.clear()
    h.send(proto.encode_frame(99, b""))
    ok("onbekend commando", ("BAD_CMD", 99) in h.errors(), str(h.errors()))
    h.close()


# ---- 2. elke node tegen de referentie (ingangen via adc, uitvoer via dac, 64 samples per blok) -----------------------
def rand_val(r):
    k = r.random()
    if k < 0.15: return 0.0
    if k < 0.3: return r.choice([1.0, -1.0, 2.0, 0.5, -0.5, 3.0])
    return r.randint(-256, 256) / 16.0


def test_nodes():
    h = Harness7()
    for spec in proto.SPEC["nodes"]:
        if spec.get("dsp") or spec.get("internal") or spec["kind"] in ("const", "mc", "virtual") or spec["imm"] or spec.get("widget") or spec.get("viewer") or spec.get("grid") or "pc" in spec["targets"] or spec["name"].startswith("midi.") or spec["name"] in ("noise", "samplerate", "blocksize", "uptime", "ticks2samps", "samps2ticks") or spec["strs"]:
            continue
        cname, nin = spec["cname"], len(spec["inputs"])
        for seed in range(3):
            r = random.Random(seed * 1000 + spec["id"])
            g = Graph()
            srcs = [g.add_node("adc", [k]) for k in range(nin)]
            op = g.add_node(spec["name"], [spec["nums"][0]["default"] if spec["count"] != "in" else nin - 1] if spec["count"] else [])
            for k, s in enumerate(srcs):
                g.connect(s, op, k)
            dac = g.add_node("dac", [0])
            g.connect(op, dac, 0)
            h.send(proto.msg_reset())
            dev, _ = connect(h)
            c = dev.compile(g)
            h.send_all(dev.frames(c))
            st = [0.0] * spec["state"]
            bad = None
            for block in range(4):
                cols = [[] for _ in range(nin)]
                for _ in range(64):
                    vals = [rand_val(r) for _ in range(nin)]
                    if cname in ("WRAP", "FOLD", "CLIP", "ACC") and r.random() < 0.8:
                        vals[1], vals[2] = sorted(vals[1:3])
                    if cname == "COUNTER":
                        vals[0] = r.choice([0.0, 1.0, -1.0, 0.5, 3.0]); vals[1], vals[2] = float(r.randint(-3, 3)), float(r.randint(3, 9))
                        vals[3] = 1.0 if r.random() < 0.1 else 0.0
                    if cname in ("POSDELTA", "NEGDELTA"):
                        vals[1], vals[2] = float(r.randint(-3, 0)), float(r.randint(1, 4))
                    if cname == "SAH":
                        vals[0] = r.choice([0.0, 1.0, -1.0])
                    if cname == "SLIDE":
                        vals[1], vals[2] = r.choice([0, 0.5, 1, 2, 5, 10, 32]), r.choice([0, 0.5, 1, 2, 5, 10, 32])
                    if cname in ("PHASOR", "LFO"):
                        vals[0] = float(r.randint(-2000, 2000))
                    if cname == "PHASOR":
                        vals[1] = r.choice([0.0, 0.25, -0.4, 1.7]); vals[2] = 1.0 if r.random() < 0.1 else 0.0
                    if cname == "LATCH":
                        vals[1] = r.choice([0.0, 1.0])
                    if cname in ("BAND", "BOR", "BXOR", "BNOT", "SHL", "SHR"):
                        vals = [float(r.randint(-40, 40)) for _ in range(nin)]
                        if cname in ("SHL", "SHR"): vals[1] = float(r.randint(-2, 20))
                    if cname == "MTOF":
                        vals[0] = float(r.randint(0, 127))
                    for k in range(nin):
                        cols[k].append(f32(vals[k]))
                for k in range(nin):
                    h.adc(k, cols[k])
                outs = h.run(64)[0]
                for i in range(64):
                    v = [cols[k][i] for k in range(nin)]
                    exp, st = ref_op7(cname, v, st)
                    if cname in ("PHASOR", "LFO") and cname == "PHASOR":
                        d = abs(outs[i] - exp)
                        good = min(d, 1 - d) < 2e-4
                    else:
                        good = close(outs[i], exp, 1e-3)
                    if not good:
                        bad = (block, i, v, outs[i], exp)
                        break
                if bad:
                    break
            ok(f"node {spec['name']} (seed {seed}) = referentie", bad is None, str(bad))
    h.close()


# ---- 2b. noise en systeemconstanten --------------------------------------------------------------------
def test_sysnodes():
    g = Graph()
    n1, n2 = g.add_node("noise"), g.add_node("noise")
    sr, bs, tk = g.add_node("samplerate"), g.add_node("blocksize"), g.add_node("uptime")
    for k, src in enumerate((n1, n2, sr, bs, tk)):
        g.connect(src, g.add_node("dac", [k]), 0)
    h, dev, c = setup(g)
    o1 = h.run(1000)
    a, b = o1[0], o1[1]
    ok("noise binnen -1..1", min(a) >= -1.0 and max(a) < 1.0, f"{min(a)} {max(a)}")
    mean = sum(a) / len(a)
    var = sum(x * x for x in a) / len(a)
    ok("noise: gemiddelde ~0, variantie ~1/3", abs(mean) < 0.1 and abs(var - 1 / 3) < 0.06, f"{mean} {var}")
    ok("noise: geen herhaling in 1000 samples", len(set(a)) > 990)
    ok("twee noise-nodes verschillen", sum(1 for x, y in zip(a, b) if x == y) < 5)
    ok("samplerate", all(v == 48000.0 for v in o1[2]))
    ok("blocksize", all(v == 1000.0 for v in o1[3]), str(o1[3][:3]))
    ok("ticks telt samples", o1[4][:3] == [0.0, 1.0, 2.0] and o1[4][-1] == 999.0, str(o1[4][-2:]))
    o2 = h.run(64)
    ok("ticks loopt door over blokken, blocksize volgt", o2[4][0] == 1000.0 and o2[3][0] == 64.0, str((o2[4][0], o2[3][0])))
    h.close()


def test_counter_sah():
    g = Graph()
    inc = g.add_node("adc", [0])
    cn = g.add_node("counter", [0, 3])
    g.connect(inc, cn, 0)
    ctl, sig = g.add_node("adc", [1]), g.add_node("adc", [2])
    g.connect(g.add_node("adc", [3]), cn, 3)                # reset
    sh = g.add_node("sah"); g.connect(ctl, sh, 0); g.connect(sig, sh, 1)
    for k, src in enumerate((cn, sh)):
        g.connect(src, g.add_node("dac", [k]), 0)
    h, dev, c = setup(g)
    h.adc(0, [1.0]); h.adc(1, [0, 0, 1, 0, 0, 0, 0, 1]); h.adc(2, [5, 6, 7, 8, 9, 10, 11, 12]); h.adc(3, [0.0])
    o = h.run(8)
    ok("counter 0..3 (max exclusief), inc 1: meteen de nieuwe stand", o[0] == [1, 2, 0, 1, 2, 0, 1, 2], str(o[0]))
    ok("sah: volgt sig zolang ctrl <> 0, houdt vast", o[1] == [0, 0, 7, 7, 7, 7, 7, 12], str(o[1]))
    h.close()
    # stappen tellen met een trigger, zoals een sequencer: de nieuwe stap in dezelfde sample als de trigger; reset naar min
    g = Graph()
    cn = g.add_node("counter", [2, 6])
    g.connect(g.add_node("adc", [0]), cn, 0); g.connect(g.add_node("adc", [1]), cn, 3)
    g.connect(cn, g.add_node("dac", [0]), 0)
    h, dev, c = setup(g)
    h.adc(0, [0, 1, 0, 0, 1, 1, 1, 1, 0, 0, 1, 0]); h.adc(1, [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0])
    o = h.run(12)
    ok("counter 2..6: begint op min, telt bij de trigger, loopt om, reset > 0 houdt hem op min",
       o[0] == [2, 3, 3, 3, 4, 5, 2, 3, 2, 2, 3, 3], str(o[0]))
    h.close()


def test_buffers():
    h = Harness7()
    def prog(parts):
        g = Graph()
        g.add_node("buffer", ["b", 4])
        parts(g)
        return g
    D = {}
    def run_g(g, adcs, n):
        dev = D["dev"]
        h.send_all(dev.frames(dev.compile(g)))
        for k, v in adcs.items(): h.adc(k, v)
        return h.run(n)
    for mode in ("clip", "wrap", "fold", "zero"):
        idxs, vals = [-1, 4, 5, 2, 7, -6, 0, 1], [1, 2, 3, 4, 5, 6, 7, 8]
        def wp(g):
            a, b = g.add_node("adc", [0]), g.add_node("adc", [1])
            w = g.add_node("write", ["b", mode]); g.connect(a, w, 0); g.connect(b, w, 1)
            g.connect(w, g.add_node("dac", [0]), 0)
        D["dev"], _ = connect(h)
        o = run_g(prog(wp), {0: [float(i) for i in idxs], 1: [float(v) for v in vals]}, 8)
        ok(f"write {mode}: uitgang = grootte", o[0] == [4.0] * 8)
        mem = [0.0] * 4
        for i, v in zip(idxs, vals):
            j = ref_bufidx(i, 4, mode)
            if j is not None: mem[j] = float(v)
        def rp(g):
            a = g.add_node("adc", [0])
            r = g.add_node("read", ["b", "clip"]); g.connect(a, r, 0)
            g.connect(r, g.add_node("dac", [0]), 0)
        o = run_g(prog(rp), {0: [0.0, 1.0, 2.0, 3.0]}, 4)
        ok(f"write {mode}: inhoud klopt", o[0] == mem, f"{o[0]} {mem}")
        def rp2(g):
            a = g.add_node("adc", [0])
            r = g.add_node("read", ["b", mode]); g.connect(a, r, 0)
            g.connect(r, g.add_node("dac", [0]), 0)
        ridx = [-1, 4, 5, 7, -3, 2, 0.9, 3.5]
        o = run_g(prog(rp2), {0: ridx}, 8)
        exp = []
        for i in ridx:
            j = ref_bufidx(math.floor(i), 4, mode)
            exp.append(0.0 if j is None else mem[j])
        ok(f"read {mode}: buiten de buffer", o[0] == exp, f"{o[0]} {exp}")
    h.close()
    h = Harness7()
    # bus.read: kanaal k leest index k
    g = Graph()
    g.add_node("buffer", ["b", 4])
    for k in range(4):
        pass
    wi, wv = g.add_node("adc", [0]), g.add_node("adc", [1])
    w = g.add_node("write", ["b"]); g.connect(wi, w, 0); g.connect(wv, w, 1)
    cmb = g.add_node("bus.join", [3])
    for k in range(3):
        g.connect(g.add_node("const", [float(2 - k)]), cmb, k)
    mr = g.add_node("bus.read", ["b", "wrap", 3]); g.connect(cmb, mr, 0)
    g.connect(mr, g.add_node("bus.dac", [1, 2, 3]), 0)
    dev, _ = connect(h)
    h.send_all(dev.frames(dev.compile(g)))
    h.adc(0, [0.0, 1.0, 2.0, 3.0]); h.adc(1, [5.0, 6.0, 7.0, 8.0])
    o = h.run(4)
    ok("bus.read: drie kanalen uit de buffer (7 8 gelezen na de schrijf)", o[1][3] == 7.0 and o[2][3] == 6.0 and o[3][3] == 5.0, str((o[1], o[2], o[3])))
    h.close()
    h = Harness7()
    # inhoud blijft staan bij herpatchen met gelijke grootte, verdwijnt bij andere grootte
    g = Graph()
    g.add_node("buffer", ["m", 8])
    a, b = g.add_node("adc", [0]), g.add_node("adc", [1])
    w = g.add_node("write", ["m"]); g.connect(a, w, 0); g.connect(b, w, 1)
    g.connect(w, g.add_node("dac", [0]), 0)
    rd = g.add_node("read", ["m"]); g.connect(a, rd, 0)
    g.connect(rd, g.add_node("dac", [1]), 0)
    h, dev, c = setup(g)
    h.adc(0, [0, 1, 2, 3, 4, 5, 6, 7]); h.adc(1, [1, 2, 3, 4, 5, 6, 7, 8])
    h.run(8)
    h.adc(1, [0]); h.adc(0, [0, 1, 2, 3, 4, 5, 6, 7])
    # w schrijft nu 0 - maak een tweede patch zonder write die alleen leest
    g2 = Graph()
    g2.add_node("buffer", ["m", 8])
    a2 = g2.add_node("adc", [0]); rd2 = g2.add_node("read", ["m"]); g2.connect(a2, rd2, 0)
    g2.connect(rd2, g2.add_node("dac", [1]), 0)
    cc = dev.compile(g2)
    h.send_all(dev.frames(cc))
    o = h.run(8)
    ok("buffer-inhoud blijft bij patchen (zelfde grootte)", o[1] == [1, 2, 3, 4, 5, 6, 7, 8], str(o[1]))
    g3 = Graph()
    g3.add_node("buffer", ["m", 9])
    a3 = g3.add_node("adc", [0]); rd3 = g3.add_node("read", ["m"]); g3.connect(a3, rd3, 0)
    g3.connect(rd3, g3.add_node("dac", [1]), 0)
    cc = dev.compile(g3)
    h.send_all(dev.frames(cc))
    o = h.run(8)
    ok("buffer met andere grootte begint leeg", o[1] == [0.0] * 8, str(o[1]))
    h.close()


def test_gate_selector():
    N = 64
    ctl = [((i * 7) % 23) / 2 - 1.25 for i in range(N)]               # -1,25 .. 9,75 in stappen van een half: ook buiten het bereik
    sig = [1.0 + i for i in range(N)]
    for n in (1, 3, 8):
        g = Graph()
        c, a = g.add_node("adc", [0]), g.add_node("adc", [1])
        ga = g.add_node("gate", [n]); g.connect(c, ga, 0); g.connect(a, ga, 1)
        for k in range(n):
            m = g.add_node("*"); g.connect(ga, m, 0, k); g.connect(g.add_node("const", [2]), m, 1)
            g.connect(m, g.add_node("dac", [k]), 0)
        se = g.add_node("selector", [n]); g.connect(c, se, 0)
        for k in range(n):
            p = g.add_node("+"); g.connect(a, p, 0); g.connect(g.add_node("const", [1000.0 * k]), p, 1); g.connect(p, se, 1 + k)
        g.connect(se, g.add_node("dac", [9]), 0)
        h, dev, cc = setup(g)
        h.adc(0, ctl); h.adc(1, sig)
        o = h.run(N)
        pick = [int(x) if 0 <= x < n else None for x in ctl]
        ok(f"gate {n}: elke uitgang per sample", all(o[k][i] == (2 * sig[i] if pick[i] == k else 0.0) for k in range(n) for i in range(N)))
        ok(f"selector {n}: de gekozen ingang per sample", all(o[9][i] == (0.0 if pick[i] is None else sig[i] + 1000.0 * pick[i]) for i in range(N)))
        ok(f"gate/selector {n}: audio-ingang, dus sample-rate", ga not in cc.ctrl and se not in cc.ctrl)
        d = get_dump(h)
        dev2, _ = connect(h)
        g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
        args = {TYPES[x["type"]]["name"]: x["args"] for x in g2.nodes.values()}
        ok(f"adopt: gate en selector {n} krijgen hun aantal uit de draden", args["gate"] == [max(n, 2)] and args["selector"] == [max(n, 2)], str(args))
        h.close()
    # terug naar de vorige sample binnen een lus (eiland): zelfde uitkomst per sample
    g = Graph()
    c, a = g.add_node("adc", [0]), g.add_node("adc", [1])
    p, z = g.add_node("+"), g.add_node("z")
    ga, se = g.add_node("gate", [3]), g.add_node("selector", [2])
    g.connect(a, p, 0); g.connect(z, p, 1); g.connect(c, ga, 0); g.connect(p, ga, 1)
    g.connect(c, se, 0); g.connect(ga, se, 1, 0); g.connect(ga, se, 2, 1); g.connect(se, z, 0)
    g.connect(p, g.add_node("dac", [0]), 0); g.connect(ga, g.add_node("dac", [1]), 0, 2)
    h, dev, cc = setup(g)
    ctl = [float(i // 5 % 3) for i in range(N)]
    h.adc(0, ctl); h.adc(1, [1.0] * N)
    o, y, w0, w1 = h.run(N), 0.0, [], []
    for x in ctl:
        v = 1.0 + y
        w0.append(v); w1.append(v if x == 2 else 0.0)
        y = v if x < 2 else 0.0
    ok("gate en selector in een lus", o[0] == w0 and o[1] == w1, str(o[0][:20]))
    h.close()
    g = Graph()
    k1, k2 = g.add_node("knob", [0, 3]), g.add_node("knob", [0, 1])
    ga, se = g.add_node("gate", [4]), g.add_node("selector", [2])
    for u in (ga, se): g.connect(k1, u, 0); g.connect(k2, u, 1)
    g.connect(ga, g.add_node("dac", [0]), 0, 1); g.connect(se, g.add_node("dac", [1]), 0)
    h, dev, cc = setup(g)
    ok("gate/selector met alleen knoppen: block-rate", ga in cc.ctrl and se in cc.ctrl)
    h.close()
    for name, bad in (("gate", 0), ("gate", 9), ("selector", 9), ("selector", 2.5), ("selector", -1)):
        g = Graph(); g.add_node(name, [bad])
        try:
            Device().compile(g); e = ""
        except GraphError as x:
            e = str(x)
        ok(f"{name} {bad}: duidelijke melding", "choose 1 to 8" in e, e)


def test_buffer_adopt():
    g = Graph()
    g.add_node("buffer", ["loop", 100])
    a, b = g.add_node("adc", [0]), g.add_node("adc", [1])
    w = g.add_node("write", ["loop", "fold"]); g.connect(a, w, 0); g.connect(b, w, 1)
    r = g.add_node("read", ["loop"]); g.connect(a, r, 0)
    mr = g.add_node("bus.read", ["loop", "wrap", 2]); g.connect(a, mr, 0)
    g.connect(r, g.add_node("dac", [0]), 0)
    g.connect(mr, g.add_node("bus.dac", [1, 2]), 0)
    h, dev, c = setup(g)
    send_meta(h, full_meta(g, c, dev))
    h.run(8)
    d = get_dump(h)
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    by = {}
    for n in g2.nodes.values(): by.setdefault(TYPES[n["type"]]["name"], []).append(n["args"])
    ok("adopt: buffer b0 100, write b0 fold, read b0", by.get("buffer") == [["b0", 100.0]] and by.get("write") == [["b0", "fold"]] and len(by.get("read", [])) == 3, str(by))
    c2 = dev2.compile(g2, dry=True)
    def core_len(prog):                          # zonder tmp.get/tmp.put: die hangen af van wie welke cel leest
        pc, n = 0, 0
        while pc < len(prog):
            sp = TYPES[prog[pc]]
            il = 4 + (2 if sp["state"] else 0) + 2 * len(sp["inputs"]) + (1 if sp["imm"] else 0) + sp["immlen"]
            n += 0 if sp["name"] in ("tmp.get", "tmp.put") else il
            pc += il
        return n
    ok("adopt + hercompileren: even lang programma (bus.read komt als losse reads terug)", core_len(c2.program) == core_len(c.program), (c.program.hex(), c2.program.hex()))
    # fouten
    for bad, frag in ((lambda g: g.add_node("read", ["nope"]), "does not exist"), (lambda g: (g.add_node("buffer", ["x", 5]), g.add_node("buffer", ["x", 6])), "already declared"),
                      (lambda g: g.add_node("buffer", ["big", 2000000]), "does not fit")):
        gb = Graph(); bad(gb)
        try:
            dev2.compile(gb, dry=True); msg = ""
        except Exception as e:                                                                  # noqa: BLE001
            msg = str(e)
        ok(f"foutmelding: {frag}", frag in msg, msg)
    h.close()


def test_activity():
    g = Graph()
    g.connect(g.add_node("adc", [0]), g.add_node("dac", [3]), 0)
    h, dev, c = setup(g)
    h.adc(0, [0.5, -0.25])
    h.run(64)
    h.cmd("MIDI 144 60 100"); h.cmd("MIDI 144 61 100"); h.cmd("MIDI 176 1 5")
    h.events.clear()
    h.cmd("POLL 100000"); h.cmd("POLL 100100")
    ev = h.of("ACTIVITY")
    ok("ACTIVITY komt voorbij", len(ev) >= 1)
    a = proto.decode_activity(ev[0])
    ok("piek ingang 0 = 0.5, uitgang 3 = 0.5", a["in"][0] == 127 and a["out"][3] == 127 and a["in"][1] == 0 and a["out"][0] == 0, str(a))
    ok("3 MIDI-berichten in, 0 uit", a["midi_in"] == 3 and a["midi_out"] == 0, str(a))
    ok("ACTIVITY: laatste MIDI-bericht en volgnummer", a.get("last") == (176, 1, 5) and a.get("last_seq") == 3, str(a))
    ok("ACTIVITY: nog niets verzonden", a.get("last_out") == (0, 0, 0) and a.get("last_out_seq") == 0, str(a))
    h.events.clear(); h.cmd("POLL 100300")
    a2 = proto.decode_activity(h.of("ACTIVITY")[0])
    ok("na het bericht beginnen de tellers opnieuw", a2["in"][0] == 0 and a2["midi_in"] == 0, str(a2))
    st = proto.decode_stats(h.of("STATS")[-1]) if h.of("STATS") else None
    h.cmd("POLL 102000")
    st = proto.decode_stats(h.of("STATS")[-1])
    ok("STATS bevat de blokgrootte", st["blocksize"] == 64, str(st))
    h.close()


def test_midi_in():
    """midi.in (block-rate): vier uitgangen (status, d1, d2, nieuw); elk bericht krijgt een eigen tick, ook als er meer in een
    blok binnenkomen (de rest wacht in de ring van 64)."""
    g = Graph()
    mi = g.add_node("midi.in")
    for k in range(4):
        g.connect(mi, g.add_node("dac", [k]), 0, k)
    h, dev, c = setup(g)
    out = h.run(4)
    ok("midi.in zonder bericht: alles 0", all(out[k] == [0.0] * 4 for k in range(4)), str(out[:4]))
    def ticks(n):                                                    # n ticks van 2 samples: per uitgang de waarde per tick
        o = [[list(c) for c in h.run(2)] for _ in range(n)]
        ok_same = all(x[k][0] == x[k][1] for x in o for k in range(4))  # block-rate: de hele tick dezelfde waarde
        return [[x[k][0] for x in o] for k in range(4)], ok_same
    h.cmd("MIDI 176 74 127"); h.cmd("MIDI 145 60 100"); h.cmd("MIDI 224 0 64")
    out, same = ticks(6)
    ok("drie berichten in een blok: elk in een eigen tick", same and out[0][:4] == [176, 145, 224, 224] and out[1][:3] == [74, 60, 0] and out[2][:3] == [127, 100, 64], str(out[:3]))
    ok("'nieuw' is 1 in alleen de tick van het bericht", out[3] == [1, 1, 1, 0, 0, 0], str(out[3]))
    h.cmd("MIDIRAW 903c00")                                          # noot aan met aanslag 0: ruw blijft het 0x90
    out, _ = ticks(2)
    ok("ruw: noot aan met aanslag 0 blijft status 0x90", out[0][0] == 144 and out[1][0] == 60 and out[2][0] == 0 and out[3] == [1, 0], str(out[:4]))
    for i in range(70):
        h.cmd(f"MIDI 176 1 {i}")
    out, _ = ticks(80)
    ok("volle ring: 63 berichten komen aan, de rest valt weg", sum(out[3]) == 63 and out[2][62] == 62 and out[2][79] == 62, str((sum(out[3]), out[2][60:66])))
    h.events.clear(); h.cmd("MIDI 178 7 99"); h.cmd("POLL 100000")
    a = proto.decode_activity(h.of("ACTIVITY")[-1])
    ok("ACTIVITY: laatste bericht voor de editor", a.get("last") == (178, 7, 99), str(a))
    mid = next(n["id"] for n in proto.SPEC["nodes"] if n["name"] == "midi.in")
    h.events.clear()
    h.send(proto.msg_prog_write(0, bytes([mid]) + (dev.out_cells - 2).to_bytes(2, "little") + bytes([0x7F]))); h.send(proto.msg_prog_commit(4, 0))
    ok("midi.in met dst + 4 buiten de boxcellen: BAD_ADDR", ("BAD_ADDR", 0) in h.errors(), str(h.errors()))
    h.close()


def test_recall_consts():
    """Laden uit de Daisy met de complete patch, nadat de patch is aangepast: const-boxes (ook die van lookup en in een
    subpatch) komen terug, en een andere waarde in zo'n box raakt een gewone constante met dezelfde waarde niet."""
    from compiler import pack_patch, patch_offset, unpack_patch

    def meta_of(root, c, dev):
        meta = bytearray(dev.meta_bytes)
        for u, cell in c.out_cell.items():                                  # posities, zoals de editor (alleen bovenste niveau)
            if u in root.nodes:
                meta[2 * cell], meta[2 * cell + 1] = 1, 1
        pk = pack_patch(root, c, dev._s.bufs)
        off = patch_offset(len(meta))
        meta[off:off + len(pk)] = pk
        return bytes(meta)

    def load(h, meta):
        d = get_dump(h)
        dev2, _ = connect(h)
        prog = bytes(d["prog"][:d["plen"]])
        dev2.adopt(d["plen"], d["watch"], prog, d["cells"], meta, d.get("ctrl", 0))
        return dev2, dev2.recall(unpack_patch(meta), prog, d["cells"])

    g = Graph()
    h, dev, c = setup(g)                                                    # eerst leeg gestuurd, daarna aangepast
    sb = Graph()
    i0 = sb.add_node("inlet", [0])
    k = sb.add_node("const", [0.5])
    pl = sb.add_node("+")
    sb.connect(i0, pl, 0); sb.connect(k, pl, 1); sb.connect(pl, sb.add_node("outlet", [0]), 0)
    p = g.add_node("patcher", ["sub"]); g.nodes[p]["sub"] = sb
    a = g.add_node("adc", [0])
    g.connect(a, p, 0); g.connect(p, g.add_node("dac", [0]), 0)
    m = g.add_node("*", [0.5]); g.connect(a, m, 0); g.connect(m, g.add_node("dac", [1]), 0)   # gewone constante 0.5
    k2 = sb.add_node("const", [0.0]); pl2 = sb.add_node("+")                 # aanpassen na het eerste sturen
    sb.connect(i0, pl2, 0); sb.connect(k2, pl2, 1)
    sb.connect(pl2, sb.add_node("outlet", [1]), 0); g.connect(p, g.add_node("dac", [2]), 0); g.outlets[(p, max(g.nodes), 0)] = 1
    lk = g.add_node("lookup", [1.0, 2.0, 3.0]); g.connect(a, lk, 0); g.connect(lk, g.add_node("dac", [3]), 0)
    c = dev.compile(g); h.send_all(dev.frames(c))
    try:
        dev2, g2 = load(h, meta_of(g, c, dev))
        ok("recall na aanpassen: subpatch en lookup komen terug", sorted(TYPES[n["type"]]["name"] for n in g2.nodes.values()
           if TYPES[n["type"]]["kind"] in ("sub", "macro")) == ["lookup", "module"])
    except GraphError as e:
        ok("recall na aanpassen: subpatch en lookup komen terug", False, str(e))
        h.close()
        return
    sb2 = next(n["sub"] for n in g2.nodes.values() if TYPES[n["type"]]["kind"] == "sub")
    kk = next(u for u, n in sb2.nodes.items() if TYPES[n["type"]]["name"] == "const" and n["args"] == [0.5])
    sb2.nodes[kk]["args"] = [0.25]                                          # alleen deze box
    c2 = dev2.compile(g2); h.send_all(dev2.frames(c2))
    h.adc(0, [2.0])
    o = h.run(1)
    ok("const-box veranderd: subpatch 2.25, gewone constante blijft 0.5 (2*0.5=1), lookup[2]=3",
       close(o[0][0], 2.25) and close(o[1][0], 1.0) and close(o[3][0], 3.0), str([o[i][0] for i in range(4)]))
    h.close()


def test_sysex():
    """midi.sysexoutbuf (buffer als sysex, flank of steeds) en midi.sysexout (tekst, bytes en ingangen; klapt open tot een
    buffer en midi.sysexoutbuf). Bytes: afgerond en begrensd op 0..127; een negatieve waarde sluit de buffer af."""
    from compiler import pack_patch, patch_offset, unpack_patch
    g = Graph()
    g.add_node("buffer", ["sx", 5.0])
    for i, v in enumerate([65, 66, 200.4, -1, 9]):
        w = g.add_node("write", ["sx"]); g.connect(g.add_node("const", [float(i)]), w, 0); g.connect(g.add_node("const", [float(v)]), w, 1)
    fl = g.add_node("midi.sysexoutbuf", ["sx"]); g.connect(g.add_node("adc", [0]), fl, 0); g.connect(fl, g.add_node("dac", [0]), 0)
    st = g.add_node("midi.sysexoutbuf", ["sx", "always"]); g.connect(g.add_node("adc", [1]), st, 0)
    h, dev, c = setup(g)
    # MIDI uit is block-rate: een tick per h.run(1), en een audio-ingang komt een tick later aan (zijn laatste sample)
    o = []
    for v in (0, 1, 1, 0, 1, 0):
        h.adc(0, [v]); h.adc(1, [0]); o.append(h.run(1)[0][0])
    h.cmd("SXOUT")
    ok("sysexoutbuf flank: bij elke stijging, 200.4 -> 127, -1 sluit af", h.sysex_out == [bytes.fromhex("f041427ff7")] * 2, str(h.sysex_out))
    ok("sysexoutbuf geeft gate door (een tick later)", o == [0.0, 0.0, 1.0, 1.0, 0.0, 1.0], str(o))
    h.sysex_out.clear()
    h.adc(0, [0]); h.adc(1, [1])
    for _ in range(31):                                               # steeds: elke tick een bericht (30 x 5 bytes past)
        h.run(1)
    h.cmd("SXOUT")
    n = len(h.sysex_out)
    ok("sysexoutbuf steeds: elke tick een bericht zolang gate hoog is", n == 30 and all(m == bytes.fromhex("f041427ff7") for m in h.sysex_out), str(n))
    h.adc(1, [0]); h.run(1); h.cmd("SXOUT")                         # deze tick ziet nog de 1 van de vorige
    h.sysex_out.clear()
    h.run(1); h.run(1); h.cmd("SXOUT")
    ok("steeds stopt als gate 0 is", h.sysex_out == [], str(h.sysex_out))
    h.close()
    # een volle uitgang: het bericht wacht in de box (flank) tot er ruimte is, en gaat nooit half
    g = Graph()
    g.add_node("buffer", ["big", 200.0])
    fl = g.add_node("midi.sysexoutbuf", ["big"]); g.connect(g.add_node("adc", [0]), fl, 0)
    h, dev, c = setup(g)
    for k in range(6):                                               # 6 x 202 bytes: de vijfde past niet meer (1023 vrij)
        h.adc(0, [0]); h.run(1); h.adc(0, [1]); h.run(1)
    h.run(1)                                                         # de laatste stijging komt een tick later aan
    h.cmd("SXOUT")
    ok("volle uitgang: 5 berichten van 202 bytes, de rest wacht", len(h.sysex_out) == 5 and all(len(m) == 202 for m in h.sysex_out), str([len(m) for m in h.sysex_out]))
    h.sysex_out.clear()
    h.adc(0, [1]); h.run(1); h.cmd("SXOUT")
    ok("... en gaat na het leeghalen alsnog (een keer)", len(h.sysex_out) == 1, str(len(h.sysex_out)))
    h.close()
    # verandering met een bericht langer dan er in past (254 bytes): wat er niet in gaat telt ook niet als verandering
    g = Graph()
    g.add_node("buffer", ["lang", 600.0])
    for i, src in ((10, g.add_node("adc", [0])), (280, g.add_node("const", [5.0]))):
        w = g.add_node("write", ["lang"]); g.connect(g.add_node("const", [float(i)]), w, 0); g.connect(src, w, 1)
    g.connect(g.add_node("const", [1.0]), g.add_node("midi.sysexoutbuf", ["lang", "change"]), 0)
    h, dev, c = setup(g)
    sent = []
    for x in (1, 1, 1, 2, 2, 2):
        h.sysex_out.clear(); h.adc(0, [x]); h.run(48); h.run(48); h.cmd("SXOUT"); sent.append([(len(m), m[11]) for m in h.sysex_out])
    ok("sysexoutbuf verandering, helft van 300 elementen: alleen versturen als er iets verandert", sent[1:] == [[], [], [(256, 2)], [], []] and sent[0][-1] == (256, 1) and not h.errors(), str(sent))
    h.close()
    # midi.sysexout: tekst, vaste byte en twee ingangen; versturen bij het laden en als een ingang verandert
    g = Graph()
    sx = g.add_node("midi.sysexout", ["ab", None, 65.0, None])
    g.connect(g.add_node("adc", [0]), sx, 0); g.connect(g.add_node("adc", [1]), sx, 1)
    h, dev, c = setup(g)
    for x in (3, 3, 3, 4.6, 4.6, 200, -5, -5):                      # elke waarde een eigen tick: hij vergelijkt per tick
        h.adc(0, [x]); h.adc(1, [0]); h.run(1)
    h.cmd("SXOUT")
    got = [m.hex() for m in h.sysex_out]
    ok("sysexout: bij het laden en bij elke verandering, met de nieuwe waarde (4.6 -> 5, 200 -> 127, -5 -> 0)",
       got[-4:] == ["f0616203410" + "0f7", "f0616205410" + "0f7", "f061627f410" + "0f7", "f0616200410" + "0f7"], str(got))
    h.sysex_out.clear()
    h.adc(0, [0]); h.adc(1, [7]); h.run(1); h.run(1); h.cmd("SXOUT")
    ok("sysexout: tweede ingang", [m.hex() for m in h.sysex_out] == ["f0616200410" + "7f7"], str([m.hex() for m in h.sysex_out]))
    h.sysex_out.clear()
    h.adc(0, [1, 2, 3, 9]); h.adc(1, [7] * 4); h.run(4); h.run(1); h.cmd("SXOUT")
    ok("sysexout: veranderingen binnen een blok geven een bericht, met de waarde van de laatste sample",
       [m.hex() for m in h.sysex_out] == ["f0616209410" + "7f7"], str([m.hex() for m in h.sysex_out]))
    meta = bytearray(dev.meta_bytes)
    for u, cell in c.out_cell.items():
        meta[2 * cell], meta[2 * cell + 1] = 1, 1
    pk = pack_patch(g, c, dev._s.bufs); off = patch_offset(len(meta)); meta[off:off + len(pk)] = pk
    d = get_dump(h)
    dev2, _ = connect(h)
    prog = bytes(d["prog"][:d["plen"]])
    g2 = dev2.adopt(d["plen"], d["watch"], prog, d["cells"], bytes(meta), d.get("ctrl", 0))
    ok("adopt: plat met midi.sysexoutbuf verandering, zelfde programma", dev2.compile(g2, dry=True).program == prog
       and any(TYPES[n["type"]]["name"] == "midi.sysexoutbuf" and n["args"][1:] == ["change"] for n in g2.nodes.values()))
    try:
        g3 = dev2.recall(unpack_patch(bytes(meta)), prog, d["cells"])
        ok("recall: midi.sysexout komt terug", [n["args"] for n in g3.nodes.values() if TYPES[n["type"]]["name"] == "midi.sysexout"] == [["ab", None, 65.0, None]])
    except GraphError as e:
        ok("recall: midi.sysexout komt terug", False, str(e))
    h.close()
    try:
        Device().compile(Graph.from_dict({"version": 2, "nodes": [{"uid": 1, "type": "midi.sysexoutbuf", "args": ["nergens"], "pos": [0, 0]}], "links": []}), dry=True)
        ok("sysexoutbuf zonder buffer: fout", False)
    except GraphError as e:
        ok("sysexoutbuf zonder buffer: fout", "does not exist" in str(e), str(e))


def test_lookup_bank():
    """lookup (vaste tabel, idx naar beneden afgerond, clip) en bank (een ingang per plek in een buffer), op de echte kern."""
    from compiler import pack_patch, unpack_patch, PATCH_OFF
    g = Graph()
    g.add_node("param", ["fb", 0.25])                         # een parameter, gebruikt in een waarde van lookup
    a = g.add_node("adc", [0])
    lk = g.add_node("lookup", [4.0, 5.0, {"expr": "fb*32"}, 3.0]); g.connect(a, lk, 0)
    g.connect(lk, g.add_node("dac", [0]), 0); g.connect(lk, g.add_node("dac", [1]), 0, 1)
    bk = g.add_node("bank", ["seq", 3.0])
    g.connect(g.add_node("adc", [1]), bk, 0); g.connect(g.add_node("adc", [2]), bk, 2)   # plek 1 open: 0
    g.connect(bk, g.add_node("dac", [2]), 0)
    r = g.add_node("read", ["seq"]); g.connect(g.add_node("adc", [3]), r, 0); g.connect(r, g.add_node("dac", [3]), 0)
    h, dev, c = setup(g)
    h.adc(0, [-1.0, 0.0, 0.9, 1.0, 2.0, 2.99, 3.0, 9.0]); h.adc(1, [10.0] * 8); h.adc(2, [30.0] * 8); h.adc(3, [0.0, 1.0, 2.0, 5.0, -2.0, 0.0, 1.0, 2.0])
    o = h.run(8)
    ok("lookup: waarden met afronden naar beneden en clip (parameter fb*32 = 8)", o[0] == [4.0, 4.0, 4.0, 5.0, 8.0, 8.0, 3.0, 3.0], str(o[0]))
    ok("lookup: tweede uitgang = aantal waarden", o[1] == [4.0] * 8, str(o[1]))
    ok("bank: uitgang = grootte", o[2] == [3.0] * 8, str(o[2]))
    ok("bank: read seq leest de ingangen (open plek = 0, buiten de buffer clip)", o[3][1:] == [0.0, 30.0, 30.0, 10.0, 10.0, 0.0, 30.0], str(o[3]))
    ok("geen fouten van de MCU", not h.of("ERROR"))
    meta = bytearray(full_meta_flat(c, dev))                  # terug uit de MCU: met de patch in de meta komen lookup en bank terug
    pk = pack_patch(g, c, dev._s.bufs)
    meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
    send_meta(h, bytes(meta))
    d = get_dump(h)
    dev2, _ = connect(h)
    dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    g2 = dev2.recall(unpack_patch(bytes(d["meta"])), bytes(d["prog"][:d["plen"]]), d["cells"])
    names = sorted(TYPES[n["type"]]["name"] for n in g2.nodes.values())
    ok("recall: lookup en bank komen terug, zelfde programma", "lookup" in names and "bank" in names
       and dev2.compile(g2, dry=True).program == c.program, str(names))
    dev3, _ = connect(h)                                     # zonder de patch: gewone boxes die hetzelfde doen
    g3 = dev3.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(full_meta_flat(c, dev)), d.get("ctrl", 0))
    by = {}
    for n in g3.nodes.values():
        by.setdefault(TYPES[n["type"]]["name"], []).append(n["args"])
    ok("adopt zonder patch: buffers, writes en reads", len(by.get("buffer", [])) == 2 and len(by.get("write", [])) == 7
       and len(by.get("read", [])) == 2, str({k: len(v) for k, v in by.items()}))
    for bad, frag in ((lambda g: (g.add_node("bank", ["x", 4.0]), g.add_node("buffer", ["x", 4.0])), "already declared"),
                      (lambda g: g.add_node("lookup", []), "give the values"),
                      (lambda g: g.add_node("lookup", [1.0, {"expr": "onbekend"}]), "lookup:"),
                      (lambda g: g.add_node("bank", ["x", 100.0]), "size 1 to 64"),
                      (lambda g: g.add_node("bank", []), "give a name")):
        gb = Graph(); bad(gb)
        try:
            dev2.compile(gb, dry=True); msg = ""
        except Exception as e:                                                                  # noqa: BLE001
            msg = str(e)
        ok(f"foutmelding: {frag}", frag in msg, msg)
    h.close()


def test_patch_in_meta():
    """De complete patch (subpatch met naam) gaat via META_WRITE naar de Daisy, overleeft SAVE + herstart en komt via DUMP terug."""
    from compiler import pack_patch, unpack_patch, PATCH_OFF
    g = Graph()
    p_ = g.add_node("patcher", ["gain"], (10, 10)); sg = g.nodes[p_]["sub"]
    i_ = sg.add_node("inlet", pos=(0, 0)); ml = sg.add_node("*", [0.5], (0, 40)); o_ = sg.add_node("outlet", pos=(0, 100))
    sg.connect(i_, ml, 0); sg.connect(ml, o_, 0)
    ad = g.add_node("adc", [0], (10, 0)); da = g.add_node("dac", [0], (10, 200))
    g.connect(ad, p_, 0); g.connect(p_, da, 0)
    h, dev, c = setup(g)
    meta = bytearray(full_meta_flat(c, dev))
    pk = pack_patch(g, c, dev._s.bufs)
    meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
    send_meta(h, bytes(meta))
    h.events.clear(); h.send(proto.msg_save()); h.poll(3000)
    ok("SAVE met de patch in de meta: het beeld neemt de meta tot de laatste gebruikte byte", h.of("SAVED") and PATCH_OFF + len(pk) < h.flash < 16384, str(h.flash))
    h.cmd("REBOOT")
    d = get_dump(h)
    ok("dump stuurt de meta maar tot de laatste gebruikte byte", sum(len(proto.decode_dump(pl)[1][1]) for pl in h.of("DUMP") if proto.decode_dump(pl)[0] == proto.DUMP_META) < 2 * PATCH_OFF)
    rec = unpack_patch(bytes(d["meta"]))
    ok("na herstart: patch terug uit de dump", rec is not None and rec["patch"] == g.to_dict())
    dev2, _ = connect(h)
    dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    g2 = dev2.recall(rec, bytes(d["prog"][:d["plen"]]), d["cells"])
    ok("recall: subpatch 'gain' en zelfde programma", g2.nodes[p_]["args"] == ["gain"] and dev2.compile(g2, dry=True).program == c.program)
    h.close()


def full_meta_flat(c, dev):
    meta = bytearray(dev.meta_bytes)
    for u, cell in c.out_cell.items():
        meta[2 * cell], meta[2 * cell + 1] = 1, 1
    return bytes(meta)


def test_subpatch():
    from canvas import Canvas
    def build():
        cv = Canvas(); g = cv.graph
        a = g.add_node("adc", [0], (10, 10)); b = g.add_node("adc", [1], (150, 10))
        m = g.add_node("*", [], (10, 80)); k = g.add_node("clip", [-0.5, 0.5], (10, 140)); n = g.add_node("neg", [], (10, 200))
        d0, d1 = g.add_node("dac", [0], (10, 260)), g.add_node("dac", [1], (120, 260))
        g.connect(a, m, 0); g.connect(b, m, 1); g.connect(m, k, 0); g.connect(k, n, 0); g.connect(k, d1, 0); g.connect(n, d0, 0)
        return cv, (m, k)
    cv, grp = build()
    h, dev, c = setup(cv.root)
    xa = [f32(math.sin(i / 5)) for i in range(32)]; xb = [f32(1.0 + (i % 3)) for i in range(32)]
    h.adc(0, xa); h.adc(1, xb)
    ref = h.run(32)
    cv2, grp2 = build()
    cv2.sel = set(grp2)
    ok("samennemen van * en clip", cv2.encapsulate())
    P = next(iter(cv2.sel))
    h2, dev2, c2 = setup(cv2.root, h)
    h2.adc(0, xa); h2.adc(1, xb)
    out = h2.run(32)
    ok("subpatch: dezelfde audio als zonder subpatch", out[0] == ref[0] and out[1] == ref[1], str((out[0][:4], ref[0][:4])))
    # slider in een subpatch en wisselen van structuur zonder audiogat
    g = Graph()
    p_ = g.add_node("patcher", ["demo"], (0, 0)); sg = g.nodes[p_]["sub"]
    i_ = sg.add_node("inlet", pos=(0, 0)); sl = sg.add_node("slider", [0, 1], (0, 40)); ml = sg.add_node("*", [], (0, 160)); o_ = sg.add_node("outlet", pos=(0, 220))
    sg.nodes[sl]["val"] = 0.25
    sg.connect(i_, ml, 0); sg.connect(sl, ml, 1); sg.connect(ml, o_, 0)
    ad = g.add_node("adc", [0], (0, 0)); da = g.add_node("dac", [0], (0, 300))
    g.connect(ad, p_, 0); g.connect(p_, da, 0)
    h3, dev3, c3 = setup(g, h2)
    h3.adc(0, [1.0, 2.0, -4.0, 8.0])
    out = h3.run(4)
    ok("slider in subpatch werkt (stand 0.25)", out[0] == [0.25, 0.5, -1.0, 2.0], str(out[0]))
    # een slider met een draad is een statusbalk: hij toont de waarde, en de ingang gaat ongewijzigd door
    gl = Graph()
    ad = gl.add_node("adc", [0], (0, 0)); s0 = gl.add_node("slider", [0, 1], (0, 50)); s1 = gl.add_node("slider", [-1, 1], (0, 100))
    gl.nodes[s0]["val"] = 0.9
    da = gl.add_node("dac", [0], (0, 300)); gl.connect(ad, s0, 0); gl.connect(s0, s1, 0); gl.connect(s1, da, 0)
    h5, _, c5 = setup(gl)
    h5.adc(0, [0.5, -0.8, 0.25, -0.25])
    out = h5.run(4)
    cells = get_dump(h5)["cells"]
    ok("slider met draad: geeft het signaal door", all(close(p, q) for p, q in zip(out[0], [0.5, -0.8, 0.25, -0.25])), str(out[0]))
    ok("slider met draad: toont de waarde", cells[c5.views[s0]] == -0.25 and cells[c5.views[s1]] == -0.25,
       str((cells[c5.views[s0]], cells[c5.views[s1]])))
    # fout in subpatch wordt gemeld op de patcher
    sg.add_node("write", ["nope"], (50, 300))
    try:
        dev3.compile(g, dry=True); msg = ""
    except Exception as e:                                                                   # noqa: BLE001
        msg = (e.uid, getattr(e, "inner_uid", None), str(e))
    ok("fout in subpatch: gemeld op de patcher-box", msg and msg[0] == p_ and msg[1] is not None, str(msg))
    h3.close()


# ---- 3. audio-IO -------------------------------------------------------------------------------------------
def test_audio():
    g = Graph()
    a0, a3 = g.add_node("adc", [0]), g.add_node("adc", [3])
    k = g.add_node("const", [0.5])
    mul = g.add_node("*"); g.connect(a0, mul, 0); g.connect(k, mul, 1)
    add = g.add_node("+"); g.connect(mul, add, 0); g.connect(a3, add, 1)
    d0, d7 = g.add_node("dac", [0]), g.add_node("dac", [7])
    g.connect(add, d0, 0); g.connect(a3, d7, 0)
    h, dev, c = setup(g)
    x0 = [f32(math.sin(i / 3)) for i in range(48)]
    x3 = [f32(i / 50.0) for i in range(48)]
    h.adc(0, x0); h.adc(3, x3)
    out = h.run(48)
    ok("dac 0 = 0.5*adc0 + adc3", all(close(out[0][i], 0.5 * x0[i] + x3[i], 1e-6) for i in range(48)))
    ok("dac 7 = adc3", all(f32(out[7][i]) == x3[i] for i in range(48)))
    ok("ongebruikte uitgangen zijn 0", all(all(v == 0 for v in out[ch]) for ch in (1, 2, 3, 4, 5, 6, 8, 9)))
    # alle 10 in/uit
    g = Graph()
    for n in range(10):
        a, d = g.add_node("adc", [n]), g.add_node("dac", [9 - n])
        g.connect(a, d, 0)
    h.send(proto.msg_reset())
    dev, _ = connect(h)
    c = dev.compile(g)
    h.send_all(dev.frames(c))
    for n in range(10):
        h.adc(n, [float(n + 1)])
    out = h.run(4)
    ok("10 ingangen -> 10 uitgangen (omgedraaid)", all(out[9 - n] == [float(n + 1)] * 4 for n in range(10)), str(out))
    # bus.adc / bus.dac met combine/split
    g = Graph()
    ma = g.add_node("bus.adc", [0, 1, 2])
    gain = g.add_node("*", [2]); g.connect(ma, gain, 0)
    md = g.add_node("bus.dac", [5, 6, 7]); g.connect(gain, md, 0)
    h.send(proto.msg_reset())
    dev, _ = connect(h)
    c = dev.compile(g)
    h.send_all(dev.frames(c))
    for n in range(10): h.adc(n, [0.0])
    h.adc(0, [1.0]); h.adc(1, [2.0]); h.adc(2, [3.0])
    out = h.run(2)
    ok("gewone node (* 2) na bus.adc ziet alleen kanaal 1", out[5][0] == 2.0, str(out[5]))
    # gewone nodes zien alleen kanaal 1; het laatste kanaal wordt gekopieerd naar de lege kanalen van bus.dac
    ok("bus.dac kopieert laatste kanaal bij te weinig kanalen", out[5] == out[6] == out[7], str((out[5], out[6], out[7])))
    g = Graph()
    ma = g.add_node("bus.adc", [0, 1, 2]); md = g.add_node("bus.dac", [5, 6, 7]); g.connect(ma, md, 0)
    h.send(proto.msg_reset())
    dev, _ = connect(h)
    c = dev.compile(g)
    h.send_all(dev.frames(c))
    out = h.run(1)
    ok("bus.adc -> bus.dac kanaal voor kanaal", (out[5][0], out[6][0], out[7][0]) == (1.0, 2.0, 3.0), str((out[5], out[6], out[7])))
    # fouten: een node die de firmware niet meldt in PONG
    g = Graph(); g.add_node("mtof", [60])
    try:
        dev, _ = connect(h)
        dev.supported.discard(LOOKUP["mtof"]["id"])
        dev.compile(g)
        ok("niet ondersteunde node wordt geweigerd", False)
    except GraphError as e:
        ok("niet ondersteunde node wordt geweigerd", "does not know 'mtof'" in str(e), str(e))
    h.close()


# ---- 4. MIDI ----------------------------------------------------------------------------------------------
def test_midi_note():
    """midi.note geeft elk notenbericht letterlijk door; midi.keys erachter onthoudt de ingedrukte toetsen."""
    g = Graph()
    mn = g.add_node("midi.note", [2.0]); mk = g.add_node("midi.keys"); m2 = g.add_node("midi.note")
    for k in range(3):
        g.connect(mn, g.add_node("dac", [float(k)]), 0, k); g.connect(mn, mk, k, k); g.connect(mk, g.add_node("dac", [3.0 + k]), 0, k)
    g.connect(g.add_node("adc", [0]), m2, 0); g.connect(m2, g.add_node("dac", [6]), 0, 1)       # kanaal via een draad
    h, dev, c = setup(g)
    h.adc(0, [3.0] * 2)

    def tick(raw=""):
        """(gate, pitch, vel x 127) van midi.note en van midi.keys na een tick."""
        if raw:
            h.cmd("MIDIRAW " + raw)
        o = [x[0] for x in h.run(2)]
        return tuple(round(v * (127 if k % 3 == 2 else 1), 3) for k, v in enumerate(o[:6]))
    note, keys = (lambda r: r[:3]), (lambda r: r[3:])
    ok("midi.note: begin alles 0", tick() == (0,) * 6)
    ok("note-on", tick("913c64") == (1, 60, 100) * 2 and tick() == (1, 60, 100) * 2)
    ok("tweede noot erbij", tick("914032") == (1, 64, 50) * 2)
    r = tick("814007")
    ok("note-off letterlijk: gate 0, zijn noot en zijn vel", note(r) == (0, 64, 7), str(r))
    ok("midi.keys: terug naar de vorige toets met zijn eigen vel", keys(r) == (1, 60, 100), str(r))
    r = tick("913c00")
    ok("note-on met vel 0 blijft een note-on; midi.keys: losgelaten, pitch en vel blijven staan", note(r) == (1, 60, 0) and keys(r) == (0, 60, 100), str(r))
    ok("ander kanaal: niets", note(tick("903e40")) == (1, 60, 0) and note(tick("803e40")) == (1, 60, 0))
    ok("kanaal via een draad", tick("924305") and h.out[6][0] == 67.0, str(h.out[6]))
    tick("913c64"); h.cmd("MIDIRAW 813c00913c64")                     # uit en aan in een blok: elk een eigen tick
    r = [tick()[0::3] for _ in range(3)]
    ok("uit en aan in een blok: de gate gaat een tick omlaag", r == [(0, 0), (1, 1), (1, 1)], str(r))
    h.cmd("MIDIRAW " + "".join(f"b1{x:02x}00" for x in range(40)) + "915032")
    ok("noten wachten niet op andere berichten", note(tick()) == (1, 80, 50))
    tick("813c00"); r = tick("815000")
    ok("een toets midden uit de rij en dan alles los", keys(r) == (0, 80, 50), str(r))
    for i in range(33):
        r = tick(f"91{20 + i:02x}{i + 1:02x}")
    ok("33 toetsen: de laatste telt", keys(r) == (1, 52, 33), str(r))
    for i in range(32, 0, -1):
        r = tick(f"81{20 + i:02x}00")
    ok("33 toetsen: 32 onthouden, de oudste is vergeten", keys(r) == (0, 21, 2), str(r))
    ok("midi.note is een instructie met drie uitgangen", len(c.chan[mn]) == 3 and not h.errors(), str(h.errors()))
    d = get_dump(h)
    dev3, _ = connect(h)
    g3 = dev3.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(full_meta_flat(c, dev)), d.get("ctrl", 0))
    ok("adopt: zelfde programma", dev3.compile(g3, dry=True).program == c.program
       and sorted(TYPES[n["type"]]["name"] for n in g3.nodes.values() if TYPES[n["type"]]["name"].startswith("midi.")) == ["midi.keys", "midi.note", "midi.note"])
    h.close()
    # een onzinnig aantal toetsen in de toestand: de box blijft binnen zijn eigen cellen
    for n in (33.0, 1000.0, 1e30, -5.0, math.nan, math.inf):
        g = Graph()
        mn = g.add_node("midi.note", [1.0]); mk = g.add_node("midi.keys")
        for k in range(3):
            g.connect(mn, mk, k, k); g.connect(mk, g.add_node("dac", [float(k)]), 0, k)
        h, dev, c = setup(g)
        pc = next(p for p in c.offsets if TYPES[c.program[p]]["name"] == "midi.keys")
        st = struct.unpack_from("<H", c.program, pc + 4)[0]
        h.send(proto.msg_mem_write(st, [n]))
        before = h.cells[st + 34:]
        h.cmd("MIDIRAW 903c64"); h.run(1)
        o = [x[0] for x in h.run(1)][:3]
        ok(f"midi.keys met {n} toetsen in de toestand: de nieuwe toets telt, de cellen erachter blijven", o[:2] == [1.0, 60.0] and close(o[2], 100 / 127) and 1 <= h.cells[st] <= 32 and h.cells[st + 34:] == before,
           str((o, h.cells[st])))
        h.close()


def test_midi():
    g = Graph()
    cc = g.add_node("midi.cc", [2, 74]); mn = g.add_node("midi.note", [2]); mk = g.add_node("midi.keys"); bend = g.add_node("midi.bend", [2])
    for k in range(3):
        g.connect(mn, mk, k, k)
    nbs = {n: g.add_node("num") for n in ("cc", "pitch", "vel", "gate", "bend")}
    pitch, vel, gate = nbs["pitch"], nbs["vel"], nbs["gate"]
    for n, u, o in (("cc", cc, 0), ("pitch", mk, 1), ("vel", mk, 2), ("gate", mk, 0), ("bend", bend, 0)):
        g.connect(u, nbs[n], 0, o)
    h, dev, c = setup(g)

    def val(u):
        h.run(1)
        return h.cells[c.out_cell[u]]
    ok("begintoestand: alles 0", all(val(u) == 0 for u in (cc, pitch, vel, gate, bend)))
    h.cmd("MIDI 177 74 127")                                    # CC 74 op kanaal 1 (status 0xB1)
    ok("cc 127 -> 1", close(val(cc), 1.0))
    h.cmd("MIDI 177 74 64")
    ok("cc 64 -> 64/127", close(val(cc), 64 / 127))
    h.cmd("MIDI 176 74 1")                                      # ander kanaal: geen effect
    h.cmd("MIDI 177 75 1")                                      # ander cc: geen effect
    ok("andere kanaal/cc beinvloedt niets", close(val(cc), 64 / 127))
    h.cmd("MIDI 145 60 100")                                    # note on ch1 (0x91)
    ok("noot-aan: pitch 60, vel 100/127, gate 1", val(pitch) == 60 and close(val(vel), 100 / 127) and val(gate) == 1)
    h.cmd("MIDI 145 64 50")
    ok("tweede noot: pitch 64, gate 1", val(pitch) == 64 and val(gate) == 1)
    h.cmd("MIDI 129 64 0")                                      # note off
    ok("loslaten laatste: terug naar 60, gate nog 1", val(pitch) == 60 and val(gate) == 1)
    h.cmd("MIDI 145 60 0")                                      # note on met velocity 0 = off
    ok("note-on vel 0 = note-off: gate 0, pitch blijft", val(gate) == 0 and val(pitch) == 60)
    h.cmd("MIDI 225 0 64")                                      # pitch bend midden (0x2000)
    ok("bend midden = 0", val(bend) == 0)
    h.cmd("MIDI 225 127 127")
    ok("bend max ~ +1", close(val(bend), 8191 / 8192))
    h.cmd("MIDI 225 0 0")
    ok("bend min = -1", val(bend) == -1.0)
    # ruwe stroom met running status en realtime
    h.cmd("MIDIRAW b14a10f84b20")                               # CC74=16, realtime, running status CC75=32 -> hier: cc 0x4a=74 eerst
    ok("ruwe stroom: cc 74 = 16", close(val(cc), 16 / 127), str(val(cc)))
    h.cmd("MIDIRAW 9143704300"); h.run(1)                                # note on 0x43 vel 0x70, running status note 0x43 vel 0 = off
    ok("running status: noot aan en weer uit", val(gate) == 0 and val(pitch) == 67, str((val(gate), val(pitch))))
    h.cmd("MIDIRAW f07f01f7b14a08")      # sysex wordt overgeslagen
    ok("sysex overgeslagen, daarna normaal", close(val(cc), 8 / 127), str(val(cc)))
    h.close()

    # uitgaande MIDI
    g = Graph()
    src = g.add_node("adc", [0]); gt = g.add_node("adc", [1]); nt = g.add_node("adc", [2])
    co = g.add_node("midi.ccout", [4, 20]); g.connect(src, co, 0)
    no = g.add_node("midi.noteout", [3, 0.5]); g.connect(nt, no, 0); g.connect(gt, no, 1)
    h, dev, c = setup(g)
    h.adc(0, [0.0]); h.adc(1, [0.0]); h.adc(2, [60.0])
    h.run(2); h.run(2); h.cmd("MOUT")
    ok("eerste ccout stuurt waarde 0", (0xB3, 20, 0) in h.midi_out, str(h.midi_out))
    h.midi_out.clear()
    h.run(5); h.cmd("MOUT")
    ok("onveranderd: niets", h.midi_out == [], str(h.midi_out))
    h.adc(0, [0.5]); h.run(1); h.run(1); h.cmd("MOUT")      # MIDI uit is block-rate: een audio-ingang komt een tick later aan
    ok("ccout 0.5 -> 64", h.midi_out == [(0xB3, 20, 64)], str(h.midi_out))
    h.events.clear(); h.cmd("POLL 200000")
    a = proto.decode_activity(h.of("ACTIVITY")[-1])
    ok("ACTIVITY: laatst verzonden MIDI-bericht en volgnummer", a.get("last_out") == (0xB3, 20, 64) and a.get("last_out_seq") == 4, str(a))
    h.midi_out.clear()
    h.adc(1, [1.0]); h.run(1); h.run(1); h.cmd("MOUT")
    ok("gate omhoog: note-on kanaal 2, nootnummer 60, vel 0.5 -> 64", h.midi_out == [(0x92, 60, 64)], str(h.midi_out))
    h.midi_out.clear()
    h.adc(2, [62.0]); h.run(1); h.run(1); h.cmd("MOUT")
    ok("andere noot bij hoge gate: alleen note-on 62", h.midi_out == [(0x92, 62, 64)], str(h.midi_out))
    h.midi_out.clear()
    h.adc(1, [0.0]); h.run(1); h.run(1); h.cmd("MOUT")
    ok("gate omlaag: note-off 62, met zijn vel", h.midi_out == [(0x82, 62, 64)], str(h.midi_out))
    h.midi_out.clear()
    for _ in range(80): h.run(1)
    for k in range(64):                                    # een bericht per tick
        h.adc(0, [float(k & 1)]); h.run(1)
    h.cmd("MOUT")
    ok("wisselend ccout: berichten komen aan (ring loopt niet vast)", len(h.midi_out) >= 40, str(len(h.midi_out)))
    h.close()


def test_midi_out_inputs():
    """Elke ingang van midi.noteout, midi.ccout en midi.nrpnout verstuurt als hij het bericht verandert."""
    def box(name, vals):
        g = Graph(); u = g.add_node(name); ns = []
        for k, v in enumerate(vals):
            ns.append(g.add_node("num", [])); g.nodes[ns[-1]]["val"] = float(v); g.connect(ns[-1], u, k)
        h, dev, _c = setup(g); h.run(4); h.cmd("MOUT")

        def put(**kw):
            """in0=..., in2=...: die ingangen veranderen (in dezelfde tick); geeft wat eruit komt."""
            h.midi_out.clear()
            for k, v in kw.items():
                g.nodes[ns[int(k[2:])]]["val"] = float(v)
            h.send_all(dev.frames(dev.compile(g))); h.run(8); h.cmd("MOUT")
            return list(h.midi_out)
        first = list(h.midi_out)
        return h, first, put

    h, first, put = box("midi.noteout", (60, 0, 1, 1))
    ok("noteout: begin: gate laag is een note-off", first == [(0x80, 60, 127)], str(first))
    ok("noteout: gate laag: elke ingang stuurt een note-off", (put(in0=61), put(in2=4), put(in3=0.5)) == ([(0x80, 61, 127)], [(0x83, 61, 127)], [(0x83, 61, 64)]))
    ok("noteout: gate aan: note-on", put(in1=1) == [(0x93, 61, 64)])
    ok("noteout: gate hoog: elke ingang stuurt een note-on", (put(in2=6), put(in3=1), put(in0=62)) == ([(0x95, 61, 64)], [(0x95, 61, 127)], [(0x95, 62, 127)]))
    ok("noteout: alles tegelijk: een keer", put(in0=50, in2=1, in3=0.5) == [(0x90, 50, 64)])
    ok("noteout: hetzelfde bericht: niets", put(in3=0.501) == [] and put(in1=2) == [])
    ok("noteout: vel 0 blijft 0", put(in3=0) == [(0x90, 50, 0)])
    ok("noteout: gate uit, met noot, vel en kanaal van dat moment", put(in1=0, in0=51, in2=16, in3=1) == [(0x8F, 51, 127)])
    h.close()

    h, first, put = box("midi.ccout", (0.5, 3, 20))
    ok("ccout: begin", first == [(0xB2, 20, 64)], str(first))
    ok("ccout: waarde, kanaal en nummer", (put(in0=1), put(in1=4), put(in2=21)) == ([(0xB2, 20, 127)], [(0xB3, 20, 127)], [(0xB3, 21, 127)]))
    ok("ccout: hetzelfde bericht: niets", put(in0=0.999) == [] and put(in2=21.4) == [])
    ok("ccout: hoogste kanaal en nummer", put(in1=16, in2=127) == [(0xBF, 127, 127)])
    ok("ccout: kanaal begrensd op 1..16", put(in1=99) == [] and put(in1=-3) == [(0xB0, 127, 127)] and put(in1=0) == [] and put(in1=1) == [])
    h.close()

    h, first, put = box("midi.nrpnout", (1, 1, 300, 14))
    ok("nrpnout: begin", first == [(0xB0, 99, 2), (0xB0, 98, 44), (0xB0, 6, 127), (0xB0, 38, 127)], str(first))
    ok("nrpnout: kanaal", put(in1=16) == [(0xBF, 99, 2), (0xBF, 98, 44), (0xBF, 6, 127), (0xBF, 38, 127)])
    ok("nrpnout: nummer", put(in2=16383) == [(0xBF, 99, 127), (0xBF, 98, 127), (0xBF, 6, 127), (0xBF, 38, 127)])
    ok("nrpnout: bits", put(in3=7) == [(0xBF, 99, 127), (0xBF, 98, 127), (0xBF, 6, 127)])
    ok("nrpnout: hetzelfde: niets", put(in2=16383.2) == [])
    h.close()


def test_midi_clock():
    """midi.clock: clock met deler, run, start en continue; song position; ook midden in een ander bericht."""
    g = Graph()
    boxes = [g.add_node("midi.clock"), g.add_node("midi.clock", [6])]
    for b, u in enumerate(boxes):
        for k in range(4):
            g.connect(u, g.add_node("dac", [4 * b + k]), 0, k)
    cc = g.add_node("midi.cc", [1, 7]); g.connect(cc, g.add_node("dac", [8]), 0)
    h, dev, c = setup(g)

    def tick(raw=""):
        if raw:
            h.cmd("MIDIRAW " + raw)
        o = h.run(2)
        return tuple(int(o[k][0]) for k in range(8)) if all(x[0] == x[1] for x in o[:8]) else None

    def clocks(n):
        """n clocks, elk in een eigen tick: bij welke komt er een puls uit [midi.clock 6]? (en de tick erna is hij weer weg)"""
        r = [(tick("f8"), tick()) for _ in range(n)]
        ok("clock: elke clock een tick, daarna 0", all(a[0] == 1 and b[0] == 0 and b[4] == 0 for a, b in r), str(r))
        return [k for k, (a, _) in enumerate(r) if a[4]]
    ok("clock: begin alles 0", tick() == (0,) * 8)
    ok("start: puls en run 1", tick("fa") == (0, 1, 1, 0) * 2 and tick() == (0, 1, 0, 0) * 2)
    ok("deler 6: de eerste clock na start en dan elke zesde", clocks(14) == [0, 6, 12])
    ok("stop: run 0, geen puls", tick("fc") == (0,) * 8)
    clocks(3)                                                        # clock na stop: telt niet mee voor continue
    ok("continue: puls en run 1", tick("fb") == (0, 1, 0, 1) * 2)
    ok("continue telt verder waar stop was (14 -> 18)", clocks(6) == [4])
    tick("fc"); tick("f20100"); tick("fb")                           # song position 1 zestiende = clock 6
    ok("song position: continue begint op die plek", clocks(7) == [0, 6])
    clocks(2); tick("fa")
    ok("start midden in de maat: opnieuw tellen", clocks(7) == [0, 6])
    ok("start en clock in dezelfde tick", tick("faf8") == (1, 1, 1, 0) * 2 and tick() == (0, 1, 0, 0) * 2)
    ok("clock midden in een CC en in sysex", tick("b0f807f87f")[0] == 1 and close(h.out[8][0], 1.0) and tick("f001f802f7")[0] == 1)
    tick("b00700"); tick("f20000"); tick("0740")                     # na song position geldt running status niet meer
    ok("song position stopt running status", h.out[8][0] == 0.0, str(h.out[8]))
    ok("active sensing en andere systeemberichten: niets", tick("fef6f10af9") == (0, 1, 0, 0) * 2)
    h.events.clear(); h.cmd("MIDIRAW fcf8f8"); h.cmd("POLL 100000")
    a = proto.decode_activity(h.of("ACTIVITY")[-1])
    ok("ACTIVITY: stop wel, clock niet", a.get("last") == (0xFC, 0, 0), str(a))
    tick("fa"); g.nodes[boxes[1]]["args"] = [0.0]; h.send_all(dev.frames(dev.compile(g))); tick()
    ok("deler 0 telt als 1", clocks(3) == [0, 1, 2])
    ok("geen fouten", not h.errors(), str(h.errors()))
    h.close()


def test_midi_nrpn():
    """midi.nrpn (14 en 7 bit, RPN zet NRPN uit, ander kanaal/parameter) en midi.nrpnout (groep van 4/3 CC's, alleen bij verandering)."""
    g = Graph()
    hi = g.add_node("midi.nrpn", [2, 300]); lo = g.add_node("midi.nrpn", [2, 300, 7]); other = g.add_node("midi.nrpn", [2, 301])
    nbs = {u: g.add_node("num") for u in (hi, lo, other)}
    for u, nb in nbs.items():
        g.connect(u, nb, 0)
    h, dev, c = setup(g)

    def val(u):
        h.run(1)
        return h.cells[c.out_cell[u]]

    def nrpn(ch, num, msb, lsb=None):
        st = 0xB0 | ch
        h.cmd(f"MIDI {st} 99 {num >> 7}"); h.cmd(f"MIDI {st} 98 {num & 127}"); h.cmd(f"MIDI {st} 6 {msb}")
        if lsb is not None:
            h.cmd(f"MIDI {st} 38 {lsb}")
    ok("nrpn begintoestand 0", val(hi) == 0 and val(lo) == 0)
    nrpn(1, 300, 127, 127)
    ok("nrpn 300 = 16383 -> 1 (14 bit) en 1 (7 bit)", close(val(hi), 1.0) and close(val(lo), 1.0), str((val(hi), val(lo))))
    nrpn(1, 300, 64, 1)
    ok("nrpn 64/1 -> 8193/16383, 7 bit 64/127", close(val(hi), 8193 / 16383) and close(val(lo), 64 / 127), str((val(hi), val(lo))))
    def send(*msgs, ch=177):                                       # na elk bericht: (14 bits, 7 bits)
        r = []
        for cc, v in msgs:
            h.cmd(f"MIDI {ch} {cc} {v}"); r.append((round(val(hi) * 16383), round(val(lo) * 127)))
        return r

    def same(what, got, want):
        ok("nrpn: " + what, got == want, str(got))
    same("14 bits wacht op CC 38, 7 bits volgt CC 6", send((99, 2), (98, 44), (6, 63), (38, 127)), [(8193, 64), (8193, 64), (8193, 63), (8191, 63)])
    same("nummer blijft gekozen: alleen 6 en 38", send((6, 32), (38, 5)), [(8191, 32), (4101, 32)])
    same("alleen 38: grof deel blijft", send((38, 9)), [(4105, 32)])
    same("andere CC ertussen mag", send((6, 1), (7, 3), (38, 1)), [(4105, 1), (4105, 1), (129, 1)])
    h.cmd("MIDI 145 60 1"); h.cmd("MIDI 176 99 5")
    same("noot en ander kanaal ertussen mogen", send((38, 2)), [(130, 1)])
    same("98 voor 99", send((98, 45), (99, 2), (98, 44), (99, 2), (6, 2), (38, 0))[-1:], [(256, 2)])
    same("96 omhoog, 97 omlaag", send((96, 0), (96, 127), (97, 0)), [(257, 3), (258, 4), (257, 3)])
    same("38 na 96/97: grof deel van de waarde", send((38, 3)), [(259, 3)])
    same("96 na 6 zonder 38: fijn deel 0", send((6, 10), (96, 0)), [(259, 10), (1281, 11)])
    same("97 over een grens", send((38, 0), (97, 0)), [(1280, 11), (1279, 10)])
    same("96 en 97 stoppen op de grens", send((6, 127), (38, 127), (96, 0), (6, 0), (38, 0), (97, 0)),
         [(1279, 127), (16383, 127), (16383, 127), (16383, 0), (0, 0), (0, 0)])
    send((6, 1), (38, 1))
    same("na RPN niets", send((101, 0), (100, 0), (6, 9), (38, 9), (96, 0)), [(129, 1)] * 5)
    same("na RPN en weer 99/98: wel", send((99, 2), (98, 44), (38, 2))[-1:], [(130, 1)])
    same("na null niets", send((99, 127), (98, 127), (6, 9), (38, 9), (96, 0)), [(130, 1)] * 5)
    ok("andere parameter onaangeroerd", val(other) == 0)
    nrpn(0, 300, 1, 5)
    same("ander kanaal: geen effect", send((7, 0)), [(130, 1)])
    h.cmd("MIDIRAW b1630262" + "2d" + "067f2600")                   # ruwe stroom met running status: NRPN 2*128+45=301 = 127<<7
    ok("ruwe stroom met running status: nrpn 301", close(val(other), (127 << 7) / 16383), str(val(other)))
    h.close()

    g = Graph()
    src = g.add_node("adc", [0])
    o14 = g.add_node("midi.nrpnout", [3, 300]); g.connect(src, o14, 0)
    o7 = g.add_node("midi.nrpnout", [4, 129, 7]); g.connect(src, o7, 0)
    h, dev, c = setup(g)
    h.adc(0, [0.0]); h.run(2); h.cmd("MOUT")
    ok("eerste nrpnout stuurt de groep met waarde 0",
       h.midi_out == [(0xB2, 99, 2), (0xB2, 98, 44), (0xB2, 6, 0), (0xB2, 38, 0), (0xB3, 99, 1), (0xB3, 98, 1), (0xB3, 6, 0)], str(h.midi_out))
    h.midi_out.clear()
    h.run(5); h.cmd("MOUT")
    ok("nrpnout onveranderd: niets", h.midi_out == [], str(h.midi_out))
    h.adc(0, [0.5]); h.run(1); h.run(1); h.cmd("MOUT")
    ok("nrpnout 0.5 -> 8192 (64/0), 7 bit 64",
       h.midi_out == [(0xB2, 99, 2), (0xB2, 98, 44), (0xB2, 6, 64), (0xB2, 38, 0), (0xB3, 99, 1), (0xB3, 98, 1), (0xB3, 6, 64)], str(h.midi_out))
    h.midi_out.clear()
    for k in range(64):                                             # elke tick een andere waarde: meer dan de ring aankan
        h.adc(0, [float(k & 1)]); h.run(1)
    h.cmd("MOUT")
    mo, i, whole = h.midi_out, 0, True
    while i < len(mo):                                              # elke groep: 99, 98, 6 (en 38 op kanaal 2) op een kanaal
        want = [99, 98, 6, 38] if mo[i][0] == 0xB2 else [99, 98, 6]
        grp = mo[i:i + len(want)]
        whole = whole and [m[1] for m in grp] == want and all(m[0] == mo[i][0] for m in grp)
        i += len(want)
    ok("wisselend: alleen hele groepen (ring vol -> wachten)", len(mo) >= 7 and whole, str(mo[:12]))
    h.close()


def test_gpio():
    """digital.in/out en analog.in/out: alleen met setGpio, in het blokdeel, op pinnen die de firmware vrijgeeft; setup() alleen als er pinnen veranderen."""
    g = Graph()
    d0, d1, a = g.add_node("digital.in", [3], (0, 0)), g.add_node("digital.in", [30, -1], (60, 0)), g.add_node("analog.in", [11], (120, 0))
    both = g.add_node("+", [], (0, 60)); g.connect(d0, both, 0); g.connect(d1, both, 1)
    out = g.add_node("digital.out", [5], (0, 120)); g.connect(both, out, 0)
    ao = g.add_node("analog.out", [1], (120, 120)); twice = g.add_node("*", [2], (120, 60)); g.connect(a, twice, 0); g.connect(twice, ao, 0)
    for src, k in ((both, 0), (a, 1), (ao, 2)):
        g.connect(src, g.add_node("audio.out", [k], (60 * k, 200)), 0)
    h = Harness7(); dev, p = connect(h)
    ids = {LOOKUP[k]["id"] for k in ("digital.in", "digital.out", "analog.in", "analog.out")}
    ok("gpio: zonder setGpio kent de kern ze niet", not ids & p["supported"])
    def pins():
        h.misc.clear(); h.cmd("PINS"); return h.misc[:]
    h.cmd(f"GPIODECL {(1 << 31) - 1} 4095 3"); dev, p = connect(h)
    ok("gpio: met setGpio wel", ids <= p["supported"])
    ok("gpio: de vrije pinnen staan achter in PONG", p["gpio"] == ((1 << 31) - 1, 4095, 3))
    c = dev.compile(g)
    h.misc.clear(); h.send_all(dev.frames(c))
    want = ["0"] * 31; want[3], want[30], want[5] = "2", "3", "4"
    ok("gpio: setup krijgt pull-up, pull-down, uitgang en de analoge kanalen", h.misc == [f"GPIO {''.join(want)} 2048 2"], str(h.misc))
    ok("gpio: alles staat in het blokdeel", {d0, d1, a, out, ao, both, twice} <= c.ctrl)
    h.cmd("PIN 3 1"); h.cmd("AIN 11 0.25")
    y = h.run(8)
    ok("gpio: lezen", y[0][7] == 1 and y[1][7] == 0.25, str((y[0][7], y[1][7])))
    ok("gpio: zetten", pins() == ["PO 5 1", "AO 1 0.5"], str(h.misc))
    h.cmd("PIN 3 0"); h.cmd("AIN 11 0.75")
    y = h.run(8)
    ok("gpio: analoog uit is begrensd, de uitgang van de box niet", pins() == ["PO 5 0", "AO 1 1"] and y[2][7] == 1.5, str(h.misc))
    h.misc.clear(); h.send_all(dev.frames(c)); g.nodes[twice]["args"] = [3]; h.send_all(dev.frames(dev.compile(g)))
    ok("gpio: dezelfde pinnen: geen nieuwe setup", not h.misc, str(h.misc))
    d = get_dump(h)
    g2 = connect(h)[0].adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    ok("gpio: adopt geeft de pinnen terug", sorted(tuple(n["args"]) for n in g2.nodes.values() if TYPES[n["type"]]["name"] == "digital.in") == [(3,), (30, -1)])
    h.misc.clear(); h.send(proto.msg_reset())
    ok("gpio: RESET laat de pinnen los", h.misc == ["GPIO " + "0" * 31 + " 0 0"], str(h.misc))
    h.cmd("GPIODECL 16 4095 3"); h.events.clear()
    dev, _ = connect(h); h.send_all(dev.frames(dev.compile(g)))
    ok("gpio: een pin die van de firmware is: BAD_IMM", any(e[0] == proto.SPEC["errors"]["BAD_IMM"] for e in h.of("ERROR")), str(h.of("ERROR")))


def test_board():
    """Een kanaal dat het bord niet heeft is stil, per blok en per sample, en zit een ander kanaal niet in de weg; BOARD geeft de beschrijving in stukken."""
    for defs, nin, nout in (((), 10, 10), (("DIREK_NADC=2", "DIREK_NDAC=2"), 2, 2), (("DIREK_NADC=4", "DIREK_NDAC=1"), 4, 1)):
        for island in (False, True):
            g = Graph(); last, gone = g.add_node("audio.in", [nin - 1]), g.add_node("audio.in", [nin])
            mix = g.add_node("+", []); g.connect(last, mix, 0); g.connect(gone, mix, 1)
            if island:                                       # feedback: dan rekent alles per sample
                fb, z = g.add_node("+", []), g.add_node("z", []); g.connect(mix, fb, 0); g.connect(fb, z, 0); g.connect(z, fb, 1)
                back = g.add_node("-", []); g.connect(fb, back, 0); g.connect(z, back, 1); mix = back
            for ch in (nout, nout - 1, 31):
                g.connect(mix, g.add_node("audio.out", [ch]), 0)
            h, dev, c = setup(g, Harness7(defs=defs)); h.adc(nin - 1, [0.5]); h.usb(0, [0.9])
            for usb in (0, 1):                               # met USB-audio staan er meer kanalen achter: daar mag het niet terechtkomen
                h.cmd(f"USBDECL {usb}"); h.out = [[] for _ in range(nout)]; y = h.run(96)
                want = [[0.0] * 96] * (nout - 1) + [[0.5] * 96]
                ok(f"bord {nin}/{nout}, per sample {island}, usb {usb}: alleen de laatste uitgang klinkt", not h.errors() and [[round(v, 4) for v in x] for x in y[:nout]] == want and not any(map(any, y[nout:])), str((h.errors(), [x[:3] for x in y])))
            h.events.clear(); h.cmd("POLL 100000"); a = proto.decode_activity(h.of("ACTIVITY")[-1])
            ok(f"bord {nin}/{nout}: ACTIVITY heeft zoveel kanalen", (len(a["in"]), len(a["out"])) == (nin, nout) and a["in"][-1] == 127 and a["out"][-1] == 127, str(a))
            h.close()
    h = Harness7(); _, p = connect(h)
    h.send(proto.msg_board(0))
    ok("zonder setBoard: geen vlag, en BAD_CMD", not p["flags"] & 32 and ("BAD_CMD", proto.CMD["BOARD"]) in h.errors(), str(h.errors()))
    want = json.dumps(proto.BOARD, ensure_ascii=False); h.cmd("BOARD " + want); _, p = connect(h); got = b""
    ok("met setBoard: PONG-vlag bit 5", p["flags"] & 32)
    while True:
        h.events.clear(); h.send(proto.msg_board(len(got))); at, total, part = proto.decode_board(h.of("BOARD")[-1])
        if at != len(got) or not part: break
        got += part
        if len(got) >= total: break
    ok("BOARD: de hele beschrijving", got.decode() == want and total == len(want.encode()), got)
    h.events.clear(); h.send(proto.msg_board(total)); h.send(proto.encode_frame(proto.CMD["BOARD"], b"\0"))
    ok("BOARD: voorbij het einde, en een halve vraag", h.errors() == [("BAD_VALUE", total), ("BAD_LEN", 0)], str(h.errors()))
    h.close()


def test_curve():
    """Kromme en stapgrootte van slider en knob gelden ook voor MIDI: lo + (hi - lo) * t^kromme, dan hele stappen vanaf lo."""
    for name, args, val, want in (("slider", [0, 10, 2], 127, 10), ("slider", [0, 10, 2], 64, 10 * (64 / 127) ** 2), ("knob", [0, 10, 1, 3], 127, 9), ("knob", [0, 10, 1, 3], 60, 6),
                                  ("slider", [10, 0, 1, 4], 127, 2), ("knob", [-1, 1, 0.5, 0.25], 32, 0.0), ("slider", [0, 1], 32, 32 / 127)):
        g = Graph(); s = g.add_node(name, args, (0, 0)); g.nodes[s]["learn"] = {"kind": "cc", "ch": 1, "num": 7}
        g.connect(s, g.add_node("audio.out", [0], (0, 60)), 0)
        h, dev, c = setup(g); h.run(4); h.cmd("MIDI 176 7 1"); h.run(4); h.cmd(f"MIDI 176 7 {val}")
        y = h.run(4)[0][3]
        ok(f"{name} {args} bij CC {val}: {want:.4g}", close(y, want), str(y))
    g = Graph(); s = g.add_node("knobs", [1, 2, 0, 8, 3, 1], (0, 0)); g.nodes[s]["cells"] = [{}, {"learn": {"kind": "cc", "ch": 1, "num": 7}}]
    g.connect(s, g.add_node("audio.out", [0], (0, 60)), 0, 2)
    h, dev, c = setup(g); h.run(4); h.cmd("MIDI 176 7 1"); h.run(4); h.cmd("MIDI 176 7 100")
    ok("knobs met kromme en stap", h.run(4)[0][3] == round(8 * (100 / 127) ** 3), str(h.run(4)[0][3]))


def test_learn():
    h = Harness7()
    dev, _ = connect(h)
    h.events.clear()
    h.send(proto.msg_learn(True))
    h.cmd("LEARNING")
    ok("learn staat aan", h.learning is True)
    h.cmd("MIDI 0x90 0 0".replace("0x90", "144"))
    h.cmd("MIDI 144 61 100")                                    # note on kanaal 0
    h.cmd("POLL 5")
    ev = h.of("LEARNED")
    ok("noot-aan komt terug als LEARNED (noot, kanaal 0, 61)", ev and proto.decode_learned(ev[-1]) == (1, 0, 61), str(ev))
    h.cmd("LEARNING")
    ok("learn staat daarna uit", h.learning is False)
    h.events.clear()
    h.cmd("MIDI 178 7 99"); h.cmd("POLL 6")
    ok("zonder learn geen LEARNED", not h.of("LEARNED"))
    h.send(proto.msg_learn(True))
    h.cmd("MIDI 131 5 5")                                       # program-achtig/onbekend soort negeren (0x83 = note off)
    h.cmd("MIDI 178 7 99"); h.cmd("POLL 7")
    ev = h.of("LEARNED")
    ok("controller: soort 0, kanaal 2, cc 7", ev and proto.decode_learned(ev[-1]) == (0, 2, 7), str(ev))
    h.send(proto.msg_learn(True)); h.cmd("MIDI 227 0 90"); h.cmd("POLL 8")
    ok("pitch bend: soort 2, kanaal 3", proto.decode_learned(h.of("LEARNED")[-1]) == (2, 3, 0), str(h.of("LEARNED")))
    h.send(proto.msg_learn(True)); h.send(proto.msg_learn(False)); h.cmd("MIDI 178 7 99"); h.cmd("POLL 9")
    ok("learn annuleren", len(h.of("LEARNED")) == 2, str(len(h.of("LEARNED"))))
    # NRPN-learn: losse CC's, noten en de parameterkeuze zelf tellen niet; pas CC 6 na CC 99/98 komt terug
    h.send(proto.msg_learn(True, nrpn=True))
    h.cmd("MIDI 180 7 99"); h.cmd("MIDI 148 60 100"); h.cmd("MIDI 180 99 7"); h.cmd("MIDI 180 98 104"); h.cmd("POLL 10")
    ok("NRPN-learn: nog niets na CC 7, noot en CC 99/98", len(h.of("LEARNED")) == 2, str(len(h.of("LEARNED"))))
    h.cmd("MIDI 180 6 64"); h.cmd("POLL 11")
    ev = h.of("LEARNED")
    ok("NRPN-learn: soort 3, kanaal 4, nummer 7*128+104 = 1000", len(ev) == 3 and proto.decode_learned(ev[-1]) == (3, 4, 1000),
       str([proto.decode_learned(e) for e in ev]))
    h.send(proto.msg_learn(True)); h.cmd("MIDI 180 6 64"); h.cmd("POLL 12")
    ok("gewone learn na NRPN-learn: CC 6 is weer een CC", proto.decode_learned(h.of("LEARNED")[-1]) == (0, 4, 6))
    h.close()


# ---- 5. programma wisselen, behoud van toestand, fouten ------------------------------------------------------------
def test_patching():
    g = Graph()
    ph = g.add_node("phasor", [100]); dac = g.add_node("dac", [0]); g.connect(ph, dac, 0)
    h, dev, c = setup(g)
    out1 = h.run(100)[0]
    ok("phasor 100 Hz: loopt op", out1[-1] > out1[0] and close(out1[99] - out1[0], 99 * 100 / SR, 1e-5), str(out1[:3]))
    ga = Graph(); want = [("ms2s", 2.0, 96.0), ("s2ms", 96.0, 2.0), ("ms2hz", 4.0, 250.0), ("neg", 3.0, -3.0), ("mtof", 69.0, 440.0), ("!", 1.0, 0.0)]
    for k_, (n_, a_, _) in enumerate(want):
        ga.connect(ga.add_node(n_, [a_]), ga.add_node("dac", [k_]), 0)
    ha, _, _ = setup(ga)
    oa = ha.run(4)
    ok("boxen met een ingang: het argument telt (ms2s 2 = 96 samples, ...)", all(close(oa[k_][3], w_[2], 1e-3) for k_, w_ in enumerate(want)), str([o_[3] for o_ in oa[:6]]))
    gn = Graph(); gn.connect(gn.add_node("phasor", [-1e-6]), gn.add_node("dac", [0]), 0)
    hn, _, _ = setup(gn)
    ok("phasor: ook met een heel kleine negatieve frequentie nooit 1", max(hn.run(64)[0]) < 1.0)
    # vaste fase, fase per sample en reset per sample tegen de gewone phasor
    gp = Graph(); f_ = [gp.add_node("phasor", a_) for a_ in ([100], [100, 0.25], [100], [100])]
    for k_, u_ in enumerate(f_):
        gp.connect(u_, gp.add_node("dac", [k_]), 0)
    gp.connect(gp.add_node("adc", [0]), f_[2], 1); gp.connect(gp.add_node("adc", [1]), f_[3], 2)
    hp, _, _ = setup(gp)
    hp.adc(0, [i / 64 for i in range(64)]); hp.adc(1, [1.0 if 20 <= i < 24 else 0.0 for i in range(64)])
    p0, p1, p2, p3 = hp.run(64)[:4]
    ok("phasor: vaste fase 0.25", all(close(p1[i], (p0[i] + 0.25) % 1, 1e-5) for i in range(64)), str(p1[:3]))
    ok("phasor: fase per sample, altijd in [0, 1)", all(close(p2[i], (p0[i] + i / 64) % 1, 1e-5) and 0 <= p2[i] < 1 for i in range(64)), str(p2[:3]))
    ok("phasor: reset per sample zet de fase op 0 en loopt daarna verder", p3[:20] == p0[:20] and p3[20:24] == [0.0] * 4
       and all(close(p3[24 + i], (i + 1) * 100 / SR, 1e-6) for i in range(40)), str(p3[18:27]))
    ok("geen commit-fouten", not h.errors(), str(h.errors()))
    ok("COMMITTED met lengte", struct.unpack("<H", h.of("COMMITTED")[-1][:2])[0] == len(c.program), str(h.of("COMMITTED")))
    # patch: extra node toevoegen; de phasor houdt zijn toestand
    k = g.add_node("const", [2.0]); mul = g.add_node("*"); g.connect(ph, mul, 0); g.connect(k, mul, 1)
    d2 = g.add_node("dac", [1]); g.connect(mul, d2, 0)
    c2 = dev.compile(g)
    fr = dev.frames(c2)
    ok("zonder RESET gepatcht", proto.CMD["RESET"] not in [proto.FrameParser().feed(f)[0][0] for f in fr])
    h.send_all(fr)
    o = h.run(10)
    ok("na patch: phasor loopt door, uitgang 1 = 2x uitgang 0", close(o[0][0], out1[99] + 100 / SR, 1e-5) and all(close(o[1][i], 2 * o[0][i], 1e-5) for i in range(10)), str((o[0][:2], out1[99])))
    # programma met een ongeldige opcode: fout, oude programma blijft draaien
    h.events.clear()
    h.send(proto.msg_prog_write(0, bytes([200, 0, 0])))
    h.send(proto.msg_prog_commit(3, 0))
    ok("ongeldige opcode: BAD_OP", ("BAD_OP", 0) in h.errors(), str(h.errors()))
    o = h.run(4)
    ok("oude programma draait door", o[1][0] != 0 and close(o[1][1], 2 * o[0][1], 1e-5), str(o[0][:2]))
    h.events.clear()
    # adc 32 bestaat op geen enkel bord
    h.send(proto.msg_prog_write(0, bytes([proto.SPEC["nodes"][[n["name"] for n in proto.SPEC["nodes"]].index("audio.in")]["id"], 0, 0, 0x7F, 32])))
    h.send(proto.msg_prog_commit(5, 0))
    ok("adc 32: BAD_IMM", ("BAD_IMM", 0) in h.errors(), str(h.errors()))
    h.events.clear()
    h.send(proto.msg_prog_commit(proto.SPEC["limits"]["prog_bytes"] + 1, 0))
    ok("te groot: TOO_BIG", any(e[0] == "TOO_BIG" for e in h.errors()), str(h.errors()))
    # past in de bytes, maar niet in het voorbereide programma: adc kost 5 woorden voor 5 bytes. Precies vol mag wel.
    cap = prep_cap(proto.SPEC["limits"]["prog_bytes"])
    adc = bytes([LOOKUP["adc"]["id"], 0, 0, 0x7F, 0])
    for n, want in ((cap // 5, False), (cap // 5 + 1, True)):
        h.events.clear()
        prog = adc * n
        for off in range(0, len(prog), proto.PROG_CHUNK):
            h.send(proto.msg_prog_write(off, prog[off:off + proto.PROG_CHUNK]))
        h.send(proto.msg_prog_commit(len(prog), 0))
        ok(f"voorbereid programma, {n} x adc: {'TOO_BIG' if want else 'past'}", any(e[0] == "TOO_BIG" for e in h.errors()) == want, str(h.errors()))
    h.run(2)
    g = Graph()
    g.add_node("buffer", ["t", 64])
    for _ in range(1900):
        g.add_node("read", ["t"])
    try:
        Device().compile(g); err = ""
    except GraphError as e:
        err = str(e)
    ok("de editor weigert zo'n programma zelf", "prepared" in err, err)
    h.close()


def test_broken_transfer():
    """Een overdracht die halverwege stopt (kabel eruit) of een bericht kwijtraakt: nooit een mengsel van twee programma's, en SAVE blijft werken."""
    def outs(shift):
        g = Graph()
        for k in range(40):
            g.connect(g.add_node("const", [float(k)]), g.add_node("dac", [(k + shift) % 8]), 0)
        return g

    def prog_of(h):
        d = get_dump(h)
        return bytes(d["prog"][:d["plen"]])
    def writes(dev, c):
        fr = dev.frames(c)
        cmd = [proto.FrameParser().feed(f)[0][0] for f in fr]
        return fr, [i for i, x in enumerate(cmd) if x == proto.CMD["PROG_WRITE"]]
    other = Graph()
    for k in range(40):
        other.connect(other.add_node("phasor", [float(k)]), other.add_node("dac", [k % 8]), 0)
    # de kabel eruit na een paar stukken; daarna verbindt de app opnieuw en stuurt alleen de verschillen met wat er draait
    h, dev, c = setup(outs(0))
    old = prog_of(h)
    fr, w = writes(dev, dev.compile(other))
    ok("onderbroken overdracht: het gaat in meer stukken", len(w) > 4, str(len(w)))
    h.send_all(fr[w[0]:w[3] + 1]); h.send(fr[w[4]][:20])                     # de laatste half
    h.events.clear()
    h.send(proto.msg_ping()); h.send(proto.msg_ping())                       # de eerste plakt aan het halve bericht; de app vraagt het nog eens
    ok("opnieuw verbonden: antwoord, en het oude programma draait", bool(h.of("PONG")) and prog_of(h) == old)
    h.events.clear()
    at = (len(old) - 1) // proto.PROG_CHUNK * proto.PROG_CHUNK
    want = old[:-1] + bytes([(old[-1] + 1) % 8])                             # audio.out op een ander kanaal
    h.send(proto.msg_prog_write(at, want[at:])); h.send(proto.msg_prog_commit(len(want), c.watch_n, c.ctrl_len))
    errs, done = h.errors(), h.of("COMMITTED")
    ok("daarna een klein verschil: precies het oude programma met dat verschil", bool(done) and not errs and prog_of(h) == want, str(errs))
    h.send_all(fr[w[0]:w[2]])
    h.send(proto.msg_ping()); h.events.clear()
    h.send(proto.msg_save()); h.cmd("POLL 5000"); h.cmd("POLL 5001")
    ok("na een onderbroken overdracht kan SAVE weer", bool(h.of("SAVED")), str(h.events))
    h.close()
    # een SAVE die nog op de halve overdracht wachtte gaat niet door: de cellen en de meta zijn misschien al van de nieuwe patch
    h, dev, c = setup(outs(0))
    fr, w = writes(dev, dev.compile(other))
    h.send_all(fr[w[0]:w[2]]); h.events.clear()
    h.send(proto.msg_save()); h.cmd("POLL 5000"); h.send(proto.msg_ping()); h.cmd("POLL 5001"); h.cmd("POLL 5002")
    ok("een SAVE van voor de onderbreking vervalt", not h.of("SAVED"), str(h.events))
    h.close()
    # een beschadigd bericht, ook het eerste: het programma wordt geweigerd, en RESET met alles erna werkt
    for k in (0, 2):
        h, dev, c = setup(outs(0))
        old = prog_of(h)
        fr, w = writes(dev, dev.compile(outs(3)))                            # elk stuk anders, en ook een mengsel is een geldig programma
        bad = bytearray(fr[w[k]]); bad[10] = bad[10] % 255 + 1 if bad[10] % 255 + 1 != bad[10] else 7
        h.events.clear()
        h.send_all(fr[:w[k]] + [bytes(bad)] + fr[w[k] + 1:])
        errs, done = h.errors(), h.of("COMMITTED")
        ok(f"stuk {k} beschadigd: geen mengsel, het oude programma draait door", prog_of(h) == old and not done and bool(errs), str(errs))
        h.events.clear()
        dev.reset(); c2 = dev.compile(outs(3)); h.send_all(dev.frames(c2))
        errs, done = h.errors(), h.of("COMMITTED")
        ok("... en daarna alles opnieuw: goed", bool(done) and not errs and prog_of(h) == c2.program, str(errs))
        h.close()


def test_big_program():
    """Veel meer dan 255 bytes aan programma (16-bit offsets) en bijna alle boxcellen."""
    g = Graph()
    a = g.add_node("adc", [0], (16, 16))
    prev = a
    chain = []
    for i in range(100):
        n = g.add_node("+", [1.0], (32, 100 + 16 * i)); g.connect(prev, n, 0)
        chain.append(n); prev = n
    d = g.add_node("dac", [0]); g.connect(prev, d, 0)
    h, dev, c = setup(g)
    ok("programma groter dan 255 bytes", len(c.program) > 255, str(len(c.program)))
    h.adc(0, [0.5])
    o = h.run(3)[0]
    ok("100 optellingen gaven 100.5", all(close(v, 100.5, 1e-3) for v in o), str(o))
    ok("PROG_WRITE in meerdere stukken en plen klopt", h.plen == len(c.program), str((h.plen, len(c.program))))
    # te veel nodes
    g2 = Graph()
    for i in range(dev.out_cells + 1):
        g2.add_node("const", [i])
    try:
        dev.compile(g2, dry=True)
        ok("te veel nodes geweigerd", False)
    except GraphError as e:
        ok("te veel nodes geweigerd", "too many nodes" in str(e), str(e))
    h.close()


# ---- 6. bewaren, dump, adopt -----------------------------------------------------------------------------------
def get_dump(h):
    """De graph ophalen zoals de editor het doet (DumpReader)."""
    L = proto.SPEC["limits"]
    r = DumpReader(L["prog_bytes"], L["cells"], L["meta_bytes"])
    h.events.clear()
    frame, seen = r.start(0.0), 0
    for t in range(200):
        if frame is not None:
            h.send(frame)
        h.poll(1000 + t)
        frame = None
        while seen < len(h.events):
            c, pl = h.events[seen]; seen += 1
            if c == proto.EVT["DUMP"]:
                frame = r.feed(*proto.decode_dump(pl), 0.0) or frame
        if r.done or r.failed:
            break
    if not r.done or r.retries:
        ok("get_dump: compleet zonder herhalen", False, str((r.done, r.failed, r.retries)))
    return {"plen": r.plen, "watch": r.watch, "ctrl": r.ctrl, "ovl": r.ovl, "rate": r.rate, "block": r.block, "usb": r.usb, "prog": r.buf[proto.DUMP_PROG], "cells": r.cells, "meta": r.buf[proto.DUMP_META]}


def test_dump_loss():
    """Ophalen over een verbinding die pakketten van 64 bytes laat vallen (zoals usbser.sys van Windows doet)."""
    import random
    g = Graph(); q = g.add_node("phasor", [1.0], (20, 20))
    for i in range(300):
        b = g.add_node("+", [0.1 * i], (20, 20)); g.connect(q, b, 0); q = b
    h = Harness7(); dev, _ = connect(h); c = dev.compile(g)
    for f in dev.frames(c):
        h.send(f)
    rnd = random.Random(3)
    meta = bytes(rnd.randrange(256) for _ in range(9000)) + bytes(dev.meta_bytes - 9000)
    send_meta(h, meta)
    ref = get_dump(h)
    ok("dump: meta heel, en CRC over elk stuk klopt", bytes(ref["meta"]) == meta)
    for kans, slaagt in ((0.0, True), (0.004, True), (1.0, False)):
        r = DumpReader(dev.prog_bytes, dev.cells, dev.meta_bytes)
        ps = proto.FrameParser(); now, frame, t = 0.0, r.start(0.0), 5000
        while not (r.done or r.failed) and now < 200:
            h.events.clear()
            if frame is not None and (kans < 1 and rnd.random() >= kans * 5):          # ook de vraag zelf kan wegvallen
                h.send(frame)
            t += 1; now += 0.02; h.poll(t); frame = None
            raw = b"".join(proto.encode_frame(cmd, pl) for cmd, pl in h.events)
            raw = b"".join(raw[i:i + 64] for i in range(0, len(raw), 64) if rnd.random() >= kans)
            for cmd, pl in ps.feed(raw):
                if cmd == proto.EVT["DUMP"]:
                    frame = r.feed(*proto.decode_dump(pl), now) or frame
            frame = frame or r.tick(now)
        if slaagt:
            gelijk = r.done and r.prog == bytes(c.program) and r.meta == meta and r.cells == ref["cells"]
            ok(f"dump met {kans:.1%} verlies: compleet en gelijk", gelijk and (r.retries > 0) == (kans > 0), str((r.done, r.failed, r.retries)))
        else:
            ok("dump zonder antwoord: mislukt, en niet half geladen", r.failed and not r.done and 3 < now < 6, str((r.failed, now)))
    # grenzen: voorbij het einde, een leeg stuk, en ongeldige vragen
    def ask(*a):
        h.events.clear(); h.send(proto.msg_dump(*a)); h.poll(9000)
        return [proto.decode_dump(pl) for pl in h.of("DUMP")]
    x = ask(proto.DUMP_PROG, len(c.program) - 10, 500)
    ok("dump: voorbij het einde wordt afgekapt", x[0][1] == (len(c.program) - 10, bytes(c.program[-10:])) and x[1][1][:3] == (proto.DUMP_PROG, len(c.program) - 10, 10), str(x))
    x = ask(proto.DUMP_META, 65000, 65000)
    ok("dump: begin voorbij het einde geeft een leeg stuk", len(x) == 1 and x[0][1][2] == 0, str(x))
    h.events.clear(); h.send(proto.msg_dump(9)); h.send(proto.encode_frame(proto.CMD["DUMP"])); h.poll(9001)
    ok("dump: ongeldige soort en lengte geven een fout", [proto.decode_error(pl)[0] for pl in h.of("ERROR")] == ["BAD_VALUE", "BAD_LEN"] and not h.of("DUMP"), str(h.events))
    h.close()


def full_meta(g, c, dev):
    meta = bytearray(dev.meta_bytes)
    for u, cell in c.out_cell.items():
        x, y = g.nodes[u]["pos"]
        meta[2 * cell], meta[2 * cell + 1] = max(1, int(x) // 16), max(1, int(y) // 16)
    t = build_mc_table(g, c, dev.meta_bytes - 2 * dev.out_cells)
    meta[2 * dev.out_cells:2 * dev.out_cells + len(t)] = t
    return bytes(meta)


def send_meta(h, meta):
    for off in range(0, len(meta), proto.META_CHUNK):
        h.send(proto.msg_meta_write(off, meta[off:off + proto.META_CHUNK]))


def sample_graph():
    g = Graph()
    cs = [g.add_node("const", [v], (16 * (2 + i), 16)) for i, v in enumerate([4, 3, 5, 7, 1, 2])]
    cb = g.add_node("bus.join", [6], (32, 64))
    for i, k in enumerate(cs):
        g.connect(k, cb, i)
    sp = g.add_node("bus.split", [4, 1], (32, 96)); g.connect(cb, sp, 0)
    eq = g.add_node("bus.==", [4, 3, 6, 7], (32, 128)); g.connect(sp, eq, 0, 0)
    dc = g.add_node("bus.dac", [0, 1, 2, 3], (32, 160)); g.connect(eq, dc, 0)
    sl = g.add_node("slider", [0, 10], (200, 16)); g.nodes[sl]["val"] = 3.25
    ph = g.add_node("phasor", [3.5], (200, 64))
    mc = g.add_node("midi.cc", [3, 7], (200, 100))
    nb = g.add_node("num", [], (200, 140)); g.connect(ph, nb, 0)
    d9 = g.add_node("dac", [9], (200, 180)); g.connect(mc, d9, 0)
    return g


def test_save_dump():
    g = sample_graph()
    h, dev, c = setup(g)
    send_meta(h, full_meta(g, c, dev))
    h.run(64)
    d = get_dump(h)
    ok("dump: programmalengte en cellen kloppen", d["plen"] == len(c.program) and bytes(d["prog"][:d["plen"]]) == c.program)
    ok("dump: sliderwaarde 3.25 in zijn cel", d["cells"][c.out_cell[[u for u, n in g.nodes.items() if n["type"] == [t for t in TYPES if TYPES[t]["name"] == "slider"][0]][0]]] == 3.25)
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    names = sorted(TYPES[n["type"]]["name"] for n in g2.nodes.values())
    ok("adopt: bus.audio.out/bus.==/bus.split/bus.join/midi.cc komen terug", all(x in names for x in ("bus.audio.out", "bus.==", "bus.split", "bus.join", "midi.cc", "phasor", "slider", "num")) and "dac" not in names[:0], str(names))
    byname = {TYPES[n["type"]]["name"]: n for n in g2.nodes.values()}
    ok("adopt: argumenten (midi.cc 3 7, phasor 3.5, bus.audio.out 0 1 2 3)", byname["midi.cc"]["args"] == [3, 7] and byname["phasor"]["args"] == [3.5] and byname["bus.audio.out"]["args"] == [0, 1, 2, 3], str({k: v["args"] for k, v in byname.items()}))
    ok("adopt: slider terug met stand", byname["slider"].get("val") == 3.25, str(byname["slider"]))
    c2 = dev2.compile(g2, dry=True)
    ok("opnieuw compileren: zelfde programma, niets te schrijven", c2.program == c.program and c2.writes == [], (c.program.hex(), c2.program.hex(), c2.writes))
    # opslaan en herstarten
    h.events.clear()
    h.send(proto.msg_save()); h.poll(2000)
    ok("SAVE -> SAVED + blob", h.of("SAVED") and h.flash > 100, str((h.of("SAVED"), h.flash)))
    before = h.run(8)
    h.cmd("REBOOT")
    ok("REBOOT: blob teruggeladen", h.booted is True)
    after = h.run(8)
    ok("na herstart dezelfde uitvoer voor stateless delen (dac 0..3 en 9)", all(after[ch] == before[ch] for ch in (0, 1, 2, 3, 9)))
    d2 = get_dump(h)
    ok("na herstart: programma en meta behouden", bytes(d2["prog"][:d2["plen"]]) == c.program and bytes(d2["meta"]) == bytes(d["meta"]))
    h.cmd("CORRUPT"); h.cmd("REBOOT")
    ok("beschadigd beeld wordt geweigerd", h.booted is False)
    h.cmd("REBOOT")
    ok("lege start na weigering (geen programma)", h.plen == 0)
    h.close()


def test_cells_report():
    g = Graph()
    ks = [g.add_node("const", [i + 0.5]) for i in range(5)]
    nb = [g.add_node("num") for _ in range(5)]
    for k, n in zip(ks, nb):
        g.connect(k, n, 0)
    h, dev, c = setup(g)
    h.send(proto.msg_settings(10))
    h.events.clear()
    h.cmd("POLL 1")
    h.cmd("POLL 5")
    for t in range(1, 60):
        h.cmd(f"POLL {t * 10}")
    ev = h.of("CELLS")
    ok("CELLS wordt periodiek verstuurd (div 10 ms)", len(ev) >= 40, str(len(ev)))
    first, vals = proto.decode_cells(ev[0])
    ok("CELLS-inhoud float", len(vals) >= 1 and first == 0, str((first, vals)))
    h.cmd("POLL 100000")
    ok("STATS komt voorbij", len(h.of("STATS")) >= 1 and proto.decode_stats(h.of("STATS")[-1])["version"] == proto.SPEC["protocol_version"])
    # volle verzendbuffer: niets kwijt, daarna weer verder
    h.events.clear()
    h.cmd("SER 0"); h.send(proto.msg_dump(proto.DUMP_PROG, 0, 4096)); h.cmd("POLL 200000"); h.cmd("POLL 200010")
    ok("busy: geen berichten", not h.of("DUMP"))
    h.cmd("SER 1")
    for t in range(40):
        h.cmd(f"POLL {200100 + t}")
    ok("na busy: dump komt volledig", any(proto.decode_dump(pl)[0] == proto.DUMP_END for pl in h.of("DUMP")))
    h.close()


def test_gui_widgets():
    """knob, toggle, num, trigger en meter: de echte kern met de echte compiler."""
    g = Graph()
    kn = g.add_node("knob", [0, 10], (0, 0)); g.nodes[kn]["val"] = 7.5
    tg = g.add_node("toggle", [], (60, 0)); g.nodes[tg]["val"] = 1.0
    nb = g.add_node("num", [], (120, 0)); g.nodes[nb]["val"] = -3.25
    nl_ = g.add_node("num", [0, 1], (180, 0)); g.nodes[nl_]["val"] = 5.0
    tr = g.add_node("trigger", [], (240, 0))
    ad = g.add_node("adc", [0], (300, 0)); me = g.add_node("meter", [], (300, 60)); g.connect(ad, me, 0)
    for k, u in enumerate((kn, tg, nb, nl_, tr)):
        g.connect(u, g.add_node("dac", [k], (60 * k, 200)), 0)
    h, dev, c = setup(g)
    h.adc(0, [0.5, -0.8, 0.0, 0.0])
    out = h.run(4)
    ok("knob: stand 7.5", out[0] == [7.5] * 4, str(out[0]))
    ok("toggle aan: 1", out[1] == [1.0] * 4, str(out[1]))
    ok("num zonder grenzen: -3.25", out[2] == [-3.25] * 4, str(out[2]))
    ok("num 0 1: stand 5 wordt 1", out[3] == [1.0] * 4, str(out[3]))
    ok("trigger zonder klik: 0", out[4] == [0.0] * 4, str(out[4]))
    k = math.exp(-1.0 / (0.3 * SR))
    d = get_dump(h)
    mv = d["cells"][c.views[me]]
    ok("meter: piek 0.8 met verval", close(mv, 0.8 * k * k, 1e-5), str(mv))
    g.nodes[tr]["hits"] = 12345                                   # een klik
    h.send_all(dev.frames(dev.compile(g)))
    out = h.run(5)
    ok("trigger: block-rate, een tick (het hele blok) 1", out[4] == [1.0] * 5, str(out[4]))
    out = h.run(3)
    ok("trigger: de tick erna 0", out[4] == [0.0] * 3, str(out[4]))
    h.send_all(dev.frames(dev.compile(g)))
    out = h.run(3)
    ok("trigger: zelfde stand geeft geen nieuwe puls", out[4] == [0.0] * 3, str(out[4]))
    g.nodes[tr]["hits"] = 12346
    h.send_all(dev.frames(dev.compile(g)))
    out = h.run(2)
    ok("trigger: volgende klik weer een puls", out[4] == [1.0, 1.0] and h.run(2)[4] == [0.0, 0.0], str(out[4]))
    t2 = g.add_node("trigger", [], (400, 0)); g.nodes[t2]["hits"] = 777       # nieuwe box met een teller: geen puls bij het maken
    g.connect(t2, g.add_node("dac", [5], (400, 200)), 0)
    g.nodes[tg]["val"] = 0.0
    h.send_all(dev.frames(dev.compile(g)))
    out = h.run(3)
    ok("trigger: nieuwe box geeft geen puls", out[5] == [0.0] * 3, str(out[5]))
    ok("toggle uit: 0", out[1] == [0.0] * 3, str(out[1]))
    d = get_dump(h)
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    vals = {TYPES[n["type"]]["name"]: n.get("val") for n in g2.nodes.values() if TYPES[n["type"]]["name"] in ("knob", "num")}
    ok("adopt: knob en num komen terug met hun stand", vals.get("knob") == 7.5 and "num" in vals, str(vals))
    h.close()


def test_num():
    """num met en zonder draad: de echte kern met de echte compiler."""
    g = Graph()
    ad = g.add_node("adc", [0], (0, 0)); n1 = g.add_node("num", [], (0, 50)); n2 = g.add_node("num", [0, 1], (100, 50))
    g.nodes[n1]["val"] = 9.0; g.nodes[n2]["val"] = 0.25
    g.connect(ad, n1, 0)
    for k, u in enumerate((n1, n2)):
        g.connect(u, g.add_node("dac", [k], (60 * k, 200)), 0)
    h, dev, c = setup(g)
    h.adc(0, [0.5, -0.8, 0.0, 3.0])
    out = h.run(4)
    ok("num met draad: geeft de ingang door, niet zijn oude stand", all(close(p, q) for p, q in zip(out[0], [0.5, -0.8, 0.0, 3.0])), str(out[0]))
    ok("num zonder draad: zijn stand", out[1] == [0.25] * 4, str(out[1]))
    g.nodes[n2]["val"] = 0.75
    h.send_all(dev.frames(dev.compile(g)))
    ok("num zonder draad: nieuwe stand", h.run(2)[1] == [0.75] * 2)
    g.nodes[n2]["rate"] = "sample"
    h.send_all(dev.frames(dev.compile(g)))
    ok("num zonder draad op sample-rate", h.run(3)[1] == [0.75] * 3)
    h.close()



def test_grids():
    """De matrices (sliders, knobs, nums, toggles, triggers): rij, kolom en waarde kiezen, lezen en schrijven; adopt en recall."""
    FB = 100000
    def outs(h, n=1):
        o = h.run(n)
        return tuple(o[k][n - 1] for k in range(3))

    def grid(name, args, wires=(), cells=None):
        """Een matrix met zijn uitgangen op dac 0..2 en adc k op ingang k (wires)."""
        g = Graph()
        u = g.add_node(name, args, (0, 50))
        if cells:
            g.nodes[u]["cells"] = cells
        for k in wires:
            g.connect(g.add_node("adc", [k], (60 * k, 0)), u, k)
        for k in range(3):
            g.connect(u, g.add_node("dac", [k], (60 * k, 200)), 0, k)
        return (g, u) + setup(g)

    def touch(g, u, k, val=None, n=[0]):
        n[0] += 1
        g.nodes[u]["touch"] = n[0] * 128 + k + 1
        if val is not None:
            grid_cells(g.nodes[u])[k]["val"] = val

    g, u, h, dev, c = grid("sliders", [2, 3, 0, 10], cells=[{"val": float(k)} for k in range(6)])
    ok("sliders: een instructie, en in het blokdeel", len(c.program) - 14 - 8 * 3 <= 16 and u in c.ctrl, str(len(c.program)))
    ok("sliders: begint bij rij 0, kolom 0", outs(h, 2) == (0, 0, 0))
    touch(g, u, 5, 7.5); h.send_all(dev.frames(dev.compile(g)))
    ok("sliders: aanraken kiest de cel", outs(h) == (1, 2, 7.5), str(outs(h)))
    grid_cells(g.nodes[u])[5]["val"] = 99.0; h.send_all(dev.frames(dev.compile(g)))
    ok("sliders: begrensd op max", outs(h) == (1, 2, 10))
    h.close()

    g, u, h, dev, c = grid("sliders", [2, 3], (0, 1), cells=[{"val": k / 10} for k in range(6)])
    seen = []
    for r, k in ((0, 0), (1, 0), (1.9, 2), (0, 1.5), (9, 9), (-3, 1)):
        h.adc(0, [r] * 2); h.adc(1, [k] * 2); h.run(2)             # (een audio-ingang op een block-rate box: de laatste sample van de vorige tick)
        h.adc(0, [r] * 2); h.adc(1, [k] * 2)
        seen.append(outs(h, 2))
    ok("sliders met rij en kolom: de waarde van die cel (afgerond, begrensd)",
       all(close(a, b) for s, w in zip(seen, ((0, 0, 0), (1, 0, .3), (1, 2, .5), (0, 1, .1), (1, 2, .5), (0, 1, .1))) for a, b in zip(s, w)), str(seen))
    touch(g, u, 4, 0.9); h.send_all(dev.frames(dev.compile(g)))
    h.adc(0, [0.0] * 2); h.adc(1, [1.0] * 2); h.run(2); h.adc(0, [0.0] * 2); h.adc(1, [1.0] * 2)
    ok("sliders met rij en kolom: aanraken verandert de keuze niet", all(close(a, b) for a, b in zip(outs(h, 2), (0, 1, .1))))
    cells = get_dump(h)["cells"]
    ok("sliders: de keuze gaat terug naar de editor", (cells[c.views[u]], cells[c.views[u] + 1]) == (0.0, 1.0) and c.watch_n >= c.views[u] + 2)
    h.close()

    g, u, h, dev, c = grid("sliders", [1, 3, 0, 1], (2,), cells=[{"val": 0.5}] * 1 + [{"val": 0.25}, {"val": 0.75}])
    h.adc(2, [0.9] * 2); h.run(2); h.adc(2, [0.9] * 2); h.run(2)
    h.adc(2, [0.9] * 2)
    ok("sliders met waarde: bij het laden verandert er niets", outs(h, 2) == (0, 0, 0.5), str(outs(h, 1)))
    h.adc(2, [0.1] * 2); h.run(2); h.adc(2, [0.1] * 2)
    ok("sliders met waarde: een verandering zet de gekozen cel", all(close(a, b) for a, b in zip(outs(h, 2), (0, 0, 0.1))))
    touch(g, u, 1); h.send_all(dev.frames(dev.compile(g))); h.adc(2, [0.1] * 2)
    ok("sliders met waarde: een andere cel kiezen schrijft niets", outs(h, 2) == (0, 1, 0.25))
    h.adc(2, [5.0] * 2); h.run(2); h.adc(2, [5.0] * 2)
    ok("sliders met waarde: begrensd", outs(h, 2) == (0, 1, 1.0))
    cells = get_dump(h)["cells"]
    ok("sliders met waarde: de standen gaan terug naar de editor",
       all(close(cells[c.views[(u + 1) * FB + k + 1]], v) for k, v in enumerate((0.1, 1.0, 0.75))) and len(c.mcu_sets) == 3)
    h.close()

    g, u, h, dev, c = grid("nums", [1, 2], (2,), cells=[{"val": -50.0}, {}])
    h.run(2); h.adc(2, [123.0] * 2); h.run(2); h.adc(2, [123.0] * 2)
    ok("nums zonder grenzen: niet begrensd", outs(h, 2) == (0, 0, 123.0))
    h.close()

    g, u, h, dev, c = grid("toggles", [2, 2], (2,), cells=[{}, {"val": 1.0}])
    h.run(2); touch(g, u, 1); h.send_all(dev.frames(dev.compile(g)))
    ok("toggles: stand van de gekozen cel", outs(h, 2) == (0, 1, 1.0))
    h.adc(2, [0.0] * 2); h.run(2)
    ok("toggles: geen verandering, dan blijft hij", outs(h, 2)[2] == 1.0)
    h.adc(2, [3.0] * 2); h.run(2); h.adc(2, [0.0] * 2); h.run(2)
    ok("toggles met waarde: aan en uit", outs(h, 2)[2] == 0.0)
    h.close()

    g, u, h, dev, c = grid("triggers", [2, 2], (2,))
    h.run(2); ok("triggers: geen puls bij het laden", outs(h, 2) == (0, 0, 0))
    touch(g, u, 3); h.send_all(dev.frames(dev.compile(g)))
    a, b = outs(h, 2), outs(h, 2)
    ok("triggers: een klik geeft een tick lang 1", a == (1, 1, 1) and b == (1, 1, 0), str((a, b)))
    touch(g, u, 3); h.send_all(dev.frames(dev.compile(g)))
    ok("triggers: dezelfde knop nog eens", outs(h, 2) == (1, 1, 1) and outs(h, 2) == (1, 1, 0))
    h.adc(2, [1.0] * 2); h.run(2); h.adc(2, [1.0] * 2)
    ok("triggers met waarde: een flank geeft een puls", outs(h, 2) == (1, 1, 1))
    h.adc(2, [1.0] * 2); ok("triggers: hoog blijven geeft geen puls", outs(h, 2) == (1, 1, 0))
    cells = get_dump(h)["cells"]
    ok("triggers: de cel telt zijn pulsen (voor het oplichten)", cells[c.views[(u + 1) * FB + 4]] == 3.0, str(cells[:8]))
    h.close()

    # MIDI-learn per cel: de cel verandert en is dan gekozen; adopt (plat) en recall geven hetzelfde programma terug
    from compiler import pack_patch, unpack_patch, PATCH_OFF
    for name, args in (("knobs", [2, 2, 0, 127]), ("toggles", [2, 2]), ("momentaries", [2, 2]), ("triggers", [4]), ("nums", [2, 2]), ("nums", [2, 2, 5]), ("sliders", [2, 2])):
        press = name in ("toggles", "triggers", "momentaries")
        lr = [{"kind": "note", "ch": 1, "num": 60 + k} if press else {"kind": "cc", "ch": 1, "num": 20 + k} for k in range(4)]
        g, u, h, dev, c = grid(name, args, cells=[{"learn": x} for x in lr])
        h.run(2); h.run(2)
        h.cmd("MIDI 144 63 100" if press else "MIDI 176 23 127")
        got = outs(h, 2)
        rc = (0, 3) if name == "triggers" else (1, 1)
        want = {"knobs": 127, "nums": 127, "sliders": 1}.get(name, 1)
        ok(f"{name} {args}: MIDI zet cel 4 en kiest hem", got[:2] == rc and (close(got[2], want) or name == "nums"), str(got))
        ok(f"{name}: daarna {'geen puls meer' if name == 'triggers' else 'blijft hij staan'}", outs(h, 2)[2] == (0 if name == "triggers" else got[2]))
        touch(g, u, 0); h.send_all(dev.frames(dev.compile(g)))
        ok(f"{name}: daarna kiest de editor weer een andere", outs(h, 2)[:2] == (0, 0))
        meta = bytearray(dev.meta_bytes)
        pk = pack_patch(g, c, dev._s.bufs); meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
        d = get_dump(h)
        prog = bytes(d["prog"][:d["plen"]])
        dev2, _ = connect(h)
        g2 = dev2.adopt(d["plen"], d["watch"], prog, d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
        n2 = next(n for n in g2.nodes.values() if TYPES[n["type"]].get("grid"))
        ok(f"adopt {name}: maat, grenzen en MIDI-learn terug", n2["args"][:2] == ([1, 4] if len(args) == 1 else args[:2]) and n2["args"][2:] in (args[2:], [0, 1])
           and [x["learn"] for x in n2["cells"]] == lr, str(n2))
        ok(f"adopt {name}: niets opnieuw te sturen", not dev2.frames(dev2.compile(g2)))
        try:
            g3 = dev2.recall(unpack_patch(bytes(meta)), prog, d["cells"])
            ok(f"recall {name}: complete patch, niets te sturen", not dev2.frames(dev2.compile(g3)))
            n3 = g3.nodes[u]
            ok(f"recall {name}: standen van de MCU", press or n3["cells"][3]["val"] == from_raw(d["cells"][c.out_cell[u] + 7]), str(n3["cells"]))
        except GraphError as e:
            ok(f"recall {name}", False, str(e))
        h.close()

    g, u, h, dev, c = grid("knobs", [2, 2], (0, 1, 2), cells=[{"val": 0.5}])        # draden komen terug op de goede ingang
    h.run(2)
    d = get_dump(h); dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    ok("adopt knobs met draden: niets opnieuw te sturen", len(g2.links) == 6 and not dev2.frames(dev2.compile(g2)))
    prog = bytearray(c.program)
    at = next(o for o, x in c.offsets.items() if x == u)
    n_ok = 0
    for off, v in ((18, 16), (19, 0), (20, 0), (19, 65)):              # kapotte bytes: draden, rijen, kolommen
        p2 = bytearray(prog); p2[at + off] = v
        h.events.clear()
        for o in range(0, len(p2), proto.PROG_CHUNK):
            h.send(proto.msg_prog_write(o, bytes(p2[o:o + proto.PROG_CHUNK])))
        h.send(proto.msg_prog_commit(len(p2), c.watch_n, c.ctrl_len))
        n_ok += bool(h.errors())
    ok("matrix met kapotte bytes: geweigerd", n_ok == 4, str(n_ok))
    h.close()

    # een oude patch: bus.knob e.d. worden een subpatch met losse bediening en een bus
    from patchfile import decode
    old = {"format": "direk", "version": 6, "nodes": [
        {"id": 1, "type": "bus.knob", "args": [2, 3, 0, 10], "pos": [0, 0], "w": 120, "h": 90, "cells": [{"val": float(k)} for k in range(5)] + [{"learn": {"kind": "cc", "ch": 1, "num": 7}}]},
        {"id": 2, "type": "bus.split", "args": [1] * 6, "pos": [0, 100]},
        {"id": 3, "type": "bus.toggle", "args": [2], "pos": [200, 0]}, {"id": 4, "type": "adc", "args": [0], "pos": [200, 0]},
        {"id": 5, "type": "bus.meter", "args": [1], "pos": [300, 0]}] + [{"id": 10 + k, "type": "dac", "args": [k], "pos": [60 * k, 200]} for k in range(6)],
        "wires": [[1, 0, 2, 0], [4, 0, 3, 0], [4, 0, 5, 0]] + [[2, k, 10 + k, 0] for k in range(6)]}
    g = Graph.from_dict(decode(old))
    h, dev, c = setup(g)
    out = h.run(2)
    ok("oude bus.knob: rij voor rij een kanaal per cel", [out[k][1] for k in range(6)] == [0, 1, 2, 3, 4, 0], str([out[k][1] for k in range(6)]))
    ok("oude bus.knob: MIDI-learn op de cel blijft", len(dev._s.binds) == 1)
    ok("oude matrices: een subpatch per stuk", [TYPES[g.nodes[k]["type"]]["name"] for k in (1, 3, 5)] == ["module"] * 3)
    h.close()


def test_grid_index():
    """Matrices op nummer: index in en uit, row en col, en read en write op een matrix met een naam."""
    from compiler import pack_patch, unpack_patch, PATCH_OFF
    from nodespec import to_raw

    def grid(name, args, vals, ins=(), outs=(0, 1, 2, 3), more=None):
        """adc k op ingang ins[k], uitgang outs[k] op dac k; more(g) maakt er nog wat bij."""
        g = Graph(); u = g.add_node(name, args, (0, 50))
        g.nodes[u]["cells"] = [{"val": float(v)} for v in vals]
        for k, i in enumerate(ins):
            g.connect(g.add_node("adc", [k], (60 * k, 0)), u, i)
        for k, o in enumerate(outs):
            g.connect(u, g.add_node("dac", [k], (60 * k, 200)), 0, o)
        if more:
            more(g)
        return (g, u) + setup(g)

    def at(h, v=(), n=4, chans=4):
        """De uitgangen nadat adc k een paar ticks op v[k] staat."""
        for _ in range(3):
            for k, x in enumerate(v):
                h.adc(k, [float(x)] * n)
            o = h.run(n)
        return tuple(o[k][n - 1] for k in range(chans))

    def takeover(h, dev, g, c, what):
        meta = bytearray(dev.meta_bytes); pk = pack_patch(g, c, dev._s.bufs); meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
        d = get_dump(h); prog = bytes(d["prog"][:d["plen"]])
        dev2, _ = connect(h)
        g2 = dev2.adopt(d["plen"], d["watch"], prog, d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
        if not any(n.get("rate") == "block" for n in g.nodes.values()):     # (die staat alleen in de bewaarde patch)
            ok(f"adopt {what}: niets opnieuw te sturen", not dev2.frames(dev2.compile(g2)))
        dev2, _ = connect(h)
        dev2.adopt(d["plen"], d["watch"], prog, d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
        ok(f"recall {what}: niets opnieuw te sturen", not dev2.frames(dev2.compile(dev2.recall(unpack_patch(bytes(meta)), prog, d["cells"]))))
        return g2

    for order, places in (("row", [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1)]), ("col", [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1)])):
        g, u, h, dev, c = grid("knobs", [order, 3, 2, 0, 10], range(6), (3,))
        got = [at(h, (k + 0.5,)) for k in range(6)]
        ok(f"index in, {order}: kiest de cel, met rij en kolom erbij", got == [p + (k, k) for k, p in enumerate(places)], str(got))
        ok(f"index in, {order}: begrensd", (at(h, (-3,))[3], at(h, (99,))[3]) == (0, 5))
        g2 = takeover(h, dev, g, c, f"knobs {order}")
        ok(f"adopt knobs {order}: de nummering terug", any(n["args"] == ([order] if order == "col" else []) + [3, 2, 0, 10] for n in g2.nodes.values()))
        h.close()
        g, u, h, dev, c = grid("knobs", [order, 3, 2, 0, 10], range(6), (0, 1))
        got = [at(h, p) for p in places]
        ok(f"row en col in, {order}: index uit geeft het nummer", got == [p + (k, k) for k, p in enumerate(places)], str(got))
        h.close()
        g, u, h, dev, c = grid("knobs", [order, 3, 2, 0, 10], range(6))
        got = []
        for k in range(6):
            g.nodes[u]["touch"] = (k + 1) * 128 + k + 1; h.send_all(dev.frames(dev.compile(g))); got.append(at(h))
        ok(f"aanraken, {order}: index uit geeft het nummer", got == [p + (k, k) for k, p in enumerate(places)], str(got))
        h.close()

    g, u, h, dev, c = grid("knobs", ["col", 2, 2, 0, 10], range(4), (3, 2))
    at(h, (1, 0)); at(h, (1, 7)); at(h, (2, 7)); at(h, (2, 12))
    ok("index en waarde in: zet de cel met dat nummer", [at(h, (k, 12))[2] for k in range(4)] == [0, 7, 10, 3])
    h.close()

    # read: meteen de standen, ook van cellen die nooit gekozen zijn; per blok en per sample
    def reader(g, name="steps", *mode, src="adc", rate=None):
        a = g.add_node(src, [0] if src == "adc" else [], (300, 0)); rd = g.add_node("read", [name] + list(mode), (300, 50))
        if rate:
            g.nodes[rd]["rate"] = rate
        g.connect(a, rd, 0); g.connect(rd, g.add_node("dac", [4], (300, 100)), 0)
        return rd
    for rate in ("block", "sample"):
        g, u, h, dev, c = grid("toggles", ["steps", "col", 4, 2, 10, 20, 35], [0, 1, 2, 0, 2, 1, 0, 2], (), more=lambda g: reader(g, rate=rate))
        got = [at(h, (k,), chans=5)[4] for k in range(8)]
        ok(f"read op toggles met standen ({rate}): de waarden, zonder de cellen aan te raken", got == [10, 20, 35, 10, 35, 20, 10, 35], str(got))
        ok(f"read op een matrix ({rate}): geen buffer nodig", LOOKUP["buffer"]["id"] not in {c.program[o] for o in c.offsets} and not dev._s.bufs)
        if rate == "sample":
            h.adc(0, [0.0, 1.0, 2.0, 3.0]); ok("read op een matrix: elke sample een andere cel", h.run(4)[4] == [10, 20, 35, 10])
            g2 = takeover(h, dev, g, c, "read op toggles")
            m_ = next(n for n in g2.nodes.values() if n["type"] == LOOKUP["toggles"]["id"]); r_ = next(n for n in g2.nodes.values() if n["type"] == LOOKUP["read"]["id"])
            ok("adopt: read hoort weer bij de matrix", isinstance(m_["args"][0], str) and m_["args"][0] == r_["args"][0] and m_["args"][1] == "col", str((m_["args"], r_["args"])))
        h.close()
    for mode, want in (("clip", [0, 3]), ("wrap", [3, 1]), ("fold", [1, 1]), ("zero", [0, 0])):
        g, u, h, dev, c = grid("sliders", ["steps", 2, 2, 0, 10], range(4), (), more=lambda g: reader(g, "steps", mode))
        got = [at(h, (x,), chans=5)[4] for x in (-1, 5)]
        ok(f"read op een matrix, {mode}", got == want, str(got)); h.close()
    g, u, h, dev, c = grid("toggles", ["steps", 1, 3], [1, 0, 1], (), more=reader)
    ok("read op gewone toggles: 0 en 1", [at(h, (k,), chans=5)[4] for k in range(3)] == [1, 0, 1]); h.close()

    def bus(g):
        j = g.add_node("bus.join", [3], (300, 0)); b = g.add_node("bus.read", ["steps", 3], (300, 50)); sp = g.add_node("bus.split", [1, 1], (300, 80))
        for k, v in enumerate((3, 0, 2)):
            g.connect(g.add_node("const", [v], (300 + 40 * k, 0)), j, k)
        g.connect(j, b, 0); g.connect(b, sp, 0)
        for k in range(3):
            g.connect(sp, g.add_node("dac", [4 + k], (300, 120)), 0, k)
    g, u, h, dev, c = grid("nums", ["steps", 4], [5, 6, 7, 8], (), more=bus)
    ok("bus.read op een matrix", at(h, chans=7)[4:] == (8, 5, 7), str(at(h, chans=7))); h.close()

    # write: alleen bij een verandering, begrensd; de matrix en de editor zien het
    def writer(g, rate=None):
        w = g.add_node("write", ["steps"], (300, 50))
        if rate:
            g.nodes[w]["rate"] = rate
        for k in range(2):
            g.connect(g.add_node("adc", [k], (300 + 60 * k, 0)), w, k)
        g.connect(w, g.add_node("dac", [4], (300, 100)), 0)
        return w
    for rate in ("block", "sample"):
        g, u, h, dev, c = grid("knobs", ["steps", 2, 2, 0, 10], [1, 2, 3, 4], (), more=lambda g: writer(g, rate))
        IDLE = IDLE_SKIP["id"]
        ok(f"write op een matrix ({rate}): de matrix wordt niet overgeslagen", c.program[0] != IDLE)
        base = c.out_cell[u] + 4
        cells = lambda: [get_dump(h)["cells"][base + k] for k in range(4)]                  # noqa: E731
        at(h, (0, 0)); ok(f"write ({rate}): bij het laden verandert er niets", cells() == [1, 2, 3, 4], str(cells()))
        o = at(h, (0, 7), chans=5)
        ok(f"write ({rate}): zet de cel, en de matrix geeft hem meteen", o == (0, 0, 7, 0, 4) and cells() == [7, 2, 3, 4], str((o, cells())))
        at(h, (2, 7)); at(h, (3, 99)); ok(f"write ({rate}): een andere index schrijft ook, begrensd", cells() == [7, 2, 7, 10], str(cells()))
        ok(f"write ({rate}): de editor leest de cellen terug", all(c.views.get((u + 1) * 100000 + k + 1) == base + k for k in range(4)) and len(c.mcu_sets) == 4 and c.watch_n >= base + 4)
        for k, v in enumerate((7, 2, 7, 10)):
            g.nodes[u]["cells"][k]["val"] = float(v); dev._s.shadow[base + k] = to_raw(float(v))     # (wat de editor overneemt)
        g.nodes[u]["cells"][3]["val"] = 5.0; h.send_all(dev.frames(dev.compile(g))); at(h, (3, 99))
        ok(f"write ({rate}): de knop blijft te bedienen zolang index en waarde gelijk blijven", cells() == [7, 2, 7, 5], str(cells()))
        takeover(h, dev, g, dev.compile(g), f"write op knobs ({rate})")
        h.close()
    g, u, h, dev, c = grid("toggles", ["steps", 1, 4, 10, 20, 35], [0] * 4, (), more=writer)
    base = c.out_cell[u] + 4
    at(h, (0, 0))
    for k, x in enumerate((21, 29, 14, 500)):
        at(h, (k, x))
    ok("write op toggles met standen: de dichtstbijzijnde", get_dump(h)["cells"][base:base + 4] == [1, 2, 0, 2], str(get_dump(h)["cells"][base:base + 4]))
    p0 = bytearray(c.program); o_ = next(o for o in c.offsets if TYPES[p0[o]]["name"] == "grid.write")
    n_ok, bad_ = 0, ((10, 255), (11, 255), (16, 4), (17, 0), (17, 65), (18, 65))                 # celadres, modus, cellen, standen
    for off, v in bad_:
        p2 = bytearray(p0); p2[o_ + off] = v
        h.events.clear()
        for o in range(0, len(p2), proto.PROG_CHUNK):
            h.send(proto.msg_prog_write(o, bytes(p2[o:o + proto.PROG_CHUNK])))
        h.send(proto.msg_prog_commit(len(p2), c.watch_n, c.ctrl_len)); n_ok += bool(h.errors())
    ok("grid.write met kapotte bytes: geweigerd", n_ok == len(bad_) - 1 + bool(base % 256 + 255 >= 1024), str(n_ok))
    h.close()

    # wat niet kan, met de reden
    def err(make):
        g = Graph(); u = make(g)
        try:
            Device().compile(g)
        except GraphError as e:
            return str(e) if e.uid == u else f"(verkeerde box) {e}"
        return ""

    def both(g):
        u = g.add_node("knobs", [2, 2]); a = g.add_node("adc", [0]); g.connect(a, u, 0); g.connect(a, u, 3); return u

    def wired(slot, *args):
        def f(g):
            m = g.add_node("toggles", ["a", 2, 2] + list(args)); g.connect(g.add_node("adc", [0]), m, slot); return g.add_node("write", ["a"])
        return f

    def twice(a, b):
        def f(g):
            g.add_node(*a); return g.add_node(*b)
        return f
    for what, make, word in (("index en row samen", both, "not with both"), ("write met een draad op waarde", wired(2), "wire on value"),
                             ("write met een draad op stand", wired(4, 0, 1, 2), "wire on state"),
                             ("twee matrices met een naam", twice(("knobs", ["a", 2]), ("nums", ["a", 2])), "already belongs to another matrix"),
                             ("matrix en buffer met een naam", lambda g: (g.add_node("knobs", ["a", 2]), g.add_node("buffer", ["a", 8]))[0], "already belongs to another buffer"),
                             ("read op triggers", twice(("triggers", ["a", 2]), ("read", ["a"])), "no state"),
                             ("read zonder matrix", lambda g: g.add_node("read", ["a"]), "does not exist")):
        e = err(make); ok(f"{what}: melding", word in e and "verkeerde" not in e, e)
    ok("write met een draad op index: mag", err(wired(3)) == "")


def test_idle():
    """idle.skip: bediening, MIDI-waarden en wat alleen daarvan afhangt draaien alleen na een gebeurtenis; de uitkomst blijft gelijk."""
    IDLE = IDLE_SKIP["id"]
    g = Graph()
    kn = g.add_node("knob", [0, 10], (0, 0)); cc = g.add_node("midi.cc", [1, 7], (60, 0)); mu = g.add_node("*", [], (0, 50)); mt = g.add_node("mtof", [], (0, 80))
    g.nodes[kn]["val"] = 2.0
    g.connect(kn, mu, 0); g.connect(cc, mu, 1); g.connect(mu, mt, 0); g.connect(mt, g.add_node("dac", [0], (0, 120)), 0)
    co = g.add_node("counter", [0, 1000], (100, 0)); g.nodes[co]["rate"] = "block"; g.connect(co, g.add_node("dac", [1], (100, 120)), 0)
    h, dev, c = setup(g)
    nidle = sum(1 for o in c.offsets if o < c.ctrl_len) - 2           # zonder idle.skip zelf en counter
    ok("idle.skip vooraan, met de knob, de cc en het rekenwerk erachter", c.program[0] == IDLE and nidle == 4, str((c.program[0], nidle)))
    h.run(4); h.run(4)
    h.send(proto.msg_profile(True))
    for _ in range(3):
        h.run(4)
    h.poll(1500); h.run(4); h.poll(1501)
    hits = [x for pl in h.of("PROFILE") for x in proto.decode_profile(pl)["hits"]]
    ok("zonder gebeurtenis: overgeslagen, de teller loopt door", hits[:6] == [3, 0, 0, 0, 0, 3], str(hits))
    h.send(proto.msg_profile(False))
    a = h.run(4)[1][0]
    h.cmd("MIDI 176 7 127")
    o = h.run(4)
    ok("een CC: meteen verwerkt", close(o[0][3], 440 * 2 ** ((2 - 69) / 12)) and o[1][0] == a + 1, str(o[0]))
    g.nodes[kn]["val"] = 3.0; h.send_all(dev.frames(dev.compile(g)))
    ok("de knop in de editor: meteen verwerkt", close(h.run(4)[0][3], 440 * 2 ** ((3 - 69) / 12)))
    h.close()

    # willekeurige patches met bediening, MIDI en gewone boxen: met en zonder idle.skip precies hetzelfde, ook na opslaan en laden
    r, bad, used = random.Random(5), [], 0
    srcs = [("knob", [0, 5]), ("slider", []), ("num", []), ("toggle", []), ("toggle", [0, 5, 9]), ("toggles", [1, 3, 2, 4, 6]), ("trigger", []), ("momentary", []), ("momentaries", [2, 2]), ("midi.cc", [1, 1]), ("midi.note", [1]), ("midi.keys", []),
            ("midi.bend", [1]), ("sliders", [2, 2]), ("triggers", [3]), ("adc", [0]), ("blocksize", [])]
    ops = ["+", "*", "?", "max", "mtof", "counter", "delta", "z", "toggle", "trigger", "num", "sah", "gate", "selector", "sliders", "toggles", "triggers", "knob", "momentary", "momentaries"]
    with_args = {"toggle": [[], [3, 4], [1, 5, 2, 0.5]], "toggles": [[], [2, 2, 3, 4], [1, 3, 1, 2, 3]]}
    from compiler import n_inputs_of
    for gi in range(16):
        g = Graph(); us = []
        for k in range(6):
            nm, args = r.choice(srcs)
            us.append(g.add_node(nm, args, (60 * k, 0)))
        for k in range(12):
            nm = r.choice(ops)
            u = g.add_node(nm, r.choice(with_args.get(nm, [[]])), (60 * k, 50 + 30 * k))
            is_grid, by_index = TYPES[g.nodes[u]["type"]].get("grid"), r.random() < 0.5
            for i in range(min(5 if is_grid else 3, 1 if nm in ("knob", "num") else n_inputs_of(g.nodes[u], TYPES[g.nodes[u]["type"]]))):
                if r.random() < 0.8 and not (is_grid and i in ((0, 1) if by_index else (3,))):     # (index of row en col, niet allebei)
                    s_ = r.choice(us)
                    g.connect(s_, u, i, r.randrange(4) if TYPES[g.nodes[s_]["type"]].get("grid") else 0)
            us.append(u)
        for k in range(8):
            s_ = us[-1 - k]
            g.connect(s_, g.add_node("dac", [k], (60 * k, 600)), 0, 2 if TYPES[g.nodes[s_]["type"]].get("grid") else 0)
        for u in us:                                      # een bediening op een noot of CC
            w = TYPES[g.nodes[u]["type"]].get("widget")
            if w in ("knob", "slider", "toggle", "trigger", "momentary") and r.random() < 0.5:
                g.nodes[u]["learn"] = {"kind": "note", "ch": 1, "num": 60} if w in ("toggle", "trigger", "momentary") else {"kind": "cc", "ch": 1, "num": 1}
            if TYPES[g.nodes[u]["type"]].get("grid") == "slider":
                g.nodes[u]["cells"] = [{}, {"learn": {"kind": "cc", "ch": 1, "num": 2}}]
        ev = [r.choice([None, None, "cc", "cc2", "on", "off", "bend", "click", "val", "touch"]) for _ in range(40)]
        nums = [r.random() for _ in ev]
        res = []
        for skip in (True, False):
            for u in us:
                for k in ("val", "hits", "touch"):
                    g.nodes[u].pop(k, None)
                for cell in g.nodes[u].get("cells", ()):
                    cell.pop("val", None)
            h = Harness7(); dev, _ = connect(h)
            if not skip:
                dev.supported = set(dev.supported) - {IDLE}
            c = dev.compile(g); h.send_all(dev.frames(c))
            used += c.program[:1] == bytes([IDLE])
            out = []
            for e, x in zip(ev, nums):
                w = {u: TYPES[g.nodes[u]["type"]] for u in us}
                if e in ("cc", "cc2"): h.cmd(f"MIDI 176 {1 + (e == 'cc2')} {int(x * 127)}")
                elif e == "on": h.cmd("MIDI 144 60 100")
                elif e == "off": h.cmd("MIDI 128 60 0")
                elif e == "bend": h.cmd(f"MIDI 224 0 {int(x * 127)}")
                elif e:
                    for u in us:
                        if e == "click" and w[u].get("widget") == "trigger": g.nodes[u]["hits"] = int(x * 1000)
                        if e in ("val", "click") and w[u].get("widget") == "momentary": g.nodes[u]["val"] = float(e == "val")
                        if e == "val" and w[u].get("widget") in ("knob", "slider"): g.nodes[u]["val"] = x
                        if e == "val" and w[u].get("widget") == "toggle" and g.nodes[u]["args"]: g.nodes[u]["val"] = float(int(x * len(g.nodes[u]["args"])))
                        if e == "touch" and w[u].get("grid"): g.nodes[u]["touch"] = int(x * 1000) * 128 + 1 + int(x * 3)
                    h.send_all(dev.frames(dev.compile(g)))
                h.adc(0, [x if e == "bend" else 0.0] * 4)
                out.append([ch[:] for ch in h.run(4)[:8]])
            res.append((out, h.errors()))
            h.close()
        if repr(res[0]) != repr(res[1]) or res[0][1]:
            k = next((k for k in range(40) if repr(res[0][0][k]) != repr(res[1][0][k])), None)
            bad.append((gi, k, res[0][1]))
    ok(f"met en zonder idle.skip hetzelfde ({used} van 12 patches gebruiken hem)", not bad and used >= 6, str(bad))


def test_press_inputs():
    """toggle en trigger met een draad op hun ingang: elke stijgende flank werkt als een klik."""
    from graph import lamp_fid
    g = Graph()
    ad = g.add_node("adc", [0], (0, 0)); tg = g.add_node("toggle", [], (0, 50)); tr = g.add_node("trigger", [], (100, 50))
    g.connect(ad, tg, 0); g.connect(ad, tr, 0)
    for k, u in enumerate((tg, tr)):
        g.connect(u, g.add_node("dac", [k], (60 * k, 200)), 0)
    h, dev, c = setup(g)
    ok("toggle en trigger met een sample-rate ingang: sample-rate", not {tg, tr} & c.ctrl, str(c.ctrl))
    h.adc(0, [1.0, 1.0, 0.0, 0.5, 0.5, 0.0, -1.0, 0.2])
    out = h.run(8)
    ok("toggle: om op elke flank; hoog bij het laden telt niet", out[0] == [0, 0, 0, 1, 1, 1, 1, 0], str(out[0]))
    ok("trigger: een sample 1 op elke flank", out[1] == [0, 0, 0, 1, 0, 0, 0, 1], str(out[1]))
    cells = get_dump(h)["cells"]
    ok("trigger met draad: de lamp houdt de puls vast", cells[c.views[lamp_fid(tr)]] > 0.9 and cells[c.views[tg]] == 0.0, str(c.views))
    h.adc(0, [0.2] * 3)
    g.nodes[tg]["val"] = 1.0; g.nodes[tr]["hits"] = 5            # ook met een draad blijft klikken werken
    h.send_all(dev.frames(dev.compile(g)))
    out = h.run(3)
    ok("toggle met draad: een klik in de editor werkt ook", out[0] == [1.0] * 3, str(out[0]))
    ok("trigger met draad: een klik in de editor werkt ook", out[1] == [1.0, 0.0, 0.0], str(out[1]))
    h.adc(0, [0.0, 1.0, 1.0])
    ok("toggle: daarna zet een flank hem weer uit", h.run(3)[0] == [1.0, 0.0, 0.0])
    d = get_dump(h)
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    names = sorted(TYPES[n["type"]]["name"] for n in g2.nodes.values())
    ok("adopt: toggle en trigger met hun draad, zonder de lamp", names == ["audio.in", "audio.out", "audio.out", "toggle", "trigger"] and len(g2.links) == 4, str(names))
    ok("adopt: niets opnieuw te sturen", not dev2.frames(dev2.compile(g2)))
    h.close()

    g = Graph()                                          # block-rate: trigger -> toggle -> toggle
    t1 = g.add_node("trigger", [], (0, 0)); t2 = g.add_node("toggle", [], (0, 50)); t3 = g.add_node("toggle", [], (0, 100))
    g.connect(t1, t2, 0); g.connect(t2, t3, 0)
    for k, u in enumerate((t2, t3)):
        g.connect(u, g.add_node("dac", [k], (60 * k, 200)), 0)
    h, dev, c = setup(g)
    ok("toggle en trigger zonder audio: block-rate", {t1, t2, t3} <= c.ctrl, str(c.ctrl))
    h.run(4)
    seen = []
    for k in range(4):
        g.nodes[t1]["hits"] = 100 + k
        h.send_all(dev.frames(dev.compile(g)))
        out = h.run(3)
        seen.append((out[0][2], out[1][2]))
        for u in (t2, t3):                               # wat de editor met de terugmeldingen doet
            v = get_dump(h)["cells"][c.views[u]]
            g.nodes[u]["val"] = v; dev._s.shadow[c.views[u]] = v
        h.run(3)
    ok("trigger zet toggle om; de tweede toggle deelt nog eens door twee", seen == [(1, 1), (0, 1), (1, 0), (0, 0)], str(seen))
    h.close()

    g = Graph()                                          # blok-lus met een buffer ertussen en meer dan een blok samples
    ad = g.add_node("adc", [0], (0, 0)); tg = g.add_node("toggle", [], (0, 50)); mu = g.add_node("*", [2], (0, 100))
    g.connect(ad, tg, 0); g.connect(tg, mu, 0); g.connect(mu, g.add_node("dac", [0], (0, 200)), 0)
    h, dev, c = setup(g)
    sig = [1.0 if k % 5 == 3 else 0.0 for k in range(40)]
    want, st = [], 0
    for x in sig:
        st ^= int(x)
        want.append(st)
    h.adc(0, sig)
    out = h.run(40)
    ok("toggle met draad in een blok: per sample", out[0] == [2.0 * w for w in want], str(out[0]))
    h.close()


def test_states():
    """toggle en toggles met standen: toggle 5 10 (knop) en toggle 0 5 7 (schuifregelaar met een ingang index)."""
    from compiler import n_inputs_of, pack_patch, unpack_patch, PATCH_OFF
    FB = 100000

    def last(h, vals=None, n=2):
        for k, v in (vals or {}).items():
            h.adc(k, [v] * n)
        return [o[-1] for o in h.run(n)]

    def takeover(h, dev, g, c, what):
        """Overnemen (adopt, plat en recall) geeft hetzelfde programma en dezelfde standen; er is niets opnieuw te sturen."""
        meta = bytearray(dev.meta_bytes)
        pk = pack_patch(g, c, dev._s.bufs); meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
        d = get_dump(h); prog = bytes(d["prog"][:d["plen"]])
        dev2, _ = connect(h)
        g2 = dev2.adopt(d["plen"], d["watch"], prog, d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
        if not any(n.get("rate") for n in g.nodes.values()):          # (een geforceerde rate staat alleen in de bewaarde patch)
            ok(f"adopt {what}: niets opnieuw te sturen", not dev2.frames(dev2.compile(g2)))
        dev2, _ = connect(h)
        dev2.adopt(d["plen"], d["watch"], prog, d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
        try:
            g3 = dev2.recall(unpack_patch(bytes(meta)), prog, d["cells"])
            ok(f"recall {what}: niets opnieuw te sturen", not dev2.frames(dev2.compile(g3)))
        except GraphError as e:
            g3 = None
            ok(f"recall {what}", False, str(e))
        return next(n for n in g2.nodes.values() if TYPES[n["type"]]["states"]), g3

    # twee standen: een knop met twee waarden, geen ingang erbij
    g = Graph()
    ad = g.add_node("adc", [0], (0, 0)); tg = g.add_node("toggle", [5, 10], (0, 50)); pl = g.add_node("toggle", [], (90, 50))
    g.connect(ad, tg, 0)
    g.connect(tg, g.add_node("dac", [0], (0, 200)), 0); g.connect(pl, g.add_node("dac", [1], (60, 200)), 0)
    ok("toggle 5 10: een ingang", n_inputs_of(g.nodes[tg], TYPES[g.nodes[tg]["type"]]) == 1)
    h, dev, c = setup(g)
    ok("toggle 5 10: begint op de eerste waarde", last(h)[:2] == [5.0, 0.0])
    g.nodes[tg]["val"] = 1.0; h.send_all(dev.frames(dev.compile(g)))
    ok("toggle 5 10: aan", last(h)[0] == 10.0)
    ok("toggle 5 10: een flank zet hem om", (last(h, {0: 1.0})[0], last(h, {0: 0.0})[0], last(h, {0: 1.0})[0]) == (5.0, 5.0, 10.0))
    n2, _ = takeover(h, dev, g, c, "toggle 5 10")
    h.close()

    # drie standen: volgende en rond, index; sample-rate en block-rate
    for rate in ("sample", "block"):
        g = Graph()
        a0 = g.add_node("adc", [0], (0, 0)); a1 = g.add_node("adc", [1], (60, 0)); tg = g.add_node("toggle", [0, 5, -7.5, 5], (0, 50))
        if rate == "block":                                           # (met een audio-ingang is hij vanzelf sample-rate)
            g.nodes[tg]["rate"] = rate
        g.connect(a0, tg, 0); g.connect(a1, tg, 1); mu = g.add_node("*", [2], (0, 100)); g.connect(tg, mu, 0)
        g.connect(tg, g.add_node("dac", [0], (0, 200)), 0); g.connect(mu, g.add_node("dac", [1], (60, 200)), 0)
        g.nodes[tg]["val"] = 1.0
        h, dev, c = setup(g)
        def go(a=0.0, i=0.0):
            """Twee keer dezelfde ingangen (een audio-ingang op een block-rate box is een tick later), dan de uitgang."""
            last(h, {0: a, 1: i}); r = last(h, {0: a, 1: i})
            return r[0] if r[1] == 2 * r[0] else r
        ok(f"toggle met 4 standen ({rate}): bij het laden de bewaarde stand", go() == 5.0)
        seq = [go(a) for a in (1, 1, 0, 1, 0, 1, 0, 1)]
        ok(f"toggle met 4 standen ({rate}): elke flank de volgende, dan rond", seq == [-7.5, -7.5, -7.5, 5, 5, 0, 0, 5], str(seq))
        seq = [go(0, i) for i in (2, 1.9, 99, -3, 2)]
        ok(f"toggle met 4 standen ({rate}): index kiest (afgerond, begrensd)", seq == [-7.5, 5, 5, 0, -7.5], str(seq))
        ok(f"toggle ({rate}): dezelfde index verandert niets na een flank", (go(1, 2), go(0, 2)) == (5, 5))
        ok(f"toggle ({rate}): de stand gaat terug naar de editor", get_dump(h)["cells"][c.views[tg]] == 3.0 and tg in c.mcu_sets)
        g.nodes[tg]["val"] = 0.0; dev._s.shadow[c.views[tg]] = 3.0
        h.send_all(dev.frames(dev.compile(g)))
        ok(f"toggle ({rate}): de editor kiest ook met een draad op index", go(0, 2) == 0)
        n2, g3 = takeover(h, dev, g, c, f"toggle 0 5 -7.5 5 ({rate})")
        ok(f"adopt ({rate}): de standen terug", n2["args"] == [0, 5, -7.5, 5] and n2["val"] == 0, str(n2))
        before = c.program
        g.nodes[tg]["args"] = [1, 5, -7.5, 5]; c = dev.compile(g); h.send_all(dev.frames(c))
        ok(f"toggle ({rate}): een andere waarde stuurt alleen die cel", go(0, 2) == 1 and c.program == before and len(c.writes) == 1, str(c.writes))
        g.disconnect(a1, tg, 1); h.send_all(dev.frames(dev.compile(g)))
        g.nodes[tg]["val"] = 2.0; h.send_all(dev.frames(dev.compile(g)))
        ok(f"toggle ({rate}): de draad van index weg, dan springt hij niet", go(0, 1) == -7.5)
        ok(f"toggle ({rate}): geen fouten", not h.errors(), str(h.errors()))
        h.close()

    g = Graph(); t2 = g.add_node("toggle", [1, 2, 3]); g.connect(t2, g.add_node("dac", [0]), 0)
    h, dev, c = setup(g)
    a1 = g.add_node("adc", [1]); g.connect(a1, t2, 1); last(h, {1: 0.0}); h.send_all(dev.frames(dev.compile(g)))
    ok("toggle: van 3 standen naar gewoon", last(h)[0] == 1)
    g.nodes[t2]["args"] = []; g.prune_links(); g.nodes[t2]["val"] = 1.0
    h.send_all(dev.frames(dev.compile(g)))
    ok("toggle: zonder standen vervalt de draad op index", len(g.links) == 1 and last(h)[0] == 1.0 and not h.errors())
    h.close()

    # MIDI: een noot is de volgende stand, een regelaar verdeelt zijn bereik
    g = Graph()
    for k, lr in enumerate(({"kind": "note", "ch": 1, "num": 60}, {"kind": "cc", "ch": 1, "num": 7}, {"kind": "nrpn", "ch": 1, "num": 1000})):
        u = g.add_node("toggle", [10, 20, 30], (60 * k, 0)); g.nodes[u]["learn"] = lr
        g.connect(u, g.add_node("dac", [k], (60 * k, 200)), 0)
    h, dev, c = setup(g); last(h)
    seen = []
    for _ in range(4):
        h.cmd("MIDI 144 60 100"); seen.append(last(h)[0]); h.cmd("MIDI 128 60 0"); seen.append(last(h)[0])
    ok("learn noot -> volgende stand, loslaten niets, dan rond", seen == [20, 20, 30, 30, 10, 10, 20, 20], str(seen))
    seen = []
    for x in (0, 42, 43, 84, 85, 127, 1):
        h.cmd(f"MIDI 176 7 {x}"); seen.append(last(h)[1])
    ok("learn CC -> elke stand een derde van het bereik", seen == [10, 10, 20, 20, 30, 30, 10], str(seen))
    for m in ("176 99 7", "176 98 104", "176 6 64", "176 38 1"):
        h.cmd("MIDI " + m)
    ok("learn NRPN -> de middelste", last(h)[2] == 20)
    takeover(h, dev, g, c, "toggle met MIDI-learn")
    h.close()

    # de matrix: dezelfde standen voor elke cel, een vijfde ingang stand
    g = Graph(); u = g.add_node("toggles", [2, 2, 10, 20, 30], (0, 50))
    g.nodes[u]["cells"] = [{}, {"val": 2.0}, {"learn": {"kind": "note", "ch": 1, "num": 60}}, {"learn": {"kind": "cc", "ch": 1, "num": 7}}]
    ok("toggles met 3 standen: vijf ingangen", n_inputs_of(g.nodes[u], TYPES[g.nodes[u]["type"]]) == 5)
    for k in range(4):
        g.connect(g.add_node("adc", [k], (60 * k, 0)), u, (0, 1, 2, 4)[k])
    for k in range(3):
        g.connect(u, g.add_node("dac", [k], (60 * k, 200)), 0, k)
    h, dev, c = setup(g)

    def at(r=0.0, k=0.0, x=0.0, i=0.0):
        v = {0: r, 1: k, 2: x, 3: i}
        last(h, v); last(h, v)
        return tuple(last(h, v)[:3])
    ok("toggles: de waarde van de gekozen cel", (at(), at(0, 1)) == ((0, 0, 10), (0, 1, 30)))
    seq = [at(0, 1, x)[2] for x in (1, 1, 0, 1, 0, 1)]
    ok("toggles: een flank op waarde geeft de volgende stand", seq == [10, 10, 10, 20, 20, 30], str(seq))
    seq = [at(0, 0, 1, i)[2] for i in (1, 2, 7, 0.5)]
    ok("toggles: stand kiest de stand", seq == [20, 30, 30, 10], str(seq))
    ok("toggles: een andere cel kiezen schrijft niets", at(0, 1, 1, 0.5)[2] == 30 and at(1, 0, 1, 0.5)[2] == 10)
    h.cmd("MIDI 144 60 100"); a = at(1, 0, 1, 0.5)[2]; h.cmd("MIDI 176 7 127"); b = at(1, 1, 1, 0.5)[2]
    ok("toggles: noot en CC per cel", (a, b) == (20, 30), str((a, b)))
    cells = get_dump(h)["cells"]
    ok("toggles: de standen gaan terug naar de editor", [cells[c.views[(u + 1) * FB + k + 1]] for k in range(4)] == [0, 2, 1, 2])
    n2, g3 = takeover(h, dev, g, c, "toggles met standen")
    ok("adopt toggles: maat, waarden en standen terug", n2["args"] == [2, 2, 10, 20, 30] and [x["val"] for x in n2["cells"]] == [0, 2, 1, 2], str(n2))
    # kapotte bytes
    prog = bytearray(c.program); o_ = next(o for o, x in c.offsets.items() if x == u and prog[o] == LOOKUP["toggles"]["id"]) + 6 + 10
    n_ok = 0
    for off, v in ((0, 32), (3, 1), (3, 65)):
        p2 = bytearray(prog); p2[o_ + off] = v
        h.events.clear()
        for o in range(0, len(p2), proto.PROG_CHUNK):
            h.send(proto.msg_prog_write(o, bytes(p2[o:o + proto.PROG_CHUNK])))
        h.send(proto.msg_prog_commit(len(p2), c.watch_n, c.ctrl_len))
        n_ok += bool(h.errors())
    ok("toggles met kapotte bytes: geweigerd", n_ok == 3, str(n_ok))
    h.close()

    g = Graph(); u = g.add_node("toggles", [1, 2, -1, 1]); g.nodes[u]["cells"] = [{"val": 1.0}, {}]; ad = g.add_node("adc", [0])
    g.connect(ad, u, 2); g.connect(u, g.add_node("dac", [0]), 0, 2)
    h, dev, c = setup(g)
    seq = []
    for x in (0.0, 1.0, 0.0):
        last(h, {0: x}); last(h, {0: x}); seq.append(last(h, {0: x})[0])
    ok("toggles met 2 standen: aan bij > 0, anders uit, met hun waarden", seq == [1, 1, -1], str(seq))
    h.close()

    bad = 0
    for name, args in (("toggle", [1]), ("toggle", list(range(65))), ("toggle", [1, None, 2]), ("toggles", [2, 2, 5])):
        g = Graph(); g.add_node(name, args)
        try:
            Device().compile(g)
        except GraphError:
            bad += 1
    ok("een stand, een lege plek of te veel standen: een melding", bad == 4, str(bad))


def test_velocity_learn():
    """num, nums, knob en slider met een geleerde noot: elke aanslag zet zijn velocity, ook als die gelijk is aan de vorige."""
    lr = {"kind": "note", "ch": 1, "num": 50}
    g = Graph(); us = []
    for k, (name, args) in enumerate((("num", []), ("num", [0, 1]), ("knob", [0, 127]), ("nums", [1, 2]))):
        u = g.add_node(name, args, (60 * k, 0)); us.append(u)
        g.connect(u, g.add_node("dac", [k], (60 * k, 200)), 0, 2 if name == "nums" else 0)
    h, dev, c = setup(g)
    h.cmd("MIDI 144 50 100"); h.cmd("MIDI 128 50 0"); h.run(3)      # de aanslag waarmee je leert
    for u in us[:3]:
        g.nodes[u]["learn"] = dict(lr)
    g.nodes[us[3]]["cells"] = [{"learn": dict(lr)}, {}]
    h.send_all(dev.frames(dev.compile(g)))

    def now():
        return [round(o[-1], 4) for o in h.run(3)[:4]]
    ok("velocity: leren zelf verandert niets", now() == [0, 0, 0, 0])
    h.cmd("MIDI 144 50 100"); a = now(); h.cmd("MIDI 128 50 0"); b = now()
    want = [100, round(100 / 127, 4), 100, 100]
    ok("velocity: de eerste aanslag na het leren telt, ook even hard als bij het leren", a == want, str(a))
    ok("velocity: noot uit -> 0", b == [0, 0, 0, 0], str(b))
    g.nodes[us[0]]["val"] = 5.0; h.send_all(dev.frames(dev.compile(g))); a = now()
    h.cmd("MIDI 144 50 100"); b = now()
    ok("velocity: na zelf verdraaien zet dezelfde aanslag hem weer", (a[0], b[0]) == (5, 100), str((a, b)))
    h.cmd("MIDI 144 50 1"); a = now(); h.cmd("MIDI 144 50 127"); b = now(); h.cmd("MIDI 144 50 0"); d = now()
    ok("velocity: 1, 127 en aanslag 0 (= noot uit)", (a[0], b[0], d[0]) == (1, 127, 0) and b[1] == 1, str((a, b, d)))
    g.nodes[us[3]]["cells"][1]["learn"] = {"kind": "note", "ch": 1, "num": 51}; h.send_all(dev.frames(dev.compile(g))); now()
    h.cmd("MIDI 144 50 90"); a = now()[3]; h.cmd("MIDI 144 51 70"); b = now()[3]; h.cmd("MIDI 128 50 0"); d = now()[3]; h.cmd("MIDI 128 51 0")
    ok("velocity nums: een andere noot loslaten kiest niets", (a, b, d, now()[3]) == (90, 70, 70, 0), str((a, b, d)))
    ok("velocity: geen fouten", not h.errors(), str(h.errors()))
    h.close()


def test_momentary():
    """momentary en momentaries: 1 zolang de muis, een noot of de ingang hem ingedrukt houdt; na laden los."""
    from patchfile import decode, encode
    lr = {"kind": "note", "ch": 1, "num": 60}
    g = Graph()
    a0 = g.add_node("adc", [0], (0, 0)); a1 = g.add_node("adc", [1], (60, 0)); a2 = g.add_node("adc", [2], (120, 0))
    m = g.add_node("mom", [], (0, 50)); w = g.add_node("momentary", [], (100, 50)); gr = g.add_node("moms", ["pads", 2, 2], (200, 50))
    rd = g.add_node("read", ["pads"], (300, 200)); two = g.add_node("const", [2], (300, 150))
    g.connect(a0, w, 0); g.connect(a1, gr, 2); g.connect(a2, gr, 3); g.connect(two, rd, 0)
    g.nodes[m]["learn"] = dict(lr)
    for k, (u, o) in enumerate(((m, 0), (w, 0), (gr, 2), (gr, 3), (rd, 0))):
        g.connect(u, g.add_node("dac", [k], (60 * k, 300)), 0, o)
    h, dev, c = setup(g)

    def now(x=(0.0, 0.0, 0.0), n=3):
        for _ in range(2):                               # (de matrix is block-rate: een audio-ingang komt een blok later aan)
            for k, v in enumerate(x):
                h.adc(k, [v] * n)
            o = h.run(n)
        return tuple(c_[-1] for c_ in o[:5])

    def put(u, v, k=None):
        (g.nodes[u] if k is None else grid_cells(g.nodes[u])[k])["val"] = v
        h.send_all(dev.frames(dev.compile(g)))
    ok("momentary: los na het laden", now() == (0,) * 5)
    put(m, 1.0); a = now(), now(); put(m, 0.0)
    ok("momentary: 1 zolang de muis drukt, dan 0", (a[0][0], a[1][0], now()[0]) == (1, 1, 0), str(a))
    h.cmd("MIDI 144 60 5"); a = now(), now(); h.cmd("MIDI 128 60 0"); b = now()
    ok("momentary: 1 zolang de noot ingedrukt is, dan 0", (a[0][0], a[1][0], b[0]) == (1, 1, 0), str((a, b)))
    ok("momentary: de ingang drukt en laat los", (now((1.0, 0, 0))[1], now((0.5, 0, 0))[1], now((0.0, 0, 0))[1]) == (1, 1, 0))
    put(w, 1.0); a = now()[1]; put(w, 0.0)
    ok("momentary met draad: de muis werkt ook", (a, now()[1]) == (1, 0))
    ok("momentary: met een draad of noot leest de editor de stand terug", {m, w} <= c.mcu_sets and m in c.views)

    ok("momentaries: waarde drukt de gekozen cel in", now((0, 1.0, 1.0)) == (0, 0, 1, 1, 0) and now((0, 1.0, 2.0)) == (0, 0, 1, 2, 1))
    cells = get_dump(h)["cells"]; at = c.out_cell[gr] + 4
    ok("momentaries: de vorige cel ging los", list(cells[at:at + 4]) == [0, 0, 1, 0], str(cells[at:at + 4]))
    ok("momentaries: waarde naar 0 laat los", now((0, 0, 2.0))[2:] == (0, 2, 0))
    put(gr, 1.0, 2); put(gr, 1.0, 0); a = now((0, 0, 0.0)); put(gr, 0.0, 0); b = now((0, 0, 0.0)); put(gr, 0.0, 2)
    ok("momentaries: meer tegelijk, en read leest ze", (a[2:], b[2:], now()[4]) == ((1, 0, 1), (0, 0, 1), 0), str((a, b)))

    d = get_dump(h); dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    ok("adopt momentary: niets opnieuw te sturen, met zijn noot", not dev2.frames(dev2.compile(g2))
       and [n.get("learn") for n in g2.nodes.values() if TYPES[n["type"]]["name"] == "momentary"].count(lr) == 1)
    h.close()

    # ingedrukt wordt niet bewaard: niet in het bestand, en na opslaan en opstarten is de MCU ook los
    g = Graph(); m = g.add_node("momentary", [], (0, 0)); gr = g.add_node("momentaries", [1, 2], (100, 0))
    g.connect(m, g.add_node("dac", [0], (0, 100)), 0); g.connect(gr, g.add_node("dac", [1], (60, 100)), 0, 2)
    g.nodes[m]["val"] = 1.0; g.nodes[gr]["cells"] = [{"val": 1.0}, {"learn": dict(lr)}]; g.nodes[gr]["touch"] = 129
    g3 = Graph.from_dict(decode(encode(g.to_dict())))
    ok("momentary: ingedrukt staat niet in het bestand", "val" not in str(g.to_dict()) and g3.nodes[gr]["cells"][1]["learn"] == lr, str(g.to_dict()["nodes"]))
    g.nodes[m]["val"] = 0.0; g.nodes[gr]["cells"][0]["val"] = 0.0
    h, dev, c = setup(g); h.run(3)
    g.nodes[m]["val"] = 1.0; g.nodes[gr]["cells"][0]["val"] = 1.0; h.send_all(dev.frames(dev.compile(g)))
    o = h.run(3); a = (o[0][-1], o[1][-1])
    h.send(proto.msg_save()); h.poll(2000); h.cmd("REBOOT"); o = h.run(3)
    ok("momentary: ingedrukt bewaard, los na het opstarten", (a, (o[0][-1], o[1][-1])) == ((1, 1), (0, 0)), str((a, o[0], o[1])))
    h.close()


def test_widget_learn():
    """MIDI-learn op bedieningsboxen (midi.bind): CC, noot, bend, velocity, aftertouch, program change en NRPN; LEARN 3."""
    from compiler import pack_patch, unpack_patch, PATCH_OFF
    g = Graph()
    boxes = [("knob", [0, 10], 5.0, {"kind": "cc", "ch": 1, "num": 74}),
             ("toggle", [], 0.0, {"kind": "note", "ch": 1, "num": 60}),
             ("trigger", [], None, {"kind": "note", "ch": 1, "num": 61}),
             ("num", [], 0.0, {"kind": "prog", "ch": 1, "num": 0}),
             ("slider", [0, 1], 0.0, {"kind": "bend", "ch": 2, "num": 0}),
             ("knob", [0, 127], 0.0, {"kind": "note", "ch": 3, "num": 50}),
             ("num", [0, 1], 0.0, {"kind": "at", "ch": 4, "num": 0}),
             ("knob", [0, 1], 0.0, {"kind": "pat", "ch": 4, "num": 40}),
             ("slider", [0, 16383], 0.0, {"kind": "nrpn", "ch": 5, "num": 1000})]
    us = []
    for k, (name, args, val, lr) in enumerate(boxes):
        u = g.add_node(name, args, (60 * k, 0))
        if val is not None:
            g.nodes[u]["val"] = val
        g.nodes[u]["learn"] = lr
        g.connect(u, g.add_node("dac", [k], (60 * k, 200)), 0)
        us.append(u)
    h, dev, c = setup(g)
    out = h.run(2)
    ok("learn: geen sprong bij het laden", [o[-1] for o in out[:9]] == [5.0, 0, 0, 0, 0, 0, 0, 0, 0], str([o[-1] for o in out[:9]]))
    ok("learn: gekoppelde boxen staan in views", all(u in c.views for u in us if TYPES[g.nodes[u]["type"]]["name"] != "trigger"))
    for m in ("176 74 127", "144 60 100", "192 5 0", "225 0 96", "146 50 64", "211 100 0", "163 40 127",
              "180 99 7", "180 98 104", "180 6 64", "180 38 1"):
        h.cmd("MIDI " + m)
    h.cmd("MIDI 144 61 90")
    out = h.run(3)
    last = [o[-1] for o in out[:9]]
    ok("learn CC 74 -> knob 0..10: 10", last[0] == 10.0, str(last))
    ok("learn noot 60 -> toggle aan", last[1] == 1.0, str(last))
    ok("learn noot 61 -> trigger: een tick 1", out[2] == [1.0, 1.0, 1.0], str(out[2]))
    ok("learn program change -> num 5", last[3] == 5.0, str(last))
    ok("learn bend -> slider 0..1", close(last[4], 12288 / 16383, 1e-6), str(last))
    ok("learn velocity noot 50 -> knob 0..127: 64", close(last[5], 64.0, 1e-4), str(last))
    ok("learn kanaal-aftertouch -> num 0 1", close(last[6], 100 / 127, 1e-6), str(last))
    ok("learn polyfone aftertouch noot 40 -> 1", close(last[7], 1.0, 1e-6), str(last))
    ok("learn NRPN 1000 met CC 38 (14 bit) -> 8193", close(last[8], 8193.0, 1e-2), str(last))
    h.cmd("MIDI 128 60 0"); out = h.run(2)
    ok("toggle: loslaten verandert niets", out[1] == [1.0, 1.0], str(out[1]))
    h.cmd("MIDI 144 60 80"); out = h.run(2)
    ok("toggle: opnieuw indrukken zet hem uit", out[1] == [0.0, 0.0], str(out[1]))
    h.cmd("MIDI 144 61 0"); h.run(1); h.cmd("MIDI 144 61 70"); out = h.run(2)
    ok("trigger: volgende aanslag weer een puls", out[2] == [1.0, 1.0], str(out[2]))
    h.cmd("MIDI 146 51 127"); h.cmd("MIDI 128 51 0"); out = h.run(1)
    ok("velocity: een andere noot verandert niets", close(out[5][-1], 64.0, 1e-4), str(out[5]))
    # de editor klikt de trigger zelf: dat werkt nog naast de MIDI-teller
    g.nodes[us[2]]["hits"] = 99
    h.send_all(dev.frames(dev.compile(g)))
    out = h.run(2)
    ok("trigger: klik in de editor naast MIDI", out[2] == [1.0, 1.0], str(out[2]))
    # andere grenzen: nieuwe koppeling, geen sprong
    g.nodes[us[0]]["args"] = [0, 20]
    g.nodes[us[0]]["val"] = 3.0
    h.send_all(dev.frames(dev.compile(g)))
    out = h.run(2)
    ok("nieuwe grenzen: geen sprong", out[0] == [3.0, 3.0], str(out[0]))
    h.cmd("MIDI 176 74 0"); out = h.run(1)
    ok("nieuwe grenzen: CC 0 -> 0", out[0] == [0.0], str(out[0]))
    # adopt en recall: de koppelingen komen terug, zelfde programma
    c = dev.compile(g)
    h.send_all(dev.frames(c))
    meta = bytearray(full_meta_flat(c, dev))
    pk = pack_patch(g, c, dev._s.bufs)
    meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
    send_meta(h, bytes(meta))
    d = get_dump(h)
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    lrs = sorted((TYPES[n["type"]]["name"], n["learn"]["kind"]) for n in g2.nodes.values() if n.get("learn"))
    ok("adopt: alle koppelingen terug", len(lrs) == 9 and ("trigger", "note") in lrs and ("slider", "nrpn") in lrs, str(lrs))
    p2 = dev2.compile(g2, dry=True).program
    ok("adopt: zelfde programma", p2 == c.program, p2.hex() + " / " + c.program.hex())
    g3 = dev2.recall(unpack_patch(bytes(d["meta"])), bytes(d["prog"][:d["plen"]]), d["cells"])
    ok("recall: koppelingen en zelfde programma", g3.nodes[us[8]]["learn"]["num"] == 1000 and dev2.compile(g3, dry=True).program == c.program)
    # loskoppelen: de instructie verdwijnt
    del g.nodes[us[0]]["learn"]
    c2 = dev.compile(g)
    ok("loskoppelen: programma korter", len(c2.program) < len(c.program))
    h.close()
    # LEARN 3: alles, een noot pas bij loslaten, aftertouch gaat voor
    h = Harness7()
    connect(h)

    def learned(*msgs):
        h.events.clear()
        h.send(proto.msg_learn(True, any_msg=True))
        for m in msgs:
            h.cmd("MIDI " + m)
        h.cmd("POLL 5")
        ev = h.of("LEARNED")
        return [proto.decode_learned(e) for e in ev]
    ok("LEARN 3: noot pas bij loslaten", learned("144 60 100") == [])
    ok("LEARN 3: noot + loslaten = noot", learned("144 60 100", "128 60 0") == [(1, 0, 60)])
    ok("LEARN 3: noot + polyfone aftertouch", learned("145 60 100", "161 60 30") == [(5, 1, 60)])
    ok("LEARN 3: noot + kanaal-aftertouch", learned("145 60 100", "209 30 0") == [(4, 1, 0)])
    ok("LEARN 3: program change", learned("194 7 0") == [(6, 2, 7)])
    ok("LEARN 3: NRPN als NRPN, na alle vier", learned("180 99 7", "180 98 104", "180 6 64") == [] and learned("180 38 0") == [(3, 4, 1000)] and learned("180 96 0") == [(3, 4, 1000)])
    ok("LEARN 3: bend", learned("227 0 64") == [(2, 3, 0)])
    ok("LEARN 3: CC", learned("178 7 9") == [(0, 2, 7)])
    h.events.clear(); h.send(proto.msg_learn(True)); h.cmd("MIDI 209 30 0"); h.cmd("MIDI 194 7 0"); h.cmd("POLL 6")
    ok("LEARN 1: geen aftertouch of program change", not h.of("LEARNED"))
    h.close()


def test_control_rate():
    """Blokdeel: bedieningswaarden en pure bewerkingen erop een keer per blok; lussen, toestand en audio per sample."""
    from compiler import PATCH_OFF  # noqa: F401
    g = Graph()
    sl = g.add_node("slider", [0, 10], (0, 0)); g.nodes[sl]["val"] = 4.0
    m = g.add_node("*", [0.5], (0, 40)); g.connect(sl, m, 0)                       # blokdeel
    ad = g.add_node("adc", [0], (100, 0)); ma = g.add_node("*", [], (100, 40))       # audio x blokwaarde: per sample
    g.connect(ad, ma, 0); g.connect(m, ma, 1); g.connect(ma, g.add_node("dac", [0], (100, 80)), 0)
    acc = g.add_node("+", [1], (200, 0)); g.connect(acc, acc, 0)                     # lus: telt per sample, blijft per sample
    g.connect(acc, g.add_node("dac", [1], (200, 80)), 0)
    bf = g.add_node("buffer", ["b", 4], (300, 0))
    wr = g.add_node("write", ["b"], (300, 40)); g.connect(sl, wr, 1)                 # index 0 (constante), waarde uit de slider
    rd = g.add_node("read", ["b"], (300, 80)); g.connect(rd, g.add_node("dac", [2], (300, 120)), 0)
    bf2 = g.add_node("buffer", ["c", 4], (400, 0))                                   # buffer c: ook per sample beschreven
    w1 = g.add_node("write", ["c"], (400, 40)); g.connect(sl, w1, 1)
    w2 = g.add_node("write", ["c", 1], (400, 80)); g.connect(ad, w2, 1)
    h, dev, c = setup(g)
    ok("blokdeel: slider, *, write en read op b", {sl, m, wr, rd} <= c.ctrl and c.ctrl_len > 0, str(c.ctrl))
    ok("per sample: audio, lus, buffer met een write per sample", not ({ma, acc, w1, w2, ad} & c.ctrl), str(c.ctrl))
    ok("buffers in het blokdeel", bf in c.ctrl and bf2 in c.ctrl)
    h.adc(0, [1.0, 2.0, 3.0])
    out = h.run(3)
    ok("audio x blokwaarde", out[0] == [2.0, 4.0, 6.0], str(out[0]))
    ok("lus telt per sample", out[1] == [1.0, 2.0, 3.0], str(out[1]))
    ok("read uit het blokdeel", out[2] == [4.0] * 3, str(out[2]))
    g.nodes[sl]["val"] = 8.0
    h.send_all(dev.frames(dev.compile(g)))
    out = h.run(2)
    ok("nieuwe slider-stand in het volgende blok", out[0] == [4.0, 8.0] and out[2] == [8.0, 8.0], str(out[:3]))
    d = get_dump(h)
    ok("dump geeft het blokdeel mee", d["ctrl"] == c.ctrl_len, str((d["ctrl"], c.ctrl_len)))
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d["ctrl"])
    c2 = dev2.compile(g2)
    ok("adopt: zelfde programma en blokdeel, niets te sturen", c2.program == c.program and c2.ctrl_len == c.ctrl_len
       and not [f for f in dev2.frames(c2) if proto.FrameParser().feed(f)[0][0] == proto.CMD["PROG_COMMIT"]])
    h.events.clear(); h.send(proto.msg_save()); h.poll(3000)
    h.cmd("REBOOT")
    h.adc(0, [1.0, 1.0])
    out = h.run(2)
    ok("na herstart: blokdeel werkt nog", out[0] == [4.0, 4.0] and out[2] == [8.0, 8.0], str(out[:3]))
    h.events.clear()
    h.send(proto.msg_prog_commit(len(c.program), c.watch_n, 1))                     # midden in een instructie
    ok("blokdeel niet op een instructiegrens: geweigerd", h.of("ERROR"), str(h.events[-3:]))
    h.close()


def test_profiler():
    """PROFILE: steekproeven per instructie. De harnas is gebouwd met DIREK_PROFILE_EACH_INSTR: elke uitgevoerde instructie is een
    steekproef, dus het blokdeel telt een keer per blok en de rest per sample. PTICK = steekproeven buiten process()."""
    g = Graph()
    sl = g.add_node("slider", [0, 10], (0, 0)); g.nodes[sl]["val"] = 2.0
    ad = g.add_node("adc", [0], (100, 0)); ma = g.add_node("*", [], (100, 40))
    g.connect(ad, ma, 0); g.connect(sl, ma, 1); g.connect(ma, g.add_node("dac", [0], (100, 80)), 0)
    h, dev, c = setup(g)
    ok("PONG: profiler beschikbaar (bit 1)", connect(h)[1]["flags"] & 2)
    order = [c.offsets[o] for o in sorted(c.offsets)]
    nctl = sum(1 for o in c.offsets if o < c.ctrl_len)
    h.poll(1)
    h.events.clear()
    h.send(proto.msg_profile(True))
    ok("PROFILE 1 zet de timer aan", h.timer == [True], str(h.timer))
    h.send(proto.msg_profile(True))
    ok("nog eens PROFILE 1: niet opnieuw", h.timer == [True], str(h.timer))
    for _ in range(3):
        h.run(4)
    h.cmd("PTICK 5")                               # buiten process(): telt alleen mee in het totaal
    h.poll(1500)                                   # venster dicht bij de volgende steekproef
    h.run(4)
    h.poll(1501)
    ev = [proto.decode_profile(pl) for pl in h.of("PROFILE")]
    ok("PROFILE komt na een seconde", ev, str(h.events[-5:]))
    if ev:
        e = ev[0]
        hits = [x for p_ in ev for x in p_["hits"]]
        na = len(order) - nctl
        ok("PROFILE: aantal instructies, steekproeven en rest", e["ninstr"] == len(order) and e["total"] == 3 * nctl + 12 * na + 5
           and e["rest"] == 0, str(e))
        ok("PROFILE: blokdeel een keer per blok, de rest per sample", hits[:nctl] == [3] * nctl and hits[nctl:] == [12] * na,
           str((nctl, hits)))
    h.events.clear()
    h.run(4); h.run(4)
    h.send_all(dev.frames(dev.compile(g)))         # niets veranderd: geen wissel, het venster blijft geldig
    g.nodes[sl]["args"] = [0, 20]
    h.send_all(dev.frames(dev.compile(g)))         # wel een wissel: dit venster wordt niet gestuurd
    h.run(4); h.poll(2600); h.run(4); h.poll(2601)
    ok("programmawissel: dat venster wordt niet gestuurd", not h.of("PROFILE"), str(len(h.of("PROFILE"))))
    h.run(4); h.run(4); h.poll(3700); h.run(4); h.poll(3701)
    ok("daarna weer wel", h.of("PROFILE"))
    h.events.clear()
    h.send(proto.msg_profile(False)); h.run(4); h.poll(5000); h.run(4); h.poll(5001)
    ok("PROFILE uit: niets meer en de timer uit", not h.of("PROFILE") and h.timer == [True, False], str(h.timer))
    h.send(proto.msg_profile(False))
    ok("nog eens PROFILE 0: niet opnieuw", h.timer == [True, False], str(h.timer))
    h.cmd("PROFILER 0")
    h.send(proto.msg_profile(True))
    ok("zonder profiler: geweigerd", h.errors() and h.errors()[-1] == ("BAD_CMD", proto.SPEC["commands"]["PROFILE"]), str(h.errors()))
    ok("zonder profiler: PONG-bit 1 uit", not connect(h)[1]["flags"] & 2)
    h.close()


def test_overload():
    """OVERLOAD: de kern bewaart de modus (0 of 1) voor de firmware, ook in het opslagbeeld en in de dump-kop."""
    g = Graph()
    g.connect(g.add_node("adc", [0], (0, 0)), g.add_node("dac", [0], (0, 40)), 0)
    h, dev, c = setup(g)
    ok("PONG: overbelastingsmodi bekend (bit 2)", connect(h)[1]["flags"] & 4)
    h.cmd("OVLMODE")
    ok("na het opstarten: modus 0", h.ovl == 0, str(h.ovl))
    h.send(proto.msg_overload(1)); h.cmd("OVLMODE")
    ok("OVERLOAD 1", h.ovl == 1 and not h.errors(), str((h.ovl, h.errors())))
    h.send(proto.msg_overload(2)); h.cmd("OVLMODE")
    ok("OVERLOAD 2 (bestaat niet meer): BAD_VALUE, modus blijft", h.ovl == 1 and h.errors() and h.errors()[-1][0] == "BAD_VALUE", str((h.ovl, h.errors())))
    h.events.clear()
    d = get_dump(h)
    ok("dump-kop geeft de modus mee", d.get("ovl") == 1, str(d.get("ovl")))
    h.send(proto.msg_save()); h.poll(10)
    h.send(proto.msg_overload(0))
    h.cmd("REBOOT"); h.cmd("OVLMODE")
    ok("bewaard en teruggeladen: modus 1 (niet de onbewaarde 0)", h.booted and h.ovl == 1, str((h.booted, h.ovl)))
    h.events.clear()
    h.cmd("OVLDECL 0")
    h.send(proto.msg_overload(1))
    ok("zonder setOverloadModes: BAD_CMD", h.errors() and h.errors()[-1] == ("BAD_CMD", proto.SPEC["commands"]["OVERLOAD"]), str(h.errors()))
    ok("zonder setOverloadModes: PONG-bit 2 uit", not connect(h)[1]["flags"] & 4)
    h.close()


def test_usb_audio():
    """USB_AUDIO: usb.in en usb.out, de indeling uit de editor (opslagbeeld, dump-kop), en de overbelastingsmodi met kanalen die er niet zijn."""
    g = Graph()
    u = [g.add_node("usb.in", [k], (60 * k, 0)) for k in (0, 1, 5, 7)]
    half = g.add_node("*", [0.5], (0, 40)); g.connect(u[0], half, 0)
    for src, d in ((half, ("usb.out", 0)), (u[1], ("usb.out", 1)), (u[1], ("usb.out", 6)), (u[2], ("dac", 2)), (u[3], ("dac", 3)), (u[0], ("dac", 9))):
        g.connect(src, g.add_node(d[0], [d[1]], (0, 80)), 0)
    U = {next(n["id"] for n in proto.SPEC["nodes"] if n["name"] == k) for k in ("usb.in", "usb.out")}
    h = Harness7(); dev, p = connect(h)
    ok("usb: zonder setUsbAudio kent de kern ze niet (PONG)", not U & p["supported"] and not p["flags"] & 16 and "audio.in" in {proto.SPEC["nodes"][i]["name"] for i in p["supported"]})
    try:
        dev.compile(g); bad = False
    except GraphError:
        bad = True
    ok("usb: ... en de editor weigert de patch", bad)
    h.send(proto.msg_usb_audio(4, 4))
    ok("usb: ... en USB_AUDIO geeft BAD_CMD", h.errors()[-1] == ("BAD_CMD", proto.CMD["USB_AUDIO"]), str(h.errors()))
    h.close()
    # een programma met usb.in dat toch komt: weigeren, want die pointers zijn er niet
    h = Harness7(); dev, p = connect(h); dev.supported = None
    h.events.clear(); h.send_all(dev.frames(dev.compile(g)))
    ok("usb: ... en de kern een programma ermee (BAD_OP)", any(e[0] == "BAD_OP" for e in h.errors()), str(h.errors()))
    h.close()
    h = Harness7(); h.cmd("AUDDECL 1"); h.cmd("USBDECL 1"); dev, p = connect(h)
    ok("usb: met setUsbAudio wel", U <= p["supported"] and p["flags"] & 16)
    c = dev.compile(g); h.send_all(dev.frames(c)); h.events.clear()
    for a, b in ((4, 2), (5, 3), (8, 8), (0, 6), (10, 0), (254, 10)):
        h.send(proto.msg_usb_audio(a, b))
    ok("usb: wat niet kan: BAD_VALUE", [e[0] for e in h.errors()] == ["BAD_VALUE"] * 6, str(h.errors()))
    x = [[f32(math.sin(i / 5 + k)) for i in range(48)] for k in range(8)]
    for k in range(8):
        h.usb(k, x[k])
    zero = [0.0] * 48
    def check(name, a, b, out):
        out = [[f32(v) for v in o] for o in out]             # het harnas schrijft 9 cijfers
        want = lambda k: x[k] if k < a else zero
        ok(f"usb {a}x{b}, {name}: usb.in naar dac", out[9] == want(0) and out[2] == want(5) and out[3] == want(7), str((out[9][:3], out[2][:3])))
        ok(f"usb {a}x{b}, {name}: usb.out", all((out[10 + k] == [f32(v * 0.5) for v in want(0)] if k == 0 else out[10 + k] == want(1) if k in (1, 6) else out[10 + k] == zero) if k < b
                                                else out[10 + k] == [] for k in range(8)), str([o[:3] for o in out[10:]]))
    h.misc.clear(); h.cmd("HLOOP 1"); h.misc.clear()
    for a, b in ((8, 0), (6, 2), (4, 4), (2, 6), (0, 8), (0, 0)):
        h.send(proto.msg_usb_audio(a, b)); h.cmd("HLOOP 2"); h.cmd("HLOOP 3")
        h.misc = [m for m in h.misc if m != "HP"]
        ok(f"usb {a}x{b}: de firmware zet het een keer om", h.misc[0] == f"USB {a} {b}" and len(h.misc) == 2, str(h.misc)); h.misc.clear()
        check("process", a, b, h.run(48))
        for m in range(2):
            h.send(proto.msg_overload(m)); h.cmd("HLOOP 4"); h.cmd("HRUN 48 10"); h.cmd("HRUN 48 10")
            check(f"Host modus {m}", a, b, h.out)
    # te zwaar, in elke modus: alleen kanalen die er zijn, en stilte in modus 1
    h.send(proto.msg_usb_audio(2, 6))
    for m in range(2):
        h.send(proto.msg_overload(m)); h.cmd("HLOOP 5")
        for _ in range(12):
            h.cmd("HRUN 48 1500")
        ok(f"usb: te zwaar in modus {m}", all(len(o) == 48 for o in h.out[:16]) and h.out[16] == h.out[17] == [], str([len(o) for o in h.out]))
        if m == 1:
            ok("usb: modus 1 geeft stilte op usb.out", h.out[11] == zero, str(h.out[11][:4]))
    h.send(proto.msg_overload(0)); h.cmd("HLOOP 6")
    h.events.clear(); d = get_dump(h)
    ok("usb: dump-kop", d.get("usb") == (2, 6), str(d.get("usb")))
    h.send(proto.msg_save()); h.poll(10)
    h.send(proto.msg_usb_audio(8, 0)); h.misc.clear(); h.cmd("REBOOT"); h.cmd("HLOOP 1")
    ok("usb: bewaard, na het opstarten weer 2x6", h.booted and h.misc and h.misc[0] == "USB 2 6", str((h.booted, h.misc)))
    check("na het opstarten", 2, 6, h.run(48))
    h.close()


def test_audio_modes():
    """AUDIO: samplerate en blokgrootte uit de editor, ook in het opslagbeeld en de dump-kop; korte blokken: een tick per ~ms."""
    g = Graph()
    g.connect(g.add_node("samplerate", [], (0, 0)), g.add_node("dac", [0], (0, 40)), 0)
    ph = g.add_node("phasor", [1000], (100, 0)); g.connect(ph, g.add_node("dac", [1], (100, 40)), 0)
    h, dev, c = setup(g)
    ok("PONG zonder setAudioModes: niets te kiezen", connect(h)[1]["rates"] == [] and not connect(h)[1]["flags"] & 8)
    h.send(proto.msg_audio(96000, 48))
    ok("... en AUDIO geeft BAD_CMD", h.errors()[-1] == ("BAD_CMD", proto.CMD["AUDIO"]), str(h.errors()))
    h.cmd("AUDDECL 1")
    p = connect(h)[1]
    ok("PONG: samplerates en blokken", p["rates"] == [16000, 32000, 48000, 96000] and p["blocks"] == (8, 128) and p["block"] == 48 and p["flags"] & 8, str(p["rates"]))
    h.events.clear()
    for bad in ((44100, 48), (48000, 4), (48000, 256)):
        h.send(proto.msg_audio(*bad))
    ok("wat niet kan: BAD_VALUE", [e[0] for e in h.errors()] == ["BAD_VALUE"] * 3, str(h.errors()))
    h.cmd("HLOOP 1"); h.misc.clear()
    h.send(proto.msg_audio(96000, 128)); h.cmd("HLOOP 2"); h.cmd("HLOOP 3")
    ok("AUDIO: de firmware zet het een keer om", h.misc == ["AUDIO 96000 128"], str(h.misc))
    out = h.run(128)
    ok("de graph rekent op 96 kHz", out[0][-1] == 96000 and abs((out[1][40] - out[1][39]) % 1 - 1000 / 96000) < 1e-5, str(out[1][38:41]))
    h.events.clear(); d = get_dump(h)
    ok("dump-kop: samplerate en blok", (d.get("rate"), d.get("block")) == (96000, 128), str((d.get("rate"), d.get("block"))))
    h.send(proto.msg_save()); h.poll(10)
    h.misc.clear(); h.cmd("REBOOT"); h.cmd("HLOOP 1")
    ok("bewaard: na het opstarten weer 96 kHz, 128", h.booted and h.misc == ["AUDIO 96000 128"], str((h.booted, h.misc)))
    ok("... en de graph klopt", h.run(128)[0][-1] == 96000)
    h.close()
    # blokken van 8 op 48 kHz: het blokdeel eens per zes blokken, zelfde toonhoogte
    g = Graph()
    sah = g.add_node("phasor", [100], (0, 0)); g.nodes[sah]["rate"] = "block"
    g.connect(sah, g.add_node("dac", [0], (0, 40)), 0)
    h, dev, c = setup(g)
    ok("(phasor in het blokdeel)", sah in c.ctrl)
    h.cmd("AUDDECL 1"); h.send(proto.msg_audio(48000, 8)); h.cmd("HLOOP 1")
    v = []
    for _ in range(24):
        v.append(h.run(8)[0][-1])
    steps = [i for i in range(1, 24) if v[i] != v[i - 1]]
    ok("blok 8: een tick per zes blokken (1 ms)", steps == [6, 12, 18] or steps == [5, 11, 17, 23], str((steps, v)))
    ok("... met de stap van 1 ms", abs(v[steps[1]] - v[steps[0]] - 0.1) < 1e-5, str(v))
    h.cmd("HRUN 8 200")
    st = h.of("STATS"); h.poll(5000); s = proto.decode_stats(h.of("STATS")[-1])
    ok("STATS: samplerate, blok en te laat (200 us in 166)", (s["sample_rate"], s["blocksize"], s["overruns"]) == (48000, 8, 1), str(s))
    # overbelasting met een blok van 128 (2667 us): te laat, dan het volgende blok stil
    h.send(proto.msg_audio(48000, 128)); h.send(proto.msg_overload(1)); h.cmd("HLOOP 2")
    h.cmd("HRUN 128 10"); h.cmd("HLOOP 3")                            # het te late blok hierboven afhandelen
    h.cmd("HRUN 128 3000"); a = h.out[0]
    h.cmd("HRUN 128 10"); b = h.out[0]
    h.cmd("HLOOP 4"); h.cmd("HRUN 128 10")
    ok("modus 1 met een blok van 128: stilte na een te laat blok, daarna weer geluid", any(a) and len(a) == 128 and b == [0.0] * 128 and any(h.out[0]), str((a[-4:], b[-4:], h.out[0][-4:])))
    h.close()


def proc_lines(h, cmds):
    """Commando's een voor een naar het harnas; alle regels die het print (cmd() zelf bewaart de ruwe TX-regels niet)."""
    out = []
    for c in cmds:
        h.p.stdin.write(c + "\nV\n"); h.p.stdin.flush()
        while True:
            o = h.p.stdout.readline().strip()
            if o.startswith("PLEN"):
                break
            if not o.startswith("VAL"):
                out.append(o)
    return out


def test_host():
    """direk::Host (Host.h): MIDI in voor het blok en uit erna, de editorring, en de overbelastingsmodi met een nepklok."""
    g = Graph()
    g.connect(g.add_node("adc", [0], (0, 0)), g.add_node("dac", [0], (0, 40)), 0)
    g.connect(g.add_node("midi.cc", [1, 1], (100, 0)), g.add_node("dac", [1], (100, 40)), 0)
    g.connect(g.add_node("adc", [1], (200, 0)), g.add_node("midi.ccout", [3, 7], (200, 40)), 0)
    h = Harness7()
    dev, _ = connect(h)
    c = dev.compile(g)
    # het programma via de ring van de Host (zoals de USB-interrupt) en host.loop (feed + poll)
    for f in dev.frames(c):
        h.cmd("HRX " + f.hex())
    h.cmd("HLOOP 1")
    ok("Host: programma via rx + loop", h.plen == len(c.program), str((h.plen, len(c.program))))
    ramp = [float(i) for i in range(8)]
    h.adc(0, ramp); h.adc(1, [0.5])

    def hrun(n, us):
        h.misc.clear(); h.cmd(f"HRUN {n} {us}")
        hp = [m for m in h.misc if m.startswith("HP")]
        return [list(x) for x in h.out], bytes.fromhex(hp[-1][3:]) if hp and len(hp[-1]) > 3 else b""

    h.cmd("HMIN b0017f")
    out, sent = hrun(8, 100)
    ok("Host: MIDI in telt al in hetzelfde blok", out[1] == [1.0] * 8, str(out[1]))
    ok("Host: audio gewoon door", out[0] == ramp, str(out[0]))
    ok("Host: MIDI uit na het blok (ccout is block-rate: de adc komt een tick later, eerst 0)", sent == bytes([0xB2, 7, 0]), sent.hex())
    out, sent = hrun(8, 100)
    ok("Host: MIDI uit na het blok", sent == bytes([0xB2, 7, 64]), sent.hex())
    out, sent = hrun(8, 100)
    ok("Host: niets nieuws, niets verstuurd", sent == b"", sent.hex())
    h.adc(1, [1.0]); hrun(8, 100)                                    # de nieuwe waarde staat nu in de cel van adc
    h.cmd("HROOM 2")
    out, sent = hrun(8, 100)
    ok("Host: te weinig ruimte, het bericht wacht", sent == b"", sent.hex())
    h.cmd("HROOM 100000")
    out, sent = hrun(8, 100)
    ok("Host: daarna komt het", sent == bytes([0xB2, 7, 127]), sent.hex())
    # overbelasting, blok van 8 samples = 166 us; MARK 777 = uitgang niet aangeraakt
    M = [777.0] * 8
    def mode(m):
        h.send(proto.msg_overload(m)); h.cmd("OVLMODE")
        h.cmd("HLOOP 2"); hrun(8, 10); hrun(8, 10)          # terug naar rust
    mode(1)
    a, _ = hrun(8, 500)
    b, _ = hrun(8, 10)
    c2, _ = hrun(8, 10)
    h.cmd("HLOOP 3")
    d, _ = hrun(8, 10)
    ok("modus 1: te laat blok telt, dan stilte tot de hoofdlus draaide", a[0] == ramp and b[0] == [0.0] * 8 and c2[0] == [0.0] * 8 and d[0] == ramp, str((a[0], b[0], c2[0], d[0])))
    mode(0)
    outs = [hrun(8, 500)[0][0] for _ in range(5)]
    ok("modus 0: 4 te laat doorrekenen, dan overslaan (uitgang onaangeroerd)", outs[:4] == [ramp] * 4 and outs[4] == M, str(outs))
    # audioIrq: het werk om process() heen telt mee (process() 150 us past in 166 us, met 30 us eromheen niet)
    def irq(us, *tot):
        r = hrun(8, us)[0][0]
        for t in tot:
            h.cmd(f"HIRQ {t}")
        return r
    mode(0)
    h.cmd("HIRQ 0")                                                 # de blokken hiervoor liepen zonder audioIrq
    outs = [irq(150, 180) for _ in range(6)]
    ok("audioIrq: net te zwaar door het werk eromheen, na 4 te late blokken overslaan", outs[:5] == [ramp] * 5 and outs[5] == M, str(outs))
    h.cmd("HLOOP 5")
    ok("audioIrq: na een ronde van de hoofdlus weer rekenen", irq(100, 130) == ramp)
    outs = [irq(130, 160) for _ in range(8)]
    ok("audioIrq: past het met het werk eromheen, dan niets overslaan", outs == [ramp] * 8, str(outs))
    outs = []
    for _ in range(8):                                               # twee blokken in een interrupt: 30 us per blok, niet 60
        outs += [hrun(8, 130)[0][0], irq(130, 320)]
    ok("audioIrq: twee blokken in een interrupt, het werk eromheen per blok", outs == [ramp] * 16, str(outs))
    outs = [irq(130, 160, 20) for _ in range(7)]                      # een tweede DMA-interrupt zonder audio(): 30 + 20 us
    ok("audioIrq: een interrupt zonder audio() telt mee", outs[-1] == M, str(outs))
    h.cmd("HLOOP 6"); irq(10, 10); irq(10, 10)
    # de hoofdlus heeft recht op 2% van de tijd, ook als geen blok te laat is (165 van 166 us) of om en om een (140/192 us)
    for naam, tijden, lo, hi in (("165 us", [165], 4, 10), ("om en om te laat", [140, 192], 4, 10), ("150 us", [150], 0, 0)):
        mode(0); h.cmd("HIRQ 0")
        sk = [hrun(8, tijden[i % len(tijden)])[0][0] == M for i in range(400)]
        ok(f"hoofdlus houdt tijd: {naam}", lo <= sum(sk) <= hi and not any(a and b for a, b in zip(sk, sk[1:])), str(sum(sk)))
    mode(1); h.cmd("HIRQ 0")
    sk = [hrun(8, 165)[0][0] for _ in range(400)]
    ok("hoofdlus houdt tijd, modus 1: stilte in dat blok", 4 <= sum(o == [0.0] * 8 for o in sk) <= 10 and all(o in (ramp, [0.0] * 8) for o in sk))
    mode(0); h.cmd("HLOOP 7")
    h.cmd("HCLOCK 0")
    outs = [hrun(8, 5000)[0][0] for _ in range(6)]
    ok("zonder klok: altijd doorrekenen", outs == [ramp] * 6, str(outs[-1]))
    h.close()
    # verzamelen: een dump in weinig grote stukken, ook als USB even bezig is, en de inhoud blijft gelijk
    h = Harness7(); dev, _ = connect(h); c = dev.compile(g)
    for f in dev.frames(c):
        h.send(f)
    h.cmd("HWRITER")
    raw = proc_lines(h, ["HRX " + proto.msg_dump(proto.DUMP_PROG, 0, 4096).hex(), "SER 0", "HLOOP 1000", "HLOOP 1001", "SER 1"] + [f"HLOOP {1002 + i}" for i in range(20)]
                     + ["HRX " + proto.msg_dump(proto.DUMP_CELLS, 0, 4096).hex()] + [f"HLOOP {1022 + i}" for i in range(20)])
    tx = [bytes.fromhex(x[3:]) for x in raw if x.startswith("TX ")]
    ps = proto.FrameParser(); prog = b""; end = False
    for cmd, p in ps.feed(b"".join(tx)):
        if cmd == proto.EVT["DUMP"]:
            kind, x = proto.decode_dump(p)
            prog += x[1] if kind == proto.DUMP_PROG else b""
            end = end or kind == proto.DUMP_END
    ok("Host.setWriter: dump compleet en gelijk", end and prog == bytes(c.program) and ps.bad_frames == 0, str((end, len(prog), ps.bad_frames)))
    ok("Host.setWriter: grote stukken, hooguit 1024 bytes", max(map(len, tx)) > 900 and max(map(len, tx)) <= 1024, str(max(map(len, tx))))
    # wachten: boven 3 kB in de ring, los na een ronde, en na 250 ms zonder hoofdlus (blokken van 1 ms)
    stuk = "HRX " + "01" * 1000
    def hold(cmds):
        return [x for x in proc_lines(h, cmds) if x.startswith("HOLD")]
    h.cmd("HHOLD 1")
    ok("Host.rx: tot 3 kB niet wachten", hold([stuk] * 3) == [], "")
    ok("Host.rx: bijna vol, dan wachten", hold([stuk]) == ["HOLD 1"], "")
    ok("Host.loop: ring leeg, dan weer door", hold(["HLOOP 2000"]) == ["HOLD 0"], "")
    hold([stuk] * 4)
    r = hold(["HRUN 48 10"] * 250); r2 = hold(["HRUN 48 10"]); r3 = hold([stuk])
    ok("Host.rx: hoofdlus staat stil, na 250 ms toch door en niet opnieuw wachten", (r, r2, r3) == ([], ["HOLD 0"], []), str((r, r2, r3)))
    h.close()


def test_span():
    """process() met minder samples dan de span: toonhoogte en tempo blijven gelijk en de patch ziet de gewone samplerate."""
    g = Graph()
    for k, (box, arg) in enumerate((("phasor", 437), ("lfo", 7))):
        o = g.add_node(box, [arg], (100 * k, 0)); g.connect(o, g.add_node("dac", [k], (100 * k, 40)), 0)
    sl = g.add_node("slide", [960, 960], (200, 0))                 # 20 ms omhoog en omlaag
    g.connect(g.add_node("adc", [0], (200, -40)), sl, 0); g.connect(sl, g.add_node("dac", [2], (200, 40)), 0)
    for k, box in enumerate(("samplerate", "blocksize", "uptime")):
        g.connect(g.add_node(box, [], (300 + 100 * k, 0)), g.add_node("dac", [3 + k], (300 + 100 * k, 40)), 0)
    def speel(lengtes):
        h, dev, c = setup(g)
        ph, rest = 0.0, []
        vorig = None
        for i, n in enumerate(lengtes):
            if i == 10: h.adc(0, [1.0])
            h.cmd("SPAN 48"); out = [list(x) for x in h.run(n)]
            for v in out[0]:
                ph += (v - vorig) % 1.0 if vorig is not None else 0.0
                vorig = v
            rest.append([x[-1] for x in out[1:6]])
        err = h.errors(); h.close()
        return ph, rest, err
    ref = speel([48] * 60)
    for naam, ls in (("40", [40] * 60), ("12", [12] * 60), ("wisselend 48..12", [48 - (i * 7) % 37 for i in range(60)])):
        ph, rest, err = speel(ls)
        ok(f"span, {naam} samples: phasor 437 Hz maakt evenveel rondes", abs(ph - ref[0]) < 0.04 and not err, str((ph, ref[0], err)))
        ok(f"span, {naam} samples: lfo loopt gelijk", all(abs(a[0] - b[0]) < 0.01 or abs(abs(a[0] - b[0]) - 1) < 0.01 for a, b in zip(rest, ref[1])), str((rest[-1], ref[1][-1])))
        ok(f"span, {naam} samples: slide even snel", all(abs(a[1] - b[1]) < 0.005 for a, b in zip(rest, ref[1])), str((rest[20], ref[1][20])))
        ok(f"span, {naam} samples: samplerate en blocksize gewoon, uptime loopt door", all(a[2:4] == [48000.0, 48.0] and 0 <= b[4] - a[4] <= 4 for a, b in zip(rest, ref[1])), str((rest[-1], ref[1][-1])))


def test_flashstore():
    """direk::FlashStore: twee vakken met CRC32, opslaan in stappen (een sector wissen of schrijven per poll), alleen wat verandert,
    bestand tegen stroomuitval; het slanke beeld (alleen cellen die de editor beheert). Nepflash met sectoren van 256 bytes."""
    g = Graph()
    ad = g.add_node("adc", [0], (0, 0)); k = g.add_node("knob", [0, 1], (100, 0)); m = g.add_node("*", [], (0, 40))
    g.connect(ad, m, 0); g.connect(k, m, 1); g.connect(m, g.add_node("dac", [0], (0, 80)), 0)
    ph = g.add_node("phasor", [], (200, 0)); g.connect(g.add_node("const", [100], (200, -40)), ph, 0)
    g.connect(ph, g.add_node("dac", [1], (200, 80)), 0)
    g.nodes[k]["val"] = 0.5
    h = Harness7()
    base = 512

    def stat():
        h.misc.clear(); h.cmd("FSSTAT"); h.cmd("FSSLOT")
        st = [m for m in h.misc if m.startswith("FSSTAT")][-1].split()
        sl = [m for m in h.misc if m.startswith("FSSLOT")][-1].split()
        return int(st[1]), int(st[2]), int(sl[1]), int(sl[2])

    def save(max_polls=1000, stop_after=None):
        """SAVE en poll tot SAVED (of tot stop_after polls: 'stroom eraf'). -> (polls, gelukt)."""
        h.events.clear(); h.send(proto.msg_save())
        for n in range(1, max_polls + 1):
            h.poll(10 + n)
            if h.of("SAVED") or h.errors():
                return n, bool(h.of("SAVED"))
            if stop_after is not None and n >= stop_after:
                return n, False
        return max_polls, False

    h.misc.clear(); h.cmd("FSPOKE 10 42"); h.cmd(f"FSBEGIN {base}")
    ok("FlashStore: lege flash, niets geladen", "FSB 0" in h.misc, str(h.misc))
    dev, _ = connect(h)
    c = dev.compile(g); h.send_all(dev.frames(c))
    h.adc(0, [2.0])
    h.run(48)
    stat()
    polls, good = save()
    e, w, slot, seq = stat()
    ok("SAVE in stappen: SAVED, hooguit een wis- of schrijfactie per poll", good and e > 0 and e == w and polls >= e + w, str((polls, e, w)))
    ok("SAVE: eerste vak, volgnummer 1", (slot, seq) == (0, 1), str((slot, seq)))
    h.misc.clear(); h.cmd("FSPEEK 10")
    ok("SAVE: flash voor base blijft staan", "FSPEEK 42" in h.misc, str(h.misc))
    first = e
    h.run(480)                                   # de phasor loopt door: toestand verandert, het beeld niet
    polls, good = save()
    e, w, slot, seq = stat()
    ok("SAVE zonder wijziging (toestand loopt): niets geschreven", good and (e, w) == (0, 0) and (slot, seq) == (0, 1), str((e, w, slot, seq)))
    h.send(proto.msg_mem_write(c.out_cell[k], [0.25]))   # de knop draaien (zoals de editor)
    polls, good = save()
    e, w, slot, seq = stat()
    ok("SAVE na een draaiknop: ander vak, volgnummer 2", good and (slot, seq) == (1, 2), str((slot, seq)))
    ok("eerste keer in vak B: alles schrijven", e == first, str((e, first)))
    h.send(proto.msg_mem_write(c.out_cell[k], [0.75]))
    polls, good = save()
    e, w, slot, seq = stat()
    ok("SAVE na een draaiknop in een beschreven vak: alleen kop- en celsector", good and (slot, seq) == (0, 3) and 1 <= e <= 2, str((e, slot, seq)))
    h.misc.clear(); h.cmd(f"FSREBOOT {base}"); h.cmd("FSSLOT")
    out = h.run(4)
    ok("na herstart: nieuwste vak (knop 0.75) geladen", h.booted and out[0] == [1.5] * 4 and "FSSLOT 0 3" in h.misc, str((h.booted, out[0], h.misc)))
    ok("na herstart: toestand (phasor) begint op 0", out[1][0] < 0.005, str(out[1]))
    # beschadigd nieuwste vak (A, 0.75): het andere (B, 0.25) laadt
    h.cmd(f"FSPOKE {base + 40} 0"); h.cmd(f"FSPOKE {base + 41} 0")
    h.misc.clear(); h.cmd(f"FSREBOOT {base}"); h.cmd("FSSLOT")
    out = h.run(4)
    ok("beschadigd vak A: vak B (knop 0.25) laadt", h.booted and out[0] == [0.5] * 4 and "FSSLOT 1 2" in h.misc, str((h.booted, out[0], h.misc)))
    connect(h)
    h.send(proto.msg_mem_write(c.out_cell[k], [0.6]))
    polls, good = save()
    e, w, slot, seq = stat()
    ok("daarna opslaan: in het beschadigde vak A, volgnummer 3", good and (slot, seq) == (0, 3), str((slot, seq)))
    # stroom eraf midden in een SAVE (naar vak B): dat vak is ongeldig, de vorige patch (A, 0.6) laadt
    h.send(proto.msg_mem_write(c.out_cell[k], [0.1]))
    polls, good = save(stop_after=2)
    h.misc.clear(); h.cmd(f"FSREBOOT {base}"); h.cmd("FSSLOT")
    out = h.run(4)
    ok("stroom eraf tijdens SAVE: vorige patch (0.6) laadt", not good and h.booted and all(close(x, 1.2) for x in out[0]) and "FSSLOT 0 3" in h.misc, str((good, h.booted, out[0], h.misc)))
    h.close()


def test_block_core():
    """Blokuitvoering in de kern, met bytecode met de hand: tijdelijke buffers (ingang 0xFF00 + id, uitgang in de ob-byte),
    eilanden (ob bit 7: samen per sample) en de controles. De compiler gebruikt dit pas in stap 2."""
    op = {n["name"]: n["id"] for n in proto.SPEC["nodes"]}
    u16 = lambda x: x.to_bytes(2, "little")                                    # noqa: E731
    TMP, ONE = 0xFF00, 500                                                     # cel 500 = 1.0

    def load(prog, ctl=0):
        h = Harness7()
        connect(h)
        h.send(proto.msg_mem_write(ONE, [1.0]))
        h.events.clear()
        h.send(proto.msg_prog_write(0, prog))
        h.send(proto.msg_prog_commit(len(prog), 0, ctl))
        return h

    # adc -> tmp0;  + (tmp0, 1) -> tmp1;  dac <- tmp1: alles per blok
    adc = bytes([op["audio.in"]]) + u16(10) + bytes([0x00, 0])
    add = bytes([op["+"]]) + u16(11) + bytes([0x01]) + u16(TMP + 0) + u16(ONE)
    dac = bytes([op["audio.out"]]) + u16(12) + bytes([0x7F]) + u16(TMP + 1) + bytes([0])
    h = load(adc + add + dac)
    ok("blok: programma aangenomen", not h.errors(), str(h.errors()))
    h.cmd("ADC 0 0.5 -0.25 0.125")
    o = h.run(100)                                                             # in stukken van block_max samples
    pat = [0.5, -0.25, 0.125]
    ok("blok via tijdelijke buffers: dac = adc + 1 (100 samples)", all(close(o[0][i], pat[i % 3] + 1.0, 1e-6) for i in range(100)), str(o[0][:6]))
    h.close()
    # eiland: A = B + 1, B = A (B staat na A): per sample loopt het op; zonder eilandbit leest A steeds B van het blok ervoor
    def counter(island):
        a = bytes([op["+"]]) + u16(20) + bytes([0xFF if island else 0x01]) + u16(21) + u16(ONE)
        b = bytes([op["num"]]) + u16(21) + bytes([0xFF if island else 0x7F]) + u16(20)
        put = bytes([op["tmp.put"]]) + u16(20) + bytes([0x81]) + u16(20) if island else b""   # eiland -> blok: via tmp.put
        d = bytes([op["audio.out"]]) + u16(22) + bytes([0x7F]) + u16(TMP + 1) + bytes([0])
        return a + b + put + d
    h = load(counter(True))
    o = h.run(100)
    ok("eiland: per sample, ook over de grens van een stuk (1..100)", not h.errors() and all(close(o[0][i], i + 1.0) for i in range(100)), str((h.errors(), o[0][60:68])))
    o = h.run(5)
    ok("eiland: het volgende blok gaat verder (101..105)", all(close(o[0][i], 101.0 + i) for i in range(5)), str(o[0]))
    h.close()
    h = load(counter(False))
    o = h.run(10)
    ok("zonder eiland: A ziet B van het vorige blok (alles 1)", all(close(x, 1.0) for x in o[0]), str(o[0]))
    o = h.run(10)
    ok("zonder eiland: volgend blok alles 2", all(close(x, 2.0) for x in o[0]), str(o[0]))
    h.close()
    # blok -> eiland -> blok: tmp.get zet sample s in de cel, het eiland rekent, tmp.put schrijft terug
    get = bytes([op["tmp.get"]]) + u16(10) + bytes([0xFF]) + u16(TMP + 0)
    inc = bytes([op["+"]]) + u16(11) + bytes([0xFF]) + u16(10) + u16(ONE)
    put = bytes([op["tmp.put"]]) + u16(11) + bytes([0x82]) + u16(11)
    d = bytes([op["audio.out"]]) + u16(12) + bytes([0x7F]) + u16(TMP + 2) + bytes([0])
    h = load(adc + get + inc + put + d)
    h.cmd("ADC 0 0.5 -0.25 0.125")
    o = h.run(100)
    ok("tmp.get/tmp.put: blok -> eiland -> blok (adc + 1)", not h.errors() and all(close(o[0][i], pat[i % 3] + 1.0, 1e-6) for i in range(100)), str((h.errors(), o[0][:6])))
    h.close()
    # z.blk: een sample vertraging per blok, met toestand over de grens van een stuk en van een blok
    zs = bytes([op["z.blk"]]) + u16(40) + bytes([0x01]) + u16(41) + u16(TMP + 0)
    d = bytes([op["audio.out"]]) + u16(42) + bytes([0x7F]) + u16(TMP + 1) + bytes([0])
    h = load(adc + zs + d)
    h.cmd("ADC 0 0.5 -0.25 0.125 1")
    o1 = h.run(100)[0]; o2 = h.run(7)[0]
    pat4 = [0.5, -0.25, 0.125, 1.0]
    want = [0.0] + [pat4[i % 4] for i in range(106)]
    ok("z.blk: per blok een sample later (107 samples, twee blokken)", not h.errors() and all(close(x, y, 1e-6) for x, y in zip(o1 + o2, want)), str((h.errors(), o1[:6], o2[:3])))
    h.close()
    # midi.in: vier uitgangen in vier tijdelijke buffers (ob .. ob + 3); dac leest 'nieuw' (ob + 3)
    mi = bytes([op["midi.in"]]) + u16(30) + bytes([0x04])
    d = bytes([op["audio.out"]]) + u16(34) + bytes([0x7F]) + u16(TMP + 7) + bytes([0])
    h = load(mi + d)
    h.cmd("MIDI 144 60 100"); h.cmd("MIDI 128 60 0")
    o = h.run(8)[0]; o2 = h.run(4)[0]; o3 = h.run(4)[0]
    ok("midi.in per blok: een bericht per tick, 'nieuw' de hele tick", not h.errors() and o == [1.0] * 8 and o2 == [1.0] * 4 and o3 == [0.0] * 4,
       str((h.errors(), o, o2, o3)))
    h.close()
    # controles
    def bad(prog, ctl, name):
        h = load(prog, ctl)
        ok(name, ("BAD_ADDR", 0) in h.errors(), str(h.errors()))
        h.close()
    bad(adc + add + dac, len(adc), "blokdeel met een tijdelijke buffer: BAD_ADDR")
    bad(bytes([op["audio.out"]]) + u16(12) + bytes([0x7F]) + u16(TMP + proto.SPEC["limits"]["tmp_bufs"]) + bytes([0]), 0, "tijdelijke buffer voorbij de laatste: BAD_ADDR")
    bad(bytes([op["audio.in"]]) + u16(10) + bytes([proto.SPEC["limits"]["tmp_bufs"], 0]), 0, "uitgangsbuffer voorbij de laatste: BAD_ADDR")
    bad(bytes([op["midi.in"]]) + u16(30) + bytes([proto.SPEC["limits"]["tmp_bufs"] - 3]), 0, "midi.in: vier uitgangsbuffers passen niet meer: BAD_ADDR")
    bad(bytes([op["audio.out"]]) + u16(12) + bytes([0x7F]) + u16(0xF000) + bytes([0]), 0, "adres tussen cellen en buffers: BAD_ADDR")
    bad(bytes([op["audio.out"]]) + u16(12) + bytes([0xFF]) + u16(TMP + 0) + bytes([0]), 0, "eiland leest een tijdelijke buffer: BAD_ADDR")
    bad(bytes([op["+"]]) + u16(11) + bytes([0x81]) + u16(ONE) + u16(ONE), 0, "eiland schrijft een tijdelijke buffer (alleen tmp.put mag dat): BAD_ADDR")
    bad(bytes([op["tmp.put"]]) + u16(11) + bytes([0xFF]) + u16(11), 0, "tmp.put zonder buffer: BAD_ADDR")
    bad(bytes([op["tmp.get"]]) + u16(11) + bytes([0xFF]) + u16(ONE), 0, "tmp.get leest een cel: BAD_ADDR")
    # zb.wr zoekt zijn zb.rd in het hele programma, dus ook voorbij wat al gecontroleerd is (het harnas stopt bij lezen buiten DIREK_ILEN)
    zbwr = next(t for t in TYPES.values() if t["name"] == "zb.wr")
    bad(bytes([zbwr["id"]]) + u16(11) + bytes([0x7F]) + u16(ONE) * len(zbwr["inputs"]) + bytes(3) + bytes([0xFF] * 4), 0, "zb.wr met een ongeldige opdracht erachter: BAD_ADDR")


def test_block_rate():
    """Block-rate: de rate volgt de ingangen, ook voor boxen met toestand; die rekenen dan een keer per tick (een blok)."""
    from nodespec import control_rate
    g = Graph()
    tg = g.add_node("toggle", [], (0, 0)); g.nodes[tg]["val"] = 1.0
    cn = g.add_node("counter", [0, 100], (0, 40)); g.connect(tg, cn, 0)               # telt 1 per tick zolang de toggle aan is
    g.connect(cn, g.add_node("dac", [0], (0, 80)), 0)
    kn = g.add_node("knob", [0, 10], (100, 0)); g.nodes[kn]["val"] = 2.0
    dl = g.add_node("delta", [], (100, 40)); g.connect(kn, dl, 0)                      # verschil met de vorige tick
    g.connect(dl, g.add_node("dac", [1], (100, 80)), 0)
    zz = g.add_node("z", [], (200, 40)); g.connect(kn, zz, 0)                          # een tick vertraging
    g.connect(zz, g.add_node("dac", [2], (200, 80)), 0)
    sl = g.add_node("slide", [4, 4], (300, 40)); g.connect(kn, sl, 0)                  # loopt op samples: sample-rate
    g.connect(sl, g.add_node("dac", [3], (300, 80)), 0)
    ad = g.add_node("adc", [0], (400, 0))
    ca = g.add_node("counter", [0, 100], (400, 40)); g.connect(ad, ca, 0)              # audio-ingang: sample-rate
    g.connect(ca, g.add_node("dac", [4], (400, 80)), 0)
    tr = g.add_node("trigger", [], (500, 0))
    ct = g.add_node("counter", [0, 100], (500, 40)); g.connect(tr, ct, 0)               # telt 1 per klik
    g.connect(ct, g.add_node("dac", [5], (500, 80)), 0)
    k2 = g.add_node("knob", [0, 1], (600, 0)); g.nodes[k2]["val"] = 0.25
    co = g.add_node("midi.ccout", [1, 7], (600, 40)); g.connect(k2, co, 0)            # MIDI uit: block-rate
    h, dev, c = setup(g)
    ok("block-rate: counter, delta, z, trigger, ccout op block-rate ingangen", {cn, dl, zz, tr, ct, co} <= c.ctrl, str(c.ctrl))
    ok("sample-rate: slide en een counter op audio", not ({sl, ca} & c.ctrl), str(c.ctrl))
    h.adc(0, [1.0])
    out = h.run(4)
    ok("counter telt een keer per tick", out[0] == [1.0] * 4, str(out[0]))
    ok("counter op audio telt per sample", out[4] == [1.0, 2.0, 3.0, 4.0], str(out[4]))
    ok("delta: eerste tick 2", out[1] == [2.0] * 4, str(out[1]))
    ok("z: eerste tick nog 0", out[2] == [0.0] * 4, str(out[2]))
    out = h.run(4)
    ok("counter: tweede tick 2", out[0] == [2.0] * 4, str(out[0]))
    ok("delta: knob gelijk, 0", out[1] == [0.0] * 4, str(out[1]))
    ok("z: een tick later 2", out[2] == [2.0] * 4, str(out[2]))
    ok("slide loopt per sample", out[3][0] < out[3][3] < 2.0, str(out[3]))
    g.nodes[tr]["hits"] = 5
    h.send_all(dev.frames(dev.compile(g)))
    h.run(3); out = h.run(3)
    ok("trigger + counter: een klik telt 1", out[5] == [1.0] * 3, str(out[5]))
    h.midi_out.clear(); h.cmd("MOUT")
    g.nodes[k2]["val"] = 0.5
    h.send_all(dev.frames(dev.compile(g)))
    h.midi_out.clear(); h.run(3); h.run(3); h.cmd("MOUT")
    ok("ccout block-rate: een bericht bij een nieuwe stand", h.midi_out == [(0xB0, 7, 64)], str(h.midi_out))
    h.close()


def test_rate_force():
    """Rate met de hand forceren (node-veld "rate"): block-rate ook met een audio-ingang (die levert zijn laatste sample, van de
    vorige tick), sample-rate ook met block-rate ingangen; MIDI blijft block-rate. Een geforceerde phasor stapt met de tickduur.
    ticks2samps/samps2ticks rekenen met de blokgrootte; uptime telt samples. De rate gaat mee door opslaan, subpatches en
    expressieboxen."""
    from boxtext import expr_graph
    g = Graph()
    kn = g.add_node("knob", [0, 1000], (0, 0)); g.nodes[kn]["val"] = 100.0
    pb = g.add_node("phasor", [], (0, 40)); g.connect(kn, pb, 0); g.nodes[pb]["rate"] = "block"
    g.connect(pb, g.add_node("dac", [0], (0, 80)), 0)
    ps = g.add_node("phasor", [], (100, 40)); g.connect(kn, ps, 0)                     # automatisch: phasor blijft sample-rate
    g.connect(ps, g.add_node("dac", [1], (100, 80)), 0)
    ad = g.add_node("adc", [0], (200, 0))
    cb = g.add_node("counter", [0, 100], (200, 40)); g.connect(ad, cb, 0); g.nodes[cb]["rate"] = "block"
    g.connect(cb, g.add_node("dac", [2], (200, 80)), 0)
    k2 = g.add_node("knob", [0, 10], (300, 0)); g.nodes[k2]["val"] = 1.0
    ad2 = g.add_node("+", [0], (300, 40)); g.connect(k2, ad2, 0); g.nodes[ad2]["rate"] = "sample"
    cs = g.add_node("counter", [0, 100], (300, 80)); g.connect(ad2, cs, 0)            # volgt de geforceerde + : sample-rate
    g.connect(cs, g.add_node("dac", [3], (300, 120)), 0)
    t3 = g.add_node("knob", [0, 10], (400, 0)); g.nodes[t3]["val"] = 3.0
    t2s = g.add_node("ticks2samps", [], (400, 40)); g.connect(t3, t2s, 0)
    g.connect(t2s, g.add_node("dac", [4], (400, 80)), 0)
    s2t = g.add_node("samps2ticks", [], (500, 40)); g.connect(g.add_node("const", [96.0], (500, 0)), s2t, 0)
    g.connect(s2t, g.add_node("dac", [5], (500, 80)), 0)
    mc = g.add_node("midi.cc", [1, 1], (600, 0)); g.nodes[mc]["rate"] = "sample"      # MIDI: niet te forceren, blijft block-rate
    g.connect(mc, g.add_node("dac", [6], (600, 40)), 0)
    up = g.add_node("uptime", [], (700, 0))
    g.connect(up, g.add_node("dac", [7], (700, 40)), 0)
    h, dev, c = setup(g)
    ok("forceren: phasor en counter block-rate, + en de counter erna sample-rate, midi.cc blijft block-rate",
       {pb, cb, mc} <= c.ctrl and not ({ps, ad2, cs} & c.ctrl), str(c.ctrl))
    h.adc(0, [1.0])
    o1 = [list(x) for x in h.run(48)]
    o2 = [list(x) for x in h.run(48)]
    ok("geforceerde phasor stapt per tick met de tickduur (100 Hz, 48 samples: 0.1 per tick)",
       all(close(v, 0.1, 1e-5) for v in o1[0]) and all(close(v, 0.2, 1e-5) for v in o2[0]), str((o1[0][:2], o2[0][:2])))
    ok("... en loopt gelijk met een phasor per sample aan het eind van de tick",
       close(o1[1][-1], 0.1, 1e-5) and close(o2[1][-1], 0.2, 1e-5), str((o1[1][-1], o2[1][-1])))
    ok("geforceerde counter op adc: een keer per tick, met de laatste sample van de vorige tick",
       o1[2] == [0.0] * 48 and o2[2] == [1.0] * 48, str((o1[2][:2], o2[2][:2])))
    ok("counter na een + die sample-rate geforceerd is: telt per sample", o1[3][:3] == [1.0, 2.0, 3.0], str(o1[3][:3]))
    ok("ticks2samps: 3 ticks = 3 x 48 samples", o1[4] == [144.0] * 48, str(o1[4][:2]))
    ok("samps2ticks: 96 samples = 2 ticks", o1[5] == [2.0] * 48, str(o1[5][:2]))
    ok("uptime: samples sinds de start", o2[7][0] == 48.0 and o2[7][-1] == 95.0, str((o2[7][0], o2[7][-1])))
    h.close()
    g2 = Graph.from_dict(g.to_dict())
    ok("opslaan en laden: rate blijft", g2.nodes[pb].get("rate") == "block" and g2.nodes[ad2].get("rate") == "sample"
       and "rate" not in g2.nodes[ps], str([(u, n.get("rate")) for u, n in g2.nodes.items() if n.get("rate")]))
    # een subpatch-box geeft zijn rate door aan alles erin zonder eigen rate
    sub = Graph()
    i1 = sub.add_node("inlet", [], (0, 0)); ph = sub.add_node("phasor", [], (0, 40)); sub.connect(i1, ph, 0)
    sz = sub.add_node("slide", [4, 4], (0, 80)); sub.connect(ph, sz, 0); sub.nodes[sz]["rate"] = "sample"
    o_ = sub.add_node("outlet", [], (0, 120)); sub.connect(sz, o_, 0)
    g = Graph()
    k = g.add_node("knob", [0, 10], (0, 0))
    sb = g.add_node("patcher", ["p"], (0, 40)); g.nodes[sb]["sub"] = sub; g.nodes[sb]["rate"] = "block"; g.connect(k, sb, 0)
    g.connect(sb, g.add_node("dac", [0], (0, 80)), 0)
    c = Device().compile(g, dry=True)
    names = {u: TYPES[n["type"]]["name"] for u, n in flatten(g)[0].nodes.items()}
    inner = {names[u] for u in c.ctrl if u in names}
    ok("subpatch geforceerd naar block: phasor erin block-rate, de slide met eigen sample-rate niet",
       "phasor" in inner and "slide" not in inner, str(inner))
    # een expressiebox geeft zijn rate ook door
    g = Graph()
    k = g.add_node("knob", [0, 1], (0, 0))
    ex = g.add_node("expr", ["phasor(mul(, 4))"], (0, 40)); g.nodes[ex]["sub"] = expr_graph("phasor(mul(, 4))"); g.nodes[ex]["rate"] = "block"
    g.connect(k, ex, 0); g.connect(ex, g.add_node("dac", [0], (0, 80)), 0)
    c = Device().compile(g, dry=True)
    fl = flatten(g)[0]
    ok("expressiebox geforceerd naar block: alles erin block-rate",
       {TYPES[fl.nodes[u]["type"]]["name"] for u in c.ctrl if u in fl.nodes} >= {"phasor", "*"}, str(c.ctrl))


def test_block_diff(n_graphs=40, bad=()):
    """Blokuitvoering moet sample voor sample hetzelfde geven als alles per sample (de compiler zonder tmp-ops = een groot
    eiland, zoals voor stap 2). Willekeurige patches met lussen, z, toestand en een buffer die beschreven en gelezen wordt;
    geen noise (die hangt van de plek in het programma af). bad: waarden die af en toe op de ingangen staan."""
    from compiler import n_inputs_of
    rng = random.Random(1234)
    ops = ["+", "-", "*", "min", "max", "abs", "neg", "slide", "z", "z", "counter", "sah", "wrap", "clip", "phasor", "latch", "read", "write"]
    no_blk = {n["id"] for n in proto.SPEC["nodes"] if n["name"] in ("tmp.get", "tmp.put", "z.blk")}
    same = mixed = 0
    for gi in range(n_graphs):
        g = Graph()
        src = [g.add_node("adc", [k]) for k in range(3)]
        g.add_node("buffer", ["b", 37])
        boxes = []
        for _ in range(rng.randint(4, 14)):
            name = rng.choice(ops)
            args = ["b", rng.choice(["wrap", "fold", "clip"])] if name in ("read", "write") else []
            if name in ("counter",):
                args = [0, rng.randint(2, 9)]
            if name == "slide":
                args = [rng.randint(1, 5), rng.randint(1, 5)]
            boxes.append(g.add_node(name, args))
        allb = src + boxes
        for u in boxes:
            for slot in range(n_inputs_of(g.nodes[u], TYPES[g.nodes[u]["type"]])):
                if rng.random() < 0.8:
                    k = boxes.index(u)
                    pool = src + boxes[:k] if rng.random() < 0.75 else allb      # soms terug: lussen
                    g.connect(rng.choice(pool), u, slot)
        for ch in range(3):
            g.connect(rng.choice(boxes), g.add_node("dac", [ch]), 0)
        outs, progs = [], []
        adc_vals = [[rng.choice(bad) if bad and rng.random() < 0.15 else rng.uniform(-1, 1) for _ in range(5 + ch)] for ch in range(3)]
        try:
            for blocks in (True, False):
                h = Harness7()
                dev, _ = connect(h)
                if not blocks:
                    dev.supported -= no_blk
                c = dev.compile(g)
                h.send_all(dev.frames(c))
                for ch in range(3):
                    h.adc(ch, adc_vals[ch])
                o = []
                for n in (150, 50, 1, 3, 47):             # over de grens van een stuk (48) en van een blok
                    r = h.run(n)
                    o.append([list(r[ch]) for ch in range(3)])
                errs = h.errors()
                h.close()
                outs.append((o, errs))
                progs.append(c)
        except GraphError:
            continue
        o1, o2 = outs[0][0], outs[1][0]
        eq = all(x == y or (x != x and y != y) for a, b in zip(o1, o2) for ca, cb in zip(a, b) for x, y in zip(ca, cb))
        c1 = progs[0]
        nblk = sum(1 for off in c1.offsets if off >= c1.ctrl_len and not (c1.program[off + 3] & 0x80))
        mixed += nblk > 0
        same += eq
        if not eq or outs[0][1] or outs[1][1]:
            ok(f"blok == per sample, patch {gi}", False, str((outs[0][1], outs[1][1], [n["type"] for n in g.nodes.values()], g.links, c1.program.hex())))
    ok(f"blok == per sample{' met ' + str(bad) if bad else ''}: {same} willekeurige patches gelijk ({mixed} met blokken)", same > 0 and mixed > n_graphs // 3, str((same, mixed)))


def test_recover(defs=()):
    """NaN en oneindig worden niet onthouden: phasor, lfo en slide houden hun vorige waarde, z begint op 0; per blok en per sample gelijk."""
    no_blk = {n["id"] for n in proto.SPEC["nodes"] if n["name"] in ("tmp.get", "tmp.put", "z.blk")}
    good_freq, bads = 100.0, (math.nan, math.inf, -math.inf)

    def play(build, x, bad, blocks, n_bad=10):
        """10 blokken x, een blok met `bad` op sample 20.., 20 blokken x. -> alle samples van uitgang 0"""
        g = Graph(); build(g, g.add_node("adc", [0]), g.add_node("adc", [1]))
        h = Harness7(defs=defs); dev, _ = connect(h)
        if not blocks:
            dev.supported -= no_blk
        h.send_all(dev.frames(dev.compile(g)))
        h.adc(0, [x]); h.adc(1, [0.0])
        y = [v for _ in range(10) for v in h.run(48)[0]]
        h.adc(0, [x] * 20 + [bad] * n_bad + [x] * (28 - n_bad)); y += h.run(48)[0]
        h.adc(0, [x]); y += [v for _ in range(20) for v in h.run(48)[0]]
        h.adc(1, [1.0]); h.run(48); h.adc(1, [0.0]); r = h.run(48)[0]                  # adc 1: reset
        err = h.errors(); h.close()
        return y, r, err

    def one(name, *slots):
        def build(g, a, b):
            op = g.add_node(name, [200, 200] if name == "slide" else [])
            g.connect(a, op, 0)
            if slots:
                g.connect(b, op, slots[0])
            g.connect(op, g.add_node("dac", [0]), 0)
        return build

    def loop(g, a, b):                                       # y = x + 0.5 * z(y)
        p, z, m = g.add_node("+"), g.add_node("z"), g.add_node("*", [0.5])
        g.connect(a, p, 0); g.connect(p, z, 0); g.connect(z, m, 0); g.connect(m, p, 1); g.connect(p, g.add_node("dac", [0]), 0)

    def near(a, b, tol, wrap=False):
        return len(a) == len(b) and all(min(abs(x - y), 1 - abs(x - y) if wrap else 9) < tol for x, y in zip(a, b))

    for name, build, x in (("phasor", one("phasor", 2), good_freq), ("lfo", one("lfo"), good_freq), ("slide", one("slide"), 0.5), ("z", one("z"), 0.5), ("lus met z", loop, 0.5)):
        still, still_r, _ = play(build, x, 0.0, True)        # freq 0 = stilstaan
        for bad in bads:
            (y, r, e1), (y2, r2, e2) = play(build, x, bad, True), play(build, x, bad, False)
            ok(f"{name}, {bad}: patch zonder fout", not e1 and not e2, str((e1, e2)))
            ok(f"{name}, {bad}: blok == per sample", all(p == q or (p != p and q != q) for p, q in zip(y + r, y2 + r2)))
            if name in ("phasor", "lfo"):
                ok(f"{name}, {bad}: staat stil en gaat daarna verder", near(y, still, 1e-5, name == "phasor"), str((y[498:512], still[498:512])))
            elif name == "slide":
                ok(f"slide, {bad}: houdt zijn waarde", near(y[500:510], [y[499]] * 10, 1e-9) and all(0 <= b - a < 0.01 for a, b in zip(y, y[1:])) and abs(y[-1] - 0.5) < 0.01, str(y[498:512]))
            elif name == "z":
                ok(f"z, {bad}: 0 in plaats van de foute waarde", y[500:512] == [0.5] + [0.0] * 10 + [0.5], str(y[498:513]))
            else:
                ok(f"lus met z, {bad}: herstelt", abs(y[-1] - 1.0) < 1e-5, str(y[-3:]))
            if name == "phasor":
                ok(f"phasor, {bad}: reset werkt daarna", near(r, still_r, 1e-5, True) and abs(r[0] - good_freq / SR) < 1e-5, str((r[:3], still_r[:3])))


def test_block_diff_bad():
    """Als test_block_diff, met NaN, oneindig en heel grote getallen op de ingangen."""
    test_block_diff(40, (math.nan, math.inf, -math.inf, 3e38, -3e38))


def test_update():
    """Firmware-update (core/Update.h): ontvangen in stukken, controleren, en zo schrijven dat een afgebroken update nooit op een heel programma lijkt."""
    import struct
    import zlib
    h = Harness7()
    app, sec, evt = 0x8000, 256, proto.EVT["UPDATE"]

    def ask(kind, data=b"", loops=1):
        """Een bericht, en het laatste antwoord (zonder soort) of None"""
        h.events.clear()
        h.send(proto.encode_frame(proto.CMD["UPDATE"], bytes([kind]) + data))
        h.cmd(f"UPLOOP 0 {loops}")
        got = [p for c, p in h.events if c == evt and p[0] == kind]
        return got[-1][1:] if got else None

    def flash(at, n):
        return b"".join(ask(4, struct.pack("<IB", o, min(128, at + n - o)))[4:] for o in range(at, at + n, 128))

    def image(size, version=8, board=b"proefbord", seed=1):
        b = bytearray(random.Random(seed).randbytes(size))
        b[512:544] = b"DIREK-FWID1\0" + struct.pack("<I", version) + board.ljust(16, b"\0")
        return bytes(b)

    def fill(img, crc=None):
        ask(1, struct.pack("<II", len(img), zlib.crc32(img) if crc is None else crc))
        for o in range(0, len(img), 192):
            at = struct.unpack("<I", ask(2, struct.pack("<I", o) + img[o:o + 192]))[0]
        return at

    h.events.clear()
    h.send(proto.encode_frame(proto.CMD["UPDATE"], b"\0"))
    ok("update: zonder setUpdater geweigerd", h.errors() == [("BAD_CMD", proto.CMD["UPDATE"])], str(h.errors()))
    h.cmd("UPBEGIN")
    ok("update: versie, ruimte en bord", ask(0) == struct.pack("<III", 7, 8192, 131072) + b"proefbord", str(ask(0)))
    ok("update: te groot", ask(1, struct.pack("<II", 8193, 0)) == b"\1" and ask(3) == b"\4")
    img = image(5000)
    ask(1, struct.pack("<II", len(img), zlib.crc32(img)))
    ask(2, struct.pack("<I", 0) + img[:192])
    ok("update: een gat wordt niet bewaard, hij zegt waar hij is", ask(2, struct.pack("<I", 384) + img[384:576]) == struct.pack("<I", 192))
    ok("update: en een stuk dubbel ook niet", ask(2, struct.pack("<I", 0) + img[:192]) == struct.pack("<I", 192))
    ok("update: te vroeg", ask(3) == b"\4")
    ok("update: alles ontvangen", fill(img, 1) == len(img))
    ok("update: verkeerde CRC", ask(3) == b"\2")
    fill(image(5000, board=b"proefbord2"))
    ok("update: ander bord", ask(3) == b"\3")
    fill(img[:512] + bytes(32) + img[544:])
    ok("update: geen kop", ask(3) == b"\3")
    ok("update: tot hier niets in de flash veranderd", flash(app, 5120) == b"\xff" * 5120)

    old = image(5000, 7, seed=2)
    old = old[:1024] + img[1024:1536] + old[1536:]                      # twee sectoren zijn al goed
    for i, b in enumerate(old):
        h.p.stdin.write(f"FSPOKE {app + i} {b}\n")
    h.cmd("FSSTAT")
    keep = flash(0, app)
    # de stroom valt weg na elk aantal stappen: het oude programma, het nieuwe, of een lege eerste sector
    fill(img)
    h.events.clear(); h.misc.clear()
    ask(3, loops=0)
    seen = []
    for _ in range(80):
        h.cmd("UPLOOP 0")
        first = bytes(int(m.split()[1]) for m in [*(h.cmd(f"FSPEEK {app + k}") and h.misc.pop() for k in range(16))])
        seen.append(first)
    blank = seen.count(b"\xff" * 16)
    ok("update: eerste sector gaat leeg en komt als laatste terug", blank > 38 and seen == [b"\xff" * 16] * blank + [img[:16]] * (80 - blank) and blank < 80, str((blank, seen[-1])))
    prog = [struct.unpack("<II", p[1:]) for c, p in h.events if c == evt and p[0] == 5]
    ok("update: voortgang", prog[-1] == (19, 20) and [a for a, _ in prog] == list(range(1, 20)), str(prog))
    ok("update: klaar gemeld", any(c == evt and p == b"\6\0" for c, p in h.events))
    ok("update: nog niet herstart", "RESTART" not in h.misc)
    h.cmd("UPLOOP 299"); early = "RESTART" in h.misc
    h.cmd("UPLOOP 300")
    ok("update: daarna herstart, een keer", not early and h.misc.count("RESTART") == 1, str(h.misc))
    h.misc.clear(); h.cmd("FSSTAT")
    ok("update: sectoren die al goed waren blijven staan", h.misc[-1] == "FSSTAT 18 18", str(h.misc))
    ok("update: het nieuwe programma staat er", flash(app, 5000) == img)
    ok("update: de rest van de flash bleef zoals hij was", flash(0, app) == keep and flash(app + 5120, 1024) == b"\xff" * 1024)

    new = image(8192, 9, seed=3)
    h.cmd("FSGOOD 3")
    fill(new); ask(3, loops=0)
    h.events.clear(); h.misc.clear(); h.cmd("UPLOOP 0 300"); h.cmd("UPLOOP 1000 3")
    ok("update: de flash doet het niet: fout, geen herstart", any(c == evt and p == b"\6\5" for c, p in h.events) and "RESTART" not in h.misc, str(h.events[-2:]))
    ok("update: en de eerste sector is leeg", flash(app, 256) == b"\xff" * 256)
    h.cmd("FSGOOD 100000")
    ok("update: nog eens zonder opnieuw te sturen", ask(3, loops=1) in (b"\0", None))
    h.cmd("UPLOOP 0 300"); h.cmd("UPLOOP 1000 2"); h.cmd("UPLOOP 1300 1")
    ok("update: nu wel, ook precies vol", flash(app, 8192) == new and "RESTART" in h.misc, str(h.misc))
    h.close()


def main():
    for t in (test_protocol, test_audio_modes, test_usb_audio, test_audio, test_midi, test_midi_note, test_midi_out_inputs, test_midi_clock, test_midi_nrpn, test_learn, test_curve, test_gpio, test_board, test_patching, test_big_program, test_save_dump, test_dump_loss, test_cells_report, test_nodes, test_sysnodes, test_counter_sah, test_buffers, test_gate_selector, test_buffer_adopt, test_lookup_bank, test_recall_consts, test_sysex, test_activity, test_subpatch, test_midi_in, test_patch_in_meta, test_gui_widgets, test_num, test_grids, test_grid_index, test_idle, test_press_inputs, test_states, test_velocity_learn, test_momentary, test_widget_learn, test_control_rate, test_block_rate, test_rate_force, test_profiler, test_overload, test_host, test_span, test_flashstore, test_update, test_block_core, test_block_diff, test_block_diff_bad, test_recover, test_broken_transfer):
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
