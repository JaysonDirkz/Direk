"""Draden met rechte hoeken om boxes heen (zonder GUI, los te testen).

Een draad loopt van een uitgang (onderrand van de bron) naar een ingang (bovenrand van de bestemming). Hij begint met een
kort stukje omlaag (STUB), loopt dan met horizontale en verticale stukken om de boxes heen (met MARGIN ruimte) en komt
van boven in de ingang. Bij een gedraaide box zitten de uitgangen rechts en de ingangen links (zie route_region). Eerst worden een paar eenvoudige vormen geprobeerd (rechte lijn, Z-vorm, een omweg aan de
zijkant); lukt dat niet, dan zoekt A* op een grof raster van de randen van de boxes het pad met de minste lengte en
bochten. Lukt ook dat niet (alles dicht), dan wordt het een rechte lijn.

Alle coordinaten zijn wereldcoordinaten van het canvas; een box is (x, y, breedte, hoogte).
"""
import heapq

STUB = 10          # recht stukje uit een uitgang en in een ingang
MARGIN = 4         # ruimte tussen een draad en een box (canvas.GAP >= 2 * MARGIN: tussen twee boxes past altijd een draad)
BEND = 24          # kosten van een bocht, in pixels lengte: minder bochten gaat voor een iets kortere weg
REGION = 160       # zoekgebied rond begin en eind; groeit als er geen weg gevonden wordt
MAX_EXPAND = 6000   # A*: maximaal zoveel stappen per poging (geen weg: dan snel opgeven, het wordt een rechte lijn)
BEND_R = 8         # zoveel hoogte heeft een afgeronde bocht nodig (canvas.WIRE_R)
GREED = 1.6        # A*: gewicht van de schatting (1 = altijd het kortste pad, groter = sneller)


EPS = 0.01         # punten die zo dicht bij elkaar liggen zijn hetzelfde punt: afronding gaf anders een bocht van 0 pixels in een rechte
                   # draad, en die werd rafelig of dubbel getekend
STRAIGHT = 3       # zo weinig opzij is geen bocht waard: een rechte, heel iets schuine lijn


PIN_R = 4          # van het beginpunt van een draad tot de rand van de box (canvas_base.IO_OUT)


def pin_rects(p, q, fp=False, fq=False):
    """Obstakels (x, y, w, h) voor de aansluiting van uitgang p en ingang q en hun rechte stukje STUB, zodat andere draden er
    MARGIN vanaf blijven (fp, fq: de box is gedraaid, zie route_region). Ze reiken precies tot het eind van het stukje (na het opblazen met MARGIN): dat punt ligt op de
    rand, dus de draden van die aansluiting zelf kunnen er gewoon verder."""
    n = PIN_R + STUB - MARGIN
    return ((p[0] - PIN_R, p[1] - 1, n, 2) if fp else (p[0] - 1, p[1] - PIN_R, 2, n),
            (q[0] - STUB + MARGIN, q[1] - 1, n, 2) if fq else (q[0] - 1, q[1] - STUB + MARGIN, 2, n))


def _inflate(r, m):
    x, y, w, h = r
    return (x - m, y - m, x + w + m, y + h + m)     # (links, boven, rechts, onder)


def _seg_blocked(x1, y1, x2, y2, obs):
    """Raakt het horizontale of verticale stuk (x1, y1)-(x2, y2) de binnenkant van een obstakel (l, t, r, b)?"""
    if y1 == y2:
        lo, hi = min(x1, x2), max(x1, x2)
        return any(t < y1 < b and l < hi and r > lo for l, t, r, b in obs)
    lo, hi = min(y1, y2), max(y1, y2)
    return any(l < x1 < r and t < hi and b > lo for l, t, r, b in obs)


def _path_blocked(pts, obs):
    return any(_seg_blocked(*p, *q, obs) for p, q in zip(pts, pts[1:]))


def _cost(pts):
    length = sum(abs(q[0] - p[0]) + abs(q[1] - p[1]) for p, q in zip(pts, pts[1:]))
    return length + BEND * max(0, len(pts) - 2)


