"""Het bestandsformaat van Direk: Pd-tekst (.pd), met Direk als dialect van Pd. Zonder GUI.

dict_to_pd(data) en pd_to_dict(text) vertalen tussen de dict van Graph.to_dict() (met update_hz en rates erbij) en Pd-tekst.
Zo staat het in het bestand:

- een box:            #X obj x y naam args @attributen, f breedte;
- een draad:          #X connect bron uitgang doel ingang;
- een subpatch:       #N canvas ...; (boxes, draden) #X restore x y pd naam k=v @attributen;
  (een andere box met een subgraph, zoals [for i 0 8]: #X restore x y for i 0 8;)
- commentaar:         #X text x y tekst;
- GUI-boxen zijn de Pd-GUI-objecten: toggle = tgl, trigger = bng, slider = vsl, numbox = nbx, meter = vu, num = floatatom.
  Daarop kunnen geen @-attributen (Pd negeert dan al hun velden): de naam staat in het label-veld, MIDI-learn in het
  receive-veld (midi.<kind>.<ch>.<num>). Kan een GUI-box niet zo (bijv. een geforceerde rate), dan wordt het een gewone box.
- vertraging op een draad: een eigen box in de draad, [wire.z] (vaste vertraging) of [wire.zb] (blokvertraging); bij het
  lezen weer een gemarkeerde draad.
- de patch zelf: [direk/daisy version 4 update_hz 10 rates 1], als laatste box van het bovenste canvas.

Argumenten: een getal, een woord, {"expr": e} = "=e", een lege plek (None) = "=". Attributen: @name n, @learn kind ch num,
@block / @sample, @val v, @w px, @h px, @synced hash, @nr n (in- of uitgang van een subpatch: Pd maakt geen
[inlet 1], wel [inlet @nr 1]; Pd zelf nummert ze van links naar rechts). Parameters van een subpatch: k=v (zoals [echo time_ms=6]).
De uid's worden bij het lezen 1, 2, 3, ... in de volgorde van het bestand (de volgorde van de uid's bij het schrijven)."""
import math
import re

from nodespec import LOOKUP, NO_NUM, arg_slots, pd_name, spec_for

FORMAT_VERSION = 4                     # 2 = het JSON-formaat; 4: standaardwaarden van ingangen zoals in Pd/cyclone
META = "direk/daisy"                   # het platform en de instellingen van de patch
WIRE_Z, WIRE_ZB = "wire.z", "wire.zb"
RATE_WORDS = ("block", "sample")
CANVAS = "#N canvas 0 50 1000 700 12;"
IEM_COLORS = ["#fcfcfc", "#000000", "#000000"]
NBX_DEFAULT = (5, 14)                  # nbx zonder eigen maat: 5 cijfers, 14 px hoog (zoals Pd)


class PdFileError(ValueError):
    pass


COMMA = ","                            # een losse komma in een bericht (de scheiding voor ', f 12')


class _Comma(str):
    pass


# ---- tekst <-> berichten ---------------------------------------------------------------------------------------------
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


def esc(s):
    """Een woord zoals Pd het schrijft: spatie, komma, puntkomma, $ en \\ ontsnapt."""
    out = []
    for c in str(s):
        if c in " ,;$\\":
            out.append("\\")
        out.append(c)
    return "".join(out) or "\\ "


def num(v):
    v = float(v)
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    r = repr(v)
    return r[:-2] if r.endswith(".0") else r


def is_num(tok):
    if isinstance(tok, _Comma) or tok.lower() in ("inf", "-inf", "+inf", "nan", "infinity", "-infinity"):
        return False
    try:
        return math.isfinite(float(tok))
    except ValueError:
        return False


def arg_out(a):
    if a is None:
        return "="
    if isinstance(a, dict):
        return "=" + esc(a["expr"])
    if isinstance(a, str):
        return esc(a)
    return num(a)


def arg_in(tok):
    if tok == "=":
        return None
    if tok.startswith("=") and len(tok) > 1:
        return {"expr": tok[1:]}
    return float(tok) if is_num(tok) else tok


# ---- schrijven -------------------------------------------------------------------------------------------------------
def _wsize(widget):
    """Standaardmaat (breedte, hoogte) van een GUI-box in de editor. Pas hier geladen: canvas_base laadt via de code editor
    compiler, en compiler laadt (via patchpack) dit bestand."""
    from canvas_base import WIDGET_SIZE
    return WIDGET_SIZE[widget][0]


