"""Editor-deel: het canvas tekenen (boxes, draden, bedieningsboxen, de balk met in- en uitgangen)."""
import math
import time
import dearpygui.dearpygui as dpg

import ed_look
import subfiles
from graph import lamp_fid
from canvas_base import CELL_PAD, GRID_TITLE_PX
from canvas import num_digit, num_text, BOX_ROUND, CHAR_W, IO_OUT, IO_R, KNOB_HEAD, LINE_H, TAG_CHAR_W, TEXT_PAD, wire_shape
from ui_style import (FONT_PX, BAR_DARK, BAR_OFF, ERR_RED, IOBAR_H, KEYS_SHIFT, LOAD_WARN, OK_GREEN, PROF_WARN, SUGG_ROW_H, TOOL_GRAY,
    WARN_AMBER, WHITE, _any_down, format_midi, use_palette)
use_palette(globals())                          # de kleurnamen (BG, BOX_FILL, ...): zie ui_style.set_palette


# hoekpunten van de bliksemschicht van een trigger, in een vierkant van 1 bij 1
BOLT = ((0.60, 0.00), (0.28, 0.57), (0.48, 0.57), (0.40, 1.00), (0.72, 0.42), (0.52, 0.42))


def blend(a, b, t):
    """Kleur tussen a (t = 0) en b (t = 1)."""
    return tuple(round(p + (q - p) * t) for p, q in zip(a, b))


