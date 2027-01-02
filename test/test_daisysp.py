"""Tests voor de DaisySP-nodes: de echte C++-kern met DaisySP (-DDIREK_DAISYSP) gestuurd met de echte Python-compiler.
Draaien:  python3 test/test_daisysp.py   (DaisySP: $DAISYSP_DIR of de submodule in third_party/)
"""
import math
import random
import struct
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sim7 import Harness7, build_harness, daisysp_dir, f32, ROOT, SR   # noqa: E402
import protocol as proto                                             # noqa: E402
from compiler import Graph, GraphError, Device, LOOKUP, TYPES        # noqa: E402
from test_daisy import connect, get_dump                             # noqa: E402

PASS = FAIL = 0
DSP = [n for n in proto.SPEC["nodes"] if n.get("dsp") and not n.get("internal")]


def ok(name, cond, info=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"FAIL: {name} {info}")


def load(h, g):
    h.send(proto.msg_reset())
    dev, _ = connect(h)
    c = dev.compile(g)
    h.events.clear()
    h.send_all(dev.frames(c))
    return dev, c


def finite(xs):
    return all(math.isfinite(x) for x in xs)


# ---- zonder DaisySP ------------------------------------------------------------------------------------------
def test_without_daisysp():
    h = Harness7(dsp=False)
    dev, pong = connect(h)
    ok("zonder DIREK_DAISYSP: PONG meldt geen DaisySP-nodes", not set(pong["supported"]) & {n["id"] for n in DSP})
    g = Graph(); g.add_node("osc")
    try:
        dev.compile(g)
        ok("zonder DIREK_DAISYSP: editor weigert osc", False)
    except GraphError as e:
        ok("zonder DIREK_DAISYSP: editor weigert osc", "does not know 'dsy.osc'" in str(e), str(e))
    # een programma met een DaisySP-instructie (zoals een oude of verkeerde editor het zou sturen) wordt geweigerd
    dev.supported = None
    c = dev.compile(g)
    h.events.clear()
    h.send_all(dev.frames(c))
    ok("zonder DIREK_DAISYSP: firmware weigert het programma (BAD_OP)", any(e[0] == "BAD_OP" for e in h.errors()), str(h.errors()))
    h.close()


# ---- elke node draait ----------------------------------------------------------------------------------------------
EXCITE = {"in": "sig", "a": "sig", "b": "sig", "trig": "pulse", "gate": "gate", "rec": "none", "clear": "none", "sync": "none"}
FAST = {"dsy.metro": [50], "dsy.smoothrand": [50], "dsy.delay": [100], "dsy.pitchshift": [7, 256]}   # zodat er binnen 0,064 s iets gebeurt


def test_every_node(h):
    dev, pong = connect(h)
    ok("PONG: alle DaisySP-nodes ondersteund", {n["id"] for n in DSP} <= set(pong["supported"]))
    sig = [f32(0.5 * math.sin(2 * math.pi * 220 * i / SR) + (0.3 if i == 0 else 0.0)) for i in range(64)]
    pulse = [1.0] + [0.0] * 63
    gate = [1.0] * 32 + [0.0] * 32
    silent = {"dsy.looper", "dsy.granular"}                     # zonder gevulde buffer: stil
    for spec in DSP:
        g = Graph()
        if spec["strs"]:
            g.add_node("buffer", ["b", 4800])
            op = g.add_node(spec["name"], ["b"])
        else:
            op = g.add_node(spec["name"], FAST.get(spec["name"], []))
        for k, inp in enumerate(spec["inputs"]):
            kind = EXCITE.get(inp["name"])
            if kind in ("sig", "pulse", "gate"):
                a = g.add_node("adc", [k])
                g.connect(a, op, k)
        nout = max(1, len(spec["outs"]))
        for o in range(nout):
            g.connect(op, g.add_node("dac", [o]), 0, o)
        try:
            dev, c = load(h, g)
        except GraphError as e:
            ok(f"{spec['name']}: compileert", False, str(e))
            continue
        ok(f"{spec['name']}: geen fout van de MCU", not h.errors(), str(h.errors()))
        for k, inp in enumerate(spec["inputs"]):
            kind = EXCITE.get(inp["name"])
            if kind:
                h.adc(k, {"sig": sig, "pulse": pulse, "gate": gate}.get(kind, [0.0]))
        outs = [[] for _ in range(nout)]
        for _ in range(48):                              # 0,064 s
            r = h.run(64)
            for o in range(nout):
                outs[o] += r[o]
        for k in range(10):
            h.adc(k, [0.0])
        ok(f"{spec['name']}: alle uitgangen eindig en begrensd", all(finite(x) and max(abs(v) for v in x) < 100 for x in outs),
           str([max(abs(v) for v in x) for x in outs]))
        if spec["name"] not in silent:
            ok(f"{spec['name']}: maakt geluid", max(abs(v) for v in outs[0]) > 1e-4, str(max(abs(v) for v in outs[0])))


# ---- referenties ---------------------------------------------------------------------------------------------------
def test_reference(h):
    g = Graph()
    o = g.add_node("osc", [440])
    g.connect(o, g.add_node("dac", [0]), 0)
    load(h, g)
    y = h.run(64)[0] + h.run(64)[0]
    ref = [math.sin(2 * math.pi * 440 * i / SR) for i in range(128)]
    ok("osc 440 = sinus van 440 Hz vanaf fase 0", all(abs(a - b) < 1e-3 for a, b in zip(y, ref)), str(y[:4]))

    g = Graph()
    a = g.add_node("adc", [0])
    dl = g.add_node("delay", [10])
    g.connect(a, dl, 0)
    g.connect(dl, g.add_node("dac", [0]), 0)
    load(h, g)
    h.adc(0, [1.0]); y = h.run(1)[0]
    h.adc(0, [0.0]); y += h.run(30)[0]
    ok("delay 10: een impuls komt precies 10 samples later", y[10] == 1.0 and sum(abs(v) for v in y) == 1.0, str(y[:14]))
    g = Graph()
    a = g.add_node("adc", [0])
    dl = g.add_node("delay", [5, 0.5])
    g.connect(a, dl, 0)
    g.connect(dl, g.add_node("dac", [0]), 0)
    load(h, g)
    h.adc(0, [1.0]); y = h.run(1)[0]
    h.adc(0, [0.0]); y += h.run(30)[0]
    ok("delay 5 0.5: echo's van 1, 0.5, 0.25 om de 5 samples", (y[5], y[10], y[15]) == (1.0, 0.5, 0.25), str(y[:16]))

    # adsr: gate aan -> stijgt; sustain-niveau; gate uit -> daalt naar 0
    g = Graph()
    a = g.add_node("adc", [0])
    env = g.add_node("adsr", [0.001, 0.001, 0.5, 0.001])
    g.connect(a, env, 0)
    g.connect(env, g.add_node("dac", [0]), 0)
    load(h, g)
    h.adc(0, [1.0]); y = []
    for _ in range(30): y += h.run(64)[0]
    ok("adsr: met gate op het sustainniveau 0.5", abs(y[-1] - 0.5) < 0.01, str(y[-1]))
    h.adc(0, [0.0]); y = []
    for _ in range(30): y += h.run(64)[0]
    ok("adsr: zonder gate terug naar 0", abs(y[-1]) < 0.01, str(y[-1]))

    # svf: vijf uitgangen; laagdoorlaat laat dc door, hoogdoorlaat niet
    g = Graph()
    a = g.add_node("adc", [0])
    f = g.add_node("svf", [500, 0.1])
    g.connect(a, f, 0)
    for o in range(5):
        g.connect(f, g.add_node("dac", [o]), 0, o)
    dev, c = load(h, g)
    ok("svf: vijf aaneengesloten uitgangscellen", c.chan[f] == list(range(c.chan[f][0], c.chan[f][0] + 5)), str(c.chan[f]))
    h.adc(0, [0.5])
    for _ in range(40): r = h.run(64)
    ok("svf: dc 0.5 -> laag ~0.5, hoog ~0", abs(r[0][-1] - 0.5) < 0.02 and abs(r[1][-1]) < 0.02, str((r[0][-1], r[1][-1])))
    h.adc(0, [0.0])

    # metro: 1000 Hz bij 48 kHz = een tik per 48 samples
    g = Graph()
    m = g.add_node("metro", [1000])
    g.connect(m, g.add_node("dac", [0]), 0)
    load(h, g)
    y = h.run(64)[0] + h.run(64)[0] + h.run(64)[0]
    ticks = [i for i, v in enumerate(y) if v == 1.0]
    ok("metro 1000: om de 48 samples een tik", len(ticks) >= 3 and all(b - a == 48 for a, b in zip(ticks, ticks[1:])) and set(y) <= {0.0, 1.0}, str(ticks))


