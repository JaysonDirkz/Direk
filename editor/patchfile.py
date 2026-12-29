"""Het bestandsformaat van Direk (.direk): JSON met een box en een draad per regel. Zonder GUI.

    {"format": "direk", "version": 7, "board": "dxc-mother", "update_hz": 10,
     "nodes": [
      {"id": 1, "type": "audio.in", "args": [0], "pos": [40, 20]},
      {"id": 2, "type": "module", "args": ["echo"], "pos": [40, 80], "params": {"fb": 0.5}, "state": {"4": {"val": 0.7}}},
      {"id": 3, "type": "audio.out", "args": [0], "pos": [40, 140]}],
     "wires": [
      [1, 0, 2, 0],
      [2, 0, 3, 0]],
     "subs": {
      "echo": {"nodes": [...], "wires": [...]}}}

- "board" is het id van het bord waar de patch voor is ("dxc-mother", zie shared/boards.json). De app schrijft het er altijd bij; staat het er
  niet (een module), of kent de app het niet, dan blijft het gekozen bord staan.
- Bovenaan kunnen ook "samplerate" en "blocksize" staan (staan ze er niet: 48000 en 48), en "usb_in" en "usb_out"
  (kanalen USB-audio; staan ze er niet: uit).
- Een box: "id", "type" (de Direk-naam uit nodes.json, dus los van hoe de editor hem toont), "args" (getal, tekst, null = lege
  plek, {"expr": "i+2"}), "pos", en wat er verder is: "w" "h" (maat), "flip" (true: ingangen links, uitgangen rechts), "val" (stand), "learn" (MIDI-learn), "cells" (stand en MIDI-learn per cel van een matrix), "rate" (geforceerd),
  "params" (waarden van een subpatch-box), "synced" (zie subfiles.py). Het id blijft altijd hetzelfde.
- Een draad: [bron, uitgang, doel, ingang], met erachter "sample" of "block" als hij een vaste vertraging heeft. De volgorde
  telt: een lus wordt gebroken op de laatst gemaakte draad.
- Elk ding staat er een keer in. De inhoud van een subpatch staat bij zijn naam in "subs"; wat per subpatch-box eigen is (de
  standen en MIDI-learn van boxes erin) staat bij die box in "state", met als sleutel het pad van id's ("4" of "7/3"). De
  inhoud van een expressiebox volgt uit zijn tekst. Een loop- of if-box deelt niets: zijn inhoud staat in de box ("sub"). Wijkt een
  subpatch of expressiebox af van wat hieruit zou komen, dan staat zijn inhoud ook in de box, zodat er nooit iets verdwijnt.

Een subpatch-bestand (subpatchers/<naam>.direk) is een gewone patch zonder update_hz, dus los te openen. Dezelfde inhoud gaat
(zonder regeleinden) naar de MCU, zie patchpack.py.

encode/decode vertalen tussen de dict van Graph.to_dict() en die van het bestand; dumps/loads maken er tekst van."""
import copy
import functools
import json
import math
import os

from boxtext import TextError, expr_graph
from graph import INSTANCE_KEYS, RATES, sub_name
from nodespec import LOOKUP, MAXCH

FORMAT = "direk"
VERSION = 7                            # 2 = het eerste JSON-formaat, 3 en 4 = Pd-tekst, 5 = MIDI-kanalen 0..15 (tools/convert_patches.py zet ze om); 6 is 7 zonder "label" en "panel" (alleen in web/)
SETTINGS = ("update_hz", "samplerate", "blocksize", "usb_in", "usb_out")   # instellingen bij de patch; alles na update_hz alleen als het anders is dan gewoon
EXT = ".direk"
OLD_EXT = (".pd", ".json")
HAS_SUB = ("sub", "loop", "if", "expr")            # soorten boxes met inhoud
DELAYS = {"sample": "fixed_delays", "block": "block_delays"}


def with_ext(path):
    """Het pad met .direk erachter (een oude extensie, of een die er dubbel achter staat, gaat eraf)."""
    folder, name = os.path.split(path or "")
    while True:
        ext = next((e for e in (EXT,) + OLD_EXT if name.lower().endswith(e)), None)
        if ext is None:
            return os.path.join(folder, (name or "patch") + EXT)
        name = name[:-len(ext)]


