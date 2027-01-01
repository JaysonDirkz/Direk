"""Het bestandsformaat (editor/patchfile.py): heen en terug zonder verlies, duidelijke fouten; en de omzetter van de oude
formaten (tools/convert_patches.py). Zonder GUI: python3 test/test_patchfile.py"""
import json
import os
import random
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "editor"))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import convert_patches  # noqa: E402
import patchfile as pf  # noqa: E402
from boxtext import expr_graph  # noqa: E402
from canvas import Canvas  # noqa: E402
from compiler import Device, Graph, GraphError, TYPES, flatten  # noqa: E402

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))
    if not cond:
        failed += 1


def plain(d):
    return json.loads(json.dumps(d))                    # tuples worden lijsten


def same(d):
    """Geeft lezen van wat geschreven is precies dezelfde dict (nummers, volgorde, waarden)?"""
    back = pf.loads(pf.dumps(d))
    return back == plain(d) and Graph.from_dict(back).to_dict() == Graph.from_dict(plain(d)).to_dict()


def program(g):
    try:
        return Device().compile(g).program
    except GraphError as e:
        return str(e)


def make(cv, text, x, y):
    cv.new_box(x, y)
    if not cv.commit_edit(text):
        raise AssertionError(f"{text}: {cv.msg}")
    return max(cv.graph.nodes)


# ---- een patch met van alles --------------------------------------------------------------------------------------------
cv = Canvas()
a = make(cv, "adc 1", 10, 20)
e1, e2 = make(cv, "echo wrap(in(0), , 100) * 0.5", 10, 80), None
e2 = make(cv, "echo", 200, 80)
cv.enter(e1); kb = make(cv, "knob", 300, 40); cv.leave()        # een knob erin: elke echo heeft zijn eigen stand
x = make(cv, "wrap(change() + 1, , 3)", 10, 140)
k = make(cv, "knob 0 2", 200, 0)
c = make(cv, "// één, \"twee\"; $1", 300, 0)
d = make(cv, "dac 1", 10, 200)
g = cv.graph
g.connect(a, e1, 0); g.connect(e1, x, 0); g.connect(k, x, 1); g.connect(x, d, 0); g.connect(x, e2, 0)
g.nodes[e1]["sub"].nodes[kb]["val"] = 0.25
g.nodes[e2]["sub"].nodes[kb].update(val=0.75, learn={"kind": "cc", "ch": 3, "num": 74})
g.nodes[k].update(val=0.1 + 0.2, w=61.5, h=70.0, pos=(200.3, 0.1))
g.nodes[d]["rate"] = "sample"; g.nodes[d]["flip"] = True
g.nodes[e1]["synced"] = "abc"
full = dict(g.to_dict(), update_hz=25)
text = pf.dumps(full)
f = json.loads(text)
check("heen en terug: precies dezelfde patch (ook 0.1 + 0.2 en halve pixels)", same(full))
check("het bord staat vooraan, en alleen als het er is", pf.dumps(dict(full, board="seed")).startswith('{"format": "direk", "version": 7, "board": "seed", "update_hz": 25,\n') and same(dict(full, board="seed")) and "board" not in f)
check("een bord dat geen naam is telt niet", "board" not in pf.loads(json.dumps(dict(f, board=5))) and "board" not in pf.loads(json.dumps(dict(f, board=""))))
check("vooraan staat wat het is", text.startswith('{"format": "direk", "version": 7, "update_hz": 25,\n'), text[:80])
lines = text.splitlines()
check("een box en een draad per regel", sum('"id": ' in ln for ln in lines) == text.count('"id": ')
      and f"  [{x}, 0, {d}, 0]," in lines, text)
check("de inhoud van echo staat er een keer in", list(f["subs"]) == ["echo"] and text.count('"sub"') == 0 and text.count("100") == 1, text)
box = {n["id"]: n for n in f["nodes"]}
check("... de standen per box", box[e1]["state"] == {str(kb): {"val": 0.25}}
      and box[e2]["state"] == {str(kb): {"val": 0.75, "learn": {"kind": "cc", "ch": 3, "num": 74}}}, (box[e1], box[e2]))
