"""Voor test_web.py: laat de Python-editor uitrekenen waar elke box, aansluiting en bediening staat, met de tekst erbij. De webpagina
(web/src/view/layout.ts) moet op precies hetzelfde uitkomen: dan ziet een patch er in beide hetzelfde uit en komt elke draad goed uit.

    py -3 test/layout_cases.py uit.json [patch.direk ...]"""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))
from canvas import Canvas                                                       # noqa: E402
from canvas_base import BoxTextError, num_digit, num_text, num_unit, parse_box_text   # noqa: E402
from nodespec import TYPES, LEARN_WIDGETS                                       # noqa: E402
from graph import Graph                                                         # noqa: E402
from patchfile import dumps, loads                                              # noqa: E402

GRIDS = ["knobs", "sliders", "toggles", "triggers", "momentaries", "nums"]


def node(g, text, pos, **more):
    spec, args = parse_box_text(text, ("i", "top"))
    u = g.add_node(spec["name"], args, pos)
    g.nodes[u].update(more)
    return u


def every_box(rnd):
    """Een patch met elk soort box, bediening in verschillende maten, matrices, subpatches in elkaar, een loop en een if."""
    g, at = Graph(), iter((x * 260 + 10, y * 190 + 10) for y in range(200) for x in range(8))
    for spec in TYPES.values():
        if spec.get("internal"):
            continue
        for text in (spec["name"], spec["name"] + " 1", spec["name"] + " naam 2 3") if spec["kind"] != "param" else ("param naam", "param naam 3"):
            try:
                node(g, text, next(at))
            except BoxTextError:
                pass
    widgets = ["slider", "slider -1 1", "knob", "knob 20 20000", "toggle", "toggle 0 5 7", "trigger", "momentary", "num", "num 0 10", "meter"]
    grids = [f"{t['name']} {a}" for t in TYPES.values() if t.get("grid") for a in ("4", "2 3", "lang_woord 3 2", "x col 2 4")]

    def fill(h, where):
        for text in widgets + grids:
            more = {}
            if rnd.random() < 0.5:
                more["w"] = rnd.choice([10, 30, 61.5, 140])
            if rnd.random() < 0.5:
                more["h"] = rnd.choice([12, 25, 90.25])
            u = node(h, text, next(where), **more)
            w = TYPES[h.nodes[u]["type"]].get("widget")
            if w in LEARN_WIDGETS and rnd.random() < 0.6:
                h.nodes[u]["learn"] = {"kind": "note" if w in ("toggle", "trigger", "momentary") else rnd.choice(["cc", "bend", "nrpn", "pat"]),
                                       "ch": rnd.randint(1, 16), "num": rnd.randint(0, 127)}
            if w not in (None, "meter"):
                h.nodes[u]["val"] = rnd.choice([0, 1, 0.37, 12])
    fill(g, at)
    for text in ("sub mix", "for i 2 5", "if", "sub leeg", "for i 0 0"):
        u = node(g, text, next(at), **({"flip": True} if rnd.random() < 0.3 else {}))
        h = g.nodes[u]["sub"]
        if "leeg" in text:
            continue
        inner = iter((rnd.randrange(0, 900), rnd.randrange(0, 700)) for _ in range(500))
        fill(h, inner)
        node(h, "param top 7", (0, 0))
        node(h, "knob 0 top" if "for" not in text else "knob 0 i*2", (950, 20))
        v = node(h, "sub diep", (400, 800))
        fill(h.nodes[v]["sub"], inner)
        for k in range(rnd.randint(0, 5)):
            node(h, f"in {k}", (50 * k, 900))
        for k in range(rnd.randint(0, 5)):
            node(h, f"out {k} naam", (50 * k, 950))
    for text in ("// een lang stuk commentaar dat over meer regels gaat", "clip(adc(0)*0.5, -1, 1)+sin(110)*0.25", "+ 1", "adsr", "dsy.delay 0.5"):
        for w in (None, 60, 111.5):
            for flip in (False, True):
                try:
                    u = node(g, text, next(at), **({"w": w} if w else {}), **({"flip": True, "h": 70} if flip else {}))
                except BoxTextError:
                    break
    ids = list(g.nodes)
    for _ in range(400):                                    # draden door elkaar heen: alleen waar ze heen kunnen
        a, b = rnd.choice(ids), rnd.choice(ids)
        cv = Canvas(g)
        if cv.n_outlets(a) and cv.pins(b):
            try:
                g.connect(a, b, rnd.choice(cv.pins(b)), rnd.randrange(cv.n_outlets(a)))
            except Exception:
                pass
    return g


def places(cv):
    """Van elk (sub)venster de boxen, en verder naar binnen."""
    g = cv.graph
    boxes = []
    for u in sorted(g.nodes):
        text = not cv.widget(u) and not cv.is_grid(u)
        boxes.append({
            "uid": u, "fid": str(cv.fid(u)), "at": cv.rect(u), "text": cv.shown_text(u) if text else "", "title": cv.grid_title(u) if cv.is_grid(u) else "",
            "ins": [[k, *cv.pin_pos(u, "in", k)] for k in cv.pins(u)], "outs": [cv.pin_pos(u, "out", k) for k in range(cv.n_outlets(u))],
            "items": [{"fid": str(cv.fid(p)), "at": r, "widget": cv.widget(p), "level": cv.is_level(p), "tag": cv.learn_tag(p),
                       "value": None if cv.widget(p) in (None, "meter", "trigger") else cv.widget_value(p),
                       "limits": None if cv.widget(p) in (None, "meter", "trigger") else cv.widget_limits(p)}
                      for p, r in cv.items(u)],
        })
    out = [{"path": list(cv.path), "boxes": boxes}]
    for u in sorted(g.nodes):
        if TYPES[g.nodes[u]["type"]]["kind"] in ("sub", "loop", "if"):
            cv.path.append(u)                               # (niet cv.enter: die schuift overlappende boxen uit elkaar)
            out += places(cv)
            cv.path.pop()
    return out


def main(out, *files):
    rnd, cases = random.Random(1), []
    for k in range(4):
        cases.append((f"alles {k}", dumps(every_box(rnd).to_dict())))
    cases += [(Path(f).name, Path(f).read_text(encoding="utf-8")) for f in files]
    done = [{"name": name, "text": text, "places": places(Canvas(Graph.from_dict(loads(text))))} for name, text in cases]
    nums = []
    for _ in range(3000):
        v, n = rnd.choice([0.0, 1.0, -1.0]) if rnd.random() < 0.05 else rnd.uniform(-10, 10) * 10 ** rnd.randint(-9, 12), rnd.randint(1, 12)
        i = rnd.randint(-2, 14)
        unit = num_unit(v, i, n)
        nums.append([v, n, i, num_text(v, n), unit, num_digit(v, unit, n)])
    Path(out).write_text(json.dumps({"patches": done, "nums": nums}, default=lambda x: None).replace("Infinity", "null"), encoding="utf-8")
    print(f"{len(done)} patches, {sum(len(p['boxes']) for d in done for p in d['places'])} boxen")


if __name__ == "__main__":
    main(*sys.argv[1:])
