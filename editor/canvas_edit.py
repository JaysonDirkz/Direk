"""Canvas-deel: bewerken (een box in een draad plaatsen, verwijderen, kopiëren en plakken, subpatches, selecteren
en uitlijnen, boxes die nooit overlappen, de tekst van een box bewerken)."""
import ast
import copy
import math
import re

import subfiles
from compiler import (Graph, LEARN_WIDGETS, LOOKUP, PARAM, SYSTEM_CONSTS, TYPES, copy_def, is_expr, mc_role, new_sub, number_ports, ports_of,
    rename_name, sub_name, subst_expr, walk_patchers)
from nodespec import can_force, kept_val, renumber_cells
from boxtext import TextError, box_from_text, code_subpatch, expr_graph
import canvas_base
from canvas_base import (ALIGN_MENU, BOX_H, BoxTextError, EXPR_ID, Edit, GAP, _action, _midpoint, _overlap, _seg_in_rect,
    free_offset, legacy_only, parse_box_text, snap_extras, snapshot_from_json, snapshot_to_json)

COPY_KEYS = ("val", "w", "h", "flip", "learn", "cells", "rate", "params")     # wat er bij een kopie van een box meegaat


class CanvasEdit:
    """Canvas-deel: bewerken. Zie canvas.py."""

    # ---- een box in een bestaande draad plaatsen ------------------------------------------
    def _crosses(self, link, rect, pts=None):
        """Loopt de draad door de rechthoek (x, y, w, h)?"""
        pts = self.link_points(link) if pts is None else pts
        return any(_seg_in_rect(p, q, rect) for p, q in zip(pts, pts[1:]))

    def insert_preview(self, uids):
        """{uid: draad} voor boxes die nu over een draad liggen en erin geplaatst zouden worden (draden van of naar de
        verplaatste groep zelf doen niet mee, en een draad krijgt maximaal een box)."""
        pairs = []
        for u in uids:
            if not self.pins(u) or not self.has_outlet(u):                  # (zonder uitgang kan de draad niet verder)
                continue
            x, y, w, h = self.rect(u)
            for l, pts in self.routes(frozenset(uids)).items():          # de route zoals tijdens het slepen (zonder de groep)
                if l[0] in uids or l[1] in uids or not self._crosses(l, (x, y, w, h), pts):
                    continue
                mx, my = _midpoint(pts)
                pairs.append((math.hypot(mx - (x + w / 2), my - (y + h / 2)), u, l))
        out, used = {}, set()
        for _, u, l in sorted(pairs, key=lambda t: (t[0], t[1])):   # de box die het dichtst bij het midden van de draad ligt wint
            if u not in out and l not in used:
                out[u] = l
                used.add(l)
        return out

    def _insert(self, u, link):
        s, d, slot = link
        linked = {l[2] for l in self.graph.links if l[1] == u}
        free = [i for i in self.pins(u) if i not in linked]
        out = self.graph.outlet_of(link)
        self.graph.disconnect(*link)
        self.graph.connect(s, u, free[0] if free else 0, out)
        self.graph.connect(u, d, slot)

    def insert_into_links(self, uids):
        todo = self.insert_preview(uids)
        for u, link in todo.items():
            self._insert(u, link)
        if todo:
            self.msg = f"{len(todo)} box(en) in een draad geplaatst"
            self.events.append(("structure",))
        return len(todo)

    # ---- verwijderen ------------------------------------------------------------
    def bridge_out(self, group):
        """Haalt `group` uit de keten: alle draden tussen de groep en de rest vervallen, en elke draad die de groep
        verliet (n -> T) wordt vervangen door een draad van de bron die de groep voedde (S -> T), met behoud van het
        ingangsnummer van T. Per groep-uitgang wordt teruggelopen via de laagste aangesloten ingang. Draden binnen
        de groep blijven. Geeft het aantal nieuwe doorverbindingen."""
        group = set(group)
        links = list(self.graph.links)
        by_dst = {}
        for s_, d_, slot in sorted(links, key=lambda l: l[2]):
            by_dst.setdefault(d_, []).append((s_, d_, slot))

        def source_of(n):
            seen, out = set(), 0
            while n in group and n not in seen:
                seen.add(n)
                ins = [l for l in by_dst.get(n, []) if l[0] != n]
                if not ins:
                    return None
                out = self.graph.outlet_of(ins[0])
                n = ins[0][0]
            return None if n in group else (n, out)

        bridges = []
        for s_, d_, slot in links:
            if s_ in group and d_ not in group:
                src = source_of(s_)
                if src is not None:
                    bridges.append((src[0], d_, slot, src[1]))
        for l in links:
            if (l[0] in group) != (l[1] in group):
                self.graph.disconnect(*l)
        for b in bridges:
            self.graph.connect(*b)
        return len(bridges)

    @_action
    def toggle_block_delay(self, links=None):
        """Blokvertraging aan/uit op de geselecteerde draden (of `links`): allemaal aan, of uit als ze al allemaal aan staan."""
        g = self.graph
        links = [l for l in (self.sel_links if links is None else links) if l in set(g.links)]
        if not links:
            self.msg = "selecteer een draad voor blokvertraging (B)"
            return
        on = not all(l in g.block_delays for l in links)
        msgs = [g.toggle_block_delay(l) for l in links if (l in g.block_delays) != on]
        bad = [m for m in msgs if not m.startswith(("blokvertraging aan", "blokvertraging uit"))]
        self.msg = bad[0] if bad else msgs[0] if len(msgs) == 1 else f"blokvertraging {'aan' if on else 'uit'} op {len(msgs)} draden"
        if len(bad) < len(msgs):
            self.events.append(("structure",))

    RATE_LABEL = {None: "automatisch", "block": "block-rate", "sample": "sample-rate"}

    def rate_ok(self, uid, rate):
        """Mag box uid naar rate geforceerd worden (None: alleen als hij nu geforceerd is)? Zie nodespec.can_force."""
        n = self.graph.nodes.get(uid)
        if n is None:
            return False
        if rate is None:
            return "rate" in n
        return can_force(TYPES[n["type"]], rate)

    @_action
    def set_rate(self, rate, uids=None):
        """Forceert de geselecteerde boxen (of uids) naar rate: "block", "sample" of None (automatisch, volgt de ingangen)."""
        uids = [u for u in (self.sel if uids is None else uids) if u in self.graph.nodes]
        ok = [u for u in uids if self.rate_ok(u, rate)]
        if not ok:
            self.msg = ("selecteer een box om zijn rate te forceren (R)" if not uids else
                        f"deze box kan niet naar {self.RATE_LABEL[rate]} (MIDI is altijd block-rate; DaisySP en adc/dac altijd sample-rate)")
            return
        for u in ok:
            if rate is None:
                self.graph.nodes[u].pop("rate", None)
            else:
                self.graph.nodes[u]["rate"] = rate
        skip = len(uids) - len(ok)
        self.msg = (f"rate: {self.RATE_LABEL[rate]}" + (f" ({len(ok)} boxen)" if len(ok) > 1 else "")
                    + (f", {skip} overgeslagen (kan niet)" if skip and rate is not None else ""))
        self.events.append(("structure",))

    @_action
    def flip(self, uids=None):
        """Toets T: in- en uitgangen een kwartslag: ingangen links en uitgangen rechts (nummer 1 bovenaan), of weer terug. Is een
        deel van de selectie al gedraaid, dan gaat eerst de rest mee."""
        uids = [u for u in sorted(self.sel if uids is None else uids) if u in self.graph.nodes and (self.pins(u) or self.has_outlet(u))]
        if not uids:
            self.msg = "selecteer een box met in- of uitgangen om ze te draaien (T)"
            return False
        on = not all(self.flipped(u) for u in uids)
        for u in uids:
            if on:
                self.graph.nodes[u]["flip"] = True
            else:
                self.graph.nodes[u].pop("flip", None)
        self._untangle(set(uids), set(self.graph.nodes) - set(uids), 0)   # een gedraaide box is iets hoger: alleen weg als hij iets raakt
        return True

    @_action
    def turn_slider(self, uid):
        """Een slider liggend of staand maken: breedte en hoogte wisselen."""
        n = self.graph.nodes[uid]
        w, h = self.slider_size(uid)
        extra = self.rect(uid)[3] - self.tag_rect(uid)[0][3]        # de strook van MIDI-learn hoort niet bij de schuif
        n["w"], n["h"] = float(h), float(w + extra)
        self.settle({uid})
        return True

    def cycle_rate(self):
        """Toets R: automatisch -> block -> sample -> automatisch, voor de geselecteerde boxen (volgens de eerste)."""
        uids = sorted(u for u in self.sel if u in self.graph.nodes)
        if not uids:
            self.msg = "selecteer een box om zijn rate te forceren (R)"
            return
        order = [None, "block", "sample"]
        cur = self.graph.nodes[uids[0]].get("rate")
        k = order.index(cur) if cur in order else 0
        for step in (1, 2, 3):                               # sla over wat voor geen enkele geselecteerde box kan
            nxt = order[(k + step) % 3]
            if nxt is None or any(self.rate_ok(u, nxt) for u in uids):
                break
        self.set_rate(nxt, uids)

    @_action
    def delete_selection(self):
        changed = False
        if self.sel_links:
            for l in list(self.sel_links):
                self.graph.disconnect(*l)
            self.sel_links, changed = set(), True
        if self.sel:
            self.bridge_out(self.sel)          # de draad loopt door waar de box zat
        for u in list(self.sel):
            self.graph.remove_node(u)
            changed = True
        self.sel.clear()
        if changed:
            self.events.append(("structure",))

    # ---- kopieren en plakken ------------------------------------------------------
    def _snapshot(self, uids):
        """Boxes plus de draden TUSSEN die boxes; draden naar boxes buiten de selectie vallen af."""
        order = sorted(uids)
        idx = {u: i for i, u in enumerate(order)}
        nodes = []
        for u in order:
            n = self.graph.nodes[u]
            nodes.append((TYPES[n["type"]]["name"], list(n["args"]), tuple(n["pos"])))
        links = [(idx[s], idx[d], slot, self.graph.outlet_of((s, d, slot))) for s, d, slot in self.graph.links if s in idx and d in idx]
        vals = {idx[u]: v for u in order if (v := kept_val(self.graph.nodes[u], TYPES[self.graph.nodes[u]["type"]])) is not None}
        sizes = {idx[u]: {k: self.graph.nodes[u][k] for k in ("w", "h", "flip") if self.graph.nodes[u].get(k) is not None} for u in order}
        subs = {idx[u]: self.graph.nodes[u]["sub"].to_dict() for u in order if self.graph.nodes[u].get("sub") is not None}
        learns = {idx[u]: dict(self.graph.nodes[u]["learn"]) for u in order if self.graph.nodes[u].get("learn")}
        rates = {idx[u]: self.graph.nodes[u]["rate"] for u in order if self.graph.nodes[u].get("rate")}
        return {"nodes": nodes, "links": links, "vals": vals, "sizes": {i: v for i, v in sizes.items() if v}, "subs": subs,
                "learns": learns, "rates": rates, "extras": {idx[u]: x for u in order if (x := snap_extras(self.graph.nodes[u]))}}

    def _instantiate(self, snap, dx, dy):
        """Maakt nieuwe boxes uit een snapshot, verschoven met (dx, dy) maar nooit onder 0."""
        dx = max(dx, -min(p[0] for _, _, p in snap["nodes"]))
        dy = max(dy, -min(p[1] for _, _, p in snap["nodes"]))
        new = [self.graph.add_node(name, args, (x + dx, y + dy)) for name, args, (x, y) in snap["nodes"]]
        for i, v in snap.get("vals", {}).items():
            self.graph.nodes[new[i]]["val"] = v
        for i, sz in snap.get("sizes", {}).items():
            self.graph.nodes[new[i]].update(sz)
        for i, sd in snap.get("subs", {}).items():
            self.graph.nodes[new[i]]["sub"] = Graph.from_dict(sd)
        for i, lr in snap.get("learns", {}).items():
            self.graph.nodes[new[i]]["learn"] = dict(lr)
        for i, r in snap.get("rates", {}).items():
            if r in ("block", "sample"):
                self.graph.nodes[new[i]]["rate"] = r
        for i, x in snap.get("extras", {}).items():
            self.graph.nodes[new[i]].update(copy.deepcopy(x))
        for i, j, slot, out in snap["links"]:                    # als laatste: een subpatch heeft pas in- en uitgangen met zijn inhoud
            self.graph.connect(new[i], new[j], slot, out)
        return new

    def copy_selection(self):
        if not self.sel:
            self.msg = "niets geselecteerd om te kopieren"
            return False
        self.clipboard = self._snapshot(self.sel)
        self.clipboard_json = snapshot_to_json(self.clipboard)       # de GUI zet dit ook op het systeemklembord (tussen editors)
        self._paste_n = 0
        self.msg = f"{len(self.sel)} box(en) gekopieerd"
        return True

    def paste_json(self, text, pos=None):
        """Plakt JSON van het systeemklembord (uit een andere editor, of de inhoud van een patchbestand).
        False als de tekst geen NodeGUI-selectie of patch is."""
        snap = snapshot_from_json(text)
        if snap is None:
            return False
        saved = self.clipboard
        self.clipboard = snap
        try:
            return self.paste(pos)
        finally:
            if not self.sel:
                self.clipboard = saved

    @_action
    def paste(self, pos=None):
        """Plakt het klembord. Met pos komt de linkerbovenhoek van de groep daar; zonder pos
        komt hij steeds iets verder naar rechts-onder van het origineel."""
        cb = self.clipboard
        if not cb:
            self.msg = "klembord is leeg"
            return False
        if len(self.graph.nodes) + len(cb["nodes"]) > canvas_base.MAX_NODES:
            self.msg = f"niet geplakt: maximaal {canvas_base.MAX_NODES} nodes"
            return False
        if pos is None:
            self._paste_n += 1
            dx = dy = 20 * self._paste_n
        else:
            dx = pos[0] - min(p[0] for _, _, p in cb["nodes"])
            dy = pos[1] - min(p[1] for _, _, p in cb["nodes"])
        self.sel, self.sel_links, self.msg = set(self._instantiate(cb, dx, dy)), set(), ""
        self.settle(self.sel)
        self.events.append(("structure",))
        return True

    # ---- subpatch maken -------------------------------------------------------------------------
    @_action
    def encapsulate(self, cond=False):
        """Ctrl+E: de selectie wordt een patcher-box met een subpatch. Elke draad die de selectie in- of uitgaat wordt een
        inlet of outlet; de volgorde van links naar rechts komt overeen met de plaats van de boxes. cond (Ctrl+Shift+E): een
        if-box; zijn eerste ingang is de (nog losse) voorwaarde, de rest schuift een op. De in- en
        uitgangen van de subpatch waar je in zit blijven staan: anders klopt de box erbuiten niet meer."""
        g = self.graph
        S = {u for u in self.sel if TYPES[g.nodes[u]["type"]]["kind"] != "port"}
        if not S:
            self.msg = "niets geselecteerd om samen te nemen"
            return False
        ins, outs = {}, {}
        for link in g.links:
            s_, d_, slot = link
            key = (s_, g.outlet_of(link))
            if d_ in S and s_ not in S:
                ins.setdefault(key, []).append((d_, slot))
            elif s_ in S and d_ not in S:
                outs.setdefault((s_, g.outlet_of(link)), []).append((d_, slot))
        minx = min(g.nodes[u]["pos"][0] for u in S)
        miny = min(g.nodes[u]["pos"][1] for u in S)
        maxy = max(self.rect(u)[1] + self.rect(u)[3] for u in S)
        sub, new = Graph(), {}
        for u in sorted(S):
            n = g.nodes[u]
            nu = sub.add_node(TYPES[n["type"]]["name"], list(n["args"]), (n["pos"][0] - minx + 20, n["pos"][1] - miny + 50))
            for k in COPY_KEYS:
                if n.get(k) is not None:
                    sub.nodes[nu][k] = n[k]
            if n.get("sub") is not None:
                sub.nodes[nu]["sub"] = Graph.from_dict(n["sub"].to_dict())
            new[u] = nu
        for link in g.links:
            s_, d_, slot = link
            if s_ in S and d_ in S:
                sub.connect(new[s_], new[d_], slot, g.outlet_of(link))
                if link in g.fixed_delays:
                    sub.fixed_delays.add((new[s_], new[d_], slot))
                if link in g.block_delays:
                    sub.block_delays.add((new[s_], new[d_], slot))

        order_in = sorted(ins, key=lambda k: (min(sub.nodes[new[u]]["pos"][0] for u, _ in ins[k]), k))
        last, first = -1e9, 0
        if cond:
            first = 1
            last = min((sub.nodes[new[u]]["pos"][0] for u in S), default=20) - 60
            sub.add_node("inlet", ["aan", 0.0], (last, 10))
        for rank, key in enumerate(order_in, first):
            x = max(min(sub.nodes[new[u]]["pos"][0] for u, _ in ins[key]), last + 14)
            last = x
            iu = sub.add_node("inlet", [float(rank)], (x, 10))
            for d_, slot in ins[key]:
                sub.connect(iu, new[d_], slot)
        order_out = sorted(outs, key=lambda k: (sub.nodes[new[k[0]]]["pos"][0], k))
        last = -1e9
        for rank, key in enumerate(order_out):
            x = max(sub.nodes[new[key[0]]]["pos"][0], last + 14)
            last = x
            ou = sub.add_node("outlet", [float(rank)], (x, maxy - miny + 90))
            sub.connect(new[key[0]], ou, 0, key[1])
        for u in S:
            g.remove_node(u)
        P = g.add_node("if", [], (minx, miny)) if cond else g.add_node("patcher", [self.unique_patcher_name()], (minx, miny))
        g.nodes[P]["sub"] = sub
        for rank, key in enumerate(order_in, first):
            g.connect(key[0], P, rank, key[1])
        for rank, key in enumerate(order_out):
            for d_, slot in outs[key]:
                g.connect(P, d_, slot, rank)
        self.sel, self.sel_links = {P}, set()
        self.settle({P})
        self.path.append(P)                                 # in- en uitgangen in het subpatch niet over elkaar
        try:
            self._untangle(set(sub.nodes), set())
        finally:
            self.path.pop()
        self.events.append(("structure",))
        if cond:
            self.msg = f"{len(S)} box(en) in een if gezet: sluit de voorwaarde aan op de eerste ingang (tot dan staat hij uit)"
            return True
        self.msg = (f"{len(S)} box(en) samengenomen in '{g.nodes[P]['args'][0]}' (Ctrl+klik opent het subpatch, "
                    f"dubbelklik geeft het een andere naam)")
        return True

    @_action
    def explode(self, P=None):
        """Subpatch uitklappen: de boxes in patcher P komen terug als losse boxes op zijn plek (het omgekeerde van
        samennemen). Draden die via een inlet of outlet liepen worden rechtstreekse draden; een blokvertraging blijft
        alleen op draden binnen het subpatch (net als bij het compileren)."""
        g = self.graph
        if P is None:
            P = next(iter(self.sel)) if len(self.sel) == 1 else None
        n = g.nodes.get(P)
        if n is None or TYPES[n["type"]]["kind"] not in ("sub", "if"):
            self.msg = "selecteer een subpatch om uit te klappen"
            return False
        sub = n["sub"]
        port = lambda u: TYPES[sub.nodes[u]["type"]]["kind"] == "port"          # noqa: E731
        real = sorted(u for u in sub.nodes if not port(u))
        if len(g.nodes) - 1 + len(real) > canvas_base.MAX_NODES:
            self.msg = f"niet uitgeklapt: maximaal {canvas_base.MAX_NODES} nodes"
            return False
        ins, outs = ports_of(sub, "inlet"), ports_of(sub, "outlet")
        outer_in = {l[2]: (l[0], g.outlet_of(l)) for l in g.links if l[1] == P}          # ingang k -> (bron, uitgang)
        outer_out = [(g.outlet_of(l), l[1], l[2]) for l in g.links if l[0] == P]         # (uitgang k, doel, ingang)
        px, py = n["pos"]
        mx = min((sub.nodes[u]["pos"][0] for u in real), default=0)
        my = min((sub.nodes[u]["pos"][1] for u in real), default=0)
        new = {}
        for u in real:
            m = sub.nodes[u]
            x, y = m["pos"]
            vals = n.get("params") or {}                     # de waarden van de box: invullen in wat eruit komt
            nu = g.add_node(TYPES[m["type"]]["name"], [subst_expr(a, vals) for a in m["args"]], (px + x - mx, py + y - my))
            for k in COPY_KEYS:
                if m.get(k) is not None:
                    g.nodes[nu][k] = m[k]
            if m.get("sub") is not None and TYPES[m["type"]]["kind"] == "sub" and (vals or m.get("params")):
                own = {k: subst_expr(v, vals) for k, v in (m.get("params") or {}).items()}
                g.nodes[nu]["params"] = {**{k: v for k, v in vals.items() if k not in own}, **own}   # geërfd en eigen
            if m.get("sub") is not None:
                g.nodes[nu]["sub"] = Graph.from_dict(m["sub"].to_dict())
            new[u] = nu

        def source(s, out, seen=()):
            """De bron buiten het subpatch voor een draad die in het subpatch bij box s (uitgang out) begint; None = geen. Een draad van
            het subpatch naar zichzelf loopt door naar wat er in het subpatch op die uitgang zit."""
            if s in new:
                return new[s], out
            src = outer_in.get(ins.index(s)) if s in ins and s not in seen else None
            return through(src[1], (*seen, s)) if src and src[0] == P else src

        def through(k, seen=()):
            """De bron van uitgang k van het subpatch."""
            l = next((l for l in sub.links if l[1] == outs[k] and l[2] == 0), None) if k < len(outs) else None
            return source(l[0], sub.outlet_of(l), seen) if l else None
        todo = []                                            # (bron, uitgang, doel, ingang, vertraging uit het subpatch)
        for l in sub.links:
            s_, d_, slot = l
            if d_ in new:
                src = source(s_, sub.outlet_of(l))
                if src:
                    todo.append((src[0], src[1], new[d_], slot, l if s_ in new else None))
        for k, d_, slot in outer_out:
            src = through(k) if d_ != P else None
            if src:
                todo.append((src[0], src[1], d_, slot, None))
        fixed, block = set(sub.fixed_delays), set(sub.block_delays)
        g.remove_node(P)
        for s_, out, d_, slot, inner in todo:
            g.connect(s_, d_, slot, out)
            if inner in fixed:
                g.fixed_delays.add((s_, d_, slot))
            if inner in block:
                g.block_delays.add((s_, d_, slot))
        self.sel, self.sel_links = set(new.values()), set()
        if self.sel:
            self.settle(self.sel)
        self.events.append(("structure",))
        what = "if" if TYPES[n["type"]]["kind"] == "if" else f"subpatch '{' '.join(a for a in n['args'] if isinstance(a, str))}'"
        self.msg = f"{what} uitgeklapt: {len(new)} box(en)"
        return True

    def menu_items(self, px, py):
        """Rechtsklik op (px, py): selecteert wat eronder ligt (een box die nog niet geselecteerd is wordt de enige
        selectie) en geeft de keuzes van het menu als [(actie, tekst)]; [] = geen menu (lege plek of een draad)."""
        h = self.hit(px, py)
        if h is None or h[0] == "link":
            return []
        uid = self.top(h[1])
        if uid not in self.sel:
            self.sel, self.sel_links = {uid}, set()
        self.focus = self.item_at(uid, px, py)                      # (het onderdeel onder de muis, voor MIDI-learn van alleen dat)
        enc, dele = ("encapsulate", "Encapsulate (Ctrl+E)"), ("delete", "Delete (Delete)")
        eif = ("encapsulate_if", "Put in If (Ctrl+Shift+E)")
        cur = {self.graph.nodes[u].get("rate") for u in self.sel if u in self.graph.nodes}
        rates = [("rate:" + (r or "auto"), f"Rate: {lab}" + (" (current)" if cur == {r} else ""))
                 for r, lab in ((None, "Auto"), ("block", "Block"), ("sample", "Sample"))
                 if (r is None and cur != {None}) or (r is not None and any(self.rate_ok(u, r) for u in self.sel))]
        if rates:
            rates[-1] = (rates[-1][0], rates[-1][1] + "   [R cycles]")
        if any(self.pins(u) or self.has_outlet(u) for u in self.sel):
            back = all(self.flipped(u) for u in self.sel)
            rates = [("flip", ("Inlets Top, Outlets Bottom" if back else "Inlets Left, Outlets Right") + " (T)")] + rates
        learn = [("learn", "MIDI Learn (L)")] if self.learnable(self.sel) else []
        if self.focus is not None and self.learnable({uid}) and self.widget(self.focus) in LEARN_WIDGETS and not self.is_level(self.focus):
            learn.append(("learn_one", "MIDI Learn This Element Only"))
            if self.node(self.focus).get("learn"):
                learn.append(("unlearn_one", "Clear MIDI Learn of This Element"))
        rates = learn + rates
        if len(self.sel) == 1 and self.is_slider(uid):
            rates = [("turn", "Make Vertical" if self.slider_horizontal(uid) else "Make Horizontal")] + rates
        if len(self.sel) > 1:                                       # een groep: ook uitlijnen en (vanaf drie) verdelen
            n = sum(1 for u in self.sel if u in self.graph.nodes)
            return [enc, eif, dele] + [("align:" + mode, f"{label} ({key})") for mode, label, key in ALIGN_MENU
                                  if n >= (3 if mode.startswith("verdeel") else 2)] + rates
        if TYPES[self.graph.nodes[uid]["type"]]["kind"] == "sub":
            st = self.sub_status(uid)
            files = [("sub_reload", "Reload from File"), ("sub_tofile", "Save to File (Overwrite)")] \
                if st in subfiles.OUT_OF_SYNC or st == "lokaal" else []
            return [("explode", "Explode Subpatch"), ("enter", "Open Subpatch (Ctrl+Click)"), eif,
                    ("rename", "Rename (Enter, F2)")] + files + [dele] + rates
        if TYPES[self.graph.nodes[uid]["type"]]["kind"] == "loop":
            return [("enter", "Open Loop (Ctrl+Click)"), ("rename", "Edit Header (Enter, F2)"), dele] + rates
        if TYPES[self.graph.nodes[uid]["type"]]["kind"] == "if":
            return [("enter", "Open If (Ctrl+Click)"), ("explode", "Remove If, Keep Contents"), ("rename", "Rename (Enter, F2)"),
                    dele] + rates
        return [enc, eif, ("rename", "Rename (Enter, F2)"), dele] + rates

    def learnable(self, uids):
        """Zit er in de boxen `uids` (of de bediening erin) iets dat MIDI-learn kan?"""
        return bool(self.learn_items(uids, lambda p: self.widget(p) in LEARN_WIDGETS and not self.is_level(p) or self.widget(p) is None
                                     and self.midi_binding(p)[0] not in (None, "raw")))

    def menu_do(self, what):
        """Voert een keuze uit menu_items uit op de selectie."""
        if what == "encapsulate":
            return self.encapsulate()
        if what == "encapsulate_if":
            return self.encapsulate(cond=True)
        if what == "delete":
            self.delete_selection()
            return True
        if what == "explode":
            return self.explode()
        if what == "flip":
            return self.flip()
        if what == "turn":
            return self.turn_slider(next(iter(self.sel)))
        if what.startswith("align:"):
            return self.align(what[len("align:"):])
        if what.startswith("rate:"):
            r = what[len("rate:"):]
            return self.set_rate(None if r == "auto" else r)
        if what == "enter":
            return len(self.sel) == 1 and self.enter(next(iter(self.sel)))
        if what == "rename":
            return self.edit_selected()
        if what in ("sub_reload", "sub_tofile") and len(self.sel) == 1:
            u = next(iter(self.sel))
            return self.reload_sub(u) if what == "sub_reload" else self.sub_to_file(u)
        return False

    def sub_label(self, uid):
        """De naam van een subpatch-box (voor de status van zijn bestand), anders None."""
        n = self.graph.nodes.get(uid)
        return sub_name(n) if n is not None and TYPES[n["type"]]["kind"] == "sub" else None

    def sub_status(self, uid):
        """Hoe subpatch-box uid zich verhoudt tot zijn bestand (zie subfiles.status), of None buiten een project."""
        n = self.graph.nodes.get(uid)
        if not self.sub_folder or n is None or TYPES[n["type"]]["kind"] != "sub":
            return None
        return subfiles.status(n, self.sub_folder)

    @_action
    def reload_sub(self, uid):
        """Alle boxen van deze subpatch krijgen de inhoud uit het bestand (Ctrl+Z zet terug)."""
        name = sub_name(self.graph.nodes[uid])
        if not self.sub_folder or not subfiles.load_one(self.root, self.sub_folder, name, copy_def):
            self.msg = f"geen bestand voor '{name}' in subpatchers"
            return False
        self.graph.prune_links()
        self.msg = f"'{name}' opnieuw geladen uit subpatchers"
        self.events.append(("structure",))
        return True

    def sub_to_file(self, uid):
        """Overschrijft het bestand van deze subpatch met de versie uit de patch."""
        name = sub_name(self.graph.nodes[uid])
        if not self.sub_folder or not subfiles.save_one(self.root, self.sub_folder, name):
            return False
        self.msg = f"'{name}' opgeslagen in subpatchers (bestand overschreven)"
        return True

    def patcher_names(self):
        """Alle namen van subpatches in de hele patch (ook geneste)."""
        return {a for _p, _g, n in walk_patchers(self.root) for a in n["args"] if isinstance(a, str)}

    def unique_patcher_name(self, stem="sub"):
        """Een naam voor een nieuw subpatch die nog niet bestaat: sub1, sub2, ..."""
        used, k = self.patcher_names(), 1
        while f"{stem}{k}" in used:
            k += 1
        return f"{stem}{k}"

    # ---- selecteren, schuiven, uitlijnen ---------------------------------------------------------
    def select_all(self):
        self.sel, self.sel_links = set(self.graph.nodes), set(self.graph.links)

    def bounds(self):
        """(links, boven, rechts, onder) van alle boxes, of None."""
        rs = [self.rect(u) for u in self.graph.nodes]
        if not rs:
            return None
        return (min(r[0] for r in rs), min(r[1] for r in rs), max(r[0] + r[2] for r in rs), max(r[1] + r[3] for r in rs))

    # ---- boxes overlappen nooit -------------------------------------------------------------
    def _move_by(self, uids, dx, dy):
        for u in uids:
            x, y = self.graph.nodes[u]["pos"]
            self.graph.nodes[u]["pos"] = (x + dx, y + dy)

    def overlapping(self, uids):
        """Raakt een van de boxes `uids` een box buiten de groep (binnen GAP)?"""
        mine = [self.rect(u) for u in uids if u in self.graph.nodes]
        others = [self.rect(u) for u in self.graph.nodes if u not in uids]
        return any(_overlap(a, b) for a in mine for b in others)

    def settle(self, uids):
        """Zet de groep `uids` (als geheel) op de dichtstbijzijnde plek waar hij geen andere box raakt, en haalt daarna
        boxes binnen de groep die elkaar raken uit elkaar. True als er iets verschoven is."""
        uids = {u for u in uids if u in self.graph.nodes}
        if not uids:
            return False
        off = free_offset([self.rect(u) for u in uids], [self.rect(u) for u in self.graph.nodes if u not in uids])
        moved = bool(off and off != (0, 0))
        if moved:
            self._move_by(uids, *off)
        if len(uids) == 1:
            return moved
        return self._untangle(uids, set(self.graph.nodes) - uids) or moved

    def _untangle(self, uids, fixed, gap=GAP):
        """Plaatst de boxes `uids` een voor een (van boven naar onder, links naar rechts) op de dichtstbijzijnde vrije
        plek naast `fixed` en de al geplaatste boxes; alleen boxes die dichter dan `gap` bij een andere liggen gaan
        (GAP ver) weg. True als er iets verschoven is."""
        placed = [self.rect(u) for u in fixed if u in self.graph.nodes]
        moved = False
        for u in sorted(uids, key=lambda u: (self.graph.nodes[u]["pos"][1], self.graph.nodes[u]["pos"][0], u)):
            r = self.rect(u)
            if any(_overlap(r, o, gap) for o in placed):
                off = free_offset([r], placed)
                if off:
                    self._move_by([u], *off)
                    r, moved = self.rect(u), True
            placed.append(r)
        return moved

    def _graph_paths(self):
        """Paden (lijst van patcher-uids) naar het hoofdpatch en alle subpatches."""
        out, todo = [], [[]]
        while todo:
            path = todo.pop()
            out.append(path)
            g = self.root
            for u in path:
                g = g.nodes[u]["sub"]
            todo.extend(path + [u] for u, n in sorted(g.nodes.items()) if n.get("sub") is not None)
        return out

    @_action
    def fix_overlaps(self):
        """Haalt overlappende boxes uit elkaar, in het hoofdpatch en alle subpatches (bij het laden; Ctrl+Z draait het
        terug). Het aantal verschoven boxes, of 0."""
        keep, n = self.path, 0
        try:
            for path in self._graph_paths():
                self.path = path
                before = {u: nd["pos"] for u, nd in self.graph.nodes.items()}
                self._untangle(set(self.graph.nodes), set(), gap=0)   # alleen boxes die echt overlappen
                n += sum(1 for u, nd in self.graph.nodes.items() if nd["pos"] != before[u])
        finally:
            self.path = keep
        if n:
            self.msg = f"{n} overlappende box(en) uit elkaar gezet (Ctrl+Z zet ze terug)"
        return n

    @_action
    def nudge(self, dx, dy):
        """De selectie een stukje verschuiven (pijltjestoetsen); niet als hij dan een andere box zou raken."""
        old = {u: self.graph.nodes[u]["pos"] for u in self.sel}
        for u in self.sel:
            x, y = self.graph.nodes[u]["pos"]
            self.graph.nodes[u]["pos"] = (max(0.0, x + dx), max(0.0, y + dy))
        if any(_overlap(self.rect(u), self.rect(v)) and not self._was_overlap(old, u, v)
               for u in self.sel for v in self.graph.nodes if v not in self.sel):
            for u, p in old.items():                                # zou een box gaan raken: niet verschuiven
                self.graph.nodes[u]["pos"] = p

    def _was_overlap(self, old, u, v):
        """Raakte box u (op zijn oude plek `old`) box v al voor het verschuiven? (dan mag hij weg schuiven)"""
        x, y, w, h = self.rect(u)
        ox, oy = old[u]
        return _overlap((ox, oy, w, h), self.rect(v))

    ALIGN_MODES = ("links", "rechts", "boven", "onder", "midden horizontaal", "midden verticaal",
                   "verdeel horizontaal", "verdeel verticaal")

    @_action
    def align(self, mode):
        """Uitlijnen (twee of meer boxes) of gelijkmatig verdelen (drie of meer) van de selectie."""
        us = [u for u in self.sel if u in self.graph.nodes]
        dist = mode.startswith("verdeel")
        if len(us) < (3 if dist else 2):
            self.msg = f"selecteer minstens {3 if dist else 2} boxes om te {'verdelen' if dist else 'uitlijnen'}"
            return False
        R = {u: self.rect(u) for u in us}

        def put(u, x=None, y=None):
            ox, oy = self.graph.nodes[u]["pos"]
            self.graph.nodes[u]["pos"] = (max(0.0, ox if x is None else x), max(0.0, oy if y is None else y))

        if mode == "links":
            m = min(R[u][0] for u in us); [put(u, x=m) for u in us]
        elif mode == "rechts":
            m = max(R[u][0] + R[u][2] for u in us); [put(u, x=m - R[u][2]) for u in us]
        elif mode == "boven":
            m = min(R[u][1] for u in us); [put(u, y=m) for u in us]
        elif mode == "onder":
            m = max(R[u][1] + R[u][3] for u in us); [put(u, y=m - R[u][3]) for u in us]
        elif mode == "midden horizontaal":                 # op een gemeenschappelijke verticale as
            m = (min(R[u][0] for u in us) + max(R[u][0] + R[u][2] for u in us)) / 2; [put(u, x=m - R[u][2] / 2) for u in us]
        elif mode == "midden verticaal":
            m = (min(R[u][1] for u in us) + max(R[u][1] + R[u][3] for u in us)) / 2; [put(u, y=m - R[u][3] / 2) for u in us]
        elif mode in ("verdeel horizontaal", "verdeel verticaal"):
            ax = 0 if mode == "verdeel horizontaal" else 1
            order = sorted(us, key=lambda u: (R[u][ax], u))
            size = lambda u: R[u][2 + ax]                  # noqa: E731
            lo, hi = R[order[0]][ax], R[order[-1]][ax] + size(order[-1])
            gap = (hi - lo - sum(size(u) for u in order)) / (len(order) - 1)
            pos = lo
            for u in order:
                put(u, x=pos) if ax == 0 else put(u, y=pos)
                pos += size(u) + gap
        else:
            return False
        self._untangle(set(us), set(self.graph.nodes) - set(us))   # uitgelijnde boxes die elkaar raken uit elkaar
        return True

    # ---- tekst bewerken -----------------------------------------------------------
    def new_box(self, x, y):
        if len(self.graph.nodes) >= canvas_base.MAX_NODES:
            self.msg = f"maximaal {canvas_base.MAX_NODES} nodes"
            return False
        link = self.sel_link if self.sel_link in self.graph.links else None
        if link:                                    # draad geselecteerd: de nieuwe box komt midden op die draad
            mx, my = _midpoint(self.link_points(link))
            x = mx - 10
            y = my - BOX_H / 2
        self.sel, self.sel_links, self.msg = set(), set(), ""
        self.edit = Edit(None, max(0.0, x), max(0.0, y), "", link)
        return True

    def edit_selected(self):
        """Enter of F2: de tekst van de enige geselecteerde box bewerken (bij een patcher de naam). True als dat lukt."""
        if self.edit is not None or self.drag or len(self.sel) != 1:
            return False
        uid = next(iter(self.sel))
        if uid not in self.graph.nodes:
            return False
        self.begin_edit(uid)
        return True

    def begin_edit(self, uid):
        x, y = self.graph.nodes[uid]["pos"]
        self.sel, self.msg = {uid}, ""
        self.edit = Edit(uid, x, y, self.text_of(uid))

    def _edit_new(self, ed, spec, args, sub):
        """commit_edit van een nieuwe box: maken (met de inhoud van een subpatch of expressie), eventueel in een draad."""
        uid = self.graph.add_node(spec["name"], args, (ed.x, ed.y))
        if sub is not None:
            if spec["kind"] == "sub":
                copy_def(sub, self.graph.nodes[uid])       # [naam]: zelfde inhoud; [naam code]: de inhoud uit de code
            else:
                self.graph.nodes[uid]["sub"] = sub
        self.sel = {uid}
        if ed.insert and ed.insert in self.graph.links:
            if self.pins(uid) and self.has_outlet(uid):
                self._insert(uid, ed.insert)
            else:
                self.msg = f"'{spec['name']}' heeft geen {'uitgang' if self.pins(uid) else 'ingang'}: niet in de draad geplaatst"
        self.events.append(("structure",))
        return uid

    def _edit_change(self, ed, spec, args, sub):
        """commit_edit van een bestaande box: type, argumenten of inhoud wijzigen (met het event voor de editor)."""
        node = self.graph.nodes[ed.uid]
        if spec.get("grid") and node.get("cells") and TYPES[node["type"]].get("grid"):   # row of col: elke cel blijft op zijn plek staan
            node["cells"] = renumber_cells(node["cells"], node, {"args": args})
        if spec.get("grid") and node.get("h") and TYPES[node["type"]].get("grid"):       # een naam erbij of weg: de cellen houden hun maat
            node["h"] += self.title_h({"args": args}) - self.title_h(node)
        if node.get("sub") is not None and spec["kind"] == "sub" and sub_name(node) != next(
                (a for a in args if isinstance(a, str)), None):
            self._renamed.append(tuple(self.path) + (ed.uid,))    # andere naam: zie _share
        if spec["kind"] in ("sub", "loop", "if") and (node.get("sub") is None or node["type"] == EXPR_ID):
            node["sub"] = new_sub(spec)                     # een box wordt een loop-box, if of patcher: eerst leeg
        if sub is not None and spec["kind"] == "sub":       # een box wordt een (andere) subpatch
            node["type"], node["args"] = spec["id"], args
            copy_def(sub, node)
            node.pop("val", None)
            self.graph.prune_links()
            self.events.append(("structure",))
        elif sub is not None:
            changed = node["type"] != spec["id"] or node["args"] != args
            node["type"], node["args"], node["sub"] = spec["id"], args, sub
            node.pop("val", None)
            if changed:
                self.graph.prune_links()                    # minder pinnen: die draden vervallen
                self.events.append(("structure",))
        elif node["type"] == EXPR_ID:                       # expressiebox wordt een gewone box
            if spec["kind"] not in ("sub", "loop", "if"):
                node.pop("sub", None)
            node["type"], node["args"] = spec["id"], args
            self.graph.prune_links()
            self.events.append(("structure",))
        elif node["type"] != spec["id"]:
            node["type"], node["args"] = spec["id"], args
            node.pop("val", None)
            if not spec.get("grid"):                        # (van de ene matrix naar de andere: MIDI-learn per cel blijft)
                node.pop("cells", None)
            if spec["kind"] != "sub":                       # (een subpatch die een if of loop wordt houdt zijn inhoud)
                node.pop("params", None)
                node.pop("synced", None)
                if spec["kind"] not in ("loop", "if"):
                    node.pop("sub", None)
            # draden naar ingangen die niet meer bestaan vervallen
            self.graph.prune_links()
            self.events.append(("structure",))
        elif node["args"] != args:
            node["args"] = args
            if self.graph.prune_links():                    # minder ingangen/uitgangen (bus.join, bus.split)
                self.events.append(("structure",))
            elif mc_role(TYPES[node["type"]]) or spec["kind"] in ("loop", "param") or self.loop_vars() \
                    or any(is_expr(a) for a in args):
                self.events.append(("structure",))          # kanaalaantal, nummers of een loop wijzigen het programma
            else:
                self.events.append(("param", ed.uid))

    def _rename_sub_value(self, uid, old_values, new_params):
        """Een waarde van de subpatch-box `uid` hernoemd (een weg, een nieuw): ook in de subpatch en bij zijn andere boxen."""
        gone, came = set(old_values) - set(new_params), set(new_params) - set(old_values)
        if len(gone) == 1 and len(came) == 1:             # een waarde van de subpatch-box hernoemd: ook in de subpatch
            o_, n_new = gone.pop(), came.pop()
            name, k_ = sub_name(self.graph.nodes[uid]), 0
            for _p, _g, m in walk_patchers(self.root):
                if sub_name(m) != name:
                    continue
                k_ += rename_name(m["sub"], o_, n_new) if not any(
                    TYPES[x["type"]]["kind"] == "param" and x["args"][:1] == [o_] for x in m["sub"].nodes.values()) else 0
                if m is self.graph.nodes[uid]:
                    continue
                if o_ in (m.get("params") or {}):           # de andere boxen van deze subpatch: zelfde nieuwe naam
                    m["params"] = {(n_new if k == o_ else k): v for k, v in m["params"].items()}
                else:                                       # die gebruikten de parameter van buiten: blijft zo
                    m["params"] = {**(m.get("params") or {}), n_new: {"expr": o_}}
            self.msg = f"'{o_}' heet nu '{n_new}' in subpatch {name}"
            self.events.append(("structure",))

    @_action
    def commit_edit(self, text):
        """Enter. True als het bewerken klaar is; False als de tekst ongeldig is (blijft open)."""
        ed = self.edit
        if ed is None:
            return True
        text = (text or "").strip()
        if not text:
            self.cancel_edit()
            return True
        try:
            named = self._sub_text(text, ed)
            spec, args = named[:2] if named else parse_box_text(text, self.names(text))
        except (BoxTextError, TextError) as e:
            self.msg = str(e.args[0]) if isinstance(e, TextError) else str(e)
            return False
        self.msg = ""
        before = self.graph.nodes.get(ed.uid) if ed.uid is not None else None
        old_param = before["args"][0] if before is not None and TYPES[before["type"]]["kind"] == "param" else None
        old_values = dict(before.get("params") or {}) if before is not None else {}
        old_sub = sub_name(before) if before is not None and TYPES[before["type"]]["kind"] == "sub" else None
        sub = expr_graph(args[0], self.names(args[0])) if spec["kind"] == "expr" else None   # de nodes van een expressiebox
        if named and named[2] is not None:
            sub = named[2]                                     # [naam code] of [naam]: de inhoud van de subpatch
        new_params = named[3] if named and len(named) > 3 else {}
        if ed.uid is None:
            uid = self._edit_new(ed, spec, args, sub)
        else:
            self._edit_change(ed, spec, args, sub)
        self.edit = None
        if spec["kind"] == "sub":                              # waarden van de subpatch-box ([echo time_ms=6])
            target = self.graph.nodes[uid if ed.uid is None else ed.uid]
            if (target.get("params") or {}) != new_params:
                if new_params:
                    target["params"] = new_params
                else:
                    target.pop("params", None)
                self.events.append(("structure",))
        if old_param is not None and spec["kind"] == "param" and args[0] != old_param:
            keep = {sub_name(m) for _p, _g, m in walk_patchers(self.root) if old_param in (m.get("params") or {})}
            n_ = rename_name(self.graph, old_param, args[0], keep)   # een parameter hernoemd: waar hij gebruikt wordt ook
            if n_:
                self.msg = f"'{old_param}' heet nu '{args[0]}' (ook op {n_} plek{'ken' if n_ > 1 else ''} waar hij gebruikt wordt)"
                self.events.append(("structure",))
        if spec["kind"] == "sub" and before is not None and old_values:
            self._rename_sub_value(ed.uid, old_values, new_params)
        if spec["kind"] == "sub" and (ed.uid is None or old_sub != args[0] or (named and named[2] is not None)):
            self._sync_mark(self.graph.nodes[uid if ed.uid is None else ed.uid])   # nieuw, hernoemd of andere inhoud
        if spec["kind"] == "port":
            number_ports(self.graph, deep=False)              # [in] zonder nummer: het eerste vrije
        self.settle({uid} if ed.uid is None else {ed.uid})   # een nieuwe of bredere box raakt geen andere box
        return True

    def _sync_mark(self, node):
        """Een (nieuwe of hernoemde) subpatch-box: dezelfde 'synced' als de andere boxen met die naam, of die van het bestand
        als de inhoud ermee gelijk is."""
        name = sub_name(node)
        other = next((m for _p, _g, m in walk_patchers(self.root) if m is not node and sub_name(m) == name
                      and TYPES[m["type"]]["kind"] == "sub"), None)
        if other is not None and other.get("synced"):
            node["synced"] = other["synced"]
            return
        node.pop("synced", None)
        fg = subfiles.read(self.sub_folder, name) if self.sub_folder else None
        if fg is not None and subfiles.content_hash(fg) == subfiles.content_hash(node["sub"]):
            node["synced"] = subfiles.content_hash(fg)

    def _sub_text(self, text, ed):
        """[naam] en [naam code] voor subpatches, of None (dan is het een gewone box). Geeft (spec, args, inhoud): inhoud is
        de graph van een bestaande subpatch met die naam, de inhoud uit de code, of None (alleen hernoemen). Gooit
        BoxTextError. Een bestaande nodenaam ([clip 0 1]) is altijd de node."""
        word = text.split()[0]
        rest = text[len(word):].strip()
        if word.isidentifier() and legacy_only(word) and (word in self.patcher_names() or self.sub_folder
                                                          and subfiles.read(self.sub_folder, word) is not None):
            pass                                              # oude nodenaam (metro), maar er is een subpatch metro: die wint
        elif not word.isidentifier() or LOOKUP.get(word.lower()) is not None or word.lower() in ("sub", "in", "out", "for", "loop") \
                or rest.startswith("=") and not rest.startswith("=="):
            return None                                       # een node, of code (x = ...): geen subpatch
        subs = {}
        for _p, _g, m in walk_patchers(self.root):
            subs.setdefault(sub_name(m), m)
        node = self.graph.nodes.get(ed.uid) if ed.uid is not None else None
        is_sub = node is not None and TYPES[node["type"]]["kind"] == "sub"
        pairs = self._param_pairs(rest)
        if pairs is not None:                                           # [echo time_ms=6 fb=0.5]
            if word not in subs and not is_sub:
                raise BoxTextError(f"'{word}' bestaat niet: maak eerst de subpatch (sub {word}, of {word} met code)")
            same = is_sub and sub_name(node) == word
            return LOOKUP["patcher"], [word], (None if same or word not in subs else subs[word]["sub"]), pairs
        value = self._param_value(rest)
        if value is not None:                                           # [fb 0.5]: een parameter
            if word in subs or self.sub_folder and subfiles.read(self.sub_folder, word) is not None:
                raise BoxTextError(f"'{word}' is al een subpatch: kies een andere naam voor de parameter")
            mine = node is not None and TYPES[node["type"]]["kind"] == "param" and node["args"][:1] == [word]
            if not mine and any(TYPES[n["type"]]["kind"] == "param" and n["args"][:1] == [word] for n in self.graph.nodes.values()):
                raise BoxTextError(f"parameter '{word}' bestaat hier al")
            return PARAM, [word, value], None
        if not rest and word not in subs and not is_sub and self.sub_folder:
            fg = subfiles.read(self.sub_folder, word)            # [naam] van een subpatch die als bestand in het project staat
            if fg is not None:
                return LOOKUP["patcher"], [word], fg
        if not rest:
            if is_sub and sub_name(node) == word:
                return LOOKUP["patcher"], list(node["args"]), None      # niets veranderd
            if word in subs:
                return LOOKUP["patcher"], [word], subs[word]["sub"]     # nog een box van die subpatch
            if is_sub:
                return LOOKUP["patcher"], [word], None                  # hernoemen
            try:
                parse_box_text(text, self.names(text))
            except BoxTextError as e:                                   # onbekende naam: de gewone melding (met suggestie)
                raise BoxTextError(f"{e}; een nieuwe subpatch: sub {word}")
            return None
        if word in subs:
            raise BoxTextError(f"'{word}' bestaat al: typ {word} voor nog een box van deze subpatch, of kies een andere naam")
        if self.sub_folder and subfiles.read(self.sub_folder, word) is not None:
            raise BoxTextError(f"'{word}' bestaat al als bestand in subpatchers: typ {word} om hem te gebruiken, of kies een andere naam")
        try:
            sp = box_from_text(rest, self.names(rest, True))[0] if ("(" in rest or "\n" in rest) else parse_box_text(rest, self.names(rest, True))[0]
        except (BoxTextError, TextError):
            sp = None
        return LOOKUP["patcher"], [word], code_subpatch(rest, self.names(rest, True))

    @staticmethod
    def _param_value(rest):
        """De waarde van [naam waarde] als het een parameter is (getallen, namen die geen node zijn, + - * / % en haakjes;
        samplerate en blocksize mogen), anders None."""
        t = re.sub(r"(?<=\d),(?=\d)", ".", rest.strip())                # decimale komma
        if not t or "\n" in t:
            return None
        try:
            tree = ast.parse(t, mode="eval")
        except SyntaxError:
            return None
        ok = (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div,
              ast.Mod, ast.FloorDiv, ast.USub, ast.UAdd)
        for x in ast.walk(tree):
            if not isinstance(x, ok) or isinstance(x, ast.Constant) and not isinstance(x.value, (int, float)):
                return None
            if isinstance(x, ast.Name) and x.id not in SYSTEM_CONSTS and LOOKUP.get(x.id.lower()) is not None:
                return None                                             # een node: code, geen parameter
        try:
            return float(t)
        except ValueError:
            return {"expr": t.replace(" ", "")}

    def _param_pairs(self, rest):
        """{naam: waarde} voor 'time_ms=6 fb=0.5' (de waarden van een subpatch-box), anders None."""
        parts = re.split(r"([A-Za-z_]\w*)\s*=(?!=)", rest)
        if len(parts) < 3 or parts[0].strip():
            return None
        out = {}
        for k, v in zip(parts[1::2], parts[2::2]):
            val = self._param_value(v)
            if val is None or k in out:
                return None
            out[k] = val
        return out

    @_action
    def set_args(self, uid, args, learn=None):
        """Argumenten van een bestaande box vervangen (bijv. na MIDI-learn), met dezelfde gevolgen als een tekstwijziging.
        `learn` ({'kind', 'ch', 'num'}) markeert de box als gekoppeld via MIDI-learn (in dezelfde ongedaan-maakstap)."""
        node = self.graph.nodes[uid]
        args = list(args)
        if learn is not None:
            node["learn"] = dict(learn)
        if node["args"] == args:
            return
        node["args"] = args
        if self.graph.prune_links() or mc_role(TYPES[node["type"]]):
            self.events.append(("structure",))
        else:
            self.events.append(("param", uid))

    @_action
    def set_learn(self, uid, learn):
        """MIDI-learn van een bedieningsbox (of een cel van een matrix) zetten ({'kind', 'ch', 'num'}) of loskoppelen (None)."""
        node = self.node(uid)
        if node.get("learn") == learn:
            return
        if learn is None:
            node.pop("learn", None)
        else:
            node["learn"] = dict(learn)
        self.events.append(("structure",))
        self.settle({self.top(uid)})                           # de box wordt groter (kanaal en nummer erin): raakt niets

    @_action
    def clear_learn(self, uids):
        """De MIDI-learn van meerdere boxen loskoppelen, in een ongedaan-maakstap."""
        for u in uids:
            if self.node(u).pop("learn", None) is not None:
                self.events.append(("structure",))

    def cancel_edit(self):
        self.edit = None

    def finish_edit(self, text):
        """Klik buiten de box: geldige tekst wordt toegepast, ongeldige tekst vervalt."""
        if self.edit is not None and not self.commit_edit(text):
            self.cancel_edit()
