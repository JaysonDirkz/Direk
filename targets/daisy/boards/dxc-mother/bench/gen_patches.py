"""Maakt patches.h voor de benchmark: testpatches, gecompileerd met de echte compiler van de editor, als frames (bytes).

    python gen_patches.py            haalt de PONG van de Daisy op COM6 (editor dicht), bewaart hem in pong.json
    python gen_patches.py --cached   gebruikt pong.json
"""
import json, os, sys, time, queue

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../../../editor"))
from compiler import Graph, Device, TMP_GET, TMP_PUT, ZS, LOOKUP, max_args  # noqa: E402
from nodespec import CTRL_PURE  # noqa: E402
import patchfile  # noqa: E402

N_ADD, N_PHASOR, N_LADDER = 100, 100, 24


def get_pong():
    path = os.path.join(HERE, "pong.json")
    if "--cached" in sys.argv:
        p = json.load(open(path))
        p["supported"] = set(p["supported"])
        p["dsp_size"] = {int(k): v for k, v in p.get("dsp_size", {}).items()}   # JSON maakt van de sleutels tekst
        return p
    from link import SerialLink
    link = SerialLink("COM6")
    link.ping()
    end = time.time() + 3
    while time.time() < end:
        try:
            ev = link.events.get(timeout=0.05)
        except queue.Empty:
            continue
        if ev[0] == "pong":
            link.close()
            p = ev[1]
            json.dump(dict(p, supported=sorted(p["supported"])), open(path, "w"))
            return p
    link.close()
    raise SystemExit("geen PONG")


def chain(kind, n, args):
    g = Graph()
    prev = g.add_node("adc", [0], (0, 0))
    for i in range(n):
        b = g.add_node(kind, list(args), (0, 40 * (i + 1)))
        g.connect(prev, b, 0)
        prev = b
    g.connect(prev, g.add_node("dac", [0], (0, 40 * (n + 1))), 0)
    return g


def echo(n, time):
    """Een lus door een delay: adc -> + -> delay(time) -> n x '*' -> terug naar +; de delay naar de dac (optie C: per blok)."""
    g = Graph()
    a = g.add_node("adc", [0], (0, 0))
    p = g.add_node("+", [], (0, 40))
    d = g.add_node("delay", [time], (0, 80))
    g.connect(a, p, 0)
    g.connect(p, d, 0)
    prev = d
    for i in range(n):
        m = g.add_node("*", [0.99], (100, 40 * (i + 1)))
        g.connect(prev, m, 0)
        prev = m
    g.connect(prev, p, 1)
    g.connect(d, g.add_node("dac", [0], (0, 120)), 0)
    return g


def fb(n, block):
    """Een lus zonder delay: adc -> + -> n x '*' -> terug naar +; + naar de dac. block: de terugweg is een draad met blokvertraging
    (optie B: per blok), anders een gewone vertraagde draad (een sample; een eiland)."""
    g = Graph()
    a = g.add_node("adc", [0], (0, 0))
    p = g.add_node("+", [], (0, 40))
    g.connect(a, p, 0)
    prev = p
    for i in range(n):
        m = g.add_node("*", [0.99], (100, 40 * (i + 1)))
        g.connect(prev, m, 0)
        prev = m
    g.connect(prev, p, 1)
    if block:
        g.toggle_block_delay((prev, p, 1))
    g.connect(p, g.add_node("dac", [0], (0, 120)), 0)
    return g


def ks(time):
    """Karplus-achtig: delay(time), dan (x + z(x)) * 0.497 terug naar de ingang."""
    g = Graph()
    a = g.add_node("adc", [0], (0, 0))
    p = g.add_node("+", [], (0, 40))
    d = g.add_node("delay", [time], (0, 80))
    z = g.add_node("z", [], (100, 80))
    s2 = g.add_node("+", [], (100, 120))
    m = g.add_node("*", [0.497], (100, 160))
    g.connect(a, p, 0); g.connect(p, d, 0)
    g.connect(d, z, 0); g.connect(d, s2, 0); g.connect(z, s2, 1); g.connect(s2, m, 0); g.connect(m, p, 1)
    g.connect(d, g.add_node("dac", [0], (0, 120)), 0)
    return g