def _chars(w):
    from canvas_base import CHAR_W, TEXT_PAD
    return max(1, round((float(w) - 2 * TEXT_PAD) / CHAR_W))


def _px(chars):
    from canvas_base import CHAR_W, TEXT_PAD
    return float(int(chars) * CHAR_W + 2 * TEXT_PAD)


def _learn_rcv(lr):
    if not lr:
        return "empty"
    parts = ["midi", str(lr.get("kind", "cc")), num(lr.get("ch", 0))]
    if "num" in lr:
        parts.append(num(lr["num"]))
    return ".".join(parts)


def _learn_from_rcv(s):
    if not s.startswith("midi.") or s.count(".") < 2:
        return None
    p = s.split(".")
    lr = {"kind": p[1], "ch": int(float(p[2]))}
    if len(p) > 3:
        lr["num"] = int(float(p[3]))
    return lr


_AUTO_STEMS = None


def _auto_stems():
    """Wat de code editor als naam verzint: de tekstnaam van elk type (mul, knob, ...), de namen van uitgangen, en c/uit/in/
    out/x/sub. Een naam is automatisch als hij zo'n stam is met een nummer erachter (mul1, split_01, metro1_01)."""
    global _AUTO_STEMS
    if _AUTO_STEMS is None:
        from textparse import text_name                       # hier: pdfile wordt geladen voor textparse
        st = {"c", "uit", "in", "out", "x", "sub"}
        for spec in LOOKUP.values():
            try:
                st.add(text_name(spec).split(".")[-1])
            except ValueError:
                pass
            st.update(o["name"] for o in spec.get("outs", []) if o.get("name"))
        _AUTO_STEMS = st
    return _AUTO_STEMS


_AUTO_RE = re.compile(r"^([A-Za-z_]*?[A-Za-z])(\d*)(?:_\d+)?\d+$")


def own_name(n):
    """De naam van een box zoals hij in het bestand komt: alleen een zelfgekozen naam (uit de code editor). Namen die de code
    editor zelf verzint (mul1, knob3, c12, ...) maakt hij bij het openen opnieuw; die schrijven we niet weg."""
    name = n.get("name")
    if not name:
        return None
    stems = set(_auto_stems())
    if n.get("type") == "patcher" and n.get("args") and isinstance(n["args"][0], str):
        stems.add(n["args"][0])                               # een subpatch heet naar zijn naam (metro1_01)
    for part in str(name).split(","):
        m = _AUTO_RE.match(part)
        if part and not (m and m.group(1) in stems):
            return name                                       # een deel is zelfgekozen: alles bewaren (de volgorde telt)
    return None


def _label(n):
    nm = own_name(n)
    return esc(nm) if nm else "empty"


def _iem(n):
    """De velden van een Pd-GUI-object voor deze box, of None als hij niet zo kan (dan wordt het een gewone box)."""
    t, args = n["type"], n.get("args") or []
    if n.get("rate") or n.get("params") or n.get("sub") is not None:
        return None
    w, h, val = n.get("w"), n.get("h"), n.get("val")
    snd, rcv, lbl = "empty", _learn_rcv(n.get("learn")), _label(n)
    lab = [lbl, "0", "-8", "0", "10"]
    if t == "toggle" and not args:                     # tgl size init snd rcv lbl ldx ldy font fs bcol fcol lcol on nonzero
        size = round(w) if w is not None else _wsize("toggle")[0]
        return ["tgl", str(size), "1", snd, rcv] + lab + IEM_COLORS + [num(val or 0), "1"]
    if t == "trigger" and not args and val is None:    # bng size hold interrupt init snd rcv lbl ldx ldy font fs bcol fcol lcol
        size = round(w) if w is not None else _wsize("trigger")[0]
        return ["bng", str(size), "250", "50", "0", snd, rcv] + lab + IEM_COLORS
    if t == "slider" and len(args) in (0, 2) and all(isinstance(a, float) for a in args):
        lo, hi = (args or [0.0, 1.0])
        dw, dh = _wsize("slider")
        sw, sh = (round(w) if w is not None else dw), (round(h) if h is not None else dh)
        pos = 0 if val is None or hi == lo else round((float(val) - lo) / (hi - lo) * (sh - 1) * 100)
        # vsl w h min max log init snd rcv lbl ldx ldy font fs bcol fcol lcol val steady
        return ["vsl", str(sw), str(sh), num(lo), num(hi), "0", "1", snd, rcv] + lab + IEM_COLORS + [str(pos), "1"]
    if t == "numbox" and len(args) in (0, 2) and all(isinstance(a, float) for a in args):
        lo, hi = (num(args[0]), num(args[1])) if args else ("-1e+37", "1e+37")
        digits = _chars(w) if w is not None else NBX_DEFAULT[0]
        sh = round(h) if h is not None else NBX_DEFAULT[1]
        # nbx digits h min max log init snd rcv lbl ldx ldy font fs bcol fcol lcol val log_height
        return ["nbx", str(digits), str(sh), lo, hi, "0", "1", snd, rcv] + lab + IEM_COLORS + [num(val or 0), "256"]
    if t == "meter" and not args and val is None and not n.get("learn"):
        dw, dh = _wsize("meter")
        sw, sh = (round(w) if w is not None else dw), (round(h) if h is not None else dh)
        return ["vu", str(sw), str(sh), "empty", lbl, "-1", "-8", "0", "10", "#404040", "#000000", "1", "0"]
    return None


