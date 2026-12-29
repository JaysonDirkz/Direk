#!/usr/bin/env python3
"""Zet patches in een oud bestandsformaat om naar .direk (versie 6, zie editor/patchfile.py).

    py -3 tools/convert_patches.py <bestand of map> ... [--force]        (Windows; elders python3)

Leest .pd (Direk versie 3 en 4) en .json (versie 1 en 2, ook losse subpatch-bestanden). Een map: alles erin, ook in
subpatchers/. Elke <naam>.pd krijgt een <naam>.direk ernaast; het oude bestand blijft staan (weggooien doe je zelf, als het
nieuwe goed opent). Een bestaand .direk-bestand wordt niet overschreven (tenzij --force). Staan <naam>.pd en <naam>.json er
allebei, dan telt de .pd (het nieuwste formaat). Andere bestanden worden overgeslagen.

Een .direk van versie 5 wordt op zijn plek bijgewerkt: de MIDI-kanalen lopen daar van 0 t/m 15 en nu van 1 t/m 16. Krijgt een
midi-box zijn kanaal via een draad, dan meldt dit programma dat: daar tel je zelf 1 op. Het meldt ook een midi.note: die onthoudt
geen ingedrukte noten meer, daar zet je zelf midi.keys achter.

De editor leest alleen de nieuwste .direk; dit programma is de enige plek die de oude formaten nog kent."""
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "editor"))
import patchfile  # noqa: E402
from canvas_base import CHAR_W, TEXT_PAD, WIDGET_SIZE  # noqa: E402
from compiler import Graph, GraphError  # noqa: E402
from nodespec import LOOKUP, arg_slots  # noqa: E402

META = ("direk/daisy", "direk/meta")   # .pd: de box met de instellingen van de patch (versie 4, versie 3)
WIRE_Z, WIRE_ZB = "wire.z", "wire.zb"  # .pd: een vertraagde draad was een box in de draad
RATE_WORDS = ("block", "sample")
NBX_DEFAULT = (5, 14)                  # nbx zonder eigen maat: 5 cijfers, 14 px hoog


class PdFileError(ValueError):
    pass


# ---- het oude .pd-bestand lezen --------------------------------------------------------------------------------------
class _Comma(str):
    pass


def parse_messages(text):
    """Pd-tekst -> lijst van berichten, elk een lijst woorden (str). Een losse komma is een _Comma; \\ ontsnapt een teken."""
    msgs, cur, word, has, i = [], [], [], False, 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt == "\\" and i + 2 < len(text) and text[i + 2] == "\\" and i + 3 < len(text) and text[i + 3] in ",;":
                nxt, i = text[i + 3], i + 2       # Pd 0.52 schrijft een komma in een woord als \\\, terug: lees weer een komma
            word.append(nxt)
            has, i = True, i + 2
            continue
        if c in " \t\r\n;,":
            if has:
                cur.append("".join(word))
            word, has = [], False
            if c == ",":
                cur.append(_Comma(","))
            elif c == ";":
                if cur:
                    msgs.append(cur)
                cur = []
        else:
            word.append(c)
            has = True
        i += 1
    if has:
        cur.append("".join(word))
    if cur:
        msgs.append(cur)
    return msgs


def is_num(tok):
    if isinstance(tok, _Comma) or tok.lower() in ("inf", "-inf", "+inf", "nan", "infinity", "-infinity"):
        return False
    try:
        return math.isfinite(float(tok))
    except ValueError:
        return False


def arg_in(tok):
    if tok == "=":
        return None
    if tok.startswith("=") and len(tok) > 1:
        return {"expr": tok[1:]}
    return float(tok) if is_num(tok) else tok


def _wsize(widget):
    """Standaardmaat (breedte, hoogte) van een GUI-box in de editor."""
    return WIDGET_SIZE[widget][0]


def _px(chars):
    return float(int(chars) * CHAR_W + 2 * TEXT_PAD)


def _learn_from_rcv(s):
    if not s.startswith("midi.") or s.count(".") < 2:
        return None
    p = s.split(".")
    lr = {"kind": p[1], "ch": int(float(p[2]))}
    if len(p) > 3:
        lr["num"] = int(float(p[3]))
    return lr


def _comment_text(words):
    text = " ".join(words)
    return text.replace(" ,", ",").replace(" ;", ";").strip()


