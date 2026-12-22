"""Editor-deel: de code editor (weergaven nodes/code/split, tekst naar graph en terug), het paneel met
bedieningsboxen en het hulpvenster."""
import math
import time
import dearpygui.dearpygui as dpg

import subfiles
from canvas import display_name
from compiler import BANK, GraphError, IF, LEARN_WIDGETS, LOOKUP_NODE, MIDI_NOTE, OLD_NOTE, SYSEX_TEXT, TYPES, arg_names, sub_name
from protocol import SPEC
from textmode import TextError, graph_to_text, line_boxes, main_key, text_changes, text_to_graph
from ui_style import (ALIGN_LABELS, CODE_DELAY, CODE_PAD_X, CODE_PAD_Y, ERR_RED, GUTTER_W, HELP_KEYS, KEYS_CTRL, KEY_DOWN,
    KEY_END, KEY_HOME, KEY_LEFT, KEY_PGDN, KEY_PGUP, KEY_RIGHT, KEY_UP, OK_GREEN, PANEL_W, SEL_HL, SPLIT_MIN, TIP_DELAY,
    TOOL_GRAY, VIEWS, WARN_AMBER, WHITE, ZOOM_MIN, _any_down, save_prefs, use_palette)
use_palette(globals())                          # de kleurnamen (BG, BOX_FILL, ...): zie ui_style.set_palette