# --ops: per audionode een keten van N_OP (blok en eiland), om de uitvoerkern per node te meten
N_OP = 16
OPS = [("+", [0.001]), ("-", [0.001]), ("*", [0.999]), ("/", [1.001]), ("%", [0.7]), ("neg", []), ("abs", []),
       ("==", [0.3]), ("!=", [0.3]), ("<", [0.3]), (">", [0.3]), ("<=", [0.3]), (">=", [0.3]), ("&&", [1.0]), ("||", [0.0]),
       ("!", []), ("&", [3.0]), ("|", [1.0]), ("^", [1.0]), ("~", []), ("<<", [1.0]), (">>", [1.0]), ("?", [0.2, 0.4]),
       ("min", [0.5]), ("max", [0.1]), ("clip", [0.0, 1.0]), ("wrap", [0.0, 1.0]), ("fold", [0.0, 1.0]),
       ("map", [0.0, 1.0, 0.0, 2.0]), ("slide", [10.0, 10.0]), ("z", []), ("delta", []), ("change", []),
       ("counter", [0.0, 10.0]), ("acc", [0.0, 1.0]), ("latch", []), ("phasor", []), ("lfo", []), ("sin", []),
       ("mtof", []), ("sah", [0.5]), ("posdelta", [0.0, 1.0]), ("negdelta", [0.0, 1.0]), ("s2ms", []), ("ms2s", []),
       ("ms2hz", []), ("hz2ms", []), ("s2hz", []), ("hz2s", []), ("read", ["t"]), ("write", ["t"])]


def op_chain(kind, args):
    g = Graph()
    if kind in ("read", "write"):
        g.add_node("buffer", ["t", 256.0], (200, 0))
    prev = g.add_node("adc", [0], (0, 0))
    for i in range(N_OP):
        b = g.add_node(kind, list(args)[:max_args(LOOKUP[kind])], (0, 40 * (i + 1)))   # wat niet als argument kan: standaardwaarde
        g.connect(prev, b, 0)
        prev = b
    g.connect(prev, g.add_node("dac", [0], (0, 40 * (N_OP + 1))), 0)
    return g


# --krate: modulatie naar een doel, audio-rate tegenover een nagebootste control-rate (c-rate):
#   audio:  lfo -> map -> doel (alles per sample)
#   csmooth: knob -> map (blokdeel) -> slide 48 (per sample, smoothing naar audio) -> doel; de bench zet de knob elk blok op een
#           nieuwe waarde, zoals een c-rate-lfo die een keer per blok rekent
#   cstep:  knob -> map -> doel (geen smoothing: trapjes per blok; ter vergelijking)
#   cramp:  lineaire ramp als smoothing: knob t (nieuwe waarde) en knob p (die van het vorige blok) -> map (blokdeel), d = t - p
#           (blokdeel), dan per sample p + d * r -> doel; r = adc 1 (een buffer die niets kost: de ramp 0..1 zelf maakt een echte
#           ramp-node met y += stap, hier telt alleen het rekenwerk per sample, * en +)
#   ccost:  N x (lfo -> map), een keer per blok met process(1): wat de c-rate-lfo en -map zelf per blok kosten
N_VOICE = 8


def krate(target, mode):
    g = Graph()
    a = g.add_node("adc", [0], (0, 0))
    r = g.add_node("adc", [1], (100, 0))
    knobs = []
    for i in range(N_VOICE):
        x = 200 * i
        lo, hi = (200.0, 5000.0) if target == "ladder" else (0.0, 1.0)
        if mode == "cramp":
            kt = g.add_node("knob", [0.0, 1.0], (x, 40))
            kp = g.add_node("knob", [0.0, 1.0], (x + 60, 40))
            knobs += [kt, kp]
            mt = g.add_node("map", [0.0, 1.0, lo, hi], (x, 80))
            mp = g.add_node("map", [0.0, 1.0, lo, hi], (x + 60, 80))
            g.connect(kt, mt, 0); g.connect(kp, mp, 0)
            d = g.add_node("-", [], (x, 100))
            g.connect(mt, d, 0); g.connect(mp, d, 1)
            mul = g.add_node("*", [], (x, 120))
            g.connect(d, mul, 0); g.connect(r, mul, 1)
            mod = g.add_node("+", [], (x, 140))
            g.connect(mul, mod, 0); g.connect(mp, mod, 1)
            t = g.add_node("dsy.ladder" if target == "ladder" else "*", [], (x, 160))
            g.connect(a, t, 0)
            g.connect(mod, t, 1)
            g.connect(t, g.add_node("dac", [i], (x, 200)), 0)
            continue
        if mode in ("audio", "ccost"):
            src = g.add_node("lfo", [0.5 + 0.1 * i], (x, 40))
        else:
            src = g.add_node("knob", [0.0, 1.0], (x, 40))
            knobs.append(src)
        m = g.add_node("map", [0.0, 1.0, lo, hi], (x, 80))
        g.connect(src, m, 0)
        mod = m
        if mode == "csmooth":
            mod = g.add_node("slide", [48.0, 48.0], (x, 120))
            g.connect(m, mod, 0)
        if mode == "ccost":
            g.connect(mod, g.add_node("dac", [i], (x, 200)), 0)
            continue
        t = g.add_node("dsy.ladder" if target == "ladder" else "*", [], (x, 160))
        g.connect(a, t, 0)
        g.connect(mod, t, 1)
        g.connect(t, g.add_node("dac", [i], (x, 200)), 0)
    return g, knobs