# de Pd- en cyclone-namen die boxes in versie 3 en 4 hadden -> Direk-naam
PD_NAMES = {
    "+~": "+", "-~": "-", "*~": "*", "/~": "/", "%~": "%", "abs~": "abs", "==~": "==", "!=~": "!=", "<~": "<", ">~": ">",
    "<=~": "<=", ">=~": ">=", "min~": "min", "max~": "max", "clip~": "clip", "scale~": "scale", "slide~": "slide",
    "delta~": "delta", "change~": "change", "phasor~": "phasor", "adc~": "audio.in", "dac~": "audio.out", "mtof~": "mtof",
    "noise~": "noise", "sampstoms~": "s2ms", "mstosamps~": "ms2s", "table": "buffer", "tabread~": "read", "inlet~": "inlet",
    "outlet~": "outlet",
}
PD_FROM_1 = {"audio.in", "audio.out"}                             # deze telden met hun Pd-naam vanaf 1: [adc~ 1] = audio.in 0


def _from_pd_form(node, spec):
    """De argumenten van een box met een Pd-naam: kanalen terug vanaf 0, en standaardwaarden van ingangen achteraan weg (zoals de box ze
    zelf zou hebben)."""
    args = node["args"]
    strs = [a for a in args if isinstance(a, str)]
    rest = args[len(strs):]
    slots = arg_slots(spec)
    if spec["imm"] and len(slots) < len(rest) and isinstance(rest[len(slots)], float):
        rest[len(slots)] -= spec["name"] in PD_FROM_1  # het kanaal blijft staan: [dac~ 1] = [dac 0]
    if len(rest) <= len(slots):
        while rest and isinstance(rest[-1], float) and rest[-1] == float(spec["inputs"][slots[len(rest) - 1]]["default"]):
            rest.pop()
    node["args"] = strs + rest


def _split_comma(words):
    """Woorden tot een losse komma, en de breedte (', f 12') als die erachter staat."""
    for i, w in enumerate(words):
        if isinstance(w, _Comma):
            rest = words[i + 1:]
            width = int(float(rest[1])) if len(rest) >= 2 and rest[0] == "f" and is_num(rest[1]) else None
            return words[:i], width
    return words, None


def _take_attrs(words, node):
    """Haalt de @-attributen uit de woorden (in node) en geeft de rest terug."""
    rest, i = [], 0
    while i < len(words):
        w = words[i]
        if not w.startswith("@") or len(w) < 2 or is_num(w):
            rest.append(w)
            i += 1
            continue
        key, i = w[1:], i + 1
        if key in RATE_WORDS:
            node["rate"] = key
        elif key == "learn":
            vals = []
            while i < len(words) and len(vals) < 3 and (not vals or is_num(words[i])) and not words[i].startswith("@"):
                vals.append(words[i])
                i += 1
            if not vals:
                raise PdFileError("@learn zonder soort")
            lr = {"kind": vals[0], "ch": int(float(vals[1])) if len(vals) > 1 else 0}
            if len(vals) > 2:
                lr["num"] = int(float(vals[2]))
            node["learn"] = lr
        elif key == "name":
            vals = []
            while i < len(words) and not isinstance(words[i], _Comma) and not (words[i].startswith("@") and len(words[i]) > 1):
                vals.append(words[i])
                i += 1
            if not vals:
                raise PdFileError("@name zonder waarde")
            node["name"] = ",".join(vals)
        elif key == "synced":
            if i >= len(words):
                raise PdFileError(f"@{key} zonder waarde")
            node[key], i = words[i], i + 1
        elif key == "nr":                                 # nummer van een in- of uitgang van een subpatch
            if i >= len(words) or not is_num(words[i]):
                raise PdFileError("@nr zonder getal")
            node.setdefault("nrs", []).append(float(words[i]))
            i += 1
        elif key in ("val", "w", "h"):
            if i >= len(words) or not is_num(words[i]):
                raise PdFileError(f"@{key} zonder getal")
            node[key], i = float(words[i]), i + 1
        else:
            raise PdFileError(f"onbekend attribuut @{key}")
    return rest