class EditorCode:
    """Editor-deel: code editor, paneel en hulp. Zie editor.py."""

    # ---- code editor ---------------------------------------------------------------------------------
    def set_view(self, view):
        """Weergave kiezen: nodes, code of split. Naar alleen nodes kan alleen als de code klopt."""
        if view not in VIEWS or view == self.view:
            self._show_view(self.view)
            return
        cv, old = self.cv, self.view
        if cv.edit is not None:
            cv.cancel_edit()
        if old == "nodes":
            if not self.refresh_text():
                self._show_view(old)
                return
        elif view == "nodes" and (self._code_at is not None or self.tm_err is not None):
            if not self.apply_code():
                self._show_view(old)
                return self.set_msg(f"eerst de fout in de code oplossen: {self.tm_err}", True)
        if view == "code":
            while cv.path:                                   # alleen code: de tekst is de hele patch
                cv.leave()
        if old == "code":
            cv.sel, cv.sel_links = set(), set()
        self.view, self.text_mode = view, view == "code"
        self._split_sig = self._graph_sig()
        self.layout_views()
        if view == "code":
            dpg.focus_item("code")
        self._show_view(view)
        self._panel_key = self._gutter_key = None

    def _show_view(self, view):
        """Het vinkje in het menu View bij de weergave `view`."""
        for v, item in self.view_items.items():
            dpg.set_value(item, v == view)

    def layout_views(self):
        """Laat zien wat bij de weergave hoort; in de split de breedte van de code (links)."""
        v = self.view
        dpg.configure_item("area", show=v != "code", width=-1)
        dpg.configure_item("split_bar", show=v == "split")
        dpg.configure_item("text_area", show=v != "nodes")
        dpg.configure_item("gui_panel", show=v == "code")
        dpg.configure_item("code_win", width=-PANEL_W - 12 if v == "code" else self._split_px())

    def _total_w(self):
        try:
            return float(dpg.get_viewport_client_width()) - 24
        except Exception:
            return 1200.0

    def _split_px(self):
        t = self._total_w()
        return int(max(SPLIT_MIN, min(t - SPLIT_MIN, t * self.split_w)))

    def _graph_sig(self):
        """Verandert als de graph verandert (een stap ongedaan maken telt), of als er een andere patch is."""
        cv = self.cv
        us, rs = cv.undo_stack, cv.redo_stack
        return (id(cv.root), len(us), id(us[-1]) if us else 0, len(rs), id(rs[-1]) if rs else 0)

    def refresh_text(self):
        """De tekst opnieuw uit de graph maken (na het wisselen, laden of ongedaan maken). False als dat niet kan."""
        try:
            text, keys = graph_to_text(self.cv.root)
        except (TextError, GraphError) as e:
            if self.view != "nodes":                         # verder in de nodes; de oude tekst telt niet meer
                self._code_at, self.tm_err = None, None
                self.set_view("nodes")
            self.set_msg(f"code editor: {e}", True)
            return False
        dpg.set_value("code", text)
        self.tm_keys, self._tm_root, self._code_at, self.tm_err = keys, self.cv.root, None, None
        self.tm_lines, self._code_prev, self._gutter_key = line_boxes(text, keys), text, None
        self._split_sig = self._graph_sig()
        dpg.set_value(self.code_err, "")
        dpg.configure_item(self.code_err, show=False)
        if any(n.get("sub") is not None for n in self.cv.root.nodes.values()) and text_changes(self.cv.root, text, keys):
            self.set_msg("let op: een lus door een subpatch zonder vertraging krijgt in de code een sample vertraging", True)
        self._panel_key = None
        return True

    def on_code(self):
        self._code_at = time.time() + CODE_DELAY
        text = dpg.get_value("code") or ""
        prev, self._code_prev = self._code_prev, text
        k = next((i for i, (a, b) in enumerate(zip(prev, text)) if a != b), min(len(prev), len(text)))
        e = 0                                               # zoveel tekens aan het einde zijn hetzelfde gebleven
        while e < min(len(prev), len(text)) - k and prev[-1 - e] == text[-1 - e]:
            e += 1
        cur = len(text) - e                                 # de cursor staat achter wat er veranderde
        line = text.count("\n", 0, cur) + 1
        self._code_cur = (line, cur - (text.rfind("\n", 0, cur) + 1))
        self.show_code_line(line)                           # de regel waar je typt blijft in beeld

    def apply_code(self):
        """De tekst lezen; klopt hij, dan wordt hij de graph (en gaat hij naar de MCU). False bij een fout."""
        self._code_at = None
        text = dpg.get_value("code")
        cv = self.cv
        try:
            built = text_to_graph(text, cv.root, self.tm_keys)
        except TextError as e:
            self.tm_err = e
            lines = text.splitlines()
            src = lines[e.line - 1].strip() if e.line and e.line <= len(lines) else ""
            dpg.set_value(self.code_err, f"{e}" + (f"     >  {src}" if src else ""))
            dpg.configure_item(self.code_err, show=True)
            return False
        self.tm_err = None
        dpg.set_value(self.code_err, "")
        dpg.configure_item(self.code_err, show=False)
        before = cv._key(cv.root.to_dict())
        g, root = built.graph, cv.root
        cv._begin()
        root.nodes, root.links, root.outlets = g.nodes, g.links, g.outlets
        root.fixed_delays, root.block_delays = g.fixed_delays, g.block_delays
        root._next_uid = max(root._next_uid, g._next_uid)
        new = {u for u in built.new if u in root.nodes}     # nieuwe boxes van het hoofdpatch
        keep = cv.path
        try:
            if new:                                         # nieuwe boxes niet over andere heen; _untangle werkt op
                cv.path = []                                # cv.graph, en de split kan een subpatch tonen
                cv._untangle(new, set(root.nodes) - new)
            # in subs en loops: boxes die echt overlappen uit elkaar
            for path in cv._graph_paths():
                if path:
                    cv.path = path
                    cv._untangle(set(cv.graph.nodes), set(), gap=0)
        finally:
            cv.path = keep
        cv._end()
        self.tm_keys = built.keys
        self.tm_lines, self._gutter_key = line_boxes(text, built.keys), None
        try:                                                # het subpatch dat je in de split bekijkt is er niet meer
            cv.graph
        except (KeyError, TypeError, AttributeError):
            cv.path = []
        if cv._key(root.to_dict()) != before:
            self.mark_dirty()
        if built.unused:
            self.set_msg(f"sub {', '.join(built.unused)} wordt nergens gebruikt: in de nodes bestaat hij niet", True)
        return True

    def update_text_mode(self):
        if self.view == "nodes":
            return
        if self.cv.root is not self._tm_root:                # er is een andere patch geladen
            if not self.refresh_text():
                self.set_view("nodes")
                return
        if self._code_at is not None and time.time() >= self._code_at:
            self.apply_code()
            self._split_sig = self._graph_sig()              # de code zelf veranderde de graph: niet opnieuw schrijven
        if self.view == "split":
            self.update_split()
        else:
            self.update_panel()
        self.update_code_area()

    def update_split(self):
        """Split: de rand slepen, en de code volgt de nodes (als je niet in de code aan het typen bent)."""
        if dpg.is_item_active("split_bar"):
            mx = dpg.get_mouse_pos(local=False)[0]
            if self._split_drag is None:
                self._split_drag = (mx, self._split_px())
            x0, w0 = self._split_drag
            t = self._total_w()
            self.split_w = max(SPLIT_MIN, min(t - SPLIT_MIN, w0 + mx - x0)) / t
            dpg.configure_item("code_win", width=self._split_px())
        elif self._split_drag is not None:
            self._split_drag = None
            self.prefs["split_code_w"] = round(self.split_w, 3)
            save_prefs(self.prefs)
        else:
            dpg.configure_item("code_win", width=self._split_px())   # het venster kan van grootte veranderen
        if self._code_at is None and self.tm_err is None and not dpg.is_item_active("code") \
                and self._graph_sig() != self._split_sig:
            self.refresh_text()

    def code_scope(self):
        """De scope (zie line_boxes) van wat het canvas nu toont, of False als die niet in de code staat (een loop)."""
        cv = self.cv
        if not cv.path:
            return None
        parent = cv.root
        for u in cv.path[:-1]:
            parent = parent.nodes[u]["sub"]
        n = parent.nodes.get(cv.path[-1])
        if n is None or TYPES[n["type"]]["kind"] != "sub":
            return False
        real = sub_name(n)
        alias = {v: k[1] for k, v in self.tm_keys.items() if isinstance(k, tuple) and k[:1] == ("subname",)}
        return ("sub", alias.get(real, real))

    def code_line_at(self, my):
        """Het regelnummer onder schermhoogte my in het tekstveld."""
        try:
            top = float(dpg.get_item_rect_min("code")[1])
        except Exception:
            return None
        return int((my - top - CODE_PAD_Y) // self._line_h()) + 1

    def _line_h(self):
        try:
            h = dpg.get_text_size("Ag")
            h = float(h[1]) if h and h[1] else 0.0
        except Exception:
            h = 0.0
        return h if h > 4 else 13.0

    def code_col_at(self, mx):
        """De kolom onder schermpositie mx in het tekstveld (het lettertype heeft letters van gelijke breedte)."""
        try:
            left = float(dpg.get_item_rect_min("code")[0])
            cw = dpg.get_text_size("M")
            cw = float(cw[0]) if cw and cw[0] else 0.0
        except Exception:
            return 0
        return max(0, int(round((mx - left - CODE_PAD_X) / (cw if cw > 2 else 7.0))))

    def _move_cursor(self, cur, lines):
        """De cursor na de toetsen van dit frame: pijltjes, Home/End (met Ctrl: begin/einde van de tekst), PgUp/PgDn.
        Ook met Shift (selecteren) beweegt de cursor. De kolom blijft bij omhoog/omlaag staan, zoals in het tekstveld."""
        def hit(k):
            return k is not None and dpg.is_key_pressed(k)
        line, col = cur
        ctrl = _any_down(KEYS_CTRL)
        n = len(lines)
        line = max(1, min(n, line))
        here = len(lines[line - 1])
        col = min(col, here)
        if hit(KEY_UP):
            line -= 1
        if hit(KEY_DOWN):
            line += 1
        if hit(KEY_PGUP) or hit(KEY_PGDN):
            # het tekstveld bladert met zijn eigen hoogte, en dat is zo hoog als de tekst (de kolom eromheen schuift)
            page = max(1, int(((self._code_h or 0) - CODE_PAD_Y) // self._line_h()))
            line += page if hit(KEY_PGDN) else -page
        if hit(KEY_HOME):
            line, col = (1 if ctrl else line), 0
        if hit(KEY_END):
            line = n if ctrl else line
            col = len(lines[max(1, min(n, line)) - 1])
        if hit(KEY_LEFT):
            text = lines[line - 1]
            if col == 0 and line > 1:
                line, col = line - 1, len(lines[line - 2])
            elif ctrl:                                      # een woord terug
                while col and text[col - 1] in " \t":
                    col -= 1
                while col and (text[col - 1].isalnum() or text[col - 1] == "_"):
                    col -= 1
            else:
                col -= 1
        if hit(KEY_RIGHT):
            text = lines[line - 1]
            if col >= len(text) and line < n:
                line, col = line + 1, 0
            elif ctrl:                                      # een woord verder
                while col < len(text) and (text[col].isalnum() or text[col] == "_"):
                    col += 1
                while col < len(text) and text[col] in " \t":
                    col += 1
            else:
                col += 1
        return max(1, min(n, line)), max(0, col)

    def code_input(self):
        """De cursor in de code bijhouden: Dear PyGui kan hem niet uitlezen. Een klik (of slepen) zet hem onder de muis,
        pijltjes, Home/End en PgUp/PgDn verplaatsen hem, typen zet hem achter wat er veranderde (on_code). Split: een klik
        of een andere regel selecteert de boxes van die regel in de nodes."""
        clicked, self._code_click = self._code_click, False
        if not clicked:
            clicked = dpg.is_mouse_button_clicked(dpg.mvMouseButton_Left) and dpg.is_item_hovered("code")
        text = dpg.get_value("code") or ""
        lines = text.split("\n")
        moved = False
        if clicked or (dpg.is_mouse_button_down(dpg.mvMouseButton_Left) and dpg.is_item_active("code")
                       and dpg.is_item_hovered("code")):
            mx, my = dpg.get_mouse_pos(local=False)
            line = self.code_line_at(my)
            if line is not None:
                line = max(1, min(len(lines), line))
                self._code_cur = (line, min(self.code_col_at(mx), len(lines[line - 1])))
        elif self._code_cur is not None and dpg.is_item_active("code"):
            cur = self._move_cursor(self._code_cur, lines)
            moved = cur[0] != self._code_cur[0]
            self._code_cur = cur
        if self._code_cur is None:
            return
        line = self._code_cur[0]
        if moved:
            self.show_code_line(line)                       # de code schuift mee met de cursor
        if self.view != "split" or (line == self._code_line_sel and not clicked):
            return
        self._code_line_sel = line
        scope, cv = self.code_scope(), self.cv
        if scope is False:
            return
        uids = {u for sc, u in self.tm_lines.get(line, ()) if sc == scope and u in cv.graph.nodes}
        if uids:
            cv.sel, cv.sel_links = uids, set()
            self._sel_seen = frozenset(uids)                # de code hoeft niet naar deze regel te schuiven
            self.show_boxes(uids)

    def show_boxes(self, uids):
        """Schuift het canvas zodat de boxes in beeld zijn (als ze dat nog niet zijn)."""
        cv, z = self.cv, self.zoom
        rs = [cv.rect(u) for u in uids if u in cv.graph.nodes]
        if not rs:
            return
        x0, y0 = min(r[0] for r in rs), min(r[1] for r in rs)
        x1, y1 = max(r[0] + r[2] for r in rs), max(r[1] + r[3] for r in rs)
        w, h = self._area_size()
        sx, sy = dpg.get_x_scroll("area"), dpg.get_y_scroll("area")
        if x0 * z >= sx and x1 * z <= sx + w and y0 * z >= sy and y1 * z <= sy + h:
            return
        dpg.set_x_scroll("area", max(0.0, (x0 + x1) / 2 * z - w / 2))
        dpg.set_y_scroll("area", max(0.0, (y0 + y1) / 2 * z - h / 2))

    def show_code_line(self, line):
        """Schuift de code zodat regel `line` in beeld is."""
        lh = self._line_h()
        try:
            h = float(dpg.get_item_rect_size("code_win")[1])
            sy = float(dpg.get_y_scroll("code_win"))
        except Exception:
            return
        top = CODE_PAD_Y + (line - 1) * lh
        if top < sy:
            dpg.set_y_scroll("code_win", max(0.0, top - lh))
        elif top + 2 * lh > sy + h:
            dpg.set_y_scroll("code_win", top + 2 * lh - h)

    def update_code_area(self):
        """Het tekstveld zo hoog als de tekst (de kolom eromheen schuift) en de regelnummers ernaast: blauw als de
        geselecteerde boxes erbij horen, rood bij een fout."""
        text = dpg.get_value("code") or ""
        n, lh = text.count("\n") + 1, self._line_h()
        try:
            vis = float(dpg.get_item_rect_size("code_win")[1])
        except Exception:
            vis = 600.0
        h = int(max(vis - 4, (n + 2) * lh + 2 * CODE_PAD_Y + 16))
        if h != self._code_h:
            self._code_h = h
            dpg.configure_item("code", height=h)
            dpg.configure_item("gutter", height=h)
        cv, scope, hl = self.cv, self.code_scope(), set()
        if self.view == "split" and cv.sel and scope is not False:
            sel = set(cv.sel)
            hl = {ln for ln, us in self.tm_lines.items() if any(sc == scope and u in sel for sc, u in us)}
            if frozenset(sel) != self._sel_seen and hl and not dpg.is_item_active("code"):
                self.show_code_line(min(hl))               # nieuw geselecteerd in de nodes: de code toont de regel
        self._sel_seen = frozenset(cv.sel)
        err = getattr(self.tm_err, "line", None) if self.tm_err is not None else None
        key = (n, lh, h, frozenset(hl), err, self.mode)
        if key == self._gutter_key:
            return
        self._gutter_key = key
        dpg.delete_item("gutter", children_only=True)
        for i in range(n):
            y = CODE_PAD_Y + i * lh
            if i + 1 == err:
                dpg.draw_rectangle((0, y), (GUTTER_W - 4, y + lh), color=ERR_RED, fill=ERR_RED, parent="gutter")
            elif i + 1 in hl:
                dpg.draw_rectangle((0, y), (GUTTER_W - 4, y + lh), color=SEL_HL, fill=SEL_HL, parent="gutter")
            dpg.draw_text((4, y), f"{i + 1:>3}", size=lh, color=(20, 20, 20, 255) if (i + 1 == err or i + 1 in hl)
                          else TOOL_GRAY, parent="gutter")

    def on_root(self, fn, *args):
        """Roept fn aan met het hoofdpatch als zichtbare graph. Het paneel toont de bedieningsboxen van het hoofdpatch,
        maar de canvas-functies (waarde, MIDI-label, naar de MCU sturen) werken op cv.graph, en de split kan een subpatch
        tonen."""
        cv = self.cv
        keep, cv.path = cv.path, []
        try:
            return fn(*args)
        finally:
            cv.path = keep

    def update_panel(self):
        """Het paneel met de bedieningsboxen naast de tekst: opbouwen als er andere zijn, en de standen bijwerken."""
        self.on_root(self._update_panel)

    def _update_panel(self):
        g, cv = self.cv.root, self.cv
        order = {u: k for k, (key, u) in enumerate((k, u) for k, u in self.tm_keys.items() if main_key(k))}
        ws = sorted((u for u, n in g.nodes.items() if TYPES[n["type"]].get("widget") or TYPES[n["type"]]["name"] == "num"),
                    key=lambda u: (order.get(u, 1e9), u))
        key = tuple((u, g.nodes[u]["type"], tuple(g.nodes[u]["args"]), g.nodes[u].get("name"), cv.widget_midi_label(u))
                    for u in ws)
        if key != self._panel_key:
            self._panel_key = key
            dpg.delete_item("gui_panel", children_only=True)
            if not ws:
                dpg.add_text("Geen bedieningsboxen.\nMaak er een met bijv.\n  vol = knob(0, 1)\n  aan = toggle()",
                             parent="gui_panel", color=TOOL_GRAY)
            for u in ws:
                n = g.nodes[u]
                w = TYPES[n["type"]].get("widget") or "num"
                label = n.get("name") or f"{w}{u}"
                tag = f"gp_{u}"
                if w in ("slider", "knob"):
                    lo, hi = cv.widget_limits(u)
                    dpg.add_slider_float(label=label, tag=tag, parent="gui_panel", width=150, min_value=min(lo, hi),
                                         max_value=max(lo, hi), default_value=cv.widget_value(u),
                                         callback=lambda s, v, u=u: self.on_root(cv.set_value, u, float(v)))
                elif w == "numbox":
                    lims = cv.widget_limits(u)
                    if lims is None or not math.isfinite(lims[1]):
                        dpg.add_input_float(label=label, tag=tag, parent="gui_panel", width=150, step=0,
                                            default_value=cv.widget_value(u),
                                            min_value=lims[0] if lims else 0.0, min_clamped=lims is not None,
                                            callback=lambda s, v, u=u: self.on_root(cv.set_value, u, float(v)))
                    else:
                        dpg.add_drag_float(label=label, tag=tag, parent="gui_panel", width=150, min_value=lims[0],
                                           max_value=lims[1], default_value=cv.widget_value(u), speed=(lims[1] - lims[0]) / 200,
                                           callback=lambda s, v, u=u: self.on_root(cv.set_value, u, float(v)))
                elif w == "toggle":
                    dpg.add_checkbox(label=label, tag=tag, parent="gui_panel", default_value=bool(cv.widget_value(u)),
                                     callback=lambda s, v, u=u: self.on_root(cv.set_value, u, 1.0 if v else 0.0))
                elif w == "trigger":
                    dpg.add_button(label=label, tag=tag, parent="gui_panel", width=150, callback=lambda s, a, u=u: self.on_root(cv.click_widget, u))
                elif w == "meter":
                    dpg.add_progress_bar(tag=tag, parent="gui_panel", width=150, overlay=label)
                else:                                        # num: de waarde die de MCU terugstuurt
                    dpg.add_text("", tag=tag, parent="gui_panel", user_data=label)
                midi = cv.widget_midi_label(u)
                if midi:
                    dpg.add_text(f"   {midi}", parent="gui_panel", color=TOOL_GRAY)
        for u in ws:                                         # standen bijwerken (ook als MIDI ze verandert)
            tag, w = f"gp_{u}", TYPES[g.nodes[u]["type"]].get("widget") or "num"
            if not dpg.does_item_exist(tag):
                continue
            if w in ("slider", "knob", "numbox", "toggle") and dpg.is_item_active(tag):   # tekst heeft geen 'active' (KeyError)
                continue
            if w in ("slider", "knob", "numbox"):
                dpg.set_value(tag, cv.widget_value(u))
            elif w == "toggle":
                dpg.set_value(tag, bool(cv.widget_value(u)))
            elif w == "meter":
                v = self.view_value(u)
                dpg.set_value(tag, 0.0 if v is None else max(0.0, min(1.0, abs(v))))
            elif w == "num":
                dpg.set_value(tag, f"{dpg.get_item_user_data(tag)}: {self.view_text(u)}")

    def on_align(self, sender, label):
        mode = ALIGN_LABELS.get(label)
        if mode:
            self.cv.align(mode)

    def fit_view(self):
        """Zoom en scroll zo dat alle boxes in beeld zijn."""
        b = self.cv.bounds()
        if b is None:
            return self.set_msg("er zijn geen boxes om in beeld te brengen", False)
        aw, ah = self._area_size()
        m = 30
        w, h = max(1.0, b[2] - b[0]), max(1.0, b[3] - b[1])
        self.zoom = max(ZOOM_MIN, min(1.5, (aw - 2 * m) / w, (ah - 2 * m) / h))
        self._set_scroll(((b[0] - m / self.zoom) * self.zoom, (b[1] - m / self.zoom) * self.zoom))

    # ---- hulp: uitleg bij een box en het hulpvenster ----------------------------------------------------
    def tip_lines(self, hit):
        """Regels uitleg bij wat onder de muis ligt: ('box'|'slider'|'inlet'|'outlet', uid, slot) -> [str]."""
        kind, uid, slot = hit
        n = self.cv.graph.nodes.get(uid)
        if n is None:
            return []
        spec = TYPES[n["type"]]
        if kind == "inlet":
            if spec.get("hidden_inputs") or slot >= len(spec["inputs"]):
                return [f"ingang {slot + 1} van {display_name(spec)}"]
            i = spec["inputs"][slot]
            n_in = len(spec["inputs"])
            lines = [f"ingang {slot + 1}/{n_in}: {i['name']}" + (f" - {i['doc']}" if i.get("doc") else "")]
            src = [l for l in self.cv.graph.links if l[1] == uid and l[2] == slot]
            if src:
                lines.append(f"komt van: {self.cv.text_of(src[0][0])}")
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
        lines = [" ".join([display_name(spec)] + arg_names(spec)), spec["doc"]]
        ins = [i["name"] + (f"={i['default']:g}" if i["arg"] else "") for i in spec["inputs"]]
        if ins and not spec.get("hidden_inputs"):
            lines.append("ingangen: " + ", ".join(ins))
        if spec.get("imm"):
            lines.append(f"vast nummer: {spec['imm']['name']}")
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
            lines.append(f"* niet synchroon met subpatchers/{self.cv.sub_label(uid)}.pd: {subfiles.TEXT[st]} "
                         f"(rechtsklik: opnieuw laden of opslaan naar bestand)")
        return lines

    def update_tip(self):
        """Onthoudt waar de muis stil boven ligt; na TIP_DELAY seconden verschijnt de uitleg."""
        cv, now = self.cv, time.time()
        mx, my, hovered = getattr(self, "_mouse", (0, 0, False))
        hit = None
        if hovered and cv.drag is None and cv.edit is None and not self.sugg:
            hit = cv.hit(mx, my)
            if hit and hit[0] == "link":
                hit = None
        key = tuple(hit) if hit else None
        if key != self._tip_key:                                # ander ding onder de muis: de wachttijd begint opnieuw
            self._tip_key, self._tip_since = key, now
        self._tip = self.tip_lines(hit) if hit and now - self._tip_since >= TIP_DELAY else None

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
        for spec in SPEC["nodes"] + [IF, MIDI_NOTE, LOOKUP_NODE, BANK, SYSEX_TEXT]:   # ook de nodes die alleen in de editor bestaan
            if spec.get("internal") or spec["name"] in OLD_NOTE:
                continue
            head = " ".join([display_name(spec)] + arg_names(spec))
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
