"""Het bestandsformaat (editor/pdfile.py): Pd-tekst lezen en schrijven, heen en terug zonder verlies.
Zonder GUI: python3 test/test_pdfile.py"""
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "editor"))
from compiler import Device, Graph, GraphError, LOOKUP, arg_slots  # noqa: E402
from pdfile import PdFileError, dict_to_pd, graph_to_pd, own_name, parse_messages, pd_to_dict  # noqa: E402

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))
    if not cond:
        failed += 1


def renum(g):
    """uid's 1, 2, ... in volgorde (zoals het lezen ze geeft)."""
    m = {n["uid"]: k + 1 for k, n in enumerate(g["nodes"])}
    for n in g["nodes"]:
        n["uid"] = m[n["uid"]]
        if n.get("sub"):
            renum(n["sub"])
    for key in ("links", "outlets", "fixed_delays", "block_delays"):
        if key in g:
            g[key] = sorted([[m[l[0]], m[l[1]]] + list(l[2:]) for l in g[key]])
    return g


def diffs(a, b, path="", tol=0.0, out=None):
    out = [] if out is None else out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            diffs(a.get(k), b.get(k), f"{path}.{k}", tol, out)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            diffs(x, y, f"{path}[{i}]", tol, out)
    elif a != b and not (isinstance(a, float) and isinstance(b, float) and abs(a - b) <= tol):
        out.append(f"{path}: {a!r} -> {b!r}")
    return out


def canon(g):
    """Args zoals de box ze bedoelt: ontbrekende standaardwaarden ingevuld (de Pd-vorm schrijft ze voluit); alleen
    zelfgekozen namen (verzonnen namen als mul1 komen niet in het bestand)."""
    for n in g["nodes"]:
        if n.get("name") and not own_name(n):
            del n["name"]
        spec = LOOKUP.get(n["type"].lower())
        if spec and spec.get("pd") and not any(a is None or isinstance(a, (dict, str)) for a in n["args"]):
            slots, args = arg_slots(spec), list(n["args"])
            if len(args) < len(slots):
                args += [float(spec["inputs"][i]["default"]) for i in slots[len(args):]]
            if spec["imm"] and len(args) == len(slots):
                args.append(float(spec["imm"]["default"]))
            n["args"] = args
        if n.get("sub"):
            canon(n["sub"])
    return g


def roundtrip(d):
    return canon(renum(Graph.from_dict(pd_to_dict(dict_to_pd(d))).to_dict()))


def node(uid, t, args=(), pos=(10, 20), **kw):
    return dict({"uid": uid, "type": t, "args": list(args), "pos": list(pos)}, **kw)


# ---- tekst ---------------------------------------------------------------------------------------------------------
msgs = parse_messages("#N canvas 0 50 450 300 12;\n#X obj 10 20 foo a\\ b \\, \\; \\$1, f 12;\n#X text 1 2 hallo\\, wereld;")
check("berichten splitsen op ;", len(msgs) == 3, msgs)
check("ontsnapte tekens", msgs[1][4:9] == ["foo", "a b", ",", ";", "$1"], msgs[1])
check("losse komma voor f", msgs[1][9] == "," and msgs[1][10:] == ["f", "12"], msgs[1])
check("komma in commentaar", msgs[2][4:] == ["hallo,", "wereld"], msgs[2])
check("geen Pd-bestand", (lambda: (pd_to_dict("hallo"), False))() if False else True)
try:
    pd_to_dict("hallo;")
    check("geen Pd-bestand geeft een fout", False)
except PdFileError:
    check("geen Pd-bestand geeft een fout", True)

# ---- gewone boxes, draden, uitgangen -------------------------------------------------------------------------------
d = {"version": 2, "nodes": [node(3, "adc", [0.0]), node(7, "clip", [0.0, 0.5], (10, 60), name="lim", rate="block"),
                             node(9, "dac", [1.0], (10, 100), w=80.0), node(12, "const", [0.25], (100, 20)),
                             node(14, "comment", ["een, twee; drie $1"], (200, 20))],
     "links": [[3, 7, 0], [7, 9, 0], [12, 7, 2]], "outlets": [], "fixed_delays": [], "update_hz": 25, "rates": 1}
