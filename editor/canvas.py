"""Pure Data-achtige canvas-logica, zonder GUI-afhankelijkheden (dus testbaar).

Een "box" is een node met alleen zijn tekst, bijvoorbeeld "const 0.5". Ingangen zitten bovenaan,
de uitgang onderaan; draden lopen met rechte hoeken om de boxes heen (router.py) en boxes overlappen nooit. Alle coordinaten zijn canvas-pixels (y omlaag).
De GUI roept mouse_down/move/up en de bewerk-functies aan en tekent de toestand.

De klasse Canvas staat hier (toestand, ongedaan maken, geometrie, in-/uitgangen, hit-testing); de muis staat in canvas_mouse.py
(CanvasMouse), het bewerken in canvas_edit.py (CanvasEdit), maten en losse functies in canvas_base.py.
"""
import contextlib
import json
import math
import re
import time

import router
from nodespec import NOTE_WIDGETS, is_stepped, state_index, states_of
from compiler import (Device, Graph, GraphError, LEARN_WIDGETS, LOOKUP, SYSTEM_CONSTS, grid_cells, TYPES, arg_slots, midi_bind, n_inputs_of, n_outlets_of,
    share_subpatches, visible_inputs)
from canvas_base import (AUDIO_IO, BOX_H, FREE_NOT, EDGE, HIT, IO_OUT, IO_PAD_X, IO_PAD_Y, IO_W, KNOB_HEAD, MIDI_BIND,
    MIDI_OUT, NUM_DRAG_PX, NUM_MIN, NUM_W, PANEL_PAD, RESIZE_ZONE, SQUARE, TAG_CHAR_W, TAG_H, VALUE_DRAG_PX, WIDGET_SIZE, _HITS,
    _seg_dist, box_height, box_text, box_width, fmt_arg, memo, pin_space, wire_hops, wire_shape, wrap_text)
from canvas_edit import CanvasEdit
from canvas_mouse import CanvasMouse
from canvas_panel import CanvasPanel
# herexport: wat naar de deelmodules verhuisde is ook hier te importeren
from canvas_base import (num_digit, num_text, num_unit, MAX_NODES, CHAR_W, TEXT_PAD, LINE_H, MIN_W, IO_H, IO_R, IO_GAP, BOX_ROUND, WIRE_R, HOP_R,
    SNAP_D, SNAP_PIN, GRAB, SNAP, GAP, RESIZE_SNAP, WRAP_PAD, FREE_RADII, EXPR_ID, NAMES, BoxTextError,
    EXPR_TOKEN, parse_box_text, PORT_WORDS, _is_number, _parse_own, _number, legacy_only, suggestions,
    _seg_in_rect, _overlap, free_offset, _midpoint, ALIGN_MENU, _action, snapshot_to_json, patch_to_snapshot,
    snapshot_from_json, Edit)


def try_patch(data):
    """Probeert een graph-dict uit een bestand: maken, tekenen (alle niveaus) en compileren, los van de patch in de editor.
    Gooit een fout als er iets niet klopt (een met de hand bewerkt bestand); een gewone compileerfout telt niet, die toont
    de editor bij de box."""
    cv = Canvas(Graph.from_dict(data))
    for path in cv._graph_paths():
        cv.path = path
        for u in cv.graph.nodes:
            cv.rect(u), cv.text_of(u), cv.pins(u), cv.n_outlets(u)
    try:
        Device().compile(cv.root, dry=True)
    except GraphError:
        pass


LIVE_KEYS = ("val", "flash", "pulses")           # wat in een box verandert zonder dat de indeling verandert (zie Canvas.scene)


