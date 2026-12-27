"""Het touchscreen (editor/touch.py): adressen, layout, terugmelding tegen de echte kern, opslaan en versturen.
Draaien: python3 test/test_touch.py (g++ voor de kern op de PC)"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "editor"), str(ROOT / "test")]

import patchfile  # noqa: E402
import protocol as proto  # noqa: E402
import touch  # noqa: E402
from canvas import Canvas  # noqa: E402
from compiler import Device, Graph, flatten, pack_patch, patch_offset, unpack_patch  # noqa: E402
from sim7 import Harness7  # noqa: E402

failed = 0


def check(name, cond, info=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {info}"))
    failed += not cond


class Daisy:
    """De kern met een patch erop; run() geeft de terugmeldingen [(nummer, 0..16383)]."""
    def __init__(self, g):
        self.g, self.h, self.dev = g, Harness7(), Device()
        self.c = self.dev.compile(g)
        self.h.send_all(self.dev.frames(self.c))

    def run(self, ms=5):
        got, num, hi = [], 0, None
        for _ in range(ms):
            self.h.run(48)
            self.h.cmd("MOUT")
            for st, a, v in self.h.midi_out:
                if st != 0xBF:
                    continue
                if a == 99:
                    num = v << 7
                elif a == 98:
                    num |= v
                elif a == 6:
                    hi = v
                elif a == 38 and hi is not None:
                    got.append((num, hi << 7 | v))
                    hi = None
            self.h.midi_out.clear()
        return got

    def nrpn(self, num, v):
        for a, b in ((99, num >> 7), (98, num & 127), (6, v >> 7), (38, v & 127)):
            self.h.cmd(f"MIDI 191 {a} {b}")

    def cc(self, num, v):
        self.h.cmd(f"MIDI 191 {num} {v}")

    def value(self, u):
        return self.h.cells[self.c.out_cell[u]]


def patch():
    g = Graph()
    u = {"s": g.add_node("slider", [0, 10], (0, 0)), "k": g.add_node("knob", [-1, 1], (60, 0)), "n": g.add_node("num", [], (120, 0)),
         "t": g.add_node("toggle", [], (200, 0)), "t2": g.add_node("toggle", [5, 9], (240, 0)), "st": g.add_node("toggle", [0, 5, 7], (280, 0)),
         "tr": g.add_node("trigger", [], (320, 0)), "g": g.add_node("knobs", [2, 3, 0, 4], (0, 200)), "gt": g.add_node("toggles", [2, 2], (300, 200)),
         "gr": g.add_node("triggers", [1, 2], (400, 200))}
    lfo = g.add_node("lfo", [1.0], (500, 0))
    u["lv"] = g.add_node("slider", [-1, 1], (500, 60))
    g.connect(lfo, u["lv"], 0)
    return g, u


def items(lay):
    return [i for p in lay["pages"] for i in p["items"]]


# ---- adressen ----
g, u = patch()
before = patchfile.dumps(g.to_dict())
touch.assign(g)
N = {k: g.nodes[v].get("fb") for k, v in u.items()}
nums = [n for k, v in u.items() if N[k] is not None for n in range(N[k], N[k] + {"g": 6, "gt": 4}.get(k, 1))]
check("elke waarde een eigen nummer, triggers geen", len(set(nums)) == len(nums) == 17 and N["tr"] is None and N["gr"] is None, N)
check("een statusbalk stuurt niets", g.nodes[u["lv"]].get("learn") is None and N["lv"] is not None)
notes = [n["learn"]["num"] for n in [g.nodes[u["t"]], g.nodes[u["t2"]], g.nodes[u["tr"]]] + g.nodes[u["gt"]]["cells"] + g.nodes[u["gr"]]["cells"]]
check("toggles en triggers elk een eigen noot", len(set(notes)) == 9, notes)
once = patchfile.dumps(g.to_dict())
touch.assign(g)
check("nog een keer toewijzen verandert niets", patchfile.dumps(g.to_dict()) == once)
check("heen en terug door het bestand", patchfile.dumps(Graph.from_dict(patchfile.loads(once)).to_dict()) == once)
cv = Canvas(g)
check("een automatisch adres verandert de maat van de box niet", cv.learn_tag(u["s"]) == "" and not cv.is_learned(u["s"]))

# ---- layout ----
lay, warn = touch.layout(g, "proef")
its = items(lay)
check("alles staat in de layout", len(its) == 7 + 6 + 4 + 2 + 1, len(its))
check("binnen het scherm, onder de balk", all(i["x"] >= 0 and i["y"] >= lay["tab"] and i["x"] + i["w"] <= 800 and i["y"] + i["h"] <= 480 for i in its))
check("niets overlapt", not any(a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]
                                for k, a in enumerate(its) for b in its[k + 1:]))
check("een toggle met standen is een keuze, geen slider", [i["states"] for i in its if i["t"] == "steps"] == [[0, 5, 7]])
check("layout is gewone JSON", json.loads(touch.dumps(lay)) == lay)

# ---- terugmelding en bediening tegen de kern ----
d = Daisy(g)
boot = dict(d.run(20))
check("na het laden meldt elke losse box zich", all(N[k] in boot for k in ("s", "k", "n", "t", "t2", "st", "lv")), boot)
check("daarna is het stil (op de statusbalk na)", {n for n, _ in d.run(300)} <= {N["lv"]})
d.nrpn(N["s"], 8192)
got = dict(d.run())
check("slider: van het scherm naar de Daisy en terug", abs(d.value(u["s"]) - 5) < 0.01 and got.get(N["s"]) == 8192, (d.value(u["s"]), got))
d.nrpn(N["k"], 16383)
check("knob -1..1: hoogste stand", dict(d.run()).get(N["k"]) == 16383 and d.value(u["k"]) == 1)
d.nrpn(N["n"], 300)
check("num zonder grenzen: ruw getal", dict(d.run()).get(N["n"]) == 300 and d.value(u["n"]) == 300)
for k, off, on in (("t", 0, 1), ("t2", 5, 9)):
    lr = g.nodes[u[k]]["learn"]
    a = d.value(u[k])
    d.h.cmd(f"MIDI {143 + lr['ch']} {lr['num']} 100")
    got = dict(d.run())
    d.h.cmd(f"MIDI {127 + lr['ch']} {lr['num']} 0")
    check(f"toggle {off}/{on}: noot zet hem om", (a, d.value(u[k])) == (off, on) and got.get(N[k]) == 16383 and not [x for x in d.run() if x[0] == N[k]], got)
d.nrpn(N["st"], int(16383 * 1.5 / 3))
got = dict(d.run())
check("standen: de middelste", d.value(u["st"]) == 5 and abs(got.get(N["st"], 0) / 16383 * 7 - 5) < 0.01, got)
d.nrpn(N["g"] + 4, 16383)
check("matrix: de cel meldt zich op zijn eigen nummer", (N["g"] + 4, 16383) in d.run())
d.h.send_all([proto.msg_mem_write(d.c.out_cell[u["s"]], [2.5], True)])
check("een wijziging in de editor komt op het scherm", dict(d.run()).get(N["s"]) == round(0.25 * 16383))
d.cc(118, 127)
seven = d.run(30)
d.cc(118, 0)
full = dict(d.run(40))
check("opnieuw opvragen: elke losse box precies zijn stand", full.get(N["s"]) == round(0.25 * 16383) and full.get(N["k"]) == 16383 and full.get(N["n"]) == 300
      and full.get(N["t"]) == 16383, full)
check("de tussenstap (7 bit) telt niet mee", not [x for x in seven if x[0] != N["lv"]], seven)
d.cc(119, 127)
d.run()
scan = {}
for k in range(6):
    d.cc(119, k)
    scan.update(d.run(3))
check("elke cel van elke matrix is op te vragen", all(scan.get(N["g"] + k) == (16383 if k == 4 else 0) for k in range(6)) and all(N["gt"] + k in scan for k in range(4)), scan)
check("alleen eigen nummers", set(scan) <= set(nums), set(scan) - set(nums))
rate = [x for x in d.run(1000) if x[0] == N["lv"]]
check("een statusbalk meldt zich hoogstens ~25 keer per seconde", 15 <= len(rate) <= 30, len(rate))
d.h.close()

# ---- subpatches, pagina's, kopieen, loops ----
g2 = Graph.from_dict(patchfile.loads(json.dumps({"format": "direk", "version": 6, "nodes": [
    {"id": 1, "type": "patcher", "args": ["touch.synth"], "pos": [0, 100]}, {"id": 2, "type": "patcher", "args": ["touch.mix"], "pos": [0, 0]},
    {"id": 3, "type": "slider", "pos": [300, 0]}, {"id": 4, "type": "patcher", "args": ["touch.mix"], "pos": [0, 200]}],
    "wires": [], "subs": {
        "touch.synth": {"nodes": [{"id": 1, "type": "knob", "args": [0, 1], "pos": [0, 40]}, {"id": 2, "type": "comment", "args": ["toon"], "pos": [0, 0]}], "wires": []},
        "touch.mix": {"nodes": [{"id": 1, "type": "slider", "args": [0, 1], "pos": [0, 0]}], "wires": []}}})))
touch.assign(g2)
lay2 = touch.layout(g2)[0]
check("pagina's van boven naar onder", [p["name"] for p in lay2["pages"]] == ["mix", "synth", "mix"], [p["name"] for p in lay2["pages"]])
check("commentaar is tekst op de pagina", [i["s"] for i in items(lay2) if i["t"] == "text"] == ["toon"])
check("bediening buiten de pagina's doet niet mee", g2.nodes[3].get("fb") is None and g2.nodes[3].get("learn") is None)
fbs = [i["rx"] for i in items(lay2) if "rx" in i]
check("twee boxes van dezelfde subpatch: eigen nummers", len(set(fbs)) == 3, fbs)
back = Graph.from_dict(patchfile.loads(patchfile.dumps(g2.to_dict())))
check("... die in het bestand blijven", touch.layout(back)[0] == lay2)
d2 = Daisy(g2)
d2.run(20)
d2.nrpn(fbs[0], 16383)
check("bediening in een subpatch: heen en terug", d2.run() == [(fbs[0], 16383)])
d2.h.close()
gl = Graph()
loop = gl.add_node("loop", ["i", 0, 3], (0, 0))
s = gl.nodes[loop]["sub"].add_node("slider", [0, 1], (0, 100))
touch.assign(gl)
d3 = Daisy(gl)
check("bediening in een loop meldt zich een keer", len(d3.run(10)) == 1)
d3.h.close()

# ---- eigen MIDI-learn blijft ----
g4 = Graph()
a, b = g4.add_node("slider", [0, 1], (0, 0)), g4.add_node("slider", [0, 1], (50, 0))
g4.nodes[a]["learn"] = {"kind": "cc", "ch": 2, "num": 74}
g4.nodes[b]["learn"] = {"kind": "nrpn", "ch": 16, "num": touch.FIRST_NRPN}
touch.assign(g4)
tx = [i["tx"] for i in items(touch.layout(g4)[0])]
check("een eigen koppeling blijft, en zijn nummer wordt niet hergebruikt", tx == [["cc", 2, 74], ["nrpn", 16, touch.FIRST_NRPN]]
      and touch.FIRST_NRPN not in (g4.nodes[a]["fb"], g4.nodes[b]["fb"]), tx)
touch.clear(g4)
check("weghalen laat alleen de eigen koppeling staan", g4.nodes[a]["learn"]["num"] == 74 and "fb" not in g4.nodes[a] and "learn" in g4.nodes[b])
touch.clear(g)
check("weghalen geeft de oorspronkelijke patch terug", patchfile.dumps(g.to_dict()) == before)
gc = Graph()
gc.add_node("slider", [0, 1], (0, 0))
touch.assign(gc)
n0 = dict(gc.nodes[1])
gc.add_node("slider", [0, 1], (50, 0))
gc.nodes[2].update(learn=dict(n0["learn"]), fb=n0["fb"])
touch.assign(gc)
check("een gekopieerde box krijgt een eigen adres", gc.nodes[1]["fb"] == n0["fb"] != gc.nodes[2]["fb"] == gc.nodes[2]["learn"]["num"])

# ---- terughalen uit de Daisy ----
g5, u5 = patch()
touch.assign(g5)
dev = Device()
c = dev.compile(g5)
cells = [0.0] * dev.cells
for at, raw in c.writes:
    cells[at] = raw
meta = bytearray(dev.meta_bytes)
pk = pack_patch(g5, c, dev._s.bufs)
meta[patch_offset(len(meta)):patch_offset(len(meta)) + len(pk)] = pk
dev2 = Device()
try:
    dev2.adopt(len(c.program), c.watch_n, c.program, cells, bytes(meta), c.ctrl_len)
    rec = dev2.recall(unpack_patch(bytes(meta)), c.program, cells)
    same = touch.layout(rec)[0] == touch.layout(g5)[0] and len(rec.nodes) == len(g5.nodes) and dev2.compile(rec, dry=True).program == c.program
except Exception as e:                                     # noqa: BLE001
    same = repr(e)
check("de patch komt compleet terug uit de Daisy, met adressen en zonder extra boxes", same is True, same)

# ---- fouten ----
big = Graph()
for k in range(4):
    big.add_node("knobs", [8, 8], (k * 400, 0))
try:
    touch.assign(big)
    err = ""
except touch.TouchError as e:
    err = str(e)
check("te veel bediening: een duidelijke melding", "hoogstens 240" in err, err)
try:
    touch.layout(Graph())
    err = ""
except touch.TouchError as e:
    err = str(e)
check("lege patch: een duidelijke melding", "geen bediening" in err)
plain = Graph()
plain.add_node("slider", [0, 1], (0, 0))
check("zonder touchscreen verandert er niets aan de platte graph", flatten(plain)[0] is plain)


# ---- momentary: vasthouden op het scherm ----
g = Graph()
mom, moms, out = g.add_node("momentary", [], (0, 0)), g.add_node("momentaries", [1, 2], (60, 0)), g.add_node("dac", [], (0, 100))
g.connect(mom, out, 0)
touch.assign(g)
its = items(touch.layout(g)[0])
check("momentary en momentaries: drukknoppen met een noot, zonder terugmelding", [i["t"] for i in its] == ["trigger"] * 3
      and all(i["tx"][0] == "note" and "rx" not in i and "v" not in i for i in its), its)
d, seen = Daisy(g), []
d.run()                                                    # een noot in het allereerste blok na het laden telt niet
for status in (0x9F, None, 0x8F):                          # noot aan, vasthouden, noot uit
    if status:
        d.h.cmd(f"MIDI {status} {its[0]['tx'][2]} 100")
    d.run(20)
    seen.append(d.value(mom))
check("aan zolang je vinger erop ligt, daarna uit", seen == [1.0, 1.0, 0.0], seen)
d.h.close()


# ---- de layout in de Daisy ----
sys.path.append(str(ROOT / "touch"))
import sim  # noqa: E402
import winmidi  # noqa: E402

g, u = patch()
touch.assign(g)
lay = touch.layout(g, "proef")[0]
dev = Device()
c = dev.compile(g)
raw = proto.FrameParser().feed(b"".join(sim.meta_frames(dev, c, g, "proef")))
meta = bytearray(dev.meta_bytes)
for _, pl in raw:
    off = int.from_bytes(pl[:2], "little")
    meta[off:off + len(pl) - 2] = pl[2:]
bare = touch.find_in_meta(meta)
check("de layout staat achter de patch, zonder standen", bare is not None and [dict(i, v=0) for i in items(bare)] == [dict(i, v=0) for i in items(lay)]
      and not any("v" in i for i in items(bare)))
check("... en de patch zelf is nog te lezen", unpack_patch(bytes(meta)) is not None)
g.nodes[u["s"]]["val"] = 7.5
check("een andere stand geeft dezelfde layout", touch.pack(touch.layout(g, "proef")[0]) == touch.pack(lay))
check("past hij niet, dan blijft de meta zoals hij was", not touch.add_to_meta(meta, bytes(len(meta))) and touch.find_in_meta(meta) == bare)
alone = bytearray(dev.meta_bytes)
check("zonder patch staat hij op diens plek", touch.add_to_meta(alone, touch.pack(lay)) and touch.find_in_meta(alone) == bare and unpack_patch(bytes(alone)) is None)
broken = bytearray(meta)
broken[broken.rindex(touch.LAYOUT_MAGIC) + 20] ^= 1
check("een kapotte layout wordt niet gelezen", touch.find_in_meta(broken) is None)
check("linked: alleen een patch met adressen", touch.linked(g) and touch.clear(g) and not touch.linked(g))

h = Harness7()
h.send_all([proto.msg_meta_write(o, bytes(meta[o:o + 64])) for o in range(0, len(meta), 64)])


def sysex(raw):
    """Stuurt ruwe MIDI-bytes; geeft de sysex-antwoorden."""
    h.sysex_out.clear()
    h.cmd("MIDIRAW " + bytes(raw).hex())
    h.cmd("SXOUT")
    return [bytes(m) for m in h.sysex_out]


def ask(off, n):
    return sysex([0xF0, 0x7D, 0x44, 1, off >> 14, off >> 7 & 127, off & 127, n, 0xF7])


def unpack7(m, off, n):
    """De bytes uit een antwoord, of None als de kop niet klopt."""
    if m[:8] != bytes([0xF0, 0x7D, 0x44, 2, off >> 14, off >> 7 & 127, off & 127, n]) or m[-1] != 0xF7 or any(b & 0x80 for b in m[1:-1]):
        return None
    d = m[8:-1]
    return bytes(d[8 * (k // 7) + 1 + k % 7] | (d[8 * (k // 7)] >> k % 7 & 1) << 7 for k in range(n))


back = bytearray()
for off in range(0, len(meta), 56):
    r = ask(off, 56)
    back += (unpack7(r[0], off, 56) or b"") if len(r) == 1 else b""
check("de kern geeft de hele meta-ruimte terug, in stukken", back[:len(meta)] == meta and not any(back[len(meta):]), len(back))
check("... ook met andere lengtes", all(unpack7(ask(8192, n)[0], 8192, n) == meta[8192:8192 + n] for n in range(1, 57)))
check("een onbekende of kapotte sysex: geen antwoord", not any(sysex(m) for m in (
    [0xF0, 0x7D, 0x44, 1, 0, 64, 0, 0, 0xF7], [0xF0, 0x7D, 0x44, 1, 0, 64, 0, 57, 0xF7], [0xF0, 0x7D, 0x44, 1, 0, 64, 0, 0xF7],
    [0xF0, 0x7D, 0x44, 1, 0, 64, 0, 12, 1, 0xF7], [0xF0, 0x7E, 0x44, 1, 0, 64, 0, 12, 0xF7], [0xF0, 0x7D, 0x44, 2, 0, 64, 0, 12, 0xF7],
    [0xF0, 0x7D, 0x44, 1, 0, 64, 0, 12, 0x90, 60, 100], [0x7D, 0x44, 1, 0, 64, 0, 12, 0xF7])))
check("clock midden in het verzoek mag", len(sysex([0xF0, 0x7D, 0xF8, 0x44, 1, 0, 64, 0, 12, 0xF8, 0xF7])) == 1)
js = (ROOT / "touch" / "panel.js").read_text(encoding="utf-8")
check("het scherm zoekt op de plek waar de editor hem zet", f"META_PATCH = {patch_offset(dev.meta_bytes)}, META_END = {dev.meta_bytes};" in js)
check("elk verzoek krijgt een antwoord", not sysex([]) and len(ask(8192, 12)) == 1 and not sysex([]))
h.close()
check("sysex gaat heel door de Windows-poort", winmidi.split(bytes.fromhex("f07d440120000cf7b06305904064"))
      == [bytes.fromhex("f07d440120000cf7"), bytes.fromhex("b06305"), bytes.fromhex("904064")])


# ---- versturen ----
class Pipe:
    """Een seriele poort met het scherm erachter; `spoil` verknoeit een byte in frame nummer zoveel."""
    def __init__(self, rx, spoil=None):
        self.rx, self.back, self.spoil, self.k = rx, b"", spoil, 0

    def write(self, data):
        self.k += 1
        if self.k == self.spoil:
            data = data[:5] + bytes([data[5] ^ 1 or 2]) + data[6:]
        self.back += self.rx.feed(data)

    def read(self, n):
        out, self.back = self.back[:n], self.back[n:]
        return out


got = []
up = touch.Uploader(Pipe(touch.Receiver(got.append)))
check("het scherm meldt zijn maat", up.hello() == (1, 800, 480, 65536))
up.send(touch.dumps(lay))
check("de layout komt heel aan", got == [lay])
up = touch.Uploader(Pipe(touch.Receiver(got.append, cap=100)))
try:
    up.send(touch.dumps(lay))
    err = ""
except touch.TouchError as e:
    err = str(e)
check("te groot voor het scherm", "te groot" in err and len(got) == 1, err)
rx = touch.Receiver(got.append)
rx.feed(proto.encode_frame(touch.BEGIN, (5).to_bytes(4, "little") + (1).to_bytes(4, "little")))
rx.feed(proto.encode_frame(touch.DATA, bytes(4) + b"hallo"))
bad = proto.FrameParser().feed(rx.feed(proto.encode_frame(touch.END, b"")))
check("verkeerd controlegetal: geweigerd", bad == [(touch.ACK, bytes([touch.END, 3]))] and len(got) == 1, bad)
h = Harness7()
h.send(proto.encode_frame(touch.HELLO))
check("een Daisy op de verkeerde poort weigert het bericht", bool(h.errors()) and not h.of("PONG"))
h.close()

print("\n" + ("ALLES OK" if failed == 0 else f"{failed} TEST(S) GEFAALD"))
sys.exit(1 if failed else 0)