def _iem_node(words, x, y):
    """Een Pd-GUI-object -> Direk-box, of None als het er geen is."""
    t, a = words[0], words[1:]

    def common(n, rcv, lbl):
        if lbl not in ("empty", "-", ""):
            n["name"] = lbl
        lr = _learn_from_rcv(rcv)
        if lr:
            n["learn"] = lr
        return n

    if t == "tgl":
        size = round(float(a[0])) if a else _wsize("toggle")[0]
        n = {"type": "toggle", "args": [], "pos": [x, y]}
        if size != _wsize("toggle")[0]:
            n["w"] = n["h"] = float(size)
        if len(a) > 12 and is_num(a[12]) and float(a[12]) != 0:
            n["val"] = float(a[12])
        elif len(a) > 12:
            n["val"] = 0.0
        return common(n, a[3] if len(a) > 3 else "empty", a[4] if len(a) > 4 else "empty")
    if t == "bng":
        size = round(float(a[0])) if a else _wsize("trigger")[0]
        n = {"type": "trigger", "args": [], "pos": [x, y]}
        if size != _wsize("trigger")[0]:
            n["w"] = n["h"] = float(size)
        return common(n, a[5] if len(a) > 5 else "empty", a[6] if len(a) > 6 else "empty")
    if t == "vsl":
        sw, sh = (round(float(a[0])), round(float(a[1]))) if len(a) > 1 else _wsize("slider")
        lo, hi = (float(a[2]), float(a[3])) if len(a) > 3 else (0.0, 1.0)
        n = {"type": "slider", "args": [] if (lo, hi) == (0.0, 1.0) else [lo, hi], "pos": [x, y]}
        dw, dh = _wsize("slider")
        if sw != dw:
            n["w"] = float(sw)
        if sh != dh:
            n["h"] = float(sh)
        if len(a) > 16 and is_num(a[16]) and float(a[16]) != 0 and sh > 1:
            n["val"] = lo + float(a[16]) / 100 / (sh - 1) * (hi - lo)
        return common(n, a[7] if len(a) > 7 else "empty", a[8] if len(a) > 8 else "empty")
    if t == "nbx":
        lo, hi = (float(a[2]), float(a[3])) if len(a) > 3 else (-1e37, 1e37)
        n = {"type": "num", "args": [] if (lo, hi) == (-1e37, 1e37) else [lo, hi], "pos": [x, y]}
        if a and is_num(a[0]) and int(float(a[0])) not in (0, NBX_DEFAULT[0]):
            n["w"] = _px(float(a[0]))
        if len(a) > 1 and is_num(a[1]) and int(float(a[1])) not in (0, NBX_DEFAULT[1]):
            n["h"] = float(round(float(a[1])))
        if len(a) > 16 and is_num(a[16]):
            n["val"] = float(a[16])
        return common(n, a[7] if len(a) > 7 else "empty", a[8] if len(a) > 8 else "empty")
    if t == "vu":
        sw, sh = (round(float(a[0])), round(float(a[1]))) if len(a) > 1 else _wsize("meter")
        n = {"type": "meter", "args": [], "pos": [x, y]}
        dw, dh = _wsize("meter")
        if sw != dw:
            n["w"] = float(sw)
        if sh != dh:
            n["h"] = float(sh)
        return common(n, "empty", a[3] if len(a) > 3 else "empty")
    return None


def _box_node(words, x, y, restore=False):
    """De woorden van een box (of de tekst van een restore-regel) -> Direk-box."""
    words, width = _split_comma(words)
    if not words:
        raise PdFileError("lege box")
    node = {"pos": [x, y]}
    words = _take_attrs(words, node)
    t = words[0]
    if t == "sig~" and len(words) <= 2 and all(is_num(w) for w in words[1:]):   # [sig~ 0.5]: een constante
        words = [words[1] if len(words) > 1 else "0"]
        t = words[0]
    if is_num(t) and len(words) == 1:                  # een los getal: een constante
        node.update(type="const", args=[float(t)])
        if width is not None:
            node["w"] = _px(width)
        return node
    if t == "pd" and restore:
        t = "module"
    spec = LOOKUP.get(PD_NAMES.get(t.lower(), t.lower()))
    sub_kind = spec is not None and spec["kind"] == "sub"
    args, params = [], {}
    for w in words[1:]:
        if sub_kind and "=" in w and not w.startswith("="):
            k, v = w.split("=", 1)
            params[k] = arg_in(v)
        else:
            args.append(arg_in(w))
    node.update(type=spec["name"] if spec else t, args=args + node.pop("nrs", []))
    if t.lower() in PD_NAMES and spec["kind"] != "port":
        _from_pd_form(node, spec)                      # Pd-naam (phasor~, dac~ 1): terug naar de Direk-vorm
    if params:
        node["params"] = params
    if width is not None:
        node["w"] = _px(width)
    return node


