"""Canvas-deel: bediening in een box: de cellen van een matrix (knobs 3 4) en de bedieningsboxen van een subpatch, die ook in de
box van dat subpatch te zien en te bedienen zijn.

Zo'n onderdeel heeft een pad: (box, onderdeel, ...), met de nummers van de boxen in elkaar en als laatste bij een matrix het nummer
van de cel (vanaf 0). De functies van Canvas die over bediening gaan (widget, rect, set_value, ...) nemen een nummer of zo'n pad."""
from compiler import FLAT_BASE, LOOP_MUL, SYSTEM_CONSTS, TYPES, arg_value, grid_cell, grid_index, grid_place, grid_shape, grid_words, is_expr, is_level
from nodespec import GraphError, is_stepped
from patchpack import with_params
from canvas_base import _HITS, CELL_GAP, CELL_PAD, CELL_SIZE, GRID_TITLE_CHAR_W, GRID_TITLE_H, PANEL_GAP, PANEL_KINDS, SQUARE, box_height, box_width, memo


def squeeze(spans, gap=PANEL_GAP):
    """Nieuwe beginpunten voor de stukken [(begin, eind)]: alles naar 0 geschoven en lege ruimte ertussen hoogstens `gap`."""
    out, end, shift = [0.0] * len(spans), None, 0.0
    for a, b, i in sorted((a, b, i) for i, (a, b) in enumerate(spans)):
        if end is None:
            shift, end = a, a
        elif a > end + gap:
            shift += a - end - gap
        out[i], end = a - shift, max(end, b)
    return out