def _set_own(box, own):
    """Zet stand en MIDI-learn op een box; die per cel van een oude matrix gaan naar de losse bediening in zijn subpatch."""
    if box.get("sub") is not None and "cells" in own:
        at = {b["uid"]: b for b in box["sub"]["nodes"]}
        for k, c in enumerate(own.pop("cells")):
            if k + 1 in at:
                at[k + 1].update(c)
    box.update(own)


class PatchFileError(ValueError):
    """Het bestand is geen (geldige) Direk-patch."""


# ---- schrijven ---------------------------------------------------------------------------------------------------------
def _num(v):
    """Een geheel getal zonder .0 (reken je niets mee uit, scheelt lezen)."""
    return int(v) if isinstance(v, float) and v.is_integer() and abs(v) < 1e15 else v


def _nums(x):
    if isinstance(x, dict):
        return {k: _nums(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_nums(v) for v in x]
    return _num(x)


def _split_state(g, path=(), state=None):
    """(graph-dict zonder standen en MIDI-learn, {pad: {"val": ..., "learn": ...}}), ook dieper in subpatches en loops."""
    state = {} if state is None else state
    nodes = []
    for n in g["nodes"]:
        p = path + (n["uid"],)
        own = {k: n[k] for k in INSTANCE_KEYS if n.get(k) is not None}
        if own:
            state["/".join(map(str, p))] = own
        n = {k: v for k, v in n.items() if k not in INSTANCE_KEYS}
        if n.get("sub") is not None:
            n["sub"] = _split_state(n["sub"], p, state)[0]
        nodes.append(n)
    return dict(g, nodes=nodes), state


def _body_key(g):
    return json.dumps(_nums(g), sort_keys=True)


@functools.lru_cache(maxsize=1024)
def _expr_body(text):
    """De inhoud van een expressiebox uit zijn tekst (graph-dict), of None als die tekst niet te lezen is. Een naam die geen
    node is, is een parameter of loopvariabele; bestaat die niet, dan meldt de compiler dat bij de box. Het
    resultaat is gedeeld (cache): niet wijzigen."""
    known = []
    while True:
        try:
            return expr_graph(text, known).to_dict()
        except TextError as e:
            if e.unknown is None or e.unknown in known:
                return None
            known.append(e.unknown)


class _Encoder:
    def __init__(self):
        self.keys, self.subs = {}, {}              # naam van een subpatch -> sleutel van de inhoud, en de inhoud zelf

    def graph(self, g):
        outs = {tuple(o[:3]): o[3] for o in g.get("outlets", [])}
        late = {tuple(l): word for word, key in DELAYS.items() for l in g.get(key, [])}
        return {"nodes": [self.node(n) for n in g["nodes"]],
                "wires": [[s, outs.get((s, d, slot), 0), d, slot] + ([late[(s, d, slot)]] if (s, d, slot) in late else [])
                          for s, d, slot in g["links"]]}

    def node(self, n):
        out = {"id": n["uid"], "type": n["type"]}
        if n.get("args"):
            out["args"] = _nums(n["args"])
        out["pos"] = _nums(n.get("pos", (0, 0)))
        out.update({k: _nums(n[k]) for k in ("w", "h", "flip", "val", "learn", "cells", "rate", "params", "synced") if n.get(k) is not None})
        if n.get("sub") is None:
            return out
        kind = LOOKUP[n["type"].lower()]["kind"]
        if kind == "expr" and n.get("args") and isinstance(n["args"][0], str):
            body = _expr_body(n["args"][0])
            if body is not None and _body_key(body) == _body_key(n["sub"]):
                return out
        name = sub_name(n) if kind == "sub" else None
        if name is not None:
            body, state = _split_state(n["sub"])
            key = _body_key(body)
            if name not in self.keys:
                self.keys[name], self.subs[name] = key, None       # de plek in de volgorde staat vast voor wat erin zit
                self.subs[name] = self.graph(body)
            if self.keys[name] == key:
                if state:
                    out["state"] = _nums(state)
                return out
        out["sub"] = self.graph(n["sub"])
        return out


def encode(data):
    """Graph.to_dict() (eventueel met update_hz) -> de dict van het bestand."""
    enc = _Encoder()
    out = {"format": FORMAT, "version": VERSION}
    if data.get("board"):
        out["board"] = data["board"]
    for k in SETTINGS:
        if data.get(k) is not None:
            out[k] = data[k]
    out.update(enc.graph(data))
    if enc.subs:
        out["subs"] = enc.subs
    return out


def _line(x):
    return json.dumps(x, ensure_ascii=False)


def _graph_text(g, pad):
    """De regels van "nodes" en "wires" van een graph, met pad ervoor."""
    def node(n):
        if "sub" not in n:
            return _line(n)
        head = _line({k: v for k, v in n.items() if k != "sub"})[:-1]
        return f'{head}, "sub": {{\n{_graph_text(n["sub"], pad + "  ")}}}}}'

    def rows(name, items):
        return f'{pad}"{name}": [' + ",".join(f"\n{pad} {i}" for i in items) + "]"
    return rows("nodes", [node(n) for n in g["nodes"]]) + ",\n" + rows("wires", [_line(w) for w in g["wires"]])


def dumps(data):
    """Graph.to_dict() (eventueel met update_hz) -> de tekst van het bestand."""
    return file_text(encode(data))


def file_text(f):
    """De dict van een bestand -> zijn tekst."""
    head = ", ".join(f"{_line(k)}: {_line(f[k])}" for k in ("format", "version", "board") + SETTINGS if k in f)
    text = "{" + head + ",\n" + _graph_text(f, " ")
    if "subs" in f:
        text += ',\n "subs": {' + ",".join(f'\n  {_line(k)}: {{\n{_graph_text(g, "   ")}}}' for k, g in f["subs"].items()) + "}"
    return text + "}\n"


def write(path, data):
    """Schrijft het bestand in een keer: gaat het halverwege mis (schijf vol, stroom weg), dan blijft het oude bestand heel."""
    write_text(path, dumps(data))


def write_text(path, text):
    """Zie write()."""
    path = os.path.realpath(path)                       # een link blijft een link
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ---- lezen -------------------------------------------------------------------------------------------------------------
def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_id(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _need(ok, what):
    if not ok:
        raise PatchFileError(what)


def _arg(a, where):
    if a is None or isinstance(a, str):
        return a
    if isinstance(a, dict):
        _need(isinstance(a.get("expr"), str), f"{where}: een argument heeft geen \"expr\"")
        return {"expr": a["expr"]}
    _need(_is_num(a), f"{where}: argument {a!r} is geen getal of tekst")
    return float(a)


def _own(n, where):
    """De stand en MIDI-learn van een box."""
    out = {}
    if n.get("val") is not None:
        _need(_is_num(n["val"]), f"{where}: \"val\" is geen getal")
        out["val"] = float(n["val"])
    if n.get("learn") is not None:
        lr = n["learn"]
        _need(isinstance(lr, dict) and isinstance(lr.get("kind"), str) and _is_id(lr.get("ch", 0)) and _is_id(lr.get("num", 0)),
              f"{where}: \"learn\" klopt niet")
        out["learn"] = dict(lr)
    if n.get("cells") is not None:                        # een matrix (knobs 3 4): hetzelfde per cel
        _need(isinstance(n["cells"], list) and len(n["cells"]) <= MAXCH and all(isinstance(c, dict) for c in n["cells"]),
              f"{where}: \"cells\" klopt niet")
        out["cells"] = [_own({k: c[k] for k in ("val", "learn") if k in c}, where) for c in n["cells"]]
    return out


# Oude patch: een matrix met een bus als uitgang (bus.knob 3 4) is een subpatch met losse bediening geworden, die hetzelfde doet. Type ->
# (type van een cel, maat van een cel, heeft hij grenzen, een ingang, een uitgang).
OLD_GRIDS = {"bus.slider": ("slider", (20, 80), True, True, True), "bus.knob": ("knob", (36, 50), True, False, True),
             "bus.toggle": ("toggle", (22, 22), False, True, True), "bus.trigger": ("trigger", (22, 22), False, True, True),
             "bus.num": ("num", (56, 20), True, True, True), "bus.meter": ("meter", (12, 80), False, True, False)}


def old_grid(n, where):
    """De box van een oude matrix (zoals in het bestand) als subpatch-box: de cellen (nummer 1, 2, ...), bus.split en bus.join."""
    kind, size, limits, has_in, has_out = OLD_GRIDS[n["type"].lower()]
    args = [_arg(a, where) for a in n.get("args", [])]
    _need(all(_is_num(a) and a >= 1 for a in args[:2]), f"{where}: rijen en kolommen kloppen niet")
    rows, cols = ([int(a) for a in args[:2]] if len(args) > 1 else (1, int(args[0])) if args else (1, 4))
    count, gap = rows * cols, 8
    _need(count <= MAXCH, f"{where}: te veel cellen")
    w, h = size
    nodes, links, outlets = [], [], []
    for k in range(count):
        c = {"uid": k + 1, "type": kind, "args": args[2:4] if limits else [],
             "pos": [30.0 + k % cols * (w + gap), 90.0 + k // cols * (h + 24)]}
        nodes.append(c if kind in ("toggle", "trigger") else dict(c, w=float(w), h=float(h)))
    inl, sp, jo, out = range(count + 1, count + 5)
    below = 90.0 + rows * (h + 24)
    if has_in:
        nodes += [{"uid": inl, "type": "inlet", "args": [0.0], "pos": [30.0, 10.0]},
                  {"uid": sp, "type": "bus.split", "args": [1.0] * count, "pos": [30.0, 45.0]}]
        links.append([inl, sp, 0])
    if has_out:
        nodes += [{"uid": jo, "type": "bus.join", "args": [float(count)], "pos": [30.0, below]},
                  {"uid": out, "type": "outlet", "args": [0.0], "pos": [30.0, below + 40.0]}]
        links += [[k + 1, jo, k] for k in range(count)] + [[jo, out, 0]]
    return {"version": 2, "nodes": nodes, "links": links, "outlets": outlets, "fixed_delays": []}, f"{kind}s_{rows}x{cols}"


class _Decoder:
    def __init__(self, subs):
        self.subs, self.open = subs, []            # open: de subpatches waar we in zitten (een subpatch in zichzelf kan niet)

    def graph(self, g, where):
        _need(isinstance(g, dict) and isinstance(g.get("nodes"), list) and isinstance(g.get("wires"), list),
              f"{where}: \"nodes\" of \"wires\" ontbreekt")
        nodes = [self.node(n, where) for n in g["nodes"]]
        ids = {n["uid"] for n in nodes}
        _need(len(ids) == len(nodes), f"{where}: twee boxes hebben hetzelfde id")
        out = {"version": 2, "nodes": nodes, "links": [], "outlets": [], "fixed_delays": [], "block_delays": []}
        for w in g["wires"]:
            _need(isinstance(w, list) and len(w) in (4, 5) and all(_is_id(v) and v >= 0 for v in w[:4]) and
                  (len(w) == 4 or isinstance(w[4], str) and w[4] in DELAYS), f"{where}: draad {w!r} klopt niet")
            s, o, d, slot = w[:4]
            _need(s in ids and d in ids, f"{where}: draad {w!r} gaat naar een box die er niet is")
            out["links"].append([s, d, slot])
            if o:
                out["outlets"].append([s, d, slot, o])
            if len(w) == 5:
                out[DELAYS[w[4]]].append([s, d, slot])
        for key in ("outlets", *DELAYS.values()):
            out[key].sort()
        if not out["block_delays"]:
            del out["block_delays"]
        return out

    def node(self, n, where):
        _need(isinstance(n, dict) and _is_id(n.get("id")) and n["id"] > 0 and isinstance(n.get("type"), str),
              f"{where}: een box zonder \"id\" of \"type\"")
        where = f"{where}, box {n['id']} ({n['type']})"
        if n["type"].lower() in OLD_GRIDS:
            sub, name = old_grid(n, where)
            box = {k: v for k, v in n.items() if k not in ("args", "w", "h", "cells", "val", "learn")}
            out = dict(self.node(dict(box, type="lookup", args=[]), where), type="module", args=[name], sub=sub)
            _set_own(out, _own(n, where))
            return out
        spec = LOOKUP.get(n["type"].lower())
        _need(spec is not None and not spec.get("internal"), f"{where}: deze node bestaat niet")
        args, pos = n.get("args", []), n.get("pos", [0, 0])
        _need(isinstance(args, list), f"{where}: \"args\" is geen lijst")
        _need(isinstance(pos, list) and len(pos) == 2 and all(map(_is_num, pos)), f"{where}: \"pos\" klopt niet")
        out = {"uid": n["id"], "type": n["type"], "args": [_arg(a, where) for a in args], "pos": [float(v) for v in pos]}
        for k in ("w", "h"):
            if n.get(k) is not None:
                _need(_is_num(n[k]) and n[k] > 0, f"{where}: \"{k}\" klopt niet")
                out[k] = float(n[k])
        if n.get("flip") is not None:
            _need(isinstance(n["flip"], bool), f"{where}: \"flip\" is true of false")
            out["flip"] = n["flip"]
        out.update(_own(n, where))
        if n.get("rate") is not None:
            _need(n["rate"] in RATES, f"{where}: \"rate\" is block of sample")
            out["rate"] = n["rate"]
        if n.get("params"):
            _need(isinstance(n["params"], dict), f"{where}: \"params\" klopt niet")
            out["params"] = {k: _arg(v, where) for k, v in n["params"].items()}
        if n.get("synced") is not None:
            _need(isinstance(n["synced"], str), f"{where}: \"synced\" klopt niet")
            out["synced"] = n["synced"]
        if "sub" in n or spec["kind"] in HAS_SUB:
            _need(spec["kind"] in HAS_SUB, f"{where}: deze box heeft geen inhoud")
            out["sub"] = self.body(n, spec["kind"], args, where)
        return out

    def body(self, n, kind, args, where):
        if "sub" in n:                                       # de inhoud staat in de box zelf
            return self.graph(n["sub"], where)
        if kind == "expr":
            body = _expr_body(args[0]) if args and isinstance(args[0], str) else None
            _need(body is not None, f"{where}: de expressie is niet te lezen")
            return copy.deepcopy(body)
        name = next((a for a in args if isinstance(a, str)), None)
        _need(kind == "sub" and name in self.subs, f"{where}: de inhoud ontbreekt")
        _need(name not in self.open, f"subpatch {name} bevat zichzelf")
        self.open.append(name)
        body = self.graph(self.subs[name], f"subpatch {name}")
        self.open.pop()
        state = n.get("state", {})
        _need(isinstance(state, dict), f"{where}: \"state\" klopt niet")
        for path, own in state.items():
            g, box = body, None
            for i in path.split("/"):                          # een pad naar een box die er niet meer is telt niet
                box = next((b for b in (g or {}).get("nodes", []) if str(b["uid"]) == i), None)
                g = box and box.get("sub")
            if box is not None:
                _need(isinstance(own, dict), f"{where}: \"state\" klopt niet")
                _set_own(box, _own(own, where))
        return body


def decode(f):
    """De dict van een bestand -> een dict zoals Graph.from_dict hem leest (met update_hz als die erin staat)."""
    _need(isinstance(f, dict) and f.get("format") == FORMAT and _is_id(f.get("version")), "geen Direk-patch")
    _need(f["version"] <= VERSION, f"gemaakt met een nieuwere Direk (bestandsversie {f['version']}, deze editor kent {VERSION})")
    _need(f["version"] != 5, "een patch van voor de MIDI-kanalen 1 t/m 16: zet hem om met tools/convert_patches.py")
    _need(f["version"] in (6, VERSION), f"onbekende bestandsversie {f['version']}")
    subs = f.get("subs", {})
    _need(isinstance(subs, dict), "\"subs\" klopt niet")
    try:
        out = _Decoder(subs).graph(f, "de patch")
    except RecursionError:
        raise PatchFileError("de patch is te diep genest")
    if isinstance(f.get("board"), str) and f["board"]:
        out["board"] = f["board"]
    for k in SETTINGS:
        if _is_num(f.get(k)):
            out[k] = f[k]
    return out


def is_patch_text(text):
    """Lijkt de tekst op een .direk-bestand? (Of hij klopt, zegt loads.)"""
    return text.lstrip().startswith("{") and f'"format": "{FORMAT}"' in text[:200]


def loads(text):
    """De tekst van een bestand -> een dict zoals Graph.from_dict hem leest. Gooit PatchFileError."""
    if text.lstrip().startswith("#N canvas"):
        raise PatchFileError("een oude .pd-patch: zet hem om met tools/convert_patches.py")
    try:
        f = json.loads(text)
    except ValueError as e:
        raise PatchFileError(f"geen Direk-patch ({e})")
    except RecursionError:
        raise PatchFileError("de patch is te diep genest")
    if isinstance(f, dict) and "format" not in f and "nodes" in f:
        raise PatchFileError("een oude .json-patch: zet hem om met tools/convert_patches.py")
    return decode(f)


def read(path):
    """Leest een bestand. Gooit OSError of PatchFileError."""
    with open(path, encoding="utf-8") as f:
        try:
            return loads(f.read())
        except UnicodeDecodeError:
            raise PatchFileError("geen Direk-patch (geen tekst)")