def _read_canvas(msgs, i):
    """Leest boxes en draden tot de bijbehorende restore (of het einde). Geeft (graph-dict, meta, i na de restore,
    restore-woorden of None)."""
    items, conns, meta = [], [], None             # items: ("node", dict) of ("wire", soort) of ("meta", None)
    while i < len(msgs):
        m = msgs[i]
        head = m[0] if m else ""
        if head == "#N" and len(m) > 1 and m[1] == "canvas":
            sub, _, i, rw = _read_canvas(msgs, i + 1)
            if rw is None:
                raise PdFileError("subpatch zonder restore")
            x, y = float(rw[0]), float(rw[1])
            node = _box_node(rw[2:], x, y, restore=True)
            node["sub"] = sub
            items.append(("node", node))
            continue
        i += 1
        if head != "#X" or len(m) < 2:
            continue                                  # #A, #N struct, ...: niets voor Direk
        kind = m[1]
        if kind == "restore":
            return _finish(items, conns), meta, i, m[2:]
        if kind == "connect":
            conns.append(tuple(int(float(v)) for v in m[2:6]))
            continue
        if kind in ("coords", "declare", "f"):
            continue
        if kind in ("obj", "text", "floatatom", "msg", "symbolatom", "listbox"):
            if len(m) < 4:
                raise PdFileError(f"#X {kind} zonder positie")
            x, y, words = float(m[2]), float(m[3]), m[4:]
            if kind == "text":
                words, width = _split_comma(words)
                node = {"pos": [x, y]}
                words = _take_attrs(words, node)
                text = _comment_text(words)
                node.update(type="comment", args=[text] if text else [])
                if width is not None:
                    node["w"] = _px(width)
                items.append(("node", node))
            elif kind == "floatatom":
                node = {"type": "num", "args": [], "pos": [x, y]}
                if words and is_num(words[0]) and int(float(words[0])) > 0:
                    node["w"] = _px(float(words[0]))
                if len(words) > 4 and words[4] not in ("-", "empty"):
                    node["name"] = words[4]
                items.append(("node", node))
            elif kind != "obj":
                raise PdFileError(f"Pd-box '#X {kind}' kent Direk (nog) niet")
            elif words and words[0] in META:
                meta = words[1:]
                items.append(("meta", None))
            elif words and words[0] in (WIRE_Z, WIRE_ZB):
                items.append(("wire", words[0]))
            else:
                node = _iem_node(words, x, y) if words else None
                items.append(("node", node if node is not None else _box_node(words, x, y)))
    return _finish(items, conns), meta, i, None


def _finish(items, conns):
    """Nummert de boxes (uid 1, 2, ...) en maakt van de draden links, outlets en vertraagde draden."""
    uid_of, nodes = {}, []
    for k, (what, node) in enumerate(items):
        if what == "node":
            node["uid"] = len(nodes) + 1
            uid_of[k] = node["uid"]
            nodes.append(node)
    into = {}                                          # draadbox -> (bron, uitgang); uit draadbox -> [(doel, ingang)]
    out_of = {}
    links, outlets, fixed, block = [], [], [], []
    for s, o, d, slot in conns:
        if not (0 <= s < len(items) and 0 <= d < len(items)):
            raise PdFileError(f"draad naar een box die er niet is ({s} -> {d})")
        if items[d][0] == "wire":
            into[d] = (s, o)
        elif items[s][0] == "wire":
            out_of.setdefault(s, []).append((d, slot))
        elif s in uid_of and d in uid_of:
            links.append([uid_of[s], uid_of[d], slot])
            if o:
                outlets.append([uid_of[s], uid_of[d], slot, o])
    for k, outs in out_of.items():
        if k not in into or into[k][0] not in uid_of:
            raise PdFileError(f"[{items[k][1]}] zonder ingaande draad")
        s, o = into[k]
        for d, slot in outs:
            if d not in uid_of:
                raise PdFileError(f"[{items[k][1]}] moet naar een gewone box gaan")
            link = [uid_of[s], uid_of[d], slot]
            links.append(link)
            if o:
                outlets.append(link + [o])
            (fixed if items[k][1] == WIRE_Z else block).append(link)
    g = {"version": 2, "nodes": nodes, "links": links, "outlets": sorted(outlets), "fixed_delays": sorted(fixed)}
    if block:
        g["block_delays"] = sorted(block)
    return g


