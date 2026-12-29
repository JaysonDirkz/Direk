"""Nodetypes en hun argumenten, zonder Graph: TYPES en LOOKUP (uit nodes.json, plus de editor-eigen types zoals
comment, for, lookup en bank), expressies in argumenten, in-/uitgangen per box, MIDI-learn-instellingen
en de grootte van macro's (lookup, bank; als subpatch: macro_sub in graph.py). Geen GUI-afhankelijkheden."""
import ast
import re
import math

import protocol as proto
from protocol import SPEC


TYPES = {n["id"]: n for n in SPEC["nodes"]}


LOOKUP = {}


for _n in SPEC["nodes"]:
    if _n.get("internal"):                         # alleen voor de compiler (midi.bind), niet te typen
        continue
    for _name in [_n["name"]] + _n["aliases"] + _n["legacy"]:      # legacy: oude namen (bijv. ladder voor dsy.ladder)
        LOOKUP[_name.lower()] = _n


# commentaarbox: bestaat alleen in de editor (niet in nodes.json: dan veranderen de type-id's van de MCU niet)
COMMENT = dict(next(iter(SPEC["nodes"])), id=-1, cname="COMMENT", name="comment", aliases=["//"], legacy=[], kind="comment",
               inputs=[], outs=[], args=[], strs=[{"name": "tekst", "optional": True}], nums=[], imm=None, state=0, immlen=0,
               targets=["pc"], doc="commentaar: tekst op het canvas (// tekst); gaat niet naar de MCU",
               out="")


for _k in ("widget", "viewer", "dsp", "mc", "hidden_inputs", "internal", "arg"):
    COMMENT.pop(_k, None)


TYPES[COMMENT["id"]] = COMMENT


LOOKUP["comment"] = LOOKUP["//"] = COMMENT


# loop-box: ook alleen in de editor. Binnenin staat een kopie; de compiler rolt hem uit (for i 0 8: i = 0..7)
LOOP = dict(COMMENT, id=-2, cname="LOOP", name="for", aliases=["loop"], kind="loop", strs=[{"name": "var"}],
            nums=[{"name": "van", "default": 0}, {"name": "tot", "default": 4}],
            doc="loop-box: for i 0 8 herhaalt de inhoud voor i = 0..7 (de compiler maakt 8 kopieen). Een argument mag i gebruiken "
                "(dac i+2); een inlet en outlet met dezelfde naam geven hun waarde door aan de volgende kopie (mix = mix + ...)")


TYPES[LOOP["id"]] = LOOP


LOOKUP["for"] = LOOKUP["loop"] = LOOP


# expressiebox: meerdere nodes op een regel in een box, in tekst (zie boxtext.py; wrap(adc(0) + 5, change(), )). Bestaat
# alleen in de editor: het tekstargument is de expressie, `sub` de nodes erin met een inlet per lege plek en een outlet per
# uitgang. De compiler klapt hem open zoals een subpatch; hij deelt niets met andere boxes en je opent hem niet.
EXPR = dict(COMMENT, id=-3, cname="EXPR", name="expr", aliases=[], kind="expr", strs=[{"name": "expressie"}],
            doc="expressiebox: meerdere nodes op een regel: wrap(adc(0) + 5, change(), ). Een lege plek is een pin")


TYPES[EXPR["id"]] = EXPR


LOOKUP["expr"] = EXPR                              # alleen om een opgeslagen patch te laden; typen gaat met haakjes


PARAM = dict(COMMENT, id=-4, cname="PARAM", name="param", aliases=[], kind="param", strs=[{"name": "naam"}],
             nums=[{"name": "waarde", "default": 0}], out="de waarde van de parameter",
             doc="parameter: [fb 0.5] of [n 5 * samplerate]; een vaste waarde (bij het compileren) die je overal met de naam "
                 "gebruikt waar een getal mag ([* fb], wrap(, , fb)), ook in subpatches. Heeft een uitgang, zoals een constante")


TYPES[PARAM["id"]] = PARAM


LOOKUP["param"] = PARAM                            # alleen om een opgeslagen patch te laden; typen gaat met [naam waarde]


# lookup en bank: ook alleen in de editor. De compiler klapt ze open tot gewone nodes (buffer, write, read, const), zie
# macro_sub(); de MCU kent ze niet, dus de type-id's van de MCU blijven gelijk.
LOOKUP_MAX = 128                                   # hoogstens zoveel waarden in een lookup


BANK_MAX = 64                                      # hoogstens zoveel ingangen (plekken) in een bank


LOOKUP_NODE = dict(COMMENT, id=-5, cname="LOOKUP", name="lookup", aliases=[], kind="macro", strs=[], nums=[],
                   inputs=[{"name": "idx", "default": 0, "arg": False,
                            "doc": "plek in de tabel (afgerond naar beneden; buiten de tabel de eerste of laatste waarde)"}],
                   outs=[{"name": "waarde", "doc": "de waarde op plek idx"}, {"name": "grootte", "doc": "het aantal waarden"}],
                   doc="vaste tabel: lookup 4 5 8 3 geeft bij idx 0 de 4, bij idx 1 de 5, enz. De waarden mogen ook parameters en "
                       "rekenen zijn (vast bij het compileren); idx wordt naar beneden afgerond, buiten de tabel de eerste of laatste waarde",
                   out="de waarde op plek idx, en het aantal waarden")


TYPES[LOOKUP_NODE["id"]] = LOOKUP_NODE


LOOKUP["lookup"] = LOOKUP_NODE


BANK = dict(COMMENT, id=-6, cname="BANK", name="bank", aliases=[], kind="macro", inputs=[], outs=[],
            strs=[{"name": "naam"}], nums=[{"name": "grootte", "default": 8}],
            doc="buffer met een ingang per plek: bank naam 8 maakt buffer naam van 8 plekken en schrijft elke sample ingang k op "
                "plek k. Lees hem met read naam (of bus.read, dsy.looper, ...); een aparte buffer met dezelfde naam mag niet",
            out="de grootte van de buffer")


TYPES[BANK["id"]] = BANK


LOOKUP["bank"] = BANK


# Een matrix (sliders 3 4 0 10): 3 rijen en 4 kolommen bediening in een box, een node op de MCU (spec["grid"]: het type van een cel). Zijn
# uitgangscellen zijn rij, kolom, waarde, index en daarachter de stand van elke cel (GRID_OUT + k). De standen en MIDI-learn staan in
# node["cells"], in de volgorde van de nummering (index): rij voor rij, of met het woord col kolom voor kolom omlaag. Een woord ervoor is de
# naam (knobs steps col 4 2): daarmee lezen en schrijven [read steps] en [write steps] de cellen.
GRID_ROWS, GRID_COLS = 1, 4                        # zonder argumenten; een getal is een rij van zoveel
GRID_OUT = 4                                       # zoveel uitgangscellen voor de cellen van de matrix