def main():
    pong = get_pong()
    if "--krate" in sys.argv:
        out_krate(pong)
        return
    if "--seq" in sys.argv:
        out_seq(pong)
        return
    if "--ops" in sys.argv:
        patches = [(f"op {k}", op_chain(k, a)) for k, a in OPS]
        sizes = [48]
    else:
        sizes = [48, 4, 1]
    patches = patches if "--ops" in sys.argv else [
        ("add100", chain("+", N_ADD, [0.001])),
        ("phasor100", chain("phasor", N_PHASOR, [])),
        ("ladder24", chain("dsy.ladder", N_LADDER, [])),
        ("echo20", echo(20, 4800)),
        ("ks", ks(109)),
        ("fb20blk", fb(20, True)),
        ("fb20", fb(20, False)),
    ]
    pj = os.path.join(HERE, "patch.direk")
    if os.path.exists(pj):
        if "--ops" not in sys.argv:
            patches.append(("patch", Graph.from_dict(patchfile.read(pj))))
    out = ["// gegenereerd door gen_patches.py: frames voor graph.feed(), per patch", "#pragma once", "#include <stdint.h>", ""]
    table = []
    # elke patch twee keer: met blokken, en als een groot eiland (_isl: de compiler zonder tmp-ops, alles per sample)
    patches = [(n + sfx, g, isl) for n, g in patches for sfx, isl in (("", False), ("_isl", True))]
    for name, g, isl in patches:
        dev = Device(); dev.configure(pong)
        if isl:
            dev.supported -= {TMP_GET["id"], TMP_PUT["id"], ZS["id"]}
        c = dev.compile(g)
        data = b"".join(dev.frames(c))
        cname = "".join(ch if ch.isalnum() else f"_{ord(ch)}" for ch in name)
        out.append(f"static const uint8_t k_{cname}[] = {{")
        for i in range(0, len(data), 24):
            out.append("  " + ", ".join(str(x) for x in data[i:i + 24]) + ",")
        out.append("};")
        table.append(f'  {{"{name}", k_{cname}, sizeof k_{cname}, {len(c.offsets)}, {{0}}, 0, 0, -1, 0, 0}},')
        print(f"{name}: {len(data)} bytes, {len(c.offsets)} instructies, programma {len(c.program)} bytes")
    write_h(out, table, sizes)


HDR = ("struct BenchPatch { const char* name; const uint8_t* data; uint32_t len; uint32_t ninstr;"
       " uint16_t knobs[16]; uint8_t nknob; uint8_t once; int16_t probe; uint8_t pairs; uint16_t pulse; };")


def write_h(out, table, sizes):
    out += ["", HDR, "static const BenchPatch kPatches[] = {"] + table + ["};",
            f"static const int kSizes[] = {{{', '.join(map(str, sizes))}}};", ""]
    open(os.path.join(HERE, "patches.h"), "w").write("\n".join(out))