def pd_to_dict(text):
    """Pd-tekst -> patch-dict zoals Graph.from_dict hem leest (met update_hz/rates uit [direk/daisy] als die er zijn)."""
    msgs = parse_messages(text)
    if not msgs or msgs[0][:2] != ["#N", "canvas"]:
        raise PdFileError("geen Pd-bestand (het begint niet met #N canvas)")
    g, meta, _, _ = _read_canvas(msgs, 1)
    meta = meta or []
    for k in range(0, len(meta) - 1, 2):
        if meta[k] in ("update_hz", "rates", "version") and is_num(meta[k + 1]):
            v = float(meta[k + 1])
            g[meta[k] if meta[k] != "version" else "file_version"] = int(v) if v == int(v) else v
    return g


# ---- omzetten --------------------------------------------------------------------------------------------------------
def _shape(g):
    """Wat er in een graph zit, los van nummers en plek: om te zien of twee expressieboxen hetzelfde zijn."""
    nodes = {n["uid"]: (n["type"], json.dumps(patchfile._nums(n.get("args") or []), sort_keys=True)) for n in g["nodes"]}
    outs = {tuple(o[:3]): o[3] for o in g.get("outlets", [])}
    return (sorted(nodes.values()), sorted((nodes[s], outs.get((s, d, i), 0), nodes[d], i) for s, d, i in g["links"]),
            len(g.get("fixed_delays") or []), len(g.get("block_delays") or []))


def _has_state(g):
    return any(n.get("val") is not None or n.get("learn") or n.get("rate") or (n.get("sub") and _has_state(n["sub"])) for n in g["nodes"])


def tidy(g):
    """Een oude graph-dict -> zoals de editor hem nu maakt: de naam van een in- of uitgang (uit de code editor) is een argument,
    andere namen en "synced" (de hash van het oude subpatch-bestand) vervallen, en de inhoud van een expressiebox komt uit
    zijn tekst (die staat dan niet in het bestand)."""
    for n in g["nodes"]:
        name = n.pop("name", None)
        n.pop("synced", None)
        kind = LOOKUP[n["type"].lower()]["kind"] if n["type"].lower() in LOOKUP else None
        args = n.get("args") or []
        if kind == "port" and name and not any(isinstance(a, str) for a in args):
            n["args"] = [name] + args
        if n.get("sub") is None:
            continue
        tidy(n["sub"])
        if kind == "expr" and args and isinstance(args[0], str) and not _has_state(n["sub"]):
            body = patchfile._expr_body(args[0])
            if body is not None and _shape(body) == _shape(n["sub"]):
                n["sub"] = json.loads(json.dumps(body))
    return g


