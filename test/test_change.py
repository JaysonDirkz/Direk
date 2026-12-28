#!/usr/bin/env python3
"""change.skip: boxen zonder toestand in het blokdeel rekenen alleen als een bron van hun groep verandert. De uitkomst moet bit voor bit
gelijk zijn aan die zonder change.skip, ook bij MIDI, bediening, patchen terwijl het draait, en overnemen van de MCU."""
import os
import random
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "editor"))

import protocol as proto                                                       # noqa: E402
from compiler import CHANGE_SKIP, IDLE_SKIP, PATCH_OFF, TYPES, Graph, n_inputs_of, pack_patch, unpack_patch   # noqa: E402
from sim7 import Harness7                                                      # noqa: E402
from test_daisy import connect, get_dump, setup                                # noqa: E402
from test_if import box, new_if                                                # noqa: E402

PASS = FAIL = 0
CS = CHANGE_SKIP["id"]


def ok(name, cond, info=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"FAIL: {name} {info}")


def skips(c):
    """De change.skips in een compilatie: [(offset, bronnen, bytes)]."""
    return [(o, struct.unpack_from("<3H", c.program, o + 4), struct.unpack_from("<H", c.program, o + 10)[0])
            for o in sorted(c.offsets) if c.program[o] == CS]


def ran(h, c, ticks):
    """Hoe vaak elke instructie van het blokdeel draaide in `ticks` ticks (offset -> aantal), en de uitgangen per tick."""
    h.events.clear()
    h.send(proto.msg_profile(True))
    out = []
    for _ in range(ticks):
        h.run(48)
        out.append([x[-1] for x in h.out[:4]])
    h.poll(1500); h.run(48); h.poll(1501)
    hits = [x for pl in h.of("PROFILE") for x in proto.decode_profile(pl)["hits"]]
    h.send(proto.msg_profile(False))
    return dict(zip(sorted(c.offsets), hits)), out


def chain(g, src, n=4):
    for k in range(n):
        src = box(g, "+", src, args=[k + 1.0])
    return src


def test_basic():
    """Een teller die af en toe stapt: de keten erachter draait alleen dan (en twee ticks na een gebeurtenis)."""
    g = Graph()
    ph = box(g, "phasor", args=[100.0], rate="block")              # elke 10 ticks een periode
    st = box(g, "delta", box(g, "<", ph, args=[0.5]))
    ct = box(g, "counter", box(g, ">", st, args=[0]), args=[0, 1000])
    box(g, "dac", chain(g, ct), args=[0])
    h, dev, c = setup(g)
    sk = skips(c)
    ok("een groep, met de teller als bron", len(sk) == 1 and set(sk[0][1]) == {c.out_cell[ct]}, str(sk))
    for _ in range(4):
        h.run(48)
    n, out = ran(h, c, 100)
    at = [o for o in sorted(c.offsets) if sk[0][0] < o < sk[0][0] + 12 + sk[0][2]]
    steps = sum(a[0] != b[0] for a, b in zip(out, out[1:]))
    ok("vier boxen in de groep", len(at) == 4)
    ok("de groep draait een keer per stap van de teller", 9 <= n[at[0]] <= 11 and len({n[o] for o in at}) == 1 and 9 <= steps <= 10, str((n, steps)))
    ok("change.skip zelf draait elke tick", n[sk[0][0]] == 100, str(n))
    ok("geen fouten", not h.errors(), h.errors())
    h.close()


def test_grouping():
    """Wat in een groep komt en wat niet."""
    def n_skips(make):
        g = Graph()
        make(g)
        h, dev = Harness7(), None
        dev, _ = connect(h)
        c = dev.compile(g)
        h.close()
        return skips(c)
    midi = lambda g, k=0: box(g, "midi.in") if not k else box(g, "counter", box(g, "midi.in"), args=[0, 9 + k])   # noqa: E731
    ok("te kort: geen change.skip", not n_skips(lambda g: box(g, "dac", chain(g, midi(g), 2))))
    ok("lang genoeg", len(n_skips(lambda g: box(g, "dac", chain(g, midi(g), 3)))) == 1)
    ok("achter een phasor heeft het geen zin", not n_skips(lambda g: box(g, "dac", chain(g, box(g, "phasor", args=[1.0], rate="block")))))
    ok("achter een vrijlopende teller ook niet", not n_skips(lambda g: box(g, "dac", chain(g, box(g, "counter", args=[0, 9], rate="block")))))
    ok("een vergelijking achter een phasor is een bron",
       len(n_skips(lambda g: box(g, "dac", chain(g, box(g, "<", box(g, "phasor", args=[1.0], rate="block"), args=[0.5]))))) == 1)
    ok("alleen bediening: dat doet idle.skip al", not n_skips(lambda g: box(g, "dac", chain(g, box(g, "knob")))))

    def four(g):
        a = [midi(g, k + 1) for k in range(4)]
        s = box(g, "+", box(g, "+", a[0], a[1]), box(g, "+", a[2], a[3]))
        box(g, "dac", chain(g, s))
    ok("meer dan drie bronnen: draait altijd", not n_skips(four))

    def two(g):                                                    # een groepje van twee gaat bij de grote groep
        a, b = midi(g, 1), midi(g, 2)
        x = chain(g, a)
        box(g, "dac", x, args=[0])
        box(g, "dac", box(g, "*", box(g, "+", x, b), args=[2.0]), args=[1])
    sk = n_skips(two)
    ok("kleine groep erbij genomen: een change.skip met twee bronnen", len(sk) == 1 and len(set(sk[0][1])) == 2, str(sk))