check("een expressiebox: alleen zijn tekst", box[x] == {"id": x, "type": "expr", "args": [g.nodes[x]["args"][0]], "pos": box[x]["pos"]}, box[x])
check("hele getallen zonder .0, tekst leesbaar", box[a]["args"] == [1] and "één" in text)
check("Direk-namen, los van de namen op het scherm", box[a]["type"] == "audio.in")
moved = plain(full); next(n for n in moved["nodes"] if n["uid"] == k)["pos"] = [5.0, 5.0]
check("een box verplaatsen verandert een regel", sum(p != q for p, q in zip(lines, pf.dumps(moved).splitlines())) == 1)
check("herhaald schrijven geeft dezelfde tekst", pf.dumps(pf.loads(text)) == text)
check("opslaan verandert de patch in de editor niet", dict(g.to_dict(), update_hz=25) == full)

# ---- wat niet uit subs of tekst volgt blijft bewaard --------------------------------------------------------------------
odd = Graph.from_dict(plain(g.to_dict()))
odd.nodes[e2]["sub"].add_node("neg", [], (0, 0))
check("twee subpatches met dezelfde naam en andere inhoud: allebei bewaard", same(odd.to_dict()) and '"sub"' in pf.dumps(odd.to_dict()))
odd = Graph.from_dict(plain(g.to_dict()))
next(n for n in odd.nodes[x]["sub"].nodes.values() if n["args"])["args"] = [9.0]
check("een expressiebox die niet bij zijn tekst past: zijn inhoud blijft", same(odd.to_dict()) and '"sub"' in pf.dumps(odd.to_dict()))

# ---- loops, parameters, vertragingen, geneste subpatches ----------------------------------------------------------------
cv = Canvas()
lp = make(cv, "for i 0 3", 0, 100)
cv.enter(lp)
la = make(cv, "wrap(adc(i + 1) * (i + 1))", 0, 0); lo = make(cv, "out mix", 0, 100); li = make(cv, "in mix", 100, 0)
cv.leave()
pr = make(cv, "fb 0.5", 200, 0)
deep = make(cv, "buiten wrap(in(0), 0, tijd)", 200, 100)
cv.enter(deep); inner = make(cv, "binnen abs(in(0))", 200, 200); cv.enter(inner); ks = make(cv, "knob", 0, 300); cv.graph.nodes[ks]["val"] = 0.4
cv.leave(); cv.leave()
cv.graph.nodes[deep]["params"] = {"tijd": {"expr": "fb*4"}}
p = make(cv, "+", 400, 0); q = make(cv, "* 0.5", 400, 100); r = make(cv, "neg", 500, 100)
g = cv.graph
g.connect(p, q, 0); g.connect(q, p, 1); g.connect(p, r, 0); g.connect(deep, p, 0)
g.fixed_delays, g.block_delays = {(q, p, 1)}, {(p, r, 0)}
t = pf.dumps(g.to_dict())
check("loop, parameters, vertragingen, subpatch in subpatch: heen en terug", same(g.to_dict()), t)
check("vertraagde draden: achteraan in de draad", f'[{q}, 0, {p}, 1, "sample"]' in t and f'[{p}, 0, {r}, 0, "block"]' in t, t)
check("een loopvariabele in een expressie: geen inhoud nodig", '"wrap(adc(i + 1) * (i + 1))"' in t.replace("mul(", "") or t.count('"sub"') == 1, t)
check("stand diep in subpatches: pad van nummers", f'"state": {{"{inner}/{ks}": {{"val": 0.4}}}}' in t, t)
check("allebei de subpatches staan in subs", set(json.loads(t)["subs"]) == {"buiten", "binnen"})
check("lege patch", same(Graph().to_dict()))
for s in ("wrap(,, 100)\nchange(out(0))", "x * tijd + fb", "adc(i) * (i + 1)"):
    body = pf._expr_body(s)
    check(f"inhoud uit de tekst: {s!r}", body is not None and "nodes" in body)