# ---- patchen houdt de toestand vast; nieuwe instanties beginnen opnieuw ------------------------------------------
def test_state_and_slots(h):
    g = Graph()
    o = g.add_node("osc", [440])
    d = g.add_node("dac", [0])
    g.connect(o, d, 0)
    dev, c = load(h, g)
    y = h.run(64)[0]
    # een andere box erbij (en een argument van de osc veranderen) mag de osc niet herstarten
    k = g.add_node("const", [1.0])
    g.connect(k, g.add_node("dac", [5]), 0)
    g.nodes[o]["args"] = [440, 0.5]
    c2 = dev.compile(g)
    h.send_all(dev.frames(c2))
    ok("patchen: geen fout", not h.errors(), str(h.errors()))
    y2 = h.run(64)[0]
    ref = [0.5 * math.sin(2 * math.pi * 440 * i / SR) for i in range(64, 128)]
    ok("patchen: de osc loopt door (fase behouden), nieuwe amplitude geldt meteen", all(abs(a - b) < 1e-3 for a, b in zip(y2, ref)), str(y2[:3]))
    # box weg en een nieuwe osc: die krijgt een ander adres (het oude is in gebruik tot de wissel) en begint bij fase 0
    old_at = dev._s.dsp[o][1]
    del g.nodes[o]
    g.links = [l for l in g.links if o not in l[:2]]
    o2 = g.add_node("osc", [440])
    g.connect(o2, d, 0)
    c3 = dev.compile(g)
    h.send_all(dev.frames(c3))
    y3 = h.run(4)[0]
    ok("nieuwe osc begint opnieuw (fase 0)", abs(y3[0]) < 1e-6 and abs(y3[1] - math.sin(2 * math.pi * 440 / SR)) < 1e-4, str(y3))
    ok("nieuwe osc: ander adres dan de verwijderde", dev._s.dsp[o2][1] != old_at, str(dev._s.dsp))
    ok("adressen: na de cellen, even (8-byte uitgelijnd), osc in het snelle deel",
       dev.cells <= old_at < dev.pool_fast // 4 and old_at % 2 == 0 and dev._s.dsp[o2][1] % 2 == 0, str((old_at, dev._s.dsp)))
    # nog een compilatie: het adres van de verwijderde osc is weer vrij
    o3 = g.add_node("osc", [220])
    dev.compile(g)
    ok("vrijgekomen geheugen is een compilatie later weer bruikbaar", dev._s.dsp[o3][1] == old_at, str((old_at, dev._s.dsp)))

    # veel objecten van een type: alleen het geheugen begrenst
    g = Graph()
    for _ in range(40):
        g.add_node("osc")
    dev, c = load(h, g)
    ok("40 osc's (geen vast aantal per type meer)", not h.errors() and len(dev._s.dsp) == 40, str(h.errors()))


def test_pool():
    """Een kleine pool: de editor deelt hem in en weigert wat niet past (het draaiende programma blijft); geheugen komt terug na verwijderen."""
    big = 3 * 384024 + 1024                              # drie delays (DelayLine<float, 96000> + wrapper) en wat ruimte
    fast = 4 * proto.SPEC["limits"]["cells"] + 1024      # de cellen en 1 kB voor kleine objecten
    h = Harness7(dsp=True, defs=(f"DIREK_POOL_FAST_BYTES={fast}u", f"DIREK_POOL_BIG_BYTES={big}u"))
    g = Graph()
    a = g.add_node("adc", [0])
    dl = []
    for k in range(3):
        d = g.add_node("delay", [3 + k]); g.connect(a, d, 0)
        g.connect(d, g.add_node("dac", [k]), 0)
        dl.append(d)
    dev, c = load(h, g)
    ok("pool: PONG meldt de pool", (dev.pool_fast, dev.pool_big) == (fast, big), str((dev.pool_fast, dev.pool_big)))
    ok("pool: drie delays passen", not h.errors(), str(h.errors()))
    d4 = g.add_node("delay", [9]); g.connect(a, d4, 0)
    try:
        dev.compile(g); err = None
    except GraphError as e:
        err = e
    ok("pool: de vierde delay past niet: de editor meldt het bij die box", err is not None and err.uid == d4 and "does not fit" in str(err), repr(err))
    h.adc(0, [1.0]); y = h.run(1)[0]; h.adc(0, [0.0]); y += h.run(8)[0]
    ok("pool: het oude programma draait door (delay 3)", y[3] == 1.0, str(y))
    # twee delays houden; de eerste steeds vervangen: dat kost tijdelijk ruimte voor oud en nieuw, en mag niet lekken
    g.remove_node(d4); g.remove_node(dl[2])
    c3 = dev.compile(g); h.events.clear(); h.send_all(dev.frames(c3))   # eerst weghalen: dat geheugen is pas na deze wissel vrij
    d1 = dl[0]
    fails = 0
    for k in range(30):
        g.remove_node(d1)
        d1 = g.add_node("delay", [3]); g.connect(a, d1, 0)
        g.connect(d1, g.add_node("dac", [0]), 0)
        try:
            c4 = dev.compile(g)
        except GraphError:
            fails += 1
            continue
        h.events.clear(); h.send_all(dev.frames(c4)); h.run(1)
        fails += bool(h.errors())
    ok("pool: 30 keer een delay vervangen zonder 'past niet' (geheugen komt terug)", fails == 0, str(fails))
    h.adc(0, [1.0]); y = h.run(1)[0]; h.adc(0, [0.0]); y += h.run(8)[0]
    ok("pool: de vervangen delay werkt", y[3] == 1.0, str(y))
    # kleine objecten: het snelle deel (1 kB na de cellen) loopt vol, dan gaan ze naar het grote
    g = Graph()
    for _ in range(20):
        g.add_node("svf")
    dev, c = load(h, g)
    at = sorted(v[1] for v in dev._s.dsp.values())
    ok("pool: kleine objecten gaan naar het grote deel als het snelle vol is",
       not h.errors() and at[0] < fast // 4 <= at[-1], str((h.errors(), at)))
    used, cap = dev.mem_usage()
    ok("pool: de editor weet hoeveel er bezet is", cap == fast + big and used >= 4 * dev.cells + 20 * dev.dsp_size[LOOKUP["svf"]["id"]], str((used, cap)))
    h.close()


def test_validation(h):
    """De MCU deelt niets meer uit, maar controleert de indeling van de editor: binnen de pool, uitgelijnd, niets overlapt."""
    dev, _ = connect(h)
    osc, adsr = LOOKUP["osc"], LOOKUP["adsr"]
    f = dev.pool_fast // 4
    w = dev.dsp_words(osc["id"])

    def ins(spec, dst, at):
        return bytes([spec["id"]]) + dst.to_bytes(2, "little") + bytes([0x7F]) + bytes([200, 0] * len(spec["inputs"])) + at.to_bytes(3, "big")

    def commit(p, reset=True):
        if reset:
            h.send(proto.msg_reset())
        h.events.clear()
        h.send(proto.msg_prog_write(0, p))
        h.send(proto.msg_prog_commit(len(p), 0))
        return [e[0] for e in h.errors()]
    lo = (dev.cells + 1) & ~1
    for name, p, want in (("object in de cellen", ins(osc, 0, 100), "BAD_ADDR"),
                          ("oneven adres", ins(osc, 0, lo + 1), "BAD_ADDR"),
                          ("buiten de pool", ins(osc, 0, (dev.pool_fast + dev.pool_big) // 4), "BAD_ADDR"),
                          ("over de grens snel/groot", ins(osc, 0, f - 2), "BAD_ADDR"),
                          ("twee objecten overlappen", ins(osc, 0, lo) + ins(osc, 1, lo + w - 2), "BAD_ADDR"),
                          ("osc en adsr op een adres", ins(osc, 0, lo) + ins(adsr, 1, lo), "BAD_ADDR"),
                          ("twee objecten naast elkaar", ins(osc, 0, lo) + ins(osc, 1, lo + w), None),
                          ("in het grote deel", ins(osc, 0, f), None)):
        errs = commit(p)
        ok(f"MCU: {name}", (want in errs) if want else not errs, str(errs))
    # een nieuw object over een object dat nog draait: geweigerd (de MCU zou het starten terwijl het oude nog loopt)
    commit(ins(osc, 0, lo))
    errs = commit(ins(adsr, 0, lo), reset=False)
    ok("MCU: nieuw object over een draaiend object -> BAD_ADDR", "BAD_ADDR" in errs, str(errs))
    ok("MCU: het draaiende programma blijft", h.plen == len(ins(osc, 0, lo)), str(h.plen))
    errs = commit(ins(osc, 0, lo) + ins(adsr, 1, lo + w), reset=False)
    ok("MCU: hetzelfde object houden en ernaast een nieuw: goed", not errs, str(errs))


# ---- buffers: looper en granular ---------------------------------------------------------------------------------
def test_buffers(h):
    g = Graph()
    g.add_node("buffer", ["lp", 4800])
    a = g.add_node("adc", [0])
    r = g.add_node("adc", [1])
    lp = g.add_node("looper", ["lp"])
    g.connect(a, lp, 0); g.connect(r, lp, 1)
    g.connect(lp, g.add_node("dac", [0]), 0)
    dev, c = load(h, g)
    ok("looper: geen fout", not h.errors(), str(h.errors()))
    sig = [f32(0.5 * math.sin(2 * math.pi * 1000 * i / SR)) for i in range(48)]
    h.adc(0, sig)
    h.adc(1, [1.0, 0.0]); h.run(2); h.adc(1, [0.0])            # opname aan
    for _ in range(20): h.run(48)
    h.adc(1, [1.0, 0.0]); h.run(2); h.adc(1, [0.0])            # opname uit: de lus speelt
    h.adc(0, [0.0])
    y = []
    for _ in range(20): y += h.run(48)[0]
    ok("looper: speelt de opgenomen lus af (zonder ingang)", max(abs(v) for v in y) > 0.2, str(max(abs(v) for v in y)))
    ok("looper: gebonden aan de buffer, die in het grote deel van de pool staat",
       dev._s.dsp[lp][2] == dev._s.bufs["lp"] and dev._s.bufs["lp"][0] >= dev.pool_fast // 4, str((dev._s.dsp[lp], dev._s.bufs)))

    # granular op een buffer die met write gevuld wordt
    g = Graph()
    g.add_node("buffer", ["smp", 4800])
    cnt = g.add_node("counter", [0, 4800])
    # per sample tellen: inc uit een audio-rate box (phasor 0 + 1); met alleen constanten is een counter block-rate
    one = g.add_node("+", [1]); g.connect(g.add_node("phasor", [0]), one, 0); g.connect(one, cnt, 0)
    o = g.add_node("osc", [300])
    w = g.add_node("write", ["smp"])
    g.connect(cnt, w, 0); g.connect(o, w, 1)
    gr = g.add_node("granular", ["smp", 1, 0, 50])
    g.connect(gr, g.add_node("dac", [0]), 0)
    dev, c = load(h, g)
    y = []
    for _ in range(150): y += h.run(64)[0]
    ok("granular: speelt de buffer", not h.errors() and max(abs(v) for v in y[-2000:]) > 0.1, str((h.errors(), max(abs(v) for v in y))))
    g2 = Graph()
    g2.add_node("granular", ["nope"])
    try:
        dev.compile(g2)
        ok("granular zonder buffer wordt geweigerd", False)
    except GraphError as e:
        ok("granular zonder buffer wordt geweigerd", "does not exist" in str(e), str(e))


# ---- bewaren, herstarten en terughalen uit de MCU ---------------------------------------------------------------
def test_save_adopt(h):
    g = Graph()
    g.add_node("buffer", ["lp", 1000], (16, 16))
    o = g.add_node("osc", [220, 0.5, 2], (16, 64))
    f = g.add_node("svf", [800, 0.3], (16, 112))
    lp = g.add_node("looper", ["lp", 0, 1], (160, 64))
    g.connect(o, f, 0)
    g.connect(f, lp, 0)
    d0, d1 = g.add_node("dac", [0], (16, 160)), g.add_node("dac", [1], (100, 160))
    g.connect(f, d0, 0)
    g.connect(f, d1, 0, 2)                                     # band-uitgang
    dev, c = load(h, g)
    y = h.run(64)
    ok("opslaan-test: band-uitgang klinkt", max(abs(v) for v in y[1]) > 0, str(y[1][:4]))
    d = get_dump(h)
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    by = {}
    for n in g2.nodes.values():
        by.setdefault(TYPES[n["type"]]["name"], []).append(n["args"])
    ok("adopt: osc/svf/looper komen terug met argumenten", by.get("dsy.osc") == [[220.0, 0.5, 2.0]] and by.get("dsy.svf") == [[800.0, f32(0.3)]] and by.get("dsy.looper") == [["b0", None, 1.0]], str(by))
    ok("adopt: slots en buffer overgenomen", sorted(map(repr, dev2._s.dsp.values())) == sorted(map(repr, dev._s.dsp.values())), str((dev2._s.dsp, dev._s.dsp)))
    c2 = dev2.compile(g2)
    ok("adopt + hercompileren: hetzelfde programma", c2.program == c.program, (c.program.hex(), c2.program.hex()))
    ok("adopt + hercompileren: geen programmawissel nodig", not any(proto.cobs_decode(f[:-1])[0] in (proto.CMD["PROG_WRITE"], proto.CMD["PROG_COMMIT"]) for f in dev2.frames(c2)))

    h.events.clear()
    h.send(proto.msg_save())
    h.poll(5000)
    h.cmd("REBOOT")
    ok("REBOOT met DaisySP-nodes: beeld geladen", h.booted is True)
    y = []
    for _ in range(4): y += h.run(64)[1]
    ok("REBOOT: de DaisySP-instanties zijn gestart en klinken", finite(y) and max(abs(v) for v in y) > 0.01, str(max(abs(v) for v in y)))


def _echo(g, time, fb_mul=0.5):
    """adc 0 -> + -> delay(time) -> * fb_mul -> terug naar +; de delay naar dac 0. De lus loopt via in van de delay."""
    a = g.add_node("adc", [0])
    p = g.add_node("+")
    dl = g.add_node("delay", [time])
    m = g.add_node("*", [fb_mul])
    g.connect(a, p, 0)
    g.connect(dl, m, 0)
    g.connect(m, p, 1)
    g.connect(p, dl, 0)                                  # de laatst getrokken draad: vroeger werd deze vertraagd (D + 1)
    g.connect(dl, g.add_node("dac", [0]), 0)
    return dl


def _instrs(prog):
    pc, out = 0, []
    while pc < len(prog):
        sp = TYPES[prog[pc]]
        il = 4 + (2 if sp["state"] else 0) + 2 * len(sp["inputs"]) + (1 if sp["imm"] else 0) + sp["immlen"]
        out.append((pc, sp["name"], prog[pc + 3]))
        pc += il
    return out


def test_if_box(h):
    """DaisySP in een if-box: uit = de uitgang houdt zijn laatste waarde en het object staat stil. De vergelijking: dezelfde patch
    zonder if, die in die tijd gewoon niet draait."""
    from sim7 import Harness7

    def patch(cond):
        g = Graph()
        a = g.add_node("adc", [0])
        s, x = g, a
        if cond:
            t = g.add_node("toggle"); g.nodes[t]["val"] = 1.0
            f = g.add_node("if"); s = g.nodes[f]["sub"]
            x = s.add_node("inlet", [1.0])
            g.connect(t, f, 0); g.connect(a, f, 1)
        osc, d1, fl = s.add_node("dsy.osc", [330.0]), s.add_node("dsy.delay", [20.0]), s.add_node("dsy.svf", [900.0])
        s.connect(x, d1, 0); s.connect(osc, fl, 0)
        dl = _echo(s, 30)                                # een lus door een delay: delay.rd en delay.wr
        s.remove_node(next(u for u, n in s.nodes.items() if TYPES[n["type"]]["name"] == "audio.out"))
        for ch, u in ((0, osc), (1, d1), (2, fl), (3, dl)):
            if cond:
                o = s.add_node("outlet", [float(ch)]); s.connect(u, o, 0)
                g.connect(f, g.add_node("dac", [ch]), 0, ch)
            else:
                g.connect(u, g.add_node("dac", [ch]), 0)
        return g, (t if cond else None)
    h2 = Harness7(dsp=True)
    g, t = patch(True)
    dev, c = load(h, g)
    load(h2, patch(False)[0])
    last, good, held = None, True, True
    for k, on in enumerate((1, 1, 0, 0, 1, 0, 1, 1)):
        g.nodes[t]["val"] = float(on)
        h.send_all(dev.frames(dev.compile(g)))
        x = [((37 * i + 11 * k) % 64 - 32) / 32.0 for i in range(70)]
        h.adc(0, x)
        y = h.run(70)[:4]
        if on:
            h2.adc(0, x)
            z = h2.run(70)[:4]
            good = good and [list(q) for q in y] == [list(q) for q in z]
            last = [q[-1] for q in z]
        else:
            held = held and all(list(q) == [v] * 70 for q, v in zip(y, last))
    ok("if-box met osc, delay, svf en een echo-lus: aan = gelijk aan zonder if, na uit gaat alles verder waar het was", good)
    ok("if-box met DaisySP: uit = de laatste waarde", held)
    ok("if-box met DaisySP: geen fouten", not h.errors() and not h2.errors(), str((h.errors(), h2.errors())))
    h2.close()


def test_delay_loop(h):
    """Optie C: een delay in een lus breekt die lus zelf (precies D samples, geen extra sample) en rekent per blok, in stukken
    van hooguit D samples."""
    from compiler import TMP_GET, TMP_PUT, ZS
    import dataclasses
    for D in (10, 100, 48, 1):
        g = Graph()
        _echo(g, D)
        dev, c = load(h, g)
        ins = _instrs(c.program)
        names = [n for _p, n, _o in ins]
        ok(f"delay {D} in een lus: geen vertraagde draad", not c.delays, str(c.delays))
        ok(f"delay {D} in een lus: delay.rd en delay.wr", "dsy.delay.rd" in names and "delay.wr" in names and "dsy.delay" not in names, str(names))
        ok(f"delay {D} in een lus: per blok (geen eiland)", all(not (o & 0x80) for _p, n, o in ins), str(ins))
        h.adc(0, [1.0]); y = h.run(1)[0]
        h.adc(0, [0.0])
        for _ in range(5): y += h.run(48)[0]
        y = y[:100]                                      # (verder worden de echo's subnormaal)
        want = [0.0] * len(y)
        for k in range(1, len(y) // D + 1):
            if k * D < len(want):
                want[k * D] = 0.5 ** (k - 1)
        ok(f"delay {D} in een lus: echo's om de {D} samples (precies D)", all(abs(v - w) <= 1e-6 * abs(w) for v, w in zip(y, want)),   # de harness geeft 9 cijfers door
           str([(i, v, w) for i, (v, w) in enumerate(zip(y, want)) if abs(v - w) > 1e-6 * abs(w)][:6]))
        ok(f"delay {D}: geen fout van de MCU", not h.errors(), str(h.errors()))
    # adopt: dezelfde graph terug, hetzelfde programma
    g = Graph()
    _echo(g, 30)
    dev, c = load(h, g)
    h.run(64)
    d = get_dump(h)
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    names = sorted(TYPES[n["type"]]["name"] for n in g2.nodes.values())
    ok("adopt delay-lus: delay komt terug (geen delay.rd/wr)", "dsy.delay" in names and not any(n in ("dsy.delay.rd", "delay.wr") for n in names), str(names))
    ok("adopt delay-lus: geen vaste vertraging op de draad naar de delay", not g2.fixed_delays, str(g2.fixed_delays))
    c2 = dev2.compile(g2)
    ok("adopt delay-lus + hercompileren: hetzelfde programma", c2.program == c.program, (c.program.hex(), c2.program.hex()))
    # validatie: delay.wr op een adres zonder delay.rd
    pcw = next(p for p, n, _o in _instrs(c.program) if n == "delay.wr")
    il = 4 + 2 * 3
    bad = bytearray(c.program); bad[pcw + il] ^= 0x01
    h.events.clear()
    h.send_all(dev.frames(dataclasses.replace(c, program=bytes(bad))))
    ok("validatie: delay.wr zonder delay.rd op zijn adres wordt geweigerd", any(e[0] == "BAD_ADDR" for e in h.errors()), str(h.errors()))
    # blok == per sample (alles een eiland), ook met een korte delay, time per sample en twee lussen in elkaar
    no_blk = {TMP_GET["id"], TMP_PUT["id"], ZS["id"]}
    for name, build in (("time 7, slide en clip in de lus", lambda g: _loop_a(g, 7)),
                        ("time 60", lambda g: _loop_a(g, 60)),
                        ("time per sample (adc)", _loop_time_sig),
                        ("twee delays, lussen in elkaar", _loop_two)):
        outs = []
        for blocks in (True, False):
            g = Graph(); build(g)
            h.send(proto.msg_reset())
            dev, _ = connect(h)
            if not blocks:
                dev.supported -= no_blk
            c = dev.compile(g)
            h.events.clear()
            h.send_all(dev.frames(c))
            sig = [f32(math.sin(0.37 * i) * (0.9 if i % 13 else -0.4)) for i in range(400)]
            o, at = [], 0
            for n in (150, 50, 1, 3, 47, 96):
                h.adc(0, sig[at:at + n]); h.adc(1, [f32(0.5 + 0.3 * math.sin(0.05 * (at + i))) for i in range(n)])
                r = h.run(n)
                o += list(r[0]) + list(r[1])
                at += n
            outs.append((o, h.errors()))
        ok(f"delay-lus blok == per sample: {name}", outs[0][0] == outs[1][0] and not outs[0][1] and not outs[1][1],
           str((outs[0][1], outs[1][1], next((i for i, (x, y) in enumerate(zip(outs[0][0], outs[1][0])) if x != y), None))))


def test_delay_random(h, n_graphs=40):
    """Willekeurige patches met delays (tijd 1..60, soms per sample) in en buiten lussen, met z en toestand: blokuitvoering
    (delay.rd/delay.wr per blok, stukken van hooguit de kortste delay) == alles per sample."""
    import random
    from compiler import TMP_GET, TMP_PUT, ZS, n_inputs_of
    rng = random.Random(77)
    ops = ["+", "-", "*", "min", "max", "slide", "z", "clip", "phasor", "delay", "delay", "delay"]
    no_blk = {TMP_GET["id"], TMP_PUT["id"], ZS["id"]}
    bad = 0
    for gi in range(n_graphs):
        g = Graph()
        src = [g.add_node("adc", [k]) for k in range(2)]
        boxes = []
        for _ in range(rng.randint(4, 12)):
            name = rng.choice(ops)
            args = {"delay": [rng.choice([1, 2, 5, 13, 47, 48, 60]), rng.choice([0, 0.3])], "slide": [2, 3], "clip": [-1, 1]}.get(name, [])
            boxes.append(g.add_node(name, args))
        allb = src + boxes
        for u in boxes:
            for slot in range(n_inputs_of(g.nodes[u], TYPES[g.nodes[u]["type"]])):
                if TYPES[g.nodes[u]["type"]]["name"] == "dsy.delay" and slot == 1 and rng.random() < 0.7:
                    continue                             # time meestal vast (blokdeel); soms per sample
                if rng.random() < 0.8:
                    k = boxes.index(u)
                    pool = src + boxes[:k] if rng.random() < 0.6 else allb
                    g.connect(rng.choice(pool), u, slot)
        for ch in range(2):
            g.connect(rng.choice(boxes), g.add_node("dac", [ch]), 0)
        outs = []
        try:
            for blocks in (True, False):
                h.send(proto.msg_reset())
                dev, _ = connect(h)
                if not blocks:
                    dev.supported -= no_blk
                c = dev.compile(g)
                h.events.clear()
                h.send_all(dev.frames(c))
                o, at = [], 0
                for n in (150, 50, 1, 3, 47, 96):
                    h.adc(0, [f32(0.8 * math.sin(0.21 * (at + i))) for i in range(n)])
                    h.adc(1, [f32(0.5 + 0.4 * math.sin(0.013 * (at + i))) for i in range(n)])
                    r = h.run(n)
                    o += list(r[0]) + list(r[1])
                    at += n
                outs.append((o, h.errors()))
        except GraphError:
            continue
        eq = all(x == y or (x != x and y != y) for x, y in zip(outs[0][0], outs[1][0]))
        if not eq or outs[0][1] or outs[1][1]:
            bad += 1
            ok(f"delay willekeurig: blok == per sample, patch {gi}", False, str((outs[0][1], outs[1][1], [TYPES[n["type"]]["name"] for n in g.nodes.values()], g.links)))
    ok(f"delay willekeurig: {n_graphs} patches blok == per sample", bad == 0)


def _loop_a(g, t):
    a = g.add_node("adc", [0])
    p = g.add_node("+")
    dl = g.add_node("delay", [t, 0.3])                  # met eigen feedback
    sl = g.add_node("slide", [3, 5])
    cl = g.add_node("clip", [-0.8, 0.8])
    m = g.add_node("*", [0.6])
    g.connect(a, p, 0); g.connect(dl, sl, 0); g.connect(sl, cl, 0); g.connect(cl, m, 0); g.connect(m, p, 1); g.connect(p, dl, 0)
    g.connect(dl, g.add_node("dac", [0]), 0)
    g.connect(cl, g.add_node("dac", [1]), 0)


def _loop_time_sig(g):
    a, t = g.add_node("adc", [0]), g.add_node("adc", [1])
    ts = g.add_node("*", [20])                           # time 4..16 samples, per sample
    p = g.add_node("+")
    dl = g.add_node("delay", [5])
    m = g.add_node("*", [0.7])
    g.connect(t, ts, 0); g.connect(ts, dl, 1)
    g.connect(a, p, 0); g.connect(dl, m, 0); g.connect(m, p, 1); g.connect(p, dl, 0)
    g.connect(dl, g.add_node("dac", [0]), 0)
    g.connect(p, g.add_node("dac", [1]), 0)


def _loop_two(g):
    a = g.add_node("adc", [0])
    p1, p2 = g.add_node("+"), g.add_node("+")
    d1, d2 = g.add_node("delay", [9]), g.add_node("delay", [50])
    m1, m2 = g.add_node("*", [0.4]), g.add_node("*", [0.5])
    z = g.add_node("z")
    g.connect(a, p1, 0); g.connect(p1, d1, 0); g.connect(d1, m1, 0); g.connect(m1, p1, 1)   # binnenste lus via d1
    g.connect(d1, p2, 0); g.connect(p2, d2, 0); g.connect(d2, m2, 0); g.connect(m2, z, 0); g.connect(z, p2, 1)   # via d2 en een z
    g.connect(d2, d1, 2)                                 # d2 stuurt de feedback van d1: buitenste lus via feedback
    g.connect(d1, g.add_node("dac", [0]), 0)
    g.connect(d2, g.add_node("dac", [1]), 0)


def _bw_loop(g, fb=0.5):
    """adc 0 -> + -> * fb -> (blokdraad) -> terug naar +; + naar dac 0. De lus loopt via een draad met blokvertraging."""
    a = g.add_node("adc", [0])
    p = g.add_node("+")
    m = g.add_node("*", [fb])
    g.connect(a, p, 0)
    g.connect(p, m, 0)
    g.connect(m, p, 1)
    msg = g.toggle_block_delay((m, p, 1))
    g.connect(p, g.add_node("dac", [0]), 0)
    return (m, p, 1), msg


def test_block_wire_ctrl(h):
    """Een blokdraad naar een box in het blokdeel (hier crashte de compiler): de bron van een blok eerder, zonder ring."""
    from compiler import PATCH_OFF, pack_patch, unpack_patch
    from test_daisy import full_meta_flat, send_meta
    N = 16

    def build(src, rate, delayed, reader="+", extra=None):
        """src -> reader (rate) -> dac 0, en de bron zelf op dac 1; met een teller of de adc als bron."""
        g = Graph()
        if src == "adc":
            a = g.add_node("adc", [0])
        else:                                            # telt elke tick een op
            a = g.add_node("counter", [0, 1000]);
            one = g.add_node("const", [1]); g.connect(one, a, 0)
            g.nodes[a]["rate"] = "block"
        r = g.add_node(reader, []); g.nodes[r]["rate"] = rate
        g.connect(a, r, 0)
        if delayed:
            g.toggle_block_delay((a, r, 0))
        if extra:
            extra(g, a, r)
        g.connect(r, g.add_node("dac", [0]), 0); g.connect(a, g.add_node("dac", [1]), 0)
        return g, a, r

    def play(g, blocks=6):
        dev, c = load(h, g)
        out = [[], []]
        for k in range(blocks):
            h.adc(0, [f32(100 * k + i) for i in range(N)])
            y = h.run(N)
            out[0].append(list(y[0])); out[1].append(list(y[1]))
        ok("blokdraad naar blokdeel: geen fout van de MCU", not h.errors(), str(h.errors()))
        return dev, c, out

    def names(c):
        return [x for _p, x, _o in _instrs(c.program)]
    # bron in het blokdeel, en bron per sample: de lezer heeft het hele blok de laatste waarde van het blok ervoor
    for src in ("counter", "adc"):
        g, a, r = build(src, "block", True)
        dev, c, (y, s) = play(g)
        ok(f"blokdraad {src} -> block: een blok eerder", s[1] != s[2] and all(y[k] == [s[k - 1][-1]] * N for k in range(1, 6)), str((y, s)))
        ok(f"blokdraad {src} -> block: geen ring", "zb.rd" not in names(c) and not dev._s.bw, str(names(c)))
        meta = bytearray(full_meta_flat(c, dev))         # (de rate en de blokdraad staan alleen in de bewaarde patch)
        pk = pack_patch(g, c, dev._s.bufs)
        meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
        send_meta(h, bytes(meta))
        d = get_dump(h)
        dev2, _ = connect(h)
        prog = bytes(d["prog"][:d["plen"]])
        dev2.adopt(d["plen"], d["watch"], prog, d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
        g2 = dev2.recall(unpack_patch(bytes(d["meta"])), prog, d["cells"])
        ok(f"blokdraad {src} -> block: teruggelezen met markering", g2.block_delays == {(a, r, 0)} and dev2.compile(g2).program == c.program)
        g.nodes[r]["rate"] = "sample"                   # de lezer weer per sample: dan wel een ring
        c = dev.compile(g)
        ok(f"blokdraad {src} -> sample: weer een ring", "zb.rd" in names(c) and len(dev._s.bw) == 1, str(names(c)))
    _, _, (y, s) = play(build("counter", "block", False)[0])
    ok("zonder blokvertraging: zelfde tick", all(y[k] == [s[k][-1]] * N for k in range(6)), str((y, s)))

    # de bron komt ook zonder vertraging binnen: dan kan de lezer niet voor de bron; met een z ertussen wel
    def both(g, a, r):
        g.connect(a, r, 1)
    try:
        Device().compile(build("counter", "block", True, "-", both)[0])
        err = None
    except GraphError as e:
        err = e
    ok("blokdraad naast een gewone draad: duidelijke melding", err is not None and "[z]" in str(err) and err.uid is not None, str(err))

    def viaz(g, a, r):
        z = g.add_node("z"); g.connect(a, z, 0); g.connect(z, r, 1)
    _, _, (y, s) = play(build("counter", "block", False, "-", viaz)[0])
    ok("de [z] uit de melding: een tick verschil", all(y[k] == [s[k][-1] - s[k - 1][-1]] * N for k in range(1, 6)), str((y, s)))
    # een draad naar zichzelf, en een box die altijd block-rate is
    g = Graph(); t = g.add_node("toggle"); g.nodes[t]["rate"] = "block"; g.connect(t, t, 0); g.toggle_block_delay((t, t, 0))
    load(h, g)
    g = Graph(); a = g.add_node("s2hz"); b = g.add_node("midi.bend"); g.connect(a, b, 0); g.toggle_block_delay((a, b, 0))
    load(h, g)
    ok("blokdraad naar zichzelf en naar midi.bend: geen fout van de MCU", not h.errors(), str(h.errors()))


def test_z_ctrl(h):
    """Een z in het blokdeel is voor elke lezer (block-rate of per sample) precies een tick: ook in een keten, in een lus en in een if."""
    from compiler import flatten
    N = 16

    def box(g, name, *args):
        u = g.add_node(name, list(args)); g.nodes[u]["rate"] = "block"
        return u

    def ticks(g, n=7):
        """Per tick de waarde van elke box (uit de cellen)."""
        dev, c = load(h, g)
        rows = []
        for k in range(n):
            h.adc(0, [f32(100 * k + i) for i in range(N)])
            h.run(N)
            cells = get_dump(h)["cells"]
            rows.append({u: cells[cl[0]] for u, cl in c.chan.items() if cl})
        return rows, c

    def check(label, g, rows, c):
        """z = zijn bron van de tick ervoor; een + in het blokdeel = zijn bronnen van deze tick (een z leest hij dus vertraagd)."""
        flat = flatten(g)[0]
        bad = []
        for u, n in flat.nodes.items():
            name = TYPES[n["type"]]["name"]
            src = {l[2]: l[0] for l in flat.links if l[1] == u}
            if u not in c.ctrl or n.get("cond") is not None:
                continue
            for k in range(1, len(rows)):
                if name == "z" and 0 in src and rows[k][u] != rows[k - 1][src[0]]:
                    bad.append((name, u, k, rows[k][u], rows[k - 1][src[0]]))
                if name == "+" and len(src) == 2 and rows[k][u] != f32(rows[k][src[0]] + rows[k][src[1]]):
                    bad.append((name, u, k, rows[k][u]))
        ok(f"z in het blokdeel, {label}", not bad and not h.errors(), str((bad[:4], h.errors())))

    def start(g):
        one = g.add_node("const", [1]); s = box(g, "counter", 0, 1000); g.connect(one, s, 0)
        return one, s
    g = Graph(); _, s = start(g); z1, z2, r = box(g, "z"), box(g, "z"), box(g, "+")
    for a, b, k in ((s, z1, 0), (z1, z2, 0), (z2, r, 0), (s, r, 1)): g.connect(a, b, k)
    d = g.add_node("dac", [0]); g.connect(z1, d, 0)
    rows, c = ticks(g); check("keten", g, rows, c)
    ok("z in het blokdeel, keten: getallen", [x[r] for x in rows] == [1, 2, 4, 6, 8, 10, 12], str([x[r] for x in rows]))
    for nz in (1, 2, 3):                                 # x = x[nz ticks terug] + 1, met een lezer per sample aan elke z
        g = Graph(); one, _ = start(g); a = box(g, "+"); g.connect(one, a, 1)
        last = a
        for k in range(nz):
            z = box(g, "z"); g.connect(last, z, 0); g.connect(z, g.add_node("dac", [k]), 0); last = z
        g.connect(last, a, 0)
        rows, c = ticks(g); check(f"lus met {nz} z", g, rows, c)
        ok(f"z in het blokdeel, lus met {nz} z: getallen", [x[a] for x in rows] == [k // nz + 1 for k in range(7)], str([x[a] for x in rows]))
    # een if die van zijn eigen inhoud afhangt via een z: aan zolang de teller erin de vorige tick onder de 3 was
    for inside in (True, False):
        g = Graph(); one = g.add_node("const", [1]); f = g.add_node("if", []); sub = g.nodes[f]["sub"]
        i0 = next(u for u, n in sub.nodes.items() if TYPES[n["type"]]["name"] == "inlet")
        cnt = box(sub, "counter", 0, 1000); sub.connect(sub.add_node("const", [1]), cnt, 0)
        o = next((u for u, n in sub.nodes.items() if TYPES[n["type"]]["name"] == "outlet"), None)
        o = sub.add_node("outlet", [0.0]) if o is None else o
        h_ = sub if inside else g
        z = box(h_, "z"); lt = box(g, "<", 3)
        if inside:
            sub.connect(cnt, z, 0); sub.connect(z, o, 0); g.connect(f, lt, 0)
        else:
            sub.connect(cnt, o, 0); g.connect(f, z, 0); g.connect(z, lt, 0)
        g.connect(lt, f, 0)
        try:
            rows, c = ticks(g, 9)
        except GraphError as e:
            ok(f"if met zijn voorwaarde via een z (binnen: {inside})", False, str(e)); continue
        flat = flatten(g)[0]
        cu = next(u for u, n in flat.nodes.items() if TYPES[n["type"]]["name"] == "counter")
        ok(f"if met zijn voorwaarde via een z (binnen: {inside}): de tick na de grens uit", [x[cu] for x in rows] == [1, 2, 3, 3, 3, 3, 3, 3, 3] and not h.errors(),
           str(([x[cu] for x in rows], h.errors())))
    # willekeurig: tellers, + en z door elkaar, lussen alleen door een z
    rng = __import__("random").Random(5)
    for t in range(25):
        g = Graph(); one, s = start(g); us = [one, s, g.add_node("adc", [0])]
        for _ in range(rng.randint(4, 14)):
            us.append(box(g, rng.choice(["+", "z", "z"])))
        for u in us[3:]:
            z = TYPES[g.nodes[u]["type"]]["name"] == "z"
            if z:
                src = rng.choice([x for x in us if x != 0 and (x < u or TYPES[g.nodes[x]["type"]]["name"] == "+")])   # terug alleen vanuit een +
                if TYPES[g.nodes[src]["type"]]["name"] in ("audio.in", "const"): src = s
                g.connect(src, u, 0)
            else:
                pool = [x for x in us[1:2] + us[3:] if x < u or TYPES[g.nodes[x]["type"]]["name"] == "z"]
                g.connect(rng.choice(pool), u, 0); g.connect(rng.choice(pool), u, 1)
            if rng.random() < .3:
                g.connect(u, g.add_node("dac", [rng.randrange(4)]), 0)
        rows, c = ticks(g, 5); check(f"willekeurig {t}", g, rows, c)


def test_bad_input(h):
    """Een leeg argument in een bus-box, en een uitlezing met een adres buiten de uitgangscellen: een melding, geen crash."""
    def error(f):
        try:
            f()
        except GraphError as e:
            return str(e)
        return "geen melding"
    for name, args in (("bus.==", [1.0, None]), ("bus.adc", [None]), ("bus.join", [None]), ("bus.split", [1.0, None])):
        g = Graph(); u = g.add_node("const", [1]); g.nodes[u]["type"], g.nodes[u]["args"] = LOOKUP[name]["id"], args
        ok(f"{name} met een leeg argument", "fill in every argument" in error(lambda: Device().compile(g)), error(lambda: Device().compile(g)))
    g = Graph(); a = g.add_node("adc", [0]); g.connect(a, g.add_node("dac", [0]), 0)
    dev, c = load(h, g)
    d = get_dump(h)
    for off in (1, 2):                                   # de laatste cellen, en ver daarbuiten
        prog = bytearray(d["prog"][:d["plen"]])
        prog[off:off + 1] = b"\xff"; prog[2] = max(prog[2], 0x7f)
        dev2, _ = connect(h)
        got = error(lambda: dev2.adopt(d["plen"], d["watch"], bytes(prog), d["cells"], bytes(d["meta"]), d.get("ctrl", 0)))
        ok("uitlezing met een cel buiten de uitgangen: melding", "outside the memory" in got, got)


def test_block_wire(h):
    """Optie B: een draad met blokvertraging levert de bron een blok (de grootte van process(), hooguit 48) later; een lus erdoor
    rekent per blok, de ring zit in de pool en de draad telt als een box."""
    from compiler import TMP_GET, TMP_PUT, ZS, ZB_WR, ZB_WORDS
    import dataclasses
    # rechte draad adc -> dac met blokvertraging: precies een blok later, ook bij kleinere process()-groottes
    for n in (48, 16, 5, 1):
        g = Graph()
        a = g.add_node("adc", [0]); d = g.add_node("dac", [0]); g.connect(a, d, 0)
        g.toggle_block_delay((a, d, 0))
        dev, c = load(h, g)
        names = [x for _p, x, _o in _instrs(c.program)]
        ok(f"blokdraad bs{n}: zb.rd en zb.wr", "zb.rd" in names and "zb.wr" in names, str(names))
        sig = [f32(1.0 + i) for i in range(4 * n)]
        y = []
        for k in range(4):
            h.adc(0, sig[k * n:(k + 1) * n]); y += list(h.run(n)[0])
        ok(f"blokdraad bs{n}: de bron precies {n} samples later", y == [0.0] * n + sig[:3 * n], str(y[:2 * n + 2]))
        ok(f"blokdraad bs{n}: geen fout van de MCU", not h.errors(), str(h.errors()))
    # process() langer dan 48: D = 48
    g = Graph()
    a = g.add_node("adc", [0]); d = g.add_node("dac", [0]); g.connect(a, d, 0)
    g.toggle_block_delay((a, d, 0))
    load(h, g)
    sig = [f32(1.0 + i) for i in range(128)]
    h.adc(0, sig[:64]); y = list(h.run(100)[0]); h.adc(0, sig[64:]); y += list(h.run(100)[0])
    x = [sig[i % 64] for i in range(100)] + [sig[64 + i % 64] for i in range(100)]   # de harness herhaalt de adc na 64 samples
    ok("blokdraad bs100: hooguit 48 samples later", y == [0.0] * 48 + x[:152], str(y[:60]))
    # een lus via een blokdraad: per blok, geen eiland, geen vertraagde draad; echo's om de 48 samples
    g = Graph()
    l, msg = _bw_loop(g)
    ok("blokdraad: toggle meldt aan", msg.startswith("block delay on"), msg)
    dev, c = load(h, g)
    ins = _instrs(c.program)
    ok("blokdraad-lus: geen vertraagde draad", not c.delays, str(c.delays))
    ok("blokdraad-lus: per blok (geen eiland)", all(not (o & 0x80) for _p, x, o in ins if x not in ("zb.rd", "zb.wr")), str(ins))
    h.adc(0, [1.0] + [0.0] * 47); y = list(h.run(48)[0])
    h.adc(0, [0.0] * 48)
    for _ in range(3): y += list(h.run(48)[0])
    want = [0.0] * len(y)
    for k in range(4):
        want[48 * k] = 0.5 ** k
    ok("blokdraad-lus: echo's om de 48 samples", y == want, str([(i, v) for i, v in enumerate(y) if v]))
    # adopt: dezelfde draad terug (met markering), hetzelfde programma
    d = get_dump(h)
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    names = sorted(TYPES[nd["type"]]["name"] for nd in g2.nodes.values())
    ok("adopt blokdraad: geen zb-boxes", not any(x.startswith("zb.") for x in names), str(names))
    ok("adopt blokdraad: een draad met blokvertraging", len(g2.block_delays) == 1 and not g2.fixed_delays, str((g2.block_delays, g2.fixed_delays)))
    c2 = dev2.compile(g2)
    ok("adopt blokdraad + hercompileren: hetzelfde programma", c2.program == c.program, (c.program.hex(), c2.program.hex()))
    # recall: de complete patch uit de meta, met de blokdraad
    from compiler import pack_patch, unpack_patch, PATCH_OFF
    from test_daisy import full_meta_flat, send_meta
    meta = bytearray(full_meta_flat(c, dev))
    pk = pack_patch(g, c, dev._s.bufs)
    meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
    send_meta(h, bytes(meta))
    d = get_dump(h)
    dev3, _ = connect(h)
    dev3.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    g3 = dev3.recall(unpack_patch(bytes(d["meta"])), bytes(d["prog"][:d["plen"]]), d["cells"])
    ok("recall blokdraad: de draad houdt zijn markering", g3.block_delays == {l}, str(g3.block_delays))
    ok("recall blokdraad: hetzelfde programma", dev3.compile(g3).program == c.program)
    # validatie: zb.wr op een adres zonder zb.rd
    pcw = next(p for p, x, _o in ins if x == "zb.wr")
    bad = bytearray(c.program); bad[pcw + 4 + 2 * len(ZB_WR["inputs"]) + 2] ^= 0x01
    h.events.clear()
    h.send_all(dev.frames(dataclasses.replace(c, program=bytes(bad))))
    ok("validatie: zb.wr zonder zb.rd op zijn adres wordt geweigerd", any(e[0] == "BAD_ADDR" for e in h.errors()), str(h.errors()))
    # blok == per sample (zonder tmp-ops), ook met slide, z en een gewone lus erbij
    no_blk = {TMP_GET["id"], TMP_PUT["id"], ZS["id"]}

    def mixed(g):
        l, _ = _bw_loop(g, 0.7)
        sl = g.add_node("slide", [5, 9]); z = g.add_node("z"); cl = g.add_node("clip", [-1, 1])
        g.connect(l[1], sl, 0); g.connect(sl, z, 0); g.connect(z, cl, 0)
        a1 = g.add_node("adc", [1]); g.connect(a1, sl, 1)
        g.connect(cl, g.add_node("dac", [1]), 0)
        g.toggle_block_delay((sl, z, 0))
    outs = []
    for blocks in (True, False):
        g = Graph(); mixed(g)
        h.send(proto.msg_reset())
        dev, _ = connect(h)
        if not blocks:
            dev.supported -= no_blk
        c = dev.compile(g)
        h.events.clear()
        h.send_all(dev.frames(c))
        sig = [f32(math.sin(0.37 * i) * (0.9 if i % 13 else -0.4)) for i in range(400)]
        o, at = [], 0
        for n in (150, 50, 1, 3, 47, 96):
            h.adc(0, sig[at:at + n]); h.adc(1, [f32(0.5 + 0.3 * math.sin(0.05 * (at + i))) for i in range(n)])
            r = h.run(n)
            o += list(r[0]) + list(r[1])
            at += n
        outs.append((o, h.errors()))
    ok("blokdraad blok == per sample", outs[0][0] == outs[1][0] and not outs[0][1] and not outs[1][1],
       str((outs[0][1], outs[1][1], next((i for i, (x, y) in enumerate(zip(outs[0][0], outs[1][0])) if x != y), None))))
    # draad uit: de ring komt vrij (een compilatie later), weer aan: een nieuwe, gewiste ring
    g = Graph()
    a = g.add_node("adc", [0]); d = g.add_node("dac", [0]); g.connect(a, d, 0)
    g.toggle_block_delay((a, d, 0))
    dev, c = load(h, g)
    ok("blokdraad uit: melding", g.toggle_block_delay((a, d, 0)) == "block delay off")
    h.send_all(dev.frames(dev.compile(g)))
    ok("blokdraad uit: geen ring meer", not dev._s.bw and not any(n == ZB_WORDS for _a, n in dev.regions()), str(dev.regions()))
    h.send_all(dev.frames(dev.compile(g)))
    h.adc(0, [5.0] * 48); h.run(48)
    g.toggle_block_delay((a, d, 0))
    h.send_all(dev.frames(dev.compile(g)))
    h.adc(0, [7.0] * 48); y = list(h.run(48)[0])
    ok("blokdraad weer aan: nieuwe ring is gewist", y == [0.0] * 48, str(y[:4]))
    ok("blokdraad weer aan: geen fout", not h.errors(), str(h.errors()))
    # serialiseren, ongeldige draden, telt als box
    g = Graph(); l, _ = _bw_loop(g)
    g3 = Graph.from_dict(g.to_dict())
    ok("blokdraad: bewaard in de patch", g3.block_delays == {l}, str(g3.block_delays))
    ok("blokdraad: zonder blokdraden geen sleutel", "block_delays" not in Graph().to_dict())
    g.disconnect(*l)
    ok("blokdraad: weg met de draad", l not in g.block_delays, str(g.block_delays))
    g = Graph()
    s_ = g.add_node("svf"); d = g.add_node("dac", [0]); g.connect(s_, d, 0)
    ok("blokdraad: niet uit een box met meer uitgangen", g.toggle_block_delay((s_, d, 0)).startswith("block delay only works"))
    ok("blokdraad: geweigerd = geen markering", not g.block_delays)
    dev, _ = connect(h)
    g = Graph()
    us = [g.add_node("adc", [0]) for _ in range(dev.out_cells - 1)]   # plus de dac
    d = g.add_node("dac", [0]); g.connect(us[0], d, 0)
    try:
        dev.compile(g); err = ""
    except GraphError as e:
        err = str(e)
    ok("precies genoeg nodes (geen telfout; het programma mag te groot zijn)", "too many nodes" not in err, err)
    g.toggle_block_delay((us[0], d, 0))
    try:
        dev.compile(g); err = ""
    except GraphError as e:
        err = str(e)
    ok("een blokdraad telt als een box", "too many nodes" in err, err)


def test_recall(h):
    """Complete patch in de meta (subpatch met een osc, looper op een benoemde buffer): terughalen geeft hetzelfde programma en dezelfde slots."""
    from compiler import pack_patch, unpack_patch, PATCH_OFF
    from test_daisy import full_meta_flat, send_meta
    g = Graph()
    g.add_node("buffer", ["loop", 2000], (10, 10))
    p_ = g.add_node("patcher", ["voice"], (10, 60)); sg = g.nodes[p_]["sub"]
    o_ = sg.add_node("osc", [330], (0, 0)); out_ = sg.add_node("outlet", pos=(0, 60))
    sg.connect(o_, out_, 0)
    lp = g.add_node("looper", ["loop"], (10, 120)); g.connect(p_, lp, 0)
    g.connect(lp, g.add_node("dac", [0], (10, 200)), 0)
    dev, c = load(h, g)
    meta = bytearray(full_meta_flat(c, dev))
    pk = pack_patch(g, c, dev._s.bufs)
    meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
    send_meta(h, bytes(meta))
    d = get_dump(h)
    rec = unpack_patch(bytes(d["meta"]))
    dev2, _ = connect(h)
    dev2.adopt(d["plen"], d["watch"], bytes(d["prog"][:d["plen"]]), d["cells"], bytes(d["meta"]), d.get("ctrl", 0))
    g2 = dev2.recall(rec, bytes(d["prog"][:d["plen"]]), d["cells"])
    c2 = dev2.compile(g2)
    ok("recall: zelfde programma met osc in een subpatch en looper op 'loop'", c2.program == c.program, (c.program.hex(), c2.program.hex()))
    ok("recall: niets opnieuw te sturen", not any(proto.cobs_decode(f[:-1])[0] in (proto.CMD["PROG_WRITE"], proto.CMD["PROG_COMMIT"]) for f in dev2.frames(c2)))
    o2 = g2.add_node("osc", [100], (200, 10))
    c3 = dev2.compile(g2)
    slots = [v[1] for v in dev2._s.dsp.values() if v[0] == LOOKUP["osc"]["id"]]
    ok("recall: een nieuwe osc krijgt een eigen adres", len(slots) == 2 and len(set(slots)) == 2, str(dev2._s.dsp))
    h.send_all(dev2.frames(c3))
    ok("recall: nieuwe osc geaccepteerd door de MCU", not h.errors(), str(h.errors()))


def test_long_chain(h):
    """Een keten van bijna alle boxen die passen: de compiler mag niet op Pythons recursielimiet stuiten en de kern neemt hem aan."""
    g = Graph()
    p = g.add_node("adc", [0])
    for _ in range(1015):
        q = g.add_node("+", [0.001]); g.connect(p, q, 0); p = q
    g.connect(p, g.add_node("dac", [0]), 0)
    dev, _ = connect(h)
    c = dev.compile(g)
    h.send_all(dev.frames(c))
    ok("lange keten: 1015 boxen passen en worden aangenomen", len(c.program) > 8000 and not h.errors(), str(len(c.program)))


def test_memory_budget():
    """Past alles op een Daisy Seed? Gemeten met arm-none-eabi-g++ als die er is (anders overgeslagen)."""
    import shutil
    import subprocess
    import tempfile
    if not shutil.which("arm-none-eabi-g++"):
        print("(geheugentest overgeslagen: geen arm-none-eabi-g++)")
        return
    root = Path(__file__).resolve().parent.parent
    o = Path(tempfile.mkdtemp()) / "dsp.o"
    subprocess.run(["arm-none-eabi-g++", "-std=gnu++14", "-O2", "-mcpu=cortex-m7", "-mthumb", "-mfpu=fpv5-d16", "-mfloat-abi=hard", "-fno-exceptions", "-fno-rtti",
                    "-DDIREK_DAISYSP", "-DDIREK_POOL_SDRAM", "-DDIREK_DTCM", "-I", str(root / "core"), "-isystem", str(daisysp_dir() / "Source"), "-c", str(root / "core" / "Engine.cpp"), "-o", str(o)], check=True)
    sec = {}
    for line in subprocess.run(["arm-none-eabi-size", "-A", str(o)], capture_output=True, text=True).stdout.splitlines():
        p = line.split()
        if len(p) >= 2 and p[1].isdigit():
            sec[p[0]] = int(p[1])
    # sizeof(direk::Engine) (het object maak je zelf aan, dus het staat niet in .bss van Engine.o)
    src = o.parent / "sz.cpp"
    src.write_text('#include "Engine.h"\nextern "C" const unsigned ng_sz = sizeof(direk::Engine);\n')
    asm = subprocess.run(["arm-none-eabi-g++", "-std=gnu++14", "-O2", "-mcpu=cortex-m7", "-mthumb", "-I", str(root / "core"), "-S", str(src), "-o", "-"],
                         capture_output=True, text=True, check=True).stdout
    sz = int(asm.split("ng_sz:")[1].split()[1])
    print(f"(Cortex-M7, met DIREK_POOL_SDRAM: {sec.get('.bss', 0)} B pool + {sz} B Engine intern RAM, {sec.get('.sdram_bss', 0)} B SDRAM)")
    ok("Seed: snel deel van de pool + Engine < 128 kB intern RAM", sec.get(".bss", 0) + sz < 128 * 1024, str((sec, sz)))
    ok("Seed: voorbereid programma en profilertellers <= 97 kB DTCM (de rest is voor de stack en je eigen data)", 0 < sec.get(".dtcmram_bss", 0) <= 97 * 1024, str(sec))
    ok("Seed: het grote deel vult de SDRAM tot op 4 MB na", 64 * 2**20 - 4 * 2**20 - 64 <= sec.get(".sdram_bss", 0) <= 64 * 2**20 - 4 * 2**20, str(sec))


def test_lower_rate():
    """Minder samples per blok (process() met span): dezelfde toonhoogte, tijden en niveaus, zonder Init()."""
    def meet(box, args, lengtes, sig=None, slag=False, n_in=0, uit=0):
        """-> (nuldoorgangen omhoog, rms, omhullende per 10 blokken) over de blokken; ingang n_in: osc `sig` Hz of een slag/gate"""
        h = Harness7(dsp=True); g = Graph()
        op = g.add_node(box, args)
        if sig:
            g.connect(g.add_node("osc", [sig, 0.5]), op, n_in)
        if slag:
            g.connect(g.add_node("adc", [0]), op, n_in)
        g.connect(op, g.add_node("dac", [0]), uit, 0)
        load(h, g)
        err = h.errors(); h.cmd("SPAN 48")
        zc, env, e, m, prev = 0, [], 0.0, 0, 0.0
        for i, n in enumerate(lengtes):
            if slag and i in (1, 81):
                h.adc(0, [1.0 if i == 1 else 0.0])
            for v in h.run(n)[0]:
                zc += prev < 0 <= v; prev = v; e += v * v / n
            if i % 10 == 9:
                env.append(math.sqrt(e / 10)); e = 0.0
        h.close()
        return zc, env, err
    vast = [48] * 160
    laag = {"40": [40] * 160, "24": [24] * 160, "wisselend": [max(48 - max(i - 10, 0), 34) if i < 60 else min(34 + (i - 60) // 7, 48) for i in range(160)]}   # snel omlaag, langzaam terug
    gevallen = [("osc", [437], {}), ("fm2", [440, 2, 0.5], {}), ("formantosc", [220, 880], {}), ("harmosc", [330], {}), ("varsaw", [220], {}), ("varshape", [220], {}),
                ("vosim", [110, 700, 900], {}), ("zosc", [220, 440], {}), ("grainlet", [220, 600], {}),
                ("adsr", [0.03, 0.03, 0.5, 0.04], {"slag": True}), ("adenv", [0.03, 0.06], {"slag": True}),
                ("bassdrum", [], {"slag": True}), ("synthbd", [], {"slag": True}), ("modal", [], {"slag": True}),
                ("svf", [800], {"sig": 300}), ("ladder", [800], {"sig": 300}), ("onepole", [300], {"sig": 300}), ("soap", [300, 100], {"sig": 300}),
                ("tremolo", [20], {"sig": 300}), ("chorus", [5], {"sig": 300}), ("flanger", [5], {"sig": 300}),
                ("string", [300], {"sig": 300}), ("resonator", [300], {"sig": 300}), ("delay", [2400], {"sig": 437}), ("delay", [2400, 0.5], {"sig": 440}), ("delay", [7], {"sig": 437})]
    with ThreadPoolExecutor(8) as ex:
        def een(gv):
            box, args, kw = gv
            return gv, meet(box, args, vast, **kw), {k: meet(box, args, ls, **kw) for k, ls in laag.items()}
        for (box, args, kw), ref, res in ex.map(een, gevallen):
            top = max(ref[1])
            for naam, (zc, env, err) in res.items():
                if naam == "24" and box == "bassdrum":
                    continue                                           # vaste pulsen in DaisySP, zie DESIGN.md
                ok(f"lagere samplerate, {box} {args}, {naam} samples: toonhoogte", abs(zc - ref[0]) <= max(1 if not kw else 2, (0.03 if kw else 0.01) * ref[0]) and not err, str((zc, ref[0], err)))
                verschil = max(abs(a - b) for a, b in zip(env, ref[1])) / top
                if naam == "wisselend" and (box in ("chorus", "flanger", "string") or args == [2400, 0.5]):
                    continue                                           # hun lijn is nog op de oude samplerate geschreven; delay met feedback: zie DESIGN.md
                ok(f"lagere samplerate, {box} {args}, {naam} samples: verloop", verschil < 0.12, f"{verschil:.3f}")
    # delay: een klik van voor de overgang komt op tijd terug (50 ms = 50 blokken), en de volgende echo ook
    h = Harness7(dsp=True); g = Graph(); op = g.add_node("delay", [2400, 0.5])
    g.connect(g.add_node("adc", [0]), op, 0); g.connect(op, g.add_node("dac", [0]), 0); load(h, g); h.cmd("SPAN 48")
    tijden = []
    for i in range(160):
        n = 48 if i < 20 else 36
        h.adc(0, [1.0] if i == 5 else [0.0])
        y = h.run(n)[0]
        for k, v in enumerate(y):                                      # het begin van elke echo (de klik duurt een blok)
            if v > 0.2 and (not tijden or i - tijden[-1] > 5):
                tijden.append(i + k / n)
    h.close()
    ok("lagere samplerate: echo's van voor de overgang blijven in de maat", len(tijden) >= 2 and abs(tijden[0] - 55) < 0.1 and abs(tijden[1] - 105) < 0.1, str(tijden))
    # metro: evenveel tikken; fm2 op zijn standaardwaarden klinkt op 440 Hz (DaisySP zelf blijft daar op 100 Hz staan)
    h = Harness7(dsp=True); g = Graph(); g.connect(g.add_node("metro", [50]), g.add_node("dac", [0]), 0); load(h, g); h.cmd("SPAN 48")
    n = sum(sum(h.run(48 - i % 30)[0]) for i in range(1000))
    ok("lagere samplerate: metro 50 tikt 50 keer per seconde", abs(n - 50) <= 1, str(n))
    h.close()
    zc = meet("fm2", [440, 2, 0], [48] * 160)[0]
    ok("fm2 440 2 klinkt meteen op 440 Hz", abs(zc - 70.4) <= 1, str(zc))


def fork_ok(name, cond, info=""):
    """Een fout die in onze fork hersteld is. Met een andere DaisySP ($DAISYSP_DIR) is hij bekend: melden, niet laten mislukken."""
    if cond or daisysp_dir() == ROOT / "third_party" / "DaisySP":
        ok(name, cond, info)
    else:
        print(f"bekend, hersteld in onze DaisySP-fork: {name} {info}")


def _with_limit(f, seconds=10):
    """f(h) met een eigen harnas; loopt dat vast, dan wordt het na `seconds` gestopt. -> (uitkomst, vastgelopen)"""
    h = Harness7(dsp=True)
    stop = threading.Event()

    def kill():
        stop.set(); h.p.kill()
    t = threading.Timer(seconds, kill); t.start()
    try:
        return f(h), False
    except (RuntimeError, OSError):                      # de pijp is dicht
        if not stop.is_set():
            raise
        return None, True
    finally:
        t.cancel()
        if stop.is_set():
            h.p.wait()
        else:
            h.close()


def _pitch(h, blocks=200):
    """Toonhoogte in Hz van uitgang 0: nuldoorgangen omhoog per seconde; None als er iets anders dan een gewoon getal uit komt."""
    y = [v for _ in range(blocks) for v in h.run(48)[0]]
    if not finite(y):
        return None
    return sum(a < 0 <= b for a, b in zip(y, y[1:])) * SR / len(y)


def test_delay_recover(h):
    """NaN en oneindig komen niet in de lijn van een delay, ook niet met feedback (binnen de box en in een lus)."""
    for lus in (False, True):
        for bad in (math.nan, math.inf, -math.inf):
            g = Graph(); a = g.add_node("adc", [0]); d = g.add_node("delay", [100] if lus else [100, 0.5])
            if lus:
                p, m = g.add_node("+"), g.add_node("*", [0.5])
                g.connect(a, p, 0); g.connect(p, d, 0); g.connect(d, m, 0); g.connect(m, p, 1)
            else:
                g.connect(a, d, 0)
            g.connect(d, g.add_node("dac", [0]), 0)
            h.adc(0, [0.5]); load(h, g); h.run(4800)
            h.adc(0, [0.5] * 20 + [bad] * 10 + [0.5] * 18); y = list(h.run(48)[0])
            h.adc(0, [0.5]); y += [v for _ in range(100) for v in h.run(48)[0]]
            ok(f"delay, {bad}, lus {lus}: nooit in de lijn, en daarna hersteld", finite(y) and abs(y[-1] - 1) < 1e-4 and not h.errors(), str((y[-1], h.errors())))


def test_delay_bad_diff(h):
    """delay met NaN, oneindig en heel grote getallen op zijn ingang: per blok hetzelfde als sample voor sample, bij elke lengte."""
    rng = random.Random(7)
    for time in (1, 20, 47.5, 48, 49, 100):
        g = Graph(); a = g.add_node("adc", [0]); d = g.add_node("delay", [time, 1.5])
        g.connect(a, d, 0); g.connect(d, g.add_node("dac", [0]), 0)
        x = [rng.choice((math.nan, math.inf, -math.inf, 3e38)) if rng.random() < 0.1 else rng.uniform(-1, 1) for _ in range(480)]
        res = []
        for step in (48, 1):
            load(h, Graph()); load(h, g); y = []
            for i in range(0, len(x), step):
                h.adc(0, x[i:i + step]); y += h.run(step)[0]
            res.append(y)
        ok(f"delay {time} met foute ingang: blok == per sample", all(p == q or (p != p and q != q) for p, q in zip(*res)), str([i for i, (p, q) in enumerate(zip(*res)) if p != q][:5]))


def test_varshape_nan():
    """NaN en oneindig op syncfreq van varshape: geen oneindige lus (die zou de Daisy laten hangen), en daarna weer de gewone toon."""
    def patch(h, freq, kind):
        g = Graph()
        op = g.add_node("varshape", [freq, 0.5, 0])
        m = g.add_node("mtof"); g.connect(g.add_node("adc", [0]), m, 0)           # noot 2000 geeft oneindig
        if kind == "gewoon":
            g.connect(m, op, 3)
        else:                                            # NaN: 440 + (x - x); -oneindig: 880 - x
            sub = g.add_node("-"); g.connect(m, sub, 1)
            if kind == "nan":
                g.connect(m, sub, 0)
                add = g.add_node("+", [440]); g.connect(sub, add, 0); g.connect(add, op, 3)
            else:
                g.connect(g.add_node("const", [880]), sub, 0); g.connect(sub, op, 3)
        g.connect(g.add_node("adc", [1]), op, 4)
        g.connect(op, g.add_node("dac", [0]), 0)
        h.adc(0, [69.0]); h.adc(1, [0.0])
        load(h, g)
        ok(f"varshape {kind}: patch zonder fout", not h.errors(), str(h.errors()))
        before = _pitch(h)
        for sync in (0.0, 1.0, 0.0):                     # met hard sync op 12 kHz wordt 0 * oneindig ook NaN
            h.adc(0, [2000.0]); h.adc(1, [sync]); h.run(960)
        h.adc(0, [69.0]); h.run(480)
        return before, _pitch(h)
    cases = [("gewoon", 220), ("nan", 220), ("nan", 12000), ("-inf", 220), ("-inf", 12000)]
    build_harness(True)
    with ThreadPoolExecutor(len(cases)) as ex:
        results = list(ex.map(lambda c: _with_limit(lambda h: patch(h, c[1], c[0])), cases))
    for (kind, freq), (got, hangs) in zip(cases, results):
        fork_ok(f"varshape, syncfreq {kind}, freq {freq}: loopt niet vast", not hangs)
        if not hangs:
            fork_ok(f"varshape, syncfreq {kind}, freq {freq}: daarna weer 440 Hz", None not in got and all(abs(x - 440) < 8 for x in got), str(got))


def test_oscbank_pitch():
    """De toonhoogte van oscbank hangt alleen van freq af, hoe vaak de sterktes ook veranderen."""
    def patch(h):
        g = Graph()
        op = g.add_node("oscbank", [100, 1])
        g.connect(g.add_node("adc", [0]), op, 0); g.connect(g.add_node("adc", [1]), op, 3)
        g.connect(op, g.add_node("dac", [0]), 0)
        h.adc(0, [100.0]); h.adc(1, [0.0])
        load(h, g)
        ok("oscbank: patch zonder fout", not h.errors(), str(h.errors()))
        got = [(100, _pitch(h))]
        for freq, amp in ((800, 0), (100, 0), (100, 0.01), (100, 0.02), (800, 0.02), (800, 0.01), (4000, 0.01), (4000, 0.02), (100, 0.02)):   # 800 = 8 x 100
            h.adc(0, [float(freq)]); h.adc(1, [amp]); h.run(480)
            got.append((freq, _pitch(h)))
        return got
    got, hangs = _with_limit(patch)
    ok("oscbank loopt niet vast", not hangs)
    fork_ok("oscbank: toonhoogte blijft gelijk aan freq", got and all(y is not None and abs(y - f) <= 6 for f, y in got), str(got))


BAD = [math.inf, -math.inf, math.nan, 1e38, -1e38, 2.0 ** 24, -2.0 ** 24, 1e7, -48000.0]


# Boxen met ruis of toeval: die delen een toevalsgenerator, dus twee keer hetzelfde spelen geeft nooit hetzelfde
NOISY = ("clockednoise dust particle drip fractal smoothrand maytrig snare synthbd synthsd hihat hihat.ring modal stringvoice pitchshift").split()


def run_single(h, x):
    """x = per adc-kanaal evenveel samples. Rekent ze een voor een, zes per heen-en-weer met het testprogramma (los duurt het veel te lang)."""
    a, b = [], []
    for s in range(0, len(x[0]), 6):
        k = range(s, min(s + 6, len(x[0])))
        h.p.stdin.write("".join("".join(f"ADC {c} {v[q]:.9g}\n" for c, v in enumerate(x)) + "RUN 1\n" for q in k) + "V\n")
        h.p.stdin.flush()
        while True:
            o = h.p.stdout.readline().split()
            if not o:
                raise RuntimeError("harnas gestopt")
            if o[0] == "PLEN":
                break
            if o[0] == "OUT" and o[1] in "01":
                (a, b)[int(o[1])].append(float(o[2]))
            elif o[0] == "TX":
                h.events += h.parser.feed(bytes.fromhex(o[1]))
    return a, b


def test_bad_recover(h):
    """Elke DaisySP-box en acc: foute waarden (BAD) op alle ingangen door elkaar, daarna weer gewoon. Er komt dan weer een gewoon getal uit, en een heel
    blok geeft steeds hetzelfde als sample voor sample."""
    eq = lambda a, b: len(a) == len(b) and all(p == q or (p != p and q != q) for p, q in zip(a, b))      # noqa: E731
    for spec in [n for n in DSP if n["name"] not in ("dsy.looper", "dsy.granular")] + [n for n in proto.SPEC["nodes"] if n["name"] == "acc"]:
        ins = spec["inputs"][:8]
        good = [float(i.get("default") or 0) for i in ins]
        g = Graph()
        o = g.add_node(spec["name"])
        for j in range(len(ins)):
            g.connect(g.add_node("adc", [j]), o, j)
        for q in range(min(2, len(spec.get("outs") or [1]))):
            g.connect(o, g.add_node("dac", [q]), 0, q)
        r = random.Random(7)
        x = [[[r.choice(BAD) if r.random() < 0.1 else d * r.uniform(0.5, 1.5) for _ in range(48)] for d in good] for _ in range(3)]
        load(h, Graph()); load(h, g)
        one = [run_single(h, b) for b in x]
        load(h, Graph()); load(h, g)
        block = []
        for b in x:
            for j in range(len(ins)):
                h.adc(j, b[j])
            y = h.run(48)
            block.append((y[0], y[1]))
        noise = spec["name"][4:] in NOISY
        same = noise or all(eq(p[q], b[q]) for p, b in zip(one, block) for q in (0, 1))
        for j, d in enumerate(good):
            h.adc(j, [d])
        for _ in range(10):
            end = h.run(960)
        fork_ok(f"{spec['name']}: foute ingangen, blok == per sample en daarna hersteld", same and finite(end[0] + end[1]) and not h.errors(), str((same, end[0][-1], h.errors())))


def test_osc_moving(h):
    """osc met freq, amp en reset die per sample bewegen: een heel blok geeft precies hetzelfde als sample voor sample, bij elke golfvorm."""
    def rnd(seed):                                       # 0..1, steeds dezelfde reeks
        while True:
            seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
            yield seed / 0x7FFFFFFF
    for wave in range(8):
        g = Graph()
        o = g.add_node("osc", [440, 0.5, wave])
        for k, slot in enumerate((0, 1, 4)):
            g.connect(g.add_node("adc", [k]), o, slot)
        g.connect(o, g.add_node("dac", [0]), 0)
        r = rnd(wave + 1)
        x = [[next(r) * 9000 - 1000 for _ in range(240)], [next(r) * 2 - 1 for _ in range(240)], [float(next(r) < 0.05) for _ in range(240)]]
        res = []
        for step in (48, 1):
            load(h, Graph()); load(h, g)
            y = []
            for s in range(0, 240, step):
                for k in range(3):
                    h.adc(k, x[k][s:s + step])
                y += h.run(step)[0]
            res.append(y)
        ok(f"osc wave {wave}, bewegend: blok == per sample", res[0] == res[1] and max(map(abs, res[0])) > 0.1 and not h.errors(), str((res[0][:4], res[1][:4])))


def test_harmosc_slow(h):
    """harmosc: een sterkte of freq die per sample bijna niets verandert telt op den duur net zo goed (DaisySP slaat stapjes onder 1e-6 over)."""
    def rms():
        y = [v for _ in range(100) for v in h.run(48)[0]]
        return math.sqrt(sum(v * v for v in y) / len(y))

    def sweep(slot, args, lo, hi, step):
        """De sterkte na een sweep van lo naar hi, en die van een net geladen box die meteen op hi staat."""
        res = []
        for start in (lo, hi):
            g = Graph(); op = g.add_node("harmosc", args)
            g.connect(g.add_node("adc", [0]), op, slot); g.connect(op, g.add_node("dac", [0]), 0)
            load(h, g)
            n = math.ceil(abs(hi - start) / step / 48) * 48
            for b in range(0, n, 48):
                h.adc(0, [start + (hi - start) * (b + k) / n for k in range(48)]); h.run(48)
            h.adc(0, [hi]); h.run(48)
            res.append(rms())
        return res
    for name, a, tol in (("sterkte 0.02 -> 0 in 0,8 s", sweep(2, [1000, 1], 0.02, 0.0, 5e-7), 1e-5), ("sterkte 0 -> 0.02 in 0,8 s", sweep(2, [1000, 1], 0.0, 0.02, 5e-7), 1e-5),
                         ("freq 100 -> 2500 Hz in 1,2 s, harmonische 8", sweep(0, [None, 8], 100.0, 2500.0, 0.0417), 2e-3)):
        ok(f"harmosc, {name}: eindigt even sterk als een box die daar begint", abs(a[0] - a[1]) < tol and not h.errors(), str((a, h.errors())))


def main():
    if daisysp_dir() is None:
        print("DaisySP niet gevonden ($DAISYSP_DIR of third_party/DaisySP): alleen de test zonder DaisySP")
        test_without_daisysp()
    else:
        test_without_daisysp()
        h = Harness7(dsp=True)
        for t in (test_every_node, test_osc_moving, test_bad_recover, test_harmosc_slow, test_reference, test_state_and_slots, test_validation, test_buffers, test_save_adopt, test_recall, test_if_box, test_delay_loop, test_delay_random, test_block_wire, test_block_wire_ctrl, test_z_ctrl, test_bad_input, test_long_chain, test_delay_recover, test_delay_bad_diff):
            try:
                t(h)
            except Exception as e:                       # noqa: BLE001
                import traceback
                traceback.print_exc()
                ok(f"{t.__name__} zonder uitzondering", False, repr(e))
        h.close()
        test_varshape_nan()
        test_oscbank_pitch()
        test_lower_rate()
        test_pool()
        test_memory_budget()
    print(f"{PASS} geslaagd, {FAIL} mislukt")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
