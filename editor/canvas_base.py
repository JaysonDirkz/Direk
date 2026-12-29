"""Canvas zonder de klasse zelf: maten, boxtekst lezen en maken, de keuzelijst, draadvormen, vrije plekken en de
patch als JSON. MAX_NODES zet de editor op de limiet van de MCU: lees hem als canvas_base.MAX_NODES."""
import difflib
import functools
import itertools
import json
import math
import random
import re
from dataclasses import dataclass
from typing import Optional

from compiler import (Graph, GraphError, LOOKUP, SYSEX_TEXT, TYPES, arg_names, arg_slots, cells_dict, eval_expr, is_expr,
    macro_error, max_args, mc_args_error, mc_role, port_nr, count_error)
from boxtext import TextError, box_from_text, box_to_text
from patchfile import is_patch_text, loads
from protocol import SPEC


MAX_NODES = SPEC["limits"]["out_cells"]


CHAR_W = 7        # breedte van een teken in het standaardlettertype van Dear PyGui (13 px)


TEXT_PAD = 5


WRAP_PAD = 5                           # zo weinig ruimte mag er naast de tekst overblijven voor hij naar een volgende regel gaat


BOX_H = 20


LINE_H = 14                            # extra hoogte per regel van een box met meerdere regels (expressiebox)


MIN_W = 36


NUM_W, NUM_MIN = 62, 28                            # getalbox: standaard- en minimumbreedte


KNOB_HEAD = 16                                    # knob: hoogte van de kop (waarde, daar sleep je de box)


# standaard- en minimumgrootte van de bedieningsboxen (breedte, hoogte); een box die hier niet staat is een gewone tekstbox
WIDGET_SIZE = {"slider": ((28, 110), (18, 18)), "knob": ((52, 70), (36, 50)), "toggle": ((24, 24), (16, 16)),
               "trigger": ((24, 24), (16, 16)), "momentary": ((24, 24), (16, 16)), "meter": ((18, 100), (10, 30))}


# een matrix (knobs 3 4): standaard- en minimumgrootte van een cel, ruimte tussen de cellen en tot de rand
CELL_SIZE = {"slider": ((22, 80), (10, 10)), "knob": ((34, 34), (18, 18)), "toggle": ((22, 22), (10, 10)), "trigger": ((22, 22), (10, 10)),
             "momentary": ((22, 22), (10, 10)),
             "num": ((54, 18), (30, 16))}


CELL_GAP, CELL_PAD = 3, 6
GRID_TITLE_H = 13                                    # strook met de naam boven de cellen van een matrix (knobs steps 4 2)
GRID_TITLE_PX, GRID_TITLE_CHAR_W = 11, 5.7            # lettermaat daarvan, en de breedte van een teken


PANEL_KINDS = ("sub", "if", "loop")               # boxen die de bediening uit hun inhoud laten zien


PANEL_GAP, PANEL_PAD = 6, 6                       # die bediening: ruimte tussen de onderdelen (hoogstens) en tot de rand


TAG_H = 17        # geleerde bedieningsbox: hoogte van de strook onderin met kanaal en nummer (bijv. 'CC74 k3')


TAG_CHAR_W = CHAR_W   # die tekst heeft hetzelfde lettertype als de naam van een box (13 px)


VALUE_DRAG_PX = 150                               # knob: zoveel pixels slepen = het hele bereik (Shift: tien keer zo fijn)


NUM_DRAG_PX = 2                                   # getalbox: zoveel pixels slepen = een stap van het cijfer dat je vastpakte


def num_text(v, n) -> str:
    """Getal v in hoogstens n tekens: zoveel cijfers achter de punt als er passen (een float32 heeft er ongeveer 7 die tellen), zonder
    nullen aan het eind. Past het deel voor de punt niet, dan als 1.2e6."""
    if not math.isfinite(v):
        return str(v)[:n]
    lead = math.floor(math.log10(abs(v))) if v else 0
    for d in range(max(0, min(10, 6 - lead)), -1, -1):
        t = f"{v:.{d}f}"
        t = t.rstrip("0").rstrip(".") if d else t
        if len(t) <= n:
            return "0" if t == "-0" else t
    for d in range(5, -1, -1):
        m, e = f"{v:.{d}e}".split("e")
        t = (m.rstrip("0").rstrip(".") if d else m) + f"e{int(e)}"
        if len(t) <= n:
            return t
    return "#" * n


def _num_parts(t):
    """(eerste cijfer, plek van de punt, einde van de cijfers, exponent) van een tekst uit num_text."""
    m, _, e = t.partition("e")
    return (1 if m[:1] == "-" else 0), (m.index(".") if "." in m else len(m)), len(m), int(e or 0)