def out_krate(pong):
    out = ["// gegenereerd door gen_patches.py --krate", "#pragma once", "#include <stdint.h>", ""]
    table = []
    for target in ("ladder", "vca"):
        for mode in ("audio", "csmooth", "cramp", "cstep", "ccost"):
            if mode == "ccost" and target == "vca":
                continue
            g, knobs = krate(target, mode)
            dev = Device(); dev.configure(pong)
            c = dev.compile(g)
            data = b"".join(dev.frames(c))
            name = "ccost" if mode == "ccost" else f"{target}_{mode}"
            kc = [c.out_cell[u] for u in knobs]
            # probe: de uitgangscel van de eerste map (om te zien dat de knob echt doorkomt)
            maps = [u for u, n in g.nodes.items() if LOOKUP_NAME(n["type"]) == "map"]
            probe = c.out_cell[min(maps)] if maps else -1
            out.append(f"static const uint8_t k_{name}[] = {{")
            for i in range(0, len(data), 24):
                out.append("  " + ", ".join(str(x) for x in data[i:i + 24]) + ",")
            out.append("};")
            ks = ", ".join(map(str, kc + [0] * (16 - len(kc))))
            table.append(f'  {{"{name}", k_{name}, sizeof k_{name}, {len(c.offsets)}, {{{ks}}}, {len(kc)}, '
                         f'{1 if mode == "ccost" else 0}, {probe}, {1 if mode == "cramp" else 0}, 0}},')
            print(f"{name}: {len(c.offsets)} instructies (blokdeel {c.ctrl_len} bytes), knobs {kc}, probe {probe}")
    write_h(out, table, [48])


# --seq: seq_metro.direk (de sequencer van 2026-12-19, vaste testpatch: de box-nummers hieronder horen erbij)
# zoals hij is, tegenover dezelfde patch met de metro (subpatcher: phasor, alles erachter per
# sample) vervangen door een knob die de bench in tempo aan en uit zet (een block-rate metro: de keten erachter gaat naar het
# blokdeel), plus wat die metro zelf een keer per blok kost (alleen nrpn -> * -> map -> metro, process(1))
SEQ_METRO, SEQ_COUNTER, SEQ_PERIOD = 202, 203, 20     # periode in blokken (bench: eerste helft hoog)
SEQ_EVENT = {"counter", "sah", "latch", "mc.==", "mc.split", "midi.sysexout"}


def out_seq(pong):
    out = ["// gegenereerd door gen_patches.py --seq", "#pragma once", "#include <stdint.h>", ""]
    table = []
    path = os.path.join(HERE, "seq_metro.direk")
    for mode in ("audio", "block", "forced", "metro"):
        g = Graph.from_dict(patchfile.read(path))
        knobs, pulse, once = [], 0, 0
        if mode == "block":
            outs = [l for l in g.links if l[0] == SEQ_METRO]
            k = g.add_node("knob", [0.0, 1.0], (0, 0))
            g.remove_node(SEQ_METRO)
            for l in outs:
                g.connect(k, l[1], l[2])
            knobs, pulse = [k], SEQ_PERIOD
        elif mode == "forced":                     # de metro-subpatch met de hand block-rate (rate "block"): echte compiler, geen nabootsing
            g.nodes[SEQ_METRO]["rate"] = "block"
        elif mode == "metro":
            keep = {56, 68, 59, SEQ_METRO}
            for u in list(g.nodes):
                if u not in keep:
                    g.remove_node(u)
            g.connect(SEQ_METRO, g.add_node("dac", [0], (0, 0)), 0)
            once = 1
        dev = Device(); dev.configure(pong)
        # block: de compiler zet ook de nodes met toestand die op gebeurtenissen reageren in het blokdeel (nagebootst: hun ingangen
        # veranderen dan alleen op een blokgrens, dus een keer per blok rekenen geeft hetzelfde)
        extra = SEQ_EVENT - CTRL_PURE if mode == "block" else set()
        CTRL_PURE.update(extra)
        try:
            c = dev.compile(g)
        finally:
            CTRL_PURE.difference_update(extra)
        data = b"".join(dev.frames(c))
        name = f"seq_{mode}"
        kc = [c.out_cell[u] for u in knobs]
        probe = c.out_cell.get(SEQ_COUNTER, c.out_cell.get(SEQ_METRO, -1))
        out.append(f"static const uint8_t k_{name}[] = {{")
        for i in range(0, len(data), 24):
            out.append("  " + ", ".join(str(x) for x in data[i:i + 24]) + ",")
        out.append("};")
        ks = ", ".join(map(str, kc + [0] * (16 - len(kc))))
        table.append(f'  {{"{name}", k_{name}, sizeof k_{name}, {len(c.offsets)}, {{{ks}}}, {len(kc)}, {once}, {probe}, 0, {pulse}}},')
        print(f"{name}: {len(c.offsets)} instructies (blokdeel {c.ctrl_len} bytes), knobs {kc}, probe {probe}")
    write_h(out, table, [48])


def LOOKUP_NAME(type_id):
    for k, v in LOOKUP.items():
        if v["id"] == type_id:
            return v["name"]


if __name__ == "__main__":
    main()