def simplify(pts):
    """Haalt dubbele punten en punten midden op een rechte lijn weg."""
    out = []
    for p in pts:
        if out and abs(p[0] - out[-1][0]) < EPS and abs(p[1] - out[-1][1]) < EPS:
            continue
        if len(out) >= 2 and any(abs(out[-2][k] - out[-1][k]) < EPS and abs(out[-1][k] - p[k]) < EPS for k in (0, 1)):
            out[-1] = p
        else:
            out.append(p)
    return out


def _candidates(a, b, obs):
    """Eenvoudige vormen van a (onder de uitgang) naar b (boven de ingang), elk met een voorkeursgetal voor gelijke kosten
    (zodat de keuze vast ligt): rechte lijn, Z-vorm en een omweg via een
    kolom naast een box. De Z-vorm legt het horizontale stuk liefst midden tussen de twee boxes; staat daar een box in de
    weg, dan zo dicht mogelijk bij het midden."""
    (ax, ay), (bx, by) = a, b
    out = []
    if ax == bx:
        out.append(([a, b], 0))
    if by >= ay:                                    # omlaag: Z-vorm, horizontaal op hoogte y
        mid = round((ay + by) / 2)
        ys = {ay, by, mid} | {v for o in obs for v in (o[1], o[3]) if ay <= v <= by}
        out += [([a, (ax, y), (bx, y), b], abs(y - mid)) for y in sorted(ys)]
    xs = {ax, bx} | {v for o in obs for v in (o[0], o[2])}
    for x in sorted(xs):                             # omweg: onder de bron opzij, langs kolom x, boven de bestemming terug
        out.append(([a, (x, ay), (x, by), b], abs(x - (ax + bx) / 2)))
    return out


def _corner(a, b, fp):
    """Van een gedraaide naar een gewone box (fp) of andersom: met een enkele bocht, als b rechts onder a ligt."""
    return [([a, (b[0], a[1]) if fp else (a[0], b[1]), b], 0)] if b[0] >= a[0] and b[1] >= a[1] else []


def _astar(a, b, obs, box, da=2, db=2):
    """Kortste pad met rechte hoeken binnen `box` (l, t, r, b) op het raster van alle obstakelranden; None als er geen is.
    da, db: de richting waarin de draad vertrekt en aankomt (2 = omlaag, 0 = naar rechts)."""
    l0, t0, r0, b0 = box
    xs = sorted({a[0], b[0], l0, r0, *(v for o in obs for v in (o[0], o[2]) if l0 <= v <= r0)})
    ys = sorted({a[1], b[1], t0, b0, *(v for o in obs for v in (o[1], o[3]) if t0 <= v <= b0)})
    ix, iy = {x: i for i, x in enumerate(xs)}, {y: j for j, y in enumerate(ys)}
    nx, ny = len(xs), len(ys)
    # geblokkeerde punten en verbindingen: de randen van elk obstakel zijn rasterlijnen, dus de binnenkant is een blok cellen
    pt_blk, h_blk, v_blk = set(), set(), set()
    from bisect import bisect_left, bisect_right
    for ol, ot, orr, ob in obs:
        i0, i1 = bisect_left(xs, ol), bisect_right(xs, orr) - 1
        j0, j1 = bisect_left(ys, ot), bisect_right(ys, ob) - 1
        if i0 > i1 or j0 > j1:
            continue
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                inner_x, inner_y = ol < xs[i] < orr, ot < ys[j] < ob
                if inner_x and inner_y:
                    pt_blk.add((i, j))
                if inner_y and i < i1:
                    h_blk.add((i, j))                  # stuk van (i, j) naar (i + 1, j)
                if inner_x and j < j1:
                    v_blk.add((i, j))                  # stuk van (i, j) naar (i, j + 1)
        # stukken die over de volle breedte door het obstakel gaan zonder tussenpunt (obstakel smaller dan een cel)
    start, goal = (ix[a[0]], iy[a[1]]), (ix[b[0]], iy[b[1]])
    D = ((1, 0), (-1, 0), (0, 1), (0, -1))
    def h(i, j):                                       # gewogen schatting: sneller, het pad is hooguit iets langer dan het kortste
        dx, dy = abs(xs[i] - b[0]), abs(ys[j] - b[1])
        return GREED * (dx + dy + (BEND if dx and dy else 0))
    best = {(start, da): 0.0}
    heap = [(h(*start), 0.0, start, da)]
    prev = {}
    n = 0
    while heap:
        f, g, (i, j), d = heapq.heappop(heap)
        if g > best.get(((i, j), d), float("inf")):
            continue
        if (i, j) == goal:
            pts, s = [], ((i, j), d)
            while s in prev:
                pts.append((xs[s[0][0]], ys[s[0][1]]))
                s = prev[s]
            pts.append(a)
            return pts[::-1]
        n += 1
        if n > MAX_EXPAND:
            return None
        for k, (di, dj) in enumerate(D):
            if k ^ 1 == d:                             # niet omkeren
                continue
            ni, nj = i + di, j + dj
            if not (0 <= ni < nx and 0 <= nj < ny) or (ni, nj) in pt_blk and (ni, nj) != goal:
                continue
            if (dj == 0 and (min(i, ni), j) in h_blk) or (di == 0 and (i, min(j, nj)) in v_blk):
                continue
            step = abs(xs[ni] - xs[i]) + abs(ys[nj] - ys[j])
            ng = g + step + (BEND if k != d else 0) + (BEND if (ni, nj) == goal and k != db else 0)
            key = ((ni, nj), k)
            if ng < best.get(key, float("inf")):
                best[key] = ng
                prev[key] = ((i, j), d)
                heapq.heappush(heap, (ng + h(ni, nj), ng, (ni, nj), k))
    return None