GRID_IN = 4                                        # rij, kolom, waarde, index (min en max zijn alleen argumenten)


GRID_ORDER = ("row", "col")                        # de nummering van de cellen: rij voor rij (standaard) of kolom voor kolom


def grid_words(node) -> tuple:
    """(naam of None, "row" of "col") van een matrix: de woorden vooraan, knobs steps col 4 2."""
    strs = [a for a in node["args"] if isinstance(a, str)]
    order = strs.pop() if strs and strs[-1] in GRID_ORDER else GRID_ORDER[0]
    return (strs[0] if strs else None), order


def grid_nums(node) -> list:
    """De argumenten van een matrix zonder de woorden vooraan: rijen, kolommen en de grenzen of standen."""
    return [a for a in node["args"] if not isinstance(a, str)]


def grid_place(node, k) -> tuple:
    """(rij, kolom) van cel k van een matrix."""
    rows, cols = grid_shape(node)
    return divmod(k, cols) if grid_words(node)[1] == "row" else divmod(k, rows)[::-1]


def grid_index(node, row, col) -> int:
    """Het nummer van de cel op (rij, kolom) van een matrix."""
    rows, cols = grid_shape(node)
    return row * cols + col if grid_words(node)[1] == "row" else col * rows + row


def renumber_cells(cells, old, new) -> list:
    """De cellen van matrix `old` in de nummering van `new`: elke cel houdt zijn stand en MIDI-learn op dezelfde plek in de box. Alleen als
    de nummering verandert en de maat niet."""
    if not cells or grid_words(old)[1] == grid_words(new)[1] or grid_shape(old) != grid_shape(new):
        return cells
    n = math.prod(grid_shape(new))
    full = list(cells) + [{} for _ in range(n - len(cells))]
    return [full[grid_index(old, *grid_place(new, k))] for k in range(n)]


# Standen van een toggle: toggle 0 5 7, en voor elke cel van een matrix toggles 4 2 0 5 7. De stand (`val`) is dan het nummer vanaf 0; op de
# MCU staat die in een eigen cel achter de uitgang (STATE_OUT), met de waarden daar weer achter (bij een matrix: achter zijn cellen).
STATES_MAX = 64
STATE_OUT = 1


def states_of(node, spec) -> list:
    """De waarden van de standen van een toggle of een matrix van toggles; [] is gewoon 0 en 1."""
    return (grid_nums(node)[2:] if spec.get("grid") else list(node["args"])) if spec["states"] else []


def is_stepped(node, spec) -> bool:
    """Drie of meer standen: een schuifregelaar in plaats van een drukknop, met een ingang die de stand kiest."""
    return len(states_of(node, spec)) > 2


def state_index(v, n) -> int:
    """De stand die waarde v kiest van n standen: naar beneden afgerond en begrensd (zoals gridIndex op de MCU)."""
    return n - 1 if v >= n else int(v) if v >= 1 else 0


def states_error(spec, states):
    """Melding als de standen van een toggle niet kunnen, anders None."""
    name = spec["name"]
    if any(a is None or isinstance(a, str) for a in states):
        return f"{name}: de standen zijn getallen, bijv. {name} {'2 2 ' if spec.get('grid') else ''}0 5 7"
    if len(states) == 1:
        return f"{name}: geef minstens twee standen, bijv. {name} {'2 2 ' if spec.get('grid') else ''}0 5"
    return f"{name}: hoogstens {STATES_MAX} standen" if len(states) > STATES_MAX else None


NO_LIMIT = 3e38                                    # bovengrens van een matrix met alleen een ondergrens (nums 2 4 0)


