"""Hoe een beeldscherm eruitziet: de gloed van een beeldbuis, VFD of neonbuis, de punten van een oled, lcd of ledscherm, beeldlijnen, ...
De kleuren staan in ui_style.PALETTES; hier staat wat er verder bij komt (LOOKS), voor de kleurmodi die een scherm nadoen. De looks komen
van het touchscreen (LOOKS in touch/panel.js, branch touchscreen-export).

Alles is gewoon tekenwerk: gloed is dezelfde lijn nog een paar keer, breder en bijna doorzichtig, eronder. Het raster van een scherm is een
plaatje dat als tegels over (of onder) het canvas ligt."""

# glow: sterkte van de gloed om alles wat brandt; on: de kleur daarvan (de kern zelf is bijna wit)
# tube: neonbuizen: gekleurd glas met een felle kern
# scan: beeldlijnen; mesh: het rooster voor een VFD; dots: losse beeldpunten, "square" of "round" (leds), met grid: hoe donker ertussen
# shadow: een lcd werpt schaduw op de achtergrond; wall: een tegelmuur erachter; pixel: displayletters (shared/DirekPixel.ttf)
LOOKS = {
    "oled_pixel": {"dots": "square", "grid": 0.42, "pixel": True},
    "vfd": {"glow": 1.0, "on": (92, 255, 225), "mesh": 0.2},
    "crt_groen": {"glow": 1.0, "on": (43, 255, 106), "scan": 0.3},
    "crt_amber": {"glow": 1.0, "on": (255, 162, 26), "scan": 0.3},
    "lcd": {"dots": "square", "grid": 0.22, "pixel": True, "shadow": 0.22},
    "lcd_blauw": {"dots": "square", "grid": 0.3, "pixel": True, "shadow": 0.2},
    "plasma": {"dots": "square", "grid": 0.4, "pixel": True, "glow": 0.4, "on": (255, 106, 31)},
    "leds": {"dots": "round", "grid": 0.7, "pixel": True, "glow": 0.4, "on": (255, 42, 28)},
    "neonbuis": {"glow": 1.2, "on": None, "tube": True, "wall": True},
}
HALO = ((10.0, 0.05), (6.0, 0.09), (3.0, 0.2))          # gloed om een lijn: (zoveel breder, dekking)
TILE = 480                                             # maat van een tegel (deelbaar door 2, 3, 4, 5, 6 en 8: elk raster past)
CELL = 1233 / 2384                                     # breedte van een displayletter bij maat 1 (zie tools/gen_pixel_font.py)
CLEAR = (0, 0, 0, 0)


def _alpha(c, a):
    return (c[0], c[1], c[2], max(0, min(255, round(255 * a))))


def _to_white(c, t):
    return tuple(round(v + (255 - v) * t) for v in c[:3]) + (255,)


def pixel_text(args, size):
    """Displayletters op hele schermpixels: elk punt van een letter is precies 1, 2, ... pixels, dan zijn ze scherp. (positie, tekst), maat."""
    px = size * CELL / 6                                      # zo groot zou een punt zijn als de tekst even breed blijft
    dot = max(1, int(px + 0.2))
    if px < 0.8:                                              # ver uitgezoomd: gewoon verkleinen
        return args, size
    x, y = args[0]
    return ((round(x), round(y + (size - dot * 6 / CELL) / 2)), *args[1:]), dot * 6 / CELL


