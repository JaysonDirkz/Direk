"""Canvas-deel: de muis (klikken, slepen, draden trekken en herverbinden, loslaten)."""
import math

from compiler import TYPES
import canvas_base
from canvas_base import CLICK_SLOP, GRAB, RESIZE_SNAP, SNAP, SNAP_D, SNAP_PIN, SQUARE, WIDGET_SIZE


class CanvasMouse:
    """Canvas-deel: de muis. Zie canvas.py."""

    # ---- muis -------------------------------------------------------------------
    def mouse_down(self, px, py, shift=False, double=False, alt=False, ctrl=False):
        if self.edit is not None:
            return                      # de GUI rondt eerst het bewerken af
        if self.hanging:                # de tweede klik van klik - beweeg - klik: hier komt de draad
            return self.drop_wire(px, py)
        self.typing = None              # een klik annuleert het typen in een getalbox
        self.msg = ""
        self._begin()
        old_links = set(self.sel_links)
        self.sel_links = set()
        grab = self._grab_end(old_links, px, py)
        if grab:                                    # een geselecteerde draad bij zijn uiteinde pakken: herverbinden
            self.drag = grab
            return
        h = self.hit(px, py)
        if h is None:
            if not shift:
                self.sel.clear()
            elif old_links:
                self.sel_links = old_links           # Shift: de selectie uitbreiden
            self.drag = {"kind": "rubber", "start": (px, py), "cur": (px, py), "base": set(self.sel), "base_links": set(self.sel_links)}
            return
        kind, a, slot = h
        if kind != "link" and isinstance(a, tuple): # een onderdeel: de cel van een matrix, of bediening van een subpatch
            if not ctrl and not (shift and kind != "value"):
                return self._item_down(kind, a, px, py, shift)
            kind, a = "box", a[0]                   # Ctrl of Shift: de box zelf (openen, verslepen, bij de selectie)
        self.focus = None
        if ctrl and kind in ("slider", "value", "press") or shift and kind == "press":    # Ctrl: de bediening zelf verslepen in plaats van bedienen (Shift op een momentary: kiezen)
            kind, ctrl = "box", False
        if kind == "link":
            self.sel = set()
            self.sel_links = ({a} | old_links) if shift else {a}
        elif kind == "outlet":
            self.drag = {"kind": "link", "src": a, "outlet": slot, "cur": (px, py), "start": (px, py)}
        elif kind == "inlet":           # ook van een ingang naar een uitgang slepen maakt een draad
            self.sel = {a}
            cur = [l for l in self.graph.links if l[1] == a and l[2] == slot]
            if alt and cur:             # Alt: de bestaande draad van deze ingang pakken en elders aansluiten
                self.drag = self._start_rewire([cur[0]], "inlet", (px, py))
            else:
                self.drag = {"kind": "link", "dst": a, "slot": slot, "cur": (px, py), "start": (px, py)}
        elif kind == "resize":          # rand van een box: breder (of bij schuif/getalbox ook hoger) maken
            self.sel = {a}
            x, y, w, h = self.rect(a)
            self.drag = {"kind": "resize", "uid": a, "mode": slot, "start": (px, py), "w0": w, "h0": h}
            if self.widget(a) in SQUARE:
                self.drag["w0"] = self.square_size(a)
        elif kind == "slider":          # schuifbaan: de waarde volgt de muis
            self.sel = {a}
            self.drag = {"kind": "slider", "uid": a}
            self.set_slider_at(a, px, py)
        elif kind == "press":           # momentary: ingedrukt zolang je de muisknop vasthoudt
            self.sel = {a}
            self.press(a)
        elif kind == "value" and not double:   # knob/getalbox: verticaal slepen verandert de stand
            self.sel = {a}
            self.start_value(a, px, py, shift)
        else:                           # box of inlet-zone: selecteren en verslepen, dubbelklik = bewerken
            if ctrl and not shift and TYPES[self.graph.nodes[a]["type"]]["kind"] in ("sub", "loop", "if"):
                self.enter(a)                            # Ctrl+klik op een patcher opent hem ook
                return
            if double:
                self.begin_edit(a)                       # bij een patcher: de naam bewerken (openen doet Ctrl+klik)
                return
            toggle = None
            if shift:
                if a in self.sel:
                    toggle = a          # Shift+klik haalt hem pas uit de selectie als je niet gesleept hebt
                else:
                    self.sel = self.sel | {a}
            elif a not in self.sel:
                self.sel = {a}
            # Alt+slepen kopieert de selectie (of alleen deze box), maar pas als je echt sleept: zie mouse_move
            self.drag = {"kind": "move", "start": (px, py), "toggle": toggle, "click": a if not shift and not alt else None,
                         "orig": {u: tuple(self.graph.nodes[u]["pos"]) for u in self.sel}, "alt": alt}

    # ---- een draad die zonder muisknop aan de muis hangt (klik - beweeg - klik) -----------------
    @property
    def hanging(self):
        return bool(self.drag and self.drag.get("hang"))

    def drop_wire(self, px, py):
        """De klik die een hangende draad aansluit. Op de plek waar hij begon: toch niet."""
        x, y = self.drag["start"]
        if math.hypot(px - x, py - y) <= CLICK_SLOP:
            return self.cancel_wire()
        self._finish_wire(px, py)

    def cancel_wire(self):
        """Een hangende draad vervalt; was hij losgehaald, dan komt hij terug."""
        if self.hanging:
            self._finish_wire(None, None)

    def _finish_wire(self, px, py):
        back = bool(self.drag.get("rewire"))
        try:
            self._mouse_up(px, py)
        finally:
            self._end()
        if back and ("structure",) not in self.events:      # er kan ondertussen iets verstuurd zijn, zonder deze draad
            self.events.append(("structure",))

    def _item_down(self, kind, p, px, py, shift):
        """Muisknop op een onderdeel van een box: meteen bedienen; de box wordt de selectie."""
        self.sel, self.focus = {p[0]}, p
        if kind == "press":                         # toggle, trigger: reageert op het indrukken (hier valt niets te verslepen)
            self.press(p) if self.widget(p) == "momentary" else self.click_widget(p)
        elif kind == "slider":
            self.drag = {"kind": "slider", "uid": p}
            self.set_slider_at(p, px, py)
        else:
            self.start_value(p, px, py, shift)

    def _start_rewire(self, links, end, cur):
        """Haalt de draden los aan het ene uiteinde ('inlet' = de ingangskant komt los) en laat ze aan de muis hangen;
        de eerste draad is die je pakte. Loslaten op een ingang/uitgang sluit ze daar aan, loslaten op niets zet ze terug."""
        origs = []
        for link in links:
            src, dst, slot = link
            origs.append((src, dst, slot, self.graph.outlet_of(link), link in self.graph.fixed_delays,
                          link in self.graph.block_delays))
            self.graph.disconnect(*link)
        o = origs[0]
        if end == "inlet":
            return {"kind": "link", "src": o[0], "outlet": o[3], "cur": cur, "start": cur, "rewire": origs,
                    "ends": [("out", r[0], r[3]) for r in origs]}
        return {"kind": "link", "dst": o[1], "slot": o[2], "cur": cur, "start": cur, "rewire": origs,
                "ends": [("in", r[1], r[2]) for r in origs]}

    def wire_handles(self):
        """De handvatten van de geselecteerde draden: [(punt, draad, 'inlet'|'outlet')]. Pak er een met de muis om die
        kant van alle geselecteerde draden ergens anders aan te sluiten."""
        out = []
        for link in sorted(self.sel_links):
            if link in self.graph.links and link[0] != link[1]:
                out.append((self.outlet_anchor(link[0], self.graph.outlet_of(link)), link, "outlet"))
                out.append((self.inlet_anchor(link[1], link[2]), link, "inlet"))
        return out

    def _grab_end(self, links, px, py):
        """Klik op een handvat van een geselecteerde draad: die kant van alle geselecteerde draden komt los."""
        self.sel_links = set(links)
        hs = [(math.hypot(px - p[0], py - p[1]), link, end) for p, link, end in self.wire_handles()]
        self.sel_links = set()
        if not hs:
            return None
        dist, link, end = min(hs)
        if dist > GRAB:
            return None
        group = [link] + sorted(l for l in links if l != link and l in self.graph.links and l[0] != l[1])
        self.sel = set()
        return self._start_rewire(group, "inlet" if end == "inlet" else "outlet", (px, py))

    def _copy_while_dragging(self, d):
        """Alt+slepen (Alt voor of tijdens het slepen ingedrukt): de originelen gaan terug naar hun plek en een kopie hangt
        aan de muis. Past de kopie niet meer, dan stopt het slepen en blijft alles staan."""
        uids = {u for u in d["orig"] if u in self.graph.nodes}
        d["copied"] = True                        # ook als het niet lukt: niet elke muisbeweging opnieuw proberen
        if not uids:
            return
        if len(self.graph.nodes) + len(uids) > canvas_base.MAX_NODES:
            for u in uids:
                self.graph.nodes[u]["pos"] = d["orig"][u]
            self.msg = f"niet gekopieerd: maximaal {canvas_base.MAX_NODES} nodes"
            self.drag = None
            return
        for u in uids:
            self.graph.nodes[u]["pos"] = d["orig"][u]
        self.sel = set(self._instantiate(self._snapshot(uids), 0, 0))
        d["orig"] = {u: tuple(self.graph.nodes[u]["pos"]) for u in self.sel}
        d["click"] = d["toggle"] = None
        self.events.append(("structure",))

    def mouse_move(self, px, py, shift=False, alt=False):
        d = self.drag
        if not d:
            return
        if d["kind"] == "link" and math.hypot(px - d["start"][0], py - d["start"][1]) > CLICK_SLOP:
            d["moved"] = True
        if d["kind"] == "resize":
            n, (mw, mh) = self.graph.nodes[d["uid"]], self.min_size(d["uid"])
            if "touching" not in d:
                d["touching"] = self.overlapping({d["uid"]})        # raakte hij al iets (oude patch)? dan niet tegenhouden
            prev = (n.get("w"), n.get("h"))
            if self.is_grid(d["uid"]):
                self.grid_resize(d["uid"], *(s + m if k in d["mode"] else None for k, s, m in (
                    ("w", d["w0"], px - d["start"][0]), ("h", d["h0"], py - d["start"][1]))))
            elif self.widget(d["uid"]) in SQUARE:                     # blijft vierkant: de grootste verplaatsing telt
                move = [v for k, v in (("w", px - d["start"][0]), ("h", py - d["start"][1])) if k in d["mode"]]
                n["w"] = n["h"] = max(WIDGET_SIZE[self.widget(d["uid"])][1][0], d["w0"] + max(move, key=abs))
            elif "w" in d["mode"]:
                n["w"] = max(mw, d["w0"] + px - d["start"][0])
                if self.wraps(d["uid"]) and abs(n["w"] - self.natural_width(d["uid"])) <= RESIZE_SNAP:
                    n["w"] = None                                   # weer zijn gewone breedte: volgt de tekst
            if "h" in d["mode"] and self.widget(d["uid"]) not in SQUARE and not self.is_grid(d["uid"]):
                mh = self.min_size(d["uid"])[1]                      # (een smallere tekstbox heeft meer regels)
                n["h"] = max(mh, d["h0"] + py - d["start"][1])
                if self.wraps(d["uid"]) and n["h"] - mh <= RESIZE_SNAP:
                    n["h"] = None
            if not d["touching"] and self.overlapping({d["uid"]}):
                n["w"], n["h"] = prev                               # schalen stopt tegen een andere box
            for k in ("w", "h"):
                if n.get(k) is None:
                    n.pop(k, None)
            return
        if shift:
            d["shift_seen"] = True      # Shift tijdens het slepen telt ook als je hem bij het loslaten net niet meer vasthoudt
        if d["kind"] == "slider":
            self.set_slider_at(d["uid"], px, py)
        elif d["kind"] == "value":
            self.drag_value(d, py, shift)
        elif d["kind"] == "move":
            dx, dy = px - d["start"][0], py - d["start"][1]
            if (alt or d.get("alt")) and (dx or dy) and not d.get("copied") and not d.get("detached"):
                self._copy_while_dragging(d)
                if self.drag is None:
                    return
            if dx or dy:
                d["moved"] = True
                dx, dy, d["guides"] = self._snap_move(d["orig"], dx, dy)
            for u, (ox, oy) in d["orig"].items():
                if u in self.graph.nodes:
                    self.graph.nodes[u]["pos"] = (max(0.0, ox + dx), max(0.0, oy + dy))
            if (shift or d.get("shift_seen")) and d.get("moved") and not d.get("detached"):
                d["detached"] = True              # Shift: de box(en) laten meteen los, de draad loopt direct door
                d["bridged"] = self.bridge_out(set(d["orig"]))
                self.events.append(("structure",))
        elif d["kind"] == "link":
            d["cur"] = (px, py)
        elif d["kind"] == "rubber":
            d["cur"] = (px, py)
            lx, hx = sorted((d["start"][0], px))
            ly, hy = sorted((d["start"][1], py))
            self.sel, self.sel_links = set(d["base"]), set(d["base_links"])
            if not alt:                                # de boxes die hij raakt
                for uid in self.graph.nodes:
                    x, y, w, h = self.rect(uid)
                    if x <= hx and x + w >= lx and y <= hy and y + h >= ly:
                        self.sel.add(uid)
            if alt or not self.sel:                    # geen box in de selectie, of met Alt (ook pas tijdens het slepen): de draden erdoor
                box = (lx, ly, hx - lx, hy - ly)
                self.sel_links |= {l for l, pts in self.routes().items() if self._crosses(l, box, pts)}

    def _pins(self, u, at=None):
        """In- en uitgangen van box u als [(x, y, 'in'|'out', nummer)], met de box op `at` (x, y) als dat gegeven is."""
        x, y, w, h = self.rect(u)
        ax, ay = at if at is not None else (x, y)
        out = [(ax + self.pin_pos(u, "in", k)[0] - x, ay + self.pin_pos(u, "in", k)[1] - y, "in", k) for k in self.pins(u)]
        out += [(ax + self.pin_pos(u, "out", j)[0] - x, ay + self.pin_pos(u, "out", j)[1] - y, "out", j) for j in range(self.n_outlets(u))]
        return out

    def _snap_move(self, orig, dx, dy):
        """Slepen van een groep: schuift (dx, dy) zo dat in- en uitgangen uitlijnen. Eerst een draad tussen de groep en
        een andere box (binnen SNAP_PIN): dan loopt hij recht omlaag; anders randen, middens en in-/uitgangen van
        omringende boxes (binnen SNAP_D). Geeft (dx, dy, geleiders); een geleider is ('v', x, van, tot) of ('h', y, van, tot)."""
        mine = [(ox, oy) + self.rect(u)[2:] for u, (ox, oy) in orig.items() if u in self.graph.nodes]
        g, was = self.graph, self._still                      # de andere boxes staan stil zolang je sleept: een keer uitrekenen
        if was[0] is not orig or was[1] != (len(g.nodes), len(g.links)):
            still = [u for u in g.nodes if u not in orig]
            self._still = was = (orig, (len(g.nodes), len(g.links)), [self.rect(u) for u in still],
                                 [p for u in still if not self.flipped(u) for p in self._pins(u)])
        others, other_pins = was[2:]
        if not mine or not others:
            return dx, dy, []
        my_pins = {u: self._pins(u, (ox + dx, oy + dy)) for u, (ox, oy) in orig.items() if u in self.graph.nodes}
        pairs, rows = [], []                                  # (van mij, van de andere kant): x, en y tussen twee gedraaide boxes
        for link in self.graph.links:
            s_, d_, slot = link
            if s_ in my_pins and d_ not in orig and d_ in self.graph.nodes:
                mp = next(p for p in my_pins[s_] if p[2] == "out" and p[3] == self.graph.outlet_of(link))
                op = self.inlet_anchor(d_, slot)
            elif d_ in my_pins and s_ not in orig and s_ in self.graph.nodes:
                mp = next((p for p in my_pins[d_] if p[2] == "in" and p[3] == slot), None)
                op = self.outlet_anchor(s_, self.graph.outlet_of(link))
                if mp is None:
                    continue
            else:
                continue
            if self.flipped(s_) and self.flipped(d_):
                rows.append((mp[1], op[1]))
            elif not self.flipped(s_) and not self.flipped(d_):
                pairs.append((mp[0], op[0]))
        pin_sx, pin_sy = (min((o - m for m, o in ps if abs(o - m) <= SNAP_PIN), key=abs, default=None) for ps in (pairs, rows))
        gx0, gy0 = min(m[0] for m in mine) + dx, min(m[1] for m in mine) + dy
        gx1, gy1 = max(m[0] + m[2] for m in mine) + dx, max(m[1] + m[3] for m in mine) + dy

        def best(vals, cands):
            b = None
            for v in vals:
                for c in cands:
                    if abs(c - v) <= SNAP_D and (b is None or abs(c - v) < abs(b)):
                        b = c - v
            return b or 0.0 if b is not None else None
        if pin_sx is not None:
            sx = pin_sx
        else:
            ex = best((gx0, (gx0 + gx1) / 2, gx1), [c for r in others for c in (r[0], r[0] + r[2] / 2, r[0] + r[2])])
            px_ = best([p[0] for u, ps in my_pins.items() if not self.flipped(u) for p in ps], [p[0] for p in other_pins])   # pin op pin
            sx = min((v for v in (ex, px_) if v is not None), key=abs, default=None)
        sy = pin_sy if pin_sy is not None else best((gy0, (gy0 + gy1) / 2, gy1), [c for r in others for c in (r[1], r[1] + r[3] / 2, r[1] + r[3])])
        if sx is not None: dx += sx; gx0 += sx; gx1 += sx
        if sy is not None: dy += sy; gy0 += sy; gy1 += sy
        guides = []
        for orient, mine_v, get in (("v", (gx0, (gx0 + gx1) / 2, gx1), lambda r: ((r[0], r[0] + r[2] / 2, r[0] + r[2]), r[1], r[1] + r[3])),
                                    ("h", (gy0, (gy0 + gy1) / 2, gy1), lambda r: ((r[1], r[1] + r[3] / 2, r[1] + r[3]), r[0], r[0] + r[2]))):
            if (sx if orient == "v" else sy) is None:
                continue
            for v in mine_v:
                hits = [r for r in others if any(abs(c - v) < 0.5 for c in get(r)[0])]
                if hits:
                    a = min([get(r)[1] for r in hits] + [gy0 if orient == "v" else gx0])
                    b = max([get(r)[2] for r in hits] + [gy1 if orient == "v" else gx1])
                    guides.append((orient, v, a, b))
        if sx is not None:                                    # in- en uitgangen die nu precies boven elkaar liggen
            for ps in (ps for u, ps in my_pins.items() if not self.flipped(u)):
                for mx_, my_, _, _ in ps:
                    for ox_, oy_, _, _ in other_pins:
                        if abs(ox_ - (mx_ + sx)) < 0.5:
                            guides.append(("v", ox_, min(oy_, my_ + (sy or 0)), max(oy_, my_ + (sy or 0))))
        return dx, dy, guides

    @property
    def guides(self):
        d = self.drag
        return list(d.get("guides", [])) if d and d["kind"] == "move" else []

    def snap_outlet(self, px, py):
        """Dichtstbijzijnde uitgang binnen SNAP pixels: (uid, uitgangsnummer) of None."""
        best = None
        for uid in self.graph.nodes:
            for j in range(self.n_outlets(uid)):
                ax, ay = self.outlet_anchor(uid, j)
                dist = math.hypot(px - ax, py - ay)
                if dist <= SNAP and (best is None or dist < best[0]):
                    best = (dist, uid, j)
        return best[1:] if best else None

    def snap_inlet(self, px, py):
        """Dichtstbijzijnde ingang binnen SNAP pixels: (uid, slot) of None."""
        best = None
        for uid in self.graph.nodes:
            for s in self.pins(uid):
                ax, ay = self.inlet_anchor(uid, s)
                dist = math.hypot(px - ax, py - ay)
                if dist <= SNAP and (best is None or dist < best[0]):
                    best = (dist, uid, s)
        return best[1:] if best else None

    def mouse_up(self, px, py, shift=False):
        d = self.drag
        if d and d["kind"] == "link" and not d.get("moved") and math.hypot(px - d["start"][0], py - d["start"][1]) <= CLICK_SLOP:
            d["hang"] = True                                # geklikt, niet gesleept: de draad blijft aan de muis tot de volgende klik
            return
        try:
            self._mouse_up(px, py, shift)
        finally:
            self._end()

    def _mouse_up(self, px, py, shift=False):
        """px None: nergens loslaten (cancel_wire)."""
        d, self.drag = self.drag, None
        try:
            if px is None:
                pass
            elif d and d.get("rewire"):
                self._finish_rewire(d, px, py)
            else:
                self._finish_drag(d, px, py, shift)
        finally:
            rw = d.get("rewire") if d else None
            if rw:
                placed = d.get("placed", set())
                for k, (s0, d0, slot0, out0, delayed, blk) in enumerate(rw):
                    if k in placed or any(l[1] == d0 and l[2] == slot0 for l in self.graph.links):
                        continue                                # aangesloten, of zijn oude ingang is al bezet
                    self.graph.connect(s0, d0, slot0, out0)     # niet opnieuw aangesloten: de draad terugzetten
                    if delayed:
                        self.graph.fixed_delays.add((s0, d0, slot0))
                    if blk:
                        self.graph.block_delays.add((s0, d0, slot0))
                if placed:
                    self.events.append(("structure",))
                    new = d.get("new", set())
                    self.sel_links = {l for l in new if l in self.graph.links}

    def _drop_outlet(self, px, py):
        """De uitgang waar een losgelaten draad op valt: (box, uitgang) of None. Eerst snappen; anders een uitgang onder de
        muis, of een box (dan zijn uitgang het dichtst bij de muis)."""
        snap = self.snap_outlet(px, py)
        if snap is None:
            h = self.hit(px, py)
            if h and h[0] in ("outlet", "box") and self.has_outlet(h[1]):
                snap = (h[1], h[2] if h[0] == "outlet" else min(
                    range(self.n_outlets(h[1])), key=lambda j: self.pin_dist(h[1], "out", j, px, py)))
        return snap

    def _finish_rewire(self, d, px, py):
        """Loslaten tijdens herverbinden: de losse kant van elke draad gaat naar de plek onder de muis. Een uitgang krijgt
        alle draden; bij ingangen krijgt elke draad zijn eigen ingang, van links naar rechts vanaf de aangewezen ingang
        (op volgorde van hun bron). Wat niet past gaat terug."""
        rw, placed, new = d["rewire"], set(), set()
        if "dst" in d:                                            # de uitgangskant is los: een nieuwe bron
            snap = self._drop_outlet(px, py)
            if snap:
                src, out = snap
                for k, r in enumerate(rw):
                    self.graph.connect(src, r[1], r[2], out)
                    placed.add(k)
                    new.add((src, r[1], r[2]))
        else:                                                     # de ingangskant is los: een nieuw doel
            snap = self.snap_inlet(px, py)
            if snap:
                dst, slot0 = snap
            else:
                h = self.hit(px, py)
                if not (h and h[0] in ("inlet", "box")):
                    return
                dst = h[1]
                pins = self.pins(dst)
                if not pins:
                    self.msg = f"'{self.text_of(dst)}' heeft geen ingang"
                    return
                slot0 = h[2] if h[0] == "inlet" else min(pins, key=lambda s: self.pin_dist(dst, "in", s, px, py))
            pins = self.pins(dst)
            after = [p for p in pins if p >= slot0]              # de draden gaan naar de pinnen vanaf slot0
            order = sorted(range(len(rw)), key=lambda k: (self.outlet_anchor(rw[k][0], rw[k][3])[0], k))
            for i, k in enumerate(order):
                if i >= len(after):
                    self.msg = f"'{self.text_of(dst)}' heeft maar {len(pins)} ingang(en): {len(rw) - i} draad/draden terug"
                    break
                r = rw[k]
                self.graph.connect(r[0], dst, after[i], r[3])
                placed.add(k)
                new.add((r[0], dst, after[i]))
        d["placed"], d["new"] = placed, new

    def _finish_drag(self, d, px, py, shift=False):
        if d and d["kind"] == "link" and "dst" in d:
            snap = self._drop_outlet(px, py)
            if snap:
                src, out = snap
                if (src, d["dst"], d["slot"]) not in self.graph.links or self.graph.outlet_of((src, d["dst"], d["slot"])) != out:
                    self.graph.connect(src, d["dst"], d["slot"], out)
                    self.events.append(("structure",))
        elif d and d["kind"] == "link":
            snap = self.snap_inlet(px, py)
            if snap:
                self._connect(d["src"], snap[0], ("inlet", snap[0], snap[1]), px, py, d.get("outlet", 0))
            else:
                h = self.hit(px, py)
                if h and h[0] in ("inlet", "box"):
                    self._connect(d["src"], h[1], h, px, py, d.get("outlet", 0))
        elif d and d["kind"] == "slider":
            self.set_slider_at(d["uid"], px, py)
        elif d and d["kind"] == "press":
            self.drag = d
            self.let_go()
            self.drag = None
        elif d and d["kind"] == "move" and not d.get("moved") and d.get("click") is not None \
                and self.widget(d["click"]) in ("toggle", "trigger") and d["click"] in self.graph.nodes:
            self.click_widget(d["click"])             # klikken zonder slepen bedient de toggle of trigger
        elif d and d["kind"] == "move" and not d.get("moved") and d.get("toggle") is not None:
            self.sel ^= {d["toggle"]}
        elif d and d["kind"] == "move" and (shift or d.get("shift_seen")) and d.get("moved"):
            uids = set(d["orig"])
            n = d.get("bridged", 0)
            if not d.get("detached"):                       # Shift pas bij het loslaten ingedrukt: nu alsnog uit de draad halen
                before = list(self.graph.links)
                n = self.bridge_out(uids)
                if self.graph.links != before:
                    self.events.append(("structure",))
            placed = self.insert_into_links(uids)           # en zo nodig in een andere draad plaatsen
            if n and not placed:
                self.msg = f"{n} draad/draden doorverbonden"
        if d and d["kind"] == "move" and d.get("moved"):
            self.settle(set(d["orig"]))                     # niet op een andere box: naar de dichtstbijzijnde vrije plek

    def _connect(self, src, dst, hit, px, py, outlet=0):
        pins = self.pins(dst)
        if not pins:
            self.msg = f"'{self.text_of(dst)}' heeft geen ingang"
            return
        slot = hit[2] if hit[0] == "inlet" else min(
            pins, key=lambda s: self.pin_dist(dst, "in", s, px, py))
        if (src, dst, slot) not in self.graph.links or self.graph.outlet_of((src, dst, slot)) != outlet:
            self.graph.connect(src, dst, slot, outlet)  # lussen en zelfverbindingen zijn feedback en mogen
            self.events.append(("structure",))