def _attrs(n, width_attr):
    out = []
    nm = own_name(n)
    if nm:                                            # zelfgekozen namen uit de code editor: "a,b" als losse woorden (Pd 0.52 bewaart geen komma in een woord)
        out += ["@name"] + [esc(v) for v in str(nm).split(",") if v]
    lr = n.get("learn")
    if lr:
        out += ["@learn", esc(lr.get("kind", "cc")), num(lr.get("ch", 0))] + ([num(lr["num"])] if "num" in lr else [])
    if n.get("rate") in RATE_WORDS:
        out.append("@" + n["rate"])
    if n.get("val") is not None:
        out += ["@val", num(n["val"])]
    if width_attr and n.get("w") is not None:
        out += ["@w", num(round(n["w"]))]
    if n.get("h") is not None:
        out += ["@h", num(round(n["h"]))]
    if n.get("synced"):
        out += ["@synced", esc(n["synced"])]
    return out


def _comment_words(text):
    """Woorden van commentaar zoals Pd ze bewaart: een komma of puntkomma is een eigen woord ('a, b' -> a \\, b)."""
    out = []
    for w in str(text).split():
        while w and w[-1] in ",;":
            tail = []
            while w and w[-1] in ",;":
                tail.insert(0, w[-1])
                w = w[:-1]
            out += ([w] if w else []) + tail
            w = ""
        if w:
            out.append(w)
    return out


def _comment_text(words):
    text = " ".join(words)
    return text.replace(" ,", ",").replace(" ;", ";").strip()


def _pd_form(n, spec, wired, outs_used):
    """(Pd-naam, argumenten) als de box in Pd/cyclone een box met dezelfde betekenis heeft, anders None.
    Pd telt kanalen vanaf 1 (adc~ 1 = adc 0). De standaardwaarden van de ingangen zijn die van Pd/cyclone (nodes.json)."""
    pd = spec.get("pd") if spec else None
    if not pd:
        return None
    if pd.get("outs") is not None and outs_used > pd["outs"]:   # dac geeft zijn signaal door, dac~ heeft geen uitgang
        return None
    args = list(n.get("args") or [])
    if any(a is None or isinstance(a, dict) for a in args):    # lege plek of uitdrukking (dac i+2): kan Pd niet
        return None
    strs = [a for a in args if isinstance(a, str)]
    if len(strs) > len(spec["strs"]) - len(pd.get("no_strs", [])):   # read met een modus: tabread~ kent dat niet
        return None
    args = args[len(strs):]
    slots = arg_slots(spec)
    base = pd.get("imm_base", 0)
    if spec.get("cname") in ("ADC_MULTI", "DAC_MULTI"):    # adc~ 1 3: elk kanaal telt vanaf 1
        return pd["name"], [float(a) + base for a in args]
    if spec["imm"]:
        k = len(slots)
        if len(args) == k:
            args.append(float(spec["imm"]["default"]))
        if k < len(args):
            args[k] = float(args[k]) + base
    return pd["name"], strs + args