def load_old(path):
    """(graph-dict, opmerking) uit een oud bestand; (None, reden) als het geen Direk-patch is."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if path.lower().endswith(".pd"):
        if not any(m in text for m in META):
            return None, "geen Direk-patch"
        data = pd_to_dict(text)
        return data, "" if data.get("file_version", 0) >= 4 else "let op: van voor versie 4; toen hadden sommige ingangen andere " \
            "standaardwaarden, controleer boxes zonder argumenten"
    data = json.loads(text)
    if isinstance(data, dict) and data.get("subpatch") == 1 and isinstance(data.get("graph"), dict):
        data = data["graph"]                                 # een los subpatch-bestand
    if not (isinstance(data, dict) and isinstance(data.get("nodes"), list) and data["nodes"] and "uid" in data["nodes"][0]):
        return None, "geen patch"
    return data, "let op: het .json-formaat had voor sommige ingangen andere standaardwaarden, controleer boxes zonder argumenten"


# ---- versie 5 -> 6: MIDI-kanalen 1..16 -------------------------------------------------------------------------------
CHAN_BOX = r"midi\.(?:cc|note|bend|nrpn|ccout|noteout|nrpnout)"


def channels_from_1(g):
    """MIDI-kanalen van 0..15 naar 1..16 in een graph (een patch in het geheugen of in een bestand), ook in alles wat erin zit. Geeft het
    aantal midi-boxen dat zijn kanaal via een draad krijgt (die blijven zoals ze zijn)."""
    def own(d):
        if isinstance(d.get("learn"), dict):
            d["learn"]["ch"] = int(d["learn"].get("ch", 0)) + 1
        for c in d.get("cells") or []:
            own(c)

    wired = 0
    ends = {(w[2], w[3]) for w in g.get("wires", [])} | {(w[1], w[2]) for w in g.get("links", [])}
    for n in g.get("nodes", []):
        own(n)
        for d in (n.get("state") or {}).values():
            own(d)
        spec, args = LOOKUP.get(str(n["type"]).lower()), n.get("args") or []
        if spec is not None and re.fullmatch(CHAN_BOX, spec["name"]):
            slot = next(i for i, inp in enumerate(spec["inputs"]) if inp["name"] == "ch")
            wired += (n.get("id", n.get("uid")), slot) in ends
            if args and isinstance(args[0], dict):
                args[0] = {"expr": f"({args[0]['expr']})+1"}
            elif args and args[0] is not None:
                args[0] += 1
        elif args and isinstance(args[0], str) and spec is not None and spec["kind"] == "expr":
            args[0] = re.sub(rf"\b({CHAN_BOX}\(\s*)(\d+)", lambda m: m[1] + str(int(m[2]) + 1), args[0])
        if isinstance(n.get("sub"), dict):
            wired += channels_from_1(n["sub"])
    return wired + sum(channels_from_1(b) for b in (g.get("subs") or {}).values())


def notes_for(g):
    """Zet de kanalen om en geeft de tekst over wat je zelf nog moet doen ('' = niets)."""
    wired, keys = channels_from_1(g), '"type": "midi.note"' in json.dumps(g)
    return "; ".join(([f"let op: {wired} midi-box(en) met het kanaal via een draad; tel daar zelf 1 bij op"] if wired else [])
                     + (["let op: midi.note onthoudt geen ingedrukte noten meer; zet er midi.keys achter"] if keys else []))


def update(path):
    """Een .direk van versie 5 op zijn plek bijwerken. Geeft hetzelfde als convert()."""
    try:
        with open(path, encoding="utf-8") as fh:
            f = json.load(fh)
        if not isinstance(f, dict) or f.get("format") != patchfile.FORMAT or f.get("version") != 5:
            return None, f"al goed of geen Direk-patch: {path}"
        note = notes_for(f)
        f["version"] = patchfile.VERSION
        text = patchfile.file_text(f)
        Graph.from_dict(patchfile.loads(text))                  # hij moet te openen zijn
        patchfile.write_text(path, text)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, GraphError) as e:
        return False, f"MISLUKT ({type(e).__name__}: {e}): {path}"
    return True, f"bijgewerkt: {path}" + (f"  ({note})" if note else "")


def convert(path, force=False):
    """Zet een bestand om. Geeft (gelukt, regel tekst over wat er gebeurde); gelukt is None als er niets te doen was."""
    if path.lower().endswith(patchfile.EXT):
        return update(path)
    out = os.path.splitext(path)[0] + patchfile.EXT
    if os.path.exists(out) and not force:
        return None, f"bestaat al (gebruik --force): {out}"
    try:
        data, note = load_old(path)
        if data is None:
            return None, f"overgeslagen ({note}): {path}"
        data = tidy(data)
        note = "; ".join(x for x in (note, notes_for(data)) if x)
        g = Graph.from_dict(data)
        new = g.to_dict()
        if isinstance(data.get("update_hz"), (int, float)):
            new["update_hz"] = int(data["update_hz"])
        back = patchfile.loads(patchfile.dumps(new))            # het nieuwe bestand moet precies dezelfde patch geven
        if patchfile._body_key(back) != patchfile._body_key(json.loads(json.dumps(new))):
            return False, f"MISLUKT (het nieuwe bestand geeft een andere patch; meld dit): {path}"
        patchfile.write(out, new)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, GraphError) as e:
        return False, f"MISLUKT ({type(e).__name__}: {e}): {path}"
    return True, f"omgezet: {out}" + (f"  ({note})" if note else "")


def files_in(folder):
    """De patches in een map (ook in submappen); van <naam>.pd en <naam>.json alleen de .pd."""
    for d, dirs, names in os.walk(folder):
        dirs.sort()
        have = {n.lower() for n in names}
        for n in sorted(names):
            stem, ext = os.path.splitext(n.lower())
            if ext in (".pd", patchfile.EXT) or ext == ".json" and stem + ".pd" not in have:
                yield os.path.join(d, n)


def main(args):
    force = "--force" in args
    paths = [a for a in args if a != "--force"]
    if not paths:
        print(__doc__)
        return 1
    bad = 0
    for p in paths:
        for f in ([p] if os.path.isfile(p) else files_in(p) if os.path.isdir(p) else []):
            ok, text = convert(f, force)
            bad += ok is False
            print(text)
        if not os.path.exists(p):
            bad += 1
            print(f"bestaat niet: {p}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