def num_unit(v, i, n) -> float:
    """De stap van het cijfer op plek i van getal v in een box van n tekens: 100 bij het honderdtal, 0.01 bij de tweede plek achter
    de punt. Rechts van het laatste cijfer telt door: daar staan de nullen die niet getekend worden."""
    t, lead = num_text(v, n), math.floor(math.log10(abs(v))) if v else 0
    if "#" in t or not math.isfinite(v):
        return 10.0 ** (lead if math.isfinite(v) else 0)
    first, dot, end, e = _num_parts(t)
    i = max(first, min(i, end - 1 if e else n - 1))
    if i == dot:
        i -= 1                                                       # op de punt: het cijfer ervoor
    k = dot - 1 - i if i < dot else dot - i
    return 10.0 ** (k + e if e else max(k, lead - 6))                # fijner dan 7 cijfers bestaat niet in een float32


def num_digit(v, unit, n) -> int:
    """Op welke plek in num_text(v, n) het cijfer met stap `unit` staat (kan rechts van de tekst zijn), of -1."""
    t = num_text(v, n)
    if "#" in t or not math.isfinite(v):
        return -1
    first, dot, end, e = _num_parts(t)
    k = round(math.log10(unit)) - e
    i = dot - 1 - k if k >= 0 else dot - k
    return i if first <= i < (end if e else n) else -1


IO_W = 9          # breedte die een in- of uitgang inneemt


IO_H = 3


IO_GAP = 3        # minimale ruimte tussen twee ingangen


HIT = 4           # extra raakzone in pixels (draden)


IO_PAD_X = 6      # extra raakzone links/rechts van een in- of uitgang


IO_R = 2.5        # straal van de cirkel van een in- of uitgang


IO_OUT = 4        # zo ver buiten de rand van de box ligt het midden van die cirkel (er zit dus wat ruimte tussen); daar begint een draad (router.PIN_R)


IO_PAD_Y = 15     # raakzone buiten de box bij in- en uitgangen (de cirkel en wat ruimte)


BOX_ROUND = 4     # afronding van de hoeken van een box


WIRE_R = 8        # straal van de bochten in een draad (kleiner als de stukken ernaast kort zijn)


HOP_R = 5         # straal van het boogje waarmee een horizontaal stuk over een verticale draad springt


RESIZE_ZONE = 5   # raakzone van de rechterrand (gedraaid: de onderrand) om een tekstbox te schalen


RESIZE_SNAP = 4   # laat je de box zo dicht bij zijn gewone breedte los, dan volgt hij de tekst weer


EDGE = 5          # bedieningsbox: raakzone langs de rand; rechts en onder om te schalen, links en boven om te verslepen


SQUARE = ("toggle", "trigger", "momentary")   # altijd vierkant


SNAP_D = 6        # bij het slepen van een box: uitlijnen op andere boxes binnen zoveel pixels


SNAP_PIN = 10     # bij het slepen van een box: een ingang recht onder de uitgang waar zijn draad vandaan komt (en andersom)


CLICK_SLOP = 4    # een aansluiting aanklikken zonder verder te bewegen dan dit: de draad blijft aan de muis hangen
GRAB = 9          # een geselecteerde draad bij zijn uiteinde pakken: raakzone in pixels


SNAP = 18         # bij loslaten van een draad: dichtstbijzijnde ingang binnen zoveel pixels wordt gekozen


GAP = 8           # ruimte tussen twee boxes die je neerzet (ze overlappen nooit); minstens 2 * router.MARGIN


FREE_RADII = (200, 800, 3200, 12800)   # zoeken naar de dichtstbijzijnde vrije plek: steeds grotere straal (pixels)


# klikteller van de triggers: elke klik een nieuwe stand (de MCU geeft een puls als de stand verandert). Een willekeurig
# begin, zodat een klik na het herstarten van de editor niet toevallig dezelfde stand geeft als wat de MCU nog kent.
_HITS = itertools.count(random.randint(1, 1000000))


EXPR_ID = LOOKUP["expr"]["id"]


NAMES = LOOKUP    # getypte naam (kleine letters, incl. aliassen) -> node-spec


# In- en uitgangen van de MCU: deze boxes krijgen een eigen kleur in de editor
AUDIO_IO = {"audio.in", "audio.out", "bus.audio.in", "bus.audio.out", "usb.in", "usb.out", "digital.in", "digital.out", "analog.in", "analog.out"}