def _from_pd_form(node, spec):
    """Omgekeerde van _pd_form: kanalen terug vanaf 0, en standaardwaarden van ingangen achteraan weg (zoals de box ze
    zelf zou hebben; [*~ 1] wordt [*])."""
    args = node["args"]
    strs = [a for a in args if isinstance(a, str)]
    rest = args[len(strs):]
    slots = arg_slots(spec)
    if spec["imm"] and len(slots) < len(rest) and isinstance(rest[len(slots)], float):
        rest[len(slots)] -= (spec.get("pd") or {}).get("imm_base", 0)   # het kanaal blijft staan: [dac~ 1] = [dac 0]
    if len(rest) <= len(slots):
        while rest and isinstance(rest[-1], float) and rest[-1] == float(spec["inputs"][slots[len(rest) - 1]]["default"]):
            rest.pop()
    node["args"] = strs + rest


def _box_words(n, wired=frozenset(), outs_used=0):
    """De woorden van een gewone box of van de restore-regel van een subpatch (zonder positie). wired: de ingangen met een
    draad, outs_used: het aantal uitgangen dat gebruikt wordt (de hoogste + 1)."""
    t = n["type"]
    spec = spec_for(t.lower(), n.get("args")) if t.lower() in LOOKUP else None
    kind = spec["kind"] if spec else None
    form = _pd_form(n, spec, wired, outs_used) if kind != "port" else None
    if t == "patcher":
        words = ["pd"] + [arg_out(a) for a in n.get("args") or []]
    elif t == "const" and len(n.get("args") or []) == 1 and isinstance(n["args"][0], float):
        words = ["sig~", num(n["args"][0])]            # een constante: in Pd [sig~ 0.5]
    elif form is not None:
        words = [esc(form[0])] + [arg_out(a) for a in form[1]]
    elif kind == "port":                               # [inlet~ mix @nr 1]: Pd maakt geen [inlet~ 1], wel een met een woord ervoor
        args = n.get("args") or []
        words = [esc(pd_name(spec))] + [arg_out(a) for a in args if isinstance(a, str)]
        for a in args:
            if not isinstance(a, str):
                words += ["@nr", arg_out(a)]
    else:
        words = [esc(t)] + [arg_out(a) for a in n.get("args") or []]
    for k, v in (n.get("params") or {}).items():
        words.append(esc(k) + "=" + arg_out(v))
    widget = spec is not None and spec.get("widget")
    words += _attrs(n, width_attr=bool(widget) or kind == "sub" or n.get("sub") is not None)
    if n.get("w") is not None and not widget and n.get("sub") is None and kind != "sub":
        words += [COMMA, "f", str(_chars(n["w"]))]
    return words


def _line(words):
    out = ""
    for w in words:
        if w is COMMA or isinstance(w, _Comma):
            out += ","
        else:
            out += (" " if out else "") + w
    return out + ";"


