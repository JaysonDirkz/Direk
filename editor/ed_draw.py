"""Editor-deel: het canvas tekenen (boxes, draden, bedieningsboxen, de balk met in- en uitgangen)."""
import math
import time
import dearpygui.dearpygui as dpg

import subfiles
from canvas import BOX_ROUND, CHAR_W, IO_GAP_Y, IO_R, IO_W, KNOB_HEAD, LINE_H, NUMBOX_TRI, RESIZE_ZONE, SIDE_W, SLIDER_HEAD, TAG_CHAR_W, TEXT_PAD, wire_shape
from ui_style import (BAR_DARK, BAR_OFF, ERR_RED, IOBAR_H, KEYS_SHIFT, LOAD_WARN, OK_GREEN, PROF_WARN, SUGG_ROW_H, TOOL_GRAY,
    WARN_AMBER, WHITE, _any_down, format_midi, use_palette)
use_palette(globals())                          # de kleurnamen (BG, BOX_FILL, ...): zie ui_style.set_palette


def blend(a, b, t):
    """Kleur tussen a (t = 0) en b (t = 1)."""
    return tuple(round(p + (q - p) * t) for p, q in zip(a, b))


class EditorDraw:
    """Editor-deel: tekenen. Zie editor.py."""

    def view_value(self, uid):
        """De waarde die een getalbox of meter van de MCU terugkreeg (None als er nog niets bekend is)."""
        cell = self.compiled.views.get(self.cv.fid(uid)) if self.compiled else None
        return self.cellvals.get(cell) if cell is not None else None

    def view_text(self, uid):
        """Tekst van een getalbox: de waarde van de cel waar hij naar kijkt (leeg als er nog niets bekend is)."""
        v = self.view_value(uid)
        return "-" if v is None else f"{v:.3f}"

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
        """De box waarvan je de greep (de rechterkant) aanwijst of vasthoudt, of None."""
        d, (mx, my, _) = self.cv.drag, self._mouse
        if d:
            return d["uid"] if d["kind"] == "resize" and "w" in d["mode"] else None
        for uid in sorted(self.cv.graph.nodes, reverse=True):
            x, y, w, h = self.cv.rect(uid)
            if x + w - RESIZE_ZONE <= mx <= x + w and y <= my <= y + h:
                return uid
        return None

    # ---- tekenen -----------------------------------------------------------------------
    def draw(self):
        cv, now, z = self.cv, time.time(), self.zoom
        if tuple(cv.path) != self._last_path:                   # je bent een subpatch in of uit gegaan (ook via dubbelklik)
            self._last_path = tuple(cv.path)
            self.after_view_change()
        self.update_canvas_size()
        self.update_tip()
        dpg.delete_item("canvas", children_only=True)
        cw, ch = self._canvas_size
        dpg.draw_rectangle((0, 0), (cw, ch), color=BG, fill=BG, parent="canvas")

        def P(p):
            return (p[0] * z, p[1] * z)

        fs = 13 * z

        delayed = cv.delay_wires.get(id(cv.graph), set())     # vertraagde draden in de graph die je ziet (ook in een subpatch)
        for link, route in cv.wire_shapes().items():          # draden om de boxes heen: ronde bochten, boogjes bij kruisingen
            sel = link in cv.sel_links
            blk = link in cv.graph.block_delays
            rate = self.block_rate(link[0])                   # block-rate bron: een dunnere draad in een eigen kleur
            col = SEL if sel else (BLOCK_WIRE if blk else (ORANGE if link in delayed else (RATE_WIRE if rate else WIRE)))
            pts = [P(q) for q in route]
            if blk:                                           # blokvertraging: lange streepjes, dikker
                self._dashed_poly(pts, col, on=10.0, off=4.0, z=z, thick=(3.0 if sel else 2.5) * z)
            elif link in delayed:
                self._dashed_poly(pts, col, z=z, thick=1.5 * z)
            else:
                dpg.draw_polyline(pts, color=col, thickness=(2.5 if sel else (1.0 if rate else 1.5)) * z, parent="canvas")

        pulse = 0.5 + 0.5 * math.sin(now * 2 * math.pi * 1.5)  # MIDI-learn: de box knippert
        grip = self.grip_under_mouse()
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
            comment = cv.kind_of(uid)["kind"] == "comment"
            if comment:                                        # commentaar: alleen tekst; een rand als hij geselecteerd is
                col = col if (selected or bad) else GRAY
                if selected or bad:
                    dpg.draw_rectangle(P((x, y)), P((x + w, y + h)), color=line, thickness=max(1.0, z), rounding=BOX_ROUND * z,
                                       parent="canvas")
            else:
                dpg.draw_rectangle(P((x, y)), P((x + w, y + h)), color=line, fill=fill, rounding=BOX_ROUND * z,
                                   thickness=max(1.0, (2 if selected or bad or learning or io == "learned" else 1) * z), parent="canvas")
                # dikke zijkanten; de rechter is lichter: de greep om de box te schalen (hij licht op onder de muis)
                hot = uid == grip
                dpg.draw_rectangle(P((x, y)), P((x + SIDE_W, y + h)), color=line, fill=line, thickness=max(1.0, z), parent="canvas")
                right = SEL if hot else blend(line, fill, 0.5)
                dpg.draw_rectangle(P((x + w - SIDE_W, y)), P((x + w, y + h)), color=right, fill=right, thickness=max(1.0, z),
                                   parent="canvas")
            load = self.box_load(uid) if self.prof_on and not learning else None
            if load is not None:                               # profiler: deel van een blok dat deze box kost, boven de box
                dpg.draw_text(P((x, y - 14)), f"{load:.1f}%" if load < 9.95 else f"{load:.0f}%",
                              color=RED if load >= PROF_WARN else GRAY, size=11 * z, parent="canvas")
            if learning:
                dpg.draw_text(P((x, y - 15)), "MIDI-learn: " + self.learn_wait_text(uid), color=IO_LINE["learned"],
                              size=11 * z, parent="canvas")
            editing = bool(cv.edit and cv.edit.uid == uid)
            widget = cv.widget(uid)
            if widget in ("slider", "knob", "toggle", "trigger", "numbox", "meter"):
                inner, strip = cv.tag_rect(uid)                # geleerd: kanaal en nummer in de box zelf
                getattr(self, "draw_" + widget)(uid, inner, col, z, editing)
                if strip:                                      # strook onder een lijn, tekst zoals de naam van een box
                    sx_, sy_, sw_, sh_ = strip
                    if widget != "numbox":
                        dpg.draw_line(P((sx_, sy_)), P((sx_ + sw_, sy_)), color=IO_LINE["learned"], parent="canvas")
                    tag = cv.learn_tag(uid)
                    tx_ = sx_ + (sw_ - len(tag) * TAG_CHAR_W) / 2
                    dpg.draw_text(P((tx_, sy_ + (sh_ - 13) / 2)), tag, color=col, size=fs, parent="canvas")
            elif not editing:                                 # tijdens het bewerken staat het tekstveld erover
                txt = cv.shown_text(uid)
                if out_of_sync:                               # niet synchroon met het bestand in subpatchers
                    k_ = len(txt.split()[0]) if txt.split() else 0
                    txt = txt[:k_] + " *" + txt[k_:]
                if cv.kind_of(uid).get("viewer"):
                    txt = self.view_text(uid)
                lines = txt.split("\n")
                top = y + (h - 13 - (len(lines) - 1) * LINE_H) / 2
                for k_, line_ in enumerate(lines):
                    dpg.draw_text(P((x + TEXT_PAD, top + k_ * LINE_H)), line_, color=col, size=fs, parent="canvas")
            forced = cv.graph.nodes[uid].get("rate")
            if forced in ("block", "sample") and not comment:   # met de hand geforceerd: een letter rechtsboven in de box
                dpg.draw_text(P((x + w - SIDE_W - 7, y + 1)), forced[0], color=RATE_LINE if forced == "block" else GRAY,
                              size=10 * z, parent="canvas")
            if selected and cv.resizable_h(uid):                # greepje rechtsonder: deze box is ook in hoogte te schalen
                dpg.draw_line(P((x + w - 7, y + h - 1)), P((x + w - 1, y + h - 7)), color=SEL, parent="canvas")
                dpg.draw_line(P((x + w - 4, y + h - 1)), P((x + w - 1, y + h - 4)), color=SEL, parent="canvas")
            iocol = SEL if selected else WIRE
            for s_ in cv.pins(uid):                            # in- en uitgangen: vierkantjes tegen de boven- en onderrand
                ix = cv.inlet_x(uid, s_) + IO_W / 2
                dpg.draw_rectangle(P((ix - IO_R, y - IO_GAP_Y - 2 * IO_R)), P((ix + IO_R, y - IO_GAP_Y)), color=iocol, fill=iocol, parent="canvas")
            for j in range(cv.n_outlets(uid)):
                ox = cv.outlet_x(uid, j) + IO_W / 2
                dpg.draw_rectangle(P((ox - IO_R, y + h + IO_GAP_Y)), P((ox + IO_R, y + h + IO_GAP_Y + 2 * IO_R)), color=iocol, fill=iocol, parent="canvas")

        hs = 3.5 * max(z, 0.6)                                     # handvatten op de geselecteerde draden (pak er een om te herverbinden)
        for p_, _, _ in cv.wire_handles():
            c_ = P(p_)
            dpg.draw_rectangle((c_[0] - hs, c_[1] - hs), (c_[0] + hs, c_[1] + hs), color=SEL, fill=WIDGET_FILL, thickness=1.5, parent="canvas")
        for orient, v, a, b in cv.guides:                          # uitlijnlijnen tijdens het slepen
            if orient == "v":
                dpg.draw_line(P((v, a - 10)), P((v, b + 10)), color=GUIDE, thickness=1, parent="canvas")
            else:
                dpg.draw_line(P((a - 10, v)), P((b + 10, v)), color=GUIDE, thickness=1, parent="canvas")
        d = cv.drag
        if d and d["kind"] == "move" and (_any_down(KEYS_SHIFT) or d.get("shift_seen")):   # welke draden de box (groep) zou krijgen
            for link in cv.insert_preview(set(d["orig"])).values():
                pts = [P(q) for q in wire_shape(cv.link_points(link))]
                dpg.draw_polyline(pts, color=GREEN, thickness=3 * z, parent="canvas")
        if self.sugg and self._sugg_rect:
            sx, sy, sw, sh = self._sugg_rect
            dpg.draw_rectangle(P((sx, sy)), P((sx + sw, sy + sh)), color=BOX_LINE, fill=WIDGET_FILL, parent="canvas")
            rh = SUGG_ROW_H
            for i, (name, args, doc) in enumerate(self.sugg):
                ry = sy + i * rh / z
                if i == self.sugg_sel:
                    dpg.draw_rectangle(P((sx, ry)), P((sx + sw, ry + rh / z)), color=SEL, fill=BOX_SEL_FILL, parent="canvas")
                dpg.draw_text(P((sx + 6 / z, ry + 2 / z)), f"{name}  {args}", color=TEXT, size=fs, parent="canvas")
                dpg.draw_text(P((sx + 150 / z, ry + 2 / z)), doc[:24], color=GRAY, size=fs, parent="canvas")
        if d and d["kind"] == "link":
            ends = d.get("ends") or [("in", d["dst"], d["slot"]) if "dst" in d else ("out", d["src"], d.get("outlet", 0))]
            for side, u_, k_ in ends:                              # bij herverbinden: een lijn per losse draad
                a_ = cv.inlet_anchor(u_, k_) if side == "in" else cv.outlet_anchor(u_, k_)
                dpg.draw_line(P(a_), P(d["cur"]), color=SEL, thickness=1.5 * z, parent="canvas")
        elif d and d["kind"] == "rubber":
            dpg.draw_rectangle(P(d["start"]), P(d["cur"]), color=SEL, fill=RUBBER, thickness=1, parent="canvas")
        self.draw_iobar(now)
        if self._tip:
            mx, my, _ = self._mouse
            tw = max(len(s) for s in self._tip) * CHAR_W * z + 12
            th = len(self._tip) * 16 * z + 8
            tx = min(mx * z + 14, max(0, cw - tw - 4))
            ty = my * z + 20
            dpg.draw_rectangle((tx, ty), (tx + tw, ty + th), color=BOX_LINE, fill=TIP_FILL, parent="canvas")
            for k, line in enumerate(self._tip):
                dpg.draw_text((tx + 6, ty + 4 + k * 16 * z), line, color=RED if line.startswith("!") else (TEXT if k else SEL), size=fs, parent="canvas")

        if cv.msg != self._last_cv_msg:                      # meldingen van het canvas ook in het meldingenvenster
            self._last_cv_msg = cv.msg
            if cv.msg:
                self.add_log(cv.msg, "warn")
        if cv.msg:
            dpg.set_value(self.msg_item, cv.msg)
            dpg.configure_item(self.msg_item, color=WARN_AMBER)
        else:
            dpg.set_value(self.msg_item, self.note)
            dpg.configure_item(self.msg_item, color=ERR_RED if self.note_err else TOOL_GRAY)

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

    def draw_slider(self, uid, rect, col, z, editing):
        """Verticale schuif: kop met de waarde, baan met een knop; de limieten staan aan de uiteinden van de baan."""
        cv = self.cv
        x, y, w, h = rect
        fs = 13 * z
        lo, hi = cv.slider_limits(uid)
        v = cv.slider_value(uid)
        cx, top, bot = cv.slider_track(uid)
        if not editing:
            dpg.draw_text(((x + TEXT_PAD) * z, (y + 1) * z), f"{v:.4g}", color=col, size=fs, parent="canvas")
        dpg.draw_line((x * z, (y + SLIDER_HEAD) * z), ((x + w) * z, (y + SLIDER_HEAD) * z), color=BOX_LINE, parent="canvas")
        dpg.draw_line((cx * z, top * z), (cx * z, bot * z), color=WIRE, thickness=2 * z, parent="canvas")
        t = 0.0 if hi == lo else max(0.0, min(1.0, (v - lo) / (hi - lo)))
        ky = bot - (bot - top) * t
        dpg.draw_rectangle(((cx - 9) * z, (ky - 4) * z), ((cx + 9) * z, (ky + 4) * z), color=col if col != TEXT else BOX_LINE, fill=WIDGET_FILL, parent="canvas")
        dpg.draw_text(((x + 3) * z, (top - 6) * z), f"{hi:.3g}", color=GRAY, size=11 * z, parent="canvas")
        dpg.draw_text(((x + 3) * z, (bot - 4) * z), f"{lo:.3g}", color=GRAY, size=11 * z, parent="canvas")

    def draw_knob(self, uid, rect, col, z, editing):
        """Draaiknop: kop met de waarde, daaronder een boog van 270 graden met een wijzer; de limieten staan onderaan."""
        cv = self.cv
        x, y, w, h = rect
        lo, hi = cv.slider_limits(uid)
        v = cv.widget_value(uid)
        if not editing:
            dpg.draw_text(((x + TEXT_PAD) * z, (y + 1) * z), f"{v:.4g}", color=col, size=13 * z, parent="canvas")
        dpg.draw_line((x * z, (y + KNOB_HEAD) * z), ((x + w) * z, (y + KNOB_HEAD) * z), color=BOX_LINE, parent="canvas")
        cx, cy = x + w / 2, y + KNOB_HEAD + (h - KNOB_HEAD) / 2 - 3
        r = max(6.0, min(w, h - KNOB_HEAD) / 2 - 8)
        t = 0.0 if hi == lo else max(0.0, min(1.0, (v - lo) / (hi - lo)))

        def at(f, rr=r):                                    # f = 0 (min, linksonder) .. 1 (max, rechtsonder)
            a = math.radians(225 - 270 * f)
            return ((cx + rr * math.cos(a)) * z, (cy - rr * math.sin(a)) * z)
        steps = 36
        dpg.draw_polyline([at(k / steps) for k in range(steps + 1)], color=GRAY, thickness=2 * z, parent="canvas")
        if t > 0:
            n_ = max(1, int(steps * t))
            dpg.draw_polyline([at(t * k / n_) for k in range(n_ + 1)], color=SEL, thickness=3 * z, parent="canvas")
        dpg.draw_line((cx * z, cy * z), at(t, r - 2), color=col if col != TEXT else WIRE, thickness=2 * z, parent="canvas")
        dpg.draw_text(((x + 3) * z, (y + h - 13) * z), f"{lo:.3g}", color=GRAY, size=11 * z, parent="canvas")
        hs = f"{hi:.3g}"
        dpg.draw_text(((x + w - 3 - CHAR_W * 11 / 13 * len(hs)) * z, (y + h - 13) * z), hs, color=GRAY, size=11 * z, parent="canvas")

    def draw_toggle(self, uid, rect, col, z, editing):
        """Schakelaar: een kruis als hij aan staat (zoals in Max)."""
        x, y, w, h = rect
        if self.cv.widget_value(uid):
            m = max(3.0, min(w, h) * 0.2)
            c = col if col != TEXT else WIRE
            dpg.draw_line(((x + m) * z, (y + m) * z), ((x + w - m) * z, (y + h - m) * z), color=c, thickness=2 * z, parent="canvas")
            dpg.draw_line(((x + w - m) * z, (y + m) * z), ((x + m) * z, (y + h - m) * z), color=c, thickness=2 * z, parent="canvas")

    def draw_trigger(self, uid, rect, col, z, editing):
        """Knop: een cirkel die na een klik even oplicht."""
        x, y, w, h = rect
        r = max(3.0, min(w, h) / 2 - 2)
        lit = time.time() - self.cv.graph.nodes[uid].get("flash", 0) < 0.15
        dpg.draw_circle(((x + w / 2) * z, (y + h / 2) * z), r * z, color=col if col != TEXT else WIRE,
                        fill=SEL if lit else WIDGET_FILL, thickness=1.5 * z, parent="canvas")

    def draw_numbox(self, uid, rect, col, z, editing):
        """Getalbox als invoer: driehoekje links (daar sleep je de box), daarnaast de waarde."""
        x, y, w, h = rect
        c = col if col != TEXT else WIRE
        dpg.draw_triangle(((x + 4) * z, (y + 5) * z), ((x + 4) * z, (y + h - 5) * z), ((x + NUMBOX_TRI - 3) * z, (y + h / 2) * z),
                          color=c, fill=c, parent="canvas")
        if not editing:
            t = self.cv.typing
            if t is not None and t["uid"] == uid:            # aan het typen: de tekst met een streepje als cursor, in de kleur van een selectie
                txt, c2 = t["text"] + "_", SEL
            else:
                txt, c2 = f"{self.cv.widget_value(uid):.6g}", col
            dpg.draw_text(((x + NUMBOX_TRI + 2) * z, (y + (h - 13) / 2) * z), txt, color=c2, size=13 * z, parent="canvas")

    def draw_meter(self, uid, rect, col, z, editing):
        """VU-meter: een balk van onder naar boven, -60 dB (leeg) tot 0 dB (vol); rood vanaf 0 dB (clippen)."""
        x, y, w, h = rect
        v = self.view_value(uid)
        if v is None or v <= 1e-6:
            return
        t = max(0.0, min(1.0, (20 * math.log10(v) + 60) / 60))
        if t > 0:
            dpg.draw_rectangle(((x + 2) * z, (y + h - 2 - (h - 4) * t) * z), ((x + w - 2) * z, (y + h - 2) * z),
                               color=RED if v >= 1.0 else GREEN, fill=RED if v >= 1.0 else GREEN, parent="canvas")