class CanvasPanel:
    """Canvas-deel: bediening in een box. Zie canvas.py."""

    # ---- paden ---------------------------------------------------------------------------------------
    @staticmethod
    def top(p):
        """De box waar onderdeel p in zit (of p zelf)."""
        return p[0] if isinstance(p, tuple) else p

    def _host(self, p):
        """(graph of matrix-node waar p in zit, sleutel daarin)."""
        if not isinstance(p, tuple):
            return self.graph, p
        g = self.graph
        for u in p[:-1]:
            n = g.nodes[u]
            g = n if TYPES[n["type"]].get("grid") else n["sub"]
        return g, p[-1]

    def node(self, p):
        """De node van een box of onderdeel."""
        if not isinstance(p, tuple):
            return self.graph.nodes[p]
        g, u = self._host(p)
        return grid_cell(g, u) if isinstance(g, dict) else g.nodes[u]

    def has(self, p):
        """Bestaat box of onderdeel p (nog)?"""
        try:
            self.node(p)
            return True
        except (KeyError, IndexError, TypeError, AttributeError):
            return False

    def is_cell(self, p):
        """Is p een cel van een matrix?"""
        return isinstance(p, tuple) and isinstance(self._host(p)[0], dict)

    def is_grid(self, p):
        return bool(self.kind_of(p).get("grid"))

    def locate(self, full):
        """Een pad vanaf de hoofdpatch -> (pad van de graph, nummer van de box of (matrix, cel))."""
        g = self.root
        for k, u in enumerate(full):
            sub = g.nodes[u].get("sub") if k + 1 < len(full) else None
            if sub is None:
                return list(full[:k]), full[k] if k + 1 == len(full) else tuple(full[k:])
            g = sub

    def full(self, p):
        """Pad vanaf de hoofdpatch van een box of onderdeel in de zichtbare graph."""
        return tuple(self.path) + (p if isinstance(p, tuple) else (p,))

    @memo
    def fid(self, p):
        """Het nummer van een box (of onderdeel) van de zichtbare graph in de platte (gecompileerde) graph. In een loop: de eerste kopie."""
        full, base, g = self.full(p), None, self.root
        for k, u in enumerate(full):
            f = u if base is None else (base + 1) * FLAT_BASE + u
            if k + 1 == len(full):
                return f
            n = g.nodes[u]
            if TYPES[n["type"]].get("grid"):                       # de cellen zijn nummer 1, 2, ... in de matrix
                return (f + 1) * FLAT_BASE + full[k + 1] + 1
            base = f * LOOP_MUL if TYPES[n["type"]]["kind"] == "loop" else f
            g = n["sub"]

    @memo
    def env_of(self, p):
        """De parameters en loopvariabelen die bij box p gelden (naam -> getal); in een loop die van de eerste kopie."""
        env, g = dict(SYSTEM_CONSTS), self.root
        for u in self.full(p)[:-1]:
            env, n = with_params(g, env), g.nodes[u]
            if n.get("sub") is None:
                return env
            inner = dict(env)
            loop = TYPES[n["type"]]["kind"] == "loop"
            for k, v in ({n["args"][0]: n["args"][1]} if loop and len(n["args"]) > 1 else n.get("params") or {}).items():
                try:
                    inner[k] = float(arg_value(v, env))
                except GraphError:
                    pass
            env, g = inner, n["sub"]
        return with_params(g, env)

    def plain_node(self, p):
        """De node van een bedieningsbox met uitgerekende grenzen ([knob 0 max]); een naam zonder waarde telt als de standaard."""
        n = self.node(p)
        if not any(is_expr(a) for a in n["args"]):
            return n
        env, args = self.env_of(p), []
        for a in n["args"]:
            try:
                args.append(arg_value(a, env))
            except GraphError:
                args.append(None)
        return dict(n, args=args)

    # ---- indeling ------------------------------------------------------------------------------------
    def grid_kind(self, p):
        """De bediening in de cellen van matrix p; toggles met drie of meer standen zijn schuiven."""
        n, spec = self.node(p), self.kind_of(p)
        return "slider" if spec["states"] and is_stepped(n, spec) else spec["grid"]

    @staticmethod
    def title_h(node):
        """Hoogte van de strook met de naam boven de cellen van een matrix (0 zonder naam)."""
        return GRID_TITLE_H if grid_words(node)[0] else 0

    def grid_title(self, p):
        """De naam van matrix p, ingekort tot wat er in de box past ("" zonder naam)."""
        name = grid_words(self.node(p))[0] or ""
        n = max(1, int((self.grid_layout(p)[0][0] - 2 * CELL_PAD + 2) / GRID_TITLE_CHAR_W))
        return name if len(name) <= n else name[:n - 1] + "\u2026" if n > 1 else name[:1]

    def grid_layout(self, p):
        """((breedte, hoogte), [de rechthoek van elke cel binnen de box]) van een matrix. Knoppen en schakelaars blijven vierkant."""
        n, kind = self.node(p), self.grid_kind(p)
        rows, cols = grid_shape(n)
        top = self.title_h(n)
        (dw, dh), (mw, mh) = CELL_SIZE[kind]

        def cell(total, k, small, dflt):
            return max(small, (total - 2 * CELL_PAD - (k - 1) * CELL_GAP) / k) if total else dflt
        cw, ch = cell(n.get("w"), cols, mw, dw), cell(n["h"] - top if n.get("h") else None, rows, mh, dh)
        if kind in SQUARE or kind == "knob":
            cw = ch = min(cw, ch) if n.get("w") and n.get("h") else (cw if n.get("w") else ch)
        size = (2 * CELL_PAD + cols * cw + (cols - 1) * CELL_GAP, top + 2 * CELL_PAD + rows * ch + (rows - 1) * CELL_GAP)
        at = [grid_place(n, k) for k in range(rows * cols)]
        return size, [(CELL_PAD + c * (cw + CELL_GAP), top + CELL_PAD + r * (ch + CELL_GAP), cw, ch) for r, c in at]

    def grid_resize(self, uid, w, h):
        """Maat van een matrix zetten; w of h None: die kant verandert niet (bij vierkante cellen volgt hij)."""
        n, kind = self.graph.nodes[uid], self.grid_kind(uid)
        rows, cols = grid_shape(n)
        (_, _), (mw, mh) = CELL_SIZE[kind]
        top = self.title_h(n)
        h = None if h is None else h - top

        def total(k, c):
            return 2 * CELL_PAD + k * c + (k - 1) * CELL_GAP
        if kind in SQUARE or kind == "knob":
            s = max([mw] + [(t - 2 * CELL_PAD - (k - 1) * CELL_GAP) / k for t, k in ((w, cols), (h, rows)) if t is not None])
            n["w"], n["h"] = total(cols, s), top + total(rows, s)
            return
        if w is not None:
            n["w"] = max(total(cols, mw), w)
        if h is not None:
            n["h"] = top + max(total(rows, mh), h)

    @memo
    def panel(self, p):
        """De bediening in box p: ((breedte, hoogte), [(pad, (x, y, w, h))]) of None als er niets te tonen is. Bij een matrix zijn dat
        de cellen, bij een subpatch de bedieningsboxen erin (ook die van subpatches daar weer in), op hun plek ten opzichte van elkaar
        en zonder lege ruimte. Een onderdeel dat zelf een matrix is staat voor zijn cellen in de lijst."""
        n, spec = self.node(p), self.kind_of(p)
        at = p if isinstance(p, tuple) else (p,)
        if spec.get("grid"):
            size, cells = self.grid_layout(p)
            return size, [(at + (k,), r) for k, r in enumerate(cells)]
        return self.arrange(n["sub"], at) if spec["kind"] in PANEL_KINDS else None

    def arrange(self, g, at, texts=False):
        """Zoals panel(), voor alles in graph g (met pad `at`); texts: ook het commentaar van g zelf (voor het touchscreen)."""
        parts = []                                              # (plek in het subpatch, maat, onderdelen)
        for u, m in sorted(g.nodes.items()):
            s = TYPES[m["type"]]
            if texts and s["kind"] == "comment":
                size = box_width(self.text_of(at + (u,)), 0), box_height(self.text_of(at + (u,)))
                parts.append((m["pos"], size, [(at + (u,), (0, 0) + size)]))
            elif s.get("widget"):
                w, h = self.size(at + (u,))
                parts.append((m["pos"], (w, h), [(at + (u,), (0, 0, w, h))]))
            elif s.get("grid"):
                size, items = self.panel(at + (u,))
                parts.append((m["pos"], size, [(at + (u,), (0, 0) + size)] + items))
            elif s["kind"] in PANEL_KINDS:
                inner = self.panel(at + (u,))
                if inner:
                    parts.append((m["pos"],) + inner)
        if not parts:
            return None
        xs = squeeze([(pos[0], pos[0] + size[0]) for pos, size, _ in parts])
        ys = squeeze([(pos[1], pos[1] + size[1]) for pos, size, _ in parts])
        items = [(q, (x + r[0], y + r[1], r[2], r[3])) for x, y, (_, _, sub) in zip(xs, ys, parts) for q, r in sub]
        return ((max(x + s[0] for x, (_, s, _) in zip(xs, parts)), max(y + s[1] for y, (_, s, _) in zip(ys, parts))), items)

    @memo
    def items(self, uid):
        """De onderdelen van box uid met hun plek op het canvas: [(pad, (x, y, w, h))]."""
        inner = self.panel(uid)
        if inner is None:
            return []
        x, y = self.graph.nodes[uid]["pos"]
        if not self.is_grid(uid):
            dx, dy = self.panel_offset(uid)
            x, y = x + dx, y + dy
        return [(p, (x + a, y + b, w, h)) for p, (a, b, w, h) in inner[1]]

    def item_hit(self, uid, px, py):
        """('slider'|'value'|'press', pad, 0) van het onderdeel van box uid onder de muis, of None (ook als het niet te bedienen is)."""
        p = self.item_at(uid, px, py)
        if p is None or self.is_level(p):
            return None
        what = {"slider": "slider", "knob": "value", "num": "value", "toggle": "press", "trigger": "press", "momentary": "press"}.get(self.widget(p))
        return what and (what, p, 0)

    def item_at(self, uid, px, py):
        """Het pad van het onderdeel van box uid onder de muis, of None."""
        return next((p for p, (x, y, w, h) in reversed(self.items(uid)) if x <= px <= x + w and y <= py <= y + h), None)

    @memo
    def is_level(self, p):
        """Een slider, knob of getalbox met een draad op zijn ingang: hij toont die waarde en is niet te bedienen. (De cellen van een
        matrix blijven altijd te bedienen: zijn ingangen veranderen er steeds maar een.)"""
        g, u = self._host(p)
        return not isinstance(g, dict) and is_level(g, u)

    def grid_of(self, p):
        """(pad van de matrix, nummer van de cel) van cel p."""
        return (p[:-1] if len(p) > 2 else p[0]), p[-1]

    def touch(self, p):
        """Cel p is aangeraakt: zonder draad op rij of kolom kiest de matrix die cel (en bij triggers geeft hij een puls). De MCU ziet het aan
        een nieuw getal: volgnummer x 128 + cel + 1."""
        up, k = self.grid_of(p)
        self.node(up)["touch"] = next(_HITS) % 100000 * 128 + k + 1

    def chosen(self, p, row, col):
        """De cel die de MCU op uitgang rij en kolom van matrix p meldt."""
        rows, cols = grid_shape(self.node(p))
        return grid_index(self.node(p), max(0, min(rows - 1, int(row))), max(0, min(cols - 1, int(col))))

    # ---- MIDI-learn ----------------------------------------------------------------------------------
    def learn_items(self, uids, can):
        """Alles wat in de boxen `uids` te leren is (can(p) zegt of dat kan), in leesvolgorde: rij voor rij, van links naar rechts."""
        found = []
        for u in uids:
            for p, r in [(u, self.rect(u))] + self.items(u):
                if can(p):
                    found.append((r, p))
        out, row = [], []
        for r, p in sorted(found, key=lambda x: (x[0][1], x[0][0])):
            if row and r[1] > row[0][0][1] + row[0][0][3] / 2:     # begint onder het midden van de eerste van de rij: een nieuwe rij
                out += sorted(row, key=lambda x: x[0][0])
                row = []
            row.append((r, p))
        return [p for _, p in out + sorted(row, key=lambda x: x[0][0])]