check("namen: dezelfde inhoud, hoe de editor ze ook kende", pf._expr_body("adc(i) * k") == expr_graph("adc(i) * k", ["k", "i", "z"]).to_dict())

# ---- willekeurige patches ------------------------------------------------------------------------------------------------
rng, bad = random.Random(5), 0
kinds = [t for t in TYPES.values() if t["kind"] == "op" and not t.get("internal") and not t["strs"]]
for _ in range(150):
    g = Graph()
    us = [g.add_node(rng.choice(kinds)["name"], [], (rng.uniform(0, 900), rng.uniform(0, 900))) for _ in range(rng.randrange(1, 12))]
    if rng.random() < 0.5:
        s = Graph(); i = s.add_node("inlet", [0]); o = s.add_node("outlet", [0]); s.connect(i, o, 0)
        us += [g.add_node("patcher", ["s"], (0, 0)) for _ in range(2)]
        for u in us[-2:]:
            g.nodes[u]["sub"] = Graph.from_dict(s.to_dict())
    for _ in range(rng.randrange(0, 15)):
        b = rng.choice(us)
        n_in = len(TYPES[g.nodes[b]["type"]]["inputs"]) or 1
        try:
            g.connect(rng.choice(us), b, rng.randrange(n_in))
        except GraphError:
            pass
    for l in g.links:
        rng.random() < 0.1 and g.fixed_delays.add(l)
    g = Graph.from_dict(g.to_dict())
    g2 = Graph.from_dict(pf.loads(pf.dumps(g.to_dict())))
    bad += g2.to_dict() != g.to_dict() or program(g2) != program(g)
check("150 willekeurige patches: zelfde patch en zelfde programma", bad == 0, bad)

# ---- fouten: altijd een duidelijke melding, nooit iets anders ---------------------------------------------------------
def err(text):
    try:
        pf.loads(text)
    except pf.PatchFileError as e:
        return str(e)
    return None


base = '{"format": "direk", "version": 6, "nodes": [%s], "wires": [%s]}'
A, B = '{"id": 1, "type": "adc"}', '{"id": 2, "type": "dac"}'
for text_, want in (("", "not a Direk patch"), ("[]", "not a Direk patch"), ("{}", "not a Direk patch"),
                    ("#N canvas 0 50 450 300 12;", "convert_patches"), ('{"version": 2, "nodes": []}', "convert_patches"),
                    ('{"format": "direk", "version": 8}', "newer Direk"), ('{"format": "direk", "version": 5}', "convert_patches"), ('{"format": "direk", "version": 6}', "is missing"),
                    (base % ('{"id": 1, "type": "bestaatniet"}', ""), "does not exist"), (base % (A + "," + A, ""), "the same id"),
                    (base % (A, "[1, 0, 9, 0]"), "that is not there"), (base % (A + "," + B, '[1, 0, 2]'), "is invalid"),
                    (base % (A + "," + B, '[1, 0, 2, 0, "later"]'), "is invalid"),
                    (base % ('{"id": 1, "type": "adc", "pos": [1, "x"]}', ""), "pos"), (base % ('{"id": 1, "type": "adc", "args": [true]}', ""), "argument"),
                    (base % ('{"id": 1, "type": "adc", "args": [NaN]}', ""), "argument"),
                    (base % ('{"id": 1, "type": "patcher", "args": ["weg"]}', ""), "contents are missing"),
                    (base % ('{"id": 1, "type": "expr", "args": ["wrap("]}', ""), "cannot be read"),
                    ((base % ('{"id": 1, "type": "patcher", "args": ["s"]}', ""))[:-1]
                     + ', "subs": {"s": {"nodes": [{"id": 1, "type": "patcher", "args": ["s"]}], "wires": []}}}', "contains itself")):
    e = err(text_)
    check(f"fout: {want}: {text_[:70]}", e is not None and want in e, e)