def expand(look, kind, args, kw):
    """Een tekenaanroep -> [(kind, args, kw), ...]: dezelfde met de effecten van de look eromheen."""
    out = []
    if look.get("pixel") and kind == "draw_text":
        s = args[1]
        if len(s) > 1 and not s.strip("0123456789.-"):        # een getal: elk cijfer op zijn eigen plek (daar pak je het vast)
            (x, y), step = args[0], kw["size"] * CELL
            return [c for k, ch in enumerate(s) for c in expand(look, kind, ((x + k * step, y), ch), kw)]
        args, size = pixel_text(args, kw["size"])
        kw = {**kw, "size": size}
    color, fill = kw.get("color", CLEAR), kw.get("fill")
    visible = len(color) < 4 or color[3] == 255
    if look.get("shadow") and visible and kind in ("draw_text", "draw_polyline", "draw_line"):
        d, dark = 1.5, {**kw, "color": (0, 0, 0, round(255 * look["shadow"]))}
        move = lambda p: (p[0] + d, p[1] + d)
        if kind == "draw_text":
            out.append((kind, (move(args[0]), *args[1:]), dark))
        elif kind == "draw_polyline":
            out.append((kind, ([move(p) for p in args[0]],), dark))
        else:
            out.append((kind, (move(args[0]), move(args[1])), dark))
    glow = look.get("glow")
    if not glow:
        return out + [(kind, args, kw)]
    lit = visible and max(color[:3]) / 255 or 0.0            # hoe fel het brandt: iets donkers (tekst op een verlicht vlak) gloeit niet
    lit = lit if lit > 0.3 else 0.0
    on = look.get("on") or color
    halo = on if max(color[:3]) - min(color[:3]) < 0.6 * max(1, max(color[:3])) else color    # de bijna witte kern gloeit in de kleur
    if kind == "draw_text":
        if lit:
            (x, y), a = args[0], 0.17 * glow * lit
            for dx, dy in ((-1.2, 0), (1.2, 0), (0, -1.2), (0, 1.2)):
                out.append((kind, ((x + dx, y + dy), *args[1:]), {**kw, "color": _alpha(halo, a)}))
        return out + [(kind, args, kw)]
    if kind in ("draw_line", "draw_polyline", "draw_rectangle"):
        t = kw.get("thickness", 1)
        if kind == "draw_rectangle" and fill and fill[3:] == (255,):
            if max(fill[:3]) > 140:                              # een verlicht vlak: de gloed komt er onderuit
                out += [(kind, args, {**kw, "color": _alpha(on if look.get("on") else fill, a * glow), "fill": CLEAR, "thickness": t + w})
                        for w, a in HALO]
                return out + [(kind, args, kw)]
            out.append((kind, args, {**kw, "color": CLEAR}))   # het vlak, dan de gloed van de rand, dan de rand
            kw = {**kw, "fill": CLEAR}
        if lit:
            out += [(kind, args, {**kw, "color": _alpha(halo, a * glow * lit), "thickness": t + w}) for w, a in HALO]
            if look.get("tube") and lit > 0.5:
                out.append((kind, args, {**kw, "thickness": t + 1.2}))
                return out + [(kind, args, {**kw, "color": _to_white(color, 0.7), "thickness": max(1.0, 0.6 * t)})]
        return out + [(kind, args, kw)]
    return out + [(kind, args, kw)]


def pitch(look, zoom):
    """Zoveel schermpixels is een beeldpunt van de look: groeit mee met de letters als je inzoomt."""
    return min(6, max(3 if look.get("dots") == "round" else 2, round(7 / 6 * zoom)))


def screen_tile(look, bg, p):
    """Het raster over het canvas, een tegel van TILE x TILE als platte rgba-lijst (0..1); None = geen raster. p: zie pitch()."""
    r, g, b = (v / 255 for v in bg[:3])
    none, row = [r, g, b, 0.0], None
    if look.get("dots") == "round":                          # ronde punten: donker in de hoeken
        def cell(x, y):
            d = ((x + 0.5 - p / 2) ** 2 + (y + 0.5 - p / 2) ** 2) ** 0.5
            return [r, g, b, look["grid"] * max(0.0, min(1.0, d - 0.46 * p + 0.5))]
        return [v for y in range(TILE) for v in [c for x in range(p) for c in cell(x, y % p)] * (TILE // p)]
    if look.get("dots"):
        line = [r, g, b, look["grid"]]
        row = (line + none * (p - 1)) * (TILE // p)
        return (line * TILE + row * (p - 1)) * (TILE // p)
    if look.get("scan"):
        return ([0.0, 0.0, 0.0, look["scan"]] * TILE + none * TILE * 2) * (TILE // 3)
    if look.get("mesh"):
        return ([0.0, 0.0, 0.0, look["mesh"]] + none * 3) * (TILE // 4) * TILE
    return None


def wall_tile(on):
    """Een tegelmuur in het donker, net zichtbaar in het licht van de buizen. Elke tegel weerkaatst iets anders."""
    r, g, b = (v / 255 for v in on)
    w, h, out = 40, 20, []
    for y in range(TILE):
        k, inside = y // h, y % h >= 2
        for x in range(TILE):
            sx = (x + (w // 2 if k % 2 else 0)) % TILE
            n = sx // w
            a = 0.045 + 0.05 * ((k * 37 + n * 61 + k * n * 13) % 17) / 17 if inside and sx % w >= 2 else 0.0
            out += (r, g, b, a)
    return out
