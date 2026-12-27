"""Editor-deel: de uitleg bij de box onder de muis en het hulpvenster."""
import struct
import time
import dearpygui.dearpygui as dpg

import protocol as proto
import subfiles
from nodespec import grid_words
from compiler import BANK, IF, LEARN_WIDGETS, LOOKUP_NODE, SYSEX_TEXT, TYPES, arg_names
from protocol import SPEC
from ui_style import HELP_KEYS, OK_GREEN, PROBE_S, TIP_DELAY, WIRE_TIP_CHANNELS, WIRE_TIP_DELAY, WARN_AMBER, WHITE, usb_label, use_palette
use_palette(globals())                          # de kleurnamen (BG, BOX_FILL, ...): zie ui_style.set_palette


class EditorHelp:
    """Editor-deel: uitleg en hulp. Zie editor.py."""

    # ---- hulp: uitleg bij een box en het hulpvenster ----------------------------------------------------
    def tip_lines(self, hit):
        """Regels uitleg bij wat onder de muis ligt: ('box'|'slider'|'inlet'|'outlet', uid, slot) -> [str]."""
        kind, uid, slot = hit
        if kind == "link":
            return self.wire_tip(uid)
        if isinstance(uid, tuple):
            return self.item_tip(uid)
        n = self.cv.graph.nodes.get(uid)
        if n is None:
            return []
        spec = TYPES[n["type"]]
        inputs = spec["inputs"][:self.cv.n_inputs(uid)] if spec["states"] else spec["inputs"]    # toggle: index alleen bij drie of meer standen
        if kind == "inlet":
            if spec.get("hidden_inputs") or slot >= len(spec["inputs"]):
                return [f"ingang van {spec['name']}: {spec['level_in']}"] if spec.get("level_in") else [f"ingang {slot + 1} van {spec['name']}"]
            i = spec["inputs"][slot]
            n_in = sum(1 for x in inputs if not x.get("hidden"))
            lines = [f"ingang {slot + 1}/{n_in}: {i['name']}" + (f" - {i['doc']}" if i.get("doc") else "")]
            src = [l for l in self.cv.graph.links if l[1] == uid and l[2] == slot]
            if src:
                lines.append(f"komt van: {self.cv.text_of(src[0][0])}")
            elif spec.get("grid"):
                lines.append("niet verbonden: verandert niets")
            else:
                lines.append(("niet verbonden; waarde uit het argument of standaard " if i["arg"] else "niet verbonden; standaard ") + f"{i['default']:g}")
            if i["arg"]:
                lines.append("ook in te vullen als argument in de box (een draad gaat voor)")
            return lines
        if kind == "outlet":
            head = f"uitgang {slot + 1}" if self.cv.n_outlets(uid) > 1 else "uitgang"
            if spec.get("role") == "split" or (spec.get("mc") or {}).get("role") == "split":
                sizes = [int(a) for a in n["args"]]
                head += f": {sizes[slot]} kanaal/kanalen" if slot < len(sizes) else ": de overige kanalen"
                return [head]
            if spec["outs"] and slot < len(spec["outs"]):          # node met meerdere uitgangen (midi.in): elke uitgang eigen uitleg
                o = spec["outs"][slot]
                lines = [f"{head}: {o['name']} - {o['doc']}"]
            else:
                lines = [head + (f": {spec['out']}" if spec.get("out") else "")]
            cells = self.compiled.chan.get(self.cv.fid(uid)) if self.compiled else None
            cell = (cells[slot] if spec["outs"] and slot < len(cells) else cells[0]) if cells else None
            v = self.cellvals.get(cell) if cell is not None else None
            if v is not None and not spec.get("viewer"):
                lines.append(f"nu: {v:.4g}")
            return lines
        lines = [" ".join([spec["name"]] + arg_names(spec)), spec["doc"]]
        if spec.get("grid") and grid_words(n)[0]:
            lines.append(f"naam: {grid_words(n)[0]} (voor read en write)")
        ins = [i["name"] + (f"={i['default']:g}" if i["arg"] else "") for i in inputs if not i.get("hidden")]
        if ins and not spec.get("hidden_inputs"):
            lines.append("ingangen: " + ", ".join(ins))
        if spec.get("level_in") or self.cv.stepped(uid):
            lines += self.value_tip(uid)
        if spec.get("imm"):
            lines.append(f"vast nummer: {spec['imm']['name']}")
            if spec["name"] in ("usb.in", "usb.out"):
                k = self.usb[spec["name"] == "usb.out"]
                lines.append(f"nu gekozen: {usb_label(self.usb)}" + ("" if n["args"] and n["args"][0] in range(k) else "; dit kanaal doet dan niets"))
        if spec["outs"]:
            lines.append("uitgangen: " + ", ".join(o["name"] for o in spec["outs"]))
        label = self.cv.midi_label(uid) if spec["name"].startswith("midi.") or self.cv.widget(uid) in LEARN_WIDGETS else ""
        if label:
            lr = n.get("learn") if self.cv.is_learned(uid) else None
            lines.append(f"MIDI: {label[3:]}" + (" (via MIDI-learn)" if lr else "")
                         + ("" if self.learn_mode(uid) is None else "; L = MIDI-learn")
                         + ("; Shift+L = loskoppelen" if self.cv.widget(uid) in LEARN_WIDGETS else ""))
        elif self.cv.widget(uid) in LEARN_WIDGETS:
            lines.append("L = MIDI-learn")
        if self.pong and spec["id"] not in self.pong["supported"] and spec["kind"] in ("op", "mc", "delay"):
            lines.append("! niet beschikbaar op de MCU")
        st = self.sub_status.get(self.cv.sub_label(uid))
        if st in subfiles.OUT_OF_SYNC:
            lines.append(f"* niet synchroon met subpatchers/{self.cv.sub_label(uid)}.direk: {subfiles.TEXT[st]} "
                         f"(rechtsklik: opnieuw laden of opslaan naar bestand)")
        return lines

    # ---- de waarde op een draad: de editor leest de cel van de bron uit de MCU ---------------------------
    def wire_tip(self, link):
        """Wat er door een draad gaat, en van waar naar waar hij loopt."""
        cv, g = self.cv, self.cv.graph
        if link not in g.links:
            return []
        s, d, slot = link

        def end(u, k, pins):
            return cv.text_of(u).replace("\n", " ")[:40] + (f" ({k + 1})" if pins > 1 else "")
        lines = [f"{end(s, g.outlet_of(link), cv.n_outlets(s))} -> {end(d, slot, len(cv.pins(d)))}"]
        cells = self.wire_cells(link)
        if not self.link:
            return lines
        vals = [self.probed.get(c) for c in cells[:WIRE_TIP_CHANNELS]]
        shown = "  ".join("?" if v is None else f"{v:.4g}" for v in vals) or "?"
        more = len(cells) - len(vals)
        return [f"nu: {shown}" + (f"  (+{more} kanalen)" if more > 0 else "")] + lines

    def wire_cells(self, link):
        c = self.compiled
        return c.wire(id(self.cv.graph), link) if c and c.wire else []

    def probe(self, hit, now):
        """Zolang de muis op een draad staat: vraag de waarde ervan op (DUMP van alleen die cellen)."""
        if hit is None or hit[0] != "link":
            self.probed = {}
            return
        if not self.link or self.pong is None or self.sync_state or self.dirty or now - self._probe_t < PROBE_S:
            return
        cells = sorted({c for c in self.wire_cells(hit[1])[:WIRE_TIP_CHANNELS] if c is not None})
        if not cells:
            return
        first = cells[0] if cells[-1] - cells[0] < 64 else cells[self._probe_n % len(cells)]     # ver uit elkaar: om de beurt
        last = cells[-1] if cells[-1] - cells[0] < 64 else first
        self._probe_t, self._probe_n = now, self._probe_n + 1
        try:
            self.link.send_frames([proto.msg_dump(proto.DUMP_CELLS, 4 * first, 4 * (last - first + 1))])
        except Exception as e:
            self.disconnect(f"versturen mislukt: {e}", lost=True)

    def on_probe(self, kind, data):
        if kind == proto.DUMP_CELLS:
            at, b = data
            for k, (v,) in enumerate(struct.iter_unpack("<f", b)):
                self.probed[at // 4 + k] = v

    def value_tip(self, p):
        """De regel met bereik en waarde van een bedieningsbox of onderdeel ([] als er niets bekend is)."""
        cv = self.cv
        if cv.stepped(p):
            v = cv.shown_value(p)
            return [f"stand {cv.widget_value(p):g} (van 0 .. {cv.widget_limits(p)[1]:g}); nu: " + ("?" if v is None else f"{v:.4g}")]
        shown = cv.is_level(p) or cv.kind_of(p).get("viewer")
        v = self.view_value(p) if shown else (None if cv.widget(p) == "trigger" else cv.widget_value(p))
        lims = cv.widget_limits(p)
        return ["; ".join(([f"bereik {lims[0]:.4g} .. {lims[1]:.4g}"] if lims else []) + ([f"nu: {v:.4g}"] if v is not None else []))] \
            if lims or v is not None else []

    def item_tip(self, p):
        """Uitleg bij een onderdeel: een cel van een matrix of de bediening van een subpatch."""
        cv = self.cv
        lines = [self.item_name(p)]
        if len(p) > 1 + cv.is_cell(p):
            lines[0] += f" (in {cv.text_of(p[0])})"
        lines += self.value_tip(p)
        if self.learn_mode(p) is not None:
            tag = cv.midi_label(p)
            lines.append((f"MIDI: {tag[3:]}; " if tag else "") + "L = MIDI-learn (alles in deze box), rechtsklik = alleen deze")
        return lines

    def update_tip(self):
        """Onthoudt waar de muis stil boven ligt; na TIP_DELAY seconden verschijnt de uitleg."""
        cv, now = self.cv, time.time()
        mx, my, hovered = getattr(self, "_mouse", (0, 0, False))
        hit, was = None, self._tip_hit
        if was[0] == (mx, my, hovered) and was[1] is self._scene and not self.sugg:       # muis en patch gelijk: hetzelfde ding eronder
            hit = was[2]
        elif hovered and cv.drag is None and cv.edit is None and not self.sugg:
            hit = cv.hit(mx, my)
            if hit and hit[0] == "box" and (p := cv.item_at(hit[1], mx, my)) is not None:   # ook wat niet te bedienen is (meter)
                hit = ("box", p, 0)
        self._tip_hit = ((mx, my, hovered), self._scene, hit)
        key = tuple(hit) if hit else None
        if key != self._tip_key:                                # ander ding onder de muis: de wachttijd begint opnieuw
            self._tip_key, self._tip_since = key, now
            self.probed = {}
        self.probe(hit, now)
        delay = WIRE_TIP_DELAY if hit and hit[0] == "link" else TIP_DELAY
        self._tip = self.tip_lines(hit) if hit and now - self._tip_since >= delay else None

    def build_help(self):
        with dpg.window(tag="help_win", label="Hulp", show=False, width=700, height=540, pos=[140, 70]):
            dpg.add_text("Bediening", color=OK_GREEN)
            for k, v in HELP_KEYS:
                dpg.add_text(f"{k}:  {v}", wrap=660)
            dpg.add_separator()
            dpg.add_text("Nodes (typ in een box de naam met argumenten)", color=OK_GREEN)
            self.help_filter = dpg.add_input_text(hint="zoek een node of woord...", width=300, callback=self.fill_help_list)
            with dpg.child_window(tag="help_list", border=True, height=-1):
                pass
        self.fill_help_list()

    def help_entries(self, query=""):
        q = (query or "").strip().lower()
        out = []
        for spec in SPEC["nodes"] + [IF, LOOKUP_NODE, BANK, SYSEX_TEXT]:   # ook de nodes die alleen in de editor bestaan
            if spec.get("internal"):
                continue
            head = " ".join([spec["name"]] + arg_names(spec))
            hay = " ".join([spec["name"], *spec["aliases"], spec["doc"]]).lower()
            if q and q not in hay:
                continue
            off = bool(self.pong and spec["id"] not in self.pong["supported"] and spec["kind"] in ("op", "mc", "delay"))
            out.append((head, spec["doc"] + ("  [niet op de MCU]" if off else ""), off))
        return out

    def fill_help_list(self, *_):
        dpg.delete_item("help_list", children_only=True)
        for head, doc, off in self.help_entries(dpg.get_value(self.help_filter)):
            dpg.add_text(head, parent="help_list", color=GRAY if off else WARN_AMBER)
            dpg.add_text("     " + doc, parent="help_list", wrap=640, color=GRAY if off else WHITE)

    def toggle_help(self):
        self.help_open = not self.help_open
        dpg.configure_item("help_win", show=self.help_open)
        if self.help_open:
            self.fill_help_list()