other = 0
for _ in range(3000):                                    # een teken weg, verdubbeld of vervangen: gewoon te lezen of een PatchFileError
    i = rng.randrange(len(text))
    broken = text[:i] + rng.choice(("", text[i] * 2, rng.choice('0"[]{},:-xn'))) + text[i + 1:]
    try:
        d_ = pf.loads(broken)
    except pf.PatchFileError:
        continue
    except Exception as e:                               # noqa: BLE001
        other += 1
        print("   ", type(e).__name__, e)
        continue
    try:
        program(Graph.from_dict(d_))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, GraphError):
        pass                                             # vangt de editor bij het laden (ed_files.load)
check("3000 beschadigde bestanden: nooit een andere fout dan PatchFileError", other == 0, other)

# ---- op schijf ------------------------------------------------------------------------------------------------------------
tmp = tempfile.mkdtemp()
path = os.path.join(tmp, "a.direk")
pf.write(path, full)
check("schrijven en lezen", pf.read(path) == plain(full) and os.listdir(tmp) == ["a.direk"])
_replace = os.replace


def broken_replace(*_):
    raise OSError("schijf vol")


os.replace = broken_replace
try:
    pf.write(path, Graph().to_dict())
    check("schrijven mislukt: een fout", False)
except OSError:
    check("schrijven mislukt: het oude bestand blijft heel, geen resten", pf.read(path) == plain(full) and os.listdir(tmp) == ["a.direk"], os.listdir(tmp))
os.replace = _replace
with open(os.path.join(tmp, "bin.direk"), "wb") as fb:
    fb.write(b"\xff\xfe\x00")
try:
    pf.read(os.path.join(tmp, "bin.direk"))
    check("geen tekst: een PatchFileError", False)
except pf.PatchFileError:
    check("geen tekst: een PatchFileError", True)
check("with_ext", [pf.with_ext(v) for v in ("x", "x.pd", "m/x.json", "x.direk", "x.direk.direk", "a.b", ".direk", "")]
      == ["x.direk", "x.direk", os.path.join("m", "x.direk"), "x.direk", "x.direk", "a.b.direk", "patch.direk", "patch.direk"])

# ---- standen van een toggle --------------------------------------------------------------------------------------------
gs = Graph()
ts, ms, kn_ = gs.add_node("toggle", [0, 5, 7.5], (0, 100)), gs.add_node("toggles", [2, 2, 10, 20, 30], (100, 100)), gs.add_node("num", [], (0, 0))
gs.nodes[ts]["val"] = 2.0; gs.nodes[ms]["cells"] = [{}, {"val": 1.0}]; gs.connect(kn_, ts, 1); gs.connect(kn_, ms, 3)
ps = os.path.join(tmp, "standen.direk"); pf.write(ps, gs.to_dict()); g2_ = Graph.from_dict(pf.read(ps))
check("toggle en toggles met standen: bewaren en laden", Graph.to_dict(g2_)["nodes"] == gs.to_dict()["nodes"] and sorted(g2_.links) == sorted(gs.links), g2_.to_dict())

# ---- oude formaten omzetten --------------------------------------------------------------------------------------------
proj = os.path.join(tmp, "proj")
os.makedirs(os.path.join(proj, "subpatchers"))
old = os.path.join(proj, "oud.pd")
shutil.copy(os.path.join(HERE, "data", "oud.pd"), old)
with open(old, encoding="utf-8") as fb:
    old_text = fb.read()
ok, msg = convert_patches.convert(old)
new = os.path.join(proj, "oud.direk")
check("omzetten: <naam>.direk ernaast, het oude bestand blijft", ok and os.path.exists(new) and os.path.exists(old), msg)
nd = pf.read(new)
g = Graph.from_dict(nd)
by = {}
for n in g.nodes.values():
    by.setdefault(TYPES[n["type"]]["name"], []).append(n)
check("omzetten: snelheid, stand, learn, maat, rate", nd["update_hz"] == 25 and by["knob"][0]["val"] == 0.7 and by["knob"][0]["w"] == 60.0
      and by["knob"][0]["learn"] == {"kind": "cc", "ch": 3, "num": 74} and by["toggle"][0]["val"] == 1.0
      and [n.get("rate") for n in by["audio.out"]].count("sample") == 1)