def route_region(p, q, rects, fp=False, fq=False):
    """Als route(), maar geeft (punten, gebied): het gebied (l, t, r, b) waarbinnen gezocht is. Zolang de boxes die dat
    gebied raken (zie in_region) en p en q gelijk blijven, blijft de draad dezelfde; None = de hele patch telde mee.
    fp, fq: de bron of de bestemming is gedraaid (uitgangen rechts, ingangen links): de draad vertrekt of komt aan naar rechts."""
    if fp and fq:                                       # allebei gedraaid: hetzelfde als rechtop, met x en y verwisseld
        pts, box = route_region(p[::-1], q[::-1], [(y, x, h, w) for x, y, w, h in rects])
        return [(x, y) for y, x in pts], box and (box[1], box[0], box[3], box[2])
    p, q = tuple(round(v, 2) for v in p), tuple(round(v, 2) for v in q)     # (EPS: x of y is gelijk, of echt anders)
    a = (p[0] + STUB, p[1]) if fp else (p[0], p[1] + STUB)
    b = (q[0] - STUB, q[1]) if fq else (q[0], q[1] - STUB)
    obs_all = [_inflate(r, MARGIN) for r in rects]
    # een obstakel waar het begin- of eindpunt in ligt (boxes vlak tegen elkaar) telt niet mee: anders is er nooit een weg
    obs_all = [o for o in obs_all if not (o[0] < a[0] < o[2] and o[1] < a[1] < o[3]) and not (o[0] < b[0] < o[2] and o[1] < b[1] < o[3])]
    mixed = fp != fq
    short = None if mixed else _short(p, q, obs_all)
    if short is not None:
        return short
    pad = REGION
    for _ in range(4):
        box = (min(a[0], b[0]) - pad, min(a[1], b[1]) - pad, max(a[0], b[0]) + pad, max(a[1], b[1]) + pad)
        obs = [o for o in obs_all if o[0] < box[2] and o[2] > box[0] and o[1] < box[3] and o[3] > box[1]]
        inside = lambda c: all(box[0] <= x <= box[2] and box[1] <= y <= box[3] for x, y in c)   # noqa: E731
        cands = [(c, pref) for c, pref in (_corner(a, b, fp) if mixed else _candidates(a, b, obs)) if inside(c) and not _path_blocked(c, obs)]
        if cands:
            best = min(cands, key=lambda cp: (_cost(simplify([p] + cp[0] + [q])), cp[1]))[0]
            return simplify([p] + best + [q]), box
        found = _astar(a, b, obs, box, 0 if fp else 2, 0 if fq else 2)
        if found is not None:
            return simplify([p] + found + [q]), box
        pad *= 3
    return [p, q], None