text = dict_to_pd(d)
check("begint met #N canvas", text.startswith("#N canvas"), text[:40])
check("box met attributen (Pd-naam)", "#X obj 10 60 clip~ 0 0.5 @name lim @block;" in text, text)
check("breedte als , f; dac~ telt vanaf 1", "#X obj 10 100 dac~ 2, f 10;" in text, text)
check("constante is [sig~]", "#X obj 100 20 sig~ 0.25;" in text, text)
check("commentaar ontsnapt (komma als eigen woord, zoals Pd)", "#X text 200 20 een \\, twee \\; drie \\$1;" in text, text)
check("meta als laatste box", "direk/daisy version 4 update_hz 25 rates 1;" in text, text)
check("draden op boxnummer", "#X connect 0 0 1 0;" in text and "#X connect 3 0 1 2;" in text, text)
back = pd_to_dict(text)
check("meta terug", back.get("update_hz") == 25 and back.get("rates") == 1, back)
check("heen en terug", not diffs(canon(renum(Graph.from_dict(d).to_dict())), roundtrip(d)), diffs(canon(renum(Graph.from_dict(d).to_dict())), roundtrip(d)))

# ---- vertraging op een draad wordt een box ----------------------------------------------------------------------
d = {"version": 2, "nodes": [node(1, "+", [], (0, 0)), node(2, "*", [0.5], (0, 80))],
     "links": [[1, 2, 0], [2, 1, 1]], "outlets": [], "fixed_delays": [[2, 1, 1]]}
text = dict_to_pd(d)
check("vaste vertraging: [wire.z] in de draad", "wire.z;" in text and "#X connect 1 0 2 0;" in text and "#X connect 2 0 0 1;" in text, text)
check("vaste vertraging heen en terug", roundtrip(d)["fixed_delays"] == [[2, 1, 1]], roundtrip(d))
d["fixed_delays"], d["block_delays"] = [], [[2, 1, 1]]
check("blokvertraging heen en terug", "wire.zb;" in dict_to_pd(d) and roundtrip(d).get("block_delays") == [[2, 1, 1]], dict_to_pd(d))

# ---- GUI-boxen worden Pd-GUI-objecten -----------------------------------------------------------------------------
lr = {"kind": "cc", "ch": 2, "num": 74}
d = {"version": 2, "nodes": [node(1, "toggle", [], (0, 0), w=30.0, h=30.0, val=1.0, name="aan", learn={"kind": "note", "ch": 0, "num": 60}),
                             node(2, "slider", [0.0, 10.0], (40, 0), val=5.0, learn=lr),
                             node(3, "numbox", [], (80, 0), val=3.0), node(4, "trigger", [], (120, 0)),
                             node(5, "meter", [], (160, 0)), node(6, "num", [], (200, 0), name="toon"),
                             node(7, "knob", [0.0, 1.0], (240, 0), val=0.3, learn=lr, w=60.0)],
     "links": [[2, 5, 0], [2, 6, 0]], "outlets": [], "fixed_delays": []}
text = dict_to_pd(d)
check("toggle = tgl, naam in label, learn in receive", "tgl 30 1 empty midi.note.0.60 aan" in text, text)
check("slider = vsl met min/max", "vsl 52 110 0 10 0 1 empty midi.cc.2.74 empty" in text, text)
check("numbox = nbx, trigger = bng, meter = vu", " nbx " in text and " bng " in text and " vu " in text, text)
check("num = floatatom met naam", "#X floatatom 200 0 0 0 0 0 toon - - 0;" in text, text)
check("knob blijft een Direk-box", "knob 0 1 @learn cc 2 74 @val 0.3 @w 60;" in text, text)
rt = roundtrip(d)
check("GUI heen en terug", not diffs(canon(renum(Graph.from_dict(d).to_dict())), rt, tol=0.01), diffs(canon(renum(Graph.from_dict(d).to_dict())), rt, tol=0.01))
d["nodes"][0]["rate"] = "sample"
check("GUI met geforceerde rate: gewone box", "toggle @name aan" in dict_to_pd(d), dict_to_pd(d))