class EditorDraw:
    """Editor-deel: tekenen. Zie editor.py."""

    def view_value(self, uid):
        """De waarde die een getalbox of meter van de MCU terugkreeg (None als er nog niets bekend is)."""
        cell = self.compiled.views.get(self.cv.fid(uid)) if self.compiled else None
        return self.cellvals.get(cell) if cell is not None else None

    def view_text(self, uid, n=12):
        """Tekst van een getalbox in hoogstens n tekens: zijn stand, of met een draad de waarde van de cel waar hij naar kijkt ("-": nog
        niets bekend)."""
        v = self.view_value(uid) if self.cv.is_level(uid) else self.cv.widget_value(uid)
        return "-" if v is None else num_text(v, n)

    def block_rate(self, uid):
        """True als de box in de laatste compilatie block-rate is (het blokdeel: een keer per tick). Een expressiebox is een box:
        block-rate als alles erin block-rate is."""
        c = self.compiled
        if not c:
            return False
        f = self.cv.fid(uid)
        if self.cv.kind_of(uid)["kind"] == "if":               # zijn poort is altijd block-rate, de inhoud niet
            return False
        if f in c.ctrl:
            return True
        if self.cv.kind_of(uid)["kind"] != "expr":
            return False
        if getattr(self, "_expr_rate_of", None) is not c:      # een keer per compilatie: expressiebox -> zijn nodes
            from compiler import FLAT_BASE
            inner = {}
            for x in c.order:
                if x >= FLAT_BASE:
                    inner.setdefault(x // FLAT_BASE - 1, []).append(x)
            self._expr_rate_of, self._expr_inner = c, inner
        xs = self._expr_inner.get(f)
        return bool(xs) and all(x in c.ctrl for x in xs)

    def grip_under_mouse(self):
        """De box waarvan je de rand aanwijst of vasthoudt waarmee je hem breder of smaller maakt, of None."""
        d, hit = self.cv.drag, self._tip_hit[2]
        if d:
            return d["uid"] if d["kind"] == "resize" and "w" in d["mode"] else None
        return hit[1] if hit and hit[0] == "resize" and self.cv.has(hit[1]) and self.cv.grip_rect(hit[1]) else None

    def draw_state(self):
        """Een sleutel van alles wat op het canvas te zien is behalve de waarden (zie live_state), zonder iets uit te rekenen: is hij
        gelijk aan die van het vorige frame, dan hoeft het canvas niet opnieuw getekend te worden. (Elke halve seconde gebeurt dat toch, voor
        als er iets aan ontbreekt.)"""
        cv, now, c, hit = self.cv, time.time(), self.compiled, self._tip_hit[2]
        mouse = self._mouse if self._tip or cv.drag or hit and hit[0] != "link" and isinstance(hit[1], (int, tuple)) and cv.has(hit[1]) and cv.widget(hit[1]) == "num" else None
        flash = [u for u, t in self.err_until.items() if t > now]
        d = cv.drag                                             # de waarde die je versleept staat naast de box (draw_slider_value)
        held = cv.widget_value(d["uid"]) if d and d["kind"] in ("slider", "value") and cv.has(d.get("uid")) else None
        return (self._scene, int(now * 2), self.zoom, self._canvas_size, BG, mouse, self.grip_under_mouse(), self._tip,
                tuple(cv.sel), tuple(cv.sel_links), repr(cv.drag), repr(cv.edit), repr(cv.typing), cv.focus, repr(cv.guides),
                repr(cv.delay_wires.get(id(cv.graph))), id(c), held,
                now if self.learn else None, flash, int(now * 10) if self.prof_on else None,
                repr(self.sub_status), self.sugg, self.sugg_sel, self._sugg_rect,
                cv.drag is not None and _any_down(KEYS_SHIFT), self.link is None)

    def live_state(self, now):
        """Een sleutel van de waarden op het canvas: verandert alleen die, dan is draw_live genoeg. (Van elke cel ook die erna: een matrix
        leest daar zijn kolom.)"""
        c = self.compiled
        return self.cv.values(), [self.cellvals.get(x + i) for x in c.views.values() for i in (0, 1)] if c else None, \
            self.flashing(self.cv.graph, now)

    def flashing(self, g, now):
        """Knoppen die nu oplichten na een klik (ook die in een subpatch of matrix)."""
        out = []
        for u, n in g.nodes.items():
            if n.get("flash", 0) > now - 0.15:
                out.append(u)
            for k, cell in enumerate(n.get("cells") or ()):
                if cell.get("flash", 0) > now - 0.15:
                    out.append((u, k))
            if n.get("sub") is not None:
                out += self.flashing(n["sub"], now)
        return out

    # ---- tekenen -----------------------------------------------------------------------
    def draw_changes(self):
        """Elk frame: het canvas opnieuw tekenen als er iets te zien is dat veranderde."""
        self.draw(False)

    def draw(self, always=True):
        cv, now = self.cv, time.time()
        if tuple(cv.path) != self._last_path:                   # je bent een subpatch in of uit gegaan (ook via dubbelklik)
            self._last_path = tuple(cv.path)
            self.after_view_change()
        scene = cv.scene()
        if self._scene != scene:                                # (anders blijft het hetzelfde object: zie update_tip)
            self._scene = scene
        with cv.freeze(scene):
            self.update_canvas_size()
            self.update_tip()
            state, live = self.draw_state(), self.live_state(now)
            full = always or state != self._drawn
            if full or live != self._live_drawn:
                self._drawn = None                              # (gaat het tekenen mis, dan volgende keer opnieuw)
                if full:
                    self.draw_canvas(now)
                else:
                    self.draw_live()
                self._drawn, self._live_drawn = state, live
        self.draw_iobar(now)
        self.draw_msg()

    def ink(self, kind, *args, parent, **kw):
        """Tekent op het canvas (kind: "draw_line", ...), met de effecten van de kleurmodus erbij (gloed, schaduw: zie ed_look)."""
        for k, a, q in (ed_look.expand(LOOK, kind, args, kw) if LOOK else ((kind, args, kw),)):
            getattr(dpg, k)(*a, parent=parent, **q)

    def draw_tiles(self, what, w, h):
        """Bedekt het canvas met het raster van het scherm ("screen") of de muur erachter ("wall"), als de kleurmodus dat heeft."""
        if not LOOK or what == "wall" and not LOOK.get("wall"):
            return
        key = (self.mode, what, ed_look.pitch(LOOK, self.zoom) if LOOK.get("dots") and what == "screen" else 0)
        if key not in self._tiles:
            data = ed_look.wall_tile(WIRE[:3]) if what == "wall" else ed_look.screen_tile(LOOK, BG, key[2])
            if data is None:
                self._tiles[key] = None
            else:
                with dpg.texture_registry():
                    self._tiles[key] = dpg.add_static_texture(ed_look.TILE, ed_look.TILE, data)
        t, n = self._tiles[key], ed_look.TILE
        for y in range(0, int(h) + 1, n) if t is not None else ():
            for x in range(0, int(w) + 1, n):
                dpg.draw_image(t, (x, y), (x + n, y + n), parent="canvas")

    def put(self, kind, *args, **kw):
        """Tekent een stukje van een bedieningsbox (kind: "draw_line", ...): op het canvas, of in de lijst die parts() opneemt."""
        if self._parts is None:
            self.ink(kind, *args, parent="canvas", **kw)
        else:
            self._parts[-1].append((kind, args, kw))

    def parts(self, fn, *args):
        """Wat fn(*args) met put() zou tekenen: per onderdeel een lijst (draw_items begint er een per cel)."""
        self._parts = [[]]
        try:
            fn(*args)
            return self._parts
        finally:
            self._parts = None

    def add_live(self, fn, *args):
        """Tekent een box met waarden, elk onderdeel in een eigen laag: draw_live vervangt daarna alleen de lagen die anders worden."""
        layers = []
        for calls in self.parts(fn, *args):
            node = dpg.add_draw_node(parent="canvas")
            self.fill_layer(node, calls)
            layers.append([node, calls])
        self._live.append((fn, args, layers))

    def fill_layer(self, node, calls):
        for kind, args, kw in calls:
            self.ink(kind, *args, parent=node, **kw)

    def draw_live(self):
        """Alleen waarden veranderd: de lagen waarin iets anders komt te staan opnieuw vullen, de rest van het canvas blijft staan."""
        for fn, args, layers in self._live:
            for layer, calls in zip(layers, self.parts(fn, *args)):
                if calls != layer[1]:
                    dpg.delete_item(layer[0], children_only=True)
                    self.fill_layer(layer[0], calls)
                    layer[1] = calls

    def draw_canvas(self, now):
        cv, z = self.cv, self.zoom
        self._live = []
        dpg.delete_item("canvas", children_only=True)
        cw, ch = self._canvas_size
        dpg.draw_rectangle((0, 0), (cw, ch), color=BG, fill=BG, parent="canvas")
        self.draw_tiles("wall", cw, ch)

        def P(p):
            return (p[0] * z, p[1] * z)

        fs = FONT_PX * z

        delayed = cv.delay_wires.get(id(cv.graph), set())     # vertraagde draden in de graph die je ziet (ook in een subpatch)
        for link, route in cv.wire_shapes().items():          # draden om de boxes heen: ronde bochten, boogjes bij kruisingen
            sel = link in cv.sel_links
            blk = link in cv.graph.block_delays
            rate = self.block_rate(link[0])                   # block-rate bron: een dunnere draad in een eigen kleur
            col = SEL if sel else (BLOCK_WIRE if blk else (ORANGE if link in delayed else (RATE_WIRE if rate else WIRE)))
            pts = [P(q) for q in route]
            if blk or link in delayed:                        # feedback, dik: streepjes = een sample later, stippels = een blok later
                on, off = (2.5, 3.5) if blk else (7.0, 4.0)
                self._dashed_poly(pts, col, on=on, off=off, z=z, thick=max(1.5, (3.2 if sel else 2.5) * z))
            else:
                self.ink("draw_polyline", pts, color=col, thickness=max(1.0, (2.5 if sel else (1.0 if rate else 1.5)) * z), parent="canvas")

        pulse = 0.5 + 0.5 * math.sin(now * 2 * math.pi * 1.5)  # MIDI-learn: de box knippert
        grip = self.grip_under_mouse()
        wired = {("out", l[0], cv.graph.outlet_of(l)) for l in cv.graph.links} | {("in", l[1], l[2]) for l in cv.graph.links}
        for uid in sorted(cv.graph.nodes):
            x, y, w, h = cv.rect(uid)
            bad = max(self.err_until.get(uid, 0), self.err_until.get(cv.fid(uid), 0) if cv.path else 0) > now
            selected = uid in cv.sel
            io = cv.io_kind(uid)                              # audio/MIDI/geleerd: eigen kleur, ook als hij geselecteerd is
            learning = self.learning_here(uid)
            out_of_sync = self.sub_status.get(cv.sub_label(uid)) in subfiles.OUT_OF_SYNC
            rate = self.block_rate(uid)                       # block-rate: eigen kleur (in-/uitgangen houden hun eigen kleur)
            line = RED if bad else (SEL if selected else (SYNC if out_of_sync else IO_LINE.get(io, RATE_LINE if rate else BOX_LINE)))
            col = RED if bad else (SEL if selected else TEXT)
            fill = IO_FILL.get(io, BOX_SEL_FILL if selected else (RATE_FILL if rate else BOX_FILL))
            if learning:
                fill = blend(LEARN_A, LEARN_B, pulse)
                line = IO_LINE["learned"]
            inverted = INVERT and io == "io" and not learning  # donkere tekst op een verlicht vlak
            if inverted and not bad:
                col = BG
            elif inverted:
                fill = BOX_FILL
            comment = cv.kind_of(uid)["kind"] == "comment"
            iocol = SEL if selected else WIRE                  # in- en uitgangen: cirkels die los van de rand zweven
            flip = cv.flipped(uid)
            for side, ks in (("in", cv.pins(uid)), ("out", range(cv.n_outlets(uid)))):
                for k_ in ks:                                  # niet aangesloten: lichter
                    c_ = iocol if (side, uid, k_) in wired else blend(iocol, BG, 0.6)
                    px_, py_ = cv.pin_pos(uid, side, k_)
                    off = -IO_OUT if side == "in" else IO_OUT
                    self.ink("draw_circle", P((px_ + off, py_) if flip else (px_, py_ + off)), IO_R * z, color=c_, fill=c_, parent="canvas")
            if comment:                                        # commentaar: alleen tekst; een rand als hij geselecteerd is
                col = col if (selected or bad) else GRAY
                if selected or bad:
                    self.ink("draw_rectangle", P((x, y)), P((x + w, y + h)), color=line, thickness=max(1.0, z), rounding=BOX_ROUND * z,
                                       parent="canvas")
            else:
                # sample-rate: een dikke rand, block-rate (en alles wat vast is) een gewone; een in- of uitgang heeft altijd dezelfde
                thick = (1 if rate or io or cv.kind_of(uid)["kind"] == "const" else 2) + (1 if selected or bad or learning else 0)
                self.ink("draw_rectangle", P((x, y)), P((x + w, y + h)), color=line, fill=fill, rounding=BOX_ROUND * z,
                         thickness=max(1.0, thick * z), parent="canvas")
                if inverted and selected:                      # de rand valt weg tegen het lichte vlak: een ring eromheen
                    self.ink("draw_rectangle", P((x - 3, y - 3)), P((x + w + 3, y + h + 3)), color=SEL, rounding=(BOX_ROUND + 2) * z,
                             thickness=max(1.0, 2 * z), parent="canvas")
                if uid == grip:                                # de rand waaraan je hem breder of smaller maakt licht op onder de muis
                    a_, b_ = ((x + BOX_ROUND, y + h), (x + w - BOX_ROUND, y + h)) if flip else ((x + w, y + BOX_ROUND), (x + w, y + h - BOX_ROUND))
                    self.ink("draw_line", P(a_), P(b_), color=SEL, thickness=max(2.0, 2.5 * z), parent="canvas")
            load = self.box_load(uid) if self.prof_on and not learning else None
            if load is not None:                               # profiler: deel van een blok dat deze box kost, boven de box
                self.ink("draw_text", P((x, y - 14)), f"{load:.1f}%" if load < 9.95 else f"{load:.0f}%",
                              color=RED if load >= PROF_WARN else GRAY, size=11 * z, parent="canvas")
            if learning:
                self.ink("draw_text", P((x, y - 15)), "MIDI-learn: " + self.learn_wait_text(uid), color=IO_LINE["learned"],
                              size=11 * z, parent="canvas")
            editing = bool(cv.edit and cv.edit.uid == uid)
            widget = cv.widget(uid)
            if widget:
                self.add_live(self.draw_widget, uid, col, z, editing, (x, y, w, h))
            elif cv.is_grid(uid):
                if cv.title_h(cv.node(uid)) and not editing:  # de naam (voor read en write) boven de cellen
                    self.ink("draw_text", P((x + CELL_PAD, y + 3)), cv.grid_title(uid), color=col, size=GRID_TITLE_PX * z, parent="canvas")
                self.add_live(self.draw_items, uid, z, pulse)
            elif not editing:                                 # tijdens het bewerken staat het tekstveld erover
                txt = cv.shown_text(uid)
                if out_of_sync:                               # niet synchroon met het bestand in subpatchers
                    k_ = len(txt.split()[0]) if txt.split() else 0
                    txt = txt[:k_] + " *" + txt[k_:]
                lines = txt.split("\n")
                items = cv.items(uid)                         # bediening in een subpatch: onder de naam
                top = y + ((cv.title_height(uid) if items else h) - 13 - (len(lines) - 1) * LINE_H) / 2
                for k_, line_ in enumerate(lines):
                    self.ink("draw_text", P((x + TEXT_PAD, top + k_ * LINE_H)), line_, color=col, size=fs, parent="canvas")
                if items:
                    self.add_live(self.draw_items, uid, z, pulse)
            forced = cv.graph.nodes[uid].get("rate")
            if forced in ("block", "sample") and not comment:   # met de hand geforceerd: een letter rechtsboven in de box
                self.ink("draw_text", P((x + w - 9, y + 1)), forced[0], color=RATE_LINE if forced == "block" else GRAY,
                              size=10 * z, parent="canvas")
            if selected and not cv.wraps(uid) and cv.resizable_h(uid):                # greepje rechtsonder: deze box is ook in hoogte te schalen
                self.ink("draw_line", P((x + w - 7, y + h - 1)), P((x + w - 1, y + h - 7)), color=SEL, parent="canvas")
                self.ink("draw_line", P((x + w - 4, y + h - 1)), P((x + w - 1, y + h - 4)), color=SEL, parent="canvas")

        hs = 3.5 * max(z, 0.6)                                     # handvatten op de geselecteerde draden (pak er een om te herverbinden)
        for p_, _, _ in cv.wire_handles():
            c_ = P(p_)
            self.ink("draw_rectangle", (c_[0] - hs, c_[1] - hs), (c_[0] + hs, c_[1] + hs), color=SEL, fill=WIDGET_FILL, thickness=1.5, parent="canvas")
        for orient, v, a, b in cv.guides:                          # uitlijnlijnen tijdens het slepen
            if orient == "v":
                self.ink("draw_line", P((v, a - 10)), P((v, b + 10)), color=GUIDE, thickness=1, parent="canvas")
            else:
                self.ink("draw_line", P((a - 10, v)), P((b + 10, v)), color=GUIDE, thickness=1, parent="canvas")
        d = cv.drag
        if d and d["kind"] == "move" and (_any_down(KEYS_SHIFT) or d.get("shift_seen")):   # welke draden de box (groep) zou krijgen
            for link in cv.insert_preview(set(d["orig"])).values():
                pts = [P(q) for q in wire_shape(cv.link_points(link))]
                self.ink("draw_polyline", pts, color=GREEN, thickness=3 * z, parent="canvas")
        if self.sugg and self._sugg_rect:
            sx, sy, sw, sh = self._sugg_rect
            self.ink("draw_rectangle", P((sx, sy)), P((sx + sw, sy + sh)), color=BOX_LINE, fill=WIDGET_FILL, parent="canvas")
            rh = SUGG_ROW_H
            for i, (name, args, doc) in enumerate(self.sugg):
                ry = sy + i * rh / z
                if i == self.sugg_sel:
                    self.ink("draw_rectangle", P((sx, ry)), P((sx + sw, ry + rh / z)), color=SEL, fill=BOX_SEL_FILL, parent="canvas")
                self.ink("draw_text", P((sx + 6 / z, ry + 2 / z)), f"{name}  {args}", color=TEXT, size=fs, parent="canvas")
                self.ink("draw_text", P((sx + 150 / z, ry + 2 / z)), doc[:24], color=GRAY, size=fs, parent="canvas")
        if d and d["kind"] == "link":
            ends = d.get("ends") or [("in", d["dst"], d["slot"]) if "dst" in d else ("out", d["src"], d.get("outlet", 0))]
            for side, u_, k_ in ends:                              # bij herverbinden: een lijn per losse draad
                a_ = cv.inlet_anchor(u_, k_) if side == "in" else cv.outlet_anchor(u_, k_)
                self.ink("draw_line", P(a_), P(d["cur"]), color=SEL, thickness=1.5 * z, parent="canvas")
        elif d and d["kind"] == "rubber":
            self.ink("draw_rectangle", P(d["start"]), P(d["cur"]), color=SEL, fill=RUBBER, thickness=1, parent="canvas")
        if d and cv.has(d.get("uid")) and (d["kind"] == "slider" or d["kind"] == "value" and cv.is_cell(d["uid"])):
            self.draw_slider_value(d["uid"], z)
        if self._tip:
            cw, ch = self._canvas_size
            mx, my, _ = self._mouse
            tw = max(len(s) for s in self._tip) * CHAR_W * z + 12
            th = len(self._tip) * 16 * z + 8
            tx = min(mx * z + 14, max(0, cw - tw - 4))
            ty = my * z + 20
            self.ink("draw_rectangle", (tx, ty), (tx + tw, ty + th), color=BOX_LINE, fill=TIP_FILL, parent="canvas")
            for k, line in enumerate(self._tip):
                self.ink("draw_text", (tx + 6, ty + 4 + k * 16 * z), line, color=RED if line.startswith("!") else (TEXT if k else SEL), size=fs, parent="canvas")
        self.draw_tiles("screen", *self._canvas_size)            # het raster van het scherm, over alles heen

    def draw_msg(self):
        cv = self.cv
        if cv.msg != self._last_cv_msg:                      # meldingen van het canvas ook in het meldingenvenster
            self._last_cv_msg = cv.msg
            if cv.msg:
                self.add_log(cv.msg, "warn")
        shown = (cv.msg, WARN_AMBER) if cv.msg else (self.note, ERR_RED if self.note_err else TOOL_GRAY)
        if shown != self._shown_msg:
            self._shown_msg = shown
            dpg.set_value(self.msg_item, shown[0])
            dpg.configure_item(self.msg_item, color=shown[1])

    def info_text(self):
        """Globale info van de MCU: samplerate, blokgrootte en cpu-belasting."""
        if self.pong is None:
            return ""
        parts = [f"{self.pong['sample_rate'] / 1000:g} kHz", f"blok {self.blocksize}" if self.blocksize else "blok ?"]
        parts.append(f"cpu {self.cpu}%" if self.cpu is not None else "cpu ?")
        return "   ".join(parts)

    def draw_iobar(self, now):
        """Bovenin de werkbalk: peilmeters van alle audio-ingangen en -uitgangen en MIDI-lampjes, de globale info
        (samplerate, blok, cpu) en het laatst ontvangen MIDI-bericht. Ook de tekst bij een lopende MIDI-learn."""
        dpg.delete_item("iobar", children_only=True)
        self.update_learn_text(now)
        if self.pong is None:
            dpg.draw_text((2, 4), "niet verbonden", color=TOOL_GRAY, size=13, parent="iobar")
            return
        x = 0
        BW, GAP, Y0, H = 4, 1, 2, IOBAR_H - 4
        act = self.act
        fade = 0.5 ** ((now - act["t"]) / 0.25) if act else 0.0
        for label, key in (("in", "in"), ("uit", "out")):
            dpg.draw_text((x, 5), label, color=TOOL_GRAY, size=11, parent="iobar")
            x += 18
            for i in range(10):
                lv = min(1.0, (act[key][i] if act else 0.0) * fade)
                dpg.draw_rectangle((x, Y0), (x + BW, Y0 + H), color=BAR_DARK, fill=BAR_DARK, parent="iobar")
                if lv > 0.01:
                    col = RED if lv >= 0.98 else (WARN_AMBER if lv > 0.7 else GREEN)
                    dpg.draw_rectangle((x, Y0 + H * (1 - lv)), (x + BW, Y0 + H), color=col, fill=col, parent="iobar")
                x += BW + GAP
            x += 8
        for k, lab, yy in (("in", "MIDI in", 6), ("out", "MIDI uit", 16)):   # twee lampjes onder elkaar
            on = now - self.midi_t[k] < 0.12
            dpg.draw_circle((x + 4, yy), 3, color=BAR_OFF, fill=GREEN if on else BAR_OFF, parent="iobar")
            dpg.draw_text((x + 10, yy - 6), lab, color=TOOL_GRAY, size=10, parent="iobar")
        x += 56
        hot = (self.cpu or 0) >= LOAD_WARN
        info = self.info_text()
        dpg.draw_text((x, 4), info, color=ERR_RED if hot else WHITE, size=13, parent="iobar")
        x += 7 * len(info) + 14
        for yy, lab, last, none in ((0, "MIDI in: ", self.last_midi, "nog niets ontvangen"),
                                    (11, "MIDI uit: ", self.last_midi_out, "nog niets verzonden")):
            if last:
                (st, d1, d2), t = last
                fresh = now - t < 1.5
                dpg.draw_text((x, yy), lab + format_midi(st, d1, d2), color=OK_GREEN if fresh else TOOL_GRAY, size=11, parent="iobar")
            else:
                dpg.draw_text((x, yy), lab + none, color=TOOL_GRAY, size=11, parent="iobar")

    def draw_widget(self, p, col, z, editing=False, rect=None):
        """De bediening van een bedieningsbox of een onderdeel, met de strook van MIDI-learn (kanaal en nummer) als hij geleerd is."""
        cv = self.cv
        inner, strip = cv.tag_rect(p, rect)
        getattr(self, "draw_" + cv.widget(p))(p, inner, col, z, editing)
        if strip:                                              # strook onder een lijn, tekst zoals de naam van een box
            x, y, w, h = strip
            if cv.widget(p) != "num":
                self.put("draw_line", (x * z, y * z), ((x + w) * z, y * z), color=IO_LINE["learned"])
            tag = cv.learn_tag(p)
            self.put("draw_text", ((x + (w - len(tag) * TAG_CHAR_W) / 2) * z, (y + (h - 13) / 2) * z), tag, color=col, size=FONT_PX * z)

    def draw_items(self, uid, z, pulse):
        """De onderdelen van een box: de cellen van een matrix of de bediening van een subpatch, elk met een rand."""
        cv, chosen = self.cv, {}
        for p, (x, y, w, h) in cv.items(uid):
            if self._parts is not None:
                self._parts.append([])
            focus = p == cv.focus and uid in cv.sel
            if cv.is_cell(p):                                  # de cel die rij en kolom kiezen krijgt een rand
                up, k = cv.grid_of(p)
                if up not in chosen:
                    cell = self.compiled.views.get(cv.fid(up)) if self.compiled else None
                    at = [self.cellvals.get(cell + i) for i in (0, 1)] if cell is not None else [None]
                    chosen[up] = None if None in at else cv.chosen(up, *at)
                focus = focus or chosen[up] == k
            learned, learning = cv.is_learned(p), self.learning_here(p)
            fill = blend(LEARN_A, LEARN_B, pulse) if learning else (IO_FILL["learned"] if learned else BOX_FILL)
            line = IO_LINE["learned"] if learned or learning else (SEL if focus else BOX_LINE)
            self.put("draw_rectangle", (x * z, y * z), ((x + w) * z, (y + h) * z), color=line, fill=fill, rounding=BOX_ROUND * z,
                               thickness=max(1.0, (2 if focus else 1) * z))
            if cv.widget(p):
                self.draw_widget(p, TEXT, z, rect=(x, y, w, h))
                if INVERT and learned and not cv.tag_rect(p, (x, y, w, h))[1]:      # gekoppeld, en geen plek voor een label: een stipje
                    self.put("draw_circle", ((x + w - 4) * z, (y + 4) * z), 1.5 * z, color=TEXT, fill=TEXT)
            elif cv.is_grid(p) and cv.title_h(cv.node(p)):     # een matrix in een subpatch: ook daar zijn naam
                self.put("draw_text", ((x + CELL_PAD) * z, (y + 3) * z), cv.grid_title(p), color=TEXT, size=GRID_TITLE_PX * z)

    def draw_slider(self, uid, rect, col, z, editing):
        """Schuif: een balk die de box vult tot de stand, van onder naar boven (of van links naar rechts als de box breder is dan
        hoog). Met een draad op zijn ingang een statusbalk: hij toont die waarde. Tijdens het slepen staat de waarde ernaast."""
        cv = self.cv
        x, y, w, h = rect
        if cv.stepped(uid):
            return self.draw_steps(uid, rect, z)
        lo, hi = cv.slider_limits(uid)
        v = self.view_value(uid) if cv.is_level(uid) else cv.slider_value(uid)
        t = 0.0 if v is None or hi == lo else max(0.0, min(1.0, (v - lo) / (hi - lo)))
        if t > 0:
            c = blend(SEL, BOX_FILL, 0.25)
            x, y, w, h = x + 1, y + 1, w - 2, h - 2                 # binnen de rand
            a, b = ((x, y), (x + w * t, y + h)) if w > h else ((x, y + h * (1 - t)), (x + w, y + h))
            self.put("draw_rectangle", (a[0] * z, a[1] * z), (b[0] * z, b[1] * z), color=c, fill=c)

    def draw_steps(self, uid, rect, z):
        """Toggle met drie of meer standen: een vak per stand (de eerste onderaan, of links als de box breder is dan hoog); dat van de
        gekozen stand is gekleurd."""
        x, y, w, h = rect
        x, y, w, h = x + 1, y + 1, w - 2, h - 2                     # binnen de rand
        n, k = int(self.cv.widget_limits(uid)[1]) + 1, self.cv.widget_value(uid)
        s = (w if w > h else h) / n
        c = blend(SEL, BOX_FILL, 0.25)
        a, b = ((x + s * k, y), (x + s * (k + 1), y + h)) if w > h else ((x, y + h - s * (k + 1)), (x + w, y + h - s * k))
        self.put("draw_rectangle", (a[0] * z, a[1] * z), (b[0] * z, b[1] * z), color=c, fill=c)
        for i in range(1, n) if s >= 4 else ():                     # (bij heel smalle vakken geen lijnen ertussen)
            a, b = ((x + s * i, y), (x + s * i, y + h)) if w > h else ((x, y + s * i), (x + w, y + s * i))
            self.put("draw_line", (a[0] * z, a[1] * z), (b[0] * z, b[1] * z), color=BOX_LINE)

    def draw_slider_value(self, uid, z):
        """De waarde van een slider (of cel van een matrix) die je versleept, rechts ernaast (over de andere boxen heen)."""
        x, y, w, _ = self.cv.rect(uid)
        v = self.cv.shown_value(uid)
        txt = "?" if v is None else f"{v:.4g}"
        p = ((x + w + 6) * z, y * z)
        dpg.draw_rectangle(p, (p[0] + (len(txt) * CHAR_W + 8) * z, p[1] + 18 * z), color=BOX_LINE, fill=TIP_FILL, parent="canvas")
        dpg.draw_text((p[0] + 4 * z, p[1] + 2 * z), txt, color=TEXT, size=FONT_PX * z, parent="canvas")

    def draw_knob(self, uid, rect, col, z, editing):
        """Draaiknop: kop met de waarde, daaronder een boog van 270 graden met een wijzer; de limieten staan onderaan."""
        cv = self.cv
        x, y, w, h = rect
        lo, hi = cv.slider_limits(uid)
        v = self.view_value(uid) if cv.is_level(uid) else cv.widget_value(uid)    # met een draad: de waarde die binnenkomt
        t = 0.0 if v is None or hi == lo else max(0.0, min(1.0, (v - lo) / (hi - lo)))
        if cv.is_cell(uid):                                 # in een matrix: alleen de knop
            return self.dial((x + w / 2, y + h / 2 + 1), min(w, h) / 2 - 4, t, col, z, 18)
        if not editing:
            self.put("draw_text", ((x + TEXT_PAD) * z, (y + 1) * z), "-" if v is None else f"{v:.4g}", color=col, size=FONT_PX * z)
        self.put("draw_line", (x * z, (y + KNOB_HEAD) * z), ((x + w) * z, (y + KNOB_HEAD) * z), color=BOX_LINE)
        cx, cy = x + w / 2, y + KNOB_HEAD + (h - KNOB_HEAD) / 2 - 3
        r = max(6.0, min(w, h - KNOB_HEAD) / 2 - 8)
        self.dial((cx, cy), r, t, col, z)
        self.put("draw_text", ((x + 3) * z, (y + h - 13) * z), f"{lo:.3g}", color=GRAY, size=11 * z)
        hs = f"{hi:.3g}"
        self.put("draw_text", ((x + w - 3 - CHAR_W * 11 / 13 * len(hs)) * z, (y + h - 13) * z), hs, color=GRAY, size=11 * z)

    def dial(self, c, r, t, col, z, steps=36):
        """Een draaiknop met midden c en straal r: een boog van 270 graden, gekleurd tot stand t (0..1), met een wijzer."""
        def at(f, rr=r):                                    # f = 0 (min, linksonder) .. 1 (max, rechtsonder)
            a = math.radians(225 - 270 * f)
            return ((c[0] + rr * math.cos(a)) * z, (c[1] - rr * math.sin(a)) * z)
        self.put("draw_polyline", [at(k / steps) for k in range(steps + 1)], color=GRAY, thickness=max(1.0, 2 * z))
        if t > 0:
            n_ = max(1, int(steps * t))
            self.put("draw_polyline", [at(t * k / n_) for k in range(n_ + 1)], color=SEL, thickness=max(1.5, 3 * z))
        self.put("draw_line", (c[0] * z, c[1] * z), at(t, r - 2), color=col if col != TEXT else WIRE, thickness=max(1.0, 2 * z))

    def draw_toggle(self, uid, rect, col, z, editing):
        """Schakelaar: een vierkante drukknop (een vlak in de box), gekleurd als hij aan staat."""
        x, y, w, h = rect
        s = min(w, h)
        m = max(2.0, s / 6)
        x, y = x + (w - s) / 2 + m, y + (h - s) / 2 + m
        on = self.cv.widget_value(uid)
        line = blend(WIRE, BOX_FILL, 0.4)
        self.put("draw_rectangle", (x * z, y * z), ((x + s - 2 * m) * z, (y + s - 2 * m) * z), color=SEL if on else line,
                           fill=SEL if on else blend(WIRE, BOX_FILL, 0.8), rounding=1.5 * z, thickness=max(1.0, z))

    def draw_trigger(self, uid, rect, col, z, editing):
        """Knop: een bliksemschicht die na een klik of een flank op zijn ingang even oplicht."""
        x, y, w, h = rect
        s = min(w, h) * 0.7
        ox, oy = x + (w - s) / 2, y + (h - s) / 2
        A, B, C, D, E, F = [((ox + px * s) * z, (oy + py * s) * z) for px, py in BOLT]
        lamp = self.compiled.views.get(lamp_fid(self.cv.fid(uid))) if self.compiled else None
        lit = time.time() - self.cv.node(uid).get("flash", 0) < 0.15 or self.cellvals.get(lamp, 0) > 0.5    # (de meter zakt na 1 terug)
        c = SEL if lit else (col if col != TEXT else WIRE)
        for tri in ((A, B, C), (A, C, F), (C, D, E), (C, E, F)):
            self.put("draw_triangle", *tri, color=(0, 0, 0, 0), fill=c)   # zonder lijn: die steekt uit bij de punten

    def draw_momentary(self, uid, rect, col, z, editing):
        """Drukknop: een ronde knop, gekleurd zolang hij ingedrukt is."""
        x, y, w, h = rect
        s = min(w, h)
        on = self.cv.widget_value(uid)
        self.put("draw_circle", ((x + w / 2) * z, (y + h / 2) * z), (s / 2 - max(2.0, s / 6)) * z, color=SEL if on else blend(WIRE, BOX_FILL, 0.4),
                 fill=SEL if on else blend(WIRE, BOX_FILL, 0.8), thickness=max(1.0, z))

    def draw_num(self, uid, rect, col, z, editing):
        """Getalbox: het getal dat je instelt, of met een draad de waarde die binnenkomt (iets lichter: niet in te vullen)."""
        x, y, w, h = rect
        if editing:
            return
        cv, t = self.cv, self.cv.typing
        tx, n = cv.num_field(uid, rect if not cv.learn_tag(uid) else None)
        level = cv.is_level(uid)
        if t is not None and t["uid"] == uid:                # aan het typen: de tekst met een streepje als cursor, in de kleur van een selectie
            txt, c = (t["text"] + "_")[-n:], SEL
        else:
            txt, c = self.view_text(uid, n), blend(col, BOX_FILL, 0.35) if level else col
            unit = None if level else self.num_unit_shown(uid, tx, rect)
            i = num_digit(cv.widget_value(uid), unit, n) if unit else -1
            if i >= 0:                                       # een streep onder het cijfer dat verandert als je hier sleept
                self.put("draw_line", ((tx + i * CHAR_W) * z, (y + h - 3) * z), ((tx + (i + 1) * CHAR_W - 1) * z, (y + h - 3) * z), color=SEL,
                              thickness=max(1.0, z))
        self.put("draw_text", (tx * z, (y + (h - 13) / 2) * z), txt, color=c, size=FONT_PX * z)

    def num_unit_shown(self, uid, tx, rect):
        """De stap van het cijfer dat je van getalbox uid vasthoudt, of zou vastpakken waar de muis nu is; None = geen."""
        d, (mx, my, _) = self.cv.drag, self._mouse
        if d:
            return d.get("unit") if d["kind"] == "value" and d["uid"] == uid else None
        x, y, w, h = rect
        return self.cv.num_unit_at(uid, mx) if tx - 4 <= mx <= x + w - 3 and y + 2 < my <= y + h else None

    def draw_meter(self, uid, rect, col, z, editing):
        """VU-meter: een balk van onder naar boven, -60 dB (leeg) tot 0 dB (vol); rood vanaf 0 dB (clippen)."""
        x, y, w, h = rect
        v = self.view_value(uid)
        if v is None or v <= 1e-6:
            return
        t = max(0.0, min(1.0, (20 * math.log10(v) + 60) / 60))
        if t > 0:
            self.put("draw_rectangle", ((x + 2) * z, (y + h - 2 - (h - 4) * t) * z), ((x + w - 2) * z, (y + h - 2) * z),
                               color=RED if v >= 1.0 else GREEN, fill=RED if v >= 1.0 else GREEN)