def _short(p, q, obs_all):
    """Een draad naar een ingang die maar net lager (of net hoger) ligt dan de uitgang: te weinig plek voor de gewone
    stukjes STUB. Past er nog een bocht van BEND_R boven en onder: omlaag, opzij op halve hoogte, omlaag. Anders (geen
    plek meer voor de bochten, of de ingang ligt hoger): vanaf het rondje opzij, halverwege omlaag of omhoog, opzij naar
    het rondje, zolang daar niets in de weg staat. Staat er een box in de weg: zo dicht
    mogelijk bij het midden. None als het niet past of niet nodig is (dan de gewone weg)."""
    dx, dy = abs(q[0] - p[0]), q[1] - p[1]
    if dx <= 2 * MARGIN and abs(dy) < 2 * STUB:     # de aansluitingen liggen (bijna) recht boven elkaar: een recht lijntje
        return [p, q], (min(p[0], q[0]) - MARGIN, min(p[1], q[1]) - MARGIN, max(p[0], q[0]) + MARGIN, max(p[1], q[1]) + MARGIN)
    if 0 < dx <= STRAIGHT and dy >= 2 * STUB:        # bijna recht eronder: ook, als er niets tussen staat
        lo, hi = min(p[0], q[0]), max(p[0], q[0])
        if not any(o[0] < hi and o[2] > lo and o[1] < q[1] - STUB and o[3] > p[1] + STUB for o in obs_all):
            return [p, q], (lo - MARGIN, p[1] - MARGIN, hi + MARGIN, q[1] + MARGIN)
    if dy <= -2 * STUB or dy >= 2 * STUB or not dx:
        return None
    box = (min(p[0], q[0]) - REGION, min(p[1], q[1]) - REGION, max(p[0], q[0]) + REGION, max(p[1], q[1]) + REGION)
    obs = [o for o in obs_all if o[0] < box[2] and o[2] > box[0] and o[1] < box[3] and o[3] > box[1]
           and not (o[0] < p[0] < o[2] and o[1] < p[1] < o[3]) and not (o[0] < q[0] < o[2] and o[1] < q[1] < o[3])]
    if dy >= 2 * BEND_R:
        mid = round((p[1] + q[1]) / 2)
        cands = [[p, (p[0], mid), (q[0], mid), q]]
    else:
        mid = round((p[0] + q[0]) / 2)
        lo, hi = min(p[0], q[0]), max(p[0], q[0])
        xs = {mid} | {v for o in obs for v in (o[0], o[2]) if lo < v < hi}
        cands = [[p, (x, p[1]), (x, q[1]), q] for x in sorted(xs, key=lambda v: (abs(v - mid), v))]
    for pts in cands:
        if not _path_blocked(pts, obs):
            return simplify(pts), box
    return None


def route(p, q, rects, fp=False, fq=False):
    """Punten van een draad van uitgang p naar ingang q om de boxes `rects` heen (incl. bron en bestemming)."""
    return route_region(p, q, rects, fp, fq)[0]


def in_region(box, rects):
    """De boxes (x, y, w, h) die het gebied van route_region raken (met de marge): de sleutel van een draad in een cache."""
    if box is None:
        return tuple(rects)
    l, t, r, b = box[0] - MARGIN, box[1] - MARGIN, box[2] + MARGIN, box[3] + MARGIN
    return tuple(rc for rc in rects if rc[0] < r and rc[0] + rc[2] > l and rc[1] < b and rc[1] + rc[3] > t)


# ---- draden die over hetzelfde stuk lopen naast elkaar leggen ---------------------------------------------------------
SPACING = 5        # afstand tussen draden die naast elkaar lopen
MIN_SPACING = 3    # ook als er minder ruimte is tussen de boxes: dichterbij lijken twee draden een dubbele draad
CLEAR = 2          # zo dicht mag een uitgespreide draad bij een box komen
TOL = 2            # stukken die zo dicht bij elkaar liggen tellen als hetzelfde spoor


def _vsegs(routes, nets):
    """Alle verticale stukken: (draad, i, x, laag, hoog, vast). Het eerste en laatste stuk zitten aan een uitgang of
    ingang vast en schuiven niet."""
    out = []
    for link, pts in routes.items():
        for i in range(len(pts) - 1):
            (x1, y1), (x2, y2) = pts[i], pts[i + 1]
            if x1 == x2 and y1 != y2:
                out.append((link, i, x1, min(y1, y2), max(y1, y2), i == 0 or i == len(pts) - 2))
    return out