OPS = ["+", "*", "-", "?", "max", "%", "mtof", "map", "selector", "gate", "<", "==", "&&", "!", "clip", "num", "counter", "delta", "z", "change", "sah",
       "toggle", "trigger", "phasor", "latch", "acc", "read", "write", "steps.read", "steps.write", "if"]


def random_patch(r):
    """Een willekeurige patch met bronnen van elke soort, lussen, een buffer, een matrix met een naam en if-boxen."""
    g = Graph()
    us = [box(g, n, args=a) for n, a in (("knob", [0, 5]), ("midi.cc", [1, 1]), ("midi.note", [1]), ("midi.in", []), ("adc", [0]), ("const", [2.0]))]
    clk = box(g, "phasor", args=[r.choice([30.0, 70.0, 210.0])], rate="block")
    us += [clk, box(g, "<", clk, args=[0.5])]
    us.append(box(g, "counter", box(g, "posdelta", us[-1]), args=[0, r.choice([3, 8])]))
    box(g, "buffer", args=["buf", 8])
    us.append(box(g, "toggles", args=["steps", 2, 4, 0, 1, 3]))
    for _ in range(r.choice([14, 24])):
        nm = r.choice(OPS)
        if nm == "if":
            cond = next((u for u in r.sample(us, len(us)) if TYPES[g.nodes[u]["type"]]["name"] in ("<", "==", "&&", "!", "counter", "knob")), us[0])
            f, s = new_if(g, cond, r.choice(us))
            inp = next(u for u, n in s.nodes.items() if TYPES[n["type"]]["name"] == "inlet" and 1.0 in n["args"])
            box(s, "outlet", chain(s, inp, r.choice([1, 3])), args=[0.0])
            us.append(f)
            continue
        args = {"read": ["buf"], "write": ["buf"], "steps.read": ["steps"], "steps.write": ["steps"], "clip": [0, 9], "phasor": [40.0]}.get(nm, [])
        u = g.add_node(nm.split(".")[-1] if nm.startswith("steps") else nm, args)
        if nm not in ("steps.read", "steps.write", "read", "write") and r.random() < 0.7:
            g.nodes[u]["rate"] = "block"
        for i in range(min(4, n_inputs_of(g.nodes[u], TYPES[g.nodes[u]["type"]]))):
            if r.random() < 0.75:
                g.connect(r.choice(us + [u] if r.random() < 0.1 else us), u, i)
        us.append(u)
    for _ in range(2):                                             # een lus: een draad van achter naar voren
        a, b = r.sample([u for u in us[10:]], 2)
        try:
            g.connect(max(a, b), min(a, b), 0)
        except Exception:                                          # noqa: BLE001  (die ingang heeft deze box niet)
            pass
    for k in range(8):
        g.connect(us[-1 - k], g.add_node("dac", [k]), 0)
    return g, us


def play(g, us, seed, on):
    """Speelt een vaste reeks gebeurtenissen en wijzigingen af; geeft alle uitgangen en de cellen van de boxen."""
    r = random.Random(seed)
    h = Harness7()
    dev, _ = connect(h)
    if not on:
        dev.supported = set(dev.supported) - {CS}
    g = g.copy() if hasattr(g, "copy") else Graph.from_dict(g.to_dict())
    c = dev.compile(g)
    h.send_all(dev.frames(c))
    log, used = [], len(skips(c))
    for _ in range(60):
        e, x = r.choice(["", "", "", "", "cc", "note", "off", "knob", "arg", "add", "del"]), r.random()
        if e == "cc":
            h.cmd(f"MIDI 176 1 {int(x * 127)}")
        elif e == "note":
            h.cmd(f"MIDI 144 {int(x * 100)} 90")
        elif e == "off":
            h.cmd(f"MIDI 128 {int(x * 100)} 0")
        elif e:
            if e == "knob":
                g.nodes[us[0]]["val"] = 5 * x
            elif e == "arg":                                       # een getal in een box, terwijl hij draait
                n = next(n for u, n in g.nodes.items() if TYPES[n["type"]]["name"] == "phasor")
                n["args"] = [round(30 + 200 * x)]
                g.nodes[us[5]]["args"] = [round(8 * x)]             # en een constante
            elif e == "add":                                       # een box erbij, achter iets dat er al was
                box(g, "dac", chain(g, us[int(x * len(us))], 3), args=[int(x * 97) % 8])
            elif e == "del" and g.links:
                g.links.pop(int(x * len(g.links)))
            c = dev.compile(g)
            used += len(skips(c))
            h.send_all(dev.frames(c))
        h.adc(0, [x if e == "cc" else 0.25] * 48)
        for _t in range(r.choice([1, 2, 5])):
            h.run(48)
            log.append((e, [struct.pack("<2f", y[0], y[-1]) for y in h.out[:8]], [struct.pack("<f", h.cells[c.out_cell[u]]) for u in sorted(c.out_cell)]))
    err = h.errors()
    h.close()
    return log, used, err