def _canvas_lines(g, top_name, meta=None):
    """Regels van een canvas (zonder de #N-regel en de restore): boxes, draadboxes, meta, draden."""
    lines, idx = [], {}
    nodes = g.get("nodes", [])
    wired, used = {}, {}                              # per box: ingangen met een draad, en hoeveel uitgangen gebruikt worden
    _outs = {tuple(o[:3]): o[3] for o in g.get("outlets", [])}
    for l in g.get("links", []):
        wired.setdefault(l[1], set()).add(l[2])
        used[l[0]] = max(used.get(l[0], 0), _outs.get(tuple(l), 0) + 1)
    for k, n in enumerate(nodes):
        idx[n["uid"]] = k
        x, y = (round(float(c)) for c in n.get("pos", (0, 0)))
        t = n["type"]
        if n.get("sub") is not None:
            name = esc(next((a for a in n.get("args") or [] if isinstance(a, str)), None) or t)
            lines.append(f"#N canvas 0 50 600 400 {name} 0;")
            lines += _canvas_lines(n["sub"], name)
            lines.append(_line(["#X", "restore", str(x), str(y)] + _box_words(n)))
            continue
        if t == "comment":
            text = (n.get("args") or [""])[0] or ""
            words = [esc(w) for w in _comment_words(text)] + _attrs(dict(n, val=None), width_attr=False)
            if n.get("w") is not None:
                words += [COMMA, "f", str(_chars(n["w"]))]
            lines.append(_line(["#X", "text", str(x), str(y)] + (words or ["\\ "])))
            continue
        if t == "num" and not n.get("args") and not n.get("learn") and not n.get("rate") and n.get("val") is None:
            width = _chars(n["w"]) if n.get("w") is not None else 0
            label = esc(own_name(n)) if own_name(n) else "-"
            lines.append(_line(["#X", "floatatom", str(x), str(y), str(width), "0", "0", "0", label, "-", "-", "0"]))
            continue
        iem = _iem(n)
        if iem is not None:
            lines.append(_line(["#X", "obj", str(x), str(y)] + iem))
            continue
        lines.append(_line(["#X", "obj", str(x), str(y)] + _box_words(n, wired.get(n["uid"], frozenset()), used.get(n["uid"], 0))))
    links = [tuple(l) for l in g.get("links", [])]
    outs = {tuple(o[:3]): o[3] for o in g.get("outlets", [])}
    delays = {tuple(l): WIRE_Z for l in g.get("fixed_delays", [])}
    delays.update({tuple(l): WIRE_ZB for l in g.get("block_delays", [])})
    pos = {n["uid"]: n.get("pos", (0, 0)) for n in nodes}
    k = len(nodes)
    conns = []
    for l in links:
        s, d, slot = l
        o = outs.get(l, 0)
        if l in delays:                                   # vertraging op de draad: een box in de draad
            (x0, y0), (x1, y1) = pos[s], pos[d]
            lines.append(_line(["#X", "obj", str(round((x0 + x1) / 2)), str(round((y0 + y1) / 2)), delays[l]]))
            conns.append((idx[s], o, k, 0))
            conns.append((k, 0, idx[d], slot))
            k += 1
        else:
            conns.append((idx[s], o, idx[d], slot))
    if meta:
        ys = [float(p[1]) for p in pos.values()] or [0.0]
        lines.append(_line(["#X", "obj", "10", str(round(max(ys) + 60)), META] + meta))
    lines += [f"#X connect {a} {b} {c} {d};" for a, b, c, d in conns]
    return lines


def dict_to_pd(data):
    """Patch-dict (Graph.to_dict(), eventueel met update_hz en rates) -> Pd-tekst."""
    meta = ["version", str(FORMAT_VERSION)]
    for key in ("update_hz", "rates"):
        if data.get(key) is not None:
            meta += [key, num(data[key])]
    return "\n".join([CANVAS] + _canvas_lines(data, "patch", meta)) + "\n"


def graph_to_pd(g):
    """Alleen een graph-dict (een subpatch-bestand, een abstractie): de meta alleen met de versie."""
    return "\n".join([CANVAS] + _canvas_lines(g, "patch", ["version", str(FORMAT_VERSION)])) + "\n"


# ---- lezen -----------------------------------------------------------------------------------------------------------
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
        n = {"type": "numbox", "args": [] if (lo, hi) == (-1e37, 1e37) else [lo, hi], "pos": [x, y]}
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
        t = "patcher"
    spec = LOOKUP.get(t.lower())
    sub_kind = spec is not None and spec["kind"] == "sub"
    args, params = [], {}
    for w in words[1:]:
        if sub_kind and "=" in w and not w.startswith("="):
            k, v = w.split("=", 1)
            params[k] = arg_in(v)
        else:
            args.append(arg_in(w))
    if spec is not None and spec["name"] in ("adc", "dac") and spec["imm"] and spec.get("pd") \
            and t.lower() == spec["pd"]["name"].lower() and sum(not isinstance(a, str) for a in args) >= 2:
        base = spec["pd"].get("imm_base", 0)                    # adc~ 1 3: meerdere kanalen, terug naar de Direk-vorm (adc 0 2)
        node.update(type=spec["name"], args=[a - base for a in args] + node.pop("nrs", []))
        if width is not None:
            node["w"] = _px(width)
        return node
    node.update(type=spec["name"] if spec else t, args=args + node.pop("nrs", []))
    if spec is not None and spec.get("pd") and t.lower() == spec["pd"]["name"].lower() and spec["kind"] != "port":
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
            elif words and words[0] == META:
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


def is_pd_text(text):
    return text.lstrip().startswith("#N canvas")