check("omzetten: kanalen tellen weer vanaf 0", sorted(n["args"][0] for n in by["audio.out"]) == [0.0, 1.0, 2.0, 3.0], by["audio.out"])
check("omzetten: vertraagde draden", len(g.fixed_delays) == 1 and len(g.block_delays) == 1)
check("omzetten: parameters en uitdrukkingen", sorted(map(str, (n["params"] for n in by["module"])))
      == sorted(map(str, ({"time_ms": 6.0, "k": {"expr": "fb*2"}}, {"time_ms": 9.0, "k": 1.0}))), by["module"])
names = sorted(n["args"][0] for n in by["module"][0]["sub"].nodes.values() if TYPES[n["type"]]["kind"] == "port" and isinstance(n["args"][0], str))
check("omzetten: de naam van een ingang wordt zijn argument, andere namen vervallen", names == ["x"] and all("name" not in n for n in g.nodes.values()), names)
with open(new, encoding="utf-8") as fb:
    t = fb.read()
check("omzetten: expressies zonder inhoud, echo een keer", t.count('"sub"') == 1 and list(json.loads(t)["subs"]) == ["echo"], t)
check("omzetten: commentaar", by["comment"][0]["args"] == ["een, twee; drie $1"], by["comment"])
flat = [TYPES[n["type"]]["name"] for n in flatten(g)[0].nodes.values()]
check("omzetten: compileert, de loop draait 3 keer", isinstance(program(g), bytes) and flat.count("audio.in") == 5, program(g))
ok, msg = convert_patches.convert(old)
check("omzetten: een bestaand .direk-bestand blijft staan (zonder --force)", ok is None and "bestaat al" in msg, msg)
jd = json.loads(json.dumps(g.to_dict()))
next(n for n in jd["nodes"] if n.get("learn"))["learn"]["ch"] = 2       # daar lopen de MIDI-kanalen van 0 t/m 15
sub_d = by["module"][0]["sub"].to_dict()
for name, data in (("oud2.json", dict(jd, update_hz=12)), (os.path.join("subpatchers", "echo.json"), {"subpatch": 1, "graph": sub_d}),
                   ("prefs.json", {"mode": "donker"}), ("oud.json", {"version": 2, "nodes": [], "links": []})):
    with open(os.path.join(proj, name), "w", encoding="utf-8") as fb:
        json.dump(data, fb)
with open(os.path.join(proj, "gewoon.pd"), "w") as fb:
    fb.write("#N canvas 0 50 450 300 12;\n#X obj 10 20 osc~ 440;\n")
import contextlib  # noqa: E402
import io  # noqa: E402
out = io.StringIO()
with contextlib.redirect_stdout(out):
    code = convert_patches.main([proj, "--force"])
have = sorted(os.path.relpath(os.path.join(d_, n), proj) for d_, _, ns in os.walk(proj) for n in ns if n.endswith(".direk"))
check("een map omzetten: patches en subpatches, geen andere bestanden", code == 0
      and have == sorted(["oud.direk", "oud2.direk", os.path.join("subpatchers", "echo.direk")]), (code, have, out.getvalue()))
check("oud .json: zelfde patch", Graph.from_dict(pf.read(os.path.join(proj, "oud2.direk"))).to_dict() == g.to_dict())
import subfiles  # noqa: E402
check("na omzetten is de subpatch synchroon met zijn bestand", subfiles.statuses(g, os.path.join(proj, "subpatchers")) == {"echo": "ok"},
      subfiles.statuses(g, os.path.join(proj, "subpatchers")))
with open(old, encoding="utf-8") as fb:
    check("de oude bestanden zijn niet veranderd", fb.read() == old_text)
with open(os.path.join(proj, "stuk.pd"), "w") as fb:
    fb.write("#N canvas 0 50 450 300 12;\n#X obj 10 20 bestaatniet;\n#X obj 1 1 direk/daisy version 4;\n")