def test_random(seeds):
    bad, used, errs = [], 0, []
    for seed in seeds:
        g, us = random_patch(random.Random(seed))
        try:
            a, n, e1 = play(g, us, seed, True)
        except Exception as e:                                     # noqa: BLE001  (een patch die ook zonder change.skip niet mag)
            try:
                play(g, us, seed, False)
            except Exception as e2:                                # noqa: BLE001
                if str(e) == str(e2):
                    errs.append(str(e)[:60])
                    continue
            bad.append((seed, "alleen met change.skip een fout", repr(e)))
            continue
        b, _n, e2 = play(g, us, seed, False)
        used += n > 0
        if a != b or e1 or e2:
            k = next((k for k in range(len(a)) if a[k] != b[k]), None)
            bad.append((seed, k, a[k][0] if k is not None else None, e1, e2))
    ok(f"{len(seeds)} willekeurige patches: bit voor bit gelijk ({used} met change.skip, {len(errs)} ongeldig)", not bad, str(bad[:6]))
    ok("genoeg patches gebruiken hem", used >= len(seeds) * 0.5, str((used, errs[:5])))


def test_recall():
    """Overnemen van de MCU met de bewaarde patch: zelfde programma, en verder patchen werkt."""
    g = Graph()
    ct = box(g, "counter", box(g, "midi.in"), args=[0, 9])
    x = chain(g, ct)
    box(g, "dac", x, args=[0])
    h, dev, c = setup(g)
    h.run(48)
    d = get_dump(h)
    prog = bytes(d["prog"][:d["plen"]])
    ok("change.skip staat in het programma", bool(skips(c)) and prog == c.program)
    dev2, _ = connect(h)
    g2 = dev2.adopt(d["plen"], d["watch"], bytes(d["prog"]), d["cells"], bytes(d["meta"]), d["ctrl"])
    names = lambda g: sorted(TYPES[n["type"]]["name"] for n in g.nodes.values() if TYPES[n["type"]]["kind"] != "const")   # noqa: E731
    ok("adopt: dezelfde boxen, zonder change.skip", names(g2) == names(g), str(names(g2)))
    meta, pk = bytearray(dev.meta_bytes), pack_patch(g, c, dev._s.bufs)
    meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
    g3 = dev2.recall(unpack_patch(bytes(meta)), prog, d["cells"])
    c3 = dev2.compile(g3)
    ok("recall: zelfde programma, niets te sturen", c3.program == prog and not dev2.frames(c3))
    h.close()


def test_validation():
    """De MCU weigert een change.skip die niet klopt."""
    u16 = lambda x: struct.pack("<H", x)                       # noqa: E731
    op = {n["name"]: n["id"] for n in proto.SPEC["nodes"]}
    add = bytes([op["+"]]) + u16(11) + b"\x7f" + u16(20) + u16(21)
    skip = lambda n, ob=0x7F, src=20: bytes([CS]) + u16(0) + bytes([ob]) + u16(20) + u16(21) + u16(src) + u16(n)     # noqa: E731
    n, k = len(add), len(skip(0))
    idle = bytes([IDLE_SKIP["id"]]) + u16(0) + b"\x7f"
    cases = [("goed", skip(n) + add + add, k + 2 * n, True), ("goed: tot de grens van het blokdeel", skip(n) + add + add, k + n, True),
             ("midden in een instructie", skip(n - 1) + add + add, k + 2 * n, False), ("uit het blokdeel", skip(2 * n) + add + add, k + n, False),
             ("in het sampledeel", skip(n) + add, 0, False), ("genest", skip(k + n) + skip(n) + add, 2 * k + n, False),
             ("in idle.skip", idle + u16(k + n) + skip(n) + add, 6 + k + n, False),
             ("bron buiten de cellen", skip(n, src=proto.SPEC["limits"]["cells"]) + add, k + n, False),
             ("bron is een tijdelijke buffer", skip(n, src=0xFF00) + add, k + n, False), ("in een eiland", skip(n, 0xFF) + add, k + n, False)]
    h = Harness7()
    connect(h)
    for name, prog, ctl, good in cases:
        h.send(proto.msg_reset())
        h.events.clear()
        h.send(proto.msg_prog_write(0, prog)); h.send(proto.msg_prog_commit(len(prog), 0, ctl))
        h.run(4)
        ok("controle: " + name, (not h.errors()) == good, h.errors())
    h.close()


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 40              # (aantal patches, eerste nummer)
    first = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    for t in (test_basic, test_grouping, test_recall, test_validation, lambda: test_random(range(first, first + n))):
        try:
            t()
        except Exception as e:                                     # noqa: BLE001
            import traceback
            traceback.print_exc()
            ok(f"{t.__name__} zonder uitzondering", False, repr(e))
    print(f"{PASS} geslaagd, {FAIL} mislukt")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