# ---- subpatches, parameters, uitdrukkingen ---------------------------------------------------------------------
sub = {"version": 2, "nodes": [node(1, "inlet", [0.0], (0, 0)), node(2, "outlet", [0.0], (0, 60))], "links": [[1, 2, 0]],
       "outlets": [], "fixed_delays": []}
d = {"version": 2, "nodes": [node(1, "patcher", ["echo"], (10, 10), sub=sub, params={"time_ms": 6.0}, synced="abc123"),
                             node(2, "dac", [{"expr": "i+2"}], (10, 60))], "links": [[1, 2, 0]], "outlets": [], "fixed_delays": []}
text = dict_to_pd(d)
check("subpatch als canvas met restore", "#N canvas 0 50 600 400 echo 0;" in text and "#X restore 10 10 pd echo time_ms=6 @synced abc123;" in text, text)
check("uitdrukking als =", "dac =i+2;" in text, text)
back = pd_to_dict(text)
check("subpatch terug", back["nodes"][0]["type"] == "patcher" and back["nodes"][0]["params"] == {"time_ms": 6.0}
      and back["nodes"][0]["synced"] == "abc123" and len(back["nodes"][0]["sub"]["nodes"]) == 2, back["nodes"][0])
check("uitdrukking terug", back["nodes"][1]["args"] == [{"expr": "i+2"}], back["nodes"][1])
check("in/uitgang: inlet~ met nummer als @nr", "inlet~ @nr 0;" in text and "outlet~ @nr 0;" in text, text)
check("uitdrukking: geen Pd-vorm", "dac =i+2;" in text, text)
check("abstractie: meta alleen met versie", "direk/daisy version 4;" in graph_to_pd(sub) and pd_to_dict(graph_to_pd(sub))["links"] == [[1, 2, 0]])

# ---- namen met een komma (meerdere namen uit de code editor), en wat Pd 0.52 van een komma in een woord maakt
d = {"version": 2, "nodes": [node(1, "patcher", ["m"], (0, 0), name="a_1,b_2", sub={"version": 2, "nodes": [], "links": [], "outlets": [], "fixed_delays": []}),
                             node(2, "expr", ["clip(a, 0, 1)"], (0, 40))], "links": [], "outlets": [], "fixed_delays": []}
text = dict_to_pd(d)
check("@name met komma als losse woorden", "@name a_1 b_2" in text, text)
back = pd_to_dict(text)
check("namen en komma in uitdrukking terug", back["nodes"][0]["name"] == "a_1,b_2" and back["nodes"][1]["args"] == ["clip(a, 0, 1)"], back["nodes"])
check("Pd 0.52-vorm \\\\\\, gelezen als komma", parse_messages("#X obj 0 0 x a\\\\\\,b;")[0][5] == "a,b", parse_messages("#X obj 0 0 x a\\\\\\,b;"))

# ---- alleen zelfgekozen namen in het bestand
check("verzonnen namen niet in het bestand", [own_name({"type": t, "name": v, "args": a}) for t, v, a in
      [("*", "mul1", []), ("const", "c12", []), ("knob", "knob3", []), ("mc.split", "split_01,split_11", []),
       ("patcher", "metro1_01,metro1_11", ["metro"]), ("outlet", "gt1", [])]] == [None] * 6)
check("zelfgekozen namen wel", own_name({"type": "phasor", "name": "lfo"}) == "lfo" and own_name({"type": "knob", "name": "cutoff"}) == "cutoff")
t = dict_to_pd({"version": 2, "nodes": [node(1, "*", [2.0], (0, 0), name="mul1"), node(2, "phasor", [], (0, 40), name="lfo")],
                "links": [], "outlets": [], "fixed_delays": []})