ok, msg = convert_patches.convert(os.path.join(proj, "stuk.pd"))
check("wat niet om te zetten is: gemeld, geen bestand", ok is False and "MISLUKT" in msg and not os.path.exists(os.path.join(proj, "stuk.direk")), msg)

# versie 5 -> 6: MIDI-kanalen 0..15 -> 1..16, op zijn plek
v5 = os.path.join(tmp, "v5.direk")
f5 = {"format": "direk", "version": 5, "update_hz": 20, "nodes": [
      {"id": 1, "type": "midi.note", "args": [0], "pos": [0, 0]}, {"id": 2, "type": "midi.nrpn", "args": [15, 0], "pos": [0, 0], "learn": {"kind": "nrpn", "ch": 15, "num": 0}},
      {"id": 3, "type": "midi.noteout", "args": [3, 0.5], "pos": [0, 0]}, {"id": 4, "type": "midi.cc", "pos": [0, 0]}, {"id": 5, "type": "adc", "args": [0], "pos": [0, 0]},
      {"id": 6, "type": "expr", "args": ["midi.cc(2, 74) * 2"], "pos": [0, 0]}, {"id": 7, "type": "knobs", "args": [1, 2], "pos": [0, 0], "cells": [{}, {"learn": {"kind": "cc", "ch": 0, "num": 1}}]},
      {"id": 8, "type": "patcher", "args": ["s"], "pos": [0, 0], "state": {"1": {"val": 0.5, "learn": {"kind": "cc", "ch": 4, "num": 2}}}},
      {"id": 9, "type": "midi.sysexout", "args": ["a", 5], "pos": [0, 0]}], "wires": [[5, 0, 4, 0]],
      "subs": {"s": {"nodes": [{"id": 1, "type": "knob", "pos": [0, 0]}, {"id": 2, "type": "midi.bend", "args": [1], "pos": [0, 0]}], "wires": []}}}
Path5 = open(v5, "w", encoding="utf-8"); json.dump(f5, Path5); Path5.close()
ok, msg = convert_patches.convert(v5)
with open(v5, encoding="utf-8") as fb:
    f6 = json.load(fb)
n6 = {n["id"]: n for n in f6["nodes"]}
check("versie 5: bijgewerkt, en gemeld dat een kanaal via een draad komt", ok and f6["version"] == 7 and "1 midi-box" in msg and "midi.keys" in msg, msg)
check("versie 5: kanalen in de boxen + 1, de rest gelijk", (n6[1]["args"], n6[2]["args"], n6[3]["args"], "args" in n6[4], n6[5]["args"], n6[9]["args"])
      == ([1], [16, 0], [4, 0.5], False, [0], ["a", 5]) and f6["subs"]["s"]["nodes"][1]["args"] == [2], f6)
check("versie 5: expressie, learn, cellen en standen in een subpatch", n6[6]["args"] == ["midi.cc(3, 74) * 2"] and n6[2]["learn"]["ch"] == 16
      and n6[7]["cells"][1]["learn"]["ch"] == 1 and n6[8]["state"]["1"]["learn"]["ch"] == 5, f6)
check("versie 6: niet nog een keer", convert_patches.convert(v5)[0] is None and json.load(open(v5, encoding="utf-8")) == f6)

# een nieuw soort box met inhoud moet ook in het bestand kunnen (anders raakt zijn inhoud kwijt)
g_ = Graph()
for t_ in pf.LOOKUP.values():
    if not t_.get("internal"):
        g_.add_node(t_["name"])
missing = {pf.LOOKUP[TYPES[n["type"]]["name"]]["kind"] for n in g_.nodes.values() if n.get("sub") is not None} - set(pf.HAS_SUB)
check("elke box met inhoud kan in het bestand", not missing, missing)

print("\n" + ("ALLES OK" if failed == 0 else f"{failed} TEST(S) GEFAALD"))
sys.exit(1 if failed else 0)