class Canvas(CanvasMouse, CanvasEdit, CanvasPanel):
    def __init__(self, graph=None):
        self.root = graph or Graph()
        self.path = []            # uids van de patchers waar je in zit (leeg = hoofdpatch)
        self.sel = set()
        self.sel_links = set()    # geselecteerde draden: (src, dst, slot)
        self.edit = None
        self.undo_stack, self.redo_stack = [], []
        self._pre = None          # toestand aan het begin van de lopende bewerking
        self._good = None         # de graph na de laatste bewerking die goed afliep (herstelpunt na een fout)
        self.drag = None
        self.focus = None         # het onderdeel (cel van een matrix, bediening van een subpatch) waar je het laatst op klikte
        self.typing = None        # een getal typen in een getalbox (zoals Max/Pd): {"uid", "text"}; Enter zet de waarde, Esc annuleert
        self.msg = ""
        self.events = []          # ("structure",) of ("param", uid); de GUI leest ze met pop_events()
        self.delays = set()       # links die een sample vertraging hebben (de GUI zet dit na elke compilatie)
        self.delay_wires = {}     # id(graph) -> zulke draden per (sub)graph, ook in subpatches (idem)
        self.clipboard_json = ""
        self.clipboard = None     # blijft bewaard bij laden van een andere patch
        self._paste_n = 0
        self._routes = (None, {})  # (sleutel van de indeling, {draad: punten}): alle routes van de zichtbare graph
        self._route_cache = {}    # (graph, draad) -> (p, q, boxes in het zoekgebied, gebied, punten)
        self._shapes = (None, {})  # (de routes waar ze bij horen, {draad: punten om te tekenen})
        self.sub_folder = None     # de subpatchers-map van het project (None: geen project, geen bestanden)
        self._memo, self._frozen = (None, {}), None   # (scene, uitkomsten), en die uitkomsten zolang freeze() loopt (zie memo)
        self._still = (None, None, [], [])   # (wat je versleept, aantallen, rechthoeken en aansluitingen van de andere boxes): zie _snap_move
        self._rect_memo = {}      # (graph, uid) -> (sleutel, rechthoek)
        self._renamed = []        # paden van subpatches die in de lopende bewerking een andere naam kregen

    @property
    def sel_link(self):
        """De geselecteerde draad als er precies een is (anders None)."""
        return next(iter(self.sel_links)) if len(self.sel_links) == 1 else None

    @sel_link.setter
    def sel_link(self, link):
        self.sel_links = {link} if link is not None else set()

    @property
    def graph(self):
        """De graph die je nu ziet: het hoofdpatch of een subpatch daarin."""
        g = self.root
        for u in self.path:
            g = g.nodes[u]["sub"]
        return g

    @graph.setter
    def graph(self, g):
        self.root, self.path = g, []

    def enter(self, uid):
        """Opent een subpatch."""
        n = self.graph.nodes.get(uid)
        if n is None or TYPES[n["type"]]["kind"] not in ("sub", "loop", "if"):
            return False
        self.path.append(uid)
        self.sel, self.sel_links, self.edit, self.drag, self.msg = set(), set(), None, None, ""
        return True

    def param_names(self):
        """Alle parameternamen in de patch: parameterboxen ([fb 0.5]) en waarden van subpatch-boxen ([echo time_ms=6])."""
        out = set()

        def walk(g):
            for n in g.nodes.values():
                if TYPES[n["type"]]["kind"] == "param" and n["args"]:
                    out.add(n["args"][0])
                out.update((n.get("params") or {}).keys())
                if n.get("sub") is not None:
                    walk(n["sub"])
        walk(self.root)
        return out

    def names(self, text="", free=False):
        """Namen die hier als getal mogen: loopvariabelen, parameters en samplerate/blocksize. In een subpatch (of in de code
        van [naam code], free) mag elke andere naam in `text` die geen node is ook: een parameter die de subpatch-box geeft
        (ontbreekt de waarde, dan meldt de compiler dat)."""
        lv = self.loop_vars()
        known = self.param_names() | set(SYSTEM_CONSTS)
        g = self.root
        for u in self.path:
            free = free or TYPES[g.nodes[u]["type"]]["kind"] == "sub"
            g = g.nodes[u]["sub"]
        if free and text:
            body = re.sub(r'"[^"]*"', "", text)                         # tekst tussen aanhalingstekens telt niet
            assigned = set(re.findall(r"(?<![\w.])([A-Za-z_]\w*)\s*=(?!=)", body))
            for w in re.findall(r"(?<![\w.])([A-Za-z_]\w*)(?![\w.(])", body):
                if w not in assigned and LOOKUP.get(w.lower()) is None and w not in FREE_NOT:
                    known.add(w)
        return lv + sorted(known - set(lv))

    def text_of(self, uid):
        n = self.node(uid)
        t = box_text(TYPES[n["type"]], n["args"])
        if n.get("params"):                                # [echo time_ms=6 fb=0.5]
            t += "".join(f" {k}={fmt_arg(v)}" for k, v in n["params"].items())
        return t

    def loop_vars(self):
        """De loopvariabelen van de loop-boxen waar het geopende subpatch in zit."""
        out, g = [], self.root
        for u in self.path:
            n = g.nodes[u]
            if TYPES[n["type"]]["kind"] == "loop":
                out += [a for a in n["args"][:1] if isinstance(a, str)]
            g = n["sub"]
        return out

    def leave(self):
        if not self.path:
            return False
        left = self.path.pop()
        self.sel, self.sel_links, self.edit, self.drag, self.msg = {left}, set(), None, None, ""
        self.fix_overlaps()                                # er kan bediening bij gekomen zijn: dan is de box groter geworden
        return True

    def breadcrumb(self):
        names, g = ["hoofdpatch"], self.root
        for u in self.path:
            n = g.nodes[u]
            names.append(box_text(TYPES[n["type"]], n["args"]))
            g = n["sub"]
        return " > ".join(names)

    def set_graph(self, graph):
        self.graph = graph
        self.sel, self.sel_links, self.edit, self.drag, self.msg = set(), set(), None, None, ""
        self.undo_stack, self.redo_stack, self._pre = [], [], None
        self._good = None
        msgs = share_subpatches(graph)                     # oude patch: zelfde naam met een andere inhoud -> eigen naam
        if msgs:
            self.msg = msgs[-1]

    # ---- ongedaan maken ---------------------------------------------------------------------
    UNDO_MAX = 100

    def _key(self, d):
        def strip(d):
            d = dict(d)
            d["nodes"] = [{k: (strip(v) if k == "sub" else v) for k, v in n.items() if k != "val"} for n in d["nodes"]]   # een schuifstand telt niet als bewerking
            for n in d["nodes"]:
                if n.get("cells"):
                    n["cells"] = [{k: v for k, v in c.items() if k != "val"} for c in n["cells"]]
                    if not any(n["cells"]):
                        del n["cells"]
            return d
        return json.dumps(strip(d), sort_keys=True)

    def _begin(self):
        if self._pre is None:
            self._pre = self.root.to_dict()

    def _end(self):
        pre, self._pre = self._pre, None
        renamed, self._renamed = self._renamed, []
        if pre is not None and self._key(pre) != self._key(self.root.to_dict()):
            self._share(renamed)
            self.undo_stack.append(pre)
            del self.undo_stack[:-self.UNDO_MAX]
            self.redo_stack.clear()
            self._good = None                              # opnieuw vastleggen bij de volgende herstelpunt-vraag

    # ---- herstel na een onverwachte fout ----------------------------------------------------------
    def rollback(self):
        """Een bewerking ging halverwege mis: terug naar de graph van voor de bewerking (niet op de ongedaan-maakstapel)."""
        pre, self._pre, self._renamed = self._pre, None, []
        if pre is not None:
            self._restore(pre)

    def intact(self):
        """Is de graph heel: kan hij bewaard en weer gelezen worden, en bestaat het geopende subpatch?"""
        try:
            Graph.from_dict(self.root.to_dict())
            self.graph
            return True
        except Exception:
            return False

    def mark_good(self):
        """Legt de huidige graph vast als herstelpunt (alleen als hij heel is en er geen bewerking loopt)."""
        if self._good is None and self._pre is None and self.intact():
            self._good = self.root.to_dict()

    def recover(self):
        """Na een onverwachte fout: een halve bewerking terugdraaien; is de graph daarna niet heel, terug naar het laatste
        herstelpunt (of de laatste goede stap op de ongedaan-maakstapel). Daarna bestaat alles wat geselecteerd of
        geopend is. Geeft een korte beschrijving van wat er hersteld is."""
        what = []
        if self._pre is not None:
            self.rollback()
            what.append("de halve bewerking is teruggedraaid")
        if not self.intact():
            for data in ([self._good] if self._good is not None else []) + self.undo_stack[::-1]:
                try:
                    self._restore(data)
                except Exception:
                    continue
                if self.intact():
                    what.append("de graph is teruggezet naar de laatste goede toestand")
                    break
            else:
                self.root.nodes, self.root.links, self.root.outlets = {}, [], {}
                self.root.fixed_delays, self.root.block_delays = set(), set()
                what.append("de graph was niet te herstellen en is leeggemaakt")
        while self.path:
            try:
                self.graph
                break
            except (KeyError, TypeError, AttributeError):
                self.path.pop()
        g = self.graph
        self.sel = {u for u in self.sel if u in g.nodes}
        self.sel_links = {l for l in self.sel_links if l in set(g.links)}
        self.edit, self.drag, self.typing = None, None, None
        self.events.append(("structure",))
        return ", ".join(what)

    def _share(self, renamed):
        """Subpatches met dezelfde naam zijn een definitie: wat in het geopende subpatch (en de subpatches eromheen)
        veranderde, gaat naar alle andere met die naam (in dezelfde ongedaan-maakstap)."""
        edited = [tuple(self.path[:k]) for k in range(len(self.path), 0, -1)]
        if not edited and not renamed and not any(n.get("sub") is not None for n in self.root.nodes.values()):
            return
        before = self._key(self.root.to_dict())
        try:
            msgs = share_subpatches(self.root, edited, renamed)
        except (KeyError, IndexError):
            return
        if msgs:
            self.msg = msgs[-1]
        if self._key(self.root.to_dict()) != before:
            self.events.append(("structure",))

    def _restore(self, data):
        def keep_vals(old, new):                           # schuifstanden blijven zoals ze nu zijn (ook in subpatches)
            for u, n in old.nodes.items():
                m = new.nodes.get(u)
                if m is None:
                    continue
                if n.get("val") is not None:
                    m["val"] = n["val"]
                if n.get("cells") and TYPES[m["type"]].get("grid"):
                    for c, o in zip(grid_cells(m), grid_cells(n)):
                        c.pop("val", None)
                        c.update({"val": o["val"]} if o.get("val") is not None else {})
                if n.get("sub") is not None and m.get("sub") is not None:
                    keep_vals(n["sub"], m["sub"])
        g = Graph.from_dict(data)
        keep_vals(self.root, g)
        root = self.root
        keep = root._next_uid
        root.nodes, root.links, root.outlets = g.nodes, g.links, g.outlets
        root.fixed_delays = g.fixed_delays
        root.block_delays = g.block_delays
        root._next_uid = max(keep, g._next_uid)
        while self.path:                                   # de subpatch waar je in zat bestaat misschien niet meer
            try:
                self.graph
                break
            except KeyError:
                self.path.pop()
        g = self.graph
        self.sel = {u for u in self.sel if u in g.nodes}
        self.sel_links = {l for l in self.sel_links if l in set(g.links)}
        self.let_go()
        self.edit, self.drag = None, None
        self.events.append(("structure",))

    def undo(self):
        if not self.undo_stack:
            self.msg = "niets om ongedaan te maken"
            return False
        self.redo_stack.append(self.root.to_dict())
        self._restore(self.undo_stack.pop())
        self._good = None
        self.msg = "ongedaan gemaakt"
        return True

    def redo(self):
        if not self.redo_stack:
            self.msg = "niets om opnieuw te doen"
            return False
        self.undo_stack.append(self.root.to_dict())
        self._restore(self.redo_stack.pop())
        self._good = None
        self.msg = "opnieuw gedaan"
        return True

    def pop_events(self):
        ev, self.events = self.events, []
        return ev

    # ---- onthouden zolang er niets verandert --------------------------------------------------
    def scene(self):
        """Een sleutel van alles in de graph die je ziet (met wat in zijn boxes zit) behalve de waarden (zie values): verandert er iets,
        dan is hij anders. De indeling hangt niet van de waarden af, en de MCU stuurt er honderden per seconde."""
        def own(n):
            d = {k: v for k, v in n.items() if k not in LIVE_KEYS and k != "sub"}
            if d.get("cells"):
                d["cells"] = [{k: v for k, v in c.items() if k not in LIVE_KEYS} for c in d["cells"]]
            return repr(d)

        def walk(g):
            for u, n in g.nodes.items():
                sub = n.get("sub")
                if sub is None:
                    yield u, own(n)
                else:
                    yield u, own(n), tuple(walk(sub))
            yield repr(g.links), repr(g.outlets), repr(g.block_delays)
        g = self.graph
        d = self.drag
        up = [repr(x) for x in (self._above() if self.path else ())]
        return id(g), tuple(self.path), tuple(walk(g)), tuple(up), tuple(d["orig"]) if d and d.get("kind") == "move" else None

    def values(self):
        """De standen van alle bediening in de graph die je ziet, ook die in subpatches en matrices."""
        out = []

        def walk(g):
            for n in g.nodes.values():
                out.append(n.get("val"))
                out.extend(c.get("val") for c in n.get("cells") or ())
                if n.get("sub") is not None:
                    walk(n["sub"])
        walk(self.graph)
        return out

    def _above(self):
        """Wat er buiten het geopende subpatch meetelt: de parameters en waarden erboven (grenzen als [knob 0 max])."""
        g = self.root
        for u in self.path:
            for n in g.nodes.values():
                if TYPES[n["type"]]["kind"] == "param":
                    yield n["args"]
            n = g.nodes[u]
            yield n["type"], n["args"], n.get("params")
            g = n["sub"]

    @contextlib.contextmanager
    def freeze(self, scene=None):
        """Binnen dit blok verandert de patch niet: de indeling wordt maar een keer uitgerekend, en blijft bewaard zolang scene()
        hetzelfde is (scene: die sleutel, als hij al bekend is)."""
        if self._frozen is not None:
            yield
            return
        key = self.scene() if scene is None else scene
        if self._memo[0] != key:
            self._memo = (key, {})
        self._frozen = self._memo[1]
        try:
            yield
        finally:
            self._frozen = None

    # ---- geometrie ----------------------------------------------------------

    def n_inputs(self, uid):
        n = self.graph.nodes[uid]
        return n_inputs_of(n, TYPES[n["type"]])        # (de grenzen van een slider zijn alleen argumenten; bus.join heeft er n)

    @memo
    def pins(self, uid):
        """De ingangen met een pin (zonder getal in de box), van links naar rechts; de nummers zijn die van alle ingangen."""
        n = self.graph.nodes[uid]
        return visible_inputs(n, TYPES[n["type"]])

    @memo
    def n_outlets(self, uid):
        n = self.graph.nodes[uid]
        return n_outlets_of(n, TYPES[n["type"]])

    @memo
    def kind_of(self, uid):
        return TYPES[self.node(uid)["type"]]

    def is_slider(self, uid):
        return self.widget(uid) == "slider"

    def widget(self, uid):
        """'slider', 'knob', 'toggle', 'trigger', 'momentary', 'num', 'meter' of None (een gewone box). Net als bij de andere functies over
        bediening mag uid ook het pad van een onderdeel zijn (zie canvas_panel.py). Een toggle met drie of meer standen is een slider
        (zie stepped)."""
        w = self.kind_of(uid).get("widget")
        return "slider" if w == "toggle" and self.stepped(uid) else w

    def stepped(self, uid):
        """Een toggle met drie of meer standen (toggle 0 5 7): een schuifregelaar die in stappen gaat; zijn stand is een nummer vanaf 0."""
        spec = self.kind_of(uid)
        return spec["states"] and not spec.get("grid") and is_stepped(self.node(uid), spec)

    def shown_value(self, uid):
        """De waarde die een bedieningsbox geeft: zijn stand, of bij een toggle met standen de waarde daarvan (None: niet te berekenen)."""
        v, n = self.widget_value(uid), self.plain_node(uid)
        states = states_of(n, TYPES[n["type"]])
        return states[int(v)] if states else v

    # ---- in-/uitgangen en MIDI-koppeling (voor de kleuren en het label naast een midi-box) -------------------
    @memo
    def io_kind(self, uid):
        """'io' (een in- of uitgang van de MCU: audio of MIDI), 'learned' (bediening die via MIDI-learn gekoppeld is) of None."""
        name = self.kind_of(uid)["name"]
        if name in AUDIO_IO or name.startswith("midi."):
            return "io"
        if self.widget(uid) in LEARN_WIDGETS and self.is_learned(uid):
            return "learned"
        return None

    def _input_value(self, uid, slot):
        """Waarde van ingang `slot` uit het argument of de standaardwaarde; None als er een draad aan hangt."""
        if any(l[1] == uid and l[2] == slot for l in self.graph.links):
            return None
        n, spec = self.node(uid), self.kind_of(uid)
        slots = arg_slots(spec)
        k = slots.index(slot) if slot in slots else None
        nums = [a for a in n["args"] if not isinstance(a, str)]
        return nums[k] if k is not None and k < len(nums) else spec["inputs"][slot]["default"]

    def midi_binding(self, uid):
        """(soort, kanaal 1..16 of None, nummer of None) van een midi-box: aan welk MIDI-bericht hij gekoppeld is (None bij een draad)."""
        spec = self.kind_of(uid)
        kind = MIDI_BIND.get(spec["name"])
        if kind is None or kind == "raw":
            return (kind, None, None)
        names = [i["name"] for i in spec["inputs"]]
        ch = self._input_value(uid, names.index("ch"))
        num = self._input_value(uid, names.index("cc" if kind == "cc" else "num")) if kind in ("cc", "nrpn") else None
        return (kind, None if ch is None else int(ch), None if num is None else int(num))

    def midi_label(self, uid):
        """Leesbaar label voor naast een midi-box, bijv. '<- CC 74, kanaal 1'."""
        if self.widget(uid) in LEARN_WIDGETS:
            return self.widget_midi_label(uid)
        kind, ch, num = self.midi_binding(uid)
        if kind is None:
            return ""
        if kind == "raw":
            return "<- alle MIDI (ruw)"
        chs = "kanaal via draad" if ch is None else f"kanaal {ch}"
        what = {"cc": f"CC {'?' if num is None else num}", "nrpn": f"NRPN {'?' if num is None else num}",
                "note": "noten", "bend": "pitch bend"}[kind]
        if kind in ("cc", "nrpn") and num is None:
            what = f"{kind.upper()} via draad"
        arrow = "->" if self.kind_of(uid)["name"] in MIDI_OUT else "<-"
        return f"{arrow} {what}, {chs}"

    @memo
    def learn_tag(self, uid):
        """Kort label in een geleerde bedieningsbox: kanaal en nummer, bijv. 'CC74 k3', 'N60 k1' (noot), 'PB k2'
        (pitch bend), 'AT k1' (aftertouch), 'PC k1' (program change); k = MIDI-kanaal 1..16. Leeg zonder koppeling."""
        n = self.node(uid)
        if self.widget(uid) not in LEARN_WIDGETS or midi_bind(n, self.kind_of(uid)) is None or n["learn"].get("auto"):
            return ""                                      # (auto: een adres voor het touchscreen, zie touch.py)
        lr = n["learn"]
        num = int(lr.get("num", 0))
        what = {"cc": f"CC{num}", "nrpn": f"NRPN{num}", "note": f"N{num}", "bend": "PB", "at": "AT", "pat": f"AT N{num}",
                "prog": "PC"}[lr["kind"]]
        return f"{what} k{int(lr.get('ch', 1))}"

    @memo
    def tag_rect(self, uid, rect=None):
        """(inhoud, strook) van een bedieningsbox: de rechthoek waarin de bediening getekend wordt en, als hij geleerd is, de
        strook met het label (None zonder label). Een getalbox heeft het label rechts in dezelfde regel.
        rect: de rechthoek van de box, als die al bekend is."""
        x, y, w, h = rect or self.rect(uid)
        tag = self.learn_tag(uid)
        if not tag or self.is_cell(uid):                   # (een cel van een matrix is te klein voor een label: die krijgt een kleur)
            return (x, y, w, h), None
        if self.widget(uid) == "num":
            tw = len(tag) * TAG_CHAR_W + 6
            return (x, y, w - tw, h), (x + w - tw, y, tw, h)
        return (x, y, w, h - TAG_H), (x, y + h - TAG_H, w, TAG_H)

    def widget_midi_label(self, uid):
        """Label van een bedieningsbox met MIDI-learn, bijv. '<- CC 74, kanaal 1'; leeg zonder koppeling."""
        n = self.node(uid)
        if midi_bind(n, self.kind_of(uid)) is None:
            return ""
        lr = n["learn"]
        num = int(lr.get("num", 0))
        note = "noot" if self.kind_of(uid)["widget"] in NOTE_WIDGETS else "velocity noot"
        what = {"cc": f"CC {num}", "nrpn": f"NRPN {num}", "note": f"{note} {num}", "bend": "pitch bend",
                "at": "aftertouch", "pat": f"aftertouch noot {num}", "prog": "program change"}[lr["kind"]]
        return f"<- {what}, kanaal {int(lr.get('ch', 1))}"

    def is_learned(self, uid):
        """True als de box via MIDI-learn gekoppeld is en de argumenten nog bij dat bericht horen."""
        lr = self.node(uid).get("learn")
        if not lr:
            return False
        if self.widget(uid) in LEARN_WIDGETS:          # bedieningsbox: de koppeling staat los van de argumenten
            return midi_bind(self.node(uid), self.kind_of(uid)) is not None and not lr.get("auto")
        kind, ch, num = self.midi_binding(uid)
        return ch is not None and ch == lr.get("ch") and (kind not in ("cc", "nrpn") or num == lr.get("num"))

    def has_outlet(self, uid):
        return self.n_outlets(uid) > 0

    def resizable_h(self, uid):
        """De bedieningsboxen, een matrix en een gedraaide box zijn los van breedte in hoogte te schalen."""
        return bool(self.widget(uid)) or self.is_grid(uid) or self.flipped(uid)

    def flipped(self, uid):
        """Zitten de ingangen links en de uitgangen rechts (in plaats van boven en onder)?"""
        return bool(self.node(uid).get("flip"))

    def grip_rect(self, uid):
        """De rand waaraan je een tekstbox schaalt: rechts, of onder bij een gedraaide box. None als hij er geen heeft (bediening, getalbox, commentaar)."""
        if not self.wraps(uid) or self.kind_of(uid)["kind"] == "comment":
            return None
        x, y, w, h = self.rect(uid)
        return (x, y + h - RESIZE_ZONE, w, RESIZE_ZONE) if self.flipped(uid) else (x + w - RESIZE_ZONE, y, RESIZE_ZONE, h)

    def wraps(self, uid):
        """Mag de tekst van deze box over meer regels lopen als je hem smaller maakt? (Niet bij bediening: die heeft geen tekst.)"""
        return not self.widget(uid) and not self.is_grid(uid)

    @memo
    def shown_text(self, uid):
        """De tekst van een box zoals hij erin staat: met regeleinden als de box smaller gemaakt is dan de tekst."""
        text, w = self.text_of(uid), self.node(uid).get("w")
        return wrap_text(text, w) if w is not None and self.wraps(uid) else text

    def natural_width(self, uid):
        """De breedte zonder schalen: precies de tekst (of de bediening van een subpatch, als die breder is)."""
        return max(self._text_width(uid, self.text_of(uid)), self._panel_size(uid)[0])

    def panel_offset(self, uid):
        """Waar de bediening in de box van een subpatch begint: onder zijn naam."""
        return TEXT_PAD, self.title_height(uid)

    @memo
    def title_height(self, uid):
        """De hoogte van de tekst in een tekstbox (bij een subpatch met bediening staat die daaronder)."""
        return box_height(self.shown_text(uid))

    def _panel_size(self, uid):
        """(breedte, hoogte) die de bediening van een subpatch in zijn box nodig heeft, met de rand; (0, 0) als er geen is."""
        inner = self.panel(uid) if self.graph.nodes[uid].get("sub") is not None else None
        return (inner[0][0] + 2 * TEXT_PAD, inner[0][1] + PANEL_PAD) if inner else (0, 0)

    def _text_width(self, uid, text):
        return box_width(text, 0 if self.flipped(uid) else self._n_side(uid))

    def _n_side(self, uid):
        """Het grootste aantal aansluitingen aan een kant van de box."""
        return max(len(self.pins(uid)), self.n_outlets(uid))

    def min_size(self, uid):
        tag = self.learn_tag(uid)
        tw = len(tag) * TAG_CHAR_W + 6 if tag else 0
        if self.widget(uid) in WIDGET_SIZE:
            mw, mh = WIDGET_SIZE[self.widget(uid)][1]
            return (max(mw, tw), mh + (TAG_H if tag else 0))
        if self.widget(uid) == "num":
            return (NUM_MIN + tw, BOX_H)
        if self.is_grid(uid):
            return (0, 0)                                     # (zie grid_resize)
        # een tekstbox: zo smal als het langste woord; de hoogte is die van nu
        return (max(self._text_width(uid, wrap_text(self.text_of(uid), 0)), self._panel_size(uid)[0]), self._text_height(uid))

    def _text_height(self, uid):
        """De hoogte die een tekstbox nodig heeft; gedraaid ook voor de aansluitingen ernaast."""
        h = box_height(self.shown_text(uid)) + self._panel_size(uid)[1]
        return max(h, pin_space(self._n_side(uid))) if self.flipped(uid) else h

    def slider_size(self, uid):
        """(breedte, hoogte) van een slider zoals hij geschaald is, zonder de strook van MIDI-learn."""
        n, (dw, dh) = self.node(uid), WIDGET_SIZE["slider"][0]
        h = n.get("h")
        return (n.get("w") or dw, dh if not h else h - (TAG_H if self.learn_tag(uid) else 0))

    def slider_horizontal(self, uid):
        """Een slider ligt als hij breder is dan hoog."""
        w, h = self.slider_size(uid)
        return w > h

    def square_size(self, uid):
        """De zijde van een toggle, trigger of momentary (altijd vierkant)."""
        n, ((d, _), (m, _)) = self.node(uid), WIDGET_SIZE[self.widget(uid)]
        return max(m, min(v for v in (n.get("w"), n.get("h")) if v) if n.get("w") or n.get("h") else d)

    @memo
    def rect(self, uid):
        """(x, y, breedte, hoogte) van een box. Onthouden zolang type, argumenten, plek en maat gelijk blijven."""
        if isinstance(uid, tuple):                         # een onderdeel van een box
            return next((r for p, r in self.items(uid[0]) if p == uid), (0.0, 0.0, 0.0, 0.0))
        n = self.node(uid)
        if n.get("sub") is not None:                       # een patcher: zijn in- en uitgangen hangen van het subpatch af
            return self._rect(uid)
        try:
            key = (n["type"], tuple(n["args"]), n["pos"], n.get("w"), n.get("h"), n.get("flip"), self.learn_tag(uid))
            hash(key)
        except TypeError:
            return self._rect(uid)
        hit = self._rect_memo.get((id(self.graph), uid))
        if hit and hit[0] == key:
            return hit[1]
        r = self._rect(uid)
        self._rect_memo[(id(self.graph), uid)] = (key, r)
        return r

    def _rect(self, uid):
        return tuple(self.graph.nodes[uid]["pos"]) + self.size(uid)

    def size(self, uid):
        """(breedte, hoogte) van een box (of van een bedieningsbox in een subpatch, zoals hij daar is)."""
        n = self.node(uid)
        if self.is_grid(uid):
            return self.grid_layout(uid)[0]
        mw, mh = self.min_size(uid)
        if self.widget(uid) in WIDGET_SIZE:
            if self.widget(uid) in SQUARE:                    # met een label eronder is de box zo breed als dat label
                s = self.square_size(uid)
                return (max(mw, s), s + (TAG_H if self.learn_tag(uid) else 0))
            dw, dh = WIDGET_SIZE[self.widget(uid)][0]
            if self.learn_tag(uid):
                dh += TAG_H                                   # strook met kanaal en nummer onderin
            return (max(mw, n.get("w") or dw), max(mh, n.get("h") or dh))
        if self.wraps(uid):                                   # breed genoeg voor de langste regel die er nu staat
            return (max(n.get("w") or 0, self._text_width(uid, self.shown_text(uid)), self._panel_size(uid)[0]),
                    max(mh, n.get("h") or 0) if self.flipped(uid) else mh)
        return (max(mw, n.get("w") or mw + NUM_W - NUM_MIN), max(mh, n.get("h") or 0))      # getalbox

    def extent(self):
        """Rechteronderhoek van alle boxes (voor de grootte van het tekengebied)."""
        xs = [r[0] + r[2] for r in map(self.rect, self.graph.nodes)]
        ys = [r[1] + r[3] for r in map(self.rect, self.graph.nodes)]
        return (max(xs, default=0.0), max(ys, default=0.0))

    def slider_track(self, uid):
        """(begin x, begin y, eind x, eind y) van een slider: het punt van zijn min en dat van zijn max. De balk vult de hele box."""
        x, y, w, h = self.tag_rect(uid)[0]
        return (x, y + h / 2, x + w, y + h / 2) if self.slider_horizontal(uid) else (x + w / 2, y + h, x + w / 2, y)

    def slider_value(self, uid):
        from compiler import const_value
        n = self.plain_node(uid)
        return const_value(n, TYPES[n["type"]])

    def slider_limits(self, uid):
        from compiler import slider_limits
        n = self.plain_node(uid)
        return slider_limits(n, TYPES[n["type"]])

    def widget_value(self, uid):
        """De stand van een slider, knob, toggle of getalbox (binnen zijn grenzen)."""
        return self.slider_value(uid)

    def widget_limits(self, uid):
        """(min, max) van een slider, knob of getalbox; None bij een getalbox zonder grenzen."""
        from compiler import widget_limits
        n = self.plain_node(uid)
        return widget_limits(n, TYPES[n["type"]])

    def set_value(self, uid, v, touch=True):
        """Nieuwe stand van een bedieningsbox: alleen die cel gaat naar de MCU."""
        if self.node(uid).get("val") != v:
            self.node(uid)["val"] = v
            if touch and self.is_cell(uid):
                self.touch(uid)
            self.events.append(("param", uid))

    def drag_value(self, d, py, shift):
        """knob/getalbox: verticaal slepen verandert de stand (omhoog = meer); Shift maakt het tien keer zo fijn. Een getalbox telt
        in stappen van het cijfer dat je vastpakte (d["unit"]); de cijfers erachter blijven staan.
        Een wissel van Shift tijdens het slepen begint opnieuw vanaf de huidige stand, zodat de waarde niet springt."""
        if shift != d.get("fine"):
            d["fine"], d["y0"], d["v0"] = shift, py, self.widget_value(d["uid"])
        lims = self.widget_limits(d["uid"])
        fine = 0.1 if shift else 1.0
        if d.get("unit"):
            unit = d["unit"] * fine
            v = round(d["v0"] + int((d["y0"] - py) / NUM_DRAG_PX) * unit, 12)
            if lims is not None:
                v = max(min(lims), min(max(lims), v))
        else:
            lo, hi = lims
            v = d["v0"] + (d["y0"] - py) * (hi - lo) / VALUE_DRAG_PX * fine
            v = max(min(lo, hi), min(max(lo, hi), v))
        self.set_value(d["uid"], v)

    def start_value(self, uid, px, py, shift):
        """Begin van het slepen aan een knob of getalbox (zie drag_value)."""
        self.drag = {"kind": "value", "uid": uid, "fine": shift, "y0": py, "v0": self.widget_value(uid)}
        if self.widget(uid) == "num":
            self.drag["unit"] = self.num_unit_at(uid, px)

    def num_field(self, uid, rect=None):
        """(x van de tekst, aantal tekens dat past) van een getalbox; rect: de rechthoek van de box, als die al bekend is."""
        x, _, w, _ = self.tag_rect(uid, rect)[0]
        pad = 4 if self.is_cell(uid) else TEXT_PAD
        return x + pad, max(1, int((w - pad - 1) / CHAR_W))

    def num_unit_at(self, uid, px, rect=None):
        """De stap van het cijfer van een getalbox op x = px: links groot, rechts klein."""
        x, n = self.num_field(uid, rect)
        return num_unit(self.widget_value(uid), int((px - x) // CHAR_W), n)

    # ---- een getal typen in een getalbox (zoals Max/Pd) --------------------------------------
    def type_num(self, ch) -> bool:
        """Een cijfer, '.' of '-' bij precies een geselecteerde getalbox: begint met typen of typt verder. False als het niet
        voor een getalbox is (dan doet de toets wat hij anders doet)."""
        if self.typing is None:
            if self.edit is not None or self.drag or len(self.sel) != 1 or self.sel_links:
                return False
            uid = next(iter(self.sel))
            if self.focus is not None and self.focus[0] == uid:    # in een matrix of subpatch: het getal waar je op klikte
                uid = self.focus
            if not self.has(uid) or self.widget(uid) != "num" or self.is_level(uid):
                return False
            self.typing = {"uid": uid, "text": ""}
        t = self.typing["text"]
        if (ch == "-" and t) or (ch == "." and "." in t) or len(t) >= 16:
            return True                                  # '-' alleen vooraan, een punt, niet eindeloos
        self.typing["text"] = t + ch
        return True

    def type_num_back(self):
        if self.typing is not None:
            self.typing["text"] = self.typing["text"][:-1]

    def type_num_done(self, apply=True):
        """Enter (apply): het getypte getal wordt de stand, begrensd op de grenzen van de box; Esc: annuleren."""
        t, self.typing = self.typing, None
        if not apply or t is None or not self.has(t["uid"]) or self.sel != {self.top(t["uid"])}:
            return                                       # (ook als je intussen iets anders koos of een subpatch in ging)
        try:
            v = float(t["text"])
        except ValueError:
            return                                       # leeg, '-' of '.': niets
        if not math.isfinite(v):
            return
        lims = self.widget_limits(t["uid"])
        if lims is not None:
            lo, hi = min(lims), max(lims)
            v = max(lo, min(hi, v))
        self.set_value(t["uid"], v)                      # zoals slepen: een stand telt niet als bewerking (geen undo-stap)

    def click_widget(self, uid):
        """Een klik (zonder slepen) op een toggle zet hem om; op een trigger geeft hij een puls."""
        w = self.widget(uid)
        if w == "toggle":
            self.set_value(uid, 0.0 if self.widget_value(uid) else 1.0)
        elif w == "trigger":
            n = self.node(uid)
            n["hits"] = next(_HITS)                 # niet bewaard: elke klik een nieuwe stand van de teller
            n["flash"] = time.time()                # de editor laat de knop even oplichten
            if self.is_cell(uid):
                self.touch(uid)
            self.events.append(("param", uid))

    def press(self, uid):
        """Muisknop op een momentary: ingedrukt tot let_go()."""
        self.drag = {"kind": "press", "uid": uid}
        self.set_value(uid, 1.0)

    def let_go(self):
        """De momentary die je met de muis ingedrukt houdt, is weer los (in een matrix blijft gekozen wat er gekozen is)."""
        d = self.drag
        if d and d["kind"] == "press" and self.has(d["uid"]) and self.widget(d["uid"]) == "momentary":
            self.set_value(d["uid"], 0.0, touch=False)

    def set_slider_at(self, uid, px, py):
        """De stand van een slider volgt de muis (langs zijn lengte)."""
        x0, y0, x1, y1 = self.slider_track(uid)
        lo, hi = self.widget_limits(uid)
        t = (px - x0) / (x1 - x0) if self.slider_horizontal(uid) else (py - y0) / (y1 - y0)
        if self.stepped(uid):                              # elke stand een even groot stuk
            return self.set_value(uid, float(state_index(t * (hi + 1), int(hi) + 1)))
        self.set_value(uid, lo + (hi - lo) * max(0.0, min(1.0, t)))

    @memo
    def pin_pos(self, uid, side, k):
        """Het punt op de rand van de box waar een aansluiting zit: side 'in' met ingang k of 'out' met uitgang k. Ze staan van
        links naar rechts boven en onder, of bij een gedraaide box van boven naar beneden links en rechts."""
        x, y, w, h = self.rect(uid)
        if side == "in":
            pins = self.pins(uid)
            n = len(pins)
            k = min(pins.index(k) if k in pins else sum(1 for p in pins if p < k), max(0, n - 1))
        else:
            n = self.n_outlets(uid)
        if self.flipped(uid):
            return (x if side == "in" else x + w, y + IO_W / 2 + ((h - IO_W) * k / (n - 1) if n > 1 else 0))
        return (x + IO_W / 2 + ((w - IO_W) * k / (n - 1) if n > 1 else 0), y if side == "in" else y + h)

    def pin_dist(self, uid, side, k, px, py):
        """Afstand van de muis tot een aansluiting, gemeten langs de rand van de box."""
        cx, cy = self.pin_pos(uid, side, k)
        return abs(py - cy) if self.flipped(uid) else abs(px - cx)

    def inlet_x(self, uid, slot):
        return self.pin_pos(uid, "in", slot)[0] - IO_W / 2

    def outlet_x(self, uid, j=0):
        return self.pin_pos(uid, "out", j)[0] - IO_W / 2

    def inlet_anchor(self, uid, slot):
        """Waar een draad op een ingang aankomt: in de cirkel boven de bovenrand (gedraaid: naast de linkerrand)."""
        x, y = self.pin_pos(uid, "in", slot)
        return (x - IO_OUT, y) if self.flipped(uid) else (x, y - IO_OUT)

    def outlet_anchor(self, uid, j=0):
        """Waar een draad uit een uitgang vertrekt: in de cirkel onder de onderrand (gedraaid: naast de rechterrand)."""
        x, y = self.pin_pos(uid, "out", j)
        return (x + IO_OUT, y) if self.flipped(uid) else (x, y + IO_OUT)

    def link_points(self, link):
        """Hoekpunten van een draad: met rechte hoeken om de boxes heen (zie routes())."""
        pts = self.routes().get(link)
        if pts is None:
            s, d, slot = link
            pts = [self.outlet_anchor(s, self.graph.outlet_of(link)), self.inlet_anchor(d, slot)]
        return pts

    @memo
    def routes(self, moving=None):
        """{draad: punten} voor alle draden van de zichtbare graph. Boxes die je nu versleept (of `moving`) tellen niet als
        obstakel: zo kun je een box met Shift in een draad zetten. Een draad wordt alleen opnieuw berekend als zijn
        uiteinden of de boxes in zijn zoekgebied veranderen; daarna worden draden die over hetzelfde stuk lopen naast
        elkaar gelegd (router.nudge)."""
        g = self.graph
        rects = {u: self.rect(u) for u in g.nodes}
        d = self.drag
        if moving is None:
            moving = frozenset(d["orig"]) if d and d.get("kind") == "move" else frozenset()
        moving = frozenset(moving)
        links = tuple((l, g.outlet_of(l)) for l in g.links)
        flip = {u: self.flipped(u) for u in g.nodes}
        key = (id(g), tuple(sorted(rects.items())), moving, links, tuple(sorted(u for u in flip if flip[u])))
        if self._routes[0] == key:
            return self._routes[1]
        obs = [r for u, r in sorted(rects.items()) if u not in moving]
        # de aansluitingen van de draden en hun rechte stukjes: een andere draad loopt daar niet vlak langs (dat leek een
        # dubbele draad); de draden van dezelfde aansluiting zelf hebben er geen last van (zie router.pin_rects)
        obs += sorted({r for (s_, d_, slot), outlet in links if s_ not in moving and d_ not in moving
                       for r in router.pin_rects(self.outlet_anchor(s_, outlet), self.inlet_anchor(d_, slot), flip[s_], flip[d_])})
        out, cache = {}, {}
        for link, outlet in links:
            s_, d_, slot = link
            p, q = self.outlet_anchor(s_, outlet), self.inlet_anchor(d_, slot)
            ck = (id(g), link)
            hit = self._route_cache.get(ck)
            ends = (p, q, flip[s_], flip[d_])
            if hit and hit[0] == ends and hit[2] == router.in_region(hit[3], obs):
                pts = hit[4]
                cache[ck] = hit
            else:
                pts, box = router.route_region(p, q, obs, flip[s_], flip[d_])
                cache[ck] = (ends, None, router.in_region(box, obs), box, pts)
            out[link] = pts
        out = router.nudge(out, {l: (l[0], o) for l, o in links}, list(rects.values()))   # draden niet over elkaar
        self._route_cache = {**{k: v for k, v in self._route_cache.items() if k[0] != id(g)}, **cache}
        self._routes = (key, out)
        return out

    def wire_shapes(self):
        """{draad: punten om te tekenen}: routes() met afgeronde bochten en boogjes over kruisende draden."""
        routes = self.routes()
        if self._shapes[0] is routes:
            return self._shapes[1]
        g = self.graph
        hops = wire_hops(routes, {l: (l[0], g.outlet_of(l)) for l in routes})
        out = {l: wire_shape(pts, hops.get(l)) for l, pts in routes.items()}
        self._shapes = (routes, out)
        return out

    def _pin_hit(self, uid, px, py):
        """De in- of uitgang van box uid bij (px, py), of None. De raakzone is ruimer dan de tekening; bij een tekstbox ligt hij ook
        een stukje in de box (bij bediening niet: daar bedien je hem)."""
        x, y, w, h = self.rect(uid)
        flip, inner = self.flipped(uid), 6 if self.wraps(uid) else 0
        for side, ks in (("out", range(self.n_outlets(uid))), ("in", self.pins(uid))):
            if flip:
                d = px - (x + w) if side == "out" else x - px         # zo ver buiten de rand
            else:
                d = py - (y + h) if side == "out" else y - py
            if not -inner <= d <= IO_PAD_Y:
                continue
            near = [(self.pin_dist(uid, side, k, px, py), k) for k in ks]
            if near and min(near)[0] <= IO_W / 2 + IO_PAD_X:
                return ("outlet" if side == "out" else "inlet", uid, min(near)[1])
        return None

    # ---- hit-testing ----------------------------------------------------------
    def hit(self, px, py):
        """-> ('outlet'|'inlet'|'box'|'resize'|'slider'|'value'|'press', uid, slot) | ('slider'|'value'|'press', pad van een onderdeel, 0)
        | ('link', (s, d, slot), 0) | None"""
        under = None                                                 # de boxen onder de muis (pas uitgerekend als nodig)
        for uid in sorted(self.graph.nodes, reverse=True):          # nieuwste box ligt bovenop
            x, y, w, h = self.rect(uid)
            inside = x <= px <= x + w and y <= py <= y + h
            if not inside:                                           # een aansluiting buiten de box: een box die je echt aanwijst gaat voor
                if under is None:
                    under = [u for u in self.graph.nodes if (lambda r: r[0] <= px <= r[0] + r[2] and r[1] <= py <= r[1] + r[3])(self.rect(u))]
                if under:
                    continue
            else:                                                    # de greep gaat voor een aansluiting ernaast
                text = self.wraps(uid)
                right = px >= x + w - (EDGE if not text or self.flipped(uid) else RESIZE_ZONE)
                bottom = self.resizable_h(uid) and py >= y + h - (RESIZE_ZONE if text else EDGE)
                if right or bottom:
                    return ("resize", uid, ("w" if right else "") + ("h" if bottom else ""))
            pin = self._pin_hit(uid, px, py)
            if pin:
                return pin
            if inside:
                w_ = self.widget(uid)
                if w_ is None:                                       # een matrix, of een subpatch met bediening
                    item = self.item_hit(uid, px, py)
                    if item:
                        return item
                if w_ == "slider" and not self.is_level(uid) and px > x + EDGE and py > y + EDGE and py < self.tag_rect(uid)[0][3] + y:
                    return ("slider", uid, 0)
                if w_ == "knob" and not self.is_level(uid) and py > y + KNOB_HEAD:
                    return ("value", uid, 0)
                if w_ == "num" and not self.is_level(uid) and px > x + EDGE and py > y + 2:
                    return ("value", uid, 0)
                if w_ == "momentary" and px > x + EDGE and py > y + EDGE and py < self.tag_rect(uid)[0][3] + y:
                    return ("press", uid, 0)
                return ("box", uid, 0)
        for link, pts in self.routes().items():
            if any(_seg_dist(px, py, *p, *q) <= HIT for p, q in zip(pts, pts[1:])):
                return ("link", link, 0)
        return None