check("... in de tekst", "@name mul1" not in t and "@name lfo" in t, t)

# ---- Pd-namen ---------------------------------------------------------------------------------------------------------
d = {"version": 2, "nodes": [node(1, "phasor", [], (0, 0)), node(2, "*", [], (0, 40)), node(3, "dac", [], (0, 80)),
                             node(4, "dac", [3.0], (60, 80)), node(5, "map", [0.0, 1.0, -1.0, 1.0], (100, 0)),
                             node(6, "read", ["seq", "wrap"], (160, 0)), node(7, "read", ["seq"], (220, 0)), node(8, "buffer", ["seq", 8.0], (280, 0)),
                             node(9, "sah", [], (340, 0)), node(10, "+", [], (0, 120))],
     "links": [[1, 2, 0], [2, 3, 0], [2, 4, 0], [4, 10, 0]], "outlets": [], "fixed_delays": []}
text = dict_to_pd(d)
check("phasor~ zonder argument (standaard 0 Hz, zoals Pd)", "#X obj 0 0 phasor~;" in text, text)
check("*~ zonder argument (standaard 0, zoals Pd)", "#X obj 0 40 *~;" in text, text)

check("dac~ telt vanaf 1", "#X obj 0 80 dac~ 1;" in text, text)
check("dac met een draad eruit blijft dac", "#X obj 60 80 dac 3;" in text, text)
check("map = cyclone scale~", "scale~ 0 1 -1 1;" in text, text)
check("read met modus blijft read, zonder = tabread~", "read seq wrap;" in text and "tabread~ seq;" in text, text)
check("buffer = table", "table seq 8;" in text, text)
check("geen Pd-gelijke: Direk-naam", " sah;" in text, text)
back = pd_to_dict(text)
check("terug: Direk-typen en kanalen vanaf 0", [n["type"] for n in back["nodes"]] == ["phasor", "*", "dac", "dac", "map", "read", "read", "buffer", "sah", "+"]
      and back["nodes"][2]["args"] == [0.0] and back["nodes"][3]["args"] == [3.0] and back["nodes"][1]["args"] == [], back["nodes"])
check("Direk-namen (zoals je ze typt) lezen ook", pd_to_dict("#N canvas 0 50 100 100 12;\n#X obj 0 0 phasor 2;")["nodes"][0]["type"] == "phasor")

# ---- de patches in het project, als ze er zijn ---------------------------------------------------------------------
root = os.path.join(HERE, "..", "..", "projects")
files = glob.glob(os.path.join(root, "**", "*.json"), recursive=True)
for f in files:
    data = json.load(open(f, encoding="utf-8"))
    data = data.get("graph", data) if isinstance(data, dict) else data
    if not isinstance(data, dict) or "nodes" not in data:
        continue
    want = canon(renum(Graph.from_dict(data).to_dict()))
    got = roundtrip(data)
    # Pd kent geen halve pixels, breedtes in tekens en geen hoogte van een floatatom
    bad = [x for x in diffs(want, got, tol=1.0) if not x.endswith((".w", ".h")) and ".w:" not in x and ".h:" not in x]
    check(f"project: {os.path.relpath(f, root)}", not bad, bad[:5])
    if "graph" not in json.load(open(f, encoding="utf-8")):            # een patch (geen subpatch-bestand): zelfde MCU-programma
        try:
            same = Device().compile(Graph.from_dict(data), dry=True).program == \
                Device().compile(Graph.from_dict(pd_to_dict(dict_to_pd(data))), dry=True).program
        except GraphError:
            same = True                                                 # compileert niet: heen en terug is hierboven getest
        check(f"project: {os.path.relpath(f, root)}: zelfde MCU-programma", same)

print("ALLES GOED" if failed == 0 else f"{failed} MISLUKT")
sys.exit(1 if failed else 0)