# MIDI-boxes: wat er geleerd/gekoppeld kan worden. 'cc' = kanaal + controllernummer, 'note'/'bend' = alleen het kanaal
MIDI_BIND = {"midi.cc": "cc", "midi.ccout": "cc", "midi.note": "note",
             "midi.noteout": "note", "midi.bend": "bend", "midi.in": "raw",
             "midi.nrpn": "nrpn", "midi.nrpnout": "nrpn"}


MIDI_OUT = {"midi.ccout", "midi.noteout", "midi.nrpnout"}


class BoxTextError(ValueError):
    pass


def fmt_arg(v):
    if is_expr(v):                                   # uitdrukking in een loopvariabele (i+2)
        return v["expr"].replace(" ", "")
    return v if isinstance(v, str) else f"{float(v):g}"


EXPR_TOKEN = re.compile(r"[A-Za-z_0-9.+*/%()-]+")


def box_text(spec, args):
    if spec["kind"] == "expr":                        # expressiebox: de expressie zelf
        return args[0] if args else ""
    if spec["kind"] == "comment":                     # commentaar: // tekst
        return ("// " + args[0]) if args and args[0] else "//"
    if spec["name"] == "const":                       # een constante is gewoon het getal
        return fmt_arg(args[0] if args else spec["args"][0]["default"])
    if spec["kind"] == "param":                       # parameter: [fb 0.5], [n 5*samplerate]
        return " ".join([args[0] if args else "?"] + [fmt_arg(a) for a in args[1:2]])
    if spec["kind"] == "sub":                         # een subpatch: alleen zijn naam
        return next((a for a in args if isinstance(a, str)), None) or "sub"
    if spec["kind"] == "port":                        # [in 0], [out 1 mix]: nummer, en een naam als die er is
        nr = port_nr({"args": args})
        name = next((a for a in args if isinstance(a, str)), None)
        return " ".join(["in" if spec["name"] == "inlet" else "out"] + ([str(nr)] if nr is not None else []) + ([name] if name else []))
    if any(a is None for a in args) or spec is SYSEX_TEXT:   # een lege plek en tekst kan alleen in de tekstnotatie
        return box_to_text(spec, args)
    return " ".join([spec["name"]] + [fmt_arg(v) for v in args])


def memo(fn):
    """Onthoudt de uitkomst van een methode over de indeling zolang de patch niet verandert (zie Canvas.freeze)."""
    name = fn.__name__

    @functools.wraps(fn)
    def wrapper(self, *args):
        c = self._frozen
        if c is None:
            return fn(self, *args)
        key = (name,) + args
        try:
            return c[key]
        except KeyError:
            c[key] = out = fn(self, *args)
            return out
    return wrapper


def pin_space(n):
    """Zoveel ruimte hebben n in- of uitgangen naast elkaar minstens nodig."""
    return n * IO_W + max(0, n - 1) * IO_GAP


def box_width(text, n_inputs=0):
    return max(MIN_W, max(len(t) for t in text.split("\n")) * CHAR_W + 2 * TEXT_PAD, pin_space(n_inputs))