def _turns(pts, i):
    """Kant waar de draad bij het lage en hoge eind van verticaal stuk i heen gaat: -1 links, 1 rechts, 0 niet (pin)."""
    x = pts[i][0]
    lo_i, hi_i = (i, i + 1) if pts[i][1] < pts[i + 1][1] else (i + 1, i)
    def side(end):
        nb = end - 1 if end == i else end + 1
        if not 0 <= nb < len(pts):
            return 0
        d = pts[nb][0] - x
        return (d > 0) - (d < 0)
    return side(lo_i), side(hi_i)


def _order(a, b):
    """Volgorde (links naar rechts) van twee sporen in een bundel, zo dat hun afbuigingen elkaar niet kruisen: wie onderaan
    eerder afbuigt ligt aan die kant; wie bovenaan later invoegt ligt aan de kant waar hij vandaan komt."""
    eps = 0.5
    if a["hi"] < b["hi"] - eps and a["dhi"]:
        return a["dhi"]
    if b["hi"] < a["hi"] - eps and b["dhi"]:
        return -b["dhi"]
    if a["lo"] > b["lo"] + eps and a["dlo"]:
        return a["dlo"]
    if b["lo"] > a["lo"] + eps and b["dlo"]:
        return -b["dlo"]
    for k in ("dhi", "dlo"):
        if a[k] != b[k]:
            return -1 if a[k] < b[k] else 1
    return -1 if a["net"] < b["net"] else (a["net"] > b["net"])


def _nudge_v(routes, nets, rects):
    from functools import cmp_to_key
    segs = sorted(_vsegs(routes, nets), key=lambda s: (s[2], s[3]))
    # bundels: stukken op (bijna) dezelfde x die elkaar in de lengte overlappen
    groups, run = [], []
    for s in segs:
        if run and s[2] - run[-1][2] > TOL:
            groups.append(run)
            run = []
        run.append(s)
    if run:
        groups.append(run)
    bundles = []
    for g in groups:
        for s in sorted(g, key=lambda s: s[3]):
            if bundles and bundles[-1][0] is g and s[3] < bundles[-1][2] - 0.5:
                bundles[-1][1].append(s)
                bundles[-1][2] = max(bundles[-1][2], s[4])
            else:
                bundles.append([g, [s], s[4]])
    moves = []
    for _, bs, _ in bundles:
        tracks = {}                                         # net (of "vast") -> spoor; draden uit dezelfde uitgang delen er een
        for link, i, x, lo, hi, fixed in bs:
            k = ("fixed",) if fixed else ("net", nets[link])
            t = tracks.setdefault(k, {"net": nets[link], "segs": [], "fixed": fixed, "x": x, "lo": lo, "hi": hi,
                                      "dlo": 0, "dhi": 0, "len": -1})
            t["segs"].append((link, i))
            if hi - lo > t["len"]:                         # het langste stuk bepaalt de afbuigingen
                t["dlo"], t["dhi"] = _turns(routes[link], i)
                t.update(lo=lo, hi=hi, len=hi - lo, x=x)
        if len(tracks) < 2 or all(t["fixed"] for t in tracks.values()):
            continue
        movable = [t for t in tracks.values() if not t["fixed"]]
        lo = min(t["lo"] for t in movable)
        hi = max(t["hi"] for t in movable)
        c = sum(t["x"] for t in movable) / len(movable)
        # vrije ruimte links en rechts: de dichtstbijzijnde boxes naast het hele stuk
        L, R = float("-inf"), float("inf")
        for rx, ry, rw, rh in rects:
            if ry < hi and ry + rh > lo:
                if rx + rw <= c:
                    L = max(L, rx + rw + CLEAR)
                elif rx >= c:
                    R = min(R, rx - CLEAR)
        order = sorted(tracks.values(), key=cmp_to_key(_order))
        n = len(order)
        fx = [k for k, t in enumerate(order) if t["fixed"]]
        if fx:                                              # het vaste spoor blijft staan, de rest gaat er links en rechts naast
            k0, c0 = fx[0], order[fx[0]]["x"]
            sl = max(MIN_SPACING, min(SPACING, (c0 - L) / k0)) if k0 else 0
            sr = max(MIN_SPACING, min(SPACING, (R - c0) / (n - 1 - k0))) if n - 1 - k0 else 0
            pos = [c0 - (k0 - k) * sl if k < k0 else c0 + (k - k0) * sr for k in range(n)]
        else:
            s = max(MIN_SPACING, min(SPACING, (R - L) / (n - 1)))
            start = min(max(c - s * (n - 1) / 2, L), R - s * (n - 1)) if R - L >= s * (n - 1) else c - s * (n - 1) / 2
            pos = [start + k * s for k in range(n)]
        for t, x in zip(order, pos):
            if not t["fixed"] and x != t["x"]:
                moves += [(link, i, x) for link, i in t["segs"]]
    for link, i, x in moves:
        pts = routes[link]
        pts[i] = (x, pts[i][1])
        pts[i + 1] = (x, pts[i + 1][1])


