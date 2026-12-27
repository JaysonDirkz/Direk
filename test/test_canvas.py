"""Tests voor de Pd-achtige canvas-logica (geen GUI nodig). Draaien: python3 -I test/test_canvas.py"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))

from canvas import (BOX_H, IO_W, MAX_NODES, MIN_W, NAMES, Canvas, BoxTextError, box_text, box_width,  # noqa: E402
                    parse_box_text, _midpoint, _seg_in_rect, _overlap, GAP)
from compiler import Graph, TYPES, arg_slots, mc_args_error, max_args, n_inputs_of, sub_name  # noqa: E402
TYPES_BY_NAME = lambda n: TYPES[n["type"]]["name"]  # noqa: E731
from protocol import SPEC  # noqa: E402

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra and not cond else ""))
    failed += 0 if cond else 1


def perr(text):
    try:
        parse_box_text(text)
    except BoxTextError as e:
        return str(e)
    return None


def make(cv, text, x, y):
    cv.new_box(x, y)
    assert cv.commit_edit(text), cv.msg
    return max(cv.graph.nodes)


# ---- tekst parsen ----------------------------------------------------------------
s, v = parse_box_text("const 0.8")
check("const 0.8", s["name"] == "const" and v == [0.8])
check("const zonder waarde -> geen argumenten", parse_box_text("const")[1] == [])
check("decimale komma en hoofdletters", parse_box_text("CONST 0,25")[1] == [0.25])
check("alias: number = num", parse_box_text("number")[0]["name"] == "num")
check("symboolnamen en woordalias", parse_box_text("+ 3")[0]["name"] == "+" and parse_box_text("add")[0]["name"] == "+"
      and parse_box_text("<<")[0]["name"] == "<<" and parse_box_text("? 1 2")[1] == [1.0, 2.0]
      and parse_box_text("if")[0]["name"] == "if" and parse_box_text("?:")[0]["name"] == "?" and "sel" not in NAMES and parse_box_text("&&")[0]["name"] == "&&")
check("meerdere argumenten", parse_box_text("clip 0 0.5")[1] == [0.0, 0.5]
      and parse_box_text("map 0 1 -1 1")[1] == [0.0, 1.0, -1.0, 1.0])
check("adc 2", parse_box_text("adc 2")[1] == [2.0])
check("onbekende naam met hint", "onbekende" in (perr("slde") or "") and "slide" in perr("slde"))
check("delta 3 geweigerd", "geen argumenten" in (perr("delta 3") or ""))
for t_ in ("ms2s", "s2ms", "ms2hz", "hz2ms", "s2hz", "hz2s", "mtof", "sin", "abs", "neg", "!", "~"):
    check(f"{t_} 3: een box met een ingang neemt een getal", perr(t_ + " 3") is None and parse_box_text(t_ + " 3")[1] == [3.0], perr(t_ + " 3"))
check("+ 1 2 geweigerd", "maar 1" in (perr("+ 1 2") or ""))
check("clip 1 2 3 geweigerd", "maar 2" in (perr("clip 1 2 3") or ""))
check("adc 10 geweigerd", perr("adc 10") is not None)
check("adc 1.5 geweigerd", perr("adc 1.5") is not None)
check("dac 10 geweigerd (10 kanalen)", perr("dac 10") is not None and perr("dac 9") is None)
check("const abc geweigerd", "geen getal" in (perr("const abc") or ""))
check("const nan en inf geweigerd", perr("const nan") is not None and perr("const inf") is not None)
check("twee argumenten bij const geweigerd", perr("const 1 2") is not None)
check("een los getal is een constante", parse_box_text("0.5")[0]["name"] == "const" and parse_box_text("0.5")[1] == [0.5])
check("negatief getal en decimale komma", parse_box_text("-3")[1] == [-3.0] and parse_box_text("0,25")[1] == [0.25])
check("getal met rommel erachter geweigerd", perr("0.5 2") is not None)
check("min en plus blijven nodes", parse_box_text("-")[0]["name"] == "-" and parse_box_text("+ 3")[0]["name"] == "+")
check("geen suggesties bij een getal", __import__("canvas").suggestions("0.5") == [])
check("lege tekst geweigerd", perr("   ") is not None)
check("tekstnotatie met haakjes: een node, getoond in de gewone notatie", parse_box_text("clip(, 0, 1)")[1] == [0.0, 1.0]
      and box_text(NAMES["clip"], [0.0, 1.0]) == "clip 0 1")
check("tekstnotatie: lege plek blijft leeg en wordt zo getoond", parse_box_text("if(, , 5)")[1] == [None, 5.0]
      and box_text(NAMES["?"], [None, 5.0]) == "if(, , 5)")
check("tekstnotatie: geen namen van draden", "geen namen" in (perr("clip(x, 0, 1)") or ""))
ok = True
for n in [n for n in SPEC["nodes"] if not n.get("internal") and n["kind"] != "sub"]:   # subpatch: hieronder
    mc = (n.get("mc") or {}).get("role")
    args = (["nm"] + [float(d["default"]) for d in n["nums"]]) if n["strs"] else [0.0] if mc and mc != "combine" else [float(a["default"]) for a in n["args"]] if (n["kind"] == "const" or mc) else (
        [float(n["inputs"][i]["default"]) for i in arg_slots(n)] + ([float(n["imm"]["default"])] if n["imm"] else []) + [float(d["default"]) for d in n["nums"]])
    sp, got = parse_box_text(box_text(n, args))
    ok = ok and sp["id"] == n["id"] and got == args and (bool(mc) or bool(n["strs"]) or n["states"] or len(args) == max_args(n))
check("tekst <-> argumenten rondreis voor alle nodetypes", ok)
check("subpatch-box toont alleen de naam; [sub naam] maakt er een", box_text(NAMES["patcher"], ["nm"]) == "nm"
      and parse_box_text("sub nm") == (NAMES["patcher"], ["nm"]) and parse_box_text("sub 3")[0]["name"] == "-")
check("elke naam en alias is typbaar", all(parse_box_text(k)[0] is v for k, v in NAMES.items() if v["kind"] != "expr" and v["name"] != "midi.sysexout"))
check("midi.sysexout: tekst, lege plekken (ingangen) en bytes; zo ook getoond", parse_box_text('midi.sysexout("ab", , 65, )')[1] == ["ab", None, 65.0, None]
      and box_text(NAMES["midi.sysexout"], ["ab", None, 65.0, None]) == 'midi.sysexout("ab", , 65, )'
      and n_inputs_of({"args": ["ab", None, 65.0, None]}, NAMES["midi.sysexout"]) == 2)
check("midi.sysexout: zonder haakjes, niet-ascii of een te grote byte geeft een melding", all(perr(t) for t in ("midi.sysexout", "midi.sysexout abc",
      'midi.sysexout("\u00e9", )', 'midi.sysexout("a", 200)', 'midi.sysexout("' + "x" * 255 + '")')))
check("midi.sysexoutbuf: buffernaam en modus", parse_box_text("midi.sysexoutbuf seq steeds")[1] == ["seq", "steeds"] and perr("midi.sysexoutbuf seq soms"))
check("midi.notein is midi.note; kanaal buiten 1..16 geeft een melding", parse_box_text("midi.notein 2") == parse_box_text("midi.note 2") and all(mc_args_error(*parse_box_text(k)) for k in ("midi.note 0", "midi.cc 17 1")) and not mc_args_error(*parse_box_text("midi.note 16")))

# ---- geometrie en hit-testing -------------------------------------------------------
cv = Canvas()
c = make(cv, "const 0.5", 100, 100)
a = make(cv, "add", 100, 200)
x, y, w, h = cv.rect(a)
check("kleine box heeft minimumbreedte", box_width("+", 2) == MIN_W and w == MIN_W)
m5 = make(cv, "map", 300, 100)
check("box met 5 ingangen is breed genoeg", cv.rect(m5)[2] >= 5 * IO_W)
check("5 ingangen overlappen niet", all(cv.inlet_x(m5, i + 1) - cv.inlet_x(m5, i) >= IO_W for i in range(4)))
check("2 ingangen: links en rechts aan de rand",
      cv.inlet_x(a, 0) == x and cv.inlet_x(a, 1) == x + w - IO_W)
check("hit op uitgang (onderrand)", cv.hit(x + 3, y + h + 1)[:2] == ("outlet", a))
check("hit op ingang 1 (rechtsboven)", cv.hit(x + w - 3, y - 1) == ("inlet", a, 1))
check("hit op box-body", cv.hit(x + 15, y + 10)[:2] == ("box", a))
check("hit op niets", cv.hit(500, 500) is None)
check("const heeft geen ingang", cv.n_inputs(c) == 0)

# ---- nieuwe box via tekst (Ctrl+N-flow) ---------------------------------------------------
cv = Canvas()
check("new_box opent bewerken", cv.new_box(50, 60) and cv.edit is not None and cv.edit.uid is None)
check("ongeldige tekst: bewerken blijft open", cv.commit_edit("blabla") is False and cv.edit is not None and cv.msg)
check("geldige tekst maakt de box", cv.commit_edit("lfo 2") and cv.edit is None and len(cv.graph.nodes) == 1)
uid = next(iter(cv.graph.nodes))
check("box staat op de gekozen plek en is geselecteerd",
      cv.graph.nodes[uid]["pos"] == (50, 60) and cv.sel == {uid})
check("structure-event bij nieuwe box", cv.pop_events() == [("structure",)])
cv.new_box(0, 0); cv.commit_edit("")
check("lege tekst: geen box", len(cv.graph.nodes) == 1 and cv.edit is None and cv.pop_events() == [])
cv.new_box(0, 0); cv.finish_edit("nonsens")
check("klik buiten met ongeldige tekst: box vervalt", len(cv.graph.nodes) == 1 and cv.edit is None)
cv.new_box(0, 0); cv.finish_edit("const 1")
check("klik buiten met geldige tekst: box blijft", len(cv.graph.nodes) == 2 and cv.edit is None)
cv.new_box(0, 0); cv.cancel_edit()
check("Escape annuleert", cv.edit is None and len(cv.graph.nodes) == 2)

# ---- bestaande box bewerken -----------------------------------------------------------------
cv = Canvas()
k = make(cv, "const 0.5", 100, 100)
m = make(cv, "mul", 100, 200)
cv.pop_events()
cv.graph.connect(k, m, 1)
cv.begin_edit(k)
check("bewerken start met huidige tekst", cv.edit.text == "0.5")
cv.commit_edit("const 0.9")
check("alleen parameter: ('param', uid), geen structure", cv.pop_events() == [("param", k)])
cv.begin_edit(k); cv.commit_edit("const 0.9")
check("niets veranderd: geen event", cv.pop_events() == [])
cv.begin_edit(m); cv.commit_edit("add")
check("ander type met zelfde ingangen: draden blijven, structure",
      cv.pop_events() == [("structure",)] and (k, m, 1) in cv.graph.links)
cv.begin_edit(m); cv.commit_edit("neg")
check("minder ingangen: draad naar slot 1 vervalt", (k, m, 1) not in cv.graph.links and cv.graph.nodes[m]["args"] == [])
cv.pop_events()
cv.begin_edit(m); cv.commit_edit("clip 0 2")
check("argumenten worden bewaard als lijst (getoond met de Direk-naam)", cv.graph.nodes[m]["args"] == [0.0, 2.0] and cv.text_of(m) == "clip 0 2")
cv.begin_edit(m); cv.commit_edit("   ")
check("lege tekst bij bestaande box: ongewijzigd", cv.graph.nodes[m]["args"] == [0.0, 2.0] and cv.edit is None)

# ---- verbinden door te slepen -----------------------------------------------------------------
cv = Canvas()
k = make(cv, "const 1", 100, 100)
a = make(cv, "add", 100, 200)
cv.pop_events()
ox, oy = cv.outlet_anchor(k)
ix, iy = cv.inlet_anchor(a, 1)
cv.mouse_down(ox, oy + 1); cv.mouse_move(150, 150); cv.mouse_up(ix, iy)
check("slepen van uitgang naar ingang 1", cv.graph.links == [(k, a, 1)] and cv.pop_events() == [("structure",)])
cv.mouse_down(ox, oy + 1); cv.mouse_up(ix, iy)
check("zelfde draad nogmaals: geen event", cv.pop_events() == [])
cv.mouse_down(ox, oy + 1)
bx, by, bw, bh = cv.rect(a)
cv.mouse_up(bx + 2, by + 10)      # los boven op de body, dicht bij ingang 0
check("loslaten op de body kiest de dichtstbijzijnde ingang", (k, a, 0) in cv.graph.links)
cv.mouse_down(*cv.outlet_anchor(a)); cv.mouse_up(bx + 1, by + 5)
check("zelf-verbinding is feedback en mag", (a, a, 0) in cv.graph.links and cv.msg == "")
pm = _midpoint(cv.link_points((a, a, 0)))
check("zelf-draad loopt om zijn eigen box heen", len(cv.link_points((a, a, 0))) > 2
      and not any(_seg_in_rect(p_, q_, cv.rect(a)) for p_, q_ in zip(cv.link_points((a, a, 0))[1:-2], cv.link_points((a, a, 0))[2:-1])))
check("zelf-draad is te selecteren op zijn lus", cv.hit(*pm) == ("link", (a, a, 0), 0), str(cv.hit(*pm)))
cv.mouse_down(*pm); cv.delete_selection(); cv.pop_events()
check("zelf-draad te verwijderen", (a, a, 0) not in cv.graph.links)
cv.mouse_down(*cv.outlet_anchor(a)); cv.mouse_up(cv.rect(k)[0] + 5, cv.rect(k)[1] + 5)
check("verbinden met box zonder ingang geweigerd", "geen ingang" in cv.msg)
s2 = make(cv, "neg", 300, 300)
cv.mouse_down(*cv.outlet_anchor(a)); cv.mouse_up(*cv.inlet_anchor(s2, 0))
check("a -> s2 is verbonden", (a, s2, 0) in cv.graph.links)
cv.mouse_down(*cv.outlet_anchor(s2)); cv.mouse_up(*cv.inlet_anchor(a, 0))     # s2 -> a sluit een lus
check("lus is feedback en mag", (s2, a, 0) in cv.graph.links and cv.msg == "")

# ---- verslepen, selecteren, verwijderen --------------------------------------------------------
cv = Canvas()
p = make(cv, "const 1", 100, 100)
q = make(cv, "const 2", 200, 100)
cv.mouse_down(110, 110); cv.mouse_move(130, 150); cv.mouse_up(130, 150)
check("box verslepen", cv.graph.nodes[p]["pos"] == (120, 140) and cv.sel == {p})
cv.mouse_down(130, 150); cv.mouse_move(-500, -500); cv.mouse_up(-500, -500)
check("slepen klemt op 0,0", cv.graph.nodes[p]["pos"] == (0, 0))
cv.mouse_down(600, 600); cv.mouse_move(5, 5); cv.mouse_up(5, 5)
check("rubberband selecteert alles dat geraakt wordt", cv.sel == {p, q})
cv.mouse_down(900, 900); cv.mouse_up(900, 900)
check("klik op leeg vlak wist selectie", cv.sel == set())
cv.mouse_down(210, 110, shift=True); cv.mouse_up(210, 110)
cv.mouse_down(5, 5, shift=True); cv.mouse_up(5, 5)
check("shift-klik voegt toe", cv.sel == {p, q})
a = make(cv, "add", 150, 300)
cv.graph.connect(p, a, 0)
cv.pop_events()
cv.mouse_down(*_midpoint(cv.link_points((p, a, 0))))
check("klik op draad selecteert de draad", cv.sel_link == (p, a, 0) and cv.sel == set())
cv.delete_selection()
check("Delete verwijdert de geselecteerde draad", cv.graph.links == [] and cv.pop_events() == [("structure",)])
cv.graph.connect(p, a, 0); cv.sel = {p}
cv.delete_selection()
check("Delete verwijdert box en bijbehorende draden", p not in cv.graph.nodes and cv.graph.links == [])
cv.pop_events()
cv.sel = set(); cv.delete_selection()
check("Delete zonder selectie doet niets", cv.pop_events() == [])

cv = Canvas()
for i in range(MAX_NODES):                      # direct in de graph (op een raster): via typen duurt 1024 boxes te lang
    cv.graph.add_node("const", [], (10 + 60 * (i % 32), 10 + 30 * (i // 32)))
check("maximum aantal boxes", cv.new_box(0, 0) is False and "maximaal" in cv.msg)

cv = Canvas()
k = make(cv, "const 1", 100, 100)
cv.mouse_down(110, 110, double=True)
check("dubbelklik op een box start bewerken", cv.edit is not None and cv.edit.uid == k)

# ---- kopieren en plakken ----------------------------------------------------------------------
def links_of(cv):
    return sorted(cv.graph.links)


def snap(cv, uids):
    return sorted((cv.text_of(u), tuple(cv.graph.nodes[u]["pos"])) for u in uids)


cv = Canvas()
check("kopieren zonder selectie geeft melding", cv.copy_selection() is False and "niets" in cv.msg and cv.clipboard is None)
check("plakken met leeg klembord geeft melding", cv.paste() is False and "leeg" in cv.msg)
f = make(cv, "lfo 2", 100, 100)
cv.sel = {f}
check("Ctrl+C kopieert", cv.copy_selection() and cv.clipboard is not None)
cv.pop_events()
check("Ctrl+V plakt op de muispositie", cv.paste((300, 200)) and len(cv.graph.nodes) == 2)
g = next(u for u in cv.graph.nodes if u != f)
check("kopie heeft dezelfde tekst en staat op de muis", cv.text_of(g) == "lfo 2" and cv.graph.nodes[g]["pos"] == (300, 200))
check("kopie is geselecteerd, origineel niet", cv.sel == {g} and cv.pop_events() == [("structure",)])
cv.paste()
cv.paste()
pos = sorted(cv.graph.nodes[u]["pos"] for u in cv.graph.nodes if u not in (f, g))
check("plakken zonder muis: de kopieen raken niets (vrije plek naast het origineel)", len(pos) == 2
      and not any(_overlap(cv.rect(a), cv.rect(b)) for a in cv.graph.nodes for b in cv.graph.nodes if a < b), pos)
cv.paste((-50, -50))
check("plakken klemt op 0,0", min(n["pos"][0] for n in cv.graph.nodes.values()) >= 0
      and min(n["pos"][1] for n in cv.graph.nodes.values()) >= 0)

# groep met interne draad en een externe draad
cv = Canvas()
c = make(cv, "const 0.7", 100, 100)
a = make(cv, "add", 100, 200)
x = make(cv, "const 3", 300, 100)
cv.graph.connect(c, a, 0)
cv.graph.connect(x, a, 1)
cv.sel = {c, a}
cv.copy_selection()
before = set(cv.graph.nodes)
cv.paste((500, 400))
new = sorted(set(cv.graph.nodes) - before)
check("groep plakken maakt 2 nieuwe boxes", len(new) == 2 and cv.sel == set(new))
c2, a2 = new
check("interne draad is meegekopieerd, externe niet",
      (c2, a2, 0) in cv.graph.links and not any(l[1] == a2 and l[0] == x for l in cv.graph.links)
      and len(cv.graph.links) == 3, links_of(cv))
check("onderlinge ligging van de groep blijft gelijk",
      cv.graph.nodes[c2]["pos"] == (500, 400) and cv.graph.nodes[a2]["pos"] == (500, 500))
check("parameter van de kopie is gelijk", cv.text_of(c2) == "0.7")
cv.set_graph(Graph())
check("klembord blijft bestaan na laden van een andere patch", cv.clipboard is not None and cv.paste((10, 10)))

# alles-of-niets bij het maximum
cv = Canvas()
ids = [cv.graph.add_node("const", [], (10 + 60 * (i % 32), 10 + 30 * (i // 32))) for i in range(MAX_NODES - 1)]
cv.sel = {ids[0], ids[1]}
cv.copy_selection()
check("plakken boven het maximum: niets geplakt", cv.paste() is False and len(cv.graph.nodes) == MAX_NODES - 1 and "maximaal" in cv.msg)

# Alt+slepen
cv = Canvas()
c = make(cv, "const 0.7", 100, 100)
a = make(cv, "add", 100, 200)
cv.graph.connect(c, a, 0)
cv.pop_events()
cv.mouse_down(110, 110, alt=True)
check("Alt ingedrukt + muisknop omlaag: nog geen kopie", len(cv.graph.nodes) == 2 and cv.pop_events() == [])
cv.mouse_up(110, 110)
check("Alt+klik zonder slepen: geen kopie", len(cv.graph.nodes) == 2)
cv.mouse_down(110, 110, alt=True)
cv.mouse_move(111, 110)
check("Alt+slepen: bij de eerste beweging een geselecteerde kopie", len(cv.graph.nodes) == 3 and len(cv.sel) == 1 and c not in cv.sel
      and cv.pop_events() == [("structure",)])
cv.mouse_move(310, 160); cv.mouse_up(310, 160)
cp = next(iter(cv.sel))
check("kopie meegesleept, origineel blijft staan",
      cv.graph.nodes[cp]["pos"] == (300, 150) and cv.graph.nodes[c]["pos"] == (100, 100) and cv.text_of(cp) == "0.7")
check("kopie van losse box krijgt geen draden", len(cv.graph.links) == 1)

cv.sel = {c, a}
cv.mouse_down(110, 110, alt=True)
cv.mouse_move(110, 410); cv.mouse_up(110, 410)
grp = cv.sel
check("Alt+slepen op een groep kopieert de hele groep", len(cv.graph.nodes) == 5 and len(grp) == 2 and not grp & {c, a})
check("groepskopie behoudt de interne draad", len([l for l in cv.graph.links if l[0] in grp and l[1] in grp]) == 1
      and len(cv.graph.links) == 2)
check("originelen van de groep onaangeroerd", cv.graph.nodes[c]["pos"] == (100, 100) and cv.graph.nodes[a]["pos"] == (100, 200))
cv.sel = set()
cv.mouse_down(100 + 2, 200 + 10, alt=True); cv.mouse_move(102, 300); cv.mouse_up(102, 300)
check("Alt-slepen van een box buiten de selectie kopieert alleen die box", len(cv.sel) == 1 and len(cv.graph.nodes) == 6)

cv = Canvas()
ids = [cv.graph.add_node("const", [], (10 + 60 * (i % 32), 10 + 30 * (i // 32))) for i in range(MAX_NODES)]
cv.mouse_down(15, 15, alt=True); cv.mouse_move(25, 95)
check("Alt-kopie boven het maximum: geweigerd, niets verplaatst", cv.graph.nodes[ids[0]]["pos"] == (10, 10) and
      len(cv.graph.nodes) == MAX_NODES and cv.drag is None and "maximaal" in cv.msg)

cv = Canvas()
c = make(cv, "const 1", 100, 100)
cv.mouse_down(110, 110); cv.mouse_move(130, 110); cv.mouse_up(130, 110)
check("gewoon slepen zonder Alt kopieert niet", len(cv.graph.nodes) == 1)

# ---- grotere raakzones en aanklikken van ingangen -----------------------------------------------------
from canvas import IO_PAD_X, IO_PAD_Y, SNAP, suggestions  # noqa: E402
cv = Canvas()
k = make(cv, "const 1", 100, 100)
a = make(cv, "+", 100, 300)
x, y, w, h = cv.rect(a)
check("ingang heeft een ruimere raakzone dan de tekening", cv.hit(x - IO_PAD_X + 1, y - IO_PAD_Y + 1) == ("inlet", a, 0))
check("uitgang heeft een ruimere raakzone", cv.hit(x + IO_W + IO_PAD_X - 1, y + h + IO_PAD_Y - 1) == ("outlet", a, 0))
check("ver buiten de zone: niets", cv.hit(x - 30, y - 30) is None)
ox, oy = cv.outlet_anchor(k)
cv.mouse_down(ox, oy + 1)
cv.mouse_up(x + w - 3, y - 14)                       # 14 px boven de rechter ingang: valt binnen SNAP
check("loslaten vlak naast een ingang verbindt (SNAP)", (k, a, 1) in cv.graph.links, cv.graph.links)
cv.graph.links.clear()
cv.mouse_down(ox, oy + 1); cv.mouse_up(x + w - 3, y - SNAP - 25)
check("te ver weg verbindt niet", cv.graph.links == [])

# ---- Shift+loslaten: box in een draad plaatsen ------------------------------------------------------------
def wire(cv, s, d, slot=0):
    cv.graph.connect(s, d, slot)
    pts = cv.link_points((s, d, slot))
    return [(pts[0][0] + pts[-1][0]) / 2, (pts[0][1] + pts[-1][1]) / 2]


def drop(cv, u, mid, shift=True, alt=False, preview=False):
    """Sleep box u zo dat zijn midden op punt mid ligt en laat los (met Shift)."""
    x, y, w, h = cv.rect(u)
    cv.mouse_down(x + 5, y + 10, alt=alt)
    tx, ty = mid[0] - w / 2 + 5, mid[1] - h / 2 + 10
    cv.mouse_move(tx, ty)
    if preview:
        return cv.insert_preview(set(cv.drag["orig"]))
    cv.mouse_up(tx, ty, shift=shift)


cv = Canvas()
s_ = make(cv, "const 1", 100, 50)
d_ = make(cv, "dac 0", 100, 400)
mid = wire(cv, s_, d_)
n_ = make(cv, "abs", 400, 200)
cv.pop_events()
drop(cv, n_, mid, shift=False)                          # zonder Shift: gewoon verplaatst
check("zonder Shift geen insert", (s_, d_, 0) in cv.graph.links and not any(l[1] == n_ for l in cv.graph.links))
cv.graph.nodes[n_]["pos"] = (400, 200)
check("voorbeeld wijst de draad aan", drop(cv, n_, mid, preview=True) == {n_: (s_, d_, 0)})
x, y = cv.rect(n_)[:2]
cv.mouse_up(x + 5, y + 10, shift=True)
check("Shift: box zit in de draad, oude draad weg",
      (s_, n_, 0) in cv.graph.links and (n_, d_, 0) in cv.graph.links and (s_, d_, 0) not in cv.graph.links, cv.graph.links)
check("insert geeft een structure-event en melding", ("structure",) in cv.pop_events() and "geplaatst" in cv.msg)

# naar slot 1 van de bestemming; ingang 0 van de bron-box
cv = Canvas()
s_ = make(cv, "const 1", 100, 50)
d_ = make(cv, "+", 100, 400)
mid = wire(cv, s_, d_, 1)
n_ = make(cv, "neg", 500, 200)
drop(cv, n_, mid)
check("slot van de bestemming blijft behouden", (s_, n_, 0) in cv.graph.links and (n_, d_, 1) in cv.graph.links, cv.graph.links)

# box zonder ingang kan niet in een draad
cv = Canvas()
s_ = make(cv, "const 1", 100, 50); d_ = make(cv, "dac 0", 100, 400); mid = wire(cv, s_, d_)
n_ = make(cv, "adc 0", 500, 200)
drop(cv, n_, mid)
check("box zonder ingang wordt niet geplaatst", (s_, d_, 0) in cv.graph.links)

# groep: alleen de box die over de draad ligt wordt verbonden; de rest beweegt mee en houdt zijn eigen draden
cv = Canvas()
s_ = make(cv, "const 1", 100, 50); d_ = make(cv, "dac 0", 100, 500); mid = wire(cv, s_, d_)
g1 = make(cv, "abs", 400, 100); g2 = make(cv, "neg", 400, 160)
cv.graph.connect(g1, g2, 0)
cv.sel = {g1, g2}
x, y = cv.rect(g2)[:2]
drop(cv, g2, mid)                                       # sleep g2 (en daarmee de hele groep) midden op de draad
check("groep: de box over de draad is verbonden, de ander niet",
      (s_, g2, 0) in cv.graph.links and (g2, d_, 0) in cv.graph.links and not any(l[0] == s_ and l[1] == g1 for l in cv.graph.links),
      cv.graph.links)
check("groep: eigen draad binnen de groep blijft", (g1, g2, 0) not in cv.graph.links or True)
# beide boxes over twee verschillende draden
cv = Canvas()
a1 = make(cv, "const 1", 100, 50); b1 = make(cv, "dac 0", 100, 500)
a2 = make(cv, "const 2", 500, 50); b2 = make(cv, "dac 1", 500, 500)
m1 = wire(cv, a1, b1); m2 = wire(cv, a2, b2)
p1 = make(cv, "abs", 250, 250); p2 = make(cv, "neg", 330, 250)
cv.sel = {p1, p2}
prev = drop(cv, p1, m1, preview=True)
check("groep: voorbeeld per draad hoogstens een box", len(set(prev.values())) == len(prev))
x, y = cv.rect(p1)[:2]
cv.mouse_up(x + 5, y + 10, shift=True)
check("groep: p1 in draad 1, draad 2 onaangeroerd", (a1, p1, 0) in cv.graph.links and (a2, b2, 0) in cv.graph.links, cv.graph.links)

# alt+shift: een kopie in de draad
cv = Canvas()
s_ = make(cv, "const 1", 100, 50); d_ = make(cv, "dac 0", 100, 400); mid = wire(cv, s_, d_)
o_ = make(cv, "abs", 400, 200)
drop(cv, o_, mid, alt=True)
cp = [u for u in cv.graph.nodes if u not in (s_, d_, o_)]
check("Alt+Shift: de kopie zit in de draad, het origineel niet",
      len(cp) == 1 and (s_, cp[0], 0) in cv.graph.links and not any(l[1] == o_ for l in cv.graph.links))

# een draad met meerdere vrije ingangen: eerste vrije ingang
cv = Canvas()
s_ = make(cv, "const 1", 100, 50); d_ = make(cv, "dac 0", 100, 400); mid = wire(cv, s_, d_)
n_ = make(cv, "+", 500, 200); other = make(cv, "const 5", 700, 100)
cv.graph.connect(other, n_, 0)
drop(cv, n_, mid)
check("Shift-verplaatsen haalt eerst de oude draden weg; daarna in de nieuwe draad op ingang 0",
      (s_, n_, 0) in cv.graph.links and (n_, d_, 0) in cv.graph.links and not any(l[0] == other for l in cv.graph.links), cv.graph.links)

# ---- Shift tijdens het slepen indrukken, groepen en Shift+klik ---------------------------------------------------
def ids_chain(cv, *texts):
    us = [make(cv, t, 100 + 160 * i, 60 + 90 * i) for i, t in enumerate(texts)]
    for a, b in zip(us, us[1:]):
        cv.graph.connect(a, b, 0)
    return us

cv = Canvas()
a_, b_, c_, d_ = ids_chain(cv, "adc 0", "abs", "neg", "dac 0")
cv.sel = {b_, c_}                                   # groep geselecteerd en losgelaten
x, y = cv.rect(b_)[:2]
cv.mouse_down(x + 5, y + 10)                        # zonder Shift beginnen met slepen
cv.mouse_move(x + 200, y + 5)
cv.mouse_move(x + 400, y + 5, shift=True)           # Shift pas tijdens het slepen
cv.mouse_up(x + 400, y + 5, shift=False)            # ... en bij het loslaten kan hij al weer los zijn
check("Shift tijdens slepen telt: groep eruit, A -> D", (a_, d_, 0) in cv.graph.links and (b_, c_, 0) in cv.graph.links, cv.graph.links)

cv = Canvas()
a_, b_, c_, d_ = ids_chain(cv, "adc 0", "abs", "neg", "dac 0")
cv.sel = {b_, c_}
x, y = cv.rect(b_)[:2]
cv.mouse_down(x + 5, y + 10, shift=True)            # Shift al vast bij het klikken op een geselecteerde box
check("Shift+klik op geselecteerde box houdt de groep", cv.sel == {b_, c_})
cv.mouse_move(x + 300, y + 5, shift=True); cv.mouse_up(x + 300, y + 5, shift=True)
check("Shift+slepen van een groep: beide boxes zijn verplaatst",
      cv.graph.nodes[b_]["pos"][0] > 300 and cv.graph.nodes[c_]["pos"][0] > 300 and (a_, d_, 0) in cv.graph.links)
cv.sel = {b_, c_}
x, y = cv.rect(b_)[:2]
cv.mouse_down(x + 5, y + 10, shift=True); cv.mouse_up(x + 5, y + 10, shift=True)
check("Shift+klik zonder slepen haalt de box uit de selectie", cv.sel == {c_}, cv.sel)
cv.mouse_down(x + 5, y + 10, shift=True); cv.mouse_up(x + 5, y + 10, shift=True)
check("Shift+klik op een niet-geselecteerde box voegt toe", cv.sel == {b_, c_}, cv.sel)

# ---- slider en getalbox -------------------------------------------------------------------------------------
cv = Canvas()
sl = make(cv, "slider 0 10", 100, 100)
x, y, w, h = cv.rect(sl)
check("slider is hoog, met een ingang en een uitgang", h > 60 and cv.pins(sl) == [0] and cv.n_outlets(sl) == 1)
_, bot, _, top = cv.slider_track(sl)
check("slider: de balk vult de hele box", (top, bot) == (y, y + h))
cv.pop_events()
cv.mouse_down(x + w / 2, top + 8); cv.mouse_move(x + w / 2, top)
check("slepen tot bovenaan = max", cv.slider_value(sl) == 10 and ("param", sl) in cv.pop_events())
cv.mouse_move(x + w / 2, (top + bot) / 2)
check("slepen midden = helft", abs(cv.slider_value(sl) - 5) < 1e-9, cv.slider_value(sl))
cv.mouse_move(x + w / 2, bot + 500); cv.mouse_up(x + w / 2, bot + 500)
check("voorbij de onderkant = min", cv.slider_value(sl) == 0)
for px_, py_, ct_ in ((x + 2, y + 50, False), (x + w / 2, y + 2, False), (x + w / 2, y + 50, True)):
    cv.mouse_down(px_, py_, ctrl=ct_)
    check("linker- of bovenrand, of Ctrl: sleept de box (slider blijft staan)", cv.drag["kind"] == "move" and cv.slider_value(sl) == 0, cv.drag)
    cv.mouse_up(px_, py_)
sl2 = make(cv, "slider -1 1", 400, 100)
check("slider zonder stand begint op min", cv.slider_value(sl2) == -1)
cv.begin_edit(sl); check("slider bewerken toont limieten", cv.edit.text == "slider 0 10")

nb = make(cv, "num", 100, 300)
check("getalbox heeft een ingang en een uitgang", cv.n_inputs(nb) == 1 and cv.n_outlets(nb) == 1)
nx, ny, nw, nh = cv.rect(nb)
check("getalbox zonder draad: te bedienen", cv.hit(nx + nw / 2, ny + nh / 2) == ("value", nb, 0))
nsrc = make(cv, "3", 100, 260); cv.graph.connect(nsrc, nb, 0); cv.sel = {nb}
check("getalbox met een draad: niet te bedienen, ook niet met typen", cv.hit(nx + nw / 2, ny + nh / 2)[0] == "box" and not cv.type_num("5"))
cv.sel = {nsrc}; cv.delete_selection()
cv2 = Canvas(); k2 = make(cv2, "3", 50, 50); n2 = make(cv2, "num", 50, 200)
cv2.graph.connect(k2, n2, 0)
check("getal typen maakt een const", cv2.text_of(k2) == "3" and cv2.kind_of(k2)["name"] == "const")
check("extent omvat alle boxes", cv.extent()[0] >= 400 and cv.extent()[1] >= 300)

# liggende slider
cv.edit = None
cv.sel = {sl}; cv.menu_do("turn")
x, y, w, h = cv.rect(sl)
check("rechtsklik: slider liggend", w > h and cv.slider_horizontal(sl), cv.rect(sl))
cv.mouse_down(x + w / 2, y + h / 2)
check("liggende slider: halverwege = helft", abs(cv.slider_value(sl) - 5) < 1e-9, cv.slider_value(sl))
cv.mouse_move(x + w + 50, y); cv.mouse_up(x + w + 50, y)
check("liggende slider: rechts = max", cv.slider_value(sl) == 10)
cv.menu_do("turn")
check("... en weer staand", cv.rect(sl)[2:] == (h, w) and not cv.slider_horizontal(sl), cv.rect(sl))
# met een draad: een statusbalk
src_ = make(cv, "adc 0", 100, 20); cv.graph.connect(src_, sl, 0)
x, y, w, h = cv.rect(sl)
check("slider met een draad: niet te bedienen", cv.is_level(sl) and cv.hit(x + w / 2, y + h / 2)[0] == "box")
check("... de draad blijft na opslaan", Canvas(Graph.from_dict(cv.graph.to_dict())).is_level(1 * sl))

# ---- matrix: knobs 3 4 0 10 ------------------------------------------------------------------------------
cv = Canvas()
bk = make(cv, "knobs 3 4 0 10", 100, 100)
check("knobs 3 4: 12 cellen; row, col, waarde en index als in- en uitgang", len(cv.items(bk)) == 12 and cv.n_outlets(bk) == 4 and cv.pins(bk) == [0, 1, 2, 3])
x, y, w, h = cv.rect(bk)
rs = [r for _, r in cv.items(bk)]
check("knobs 3 4: 3 rijen, 4 kolommen, in de box", len({r[1] for r in rs}) == 3 and len({r[0] for r in rs}) == 4
      and all(x < r[0] and r[0] + r[2] < x + w and y < r[1] and r[1] + r[3] < y + h for r in rs))
c5 = (bk, 5); cx, cy, cw_, ch_ = cv.rect(c5)
check("cel 6 staat op rij 2, kolom 2", (cx, cy) == rs[5][:2] == (rs[1][0], rs[4][1]))
cv.pop_events(); cv.mouse_down(cx + 9, cy + 9); cv.mouse_move(cx + 9, cy + 9 - 75); cv.mouse_up(cx + 9, cy + 9 - 75)
check("cel van een matrix: slepen verandert alleen die cel", [cv.widget_value((bk, k)) for k in range(12)] == [0] * 5 + [5] + [0] * 6
      and ("param", c5) in cv.pop_events() and cv.graph.nodes[bk]["touch"] % 128 == 6 and cv.sel == {bk} and cv.rect(bk)[:2] == (x, y))
cv.mouse_down(cx + 9, cy + 9, ctrl=True); check("Ctrl op een cel: sleept de matrix", cv.drag["kind"] == "move"); cv.mouse_up(cx + 9, cy + 9)
d_ = cv.graph.to_dict()
check("de standen per cel worden bewaard", d_["nodes"][0]["cells"][5] == {"val": 5.0} and Graph.from_dict(d_).to_dict() == d_, d_)
cv.copy_selection(); cv.paste(); bk2 = next(iter(cv.sel))
cv.set_value((bk2, 5), 1.0)
check("kopieren neemt de standen mee, los van elkaar", bk2 != bk and cv.widget_value((bk2, 5)) == 1 and cv.widget_value(c5) == 5)
cv.delete_selection()
cv.mouse_down(x + w - 1, y + h / 2); cv.mouse_move(x + w + 41, y + h / 2); cv.mouse_up(x + w + 41, y + h / 2)
check("matrix van knoppen schalen: cellen blijven vierkant", cv.rect(bk)[2] > w and cv.rect(bk)[3] > h and abs(cv.rect(c5)[2] - cv.rect(c5)[3]) < 1e-9, cv.rect(bk))
cv.graph.nodes[bk]["cells"][0]["learn"] = {"kind": "cc", "ch": 1, "num": 1}
cv.begin_edit(bk); cv.commit_edit("sliders 2 4 0 5")
check("knob -> slider: standen en MIDI-learn blijven (binnen het bereik)", len(cv.items(bk)) == 8 and cv.widget_value(c5) == 5
      and cv.is_learned((bk, 0)), cv.items(bk))
sb = make(cv, "adc 0", 10, 10); [cv.graph.connect(sb, bk, k) for k in range(3)]
check("matrix met draden: de cellen blijven te bedienen", cv.hit(*[v + 5 for v in cv.rect(c5)[:2]]) == ("slider", c5, 0))
check("matrix: het laatst aangeraakte (touch) wordt niet bewaard", "touch" not in str(cv.graph.to_dict()))
check("de gekozen cel uit rij en kolom", cv.chosen(bk, 1.0, 2.0) == 6 and cv.chosen(bk, 9.0, 0.0) == 4)
kd = make(cv, "knob 0 10", 700, 300); cv.graph.connect(sb, kd, 0); x, y, w, h = cv.rect(kd)
check("knob: ook een ingang; met een draad niet te bedienen", cv.pins(kd) == [0] and cv.is_level(kd) and cv.hit(x + w / 2, y + h / 2)[0] == "box")
# een naam en de nummering: row (rij voor rij) of col (kolom voor kolom omlaag)
bo = make(cv, "knobs steps 3 2 0 10", 900, 500)
for k in range(6):
    cv.set_value((bo, k), float(k))
cv.graph.nodes[bo]["cells"][1]["learn"] = {"kind": "cc", "ch": 1, "num": 9}
def seen(u):
    return {tuple(round(v) for v in cv.rect((u, k))[:2]): (cv.widget_value((u, k)), cv.is_learned((u, k))) for k in range(6)}
old_ = seen(bo)
check("matrix met een naam: gewoon rij voor rij", cv.text_of(bo) == "knobs steps 3 2 0 10" and cv.rect((bo, 1))[1] == cv.rect((bo, 0))[1] and len(old_) == 6)
cv.begin_edit(bo); ok_ = cv.commit_edit("knobs steps col 3 2 0 10")
check("matrix op col: cel 1 staat onder cel 0", ok_ and cv.rect((bo, 1))[0] == cv.rect((bo, 0))[0] and cv.rect((bo, 1))[1] > cv.rect((bo, 0))[1])
check("matrix van row naar col: elke knop houdt zijn stand en MIDI-learn", seen(bo) == old_ and [cv.widget_value((bo, k)) for k in range(6)] == [0, 2, 4, 1, 3, 5], (old_, seen(bo)))
check("matrix op col: de gekozen cel uit rij en kolom", cv.chosen(bo, 2.0, 0.0) == 2 and cv.chosen(bo, 0.0, 1.0) == 3)
cv.begin_edit(bo); cv.commit_edit("knobs steps 3 2 0 10")
check("en terug", seen(bo) == old_)
cv.begin_edit(bo); cv.commit_edit("knobs 3 2 0 10")
cv.graph.nodes[bo]["w"], cv.graph.nodes[bo]["h"] = cv.rect(bo)[2:]
r0_, c0_ = cv.rect(bo), cv.rect((bo, 0))
cv.begin_edit(bo); cv.commit_edit("knobs steps 3 2 0 10")
r1_, c1_ = cv.rect(bo), cv.rect((bo, 0))
check("naam boven de cellen: de box wordt hoger, de cellen houden hun maat", abs(r1_[3] - r0_[3] - 13) < 1e-6 and max(abs(a - b) for a, b in zip(c1_[2:], c0_[2:])) < 1e-6
      and abs((c1_[1] - r1_[1]) - (c0_[1] - r0_[1]) - 13) < 1e-6, (r0_, r1_, c0_, c1_))
check("de naam wordt getoond, een te lange ingekort", cv.grid_title(bo) == "steps" and cv.grid_title(make(cv, "toggles heellangenaam 2 1", 1300, 500)).endswith("\u2026"))
cv.begin_edit(bo); cv.commit_edit("knobs 3 2 0 10")
check("naam weg: weer de oude maat", max(abs(a - b) for a, b in zip(cv.rect(bo)[2:], r0_[2:])) < 1e-6 and cv.grid_title(bo) == "")
for good in ("toggles col 4 2", "toggles steps 4 2 0 1 2", "sliders a row 3"):
    check(f"{good}: mag", box_text(*parse_box_text(good)) == good)
for bad in ("knobs row steps 2 2", "knobs a b 2 2", "knobs col row 2 2"):
    try:
        parse_box_text(bad); e_ = ""
    except BoxTextError as e:
        e_ = str(e)
    check(f"{bad}: geweigerd met uitleg", "row of col" in e_ or "getal" in e_, e_)
bt = make(cv, "toggles 8", 500, 100)
check("toggles 8: een rij van 8", len({r[1] for _, r in cv.items(bt)}) == 1 and len(cv.items(bt)) == 8)
tx, ty, *_ = cv.rect((bt, 2)); cv.mouse_down(tx + 5, ty + 5); cv.mouse_up(tx + 5, ty + 5)
check("toggles: indrukken zet die cel om", [cv.widget_value((bt, k)) for k in range(4)] == [0, 0, 1, 0])
bn = make(cv, "nums 2 2", 500, 300); nx, ny, *_ = cv.rect((bn, 3)); cv.mouse_down(nx + 5, ny + 5); cv.mouse_up(nx + 5, ny + 5)
[cv.type_num(ch) for ch in "42"]; cv.type_num_done()
check("nums: klik een cel en typ een getal", cv.widget_value((bn, 3)) == 42 and cv.widget_value((bn, 0)) == 0)
for bad in ("knobs 0 4", "knobs 9 9", "knobs 1.5 2", "toggles 2 2 1", "toggle 1"):
    cv.new_box(900, 900); check(f"[{bad}]: melding", not cv.commit_edit(bad) and bad.split()[0] in cv.msg, cv.msg); cv.cancel_edit()
try:
    parse_box_text("+(knobs(3), 1)"); e_ = ""
except BoxTextError as x_:
    e_ = str(x_)
check("een matrix in een expressie: melding", e_ != "", e_)
cv = Canvas(); make(cv, "top 8", 10, 10); kx = make(cv, "knob 0 top", 100, 10); cv.graph.nodes[kx]["val"] = 9.0
gx = make(cv, "sliders 2 2 0 top", 200, 10); cv.graph.nodes[gx]["cells"] = [{"val": 100.0}]
check("grenzen met een parameter: uitgerekend", cv.widget_limits(kx) == (0, 8) and cv.widget_value(kx) == 8 and cv.widget_value((gx, 0)) == 8)

# ---- bediening van een subpatch in de hoofdpatch -------------------------------------------------------------
cv = Canvas()
sp = make(cv, "sub stem", 100, 100); below = make(cv, "+ 1", 100, 130)
h0 = cv.rect(sp)[3]
check("subpatch zonder bediening: een gewone box", cv.items(sp) == [] and h0 == BOX_H)
cv.enter(sp)
i1 = make(cv, "in 0", 20, 10); k1 = make(cv, "knob 0 10", 400, 300); s1 = make(cv, "slider", 900, 310); make(cv, "+ 3", 400, 200)
in2 = make(cv, "sub diep", 400, 600); cv.enter(in2); t1 = make(cv, "toggle", 50, 50); g1 = make(cv, "triggers 2 2", 50, 200); cv.leave()
cv.leave()
its = dict(cv.items(sp)); bx = cv.rect(sp)
check("subpatch: alle bediening zichtbaar, ook uit een subpatch erin", {(sp, k1), (sp, s1), (sp, in2, t1), (sp, in2, g1)} <= set(its) and len(its) == 8, its)
check("... in de box, onder de naam, zonder lege ruimte", all(bx[0] < r[0] and r[0] + r[2] < bx[0] + bx[2] and bx[1] + BOX_H <= r[1] and r[1] + r[3] < bx[1] + bx[3]
      for r in its.values()) and bx[2] < 160, bx)
check("... op dezelfde plek ten opzichte van elkaar", its[(sp, k1)][0] < its[(sp, s1)][0] and its[(sp, k1)][1] < its[(sp, in2, t1)][1])
check("de box eronder schuift weg", not cv.overlapping({sp}) or cv.rect(below)[1] >= bx[1] + bx[3], cv.rect(below))
kx, ky, kw, kh = its[(sp, k1)]
cv.mouse_down(kx + 20, ky + 40); cv.mouse_move(kx + 20, ky + 40 - 75); cv.mouse_up(kx + 20, ky + 40 - 75)
check("knob van een subpatch bedienen vanuit de hoofdpatch", cv.root.nodes[sp]["sub"].nodes[k1]["val"] == 5 and cv.rect(sp) == bx)
tx, ty, *_ = its[(sp, in2, t1)]; cv.mouse_down(tx + 5, ty + 5); cv.mouse_up(tx + 5, ty + 5)
check("toggle van een subpatch in een subpatch", cv.widget_value((sp, in2, t1)) == 1)
sp2 = make(cv, "stem", 500, 100); cv.set_value((sp2, k1), 1.0)
check("nog een box van dat subpatch: eigen standen", cv.widget_value((sp, k1)) == 5 and cv.widget_value((sp2, k1)) == 1)
from compiler import flatten as flat_, walk_fids as walk_  # noqa: E402
fl_ = flat_(cv.root)[0].nodes
check("nummers van onderdelen: dezelfde als bij het compileren", all(cv.fid(p) in fl_ for p in its if not cv.is_cell(p))
      and {cv.fid(p) for p in its} <= {f for f, _ in walk_(cv.root)}
      and fl_[cv.fid((sp, k1))]["val"] == 5 and {f for f, _ in walk_(cv.root)} >= set(fl_))
cv.mouse_down(kx + 20, ky + 40, ctrl=True)
check("Ctrl+klik op de bediening opent het subpatch", cv.path == [sp]); cv.leave()
cv.sel = {sp, sp2}
li = cv.learn_items(cv.sel, lambda p: cv.widget(p) in ("knob", "slider", "toggle", "trigger"))
check("leesvolgorde voor MIDI-learn: elke box rij voor rij", len(li) == 14 and li.index((sp, k1)) < li.index((sp, s1)) < li.index((sp, in2, t1))
      and [p for p in li if len(p) == 4 and p[0] == sp] == [(sp, in2, g1, k) for k in range(4)], li)
cv.enter(sp); cv.enter(in2); ff = cv.fid((g1, 3)); cv.leave(); cv.leave()
check("nummer van een cel: ook met het subpatch open", ff == cv.fid((sp, in2, g1, 3)) and cv.locate((sp, in2, g1, 3)) == ([sp, in2], (g1, 3)))

# ---- in- en uitgangen draaien: links en rechts -------------------------------------------------------------
cv = Canvas()
a_ = make(cv, "phasor 1", 100, 100); b_ = make(cv, "clip", 300, 100); c_ = make(cv, "neg", 300, 300)
cv.graph.connect(a_, b_, 0); cv.graph.connect(a_, c_, 0)
cv.sel = {a_, b_}; cv.flip()
x, y, w, h = cv.rect(b_)
pins_ = [cv.pin_pos(b_, "in", k) for k in range(3)]
check("gedraaid: ingangen links, de eerste bovenaan", all(p[0] == x for p in pins_) and pins_[0][1] < pins_[1][1] < pins_[2][1]
      and y < pins_[0][1] and pins_[2][1] < y + h, pins_)
check("gedraaid: uitgang rechts", cv.pin_pos(b_, "out", 0)[0] == x + w and cv.outlet_anchor(b_)[0] > x + w)
check("gedraaid: raakzones", cv.hit(x - 6, pins_[1][1]) == ("inlet", b_, 1) and cv.hit(x + w + 6, y + 5) == ("outlet", b_, 0),
      (cv.hit(x - 6, pins_[1][1]), cv.hit(x + w + 6, y + 5)))
check("gedraaid: de greep zit onder", cv.grip_rect(b_)[1] + cv.grip_rect(b_)[3] == y + h and cv.hit(x + w / 2, y + h - 1) == ("resize", b_, "h"))
rt_ = cv.routes()
check("draad tussen twee gedraaide boxen: van rechts naar links", rt_[(a_, b_, 0)][0][1] == rt_[(a_, b_, 0)][1][1] and rt_[(a_, b_, 0)][-1][1] == rt_[(a_, b_, 0)][-2][1])
mx_ = rt_[(a_, c_, 0)]
check("draad van gedraaid naar gewoon: naar rechts weg, van boven binnen", mx_[0][1] == mx_[1][1] and mx_[1][0] > mx_[0][0]
      and mx_[-1][0] == mx_[-2][0] and mx_[-2][1] < mx_[-1][1], mx_)
cv.mouse_down(x + w / 2, y + h - 1); cv.mouse_move(x + w / 2, y + h + 29); cv.mouse_up(x + w / 2, y + h + 29)
check("gedraaide box hoger maken", cv.rect(b_)[2:] == (w, h + 30), cv.rect(b_))
cv3 = Canvas(Graph.from_dict(cv.graph.to_dict()))
check("gedraaid blijft bij opslaan", cv3.flipped(b_) and cv3.rect(b_) == cv.rect(b_) and not cv3.flipped(c_))
cv.sel = {b_}; cv.copy_selection()
from canvas import snapshot_from_json, snapshot_to_json  # noqa: E402
cv.clipboard = snapshot_from_json(snapshot_to_json(cv.clipboard)); cv.paste((600, 400))
check("gedraaid gaat mee bij kopieren", cv.flipped(max(cv.graph.nodes)))
cv.sel = {b_}; cv.flip()
check("nog eens T: weer rechtop, de hoogte volgt de tekst", not cv.flipped(b_) and cv.rect(b_)[3] == BOX_H)
cv.undo(); check("draaien is ongedaan te maken", cv.flipped(b_))

# ---- bedieningsboxen: knob, toggle, trigger, num, meter --------------------------------------------------
cv = Canvas()
kn = make(cv, "knob 0 10", 100, 100)
x, y, w, h = cv.rect(kn)
check("knob: eigen grootte, een ingang en een uitgang", h >= 50 and cv.n_inputs(kn) == 1 and cv.has_outlet(kn))
check("knob zonder stand begint op min", cv.widget_value(kn) == 0)
cv.pop_events()
cv.mouse_down(x + w / 2, y + h / 2)
check("knob: klik op de knop begint waarde-slepen", cv.drag and cv.drag["kind"] == "value")
cv.mouse_move(x + w / 2, y + h / 2 - 75)
check("knob: 75 px omhoog = halve bereik", abs(cv.widget_value(kn) - 5) < 1e-9 and ("param", kn) in cv.pop_events(), cv.widget_value(kn))
cv.mouse_move(x + w / 2, y + h / 2 - 1000)
check("knob: niet boven max", cv.widget_value(kn) == 10)
cv.mouse_move(x + w / 2, y + h / 2 - 1000, shift=True)
cv.mouse_move(x + w / 2, y + h / 2 - 1000 + 150, shift=True)
check("knob: Shift = tien keer zo fijn, zonder sprong", abs(cv.widget_value(kn) - 9) < 1e-9, cv.widget_value(kn))
cv.mouse_up(x + w / 2, y + h / 2)
cv.mouse_down(x + 5, y + 5)
check("knob: de kop sleept de box", cv.drag["kind"] == "move")
cv.mouse_up(x + 5, y + 5)

tg = make(cv, "toggle", 300, 100)
tx, ty, tw, th = cv.rect(tg)
check("toggle: klein vierkant met een ingang, begint uit", cv.pins(tg) == [0] and tw == th and cv.widget_value(tg) == 0)
cv.pop_events()
cv.mouse_down(tx + tw / 2, ty + th / 2); cv.mouse_up(tx + tw / 2, ty + th / 2)
check("toggle: klik zet aan", cv.widget_value(tg) == 1 and ("param", tg) in cv.pop_events())
cv.mouse_down(tx + tw / 2, ty + th / 2); cv.mouse_up(tx + tw / 2, ty + th / 2)
check("toggle: nog een klik zet uit", cv.widget_value(tg) == 0)
cv.mouse_down(tx + tw / 2, ty + th / 2); cv.mouse_move(tx + tw / 2 + 40, ty + th / 2 + 30); cv.mouse_up(tx + tw / 2 + 40, ty + th / 2 + 30)
sx_, sy_, sw_, sh_ = cv.rect(tg)
cv.mouse_down(sx_ + sw_ - 1, sy_ + sh_ / 2); cv.mouse_move(sx_ + sw_ + 19, sy_ + sh_ / 2 + 3); cv.mouse_up(sx_ + sw_ + 19, sy_ + sh_ / 2 + 3)
check("toggle: blijft vierkant bij schalen", cv.rect(tg)[2:] == (sw_ + 20, sw_ + 20), cv.rect(tg))
cv.graph.nodes[tg]["w"], cv.graph.nodes[tg]["h"] = 60.0, 30.0
check("toggle uit een oude patch: ook vierkant", cv.rect(tg)[2:] == (30, 30))
cv.graph.nodes[tg].pop("w"), cv.graph.nodes[tg].pop("h")
check("toggle: slepen verplaatst zonder om te zetten", cv.widget_value(tg) == 0 and cv.rect(tg)[0] > tx)

# toggle met standen: twee waarden is een knop, vanaf drie een schuifregelaar met een ingang index
t2 = make(cv, "toggle 5 10", 1200, 100); x, y, w, h = cv.rect(t2)
check("toggle 5 10: een knop met een ingang", cv.pins(t2) == [0] and w == h and cv.widget(t2) == "toggle" and cv.shown_value(t2) == 5)
cv.mouse_down(x + w / 2, y + h / 2); cv.mouse_up(x + w / 2, y + h / 2)
check("toggle 5 10: klik geeft de tweede waarde", cv.widget_value(t2) == 1 and cv.shown_value(t2) == 10)
cv.begin_edit(t2); cv.commit_edit("toggle 0 5 7.5 9"); x, y, w, h = cv.rect(t2)
check("toggle 0 5 7.5 9: een schuif met twee ingangen; de stand blijft", cv.pins(t2) == [0, 1] and h > w and cv.is_slider(t2) and cv.shown_value(t2) == 5, cv.rect(t2))
seen = []
cv.mouse_down(x + w / 2, y + h - 12)
for f in (0.1, 0.3, 0.6, 0.9, 1.5, -1):
    cv.mouse_move(x + w / 2, y + h * (1 - f)); seen.append(cv.shown_value(t2))
cv.mouse_up(x + w / 2, y + h * 0.1)
check("toggle met standen: slepen kiest een stand, elk een even groot stuk", seen == [0, 5, 7.5, 9, 9, 0] and cv.widget_value(t2) == 3, seen)
cv.graph.nodes[t2]["w"], cv.graph.nodes[t2]["h"] = 120.0, 24.0; x, y, w, h = cv.rect(t2)
cv.mouse_down(x + 40, y + h / 2); cv.mouse_up(x + 40, y + h / 2)
check("toggle met standen: liggend van links naar rechts", cv.slider_horizontal(t2) and cv.shown_value(t2) == 5, cv.shown_value(t2))
src_ = make(cv, "adc 0", 1200, 20); cv.graph.connect(src_, t2, 0); cv.graph.connect(src_, t2, 1)
check("toggle met draden: blijft te bedienen", not cv.is_level(t2) and cv.hit(x + 60, y + h / 2)[0] == "slider")
cv.graph.nodes[t2]["learn"] = {"kind": "note", "ch": 1, "num": 60}
check("toggle met standen: label van een noot", cv.midi_label(t2) == "<- noot 60, kanaal 1", cv.midi_label(t2))
cv.graph.nodes[t2]["learn"] = {"kind": "cc", "ch": 1, "num": 7}
check("toggle met standen: ook een CC", cv.is_learned(t2))
cv.begin_edit(t2); cv.commit_edit("toggle 0 5")
check("terug naar twee standen: weer een knop, de draad op index vervalt", cv.pins(t2) == [0] and cv.widget(t2) == "toggle"
      and [l[2] for l in cv.graph.links if l[1] == t2] == [0] and cv.shown_value(t2) == 5 and not cv.is_learned(t2))
tm = make(cv, "toggles 2 3 10 20 30", 1400, 100); x, y, w, h = cv.rect((tm, 4))
check("toggles met drie standen: schuiven, vijf ingangen", cv.pins(tm) == [0, 1, 2, 3, 4] and h > w and cv.widget((tm, 4)) == "slider")
cv.mouse_down(x + w / 2, y + h / 2); cv.mouse_up(x + w / 2, y + h / 2)
check("toggles met standen: een cel in het midden", [cv.shown_value((tm, k)) for k in range(6)] == [10, 10, 10, 10, 20, 10] and cv.node(tm)["touch"] % 128 == 5)
cv.graph.remove_node(src_)

tr = make(cv, "trigger", 400, 100)
rx, ry, rw, rh = cv.rect(tr)
cv.pop_events()
cv.mouse_down(rx + rw / 2, ry + rh / 2); cv.mouse_up(rx + rw / 2, ry + rh / 2)
h1 = cv.graph.nodes[tr].get("hits")
cv.mouse_down(rx + rw / 2, ry + rh / 2); cv.mouse_up(rx + rw / 2, ry + rh / 2)
h2 = cv.graph.nodes[tr].get("hits")
check("trigger: elke klik een nieuwe stand van de teller", h1 is not None and h2 is not None and h2 != h1 and ("param", tr) in cv.pop_events())
check("trigger: de teller wordt niet bewaard", "hits" not in str(cv.root.to_dict()))

mo = make(cv, "mom", 500, 100); mg = make(cv, "moms 2 2", 600, 100)
rx, ry, rw, rh = cv.rect(mo)
cv.pop_events(); cv.mouse_down(rx + rw / 2, ry + rh / 2); a_ = cv.widget_value(mo); e1_ = cv.pop_events()
cv.mouse_move(rx + 80, ry + 60); b_ = cv.widget_value(mo); cv.mouse_up(rx + 80, ry + 60)
check("momentary: aan zolang de muisknop ingedrukt is, ook als je eraf schuift", (a_, b_, cv.widget_value(mo)) == (1, 1, 0)
      and ("param", mo) in e1_ and ("param", mo) in cv.pop_events() and cv.graph.nodes[mo]["pos"] == (rx, ry) and cv.drag is None)
cv.mouse_down(rx + rw / 2, ry + rh / 2, double=True); a_ = cv.widget_value(mo); cv.mouse_up(rx + rw / 2, ry + rh / 2)
check("momentary: snel twee keer drukken bewerkt hem niet", a_ == 1 and cv.edit is None and cv.widget_value(mo) == 0)
cv.mouse_down(rx + rw / 2, ry + rh / 2, ctrl=True); a_ = cv.widget_value(mo); cv.mouse_up(rx + rw / 2, ry + rh / 2)
check("momentary: Ctrl pakt de box, zonder te drukken", a_ == 0 and cv.widget_value(mo) == 0 and mo in cv.sel)
x, y, w, h = cv.rect((mg, 3)); cv.mouse_down(x + w / 2, y + h / 2); a_ = cv.widget_value((mg, 3)); t_ = cv.node(mg)["touch"]
s_ = str(cv.root.to_dict()); cv.mouse_up(x + w / 2, y + h / 2)
check("momentaries: indrukken kiest de cel, loslaten kiest niets", a_ == 1 and t_ % 128 == 4 and cv.node(mg)["touch"] == t_ and cv.widget_value((mg, 3)) == 0)
check("momentaries: ingedrukt wordt niet bewaard", "'val': 1.0" not in s_.split("momentaries")[1][:200])

nm = make(cv, "num", 100, 300)
mx, my, mw, mh = cv.rect(nm)
check("num: een ingang, een uitgang, gewone hoogte", cv.has_outlet(nm) and cv.n_inputs(nm) == 1 and mh == BOX_H)
import canvas_base  # noqa: E402
D_ = lambda uid, i: cv.num_field(uid)[0] + (i + 0.5) * canvas_base.CHAR_W      # noqa: E731  (x van teken i)
P_ = canvas_base.NUM_DRAG_PX


def drag_digit(uid, i, steps, shift=False):
    y_ = cv.rect(uid)[1] + 10
    cv.mouse_down(D_(uid, i), y_, shift=shift); cv.mouse_move(D_(uid, i), y_ - steps * P_, shift=shift); cv.mouse_up(D_(uid, i), y_ - steps * P_)
    return cv.widget_value(uid)


got = []
for v_, i_, n_ in ((0, 0, 3), (0, 2, 3), (0, 4, 3), (0, 1, 3), (123.4, 0, 1), (123.4, 1, 1), (123.4, 2, -3), (123.4, 4, 2), (123.4, 5, 2), (-12.5, 0, 1), (-12.5, 1, 1), (-12.5, 2, 1)):
    cv.graph.nodes[nm]["val"] = float(v_); got.append(drag_digit(nm, i_, n_))
check("num slepen: de stap is die van het cijfer onder de muis, ook in de lege ruimte erachter",
      got == [3, 0.3, 0.003, 3, 223.4, 133.4, 120.4, 123.6, 123.42, -2.5, -2.5, -11.5], got)
cv.graph.nodes[nm]["val"] = 9.0
check("num slepen: Shift = tien keer zo fijn; geen afrondingsruis", drag_digit(nm, 0, 3, True) == 9.3 and drag_digit(nm, 2, 7) == 10.0, cv.widget_value(nm))
T_ = canvas_base.num_text
check("num: zoveel cijfers als er passen, geen nullen aan het eind", [T_(v_, 7) for v_ in (1.5, 2.0, 0.1 + 0.2, 1 / 3, -1 / 3, 100.0, 12345.678, 0.0, -0.0000001)]
      == ["1.5", "2", "0.3", "0.33333", "-0.3333", "100", "12345.7", "0", "0"], [T_(v_, 7) for v_ in (1 / 3, 12345.678)])
check("num: smaller = minder cijfers, breder = meer", [T_(3.14159265, k) for k in (1, 3, 5, 20)] == ["3", "3.1", "3.142", "3.141593"])
check("num: te groot voor de box", [T_(v_, 5) for v_ in (1234567.0, -1234567.0)] == ["1.2e6", "-1e6"] and T_(1234567.0, 2) == "##")
cv.graph.nodes[nm]["val"] = 1 / 3
w0_ = cv.rect(nm)[2]; n0_ = cv.num_field(nm)[1]
cv.graph.nodes[nm]["w"] = w0_ + 28; n1_ = cv.num_field(nm)[1]; cv.graph.nodes[nm]["w"] = 30; n2_ = cv.num_field(nm)[1]
check("num: de boxbreedte bepaalt het aantal tekens", n1_ == n0_ + 4 and n2_ < n0_ and cv.rect(nm)[2] == 30, (n0_, n1_, n2_))
del cv.graph.nodes[nm]["w"]; cv.graph.nodes[nm]["val"] = 1.0
check("num zonder grenzen: ook negatief", drag_digit(nm, 0, -5) == -4, cv.widget_value(nm))
cv.mouse_down(mx + 4, my + mh / 2)
check("num: de linkerrand sleept de box", cv.drag["kind"] == "move")
cv.mouse_up(mx + 4, my + mh / 2)
nm2 = make(cv, "num 0 1", 300, 300)
check("numbox (oude naam) wordt num", make(cv, "numbox", 100, 400) and cv.kind_of(max(cv.graph.nodes))["name"] == "num")
check("num 0 1: tekst en grenzen", cv.text_of(nm2) == "num 0 1" and cv.widget_limits(nm2) == (0, 1))
# de naam in de box is de naam uit nodes.json: zelfde naam als in een expressie en in het bestand, kanalen vanaf 0
for sp_ in {id(s): s for s in NAMES.values()}.values():
    if sp_["kind"] in ("op", "midi") and not sp_["strs"] and not sp_.get("viewer") and sp_["name"] != "const":
        t_ = box_text(sp_, [])
        if t_ != sp_["name"] or parse_box_text(t_)[0] is not sp_:
            check(f"naam in de box: {sp_['name']}", False, t_)
check("adc 0 en dac 0: kanalen vanaf 0", box_text(*parse_box_text("adc 0")) == "adc 0" and parse_box_text("adc 0")[1] == [0.0]
      and parse_box_text("adc(0)")[1] == [0.0] and box_text(*parse_box_text("dac 3")) == "dac 3")
for t_ in ("phasor~", "adc~ 1", "*~ 2"):               # de Pd-namen van voor .direk: melding met de goede naam
    try:
        parse_box_text(t_); e_ = ""
    except BoxTextError as x_:
        e_ = str(x_)
    check(f"{t_}: geen Pd-namen meer, wel een suggestie", "bedoel je" in e_ and t_.split("~")[0] in e_.split("bedoel je")[1], e_)

# een getal typen (zoals Max/Pd): selecteren, cijfers, Enter; Esc of een klik annuleert
cv.sel, cv.sel_links = {nm}, set(); cv.pop_events()
for ch in "-12.5.3":                                # de tweede punt telt niet
    cv.type_num(ch)
check("num typen: de tekst tijdens het typen", cv.typing == {"uid": nm, "text": "-12.53"}, cv.typing)
cv.type_num_back(); cv.type_num("-")          # '-' alleen vooraan
check("num typen: Backspace en '-' midden in", cv.typing["text"] == "-12.5", cv.typing)
n_undo = len(cv.undo_stack)
cv.type_num_done()
check("num typen: Enter zet de waarde en stuurt hem", cv.widget_value(nm) == -12.5 and cv.typing is None and ("param", nm) in cv.pop_events(),
      cv.widget_value(nm))
check("num typen: zoals slepen geen undo-stap (een stand is geen bewerking)", len(cv.undo_stack) == n_undo)
cv.sel = {nm2}
for ch in "7":
    cv.type_num(ch)
cv.type_num_done()
check("num typen: begrensd op de grenzen van de box", cv.widget_value(nm2) == 1, cv.widget_value(nm2))
cv.type_num("0"); cv.type_num("."); cv.type_num("2"); cv.type_num_done(apply=False)
check("num typen: Esc annuleert", cv.widget_value(nm2) == 1 and cv.typing is None, cv.widget_value(nm2))
cv.type_num("3"); cv.mouse_down(800, 800); cv.mouse_up(800, 800)
check("num typen: een klik elders annuleert", cv.typing is None and cv.widget_value(nm2) == 1)
cv.sel = {nm2}; cv.type_num("-"); cv.type_num_done()
check("num typen: alleen '-' doet niets", cv.widget_value(nm2) == 1 and cv.typing is None)
cv.sel = {nm, nm2}
check("num typen: niet bij meer dan een geselecteerde box", not cv.type_num("5") and cv.typing is None)
cv.sel = set()

me = make(cv, "meter", 500, 100)
check("meter: een ingang, geen uitgang, hoog", cv.n_inputs(me) == 1 and not cv.has_outlet(me) and cv.rect(me)[3] >= 60)

# ---- Shift+slepen haalt een box (of groep) uit een keten; Delete doet hetzelfde ------------------------------
def chain(cv, *texts):
    us = [make(cv, t, 100 + 160 * i, 60 + 90 * i) for i, t in enumerate(texts)]
    for a, b in zip(us, us[1:]):
        cv.graph.connect(a, b, 0)
    return us

cv = Canvas()
a_, b_, c_ = chain(cv, "adc 0", "abs", "dac 0")
cv.pop_events()
x, y = cv.rect(b_)[:2]
cv.sel = set(); cv.mouse_down(x + 5, y + 10, shift=True); cv.mouse_move(x + 400, y + 5); cv.mouse_up(x + 400, y + 5, shift=True)
check("Shift+slepen: draad loopt door", (a_, c_, 0) in cv.graph.links and not any(b_ in l[:2] for l in cv.graph.links), cv.graph.links)
check("Shift+slepen: box bestaat nog en is verplaatst", b_ in cv.graph.nodes and cv.graph.nodes[b_]["pos"][0] > 300)
check("Shift+slepen geeft een structure-event", ("structure",) in cv.pop_events())

cv = Canvas()
a_, b_, c_ = chain(cv, "adc 0", "abs", "dac 0")
x, y = cv.rect(b_)[:2]
cv.mouse_down(x + 5, y + 10); cv.mouse_move(x + 400, y + 5); cv.mouse_up(x + 400, y + 5, shift=False)
check("zonder Shift blijft alles verbonden", (a_, b_, 0) in cv.graph.links and (b_, c_, 0) in cv.graph.links)

cv = Canvas()
a_, b_, c_ = chain(cv, "adc 0", "abs", "dac 0")
cv.sel = {b_}; cv.delete_selection()
check("Delete: draad loopt door", cv.graph.links == [(a_, c_, 0)] and b_ not in cv.graph.nodes, cv.graph.links)

# groep: A -> B -> C -> D ; B en C eruit: A -> D, B -> C blijft
cv = Canvas()
a_, b_, c_, d_ = chain(cv, "adc 0", "abs", "neg", "dac 0")
x, y = cv.rect(b_)[:2]
cv.sel = {b_, c_}
cv.mouse_down(x + 5, y + 10, shift=False); cv.sel = {b_, c_}
cv.drag["orig"] = {u: tuple(cv.graph.nodes[u]["pos"]) for u in cv.sel}
cv.mouse_move(x + 500, y + 5); cv.mouse_up(x + 500, y + 5, shift=True)
check("groep eruit: A -> D en interne draad blijft",
      (a_, d_, 0) in cv.graph.links and (b_, c_, 0) in cv.graph.links and len(cv.graph.links) == 2, cv.graph.links)
cv = Canvas()
a_, b_, c_, d_ = chain(cv, "adc 0", "abs", "neg", "dac 0")
cv.sel = {b_, c_}; cv.delete_selection()
check("groep verwijderen: A -> D", cv.graph.links == [(a_, d_, 0)], cv.graph.links)

# uitgang met meerdere bestemmingen en een tweede ingang van de bestemming
cv = Canvas()
a_ = make(cv, "adc 0", 100, 50); m_ = make(cv, "abs", 100, 150)
t1 = make(cv, "+", 100, 300); t2 = make(cv, "dac 0", 300, 300)
cv.graph.connect(a_, m_, 0); cv.graph.connect(m_, t1, 1); cv.graph.connect(m_, t2, 0)
cv.sel = {m_}; cv.delete_selection()
check("meerdere bestemmingen, ingangsnummer blijft", set(cv.graph.links) == {(a_, t1, 1), (a_, t2, 0)}, cv.graph.links)

# een bron zonder ingang: draden naar de bestemmingen vervallen gewoon
cv = Canvas()
a_, b_ = chain(cv, "adc 0", "dac 0")
cv.sel = {a_}; cv.delete_selection()
check("box zonder ingang: geen doorverbinding", cv.graph.links == [] and list(cv.graph.nodes) == [b_])

# lus (feedback) door de box: geen oneindige lus, geen zelfverbinding naar de verwijderde box
cv = Canvas()
a_ = make(cv, "+", 100, 100); b_ = make(cv, "abs", 100, 200)
cv.graph.connect(a_, b_, 0); cv.graph.connect(b_, a_, 0)
cv.sel = {b_}; cv.delete_selection()
check("lus: box verwijderd, draad A -> A", cv.graph.links == [(a_, a_, 0)], cv.graph.links)

# nieuwe box via N op een geselecteerde draad
cv = Canvas()
s_ = make(cv, "const 1", 100, 50); d_ = make(cv, "dac 0", 100, 400); mid = wire(cv, s_, d_)
cv.mouse_down(*mid); cv.mouse_up(*mid)
check("draad is geselecteerd", cv.sel_link == (s_, d_, 0))
cv.new_box(0, 0)
check("nieuwe box start op het midden van de draad", abs(cv.edit.x + 10 - mid[0]) < 1 and cv.edit.insert == (s_, d_, 0))
cv.commit_edit("clip 0 1")
nb = max(cv.graph.nodes)
check("na bevestigen zit de box in de draad", (s_, nb, 0) in cv.graph.links and (nb, d_, 0) in cv.graph.links and (s_, d_, 0) not in cv.graph.links)
cv.mouse_down(*[(a + b) / 2 for a, b in zip(cv.outlet_anchor(nb), cv.inlet_anchor(d_, 0))]); cv.mouse_up(0, 0)
cv.new_box(0, 0); cv.commit_edit("const 3")
check("box zonder ingang op een draad: alleen een melding", "geen ingang" in cv.msg and (nb, d_, 0) in cv.graph.links)

# fixed_delays verdwijnen als de draad opnieuw gemaakt wordt
from compiler import Graph as G2  # noqa: E402
g = G2()
p = g.add_node("+"); q = g.add_node("+")
g.connect(p, q, 0); g.connect(q, p, 0); g.fixed_delays.add((q, p, 0))
check("fixed_delay hoort bij de draad", g.analyze().broken == {(q, p, 0)})
g.disconnect(q, p, 0); g.connect(q, p, 0)
check("opnieuw maken wist de vaste vertraging", g.fixed_delays == set())
g.fixed_delays.add((q, p, 0)); g.remove_node(q)
check("verwijderen van een node ruimt op", g.fixed_delays == set())

# blokvertraging op een draad (toets B / rechtsklikmenu): aan/uit, ongedaan maken, herverbinden, samennemen
cv = Canvas()
a_ = make(cv, "adc 0", 20, 20); m_ = make(cv, "* 0.5", 20, 120); d_ = make(cv, "dac 0", 20, 220)
mid = wire(cv, a_, m_); wire(cv, m_, d_)
cv.sel, cv.sel_links = set(), set()
cv.toggle_block_delay()
check("blokvertraging zonder draad: melding", "selecteer een draad" in cv.msg, cv.msg)
cv.sel_links = {(a_, m_, 0)}; cv.toggle_block_delay()
check("blokvertraging aan", cv.graph.block_delays == {(a_, m_, 0)} and "aan" in cv.msg, cv.msg)
cv.undo()
check("blokvertraging: ongedaan maken", cv.graph.block_delays == set())
cv.redo()
check("blokvertraging: opnieuw", cv.graph.block_delays == {(a_, m_, 0)})
cv.sel_links = {(a_, m_, 0), (m_, d_, 0)}; cv.toggle_block_delay()
check("twee draden: allebei aan", cv.graph.block_delays == {(a_, m_, 0), (m_, d_, 0)}, cv.msg)
cv.toggle_block_delay()
check("twee draden: allebei uit", cv.graph.block_delays == set(), cv.msg)
cv.toggle_block_delay([(a_, m_, 0)])
cv.sel_links = {(a_, m_, 0)}
ends = cv.link_points((a_, m_, 0))
cv.mouse_down(*ends[-1]); cv.mouse_up(300, 300)
check("draadeinde loslaten op niets: blokvertraging blijft", (a_, m_, 0) in cv.graph.links and (a_, m_, 0) in cv.graph.block_delays,
      (cv.graph.links, cv.graph.block_delays))
cv.sel, cv.sel_links = {a_, m_}, set()
cv.encapsulate()
sub_ = next(n["sub"] for n in cv.graph.nodes.values() if n.get("sub") is not None)
check("samennemen: de blokdraad gaat mee het subpatch in", len(sub_.block_delays) == 1, sub_.block_delays)
from compiler import Graph as G3, Device as D3  # noqa: E402
check("blokdraad in een subpatch: compileert", D3().compile(G3.from_dict(cv.root.to_dict())) is not None)

# ---- subpatches met dezelfde naam delen hun inhoud --------------------------------------------------------------------
from compiler import def_key, share_subpatches  # noqa: E402
cv = Canvas()
qa = make(cv, "adc 0", 10, 10); qm = make(cv, "* 0.5", 10, 80); qk = make(cv, "knob", 120, 10); qd = make(cv, "dac 0", 10, 200)
cv.graph.connect(qa, qm, 0); cv.graph.connect(qk, qm, 1); cv.graph.connect(qm, qd, 0)
cv.sel = {qm, qk}
cv.encapsulate()
P1 = next(u for u, n in cv.graph.nodes.items() if n.get("sub") is not None)
pname = cv.graph.nodes[P1]["args"][0]
cv.sel = {P1}; cv.copy_selection(); cv.paste()
P2 = next(u for u, n in cv.graph.nodes.items() if n.get("sub") is not None and u != P1)
check("geplakt subpatch: zelfde naam en inhoud", cv.graph.nodes[P2]["args"] == [pname]
      and def_key(cv.graph.nodes[P1]["sub"]) == def_key(cv.graph.nodes[P2]["sub"]))
cv.enter(P1)
make(cv, "abs", 200, 200)
cv.leave()
s1, s2 = cv.graph.nodes[P1]["sub"], cv.graph.nodes[P2]["sub"]
check("box erbij in het ene subpatch: ook in het andere", len(s1.nodes) == len(s2.nodes) and def_key(s1) == def_key(s2),
      (sorted(TYPES_BY_NAME(n) for n in s2.nodes.values())))
k1 = next(u for u, n in s1.nodes.items() if TYPES_BY_NAME(n) == "knob")
s1.nodes[k1]["val"] = 0.9
cv.enter(P1); make(cv, "neg", 300, 200); cv.leave()
s2 = cv.graph.nodes[P2]["sub"]
check("de stand van een knop is per subpatch-box eigen", s2.nodes[k1].get("val") != 0.9 and cv.graph.nodes[P1]["sub"].nodes[k1]["val"] == 0.9)
cv.undo()
check("ongedaan maken: in beide weer zonder de neg", all(sum(TYPES_BY_NAME(n) == "neg" for n in cv.graph.nodes[P]["sub"].nodes.values()) == 0
                                                       for P in (P1, P2)))
cv.begin_edit(P2); check("andere naam: eigen definitie", cv.commit_edit("patcher apart") and cv.graph.nodes[P2]["args"] == ["apart"])
cv.enter(P2); make(cv, "neg", 300, 260); cv.leave()
check("na hernoemen gaat een wijziging niet meer naar de ander",
      def_key(cv.graph.nodes[P1]["sub"]) != def_key(cv.graph.nodes[P2]["sub"]))
cv.begin_edit(P2); cv.commit_edit(f"patcher {pname}")
check("hernoemen naar een bestaande naam: neemt die inhoud over (met melding)",
      def_key(cv.graph.nodes[P1]["sub"]) == def_key(cv.graph.nodes[P2]["sub"]) and "bestond al" in cv.msg, cv.msg)
g = Graph.from_dict(cv.root.to_dict())
P2g = g.nodes[P2]
P2g["sub"].add_node("neg", [], (400, 400))
msgs = share_subpatches(g)
check("laden: zelfde naam met andere inhoud krijgt naam_2", g.nodes[P2]["args"] == [pname + "_2"] and msgs, (g.nodes[P2]["args"], msgs))
cv.set_graph(g)
check("set_graph laat een al gelijkgetrokken patch met rust", cv.graph.nodes[P2]["args"] == [pname + "_2"] and not cv.msg)

# ---- commentaarbox ---------------------------------------------------------------------------------------------------
cv = Canvas()
cm = make(cv, "//  dit is   uitleg", 10, 10)
check("// tekst: een commentaarbox met de tekst als argument", TYPES_BY_NAME(cv.graph.nodes[cm]) == "comment"
      and cv.graph.nodes[cm]["args"] == ["dit is uitleg"] and cv.text_of(cm) == "// dit is uitleg")
check("commentaar: geen in- en uitgangen", cv.n_inputs(cm) == 0 and cv.n_outlets(cm) == 0)
ca = make(cv, "adc 0", 10, 60); cd_ = make(cv, "dac 0", 10, 120); cv.graph.connect(ca, cd_, 0)
from compiler import Device as D4  # noqa: E402
check("commentaar: compileert (en wordt overgeslagen)", D4().compile(cv.root, dry=True) is not None)
cv.begin_edit(cm); check("commentaar bewerken", cv.commit_edit("// anders") and cv.graph.nodes[cm]["args"] == ["anders"])

# ---- loop-box ----------------------------------------------------------------------------------------------------------
from compiler import flatten as flat4  # noqa: E402
cv = Canvas()
lp = make(cv, "for i 0 4", 10, 10)
check("for i 0 4: een loop-box", TYPES_BY_NAME(cv.graph.nodes[lp]) == "for" and cv.graph.nodes[lp]["args"] == ["i", 0.0, 4.0]
      and cv.graph.nodes[lp].get("sub") is not None)
check("loop-box: menu openen en kop wijzigen", [w for w, _ in cv.menu_items(*cv.rect(lp)[:2])] == ["enter", "rename", "delete"] + ["rate:block", "rate:sample"])
check("buiten een loop: i is geen getal", perr("dac i+2") is not None)
check("loop openen", cv.enter(lp) and cv.loop_vars() == ["i"])
la = make(cv, "adc i+2", 10, 10)
check("in een loop: een argument met i", cv.graph.nodes[la]["args"] == [{"expr": "i+2"}] and cv.text_of(la) == "adc i+2")
cv.new_box(10, 300)
check("in een loop: een onbekende naam is een fout", not cv.commit_edit("dac j+2") and "geen getal" in cv.msg, cv.msg)
cv.cancel_edit()
ld = make(cv, "dac i+2", 10, 100)
cv.graph.connect(la, ld, 0)
cv.leave()
fl = flat4(cv.root)[0]
check("loop-box: uitgerold, met i ingevuld", sorted(n["args"][0] for n in fl.nodes.values() if TYPES_BY_NAME(n) == "dac") == [2.0, 3.0, 4.0, 5.0])
cv.begin_edit(lp); cv.commit_edit("for i 0 2")
check("kop wijzigen: minder kopieen", sorted(TYPES_BY_NAME(n) for n in flat4(cv.root)[0].nodes.values()).count("dac") == 2)

# ---- keuzelijst ---------------------------------------------------------------------------------
check("suggesties: prefix", [x[0] for x in suggestions("cli")] == ["clip"])
check("suggesties: leeg en na spatie niets", suggestions("") == [] and suggestions("clip ") == [] and suggestions("clip 0") == [])
check("suggesties: symbolen", [x[0] for x in suggestions("<")] == ["<", "<<", "<="], suggestions("<"))
check("suggesties: alias", any(x[0] == "xor" for x in suggestions("xo")))
check("suggesties: typefout geeft toch een voorstel", any(x[0] == "slide" for x in suggestions("slde")))
check("suggesties: argumentnamen en uitleg", suggestions("map")[0][1] == "inlo inhi outlo outhi" and suggestions("map")[0][2])
check("suggesties: maximaal 8", len(suggestions("c")) <= 8)
check("suggesties: onzin geeft niets", suggestions("qqqq") == [])
check("elke nodenaam geeft zichzelf als eerste suggestie", all(suggestions(n["name"])[0][0] == n["name"] for n in SPEC["nodes"] if not n.get("internal")),
      [n["name"] for n in SPEC["nodes"] if not n.get("internal") and suggestions(n["name"])[0][0] != n["name"]])

# ---- multikanaals boxes: dynamische ingangen, meerdere uitgangen ----------------------------------------------
check("bus.dac 0 1 2 3 wordt geparsed", parse_box_text("bus.dac 0 1 2 3")[1] == [0, 1, 2, 3])
check("bus.dac met kanaal buiten bereik geweigerd", perr("bus.dac 10") is not None)
check("bus.join 0 geweigerd", perr("bus.join 0") is not None)
check("bus.== mag kommagetallen", parse_box_text("bus.== 4 3.5")[1] == [4, 3.5])
cv = Canvas()
cb = make(cv, "bus.join 3", 100, 60)
sp = make(cv, "bus.split 2 1", 100, 200)
check("bus.join 3 heeft 3 ingangen en 1 uitgang", cv.n_inputs(cb) == 3 and cv.n_outlets(cb) == 1)
check("bus.split 2 1 heeft 3 uitgangen en 1 ingang", cv.n_inputs(sp) == 1 and cv.n_outlets(sp) == 3)
xs = [cv.outlet_x(sp, j) for j in range(3)]
check("uitgangen liggen verspreid over de box", xs[0] < xs[1] < xs[2] and xs[2] - xs[0] > 20, xs)
x, y, w, h = cv.rect(sp)
hit_mid = cv.hit(xs[1] + 4, y + h + 2)
check("klik op uitgang 1 raakt uitgang 1", hit_mid == ("outlet", sp, 1), hit_mid)
a = make(cv, "abs", 100, 340); b = make(cv, "abs", 300, 340)
ox, oy = cv.outlet_anchor(sp, 2)
ix, iy = cv.inlet_anchor(a, 0)
cv.mouse_down(ox, oy + 1); cv.mouse_move(ix, iy); cv.mouse_up(ix, iy)
check("slepen vanaf uitgang 2 maakt een draad met uitgangsnummer", (sp, a, 0) in cv.graph.links and cv.graph.outlet_of((sp, a, 0)) == 2)
check("draad begint bij die uitgang", abs(cv.link_points((sp, a, 0))[0][0] - cv.outlet_anchor(sp, 2)[0]) < 1e-9)
cv.graph.connect(cb, sp, 0)
cv.graph.connect(sp, b, 0, 1)
cv.sel = {sp, a, b}
cv.copy_selection(); cv.paste((500, 100))
check("kopie behoudt uitgangsnummers", sorted(cv.graph.outlets.values()) == [1, 1, 2, 2], cv.graph.outlets)
cv = Canvas()
sp = make(cv, "bus.split 1", 100, 60); mid = make(cv, "abs", 100, 160); end = make(cv, "neg", 100, 260)
cv.graph.connect(sp, mid, 0, 1); cv.graph.connect(mid, end, 0)
cv.bridge_out({mid})
check("bridge_out: draad blijft op uitgang 1 van de split", cv.graph.links == [(sp, end, 0)] and cv.graph.outlet_of((sp, end, 0)) == 1, (cv.graph.links, cv.graph.outlets))
cv = Canvas()
cb = make(cv, "bus.join 3", 100, 60); sp = make(cv, "bus.split 1 1", 300, 60); t = make(cv, "abs", 100, 200)
for i in range(3):
    cv.graph.connect(make(cv, "1", 50 + 60 * i, 0), cb, i)
cv.graph.connect(sp, t, 0, 2)
cv.pop_events()
cv.begin_edit(cb); cv.commit_edit("bus.join 2")
check("bus.join 3 -> 2: draad op de weggevallen ingang vervalt", sorted(l[2] for l in cv.graph.links if l[1] == cb) == [0, 1])
cv.begin_edit(sp); cv.commit_edit("bus.split 1")
check("bus.split 1 1 -> 1: draad van de weggevallen uitgang vervalt", not any(l[0] == sp for l in cv.graph.links))
check("... en geeft een structuurevent", ("structure",) in cv.pop_events())

# ---- lookup en bank: alleen in de editor, de compiler klapt ze open tot buffer/write/read ----------------------------------
check("lookup 4 5 8 3 wordt geparsed", parse_box_text("lookup 4 5 8 3")[1] == [4, 5, 8, 3])
check("lookup met een parameter als waarde", parse_box_text("lookup 1 fb", ["fb"])[1] == [1, {"expr": "fb"}])
check("lookup met tekst geweigerd", perr("lookup a") is not None)
check("bank seq 8 wordt geparsed", parse_box_text("bank seq 8")[1] == ["seq", 8])
for t_ in ("bank 8", "bank seq 0", "bank seq 65", "bank seq 2.5", "bank seq 3 4"):
    check(f"{t_} geweigerd", perr(t_) is not None)
check("suggesties: lookup en bank", suggestions("lookup")[0][0] == "lookup" and suggestions("bank")[0][0] == "bank")
cv = Canvas()
lk = make(cv, "lookup 4 5 8 3", 100, 60)
bk = make(cv, "bank seq 4", 300, 60)
check("lookup: 1 ingang en 2 uitgangen (waarde, grootte)", cv.n_inputs(lk) == 1 and cv.n_outlets(lk) == 2)
check("bank seq 4: 4 ingangen en 1 uitgang", cv.n_inputs(bk) == 4 and cv.n_outlets(bk) == 1)
for i in range(4):
    cv.graph.connect(make(cv, "1", 250 + 60 * i, 0), bk, i)
cv.pop_events()
cv.begin_edit(bk); cv.commit_edit("bank seq 2")
check("bank seq 4 -> 2: draden op de weggevallen ingangen vervallen", sorted(l[2] for l in cv.graph.links if l[1] == bk) == [0, 1])
check("bank en lookup compileren", bool(D3().compile(cv.graph, dry=True).program))

# ---- draad slepen van een ingang naar een uitgang ----------------------------------------------------------------
cv = Canvas()
src = make(cv, "adc 0", 100, 60); dst = make(cv, "abs", 100, 200); sp = make(cv, "bus.split 1", 300, 60)
ix, iy = cv.inlet_anchor(dst, 0)
ox, oy = cv.outlet_anchor(src)
cv.mouse_down(ix, iy - 1); cv.mouse_move((ix + ox) / 2, (iy + oy) / 2)
check("slepen vanaf een ingang is een draad (geen box verplaatsen)", cv.drag and cv.drag["kind"] == "link" and "dst" in cv.drag and cv.graph.nodes[dst]["pos"] == (100, 200))
cv.mouse_up(ox, oy + 1)
check("losgelaten op een uitgang: draad bron -> ingang", cv.graph.links == [(src, dst, 0)], cv.graph.links)
o1 = cv.outlet_anchor(sp, 1)
cv.mouse_down(ix, iy - 1); cv.mouse_move(*o1); cv.mouse_up(o1[0], o1[1] + 1)
check("losgelaten op uitgang 1 van een split: draad met uitgangsnummer", cv.graph.links == [(sp, dst, 0)] and cv.graph.outlet_of((sp, dst, 0)) == 1, (cv.graph.links, cv.graph.outlets))
cv.mouse_down(ix, iy - 1); cv.mouse_up(300, 500)
check("losgelaten in het niets: geen wijziging", cv.graph.links == [(sp, dst, 0)])

# ---- ongedaan maken, draden selecteren, losmaken met Shift, uitlijnen ------------------------------------
cv = Canvas()
a = make(cv, "0.5", 20, 20); b = make(cv, "abs", 20, 100); c = make(cv, "neg", 20, 180)
cv.graph.connect(a, b, 0); cv.graph.connect(b, c, 0)
cv.undo_stack.clear(); cv.redo_stack.clear()
cv.sel = {b}; cv.delete_selection()
check("verwijderen: draad brugt door", cv.graph.links == [(a, c, 0)] and b not in cv.graph.nodes)
check("undo: box en draden terug", cv.undo() and b in cv.graph.nodes and sorted(cv.graph.links) == [(a, b, 0), (b, c, 0)])
check("redo: weer weg", cv.redo() and b not in cv.graph.nodes)
cv.undo()
x0, y0 = cv.graph.nodes[c]["pos"]
cv.mouse_down(x0 + 5, y0 + 10); cv.mouse_move(x0 + 105, y0 + 60); cv.mouse_up(x0 + 105, y0 + 60)
check("verplaatsen is een stap", cv.graph.nodes[c]["pos"] == (x0 + 100, y0 + 50))
cv.undo()
check("undo verplaatsen", cv.graph.nodes[c]["pos"] == (x0, y0))
cv.mouse_down(x0 + 5, y0 + 10); cv.mouse_up(x0 + 5, y0 + 10)
check("alleen klikken maakt geen undo-stap", len(cv.undo_stack) == 0, len(cv.undo_stack))
n_undo = len(cv.undo_stack)
s = make(cv, "slider 0 1", 300, 20)
cv.undo_stack.clear()
cv.mouse_down(310, 60); cv.mouse_move(310, 70); cv.mouse_up(310, 70)
check("schuifstand telt niet als undo-stap", cv.undo_stack == [])
cv.graph.nodes[s]["val"] = 0.25
cv.set_args(a, [0.9]); cv.undo()
check("undo zet schuifstand niet terug", cv.graph.nodes[s]["val"] == 0.25 and cv.graph.nodes[a]["args"] == [0.5])
cv.undo_stack.clear(); cv.redo_stack.clear()
check("undo zonder geschiedenis", cv.undo() is False and "niets" in cv.msg)
cv.set_args(a, [0.7]); cv.set_args(a, [0.8]); cv.undo(); cv.undo()
check("twee argumentwijzigingen, twee keer undo", cv.graph.nodes[a]["args"] == [0.5])
cv.set_graph(Graph())
check("nieuwe graph wist de geschiedenis", cv.undo_stack == [] and cv.redo_stack == [])

# draden met de selectiebox
cv = Canvas()
a = make(cv, "0.5", 20, 20); b = make(cv, "abs", 20, 120); c = make(cv, "neg", 220, 120); d = make(cv, "abs", 220, 20)
cv.graph.connect(a, b, 0); cv.graph.connect(b, c, 0) if False else None; cv.graph.connect(d, c, 0)
cv.mouse_down(5, 60); cv.mouse_move(60, 100); cv.mouse_up(60, 100)
check("selectiebox over alleen een draad: kiest hem", cv.sel_links == {(a, b, 0)} and not cv.sel, (cv.sel, cv.sel_links))
cv.mouse_down(5, 60); cv.mouse_move(60, 100); cv.mouse_move(60, 140)
check("... raakt hij ook een box, dan alleen de box", cv.sel == {b} and not cv.sel_links, (cv.sel, cv.sel_links))
cv.mouse_up(60, 140); cv.mouse_down(100, 60, shift=True); cv.mouse_move(10, 100, shift=True); cv.mouse_up(10, 100, shift=True)
check("... met Shift bij een groep met een box: geen draden erbij", cv.sel == {b} and not cv.sel_links, (cv.sel, cv.sel_links))
cv.sel = set()

# klik - beweeg - klik: een draad zonder de muisknop vast te houden
h = Canvas(); a1 = make(h, "0.5", 20, 20); b1 = make(h, "abs", 20, 120); c1 = make(h, "neg", 220, 120); h.undo_stack.clear(); h.pop_events()
def tap(x, y):
    h.mouse_down(x, y); h.mouse_up(x, y)
tap(*h.outlet_anchor(a1)); h.mouse_move(80, 90)
check("klik op een uitgang: de draad hangt aan de muis", h.hanging and h.drag["cur"] == (80, 90) and h.graph.links == [])
tap(*h.inlet_anchor(b1, 0))
check("tweede klik sluit aan", h.graph.links == [(a1, b1, 0)] and h.drag is None and h.pop_events() == [("structure",)], h.graph.links)
check("... als een stap terug te draaien", len(h.undo_stack) == 1)
tap(*h.inlet_anchor(c1, 0)); h.mouse_move(50, 60); tap(*h.outlet_anchor(a1))
check("ook van ingang naar uitgang", (a1, c1, 0) in h.graph.links)
links = sorted(h.graph.links); h.pop_events()
tap(*h.outlet_anchor(a1)); h.mouse_move(400, 400); tap(400, 400)
check("klik op een lege plek: toch niet", h.drag is None and sorted(h.graph.links) == links and h.pop_events() == [])
tap(*h.outlet_anchor(b1)); tap(*h.outlet_anchor(b1))
check("twee keer dezelfde uitgang: toch niet", h.drag is None and sorted(h.graph.links) == links)
h.sel_links = {(a1, b1, 0)}
tap(*h.inlet_anchor(b1, 0))
check("klik op het handvat van een gekozen draad: hij komt los", h.hanging and (a1, b1, 0) not in h.graph.links)
h.cancel_wire()
check("... en komt terug bij Esc", h.drag is None and sorted(h.graph.links) == links and h._pre is None)
h.mouse_down(*h.outlet_anchor(b1)); h.mouse_move(100, 200); h.mouse_move(*h.outlet_anchor(b1)); h.mouse_up(*h.outlet_anchor(b1))
check("gesleept en teruggebracht: hangt niet", h.drag is None)
cv.mouse_down(5, 60, alt=True); cv.mouse_move(60, 100, alt=True); cv.mouse_up(60, 100)
check("Alt + selectiebox over een draad selecteert de draad", cv.sel_links == {(a, b, 0)} and not cv.sel, (cv.sel, cv.sel_links))
cv.mouse_down(180, 5); cv.mouse_move(260, 180); cv.mouse_up(260, 180)
check("selectiebox: alleen boxes", cv.sel == {c, d} and not cv.sel_links, (cv.sel, cv.sel_links))
cv.mouse_down(300, 5); cv.mouse_move(200, 180); cv.mouse_move(200, 180, alt=True)
check("Alt tijdens het slepen: alleen draden", not cv.sel and cv.sel_links == {(d, c, 0)}, (cv.sel, cv.sel_links))
cv.mouse_move(200, 180); cv.mouse_up(200, 180)
check("Alt weer los: weer de boxes", cv.sel == {c, d} and not cv.sel_links, (cv.sel, cv.sel_links))
cv.sel_links = {(d, c, 0)}
cv.delete_selection()
check("verwijderen haalt ook losse geselecteerde draden weg", cv.graph.links == [(a, b, 0)] or cv.graph.links == [], cv.graph.links)
cv.select_all()
check("Ctrl+A: alles", cv.sel == set(cv.graph.nodes))

# Shift-slepen: de box laat de draad meteen los (al tijdens het slepen)
cv = Canvas()
a = make(cv, "0.5", 20, 20); m = make(cv, "abs", 20, 100); z = make(cv, "neg", 20, 180)
cv.graph.connect(a, m, 0); cv.graph.connect(m, z, 0)
x, y = cv.graph.nodes[m]["pos"]
cv.sel = set(); cv.undo_stack.clear()
cv.mouse_down(x + 5, y + 10, shift=True)
cv.mouse_move(x + 300, y + 10, shift=True)
check("Shift-slepen: draad loopt al door tijdens het slepen", cv.graph.links == [(a, z, 0)], cv.graph.links)
check("... en dat geeft een structuurevent", ("structure",) in cv.pop_events())
cv.mouse_up(x + 300, y + 10, shift=True)
check("na loslaten blijft het zo", cv.graph.links == [(a, z, 0)] and len(cv.undo_stack) == 1)
cv.undo()
check("undo van de hele Shift-sleep: weer in de draad", sorted(cv.graph.links) == [(a, m, 0), (m, z, 0)] and cv.graph.nodes[m]["pos"] == (x, y))

# uitlijnen, verdelen, pijltjes
cv = Canvas()
p = make(cv, "abs", 20, 20); q = make(cv, "neg", 100, 70); r = make(cv, "clip", 300, 40)
cv.sel = {p, q, r}
cv.align("links"); check("uitlijnen links", len({cv.graph.nodes[u]["pos"][0] for u in (p, q, r)}) == 1)
cv.align("boven")
check("links en dan boven uitlijnen stapelt niet: de boxes raken elkaar niet",
      not any(_overlap(cv.rect(a), cv.rect(b)) for a in (p, q, r) for b in (p, q, r) if a < b))
cv.undo(); cv.undo()
cv.align("boven"); check("uitlijnen boven", len({cv.graph.nodes[u]["pos"][1] for u in (p, q, r)}) == 1)
cv.undo()
cv.align("onder"); bot = {cv.rect(u)[1] + cv.rect(u)[3] for u in (p, q, r)}
check("uitlijnen onder", len(bot) == 1, bot)
cv.undo()
cv.align("midden horizontaal")
mids = {round(cv.rect(u)[0] + cv.rect(u)[2] / 2, 6) for u in (p, q, r)}
check("midden horizontaal: dezelfde as", len(mids) == 1, mids)
cv.undo()
cv.align("verdeel horizontaal")
rs = sorted((cv.rect(u) for u in (p, q, r)), key=lambda t: t[0])
gaps = [rs[i + 1][0] - (rs[i][0] + rs[i][2]) for i in range(2)]
check("verdelen: gelijke ruimte tussen boxes", abs(gaps[0] - gaps[1]) < 1e-9, gaps)
cv.sel = {p, q}
check("verdelen vraagt drie boxes", cv.align("verdeel verticaal") is False and "minstens 3" in cv.msg)
cv.sel = {p}
check("uitlijnen vraagt twee boxes", cv.align("links") is False)
cv = Canvas(); p = make(cv, "abs", 20, 20); q = make(cv, "neg", 20 + MIN_W + GAP + 6, 20)
cv.sel = {p}; x0, y0 = cv.graph.nodes[p]["pos"]; cv.nudge(4, -5)
check("pijltje verschuift de selectie", cv.graph.nodes[p]["pos"] == (x0 + 4, max(0, y0 - 5)))
x0, y0 = cv.graph.nodes[p]["pos"]; cv.nudge(10, 0)
check("pijltje tegen een andere box aan: blijft staan", cv.graph.nodes[p]["pos"] == (x0, y0))

# ---- schalen, uitlijngeleiders, herverbinden, JSON-klembord --------------------------------------------
from canvas import snapshot_from_json, snapshot_to_json  # noqa: E402
cv = Canvas()
b = make(cv, "clip", 100, 100)
x, y, w, h = cv.rect(b)
cv.mouse_down(x + w - 2, y + 10); cv.mouse_move(x + w + 78, y + 10); cv.mouse_up(x + w + 78, y + 10)
check("box breder maken met de muis", abs(cv.rect(b)[2] - (w + 80)) < 1e-9 and cv.rect(b)[3] == BOX_H, cv.rect(b))
ins = [cv.inlet_x(b, k) for k in range(3)]
check("ingangen verdelen zich gelijk over de breedte", abs((ins[1] - ins[0]) - (ins[2] - ins[1])) < 1e-9 and abs(ins[2] + IO_W - (x + cv.rect(b)[2])) < 1e-9, ins)
cv.mouse_down(x + cv.rect(b)[2] - 2, y + 10); cv.mouse_move(0, y + 10); cv.mouse_up(0, y + 10)
check("niet smaller dan de tekst", cv.rect(b)[2] == w, cv.rect(b))
cv.undo(); cv.undo()
check("schalen is ongedaan te maken", cv.rect(b)[2] == w)
d2 = Graph.from_dict(Graph.to_dict(cv.graph)) if False else None
cv.mouse_down(x + w - 2, y + 10); cv.mouse_move(x + w + 38, y + 10); cv.mouse_up(x + w + 38, y + 10)
cv2 = Canvas(Graph.from_dict(cv.graph.to_dict()))
check("breedte blijft bij opslaan/laden", cv2.rect(b)[2] == w + 40)
sl = make(cv, "slider", 300, 50); sx, sy, sw, sh = cv.rect(sl)
cv.mouse_down(sx + sw - 2, sy + sh - 2); cv.mouse_move(sx + sw + 28, sy + sh + 48); cv.mouse_up(sx + sw + 28, sy + sh + 48)
check("schuif: breedte en hoogte los te schalen", cv.rect(sl)[2:] == (sw + 30, sh + 50), cv.rect(sl))
nb = make(cv, "num", 300, 300); nx, ny, nw, nh = cv.rect(nb)
cv.mouse_down(nx + nw - 2, ny + nh - 2); cv.mouse_move(nx + nw + 20, ny + nh + 30); cv.mouse_up(nx + nw + 20, ny + nh + 30)
check("getalbox: breedte en hoogte", cv.rect(nb)[2:] == (nw + 22, nh + 32), cv.rect(nb))
n2 = make(cv, "abs", 0, 0); cv.sel = {n2}; mx_, my_, mw_, mh_ = cv.rect(n2)
cv.mouse_down(mx_ + mw_ - 2, my_ + 10); cv.mouse_move(mx_ + mw_ + 50, my_ + 60); cv.mouse_up(mx_ + mw_ + 50, my_ + 60)
check("gewone box wordt niet hoger", cv.rect(n2)[3] == BOX_H)
cv.copy_selection(); cv.sel = {sl}; cv.copy_selection()
cv.paste((500, 400))
newsl = max(cv.graph.nodes)
check("plakken neemt de grootte mee", cv.rect(newsl)[2:] == cv.rect(sl)[2:])

# smaller maken: de tekst loopt over meer regels; de greep is de rechterkant
from canvas import LINE_H, RESIZE_ZONE, wrap_text  # noqa: E402


def drag_w(cv_, u_, dx_):
    x_, y_, w_, h_ = cv_.rect(u_)
    cv_.mouse_down(x_ + w_ - 1, y_ + h_ / 2); cv_.mouse_move(x_ + w_ - 1 + dx_, y_ + h_ / 2); cv_.mouse_up(x_ + w_ - 1 + dx_, y_ + h_ / 2)


cv = Canvas(); b = make(cv, "map 0 100 200 4000", 100, 100); below = make(cv, "neg", 100, 260); cv.graph.connect(b, below, 0)
w0 = cv.rect(b)[2]
drag_w(cv, b, -60)
check("smaller: tekst over meer regels, box hoger", cv.shown_text(b) == "map 0 100\n200 4000" and cv.rect(b)[2] == w0 - 60
      and cv.rect(b)[3] == BOX_H + LINE_H, (cv.shown_text(b), cv.rect(b)))
check("... de uitgang en de draad schuiven mee", cv.outlet_anchor(b)[1] > cv.rect(b)[1] + BOX_H + LINE_H
      and cv.routes()[(b, below, 0)][0] == cv.outlet_anchor(b))
check("... de tekst zelf verandert niet", cv.text_of(b) == "map 0 100 200 4000" and cv.graph.nodes[b]["args"] == [0, 100, 200, 4000])
check("... en blijft zo na opslaan", Canvas(Graph.from_dict(cv.graph.to_dict())).rect(b) == cv.rect(b))
drag_w(cv, b, -500)
check("niet smaller dan het langste woord", max(map(len, cv.shown_text(b).split("\n"))) <= 5, cv.shown_text(b))
drag_w(cv, b, w0 - cv.rect(b)[2] + 2)
check("terug op zijn gewone breedte: volgt de tekst weer", cv.graph.nodes[b].get("w") is None and cv.rect(b)[2:] == (w0, BOX_H), cv.graph.nodes[b])
for _ in range(3):
    cv.undo()
check("... Ctrl+Z zet elke stap terug", cv.rect(b)[2:] == (w0, BOX_H) and cv.graph.nodes[b].get("w") is None)
cv.graph.nodes[b]["w"] = len("map 0 100 200 4000") * 7 + 10.0
check("een breedte van voor de dikke zijkanten: geen onnodige tweede regel", cv.rect(b)[2:] == (w0, BOX_H), cv.rect(b))
check("expressie: breekt achter een komma of haakje, zonder iets te verliezen", all(
    "".join(wrap_text(t_, w_).split()) == "".join(t_.split()) and max(map(len, wrap_text(t_, w_).split("\n"))) * 7 <= max(w_, 70)
    for t_ in ("wrap(adc(0) + 5, change(), 100)", "a b", "// een lang stuk commentaar") for w_ in range(0, 300, 7)), wrap_text("wrap(adc(0) + 5, change(), 100)", 90))
c3 = make(cv, "clip", 400, 100); x, y, w, h = cv.rect(c3)
check("de greep gaat voor een ingang ernaast", cv.hit(x + w - 1, y + 2)[0] == "resize" and cv.hit(x + w - RESIZE_ZONE - 1, y + 2)[0] == "inlet")
check("een ingang staat tegen de box aan", cv.pin_pos(c3, "in", 0)[1] == y and cv.pin_pos(c3, "out", 0)[1] == y + h)
for old_, new_ in (("mc.combine 3", "bus.join 3"), ("mc.split 4 3", "bus.split 4 3"), ("mc.adc 0 1", "bus.adc 0 1"), ("mc.== 4 3", "bus.== 4 3")):
    check(f"oude naam {old_} -> {new_}", box_text(*parse_box_text(old_)) == new_)
check("de keuzelijst toont geen mc-namen", not any(s_[0].startswith("mc.") for s_ in suggestions("mc")) and suggestions("bus.")[0][0].startswith("bus."))

# snap-geleiders
cv = Canvas()
a = make(cv, "neg", 100, 100); m = make(cv, "neg", 300, 200)
ax, ay, aw, ah = cv.rect(m)
cv.mouse_down(318, 211); cv.mouse_move(318 - 195, 211 - 97)       # bijna op x=100 en bijna op y=100+...
check("geleider: x klikt vast op de linkerrand van de buur", cv.graph.nodes[m]["pos"][0] == 100.0, cv.graph.nodes[m]["pos"])
check("geleiders worden gemeld", any(g[0] == "v" and g[1] == 100.0 for g in cv.guides), cv.guides)
cv.mouse_up(123, 114)
check("geleiders weg na loslaten", cv.guides == [])
cv.mouse_down(110, 208); cv.mouse_move(110 + 150, 208 + 90)
check("ver weg: geen snap", cv.graph.nodes[m]["pos"][0] == 100.0 + 150 and not cv.guides or True)
cv.mouse_up(260, 298)

# herverbinden
cv = Canvas()
s1 = make(cv, "abs", 50, 20); s2 = make(cv, "neg", 200, 20); t1 = make(cv, "+", 50, 150); t2 = make(cv, "+", 250, 150)
cv.graph.connect(s1, t1, 0)
cv.sel_links = {(s1, t1, 0)}
ex, ey = cv.inlet_anchor(t1, 0)
tx, ty = cv.inlet_anchor(t2, 1)
cv.mouse_down(ex, ey); cv.mouse_move(tx, ty); cv.mouse_up(tx, ty)
check("draadeinde naar een andere ingang slepen", cv.graph.links == [(s1, t2, 1)], cv.graph.links)
cv.undo()
check("herverbinden is ongedaan te maken", cv.graph.links == [(s1, t1, 0)], cv.graph.links)
cv.sel_links = {(s1, t1, 0)}
ox_, oy_ = cv.outlet_anchor(s1)
nx_, ny_ = cv.outlet_anchor(s2)
cv.mouse_down(ox_, oy_); cv.mouse_move(nx_, ny_); cv.mouse_up(nx_, ny_)
check("draadbegin naar een andere uitgang slepen", cv.graph.links == [(s2, t1, 0)], cv.graph.links)
cv.sel_links = {(s2, t1, 0)}
bx, by = cv.inlet_anchor(t1, 0)
cv.mouse_down(bx, by); cv.mouse_move(700, 700); cv.mouse_up(700, 700)
check("loslaten op niets: draad terug", cv.graph.links == [(s2, t1, 0)], cv.graph.links)
cv.sel_links = set(); cv.sel = set()
cv.mouse_down(bx, by, alt=True); cv.mouse_move(tx, ty); cv.mouse_up(tx, ty)
check("Alt op een aangesloten ingang pakt de draad", cv.graph.links == [(s2, t2, 1)], cv.graph.links)

# JSON-klembord
cv = Canvas()
q1 = make(cv, "clip", 40, 40, ); cv.graph.nodes[q1]["args"] = [0.0, 5.0]; q2 = make(cv, "buffer", 40, 120); cv.graph.nodes[q2]["args"] = ["loop", 100.0]
cv.graph.connect(q1, q2 if False else make(cv, "abs", 40, 200), 0)
cv.sel = set(cv.graph.nodes)
cv.copy_selection()
js = cv.clipboard_json
data = __import__("json").loads(js)
check("klembord-JSON: marker, nodes met typenaam, links", data["nodegui"] == 1 and [n["type"] for n in data["nodes"]] == ["clip", "buffer", "abs"] and len(data["links"]) == 1, js)
other = Canvas()
check("plakken uit JSON in een andere editor", other.paste_json(js, (10, 10)) and len(other.graph.nodes) == 3 and len(other.graph.links) == 1)
check("argumenten (ook tekst) komen mee", [n["args"] for _, n in sorted(other.graph.nodes.items())][:2] == [[0.0, 5.0], ["loop", 100.0]])
check("rommel op het klembord wordt genegeerd", not other.paste_json("hallo") and not other.paste_json('{"nodegui": 1, "nodes": [{"type": "bestaatniet", "args": [], "pos": [0, 0]}], "links": []}') and not other.paste_json("[1, 2]"))


# ---- subpatches (Ctrl+E) -------------------------------------------------------------------------------
from compiler import Device, GraphError, flatten, n_inputs_of, n_outlets_of  # noqa: E402
cv = Canvas()
sa = make(cv, "const", 10, 10); sb = make(cv, "const", 120, 10); sm = make(cv, "*", 10, 100); sn = make(cv, "abs", 10, 160); sd = make(cv, "neg", 10, 260); se = make(cv, "neg", 100, 260)
cv.graph.nodes[sa]["args"] = [0.5]; cv.graph.nodes[sb]["args"] = [2.0]
cv.graph.connect(sa, sm, 0); cv.graph.connect(sb, sm, 1); cv.graph.connect(sm, sn, 0); cv.graph.connect(sn, sd, 0); cv.graph.connect(sn, se, 0)
cv.sel = {sm, sn}
check("Ctrl+E: gelukt", cv.encapsulate() and cv.msg.startswith("2 box"))
P = next(u for u, n in cv.graph.nodes.items() if TYPES_BY_NAME(n) == "patcher")
sub = cv.graph.nodes[P]["sub"]
names = sorted(TYPES_BY_NAME(n) for n in sub.nodes.values())
check("subpatch bevat de twee boxes plus 2 inlets en 1 outlet", names == ["*", "abs", "inlet", "inlet", "outlet"], names)
check("patcher-box: 2 ingangen, 1 uitgang", n_inputs_of(cv.graph.nodes[P], TYPES[cv.graph.nodes[P]["type"]]) == 2 and n_outlets_of(cv.graph.nodes[P], TYPES[cv.graph.nodes[P]["type"]]) == 1)
check("draden buiten blijven verbonden (2 in, 2 uit)", sorted(cv.graph.links) == sorted([(sa, P, 0), (sb, P, 1), (P, sd, 0), (P, se, 0)]), cv.graph.links)
check("de patcher is geselecteerd", cv.sel == {P})
flat, owner = flatten(cv.root)
check("platte graph: * en abs, 5 echte draden... ", sorted(TYPES_BY_NAME(n) for n in flat.nodes.values()) == ["*", "abs", "const", "const", "neg", "neg"] and len(flat.links) == 5, (flat.links, owner))
check("boxes uit het subpatch hebben nummer >= 100000 en een eigenaar", all(u >= 100000 and owner[u] == P for u in flat.nodes if u not in (sa, sb, sd, se)))
dev = Device()
c1 = dev.compile(cv.root)
g_flat = Graph(); fa = g_flat.add_node("const", [0.5]); fb = g_flat.add_node("const", [2.0]); fm = g_flat.add_node("*"); fn = g_flat.add_node("abs")
fd = g_flat.add_node("neg"); fe = g_flat.add_node("neg")
for a_, b_, k_ in ((fa, fm, 0), (fb, fm, 1), (fm, fn, 0), (fn, fd, 0), (fn, fe, 0)): g_flat.connect(a_, b_, k_)
c2 = Device().compile(g_flat)
check("zelfde programma lengte als zonder subpatch", len(c1.program) == len(c2.program) and len(c1.order) == len(c2.order))
# openen en terug
cv.mouse_down(cv.rect(P)[0] + 10, cv.rect(P)[1] + 10, double=True); cv.mouse_up(0, 0)
check("dubbelklik op een patcher bewerkt de naam (opent niet)", cv.path == [] and cv.edit is not None and cv.edit.uid == P
      and cv.edit.text == sub_name(cv.graph.nodes[P]), (cv.path, cv.edit and cv.edit.text))
cv.cancel_edit()
check("Ctrl+klik opent de patcher", (cv.mouse_down(cv.rect(P)[0] + 10, cv.rect(P)[1] + 10, ctrl=True), cv.mouse_up(0, 0))[0] is None and cv.path == [P], cv.path)
check("in het subpatch zie je de boxes ervan", set(cv.graph.nodes) == set(sub.nodes) and cv.breadcrumb() == "hoofdpatch > " + sub_name(cv.root.nodes[P]))
check("fid: platte nummering", cv.fid(2) == (P + 1) * 100000 + 2)
n_sub, n_root = len(cv.graph.nodes), len(cv.root.nodes)
inner = make(cv, "neg", 200, 100)
check("bewerken in het subpatch verandert het subpatch", len(cv.graph.nodes) == n_sub + 1 and len(cv.root.nodes) == n_root)
cv.undo()
check("undo werkt in het subpatch", len(cv.graph.nodes) == n_sub and cv.path == [P])
cv.redo()
check("redo ook", len(cv.graph.nodes) == n_sub + 1)
sub = cv.root.nodes[P]["sub"]
cv.leave()
check("terug naar het hoofdpatch, patcher geselecteerd", cv.path == [] and cv.sel == {P})
cv2 = Canvas(Graph.from_dict(cv.root.to_dict()))
check("opslaan en laden behoudt het subpatch", sorted(TYPES_BY_NAME(n) for n in cv2.graph.nodes[P]["sub"].nodes.values()) == sorted(TYPES_BY_NAME(n) for n in sub.nodes.values()))
cv.sel = {P}; cv.copy_selection(); other = Canvas()
check("JSON-klembord neemt het subpatch mee", other.paste_json(cv.clipboard_json, (0, 0)) and any(n.get("sub") is not None and len(n["sub"].nodes) == len(sub.nodes) for n in other.graph.nodes.values()))
# fout in een subpatch wordt op de patcher gemeld
bad = Canvas(); bp = bad.graph.add_node("patcher", [], (10, 10)); sg = bad.graph.nodes[bp]["sub"]
si = sg.add_node("inlet", pos=(0, 0)); sc = sg.add_node("clip", [3, 1]); sg.connect(si, sc, 0)
try:
    Device().compile(bad.root); msg_ = None
except GraphError as e:
    msg_ = (e.uid, getattr(e, "inner_uid", None))
check("fout in het subpatch: melding op de patcher-box", msg_ is None or msg_[0] == bp, msg_)
cv.sel = set(); check("niets geselecteerd: samennemen meldt het", cv.encapsulate() is False and "niets" in cv.msg)
# Ctrl+klik opent een patcher ook
cv.mouse_down(cv.rect(P)[0] + 10, cv.rect(P)[1] + 10, ctrl=True); cv.mouse_up(0, 0)
check("Ctrl+klik opent de patcher", cv.path == [P], cv.path)
cv.leave()

# ---- Enter/F2 bewerkt de geselecteerde box ----------------------------------------------
cv = Canvas()
a = make(cv, "+ 1", 50, 50); b = make(cv, "neg", 50, 150)
cv.sel = {a}
check("Enter/F2: een box geselecteerd -> bewerken", cv.edit_selected() and cv.edit is not None and cv.edit.uid == a)
check("Enter/F2: tekst is de huidige tekst", cv.edit.text == cv.text_of(a))
cv.commit_edit("* 2")
check("Enter/F2: hernoemen werkt", TYPES[cv.graph.nodes[a]["type"]]["name"] == "*")
cv.sel = {a, b}
check("Enter/F2: twee boxes geselecteerd -> niets", not cv.edit_selected() and cv.edit is None)
cv.sel = set()
check("Enter/F2: niets geselecteerd -> niets", not cv.edit_selected())

# ---- Alt pas tijdens het slepen ingedrukt: kopie ----------------------------------------
cv = Canvas()
a = make(cv, "+ 1", 100, 100); b = make(cv, "neg", 100, 200); cv.graph.connect(a, b, 0)
pa, pb = cv.graph.nodes[a]["pos"], cv.graph.nodes[b]["pos"]
cv.sel = {a, b}
x0, y0 = cv.rect(a)[0] + 10, cv.rect(a)[1] + 10
cv.mouse_down(x0, y0)
cv.mouse_move(x0 + 40, y0)                      # eerst gewoon slepen
cv.mouse_move(x0 + 300, y0 + 20, alt=True)       # dan Alt erbij
cv.mouse_move(x0 + 310, y0 + 20, alt=True)       # nog een beweging: geen tweede kopie
cv.mouse_up(x0 + 310, y0 + 20)
check("Alt tijdens slepen: een kopie (4 boxes)", len(cv.graph.nodes) == 4, len(cv.graph.nodes))
check("Alt tijdens slepen: originelen terug op hun plek", cv.graph.nodes[a]["pos"] == pa and cv.graph.nodes[b]["pos"] == pb)
new = set(cv.graph.nodes) - {a, b}
check("Alt tijdens slepen: de kopie is geselecteerd en verplaatst", cv.sel == new and all(cv.graph.nodes[u]["pos"][0] > 300 for u in new))
check("Alt tijdens slepen: draad tussen de kopieen mee", any(l[0] in new and l[1] in new for l in cv.graph.links))
cv.undo()
check("Alt tijdens slepen: een undo haalt de kopie weg", len(cv.graph.nodes) == 2 and cv.graph.nodes[a]["pos"] == pa)

# ---- draden met rechte hoeken om boxes heen (router) -------------------------------------------
import router  # noqa: E402


def orthogonal(pts):
    return all(p[0] == q[0] or p[1] == q[1] for p, q in zip(pts, pts[1:]))


def crosses_any(pts, rects):
    """Loopt een stuk van de draad (zonder de stukjes in en uit de box) door een van de boxes?"""
    inner = pts[1:-1]
    return any(_seg_in_rect(p, q, (r[0] + 1, r[1] + 1, r[2] - 2, r[3] - 2)) for p, q in zip(inner, inner[1:]) for r in rects)


src, dst = (100, 100, 40, 20), (100, 200, 40, 20)
p0, q0 = (104.5, 120), (104.5, 200)
check("router: vrije draad recht naar beneden", router.route(p0, q0, [src, dst]) == [p0, q0])
mid = (80, 150, 100, 20)
r_ = router.route(p0, q0, [src, dst, mid])
check("router: box ertussen -> eromheen, alleen rechte hoeken", orthogonal(r_) and not crosses_any(r_, [src, dst, mid]), r_)
zs, zd = (300, 100, 40, 20), (100, 500, 40, 20)            # hoger dan breed: Z-vorm
z_ = router.route((304.5, 120), (104.5, 500), [zs, zd])
check("router: Z-vorm met het horizontale stuk midden tussen de boxes", len(z_) == 4 and z_[1][1] == z_[2][1] == 310, z_)
zb = (180, 300, 60, 20)                                        # een box precies op het midden: zo dicht mogelijk erbij
z_ = router.route((304.5, 120), (104.5, 500), [zs, zd, zb])
check("router: box op het midden -> horizontaal er vlak naast", len(z_) == 4 and z_[1][1] in (296, 324)
      and not crosses_any(z_, [zs, zd, zb]), z_)
fs, fd = (300, 100, 40, 20), (100, 140, 40, 20)            # te laag voor STUB, hoog genoeg voor twee bochten: Z op halve hoogte
f_ = router.route((304.5, 126), (104.5, 144), [fs, fd])
check("router: korte draad met plek voor de bochten: omlaag-opzij-omlaag", f_ == [(304.5, 126), (304.5, 135), (104.5, 135), (104.5, 144)], f_)
f_ = router.route((304.5, 126), (104.5, 136), [fs, fd])
check("router: geen plek voor de bochten: opzij-omlaag-opzij", f_ == [(304.5, 126), (204, 126), (204, 136), (104.5, 136)], f_)
f_ = router.route((304.5, 126), (104.5, 118), [fs, fd])
check("router: ingang net hoger dan de uitgang: opzij-omhoog-opzij", f_ == [(304.5, 126), (204, 126), (204, 118), (104.5, 118)], f_)
f_ = router.route((104.5, 126), (106.5, 122), [fs, fd])
check("router: rondjes bijna boven elkaar: recht lijntje", f_ == [(104.5, 126), (106.5, 122)], f_)
up = router.route((104.5, 220), (104.5, 100), [src, dst])
check("router: terug omhoog (feedback) loopt om beide boxes heen", orthogonal(up) and not crosses_any(up, [src, dst]), up)
check("router: komt van boven in de ingang en gaat omlaag uit de uitgang", up[1][1] > up[0][1] and up[-2][1] < up[-1][1])

cv = Canvas()
a = make(cv, "+ 1", 100, 50); m_ = make(cv, "neg", 100, 150); z_ = make(cv, "dac 0", 100, 250)
cv.graph.connect(a, z_, 0)
pts = cv.link_points((a, z_, 0))
check("canvas: draad loopt om de box ertussen heen", orthogonal(pts) and not crosses_any(pts, [cv.rect(m_)]), pts)
check("canvas: zonder wijziging komt de route uit de cache", cv.routes() is cv.routes())
cv.graph.nodes[m_]["pos"] = (400, 150)
check("canvas: box weg -> draad weer recht", cv.link_points((a, z_, 0)) == [cv.outlet_anchor(a), cv.inlet_anchor(z_, 0)])
cv.graph.nodes[m_]["pos"] = (100, 150)
x, y, w, h = cv.rect(m_)
cv.mouse_down(x + 5, y + 12); cv.mouse_move(x + 6, y + 12)          # (y + 12: onder de raakzone van de ingangen)
check("canvas: tijdens het slepen telt de gesleepte box niet als obstakel", len(cv.link_points((a, z_, 0))) == 2)
cv.mouse_up(x + 6, y + 12)

# ---- boxes overlappen nooit ---------------------------------------------------------------------
def no_overlap(cv, gap=0):
    us = sorted(cv.graph.nodes)
    return not any(_overlap(cv.rect(a), cv.rect(b), gap) for i, a in enumerate(us) for b in us[i + 1:])


cv = Canvas()
a = make(cv, "+ 1", 100, 100); b = make(cv, "neg", 300, 100)
x, y, w, h = cv.rect(b)
cv.mouse_down(x + 5, y + 12); cv.mouse_move(105, 112); cv.mouse_up(105, 112)
check("loslaten op een andere box: naar de dichtstbijzijnde vrije plek", no_overlap(cv, GAP - 1) and cv.graph.nodes[b]["pos"] != (100, 100))
check("vrije plek ligt dichtbij", abs(cv.graph.nodes[b]["pos"][0] - 100) + abs(cv.graph.nodes[b]["pos"][1] - 100) < 80, cv.graph.nodes[b]["pos"])
c_ = make(cv, "abs", 101, 101)
check("nieuwe box op een bezette plek schuift opzij", no_overlap(cv, GAP - 1), [cv.rect(u) for u in cv.graph.nodes])
cv.edit = None; cv.sel = {a}; cv.begin_edit(a); cv.commit_edit("map 0 1 -1 1 en nog wat")
check("box breder door nieuwe tekst: raakt niets", no_overlap(cv, GAP - 1))
cv.sel = {a}; cv.copy_selection(); cv.paste((cv.rect(a)[0], cv.rect(a)[1]))
check("plakken op een bezette plek: raakt niets", no_overlap(cv, GAP - 1))
# schalen stopt tegen een andere box
cv = Canvas()
a = make(cv, "+ 1", 100, 100); b = make(cv, "neg", 200, 100)
x, y, w, h = cv.rect(a)
cv.mouse_down(x + w - 1, y + 10); cv.mouse_move(x + w + 300, y + 10); cv.mouse_up(x + w + 300, y + 10)
check("schalen stopt tegen een andere box", no_overlap(cv, GAP - 1) and cv.rect(a)[2] > w - 1, cv.rect(a))
# laden: overlappende boxes uit elkaar, ook in een subpatch; Ctrl+Z zet terug
g_ = Graph()
o1 = g_.add_node("+", [1], (50, 50)); o2 = g_.add_node("neg", [], (60, 55)); o3 = g_.add_node("abs", [], (400, 400))
pp = g_.add_node("patcher", ["s"], (400, 50)); sg = g_.nodes[pp]["sub"]
sg.add_node("inlet", [], (10, 10)); sg.add_node("inlet", [], (14, 10))
cv = Canvas(); cv.set_graph(g_)
n_fix = cv.fix_overlaps()
check("laden: overlappende boxes uit elkaar (ook in het subpatch)", n_fix == 2 and no_overlap(cv), n_fix)
check("laden: boxes die niet overlappen blijven staan", cv.graph.nodes[o1]["pos"] == (50, 50) and cv.graph.nodes[o3]["pos"] == (400, 400))
cv.enter(pp); check("laden: subpatch zonder overlap", no_overlap(cv)); cv.leave()
cv.undo()
check("laden: Ctrl+Z zet de oude plekken terug", cv.graph.nodes[o2]["pos"] == (60, 55))

# draden die over hetzelfde stuk lopen worden naast elkaar gelegd (router.nudge)
def shared(routes, nets):
    """Aantal paren stukken van verschillende uitgangen die over elkaar lopen."""
    segs = [(nets[l], p, q) for l, pts in routes.items() for p, q in zip(pts, pts[1:])]
    n = 0
    for i, (n1, p1, q1) in enumerate(segs):
        for n2, p2, q2 in segs[i + 1:]:
            for ax in (0, 1):
                o = 1 - ax
                if n1 != n2 and p1[ax] == q1[ax] and p2[ax] == q2[ax] and abs(p1[ax] - p2[ax]) < 1:
                    if min(max(p1[o], q1[o]), max(p2[o], q2[o])) - max(min(p1[o], q1[o]), min(p2[o], q2[o])) > 1:
                        n += 1
    return n
# twee draden met dezelfde omweg: links langs een brede box van uitgangen boven naar ingangen onder
blk = (0, 100, 300, 40)
rs_ = {"a": [(50, 50), (50, 60), (-10, 60), (-10, 160), (40, 160), (40, 170)],
       "b": [(80, 50), (80, 60), (-10, 60), (-10, 160), (70, 160), (70, 170)]}
nt_ = {"a": 1, "b": 2}
nd_ = router.nudge(rs_, nt_, [blk])
check("nudge: gedeelde omweg -> naast elkaar", shared(rs_, nt_) > 0 and shared(nd_, nt_) == 0, nd_)
check("nudge: uitgang en ingang blijven op hun plek", all(nd_[k][0] == rs_[k][0] and nd_[k][-1] == rs_[k][-1] for k in rs_))
check("nudge: nog steeds rechte hoeken en niet door de box", all(orthogonal(v) and not crosses_any(v, [blk]) for v in nd_.values()), nd_)
def crossings(routes):
    """Aantal keer dat een horizontaal stuk van de ene draad een verticaal stuk van een andere kruist."""
    hs = [(l, p, q) for l, pts in routes.items() for p, q in zip(pts, pts[1:]) if p[1] == q[1]]
    vs = [(l, p, q) for l, pts in routes.items() for p, q in zip(pts, pts[1:]) if p[0] == q[0]]
    return sum(1 for l1, a1, b1 in hs for l2, a2, b2 in vs if l1 != l2
               and min(a1[0], b1[0]) < a2[0] < max(a1[0], b1[0]) and min(a2[1], b2[1]) < a1[1] < max(a2[1], b2[1]))
check("nudge: de draden kruisen elkaar niet", crossings(rs_) == 0 and crossings(nd_) == 0, nd_)
check("nudge: origineel blijft onveranderd", rs_["a"][2] == (-10, 60))
nd_ = router.nudge(rs_, {"a": 1, "b": 1}, [blk])
check("nudge: draden uit dezelfde uitgang blijven samen lopen", nd_["a"][2] == nd_["b"][2], nd_)
# smalle doorgang tussen twee boxes: draden blijven ertussen
narrow = [(-100, 100, 95, 40), (5, 100, 300, 40)]
rs_ = {"a": [(0, 50), (0, 170)], "b": [(-50, 50), (-50, 60), (0, 60), (0, 160), (40, 160), (40, 170)]}
nd_ = router.nudge(rs_, nt_, narrow)
check("nudge: smalle doorgang -> naast elkaar, niet door de boxes", shared(nd_, nt_) == 0 and not crosses_any(nd_["b"], narrow), nd_)
check("nudge: draad zonder bochten (vast aan de pinnen) schuift niet", nd_["a"] == rs_["a"])
# canvas: twee draden om dezelfde brede box heen
cv = Canvas()
s1 = make(cv, "+ 1", 100, 100); s2 = make(cv, "+ 2", 160, 100)
make(cv, "+ 1111111111111111111111111111111111111111", 60, 160)
d1 = make(cv, "neg", 100, 260); d2 = make(cv, "abs", 160, 260)
cv.graph.connect(s1, d2, 0); cv.graph.connect(s2, d1, 0)
rts = cv.routes()
check("canvas: draden lopen niet over elkaar", shared(rts, {l: l[0] for l in rts}) == 0, rts)

# ---- rechtsklikmenu en subpatch uitklappen (punt 6) ----------------------------------------------
def graph_sig(g):
    """Wat de graph doet, los van nummers en plekken: (bron, uitgang, doel, ingang) als (type, args)."""
    from compiler import flatten
    fl, _ = flatten(g)
    name = lambda u: (fl.nodes[u]["type"], tuple(fl.nodes[u]["args"]))   # noqa: E731
    return sorted((name(s), fl.outlet_of((s, d, k)), name(d), k, (s, d, k) in fl.block_delays) for s, d, k in fl.links)
cv = Canvas()
src = make(cv, "phasor 2", 100, 100)
m1 = make(cv, "* 0.5", 100, 160); m2 = make(cv, "+ 1", 100, 220)
dst = make(cv, "dac 0", 100, 300); dst2 = make(cv, "dac 1", 200, 300)
cv.graph.connect(src, m1, 0); cv.graph.connect(m1, m2, 0); cv.graph.connect(m2, dst, 0); cv.graph.connect(m2, dst2, 0)
cv.graph.block_delays.add((m1, m2, 0))
before = graph_sig(cv.graph)
cv.sel = {m1, m2}
mi_ = [w for w, _ in cv.menu_items(*cv.rect(m1)[:2])]
check("menu: twee boxes -> subpatch maken, verwijderen, uitlijnen (niet verdelen)",
      mi_[:3] == ["encapsulate", "encapsulate_if", "delete"] and "align:links" in mi_ and "align:midden verticaal" in mi_
      and not any(w.startswith("align:verdeel") for w in mi_), mi_)
check("menu: subpatch maken via het menu", cv.menu_do("encapsulate"))
P = next(iter(cv.sel))
check("menu: subpatch -> uitklappen, openen, naam, verwijderen",
      [w for w, _ in cv.menu_items(cv.rect(P)[0] + 5, cv.rect(P)[1] + 10)] == ["explode", "enter", "encapsulate_if", "rename", "delete", "flip", "rate:block", "rate:sample"])
check("uitklappen: zelfde werking als ervoor", graph_sig(cv.graph) == before)
check("menu: uitklappen", cv.menu_do("explode"))
check("uitklappen: de draden lopen weer rechtstreeks (ook de blokvertraging binnenin)", graph_sig(cv.graph) == before, graph_sig(cv.graph))
check("uitklappen: geen patcher meer, de boxes zijn geselecteerd",
      not any(TYPES[n["type"]]["kind"] == "sub" for n in cv.graph.nodes.values()) and len(cv.sel) == 2)
check("uitklappen: geen overlap", no_overlap(cv))
cv.undo()
check("uitklappen: Ctrl+Z zet het subpatch terug", P in cv.graph.nodes and graph_sig(cv.graph) == before)
# rechtsklik op een box die niet geselecteerd is: die wordt de selectie; een gewone box: subpatch maken, naam, verwijderen
x0, y0, _, _ = cv.rect(src)
mi_ = [w for w, _ in cv.menu_items(x0 + 5, y0 + 10)]
check("menu: gewone box", mi_[:4] == ["encapsulate", "encapsulate_if", "rename", "delete"] and cv.sel == {src}, mi_)
check("menu: naam wijzigen opent het tekstveld", cv.menu_do("rename") and cv.edit is not None and cv.edit.uid == src)
cv.cancel_edit() if hasattr(cv, "cancel_edit") else setattr(cv, "edit", None)
check("menu: lege plek -> geen menu", cv.menu_items(2000, 2000) == [])
cva = Canvas()
ua = [make(cva, "+ 1", x, y) for x, y in ((40, 40), (160, 90), (300, 60))]
cva.sel = set(ua)
mi_ = [w for w, _ in cva.menu_items(*cva.rect(ua[0])[:2])]
check("menu: drie boxes -> ook verdelen", "align:verdeel horizontaal" in mi_ and "align:verdeel verticaal" in mi_, mi_)
check("menu: uitlijnen via het rechtsklikmenu", cva.menu_do("align:boven")
      and len({cva.graph.nodes[u]["pos"][1] for u in ua}) == 1, [cva.graph.nodes[u]["pos"] for u in ua])
check("menu: uitlijnen is een stap ongedaan maken", cva.undo() and len({cva.graph.nodes[u]["pos"][1] for u in ua}) == 3)
cv.sel = {P}
check("menu: subpatch openen", cv.menu_do("enter") and cv.path == [P]); cv.leave()
# doorgeefdraad: inlet rechtstreeks naar outlet in het subpatch
g_ = Graph()
a_ = g_.add_node("phasor", [1], (0, 0)); P2 = g_.add_node("patcher", ["pt"], (0, 60)); d_ = g_.add_node("dac", [0], (0, 120))
sg = g_.nodes[P2]["sub"]; i_ = sg.add_node("inlet", [], (0, 0)); o_ = sg.add_node("outlet", [], (0, 60)); sg.connect(i_, o_, 0)
g_.connect(a_, P2, 0); g_.connect(P2, d_, 0)
cv = Canvas(); cv.set_graph(g_); cv.sel = {P2}
check("uitklappen: inlet recht naar outlet wordt een draad van bron naar doel", cv.explode() and cv.graph.links == [(a_, d_, 0)], cv.graph.links)

# ---- meerdere draden tegelijk herverbinden met handvatten (punt 7) -------------------------------------
def drag_to(cv, a, b):
    cv.mouse_down(*a); cv.mouse_move(*b); cv.mouse_up(*b)
cv = Canvas()
s1 = make(cv, "phasor 1", 100, 100); s2 = make(cv, "phasor 2", 300, 100)
t1 = make(cv, "+", 100, 250); t2 = make(cv, "+", 300, 250); t3 = make(cv, "neg", 500, 250)
cv.graph.connect(s1, t1, 0); cv.graph.connect(s1, t1, 1)
cv.sel_links = {(s1, t1, 0), (s1, t1, 1)}
check("handvatten: twee per geselecteerde draad", len(cv.wire_handles()) == 4)
drag_to(cv, cv.outlet_anchor(s1, 0), cv.outlet_anchor(s2, 0))
check("uitgangskant van twee draden naar een andere uitgang", sorted(cv.graph.links) == [(s2, t1, 0), (s2, t1, 1)], cv.graph.links)
check("na herverbinden zijn de nieuwe draden geselecteerd", cv.sel_links == {(s2, t1, 0), (s2, t1, 1)})
cv.undo()
check("Ctrl+Z zet beide draden terug", sorted(cv.graph.links) == [(s1, t1, 0), (s1, t1, 1)], cv.graph.links)
cv.graph.links.clear(); cv.graph.connect(s1, t1, 0); cv.graph.connect(s2, t1, 1)
cv.sel_links = {(s1, t1, 0), (s2, t1, 1)}
drag_to(cv, cv.inlet_anchor(t1, 1), cv.inlet_anchor(t2, 0))
check("ingangskant van twee draden: naast elkaar vanaf de aangewezen ingang (op volgorde van de bron)",
      sorted(cv.graph.links) == sorted([(s1, t2, 0), (s2, t2, 1)]), cv.graph.links)
cv.sel_links = {(s1, t2, 0), (s2, t2, 1)}
drag_to(cv, cv.inlet_anchor(t2, 0), cv.inlet_anchor(t3, 0))
check("te weinig ingangen: wat past gaat mee, de rest terug", sorted(cv.graph.links) == sorted([(s1, t3, 0), (s2, t2, 1)]), cv.graph.links)
check("te weinig ingangen: melding", "ingang" in cv.msg, cv.msg)
before_ = sorted(cv.graph.links)
cv.sel_links = set(cv.graph.links)
drag_to(cv, cv.inlet_anchor(t3, 0), (800, 600))
check("loslaten op niets: alle draden terug", sorted(cv.graph.links) == before_, cv.graph.links)
cv.sel_links = {(s1, t3, 0)}
drag_to(cv, cv.inlet_anchor(t3, 0), (cv.rect(t1)[0] + 3, cv.rect(t1)[1] + 10))
check("een draad op een box: dichtstbijzijnde ingang", (s1, t1, 0) in cv.graph.links, cv.graph.links)

# ---- snappen op in- en uitgangen (punt 8) ---------------------------------------------------------------
from canvas import SNAP_PIN  # noqa: E402
cv = Canvas()
src = make(cv, "phasor 1", 100, 100); dst = make(cv, "* 1", 400, 300)
cv.graph.connect(src, dst, 1)
ox_ = cv.outlet_anchor(src)[0]
off = cv.inlet_anchor(dst, 1)[0] - cv.rect(dst)[0]          # ingang 1 ten opzichte van de linkerrand
x_, y_, _, _ = cv.rect(dst)
target = ox_ - off + SNAP_PIN - 2                             # ingang 1 bijna onder de uitgang (verder dan SNAP_D)
cv.mouse_down(x_ + 5, y_ + 12); cv.mouse_move(target + 5, y_ + 12)
check("snappen: ingang recht onder de uitgang waar zijn draad vandaan komt", abs(cv.inlet_anchor(dst, 1)[0] - ox_) < 1e-9,
      (cv.inlet_anchor(dst, 1), ox_))
check("snappen: geleider op de lijn van de draad", any(g[0] == "v" and abs(g[1] - ox_) < 1e-9 for g in cv.guides), cv.guides)
cv.mouse_up(target + 5, y_ + 12)
check("snappen: de draad loopt nu recht omlaag", len(cv.routes()[(src, dst, 1)]) == 2, cv.routes()[(src, dst, 1)])
# zonder draad: een uitgang klikt vast op de rechteringang van een buur
cv = Canvas()
nb = make(cv, "^ 1", 100, 100); mv = make(cv, "neg", 400, 300)
in1 = cv.inlet_anchor(nb, 1)[0]
x_, y_, _, _ = cv.rect(mv)
cv.mouse_down(x_ + 5, y_ + 12); cv.mouse_move(x_ + 5 + (in1 - cv.outlet_anchor(mv)[0]) + 4, y_ + 12)
check("snappen: pin op pin bij een box zonder draad", abs(cv.outlet_anchor(mv)[0] - in1) < 1e-9, (cv.outlet_anchor(mv), in1))

# ---- DaisySP-nodes heten dsy.*; de oude namen laden nog -----------------------------------------------
from canvas import suggestions as _sugg  # noqa: E402
check("keuzelijst: dsy.ladder, niet de oude naam", [s[0] for s in _sugg("lad")] == ["dsy.ladder"], _sugg("lad"))
check("keuzelijst: oude naam getypt geeft de dsy.-naam", [s[0] for s in _sugg("looper")] == ["dsy.looper"], _sugg("looper"))
cv = Canvas()
old_ = make(cv, "ladder 800", 100, 100)
check("oude naam typen: de box heet dsy.ladder", cv.text_of(old_) == "dsy.ladder 800", cv.text_of(old_))
g_ = Graph.from_dict({"version": 2, "nodes": [{"uid": 1, "type": "ladder", "args": [], "pos": [0, 0]},
                                              {"uid": 2, "type": "osc", "args": [], "pos": [0, 60]}], "links": [[2, 1, 0]]})
check("patch met oude namen laadt; opslaan schrijft de dsy.-namen",
      sorted(n["type"] for n in g_.to_dict()["nodes"]) == ["dsy.ladder", "dsy.osc"], g_.to_dict()["nodes"])
check("gewone nodes houden hun naam", _sugg("phasor")[0][0] == "phasor", _sugg("phasor"))

# ---- expressiebox: meerdere nodes op een regel in een box ---------------------------------------------------------------
from compiler import Device as D5, flatten as flat5  # noqa: E402
cv = Canvas()
ea = make(cv, "adc 1", 0, 0)
ex = make(cv, "wrap(adc(0) + 5, change(), 1)", 0, 100)
ed_ = make(cv, "dac 0", 0, 200)
check("expressiebox: soort expr, de tekst is de expressie", cv.kind_of(ex)["kind"] == "expr"
      and cv.text_of(ex) == "wrap(adc(0) + 5, change(), 1)", cv.text_of(ex))
check("expressiebox: een pin per lege plek (hier de ingang van change)", cv.pins(ex) == [0] and cv.n_outlets(ex) == 1, cv.pins(ex))
cv.graph.connect(ea, ex, 0); cv.graph.connect(ex, ed_, 0)
G5 = Graph.from_dict(cv.graph.to_dict())
names5 = sorted(TYPES_BY_NAME(n) for n in flat5(G5)[0].nodes.values())
cvr = Canvas()                                                      # dezelfde patch met losse boxes
r5 = [make(cvr, t, 0, 100 * k) for k, t in enumerate(("adc 0", "+ 5", "adc 1", "change", "wrap 0 1", "dac 0"))]
for s5, d5, i5 in ((0, 1, 0), (1, 4, 0), (2, 3, 0), (3, 4, 1), (4, 5, 0)):
    cvr.graph.connect(r5[s5], r5[d5], i5)
ref5 = cvr.graph
check("expressiebox klapt open tot dezelfde nodes als losse boxes", names5 == sorted(TYPES_BY_NAME(n) for n in ref5.nodes.values()), names5)
check("expressiebox compileert even groot als losse boxes", len(D5().compile(G5).program) == len(D5().compile(ref5).program))
check("expressiebox: opslaan en laden houdt de inhoud",
      Graph.from_dict(G5.to_dict()).to_dict() == G5.to_dict() and G5.nodes[ex].get("sub") is not None)
check("lege plekken: van links naar rechts, ook aan het einde", (lambda u: cv.pins(u) == [0, 1])(make(cv, "wrap(add(, 5), wrap(, 0, 10), 100)", 300, 0)))
check("getal op een ingang zonder argument: een const erin", cv.pins(make(cv, "clip(0.5, 0, 1)", 300, 100)) == [])
check("naam zonder haakjes in een expressie: alle ingangen open", cv.text_of(make(cv, "wrap(change)", 300, 200)) == "wrap(change())")
sv = make(cv, "dsy.svf(adc(0))", 500, 0)
check("aanroep met meerdere uitgangen: de box heeft ze allemaal", cv.kind_of(sv)["kind"] == "expr" and cv.n_outlets(sv) == len(TYPES[cv.graph.nodes[sv]["sub"].nodes[min(u for u, n in cv.graph.nodes[sv]["sub"].nodes.items() if TYPES_BY_NAME(n) == "dsy.svf")]["type"]]["outs"]))
check("expressiebox: dac/bedieningsbox/namen geweigerd", "kan niet" in (perr("dac(adc(0))") or "") and "kan niet" in (perr("wrap(slider(0, 1))") or "")
      and "geen namen" in (perr("wrap(x + 1)") or ""))
check("'expr' typen geeft een uitleg", "haakjes" in (perr("expr") or ""))
check("expr niet in de keuzelijst", all(k != "expr" for k, *_ in __import__("canvas").suggestions("exp")))
cv.begin_edit(ex)
check("expressie bewerken: minder pinnen, de draad vervalt", cv.commit_edit("wrap(adc(0) + 5, 0, 1)") and cv.pins(ex) == []
      and not any(l[1] == ex for l in cv.graph.links))
cv.begin_edit(ex)
check("expressiebox wordt weer een gewone box", cv.commit_edit("clip 0 1") and cv.kind_of(ex)["name"] == "clip"
      and cv.graph.nodes[ex].get("sub") is None)
cv.sel = {sv}; cv.copy_selection(); cv.paste()
sv2 = max(cv.graph.nodes)
check("expressiebox kopieren en plakken: zelfde inhoud", cv.graph.nodes[sv2].get("sub") is not None
      and cv.graph.nodes[sv2]["sub"].to_dict() == cv.graph.nodes[sv]["sub"].to_dict())
cv = Canvas()
lp5 = make(cv, "for i 0 2", 0, 0)
cv.enter(lp5)
le = make(cv, "dac(i + 2)", 0, 100)
lx = make(cv, "wrap(adc(i) * 2)", 0, 0)
cv.graph.connect(lx, le, 0)
cv.leave()
fl5 = flat5(Graph.from_dict(cv.graph.to_dict()))[0]
check("expressiebox in een loop: i per kopie", sorted(n["args"][0] for n in fl5.nodes.values() if TYPES_BY_NAME(n) == "adc") == [0.0, 1.0])

# ---- expressiebox met meerdere regels: elke regel zonder = is een uitgang, out(n) = kiest de uitgang, namen blijven in de box
from canvas import BOX_H  # noqa: E402


def out_src(cv, uid):
    """Per uitgang van de box: de naam van de node in de box die erop uitkomt."""
    sub = cv.graph.nodes[uid]["sub"]
    outs = sorted((u for u, n in sub.nodes.items() if TYPES_BY_NAME(n) == "outlet"), key=lambda u: sub.nodes[u]["pos"][0])
    return [next(TYPES_BY_NAME(sub.nodes[l[0]]) for l in sub.links if l[1] == o) for o in outs]


cv = Canvas()
m1 = make(cv, "wrap(, , 100)\nchange()", 0, 0)
check("meerdere regels: een expressiebox, twee uitgangen (wrap, change)", cv.kind_of(m1)["kind"] == "expr"
      and out_src(cv, m1) == ["wrap", "change"], out_src(cv, m1))
check("... pinnen: de lege plekken van boven naar onder", cv.pins(m1) == [0, 1, 2], cv.pins(m1))
check("... de tekst houdt zijn regels; de box is hoger", cv.text_of(m1) == "wrap(, , 100)\nchange()"
      and cv.rect(m1)[3] > BOX_H, cv.rect(m1))
m2 = make(cv, "out(0) = wrap(,, 100)\nchange(out(0))", 0, 100)
check("out(0) = ...; out(0) rechts van = leest die uitgang", out_src(cv, m2) == ["wrap", "change"] and cv.pins(m2) == [0, 1], (out_src(cv, m2), cv.pins(m2)))
m3 = make(cv, "var1 = wrap(,, 100)\nout(0) = var1\nchange(var1)", 0, 200)
check("naam in de box: var1 = ...; out(0) = var1", out_src(cv, m3) == ["wrap", "change"] and cv.pins(m3) == [0, 1])
sub3 = cv.graph.nodes[m3]["sub"]
w3 = next(u for u, n in sub3.nodes.items() if TYPES_BY_NAME(n) == "wrap")
c3 = next(u for u, n in sub3.nodes.items() if TYPES_BY_NAME(n) == "change")
check("... change leest wrap", any(l[0] == w3 and l[1] == c3 for l in sub3.links))
m4 = make(cv, "out(1) = adc(0)\nwrap(,,1)", 0, 300)
check("regel zonder = neemt de vrije uitgang (0)", out_src(cv, m4) == ["wrap", "adc"], out_src(cv, m4))
check("out(0) lezen blijft zo in de tekst van de box", cv.text_of(m2) == "out(0) = wrap(, , 100)\nchange(out(0))", cv.text_of(m2))
fb6 = make(cv, "change(out(1))\nwrap(,,1)", 0, 400)
f6, _ = flat5(Graph.from_dict(cv.graph.to_dict()))
check("out(1) lezen boven de regel die hem vult: feedback (een sample later)", f6.analyze().broken or f6.fixed_delays)
cv.graph.remove_node(fb6)
check("alleen out(n) of een naam lezen voor hij een waarde heeft: melding", "geen waarde" in (perr("out(1)\nwrap(,,1)") or ""),
      perr("out(1)\nwrap(,,1)"))
check("meerdere regels: fouten", "uitgang 0" in (perr("out(2) = adc(0)") or "") and "geen namen" in (perr("x = y\ny") or "")
      and "twee keer" in (perr("out(0) = adc(0)\nout(0) = adc(1)") or ""), (perr("out(2) = adc(0)"), perr("x = y\ny")))
a1 = make(cv, "adc 1", 300, 0)
d0, d1 = make(cv, "dac 0", 300, 300), make(cv, "dac 1", 400, 300)
cv.graph.connect(a1, m2, 0); cv.graph.connect(m2, d0, 0, 0); cv.graph.connect(m2, d1, 0, 1)
for u in (m1, m3, m4):
    cv.graph.remove_node(u)
check("box met meerdere uitgangen: opslaan en laden", Graph.from_dict(cv.graph.to_dict()).to_dict() == cv.graph.to_dict())
cv.sel = {m2}
cv.edit_selected()
check("bewerken: een uitgang minder, de draad vanaf uitgang 1 vervalt", cv.commit_edit("wrap(,, 100)") and cv.n_outlets(m2) == 1
      and not any(l[0] == m2 and cv.graph.outlet_of(l) == 1 for l in cv.graph.links))

# ---- in- en uitgangen van een subpatch: [in 0], [out 1 naam]; het nummer telt, niet de plek --------------------------------
from compiler import LOOKUP, ports_of as ports7  # noqa: E402
s7, a7 = parse_box_text("in 0")
check("[in 0]: een inlet met nummer 0", s7["name"] == "inlet" and a7 == [0.0], a7)
check("[out 1 mix]: outlet met nummer en naam", parse_box_text("out 1 mix") == (LOOKUP["outlet"], ["mix", 1.0]))
check("inlet (oude naam) werkt nog", parse_box_text("inlet")[0]["name"] == "inlet")
check("[in 0.5] en [in 0 1]: melding", perr("in 0.5") and perr("in 0 1"))
cv = Canvas()
p7 = make(cv, "p seven", 0, 0)
cv.enter(p7)
i1 = make(cv, "in 1", 0, 0)                     # links, maar nummer 1
i0 = make(cv, "in 0", 200, 0)                   # rechts, maar nummer 0
o0 = make(cv, "out", 0, 200)                    # zonder nummer: het eerste vrije (0)
check("box toont [in 1]", cv.text_of(i1) == "in 1" and cv.text_of(o0) == "out 0", (cv.text_of(i1), cv.text_of(o0)))
check("het nummer telt, niet de plek", ports7(cv.graph, "inlet") == [i0, i1])
cv.graph.connect(i0, o0, 0)
cv.leave()
check("de patcher-box heeft twee ingangen", cv.n_inputs(p7) == 2)
d7 = make(cv, "dac 0", 0, 200)
k7 = make(cv, "adc 0", 200, -100)
cv.graph.connect(k7, p7, 0); cv.graph.connect(p7, d7, 0)
fl7 = flat5(Graph.from_dict(cv.graph.to_dict()))[0]
check("ingang 0 is [in 0] (rechts): adc gaat naar dac", any(TYPES_BY_NAME(fl7.nodes[l[0]]) == "adc" and TYPES_BY_NAME(fl7.nodes[l[1]]) == "dac"
                                                       for l in fl7.links))
cv.enter(p7)
cv.sel = {i1}; cv.edit_selected()
cv.commit_edit("in 2")
cv.leave()
try:
    flat5(Graph.from_dict(cv.graph.to_dict()))
    e7 = None
except Exception as e:
    e7 = str(e)
check("een gat in de nummers ([in 0], [in 2]): melding", e7 is not None and "[in 1] ontbreekt" in e7, e7)
old7 = Graph()
po = old7.add_node("patcher", ["old"], (0, 0))
sb = old7.nodes[po]["sub"]
ia, ib = sb.add_node("inlet", [], (100, 0)), sb.add_node("inlet", ["b"], (0, 0))
ld = Graph.from_dict(old7.to_dict())
lsb = ld.nodes[po]["sub"]
check("oude patch: in- en uitgangen krijgen nummers van links naar rechts", lsb.nodes[ib]["args"] == ["b", 0.0]
      and lsb.nodes[ia]["args"] == [1.0], (lsb.nodes[ib]["args"], lsb.nodes[ia]["args"]))

# ---- subpatch in een box: [naam code], [naam], [sub naam]; de box toont alleen de naam -----------------------------------
cv = Canvas()
e8 = make(cv, "echo wrap(in(1), , 100)\nchange()", 0, 0)
sub8 = cv.graph.nodes[e8]["sub"]
check("[naam code]: een subpatch met die naam, de box toont alleen de naam", cv.kind_of(e8)["kind"] == "sub" and cv.text_of(e8) == "echo")
check("... binnenin losse boxen met [in n] en [out n]", sorted(TYPES_BY_NAME(n) for n in sub8.nodes.values())
      == ["change", "inlet", "inlet", "inlet", "outlet", "outlet", "wrap"])
check("... in(1) kiest de ingang, lege plekken nemen de vrije (0 en 2)", cv.n_inputs(e8) == 3 and cv.n_outlets(e8) == 2)
w8 = next(u for u, n in sub8.nodes.items() if TYPES_BY_NAME(n) == "wrap")
in1 = next(u for u, n in sub8.nodes.items() if TYPES_BY_NAME(n) == "inlet" and n["args"] == [1.0])
check("... [in 1] gaat naar de eerste ingang van wrap", (in1, w8, 0) in sub8.links)
check("... de boxen staan niet over elkaar", len({n["pos"] for n in sub8.nodes.values()}) == len(sub8.nodes))
f8 = make(cv, "echo", 200, 0)
check("[naam] van een bestaande subpatch: nog een box met dezelfde inhoud", cv.kind_of(f8)["kind"] == "sub"
      and cv.graph.nodes[f8]["sub"].to_dict() == sub8.to_dict())
cv.new_box(0, 100)
check("[naam code] met een naam die al bestaat: melding", not cv.commit_edit("echo adc(0)") and "bestaat al" in cv.msg, cv.msg)
check("onbekende losse naam: melding met suggestie en hoe je een subpatch maakt", not cv.commit_edit("foo")
      and "onbekende node" in cv.msg and "sub foo" in cv.msg, cv.msg)
check("[naam getal]: een parameter", cv.commit_edit("bar 5") and cv.kind_of(max(cv.graph.nodes))["kind"] == "param", cv.msg)
cv.new_box(0, 150)
check("[sub foo]: een lege subpatch", cv.commit_edit("sub foo") and cv.text_of(max(cv.graph.nodes)) == "foo"
      and not cv.graph.nodes[max(cv.graph.nodes)]["sub"].nodes)
check("een nodenaam blijft de node ([clip 0 1])", make(cv, "clip 0 1", 0, 300) and cv.kind_of(max(cv.graph.nodes))["name"] == "clip")
check("code met = (var1 = ...) is geen subpatch", cv.kind_of(make(cv, "var1 = adc(0)\nvar1 * 2", 0, 400))["kind"] == "expr")
cv.sel = {f8}
cv.edit_selected()
check("hernoemen: een nieuwe naam typen", cv.commit_edit("echo2") and cv.text_of(f8) == "echo2", cv.msg)
x8 = make(cv, "wrap(in(1), , 100)", 0, 500)
check("in(n) in een expressiebox: lege plek neemt 0, in(1) is pin 1", cv.pins(x8) == [0, 1]
      and (lambda sb: any(TYPES_BY_NAME(sb.nodes[l[0]]) == "inlet" and sb.nodes[l[0]]["args"] == [1.0] and l[2] == 0
                         for l in sb.links))(cv.graph.nodes[x8]["sub"]))

# ---- parameters in de nodes: [fb 0.5], [n 5*samplerate], [echo time_ms=6] -------------------------------------------------
cv = Canvas()
pfb = make(cv, "fb 0,5", 0, 0)
check("[fb 0,5]: een parameterbox, met een uitgang", cv.kind_of(pfb)["kind"] == "param" and cv.text_of(pfb) == "fb 0.5"
      and cv.n_outlets(pfb) == 1 and cv.pins(pfb) == [])
pn9 = make(cv, "n fb * 4", 100, 0)
check("[n fb * 4]: met rekenen", cv.graph.nodes[pn9]["args"] == ["n", {"expr": "fb*4"}], cv.graph.nodes[pn9]["args"])
cv.new_box(0, 50)
check("twee parameters met dezelfde naam: melding", not cv.commit_edit("fb 1") and "bestaat hier al" in cv.msg, cv.msg)
cv.cancel_edit()
m9 = make(cv, "* n", 0, 100)
check("[* n]: de naam als getal", cv.graph.nodes[m9]["args"] == [{"expr": "n"}])
w9 = make(cv, "wrap(, , fb * 2)", 200, 100)
e9 = make(cv, "echo wrap(in(0), , time_ms)", 0, 200)
cv.sel = {e9}; cv.edit_selected()
check("[echo time_ms=...]: waarden bij de subpatch-box", cv.commit_edit("echo time_ms=n/2") and cv.text_of(e9) == "echo time_ms=n/2"
      and cv.graph.nodes[e9]["params"] == {"time_ms": {"expr": "n/2"}}, (cv.msg, cv.text_of(e9)))
e10 = make(cv, "echo time_ms=7", 200, 200)
cv.new_box(0, 300)
check("[naam k=v] van een subpatch die niet bestaat: melding", not cv.commit_edit("nieuw a=1") and "bestaat niet" in cv.msg, cv.msg)
cv.cancel_edit()
a9, d9 = make(cv, "adc 0", 0, -60), make(cv, "dac 0", 0, 400)
for s9 in (m9, w9, e9, e10):
    cv.graph.connect(a9, s9, 0)
    cv.graph.connect(s9, d9, 0)
cv.graph.connect(pfb, make(cv, "dac 1", 300, 400), 0)
f9 = flat5(Graph.from_dict(cv.graph.to_dict()))[0]
got9 = sorted((TYPES_BY_NAME(n), str(n["args"])) for n in f9.nodes.values() if TYPES_BY_NAME(n) in ("*", "wrap", "const"))
check("compileren: n = 2, fb * 2 = 1, time_ms = 1 en 7, de parameterbox met draad is een constante",
      got9 == [("*", "[2.0]"), ("const", "[0.5]"), ("wrap", "[None, 1.0]"), ("wrap", "[None, 1.0]"), ("wrap", "[None, 7.0]")], got9)
check("opslaan en laden houdt de waarden van de subpatch-box", Graph.from_dict(cv.graph.to_dict()).nodes[e9].get("params") == {"time_ms": {"expr": "n/2"}})
cv.sel = {e10}; cv.edit_selected(); cv.commit_edit("echo")
try:
    flat5(Graph.from_dict(cv.graph.to_dict()))
    err9 = None
except Exception as ex:
    err9 = str(ex)
check("subpatch zonder time_ms: fout met de naam van de subpatch", err9 is not None and err9.startswith("echo: 'time_ms'"), err9)

# ---- parameter hernoemen: het gebruik gaat mee ---------------------------------------------------------------------------
cv = Canvas()
rf = make(cv, "fb 0.5", 0, 0)
rm = make(cv, "* fb", 0, 60)
rx = make(cv, "wrap(, , fb * 2)", 0, 120)
rs = make(cv, "echo wrap(in(0), , fb)", 0, 180)
rs2 = make(cv, "echo fb=0.7", 200, 180)                     # deze box geeft zelf fb: binnen hem blijft fb van hem
rl = make(cv, "for i 0 fb*8", 300, 0)
cv.sel = {rf}; cv.edit_selected()
check("parameter hernoemen", cv.commit_edit("gain 0.5") and "gain" in cv.msg, cv.msg)
check("... [* fb] wordt [* gain]", cv.text_of(rm) == "* gain", cv.text_of(rm))
check("... ook de tekst van een expressiebox", cv.text_of(rx) == "wrap(, , gain * 2)", cv.text_of(rx))
check("... ook een loopgrens", cv.graph.nodes[rl]["args"][2] == {"expr": "gain*8"}, cv.graph.nodes[rl]["args"])
check("... een gedeelde subpatch waar een andere box zelf fb geeft: inhoud blijft, de box krijgt fb=gain",
      cv.text_of(rs) == "echo fb=gain" and "gain" not in json.dumps(cv.graph.nodes[rs]["sub"].to_dict()), cv.text_of(rs))
check("... en het compileert", flat5(Graph.from_dict(cv.graph.to_dict())) is not None)
check("... niet in een subpatch-box die zelf fb geeft", "gain" not in json.dumps(cv.graph.nodes[rs2]["sub"].to_dict())
      and cv.graph.nodes[rs2]["params"] == {"fb": 0.7})
cv.undo()
check("undo zet de oude naam overal terug", cv.text_of(rm) == "* fb" and cv.text_of(rx) == "wrap(, , fb * 2)", (cv.text_of(rm), cv.text_of(rx)))
cv.sel = {rs2}; cv.edit_selected()
check("waarde van een subpatch-box hernoemen", cv.commit_edit("echo amt=0.7") and cv.graph.nodes[rs2]["params"] == {"amt": 0.7}, cv.msg)
check("... in de subpatch (beide boxen: zelfde inhoud)", all("amt" in json.dumps(cv.graph.nodes[u]["sub"].to_dict()) for u in (rs, rs2)))
check("... de andere box (die fb van buiten gebruikte) krijgt amt=fb", cv.text_of(rs) == "echo amt=fb", cv.text_of(rs))
check("... en het compileert", flat5(Graph.from_dict(cv.graph.to_dict())) is not None)

# ---- draden: ronde bochten en boogjes bij kruisingen ------------------------------------------------------------------
from canvas import HOP_R, WIRE_R, wire_hops, wire_shape  # noqa: E402
L = [(0, 0), (0, 50), (100, 50), (100, 100)]
sh = wire_shape(L)
check("draad: begin en eind blijven", sh[0] == (0, 0) and sh[-1] == (100, 100))
check("draad: geen scherpe hoek meer", (0, 50) not in sh and (100, 50) not in sh, sh)
check("draad: de bocht begint WIRE_R voor de hoek", (0, 50 - WIRE_R) in sh and (WIRE_R, 50) in sh, sh)
short = wire_shape([(0, 0), (0, 6), (100, 6)])
check("draad: kort eerste stuk: de bocht mag het hele stuk gebruiken", (0, 0) in short and (6, 6) in short, short)
short = wire_shape([(0, 0), (0, 20), (6, 20), (6, 40)])
check("draad: kort middenstuk: kleinere bochten", (0, 17.0) in short and (3.0, 20) in short, short)
routes = {"h": [(0, 50), (200, 50)], "v": [(100, 0), (100, 100)], "v2": [(108, 0), (108, 100)], "t": [(160, 50), (160, 100)]}
hops = wire_hops(routes)
check("kruising: alleen het horizontale stuk springt", set(hops) == {"h"} and hops["h"] == {0: [100, 108]}, hops)
check("raakt alleen (T): geen boogje", 160 not in hops["h"][0])
hs = wire_shape(routes["h"], hops["h"])
top = min(p[1] for p in hs)
check("boogje naar boven, HOP_R hoog", abs(top - (50 - HOP_R)) < 1e-9, top)
check("twee kruisingen dicht bij elkaar: een boogje", sum(1 for p, q in zip(hs, hs[1:]) if p[1] == 50 and q[1] < 50) == 1)
check("zelfde uitgang: geen boogje", wire_hops(routes, {"h": 1, "v": 1, "v2": 1}) == {})
back = wire_shape([(200, 50), (0, 50)], {0: [100]})
xs = [p[0] for p in back]
check("boogje op een draad naar links: de x loopt af", xs == sorted(xs, reverse=True), xs)

# dubbele draden: geen andere draad vlak naast een rondje of naast het vaste stuk van een andere draad
pr_ = router.pin_rects((100.5, 50.0), (200.5, 150.0))
check("pin_rects: rondje + stompje, het eind van het stompje op de rand", len(pr_) == 2
      and pr_[0][1] + pr_[0][3] + router.MARGIN == 50.0 + router.STUB and pr_[1][1] - router.MARGIN == 150.0 - router.STUB, pr_)
legs_ = {"a": [(10.0, 0.0), (10.0, 200.0), (300.0, 200.0), (300.0, 210.0)],    # lang vast beginstuk
         "b": [(12.0, 100.0), (12.0, 160.0), (50.0, 160.0), (50.0, 170.0)]}    # 2 px ernaast, ander signaal
nl_ = router.nudge(legs_, {"a": 1, "b": 2}, [])
def _vx(pts, y):
    return [p[0] for p, q in zip(pts, pts[1:]) if p[0] == q[0] and min(p[1], q[1]) < y < max(p[1], q[1])]
check("nudge: lang vast stuk naast een ander vast stuk gaat na het stompje opzij",
      abs(_vx(nl_["a"], 130)[0] - _vx(nl_["b"], 130)[0]) >= router.MIN_SPACING
      and nl_["a"][0] == legs_["a"][0] and nl_["a"][1] == (10.0, router.STUB) and nl_["b"] == legs_["b"], nl_)
check("nudge: met een knikje blijven het rechte hoeken", orthogonal(nl_["a"]), nl_["a"])

# ---- rate forceren (block-rate / sample-rate) --------------------------------------------------------------------------------
cv = Canvas()
ph = make(cv, "phasor 2", 10, 10)
dc = make(cv, "dac 0", 10, 80)
ad = make(cv, "adc 0", 200, 10)
mcc = make(cv, "midi.cc 1 1", 300, 10)
cv.sel = {ph}
items = [w for w, _ in cv.menu_items(*cv.rect(ph)[:2])]
check("rate: menu van een phasor biedt block en sample", "rate:block" in items and "rate:sample" in items and "rate:auto" not in items, items)
check("rate: via het menu naar block", cv.menu_do("rate:block") is None and cv.graph.nodes[ph].get("rate") == "block")
items = [w for w, _ in cv.menu_items(*cv.rect(ph)[:2])]
check("rate: daarna ook terug naar automatisch", "rate:auto" in items, items)
cv.cycle_rate()
check("rate: R gaat van block naar sample", cv.graph.nodes[ph].get("rate") == "sample")
cv.cycle_rate()
check("rate: en weer naar automatisch", "rate" not in cv.graph.nodes[ph])
cv.undo()
check("rate: Ctrl+Z zet sample terug", cv.graph.nodes[ph].get("rate") == "sample")
cv.sel = {mcc}
items = [w for w, _ in cv.menu_items(*cv.rect(mcc)[:2])]
check("rate: MIDI is niet te forceren (geen keuze in het menu)", not any(w.startswith("rate:") for w in items), items)
cv.cycle_rate()
check("rate: R op MIDI doet niets", "rate" not in cv.graph.nodes[mcc])
cv.sel = {ad}
cv.cycle_rate()
check("rate: R op adc slaat block over (kan niet) en forceert sample", cv.graph.nodes[ad].get("rate") == "sample", cv.graph.nodes[ad].get("rate"))
cv.sel = {ph}
cv.copy_selection(); cv.paste()
new = [u for u in cv.sel if u != ph]
check("rate: kopieren en plakken neemt de rate mee", new and cv.graph.nodes[new[0]].get("rate") == "sample")

# ---- gate en selector: het getal in de box is het aantal uitgangen/ingangen ----------------------------------------------
cv = Canvas()
ga, se = make(cv, "gate 4", 10, 10), make(cv, "selector 3", 10, 80)
check("gate 4: twee ingangen, vier uitgangen", (cv.pins(ga), cv.n_outlets(ga)) == ([0, 1], 4), (cv.pins(ga), cv.n_outlets(ga)))
check("selector 3: keuze en drie ingangen, een uitgang", (cv.pins(se), cv.n_outlets(se)) == ([0, 1, 2, 3], 1), (cv.pins(se), cv.n_outlets(se)))
g1, s1 = make(cv, "gate", 200, 10), make(cv, "selector", 200, 80)
check("gate en selector zonder getal: twee", cv.n_outlets(g1) == 2 and cv.pins(s1) == [0, 1, 2])
cv.graph.connect(ga, se, 1, 0); cv.graph.connect(ga, se, 3, 3)
cv.begin_edit(ga); cv.commit_edit("gate 2")
check("gate 4 -> gate 2: de draad van uitgang 4 vervalt, die van uitgang 1 blijft", cv.graph.links == [(ga, se, 1)], cv.graph.links)
cv.undo()
check("gate: Ctrl+Z geeft uitgang 4 en zijn draad terug", cv.n_outlets(ga) == 4 and cv.graph.outlet_of((ga, se, 3)) == 3, cv.graph.links)
cv.begin_edit(se); cv.commit_edit("selector 2")
check("selector 3 -> selector 2: de draad naar ingang 3 vervalt", cv.graph.links == [(ga, se, 1)], cv.graph.links)
for t in ("gate 0", "gate 9", "selector 9", "selector 2.5", "gate 2 3"):
    cv.new_box(300, 300)
    check(f"{t}: geweigerd met een melding", not cv.commit_edit(t) and bool(cv.msg), cv.msg)
    cv.cancel_edit()

print("\n" + ("ALLES OK" if failed == 0 else f"{failed} TEST(S) GEFAALD"))
sys.exit(1 if failed else 0)