def grid_shape(node) -> tuple:
    """(rijen, kolommen) van een matrix; een getal is een rij van zoveel."""
    v = [int(a) for a in grid_nums(node)[:2] if isinstance(a, (int, float))]
    rows, cols = (v[0], v[1]) if len(v) > 1 else (1, v[0]) if v else (GRID_ROWS, GRID_COLS)
    rows = max(1, min(MAXCH, rows))
    return rows, max(1, min(MAXCH // rows, cols))


def grid_cells(node) -> list:
    """De cellen van een matrix als gewone nodes, op nummer: node["cells"], bijgewerkt naar het type, aantal en bereik van nu."""
    rows, cols = grid_shape(node)
    cells = node.setdefault("cells", [])
    del cells[rows * cols:]
    cells += [{} for _ in range(rows * cols - len(cells))]
    ty, lims = LOOKUP[TYPES[node["type"]]["grid"]]["id"], grid_nums(node)[2:]
    for c in cells:
        c["type"], c["args"], c["pos"] = ty, lims, node["pos"]
    return cells


def grid_cell(node, k) -> dict:
    """Cel k van een matrix, zoals grid_cells(node)[k] maar zonder de andere bij te werken (het canvas vraagt dit heel vaak)."""
    cells, (rows, cols) = node.get("cells"), grid_shape(node)
    if cells is None or len(cells) != rows * cols:
        return grid_cells(node)[k]
    c = cells[k]
    c["type"], c["args"], c["pos"] = LOOKUP[TYPES[node["type"]]["grid"]]["id"], grid_nums(node)[2:], node["pos"]
    return c


def kept_val(node, spec):
    """De stand van een bedieningsbox om te bewaren of te kopieren, of None: een ingedrukte momentary is weer los als je hem laadt."""
    return None if spec.get("widget") == "momentary" else node.get("val")


def cells_dict(node) -> list:
    """De standen en MIDI-learn van de cellen van een matrix, om op te slaan ([] bij een andere box)."""
    if not TYPES[node["type"]].get("grid"):
        return []
    return [{k: v for k, v in (("val", kept_val(c, TYPES[c["type"]])), ("learn", dict(c["learn"]) if c.get("learn") is not None else None))
             if v is not None} for c in grid_cells(node)]


# midi.sysexout("abc", , 65, ): sysex met vaste tekst/bytes en ingangen (elke lege plek is een ingang, als byte). Klapt open tot
# een eigen buffer met midi.sysexoutbuf (modus verandering): per sample een write per ingang en de sysex-box zelf.
SYSEX_MAX = 254                                    # hoogstens zoveel bytes tussen F0 en F7 (Engine::kSysexMax - 2)


SYSEX_TEXT = dict(COMMENT, id=-8, cname="SYSEX_TEXT", name="midi.sysexout", aliases=[], kind="macro", strs=[], nums=[],
                  inputs=[], outs=[],
                  doc="stuurt sysex F0 ... F7 als een ingang verandert (en bij het laden): midi.sysexout(\"abc\", , 65, ) geeft "
                      "F0 'a' 'b' 'c' <in1> 65 <in2> F7. Tekst (ascii) en getallen staan vast, elke lege plek is een ingang; een "
                      "ingang wordt een byte (afgerond, begrensd op 0..127). Hoogstens 254 bytes",
                  out="")


TYPES[SYSEX_TEXT["id"]] = SYSEX_TEXT


LOOKUP["midi.sysexout"] = SYSEX_TEXT


# if-box: een subpatch die alleen rekent als zijn eerste ingang ([in 0]) niet 0 is; beslist een keer per tick. Ook alleen in de
# editor: flatten() klapt hem open (met een poort: een && in het blokdeel), en de compiler zet if.skip voor de inhoud.
IF = dict(COMMENT, id=-9, cname="IF", name="if", aliases=[], kind="if", strs=[{"name": "naam", "optional": True}],
          doc="if-box: de inhoud rekent alleen als de eerste ingang niet 0 is, anders kost hij geen cpu. Beslist een keer per tick "
              "(de voorwaarde is block-rate). Staat hij uit, dan houden de uitgangen hun laatste waarde (ook audio) en blijft de "
              "toestand erin bevroren; een dac erin zwijgt dan",
          out="de uitgangen van de inhoud ([out 0], [out 1], ...)")


TYPES[IF["id"]] = IF


LOOKUP["if"] = IF                                  # kiezen tussen twee waarden is ? (met haakjes in een expressie ook if(c, a, b))


IF_SKIP = next(n for n in SPEC["nodes"] if n["name"] == "if.skip")     # slaat de inhoud over als de voorwaarde 0 is ...


IF_HOLD = next(n for n in SPEC["nodes"] if n["name"] == "if.hold")     # ... en houdt dan de laatste waarde vast voor lezers per sample


IF_FREE = {"buffer", "samplerate", "blocksize"}    # vaste waarden: die staan er ook als de if nog nooit aan is geweest


SYSTEM_CONSTS = {"samplerate": 48000.0, "blocksize": 48.0}   # namen die in een parameter of argument altijd bestaan


AUDIO_DEFAULT = (48000, 48)                        # samplerate en blokgrootte van een patch waar niets anders bij staat


def set_audio(rate, block):
    """Samplerate en blokgrootte van de open patch: daarmee rekent alles wat deze namen gebruikt (SYSTEM_CONSTS is gedeeld)."""
    SYSTEM_CONSTS["samplerate"], SYSTEM_CONSTS["blocksize"] = float(rate), float(block)


MAX_LOOP = 256                                     # hoogstens zoveel kopieen per loop-box


LOOP_MUL = 1000                                    # nummering van de kopieen in de platte graph


# ---- argumenten met een uitdrukking in loopvariabelen: {"expr": "i + 2"} --------------------------------------------------
def is_expr(a) -> bool:
    return isinstance(a, dict) and "expr" in a


_BIN = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a / b, ast.Mod: lambda a, b: math.fmod(a, b), ast.FloorDiv: lambda a, b: a // b}


def eval_expr(text, env=None):
    """Rekent een uitdrukking met loopvariabelen uit (+ - * / % en haakjes). env None: onbekende namen tellen als 0 (om te
    controleren zonder loop eromheen)."""
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.Name):
            if env is None:
                return 0
            if n.id not in env:
                raise GraphError(f"'{n.id}' heeft hier geen waarde (geen parameter of loopvariabele met die naam)")
            return env[n.id]
        raise GraphError(f"'{text}': alleen getallen, parameters, loopvariabelen, + - * / % en haakjes")
    try:
        return float(ev(ast.parse(text, mode="eval")))
    except (SyntaxError, ZeroDivisionError, ValueError, TypeError):
        raise GraphError(f"'{text}' is geen geldige uitdrukking")


def subst_expr(a, values):
    """Argument a met de namen uit `values` (naam -> getal of {"expr": ...}) ingevuld; blijft er geen naam over, dan een getal."""
    if not is_expr(a) or not values:
        return a
    def rep(m):
        v = values.get(m.group(0))
        if v is None:
            return m.group(0)
        return f"({v['expr']})" if is_expr(v) else repr(float(v))
    t = re.sub(r"(?<![\w.])[A-Za-z_]\w*(?![\w(])", rep, a["expr"])
    try:
        return eval_expr(t, {})
    except GraphError:
        return {"expr": t}


def arg_value(a, env=None):
    return eval_expr(a["expr"], env) if is_expr(a) else a


def port_name(g, u):
    """De naam van een inlet/outlet (tekstargument)."""
    n = g.nodes[u]
    return next((a for a in n["args"] if isinstance(a, str)), None)


BIND = next(n for n in SPEC["nodes"] if n["name"] == "midi.bind")


BINDC = next(n for n in SPEC["nodes"] if n["name"] == "midi.bindc")   # MIDI-learn op een cel van een matrix


GRID_READ, GRID_WRITE = (next(n for n in SPEC["nodes"] if n["name"] == k) for k in ("grid.read", "grid.write"))   # read en write op een matrix


IDLE_SKIP = next(n for n in SPEC["nodes"] if n["name"] == "idle.skip")   # slaat bediening en MIDI over zolang er niets binnenkomt


TMP_GET = next(n for n in SPEC["nodes"] if n["name"] == "tmp.get")     # blokuitvoering: buffer -> cel in een eiland


TMP_PUT = next(n for n in SPEC["nodes"] if n["name"] == "tmp.put")     # cel -> buffer in een eiland


ZS = next(n for n in SPEC["nodes"] if n["name"] == "z.blk")            # z buiten een lus (met toestand)


DELAY_RD = next(n for n in SPEC["nodes"] if n["name"] == "dsy.delay.rd")   # delay in een lus: lezen (vooraan) ...


DELAY_WR = next(n for n in SPEC["nodes"] if n["name"] == "delay.wr")   # ... en schrijven (na de bron van in/feedback)


DELAY_ID = LOOKUP["dsy.delay"]["id"]


ZB_RD = next(n for n in SPEC["nodes"] if n["name"] == "zb.rd")         # draad met blokvertraging: lezen (vooraan) ...


ZB_WR = next(n for n in SPEC["nodes"] if n["name"] == "zb.wr")         # ... en de bron schrijven (na de bron)


ZB_WORDS = 2 + SPEC["limits"]["block_max"]          # pool-woorden per blokdraad (schrijfplek, vooruit gelezen, ring)


ZB_IDS = 10 ** 9                                   # nummers van de lees/schrijfdelen van blokdraden in de compiler (negatief)


DELAY_LATE = (0, 2)                                # ingangen van delay die pas bij het schrijven nodig zijn (in, feedback)


def delay_late(g, link) -> bool:
    """Een draad naar in/feedback van een delay: die bepaalt de volgorde niet (de delay leest eerst, schrijft later) en is
    nooit een vertraagde draad; zo breekt een delay zelf een lus, zonder extra sample."""
    return g.nodes[link[1]]["type"] == DELAY_ID and link[2] in DELAY_LATE


LIM = SPEC["limits"]


IO = SPEC["io"]


class GraphError(Exception):
    def __init__(self, msg, uid=None):
        super().__init__(msg)
        self.uid = uid


def lookup(name: str):
    return LOOKUP.get(name.lower())


def to_raw(value):
    """Gebruikerswaarde (bijv. 0.5) -> celwaarde van de MCU (float32)."""
    return proto.to_raw(value)


def from_raw(raw) -> float:
    return float(raw)


VALUE_WIDGETS = ("slider", "knob", "toggle", "num", "momentary")      # bedieningsboxen met een stand (`val`) in hun eigen cel


def const_value(node, spec) -> float:
    """Waarde van een const-box (het argument) of van een bedieningsbox (de ingestelde stand, binnen zijn grenzen)."""
    args = node["args"]
    widget = spec.get("widget")
    if widget == "toggle":                                 # het nummer van de stand
        return float(state_index(node.get("val") or 0.0, len(args))) if args else 1.0 if node.get("val") else 0.0
    if widget == "momentary":
        return 1.0 if node.get("val") else 0.0
    if widget in VALUE_WIDGETS:
        lims = widget_limits(node, spec)
        v = node.get("val")
        if lims is None:                                   # getalbox zonder grenzen
            return 0.0 if v is None else float(v)
        lo, hi = lims
        return lo if v is None else max(min(lo, hi), min(max(lo, hi), v))
    return args[0] if args else spec["args"][0]["default"]


# MIDI-learn op bedieningsboxen: de soort uit `learn` -> bron van midi.bind. Een noot is bij toggle/trigger/momentary 'ingedrukt'
# (bron 3), bij slider/knob/num de velocity van die noot (bron 4).
LEARN_WIDGETS = ("slider", "knob", "num", "toggle", "trigger", "momentary")
NOTE_WIDGETS = ("toggle", "trigger", "momentary")  # knoppen: die leren een noot


BIND_SRC = {"cc": 0, "bend": 1, "nrpn": 2, "note": 4, "at": 5, "pat": 6, "prog": 7}


LEARN_KINDS_OF = {w: ("note",) for w in NOTE_WIDGETS}                    # de rest: alles uit BIND_SRC


NO_NUM = ("bend", "at", "prog")                    # berichten zonder nummer


def midi_bind(node, spec):
    """(kanaal, nummer, modus, lo, hi, kromme, stapgrootte) van midi.bind voor een bedieningsbox met MIDI-learn, of None.
    modus = bron + 8 x actie (0 schalen naar lo..hi, 1 toggle: de volgende van hi standen, 2 trigger-teller, 3 ruwe waarde)."""
    widget, lr = spec.get("widget"), node.get("learn")
    if widget not in LEARN_WIDGETS or not isinstance(lr, dict):
        return None
    kind = lr.get("kind")
    stepped = widget == "toggle" and is_stepped(node, spec)
    if not stepped and kind not in LEARN_KINDS_OF.get(widget, tuple(BIND_SRC)):
        return None
    ch, num = min(max(int(lr.get("ch", 1)), 1), 16), 0 if kind in NO_NUM else int(lr.get("num", 0))
    if stepped and kind != "note":                         # een regelaar: elke stand een even groot deel van zijn bereik
        return ch, num, BIND_SRC[kind], 0.0, float(len(node["args"])), 1.0, 0.0
    if widget in ("toggle", "trigger"):
        return ch, num, 3 + 8 * (1 if widget == "toggle" else 2), 0.0, float(len(node["args"]) if stepped else 2) if widget == "toggle" else 1.0, 1.0, 0.0
    if widget == "momentary":                              # ruw: 1 zolang de noot ingedrukt is, dan 0
        return ch, num, 3 + 8 * 3, 0.0, 1.0, 1.0, 0.0
    lims = widget_limits(node, spec)
    if lims is None or lims[1] == float("inf"):
        return ch, num, BIND_SRC[kind] + 8 * 3, 0.0, 1.0, 1.0, 0.0
    return ch, num, BIND_SRC[kind], float(lims[0]), float(lims[1]), *slider_shape(node, spec)


def slider_shape(node, spec):
    """(kromme, stapgrootte) van een slider of knob; een andere box is recht en traploos."""
    args = node["args"] if spec.get("widget") in ("slider", "knob") else []
    return tuple(float(args[k]) if len(args) > k and args[k] is not None else d for k, d in ((2, 1.0), (3, 0.0)))


def slider_limits(node, spec):
    args = node["args"]
    return (args[0] if len(args) > 0 and args[0] is not None else spec["inputs"][0]["default"],
            args[1] if len(args) > 1 and args[1] is not None else spec["inputs"][1]["default"])


def widget_limits(node, spec):
    """(min, max) van een slider, knob of getalbox; None voor een getalbox zonder grenzen (of een box zonder grenzen)."""
    widget = spec.get("widget")
    if widget == "toggle" and is_stepped(node, spec):      # het nummer van de stand
        return (0.0, len(node["args"]) - 1.0)
    if widget in ("slider", "knob"):
        return slider_limits(node, spec)
    if widget == "num":
        args = node["args"]
        if not args or args[0] is None:
            return None
        return (args[0], args[1]) if len(args) > 1 and args[1] is not None else (args[0], float("inf"))
    return None


def is_dsp(spec) -> bool:
    """DaisySP-node: een object op de MCU, met zijn adres in de pool in de instructie (de editor kiest het)."""
    return bool(spec.get("dsp"))


# ---- block-rate (blokdeel): een tweede samplerate, een tick per blok ------------------------------------------------------
# Bronnen die binnen een tick niet veranderen (bedieningsboxen, MIDI-waarden: die komen tussen de blokken binnen). De rate volgt
# de ingangen: een box uit CTRL_PURE of CTRL_EVENT met alleen block-rate ingangen draait in het blokdeel (eerst, een keer per tick),
# met de regels van die rate (zie DESIGN.md, Block-rate). De rest is sample-rate.
CTRL_SOURCES = {"slider", "knob", "samplerate", "blocksize",
                "midi.cc", "midi.note", "midi.keys", "midi.bend", "midi.nrpn"}

# Boxen met toestand die op hun ingangen reageren: per tick tellen, vergelijken met de vorige tick, een tick vertragen (z).
# De MIDI-uit-boxen sturen per tick (midi.sysexoutbuf alleen met een buffer die zelf block-rate beschreven wordt, zie
# control_rate). slide, phasor, lfo, noise en DaisySP lopen op samples: die blijven sample-rate.
CTRL_EVENT = {"toggle", "trigger", "momentary", "counter", "acc", "sah", "latch", "delta", "change", "posdelta", "negdelta", "z",
              "midi.ccout", "midi.noteout", "midi.nrpnout", "midi.sysexoutbuf"}

# Matrices: altijd block-rate (een audio-ingang levert zijn laatste sample).
GRID_NAMES = {n["name"] for n in SPEC["nodes"] if n.get("grid")}

# MIDI in en uit zijn per definitie block-rate: altijd in het blokdeel, ook met een audio-ingang (die levert dan zijn laatste
# sample) en niet te forceren naar sample-rate.
MIDI_BLOCK = {"midi.in", "midi.clock", "midi.cc", "midi.note", "midi.keys", "midi.bend", "midi.nrpn",
              "midi.ccout", "midi.noteout", "midi.nrpnout", "midi.sysexoutbuf",
              "digital.in", "digital.out", "analog.in", "analog.out"}

# Typen die niet block-rate te forceren zijn: de audio zelf, delays in stukken, tijdelijke buffers en DaisySP (zie can_force).
NO_BLOCK = {"audio.in", "audio.out", "usb.in", "usb.out", "delay.wr", "zb.rd", "zb.wr", "z.blk", "tmp.get", "tmp.put", "meter"}


def can_force(spec, rate) -> bool:
    """Mag deze box met de hand naar rate ("block" of "sample") geforceerd worden? MIDI is altijd block-rate; DaisySP, de
    audio-ingangen/-uitgangen en interne typen blijven sample-rate; constanten, commentaar, subpatch-poorten e.d. hebben geen rate.
    Een subpatch-, expressie-, loop- of macrobox (lookup, bank) geeft zijn rate door aan alles erin."""
    name = spec["name"]
    if spec["kind"] in ("sub", "expr", "loop", "if") or (spec["kind"] == "macro" and not name.startswith("midi.")):
        return True                                       # geeft zijn rate door aan alles erin (zonder eigen rate)
    if spec.get("internal") or spec["kind"] in ("const", "comment", "port", "param", "virtual", "macro") or name in MIDI_BLOCK or name in GRID_NAMES:
        return False
    if rate == "block":
        return not is_dsp(spec) and name not in NO_BLOCK
    return True


CTRL_PURE = {"+", "-", "*", "/", "%", "neg", "abs", "==", "!=", "<", ">", "<=", ">=", "&&", "||", "!", "&", "|", "^", "~",
             "<<", ">>", "?", "min", "max", "clip", "wrap", "fold", "scale", "sin", "mtof",
             "s2ms", "ms2s", "ms2hz", "hz2ms", "s2hz", "hz2s", "num", "buffer", "gate", "selector"}


# Wat alleen verandert door MIDI of de editor (idle.skip): een bron, of een box die niets anders doet dan op zijn ingangen reageren en een
# tick later weer stil staat (de puls van een trigger). Tellers, z, delta e.d. lopen door en horen er niet bij.
IDLE_OK = CTRL_SOURCES | CTRL_PURE | {"toggle", "trigger", "momentary"} | GRID_NAMES


def base_name(spec):
    """Naam van het type dat de MCU uitvoert (bij een multikanaals box: het basistype per kanaal)."""
    return spec["mc"]["base"] if mc_role(spec) == "chan" else spec["name"]


def control_rate(g, an, nodes, spec_of) -> set:
    """De boxen die block-rate zijn (het blokdeel): een bron, of een box uit CTRL_PURE/CTRL_EVENT waarvan alle ingangen uit
    het blokdeel komen (via een gewone, niet vertraagde draad: een lus blijft per sample). `read`/`write`/`midi.sysexoutbuf`
    alleen op een buffer die uitsluitend vanuit het blokdeel beschreven wordt (geen `write` per sample, geen looper/granular)."""
    event = CTRL_EVENT - {"midi.sysexoutbuf"}
    pos = {u: k for k, u in enumerate(an.order)}
    ins = {}
    for l in g.links:
        ins.setdefault(l[1], []).append(l)

    def buf(u):
        return split_args(nodes[u]["args"])[0][0]
    names = {u: base_name(spec_of[u]) for u in an.order}
    writes = {}
    for u in an.order:
        if names[u] == "write":
            writes.setdefault(buf(u), []).append(u)
    safe = set(writes) | {buf(u) for u in an.order if names[u] in ("read", "midi.sysexoutbuf")}
    dspbufs = {buf(u) for u in an.order if is_dsp(spec_of[u]) and spec_of[u]["strs"]}
    safe -= dspbufs

    # Een write op een vaste plek (constante index) mag ook in het blokdeel als andere writes in die buffer per sample draaien,
    # zolang elke write in die buffer een vaste plek binnen de buffer heeft en geen andere op dezelfde plek schrijft (zoals de
    # vaste bytes van midi.sysexout naast zijn ingangen). Een DaisySP-object op de buffer kan overal schrijven: dan niet.
    sizes = {}
    for u in an.order:
        if names[u] == "buffer":
            nums = split_args(nodes[u]["args"])[1]
            sizes[buf(u)] = nums[0] if nums and isinstance(nums[0], (int, float)) else None

    def const_index(u):
        link = next((l for l in ins.get(u, ()) if l[2] == 0), None)
        if link is None:
            return 0
        a = nodes[link[0]]["args"] if spec_of[link[0]]["kind"] == "const" else None
        return math.floor(a[0]) if a and isinstance(a[0], (int, float)) else None
    fixed = set()
    for b, ws in writes.items():
        idx = [const_index(w) for w in ws]
        n = sizes.get(b)
        if b in dspbufs or n is None or any(i is None or not 0 <= i < n for i in idx):
            continue
        fixed |= {w for w, i in zip(ws, idx) if idx.count(i) == 1}
    forced = {u: nodes[u].get("rate") for u in an.order
              if nodes[u].get("rate") in ("block", "sample") and can_force(spec_of[u], nodes[u]["rate"])}
    always = {u for u in an.order if names[u] in MIDI_BLOCK or names[u] in GRID_NAMES} | {u for u, r in forced.items() if r == "block"}
    while True:
        ctrl = set(always)                               # geforceerd block-rate en MIDI: ingangen per sample leveren hun laatste sample
        for u in an.order:
            name = names[u]
            if u in ctrl or forced.get(u) == "sample":
                continue
            if not all((spec_of[l[0]]["kind"] == "const" or (l[0] in ctrl and pos[l[0]] < pos[u] and l not in an.broken))
                       and l not in g.block_delays for l in ins.get(u, ())):
                continue
            bufop = ("read", "write", "midi.sysexoutbuf")
            if name in CTRL_SOURCES or name in CTRL_PURE or name in event or (name in bufop and buf(u) in safe) or u in fixed:
                ctrl.add(u)
        still = {b for b in safe if all(w in ctrl for w in writes.get(b, ()))}
        if still == safe:
            return ctrl
        safe = still


def holds_value(node, spec) -> bool:
    """Boxen waarvan de waarde in hun eigen cel staat en door de PC geschreven wordt (const, slider, knob, toggle, num); niet een
    num met een draad ("follow", zie flatten): die toont zijn ingang."""
    return spec["kind"] == "const" or spec.get("widget") in VALUE_WIDGETS and not node.get("follow")


BUF_MAX = (1 << 24) - 1                             # grootste buffer (samples): het veld in de instructie is 24 bit


NBUF = LIM["buffers"]


FAST_OBJ = 4096                                     # DaisySP-objecten tot zo groot (bytes) gaan bij voorkeur in het snelle deel van de pool


MAXCH = 64                                          # maximaal aantal kanalen van een multikanaals draad


def mc_role(spec):
    """None, 'chan' (een instructie per kanaal), 'combine' of 'split' (alleen draadwerk, geen instructies)."""
    return (spec.get("mc") or {}).get("role")


def split_args(args):
    """Leidende tekstargumenten (buffernaam, modus) en de getallen erachter (een uitdrukking in een loopvariabele telt als 0)."""
    args = [arg_value(a) for a in args]
    k = 0
    while k < len(args) and isinstance(args[k], str):
        k += 1
    return list(args[:k]), list(args[k:])


def strs_error(spec, strs):
    """Melding als de tekstargumenten van een box (buffer/read/write) niet kloppen, anders None."""
    defs = spec["strs"]
    if spec.get("grid"):                             # [naam] [row|col]
        if len(strs) > 2 or len(strs) == 2 and (strs[0] in GRID_ORDER or strs[1] not in GRID_ORDER):
            return f"{spec['name']}: vooraan een naam en/of row of col, bijv. {spec['name']} steps col 4 2"
        return None
    if not defs:
        return f"{spec['name']} heeft geen tekstargumenten" if strs else None
    if len(strs) > len(defs):
        return f"{spec['name']}: te veel woorden (verwacht {' '.join(d['name'] for d in defs)})"
    if not strs:
        return None if defs[0].get("optional") else f"{spec['name']}: geef een {defs[0]['name']}"
    for v, d in zip(strs, defs):
        if "choices" in d and v not in d["choices"]:
            return f"{spec['name']}: {d['name']} moet {', '.join(d['choices'])} zijn"
    return None


def buf_mode(spec, strs) -> int:
    d = spec["strs"][1]
    return d["choices"].index(strs[1] if len(strs) > 1 else d["default"])


def mc_channels(node, spec) -> list:
    """Argumenten per kanaal van een 'chan'-box; zonder argumenten een kanaal met 0."""
    strs, nums = split_args(node["args"])
    if spec["mc"].get("param") == "buf":                 # het aantal kanalen is een argument
        return [0] * int(nums[0] if nums else spec["nums"][0]["default"])
    return nums or [0]


def channel_error(spec, args):
    """Melding als het MIDI-kanaal in een midi-box geen heel getal van 1 t/m 16 is, anders None."""
    slots = arg_slots(spec) if spec["name"].startswith("midi.") else []
    if not slots or spec["inputs"][slots[0]]["name"] != "ch":
        return None
    v = next((a for a in args if not isinstance(a, str)), None)
    if v is None or is_expr(v) or v == int(v) and 1 <= v <= 16:
        return None
    return f"{spec['name']}: kanaal 1 t/m 16"


def macro_error(spec, args, partial=False):
    """Melding als de argumenten van een lookup- of bank-box niet kloppen, anders None. Een uitdrukking (parameter) mag bij de
    waarden van lookup; partial: de box wordt nog getypt (een ontbrekende naam meldt de compiler later)."""
    strs = [a for a in args if isinstance(a, str)]
    nums = [a for a in args if not isinstance(a, str)]
    if spec is LOOKUP_NODE:
        if strs:
            return "lookup: alleen getallen (of parameters), bijv. lookup 4 5 8 3"
        if not nums and not partial:
            return "lookup: geef de waarden, bijv. lookup 4 5 8 3"
        if len(nums) > LOOKUP_MAX:
            return f"lookup: hoogstens {LOOKUP_MAX} waarden"
        if any(a is None for a in nums):
            return "lookup: geen lege plekken in de waarden"
        return None
    if spec is SYSEX_TEXT:
        if not args:
            return "midi.sysexout: geef tekst, bytes en/of lege plekken (ingangen), bijv. midi.sysexout(\"abc\", )"
        bad = next((s for s in strs if any(ord(ch) > 127 for ch in s)), None)
        if bad is not None:
            return f"midi.sysexout: alleen ascii-tekens (0..127) in \"{bad}\""
        if any(a is not None and not is_expr(a) and (a != int(a) or not 0 <= a <= 127) for a in nums):
            return "midi.sysexout: een vaste byte is een heel getal 0 t/m 127"
        if sum(len(s) for s in strs) + len(nums) > SYSEX_MAX:
            return f"midi.sysexout: hoogstens {SYSEX_MAX} bytes"
        return None
    if spec is BANK:
        if args and not isinstance(args[0], str):
            return "bank: eerst de naam, bijv. bank seq 8"
        err = strs_error(spec, strs) if (strs or not partial) else None
        if err:
            return err
        if len(nums) > 1:
            return "bank: naam en grootte, bijv. bank seq 8"
        if nums and (is_expr(nums[0]) or nums[0] is None or nums[0] != int(nums[0]) or not 1 <= nums[0] <= BANK_MAX):
            return f"bank: grootte 1 t/m {BANK_MAX} (een heel getal)"
    return None


def bank_size(node) -> int:
    nums = [a for a in node["args"] if not isinstance(a, str)]
    try:
        v = int(nums[0]) if nums else int(BANK["nums"][0]["default"])
    except (TypeError, ValueError):
        v = int(BANK["nums"][0]["default"])
    return max(1, min(BANK_MAX, v))


def port_nr(node):
    """Het nummer van een inlet/outlet ([in 0 naam]: het eerste getal in de args), of None (oude patch, nog niet genummerd)."""
    v = next((a for a in node["args"] if isinstance(a, (int, float)) and not isinstance(a, bool)), None)
    return None if v is None else int(v)


def ports_of(sub, kind):
    """De inlet- of outlet-boxen van een subpatch op nummer ([in 0], [in 1], ...): de volgorde bepaalt de in-/uitgang van de
    box. Boxen zonder nummer (nog niet genummerd) komen erachter, van links naar rechts."""
    uids = [u for u, n in sub.nodes.items() if TYPES[n["type"]]["name"] == kind]
    return sorted(uids, key=lambda u: (port_nr(sub.nodes[u]) is None, port_nr(sub.nodes[u]) or 0, sub.nodes[u]["pos"][0], u))


def number_ports(g, deep=True):
    """Geeft inlets/outlets zonder nummer er een: na de genummerde, van links naar rechts (zo hadden oude patches hun
    volgorde). deep: ook in subpatches, loop-boxen en expressieboxen."""
    for kind in ("inlet", "outlet"):
        uids = ports_of(g, kind)
        used = {port_nr(g.nodes[u]) for u in uids} - {None}
        k = 0
        for u in uids:
            if port_nr(g.nodes[u]) is None:
                while k in used:
                    k += 1
                g.nodes[u]["args"] = [a for a in g.nodes[u]["args"] if isinstance(a, str)] + [float(k)]
                used.add(k)
    if deep:
        for n in g.nodes.values():
            if n.get("sub") is not None:
                number_ports(n["sub"])


def port_problem(sub):
    """Een melding als de nummers van de inlets/outlets niet 0, 1, 2, ... zijn (een gat of twee keer hetzelfde), of None."""
    for kind, word in (("inlet", "in"), ("outlet", "out")):
        nrs = [port_nr(sub.nodes[u]) for u in ports_of(sub, kind)]
        nrs = [k for k in nrs if k is not None]
        dup = next((k for k in nrs if nrs.count(k) > 1), None)
        if dup is not None:
            return f"twee keer [{word} {dup}]"
        gap = next((k for k in range(len(nrs)) if k not in nrs), None)
        if gap is not None:
            return f"[{word} {gap}] ontbreekt"
    return None


def grid_error(spec, args):
    """Melding als de argumenten van een matrix (sliders 3 4 0 10) niet kunnen, anders None."""
    name = spec["name"]
    args = [a for a in args if not isinstance(a, str)]  # (de woorden vooraan: strs_error)
    if any(a is None or is_expr(a) or a != int(a) or a < 1 for a in args[:2]):
        return f"{name}: rijen en kolommen zijn hele getallen vanaf 1"
    if spec["states"]:
        err = states_error(spec, args[2:])
        if err:
            return err
    elif len(args) > len(spec["nums"]):
        return f"{name}: hoogstens {len(spec['nums'])} getallen: " + ", ".join(d["name"] for d in spec["nums"])
    if len(spec["nums"]) > 4:
        err = shape_error(name, args[4:6])
        if err:
            return err
    if args and math.prod(args[:2]) > MAXCH:
        return f"{name}: hoogstens {MAXCH} cellen"
    return None


def grid_limits(node, spec):
    """(min, max) van een matrix voor de MCU; gelijk = geen grenzen."""
    lims = widget_limits({"args": grid_nums(node)[2:4]}, LOOKUP[spec["grid"]])
    return (0.0, 0.0) if lims is None else (float(lims[0]), min(NO_LIMIT, float(lims[1])))


def count_max(spec) -> int:
    return len(spec["inputs"]) - 1 if spec["count"] == "in" else len(spec["outs"])


def shape_error(name, args):
    """Melding als de kromme of stapgrootte van een slider of knob niet kan."""
    curve, step = (list(args) + [None, None])[:2]
    if isinstance(curve, (int, float)) and curve <= 0:
        return f"{name}: de kromme is groter dan 0 (1 = recht, 3 = fijner aan de onderkant)"
    return f"{name}: de stapgrootte is 0 (traploos) of meer" if isinstance(step, (int, float)) and step < 0 else None


def count_error(spec, args):
    """Melding als het aantal in- of uitgangen van een selector of gate niet kan (of de maat van een matrix), anders None."""
    if spec.get("grid"):
        return grid_error(spec, args)
    if spec["states"]:
        return states_error(spec, args)
    if spec.get("widget") in ("slider", "knob"):
        return shape_error(spec["name"], args[2:4])
    if spec["name"] == "digital.in" and len(args) > 1 and not is_expr(args[1]) and args[1] not in (-1, 0, 1):
        return "digital.in: pull is 1 (pull-up), -1 (pull-down) of 0 (geen)"
    if spec["count"] and any(a is None or isinstance(a, str) or is_expr(a) or a != int(a) or not 1 <= a <= count_max(spec) for a in args[:1]):
        return f"{spec['name']}: kies 1 t/m {count_max(spec)} {'ingangen' if spec['count'] == 'in' else 'uitgangen'}"
    return None


def box_count(node, spec) -> int:
    """Het aantal signaalingangen (selector) of uitgangen (gate) uit de box."""
    args = node["args"]
    return int(args[0]) if args and count_error(spec, args) is None else int(spec["nums"][0]["default"])


def n_inputs_of(node, spec) -> int:
    if spec.get("hidden_inputs"):                    # grenzen zijn alleen argumenten; een slider heeft wel een signaalingang (is_level)
        return 1 if spec.get("level_in") else 0
    if spec["kind"] in ("sub", "loop", "expr", "if"):
        return len(ports_of(node["sub"], "inlet"))
    if mc_role(spec) == "combine":
        return int(node["args"][0]) if node["args"] else int(spec["args"][0]["default"])
    if spec is BANK:
        return bank_size(node)
    if spec is SYSEX_TEXT:
        return sum(1 for a in node["args"] if a is None)
    if spec["states"]:                               # toggle, toggles: de keuze van de stand alleen bij drie of meer
        return len(spec["inputs"]) - (0 if is_stepped(node, spec) else 1)
    if spec.get("grid"):
        return GRID_IN
    if spec["count"] == "in":
        return 1 + box_count(node, spec)             # selector: de keuze en n signalen
    return len(spec["inputs"])


def is_level(g, uid) -> bool:
    """Een slider of getalbox met een draad op zijn ingang: hij toont die waarde en is niet te bedienen (flatten maakt er een num met
    "follow" van)."""
    return bool(TYPES[g.nodes[uid]["type"]].get("level_in")) and any(l[1] == uid for l in g.links)


def filled_inputs(node, spec) -> set:
    """De ingangen met een getal in de box (een argument): die hebben geen pin. Een lege plek (None) is een pin."""
    if spec["kind"] in ("sub", "loop", "expr", "if", "comment", "port") or mc_role(spec) or spec.get("hidden_inputs"):
        return set()
    nums = [a for a in node["args"] if not isinstance(a, str)]
    return {i for k, i in enumerate(arg_slots(spec)) if k < len(nums) and nums[k] is not None}


def visible_inputs(node, spec) -> list:
    """De ingangen die een pin hebben, van links naar rechts (de nummers blijven die van alle ingangen)."""
    filled = filled_inputs(node, spec)
    return [i for i in range(n_inputs_of(node, spec)) if i not in filled]


def clear_arg(node, slot) -> None:
    """Een draad op ingang `slot`: een getal in de box voor die ingang wordt een lege plek (de draad wint)."""
    spec = TYPES[node["type"]]
    if slot not in filled_inputs(node, spec):
        return
    k = arg_slots(spec).index(slot)
    j = [i for i, a in enumerate(node["args"]) if not isinstance(a, str)][k]
    node["args"][j] = None
    if not spec["imm"] and not spec["nums"]:
        while node["args"] and node["args"][-1] is None:   # lege plekken aan het einde hoeven niet
            node["args"].pop()


def drop_wired_args(g) -> None:
    """Oude patch: een draad op een ingang met een getal. De draad won al; het getal wordt een lege plek."""
    for _s, d, slot in g.links:
        clear_arg(g.nodes[d], slot)
    for n in g.nodes.values():
        if n.get("sub") is not None:
            drop_wired_args(n["sub"])


def n_outlets_of(node, spec) -> int:
    if spec.get("viewer") or spec["name"] == "outlet" or spec["kind"] == "comment":
        return 0
    if spec["kind"] in ("sub", "loop", "expr", "if"):
        return len(ports_of(node["sub"], "outlet"))
    if mc_role(spec) == "split":
        return len(node["args"]) + 1                 # een uitgang per groep plus een voor de rest
    if spec["count"] == "out":
        return box_count(node, spec)                 # gate: n uitgangen (de MCU schrijft ze altijd alle acht)
    if spec["outs"]:
        return len(spec["outs"])                     # midi.in: status, d1, d2, nieuw; midi.clock
    return 1


def n_outs(spec) -> int:
    """Aantal uitgangen van een gewone node (een matrix heeft er meer cellen achter, zie box_cells): 1, of meer bij een node met meerdere uitgangen (achter elkaar: dst, dst+1, ...)."""
    return max(1, len(spec["outs"]))


def box_cells(node, spec) -> int:
    """Aantal uitgangscellen van een box (niet van een multikanaals box): zijn uitgangen, en bij een matrix de cellen erachter; bij een toggle
    met standen ook die stand (niet bij een matrix: dat zijn de cellen) en de waarden."""
    n = len(states_of(node, spec))
    if spec.get("grid"):
        return GRID_OUT + math.prod(grid_shape(node)) + n
    return n_outs(spec) + (STATE_OUT + n if n else 0)


def mc_args_error(spec, args, partial=False):
    """Melding als de argumenten van een multikanaals box niet kloppen, anders None."""
    role = mc_role(spec)
    if role is None:
        return channel_error(spec, args)
    strs, args = split_args(args)
    if spec["strs"] and (strs or not partial):
        err = strs_error(spec, strs)
        if err:
            return err
    if None in args:                                 # een leeg argument is de waarde van de ingang, en die heeft een kanaal niet
        return f"{spec['name']}: vul elk argument in"
    if spec["mc"].get("param") == "buf":
        if len(args) > len(spec["nums"]) or any(v != int(v) or not 1 <= v <= MAXCH for v in args):
            return f"{spec['name']}: kies 1 t/m {MAXCH} kanalen"
        return None
    if any(v != int(v) for v in args):
        if role != "chan" or spec["mc"]["param"] == "imm":
            return f"{spec['name']}: alleen hele getallen"
    if role == "combine":
        if len(args) > 1 or (args and not 1 <= args[0] <= MAXCH):
            return f"{spec['name']}: kies 1 t/m {MAXCH} ingangen"
    elif role == "split":
        if len(args) > MAXCH or any(v < 0 for v in args):
            return f"{spec['name']}: maximaal {MAXCH} groepen van 0 of meer kanalen"
    else:
        if len(args) > MAXCH:
            return f"{spec['name']}: maximaal {MAXCH} kanalen"
        if spec["mc"]["param"] == "imm":
            base = LOOKUP[spec["mc"]["base"]]
            lim = IO[base["imm"]["io"]]
            if any(not 0 <= v < lim for v in args):
                return f"{spec['name']}: nummers 0 t/m {lim - 1}"
    return None


def arg_slots(spec) -> list:
    """Indexen van de ingangen die een argument in de box kunnen krijgen, in volgorde."""
    return [i for i, inp in enumerate(spec["inputs"]) if inp["arg"]]


def max_args(spec) -> int:
    if spec is LOOKUP_NODE:
        return LOOKUP_MAX
    if spec is SYSEX_TEXT:
        return SYSEX_MAX
    role = mc_role(spec)
    if role == "combine":
        return 1
    if role:
        return MAXCH if spec["mc"].get("param") != "buf" else len(spec["strs"]) + len(spec["nums"])
    if spec["kind"] == "const":
        return len(spec["args"])
    return len(arg_slots(spec)) + (1 if spec["imm"] else 0) + len(spec["strs"]) + len(spec["nums"]) + (STATES_MAX if spec["states"] else 0)


def arg_names(spec) -> list:
    if spec is LOOKUP_NODE:
        return ["w0", "w1", "..."]
    if spec is SYSEX_TEXT:
        return ["\"tekst\"", "byte", "(leeg: ingang)", "..."]
    role = mc_role(spec)
    if role == "combine":
        return [spec["args"][0]["name"]]
    if role and spec["mc"].get("param") != "buf":
        return ["n1", "n2", "..."]
    if spec["kind"] == "const":
        return [a["name"] for a in spec["args"]]
    names = [d["name"] for d in spec["strs"]]
    if role:
        return names + [d["name"] for d in spec["nums"]]
    names += [spec["inputs"][i]["name"] for i in arg_slots(spec)]
    if spec["imm"]:
        names.append(spec["imm"]["name"])
    return names + [d["name"] for d in spec["nums"]] + (["stand0", "stand1", "..."] if spec["states"] else [])