def _split_legs(routes, nets):
    """Het eerste en laatste stuk zitten vast aan een rondje en schuiven niet. Loopt zo'n lang stuk vlak naast een vast stuk
    van een andere draad (dat leek een dubbele draad), dan blijft alleen het stompje STUB vast: de rest wordt een eigen stuk
    dat _nudge_v opzij kan leggen (met een klein knikje bij het stompje). Het langste van de twee wordt gesplitst."""
    legs = []                                            # (draad, i, x, laag, hoog): vaste verticale stukken
    for link, pts in routes.items():
        n = len(pts)
        for i in sorted({0, n - 2}):
            if n >= 2 and pts[i][0] == pts[i + 1][0] and pts[i][1] != pts[i + 1][1]:
                legs.append((link, i, pts[i][0], min(pts[i][1], pts[i + 1][1]), max(pts[i][1], pts[i + 1][1])))
    split = {}
    for k, (l1, i1, x1, lo1, hi1) in enumerate(legs):
        for l2, i2, x2, lo2, hi2 in legs[k + 1:]:
            if nets[l1] == nets[l2] or abs(x1 - x2) >= SPACING or min(hi1, hi2) - max(lo1, lo2) <= TOL:
                continue
            for l, i, lo, hi in sorted(((l1, i1, lo1, hi1), (l2, i2, lo2, hi2)), key=lambda c: c[2] - c[3]):
                if len(routes[l]) > 2 and hi - lo > STUB + 2 * BEND_R:   # een rechte draad van rondje naar rondje niet
                    split.setdefault(l, set()).add(i)
                    break
    for l, idx in split.items():
        pts = routes[l]
        for i in sorted(idx, reverse=True):              # achteraan eerst: de nummers vooraan blijven kloppen
            (x, y1), (_, y2) = pts[i], pts[i + 1]
            d = 1 if y2 > y1 else -1
            if i == 0:
                s = (x, y1 + d * STUB)
                pts[1:1] = [s, s]                        # [p, s, s, ...]: s -> volgende punt kan opzij
            else:
                s = (x, y2 - d * STUB)
                pts[i + 1:i + 1] = [s, s]                # [..., s, s, q]


def nudge(routes, nets, rects):
    """Legt draden die (deels) over hetzelfde stuk lopen naast elkaar, SPACING uit elkaar en binnen de vrije ruimte tussen
    de boxes; eerst de verticale stukken, dan de horizontale. Draden uit dezelfde uitgang (zelfde `nets`-waarde) blijven
    samen lopen. Geeft nieuwe puntenlijsten; `routes` blijft onveranderd."""
    out = {l: list(p) for l, p in routes.items()}
    _split_legs(out, nets)
    for _ in range(2):                                   # nog een keer: een verschoven spoor kan vlak bij een ander komen
        _nudge_v(out, nets, rects)
    T = {l: [(y, x) for x, y in p] for l, p in out.items()}     # gespiegeld: horizontaal wordt verticaal
    _split_legs(T, nets)
    for _ in range(2):
        _nudge_v(T, nets, [(y, x, h, w) for x, y, w, h in rects])
    return {l: simplify([(x, y) for y, x in p]) if len(p) > 2 else routes[l] for l, p in T.items()}