@functools.lru_cache(maxsize=4096)
def wrap_text(text, width):
    """De tekst van een box van `width` breed, met regeleinden waar hij niet past: bij een spatie, of in een expressie achter
    een komma, haakje of operator. Een stuk zonder zo'n plek blijft heel (de box wordt dan niet smaller)."""
    cols = int((width - 2 * WRAP_PAD) // CHAR_W)
    out = []
    for line in text.split("\n"):
        cur = ""
        for part in WRAP_PART.findall(line):
            if cur and len((cur + part).rstrip()) > cols:
                out.append(cur.rstrip())
                cur = part.lstrip()
            else:
                cur += part
        out.append(cur.rstrip())
    return "\n".join(out)


WRAP_PART = re.compile(r"\s*(?:[^\s,()]+[,()]*|[,()]+)")    # een woord, met de komma's en haakjes erachter


def box_height(text):
    """Hoogte van een box met deze tekst: een regel is BOX_H, elke regel meer LINE_H."""
    return BOX_H + text.count("\n") * LINE_H


def parse_box_text(text, loopvars=()):
    """'clip 0 0.5' -> (node-spec, [0.0, 0.5]). Met haakjes is het een expressie (clip(, 0, 0.5), zie
    boxtext.box_from_text), bedoeld voor boxes met meerdere nodes op een regel. Gooit BoxTextError met een leesbare
    melding. loopvars: de loopvariabelen op deze plek (in een loop-box): dan mag een getal ook een uitdrukking zijn (dac i+2)."""
    st = text.strip()
    words = st.replace(",", ".").split()
    if len(words) == 2 and words[0].lower() == "sub" and words[1].isidentifier():   # [sub naam]: een nieuwe lege subpatch
        return LOOKUP["module"], [words[1]]                           # (sub of sub 3 blijft aftrekken)
    if words and words[0].lower() in PORT_WORDS and "(" not in st:      # [in 0], [in 0 naam], [out 1]
        nrs = [w for w in words[1:] if _is_number(w)]
        names = [w for w in words[1:] if not _is_number(w)]
        if len(nrs) > 1 or len(names) > 1 or any(not float(w).is_integer() or float(w) < 0 for w in nrs):
            raise BoxTextError(f"{words[0]}: een nummer (0, 1, ...) en eventueel een naam, bijv. {words[0]} 0 mix")
        return LOOKUP[PORT_WORDS[words[0].lower()]], names + [float(int(float(w))) for w in nrs]
    if ("(" in st or "\n" in st) and not st.startswith("//") and st.lower().split(" ")[0] not in ("comment", "for", "loop"):
        try:
            return box_from_text(st, loopvars)
        except TextError as e:
            raise BoxTextError(e.args[0])
    spec, args = _parse_own(text, loopvars)
    if spec["kind"] == "expr":                         # alleen om te laden; een expressiebox typ je met haakjes
        raise BoxTextError("typ een expressie met haakjes, bijv. wrap(adc(0) + 5)")
    return spec, args


FREE_NOT = {"in", "out", "blk", "sub", "for", "return", "if", "param", "loop", "comment"}   # nooit een parameternaam


PORT_WORDS = {"in": "inlet", "inlet": "inlet", "out": "outlet", "outlet": "outlet"}


def _is_number(w):
    try:
        float(w)
        return True
    except ValueError:
        return False


def _parse_own(text, loopvars=()):
    """De gewone boxnotatie: naam en argumenten met spaties ('clip 0 0.5', 'p verb', 'for i 0 8', '0.5')."""
    st = text.strip()
    if st.startswith("//") or st.lower().split(" ")[0] == "comment":      # commentaar: de rest is de tekst (met spaties)
        rest = st[2:] if st.startswith("//") else st[len("comment"):]
        rest = " ".join(rest.split())
        return LOOKUP["comment"], ([rest] if rest else [])
    tokens = text.replace(",", ".").split()          # decimale komma mag ook
    if not tokens:
        raise BoxTextError("lege tekst")
    num = _number(tokens[0])
    if num is not None:                              # een los getal is een constante
        if len(tokens) > 1:
            raise BoxTextError(f"na het getal {tokens[0]} mag niets meer staan")
        return NAMES["const"], [num]
    spec = NAMES.get(tokens[0].lower())
    if spec is None:
        close = difflib.get_close_matches(tokens[0].lower(), list(NAMES), n=3, cutoff=0.5)
        hint = f" - bedoel je: {', '.join(close)}?" if close else ""
        raise BoxTextError(f"onbekende node '{tokens[0]}'{hint}")
    if spec is SYSEX_TEXT:                           # tekst en lege plekken: alleen met haakjes
        raise BoxTextError('midi.sysexout: met haakjes, bijv. midi.sysexout("abc", , 65) (een lege plek is een ingang)')
    if spec["kind"] == "if" and (len(tokens) > 2 or any(_number(t) is not None for t in tokens[1:])):
        raise BoxTextError("if heeft alleen een naam (mag ook weg); de voorwaarde is zijn eerste ingang. Kiezen tussen twee waarden is ? a b")
    name, args = spec["name"], []
    rest = tokens[1:]
    if spec["strs"]:                                  # leidende woorden: buffernaam, modus
        k = 0
        while k < len(rest) and k < len(spec["strs"]) and _number(rest[k]) is None:
            args.append(rest[k])
            k += 1
        rest = rest[k:]
    for t in rest:
        try:
            v = float(t)
        except ValueError:
            v = float("nan")
        if not math.isfinite(v):
            names = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", t))
            if loopvars and names and names <= set(loopvars) and EXPR_TOKEN.fullmatch(t):
                try:
                    eval_expr(t, {k: 0 for k in loopvars})
                except GraphError as e:
                    raise BoxTextError(str(e))
                args.append({"expr": t})
                continue
            if names and loopvars:
                raise BoxTextError(f"'{t}' is geen getal (namen hier: {', '.join(loopvars)})")
            raise BoxTextError(f"'{t}' is geen getal")
        args.append(v)
    m = max_args(spec)
    if spec["strs"]:
        from compiler import split_args, strs_error
        given = split_args(args)[0]
        err = strs_error(spec, given) if given else None     # een ontbrekende naam meldt de compiler op de box zelf
        if err:
            raise BoxTextError(err)
        if len(split_args(args)[1]) > m - len(spec["strs"]):
            raise BoxTextError(f"{name}: te veel getallen")
    if mc_role(spec):
        err = mc_args_error(spec, args, partial=True)
        if err:
            raise BoxTextError(err)
    err = count_error(spec, args)                    # selector, gate
    if err:
        raise BoxTextError(err)
    if spec["kind"] == "macro":                      # lookup, bank
        err = macro_error(spec, args, partial=True)
        if err:
            raise BoxTextError(err)
    if len(args) > m:
        raise BoxTextError(f"{name} heeft geen argumenten" if m == 0 else f"{name} heeft maar {m} argument(en)")
    if spec["imm"] and len(args) > len(arg_slots(spec)) and not is_expr(args[len(arg_slots(spec))]):
        v, count = args[len(arg_slots(spec))], SPEC["io"][spec["imm"]["io"]]
        if v != int(v) or not (0 <= v < count):
            raise BoxTextError(f"{name}: nummer moet 0 t/m {count - 1} zijn")
    return spec, args


def _number(tok):
    try:
        v = float(tok)
    except ValueError:
        return None
    return v if math.isfinite(v) and tok.lower() not in ("inf", "nan", "infinity") else None


def legacy_only(word):
    """Is `word` alleen een oude naam van een node (zoals metro voor dsy.metro)? Die verliest van een subpatch met die naam."""
    spec = LOOKUP.get(word.lower())
    return spec is not None and word.lower() in {o.lower() for o in spec["legacy"]} \
        and word.lower() != spec["name"].lower() and word.lower() not in {a.lower() for a in spec.get("aliases", [])}


def suggestions(text, limit=8, subs=()):
    """Keuzelijst bij het typen van de naam: [(naam, argumenten, uitleg)]. Alleen zolang je nog de naam typt. `subs`: namen
    van subpatches in het project (bestanden in subpatchers/); die komen eerst als ze passen."""
    t = text.strip().lower()
    if not t or " " in text.lstrip() or _number(t.replace(",", ".")) is not None:
        return []
    own = [(s, "", "subpatch") for s in subs if s.lower().startswith(t)
           and (LOOKUP.get(s.lower()) is None or legacy_only(s))]
    if own:
        return (own + [x for x in suggestions(text, limit) if x[0] not in {o[0] for o in own}])[:limit]
    shown = [k for k in NAMES if k not in {o.lower() for o in NAMES[k]["legacy"]} and NAMES[k]["kind"] != "expr"]   # oude namen (ladder) niet tonen
    keys = [k for k in shown if k.startswith(t)] or [k for k in shown if t in k] \
        or difflib.get_close_matches(t, shown, n=limit, cutoff=0.6)
    best = {}
    for k in keys:
        spec = NAMES[k]
        cur = best.get(spec["id"])
        if cur is None or (k == spec["name"].lower()) or (cur != spec["name"].lower() and len(k) < len(cur)):
            best[spec["id"]] = k
    items = sorted(best.values(), key=lambda k: (k != t, len(k), k))[:limit]
    return [(k, " ".join(arg_names(NAMES[k])), NAMES[k]["doc"]) for k in items]


def _seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _seg_in_rect(p, q, rect):
    """Raakt het lijnstuk p-q de rechthoek (x, y, w, h)? (Liang-Barsky)"""
    x, y, w, h = rect
    (x1, y1), (x2, y2) = p, q
    t0, t1 = 0.0, 1.0
    dx, dy = x2 - x1, y2 - y1
    for pp, qq in ((-dx, x1 - x), (dx, x + w - x1), (-dy, y1 - y), (dy, y + h - y1)):
        if pp == 0:
            if qq < 0:
                return False
            continue
        t = qq / pp
        if pp < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


def _overlap(a, b, gap=GAP):
    """Liggen de rechthoeken (x, y, w, h) dichter dan `gap` bij elkaar (of over elkaar)? Precies `gap` is ver genoeg, ook met een afrondingsfout."""
    gap -= 1e-6
    return a[0] < b[0] + b[2] + gap and b[0] < a[0] + a[2] + gap and a[1] < b[1] + b[3] + gap and b[1] < a[1] + a[3] + gap


def free_offset(rects, others):
    """Kleinste verschuiving (dx, dy) waarmee de groep `rects` geen van `others` raakt (minstens GAP ertussen) en niet
    links of boven 0 komt; (0, 0) als hij al vrij ligt. De dichtstbijzijnde vrije plek ligt altijd tegen randen van andere
    boxes aan, dus alleen die plekken worden geprobeerd: eerst in de buurt, dan steeds verder weg."""
    if not rects:
        return (0, 0)
    gx, gy = min(r[0] for r in rects), min(r[1] for r in rects)
    gr, gb = max(r[0] + r[2] for r in rects), max(r[1] + r[3] for r in rects)
    gw, gh = gr - gx, gb - gy

    C = 64                                              # vakjes van C pixels: per plek alleen de boxes in die vakjes

    def cells(x0, y0, x1, y1):
        return ((i, j) for i in range(int(x0 // C), int(x1 // C) + 1) for j in range(int(y0 // C), int(y1 // C) + 1))

    def free(dx, dy, grid):
        bx, by, br, bb = gx + dx - GAP, gy + dy - GAP, gr + dx + GAP, gb + dy + GAP
        cand = {o for c in cells(bx, by, br, bb) for o in grid.get(c, ())}
        return not cand or not any(_overlap((r[0] + dx, r[1] + dy, r[2], r[3]), o) for r in rects for o in cand)

    for R in FREE_RADII:
        near = [o for o in others if o[0] < gr + R + GAP and o[0] + o[2] > gx - R - GAP
                and o[1] < gb + R + GAP and o[1] + o[3] > gy - R - GAP]
        grid = {}
        for o in near:
            for c in cells(o[0], o[1], o[0] + o[2], o[1] + o[3]):
                grid.setdefault(c, []).append(o)
        xs = {0.0, -gx} | {v for o in near for v in (o[0] + o[2] + GAP - gx, o[0] - GAP - gw - gx)}
        ys = {0.0, -gy} | {v for o in near for v in (o[1] + o[3] + GAP - gy, o[1] - GAP - gh - gy)}
        xs = sorted(v for v in xs if -R <= v <= R and gx + v >= 0)
        ys = sorted(v for v in ys if -R <= v <= R and gy + v >= 0)
        for dx, dy in sorted(((dx, dy) for dx in xs for dy in ys), key=lambda o: (o[0] * o[0] + o[1] * o[1], o[1], o[0])):
            if free(dx, dy, grid):
                return (dx, dy)
    return None


def wire_hops(routes, nets=None):
    """{draad: {stuk: [x, ...]}}: waar een horizontaal stuk een verticaal stuk van een andere draad kruist (zoals in een
    elektrisch schema springt het horizontale stuk eroverheen). Draden uit dezelfde uitgang (zelfde `nets`-waarde) zijn
    hetzelfde signaal: daar geen boogje. Een kruising vlak bij een bocht of een uiteinde telt niet."""
    nets = nets or {}
    vert = []
    for l, pts in routes.items():
        for p, q in zip(pts, pts[1:]):
            if p[0] == q[0] and p[1] != q[1]:
                vert.append((l, p[0], min(p[1], q[1]), max(p[1], q[1])))
    out = {}
    room = HOP_R + 1
    for l, pts in routes.items():
        for k, (p, q) in enumerate(zip(pts, pts[1:])):
            if p[1] != q[1] or p[0] == q[0]:
                continue
            x0, x1, y = min(p[0], q[0]), max(p[0], q[0]), p[1]
            xs = sorted(x for m, x, a, b in vert if m != l and (nets.get(m, m) != nets.get(l, l))
                        and x0 + room + (WIRE_R if k > 0 else 0) <= x <= x1 - room - (WIRE_R if k < len(pts) - 2 else 0)
                        and a + 1 < y < b - 1)
            if xs:
                out.setdefault(l, {})[k] = sorted(set(xs))
    return out


def wire_shape(pts, hops=None, r=WIRE_R, hop=HOP_R, steps=6):
    """De punten van een draad om te tekenen: bochten afgerond (straal r, hooguit de halve lengte van de stukken ernaast;
    van het eerste en laatste stuk mag de hele lengte, daar zit geen andere bocht)
    en een halfrond boogje (straal hop, naar boven) op elke x in hops[stuk]. Kruisingen die dicht bij elkaar liggen krijgen
    een gezamenlijk, breder boogje."""
    hops = hops or {}
    n = len(pts)
    if n < 2:
        return list(pts)
    cut = [0.0] * n                                             # per hoekpunt: zoveel gaat er van de stukken ernaast af
    for i in range(1, n - 1):
        a, b, c = pts[i - 1], pts[i], pts[i + 1]
        la, lc = math.hypot(b[0] - a[0], b[1] - a[1]), math.hypot(c[0] - b[0], c[1] - b[1])
        cut[i] = min(r, la if i == 1 else la / 2, lc if i == n - 2 else lc / 2) if la and lc else 0.0

    def along(p, q, d):
        L = math.hypot(q[0] - p[0], q[1] - p[1])
        return p if not L else (p[0] + (q[0] - p[0]) * d / L, p[1] + (q[1] - p[1]) * d / L)

    out = [pts[0]]
    for k in range(n - 1):
        p, q = pts[k], pts[k + 1]
        L = math.hypot(q[0] - p[0], q[1] - p[1])
        s, e = along(p, q, cut[k]), along(p, q, L - cut[k + 1])
        if k > 0 and cut[k]:                                    # de bocht bij p: kwadratische bezier met p als hoekpunt
            a = along(pts[k - 1], p, math.hypot(p[0] - pts[k - 1][0], p[1] - pts[k - 1][1]) - cut[k])
            for j in range(1, steps):
                t = j / steps
                out.append(((1 - t) ** 2 * a[0] + 2 * (1 - t) * t * p[0] + t * t * s[0],
                            (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * p[1] + t * t * s[1]))
        out.append(s)
        xs = hops.get(k)
        if xs and p[1] == q[1]:
            groups = []                                         # kruisingen die elkaars boogje raken: een boogje
            for x in xs:
                if groups and x - groups[-1][1] <= 2 * hop + 2:
                    groups[-1][1] = x
                else:
                    groups.append([x, x])
            right = q[0] > p[0]
            if not right:
                groups = [[b_, a_] for a_, b_ in reversed(groups)]
            y = p[1]
            for g0, g1 in groups:
                cx, half = (g0 + g1) / 2, abs(g1 - g0) / 2 + hop
                for j in range(steps * 2 + 1):                  # halve ellips, hoogte hop, in de looprichting
                    th = math.pi * j / (steps * 2)
                    ang = math.pi - th if right else th
                    out.append((cx + half * math.cos(ang), y - hop * math.sin(ang)))
        out.append(e)
    out.append(pts[-1])
    clean = [out[0]]
    for pt in out[1:]:
        if pt != clean[-1]:
            clean.append(pt)
    return clean


def _midpoint(pts):
    """Het punt halverwege de lengte van een draad."""
    segs = [(p, q, math.hypot(q[0] - p[0], q[1] - p[1])) for p, q in zip(pts, pts[1:])]
    rest = sum(s[2] for s in segs) / 2
    for p, q, n in segs:
        if rest <= n and n:
            return (p[0] + (q[0] - p[0]) * rest / n, p[1] + (q[1] - p[1]) * rest / n)
        rest -= n
    return pts[0]


# uitlijnen en verdelen: (modus van Canvas.align, menutekst, sneltoets); verdelen kan pas vanaf drie boxes
ALIGN_MENU = [("links", "Align Left", "Alt+Left"), ("rechts", "Align Right", "Alt+Right"),
              ("boven", "Align Top", "Alt+Up"), ("onder", "Align Bottom", "Alt+Down"),
              ("midden horizontaal", "Center Horizontally", "Alt+H"), ("midden verticaal", "Center Vertically", "Alt+V"),
              ("verdeel horizontaal", "Distribute Horizontally", "Alt+Shift+H"),
              ("verdeel verticaal", "Distribute Vertically", "Alt+Shift+V")]


def _action(fn):
    """Een bewerking die als een geheel ongedaan gemaakt kan worden (Ctrl+Z). Gaat er halverwege iets mis, dan gaat de
    graph terug naar hoe hij voor de bewerking was (een halve bewerking blijft nooit staan)."""
    def wrapper(self, *a, **kw):
        self._begin()
        try:
            out = fn(self, *a, **kw)
        except Exception:
            self.rollback()
            raise
        self._end()
        return out
    wrapper.__name__, wrapper.__doc__ = fn.__name__, fn.__doc__
    return wrapper


def snap_extras(n) -> dict:
    """Wat er verder bij een kopie van box n hoort: de waarden van een subpatch-box en de cellen van een matrix."""
    out = {"params": dict(n["params"])} if n.get("params") else {}
    cells = cells_dict(n)
    return dict(out, cells=cells) if any(cells) else out


def snapshot_to_json(snap) -> str:
    """Een selectie als JSON-tekst (voor het systeemklembord); nodes met hun typenaam, dus ook leesbaar in een andere editor."""
    return json.dumps({
        "nodegui": 1,
        "nodes": [dict({"type": name, "args": args, "pos": [x, y]}, **({"val": snap["vals"][i]} if i in snap.get("vals", {}) else {}),
                       **snap.get("sizes", {}).get(i, {}), **({"sub": snap["subs"][i]} if i in snap.get("subs", {}) else {}),
                       **({"learn": snap["learns"][i]} if i in snap.get("learns", {}) else {}),
                       **({"rate": snap["rates"][i]} if i in snap.get("rates", {}) else {}), **snap.get("extras", {}).get(i, {}))
                  for i, (name, args, (x, y)) in enumerate(snap["nodes"])],
        "links": [list(l) for l in snap["links"]],
    })


def patch_to_snapshot(data):
    """Een complete patch (graph-dict) als selectie, om te plakken. None als het geen geldige patch is."""
    try:
        if not data.get("nodes"):
            return None
        g = Graph.from_dict(data)                         # controleert de patch en zet de outlets bij de links
    except Exception:                                      # noqa: BLE001
        return None
    order = sorted(g.nodes)
    idx = {u: i for i, u in enumerate(order)}
    ns = [g.nodes[u] for u in order]
    return {"nodes": [(TYPES[n["type"]]["name"], list(n["args"]), tuple(n["pos"])) for n in ns],
            "links": [(idx[s], idx[d], slot, g.outlet_of((s, d, slot))) for s, d, slot in g.links],
            "vals": {i: n["val"] for i, n in enumerate(ns) if n.get("val") is not None},
            "sizes": {i: {k: n[k] for k in ("w", "h", "flip") if n.get(k) is not None} for i, n in enumerate(ns)
                      if n.get("w") or n.get("h") or n.get("flip")},
            "subs": {i: n["sub"].to_dict() for i, n in enumerate(ns) if n.get("sub") is not None},
            "learns": {i: dict(n["learn"]) for i, n in enumerate(ns) if n.get("learn")},
            "rates": {i: n["rate"] for i, n in enumerate(ns) if n.get("rate")},
            "extras": {i: x for i, n in enumerate(ns) if (x := snap_extras(n))}}


def snapshot_from_json(text):
    """Omgekeerde van snapshot_to_json; None bij alles wat geen geldige selectie is.
    De tekst van een compleet patchbestand (.direk) wordt ook geaccepteerd."""
    try:
        if is_patch_text(text):
            return patch_to_snapshot(loads(text))
        data = json.loads(text)
        if not isinstance(data, dict) or data.get("nodegui") != 1 or not data["nodes"]:
            return None
        nodes, vals, sizes, subs, learns, rates, extras = [], {}, {}, {}, {}, {}, {}
        for i, n in enumerate(data["nodes"]):
            if n.get("sub") is not None:
                Graph.from_dict(n["sub"])                 # moet een geldige graph zijn
                subs[i] = n["sub"]
            if n["type"].lower() not in LOOKUP:
                return None
            args = [a if a is None or isinstance(a, str) or is_expr(a) else float(a) for a in n.get("args", [])]
            nodes.append((n["type"], args, (float(n["pos"][0]), float(n["pos"][1]))))
            if n.get("val") is not None:
                vals[i] = float(n["val"])
            sz = {k: float(n[k]) for k in ("w", "h") if n.get(k) is not None}
            if n.get("flip"):
                sz["flip"] = True
            if sz:
                sizes[i] = sz
            if isinstance(n.get("learn"), dict):
                learns[i] = dict(n["learn"])
            if n.get("rate") in ("block", "sample"):
                rates[i] = n["rate"]
            if n.get("params") or n.get("cells"):             # (langs from_dict: die controleert ze)
                one = {k: n[k] for k in ("type", "args", "params", "cells") if k in n}
                extras[i] = snap_extras(Graph.from_dict({"nodes": [dict(one, uid=1)], "links": []}).nodes[1])
        links = [(int(a), int(b), int(c), int(o)) for a, b, c, o in data["links"] if 0 <= a < len(nodes) and 0 <= b < len(nodes)]
        return {"nodes": nodes, "links": links, "vals": vals, "sizes": sizes, "subs": subs, "learns": learns, "rates": rates, "extras": extras}
    except Exception:                                      # noqa: BLE001  alles wat geen geldige selectie is
        return None


@dataclass
class Edit:
    uid: Optional[int]      # None = nieuwe box die nog niet in de graph zit
    x: float
    y: float
    text: str
    insert: Optional[tuple] = None   # draad (src, dst, slot) waar de nieuwe box in geplaatst wordt
