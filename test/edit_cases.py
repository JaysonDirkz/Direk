"""Voor test_web.py: bewerkt patches met de Python-editor (muis, toetsen, getypte tekst) en legt na elke handeling vast hoe de patch, de selectie
en de melding zijn. De webpagina (web/src/edit) doet dezelfde handelingen en moet op hetzelfde uitkomen. Draden zijn op de webpagina bochten
in plaats van hoeken: daarom krijgt de Python-editor hier de draden zoals de pagina ze tekent.

    py -3 test/edit_cases.py uit.json"""
import json
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "editor"), str(ROOT / "test")]
import canvas_base                                                              # noqa: E402
from canvas import Canvas, legacy_only                                          # noqa: E402
from canvas_base import ALIGN_MENU, BoxTextError, parse_box_text, suggestions   # noqa: E402
from compiler import GraphError                                                 # noqa: E402
from graph import Graph                                                         # noqa: E402
from nodespec import TYPES                                                      # noqa: E402

TEXTS = """+ 1|* 0.5|- |adc 0|adc 1|dac 0|dac 0 1|clip 0 1|? 1 2|sin 110|sin|slider|slider -1 1|knob 0 10|num|num 0 100|toggle|trigger|momentary|meter|sliders 4|knobs 2 3|nums naam 2 2
toggles x col 1 4|momentaries 3|triggers 2|sub mix|sub echo|mix|echo|sub1|sub2|for i 0 4|for j 0 8|if|if poort|in 0|in 1 links|out 0|out 1|in|out|param tijd 6|tijd 6|fb 0.5|fb 0.7|drempel 2*3
mix 1|echo time_ms=6 fb=0.5|mix tijd=3|echo time=2|sin(adc(0)*0.5)|clip(, 0, 1)|wrap(in(0) + 5)|if(, , 5)|gain in(0)*0.5|gain|gain in(0)*g|gain g=2|// een stuk commentaar|comment|0.5|-3|3 4
onzin|slidr|const|const 1 2|metro 100|dsy.metro 4|metro|sub metro|metro x=1|midi.notein 1|midi.ccin 7|delta|delta 3|adsr|dsy.adsr|adc 10|adc 1.5|+ i|* i*2|clip 0 i|+ j|buffer b 100
peek b|poke b|peek|send a|recv a|s a|r a|mc.pack 2|mc.unpack 2|pack 3|unpack 3|nieuw a = in(0); out(0, a + 1)|x = 3|return 1|out(1, adc(0))|y sin(2)|blksize|samplerate|+ samplerate|delay 100
dsy.oscillator 440|dsy.svf|dsy.delay 0.5|midi.sysexout 3|midi.sysexout("abc", , 65)|and|&&|==|= 2|in 0 1 2|in a b|out -1|sub|sub 3|sub a b|for|for i|for i 0|loop|1e3|0,25|clip 0,1 0,9|mtof|~|!|dac""".replace("\n", "|").split("|")


def fold(line):
    """Als bend() en along() in web/src/view/paint.ts."""
    (ax, ay, fa), (bx, by, fb) = line
    ka, kb = (max(12, abs(bx - ax if f else by - ay) / 2) for f in (fa, fb))
    c = [(ax, ay), (ax + ka, ay) if fa else (ax, ay + ka), (bx - kb, by) if fb else (bx, by - kb), (bx, by)]
    out = []
    for k in range(25):
        t = k / 24
        u = 1 - t
        w = (u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t)
        out.append(tuple(sum(f * p[i] for f, p in zip(w, c)) for i in (0, 1)))
    return out


class Curved(Canvas):
    def routes(self, moving=None):
        g = self.graph
        return {l: fold(((*self.pin_pos(l[0], "out", g.outlet_of(l)), self.flipped(l[0])), (*self.pin_pos(l[1], "in", l[2]), self.flipped(l[1])))) for l in g.links}


def state(cv, what):
    d, ed = cv.drag, cv.edit
    kinds = [e[0] for e in cv.pop_events()]
    return {"path": list(cv.path), "sel": sorted(cv.sel), "links": sorted(cv.sel_links), "msg": cv.msg, "drag": d and d["kind"], "hang": cv.hanging,
            "structure": bool(({"structure", "param"} if what == "text" else {"structure"}) & set(kinds)), "edit": ed and [ed.uid, ed.x, ed.y, ed.text, ed.insert], "typing": cv.typing and cv.typing["text"],
            "guides": bool(d and d.get("guides")),
            "steps": [len(cv.undo_stack), len(cv.redo_stack)]}


class Run:
    def __init__(self, seed):
        self.rnd, self.cv, self.log = random.Random(seed), Curved(Graph()), []
        self.last = None

    def do(self, what, *args):
        cv = self.cv
        x = {"down": lambda x, y, k: cv.mouse_down(x, y, **k), "move": lambda x, y, k: cv.mouse_move(x, y, **k), "up": lambda x, y, s: cv.mouse_up(x, y, s),
             "cancel": cv.cancel_wire, "delete": cv.delete_selection, "undo": cv.undo, "redo": cv.redo, "flip": cv.flip, "cycle": cv.cycle_rate, "block": cv.toggle_block_delay,
             "encapsulate": cv.encapsulate, "explode": cv.explode, "align": cv.align, "nudge": cv.nudge, "copy": cv.copy_selection, "paste": cv.paste, "json": self.json,
             "all": cv.select_all, "leave": cv.leave, "new": cv.new_box, "edit": cv.edit_selected, "text": cv.finish_edit, "num": cv.type_num, "numdone": cv.type_num_done,
             "menu": self.menu, "do": cv.menu_do, "hit": self.hit, "fix": cv.fix_overlaps, "max": self.limit, "insert": self.insert, "learn": self.learn}[what]
        try:
            got = x(*args)
        except GraphError as e:
            cv.rollback()
            got = ["fout", str(e)]
        s, text = state(cv, what), json.dumps(cv.root.to_dict())
        self.log.append({"do": [what, *args], "got": got if what in ("menu", "hit", "insert") or isinstance(got, list) else None, "state": s, **({"graph": json.loads(text)} if text != self.last else {})})
        self.last = text

    def json(self, at):
        return self.cv.paste_json(self.cv.clipboard_json, at) and None

    def limit(self, n):
        canvas_base.MAX_NODES = n

    def insert(self):
        return sorted([u, list(l)] for u, l in self.cv.insert_preview(set(self.cv.sel)).items())

    def learn(self, u):
        self.cv.graph.nodes[u]["learn"] = {"kind": "cc", "ch": 2, "num": 7}

    def menu(self, x, y):
        return [k for k, _ in self.cv.menu_items(x, y) if not k.startswith(("learn", "unlearn"))]

    def hit(self, x, y):
        h = self.cv.hit(x, y)
        if h is None:
            return None
        u = self.cv.top(h[1]) if h[0] != "link" else list(h[1])
        return [h[0], u, str(self.cv.fid(h[1])) if h[0] in ("slider", "value", "press") else h[2]]

    # ---- iets kiezen om op te klikken
    def spot(self):
        cv, rnd = self.cv, self.rnd
        ids, kind = sorted(cv.graph.nodes), rnd.random()
        if not ids or kind < 0.06:
            return rnd.uniform(0, 900), rnd.uniform(0, 700)
        u = rnd.choice(sorted(cv.sel & set(ids)) or ids) if rnd.random() < 0.3 else rnd.choice(ids)
        x, y, w, h = cv.rect(u)
        if kind < 0.2 and cv.graph.links:
            pts = cv.routes()[rnd.choice(sorted(cv.graph.links))]
            p = pts[rnd.randrange(len(pts))]
        elif kind < 0.26 and cv.sel_links:
            p = rnd.choice(cv.wire_handles() or [((x, y),)])[0]
        elif kind < 0.42 and cv.n_outlets(u):
            p = cv.outlet_anchor(u, rnd.randrange(cv.n_outlets(u)))
        elif kind < 0.58 and cv.pins(u):
            p = cv.inlet_anchor(u, rnd.choice(cv.pins(u)))
        elif kind < 0.68 and cv.items(u):
            _, (a, b, c, d) = rnd.choice(cv.items(u))
            p = (a + c * rnd.random(), b + d * rnd.random())
        elif kind < 0.76:
            p = rnd.choice([(x + w - 1, y + h / 2), (x + w / 2, y + h - 1), (x + w - 1, y + h - 1)])
        else:
            p = (x + w * rnd.random(), y + h * rnd.random())
        far = rnd.choice([0.02, 0.02, 4])                    # (net niet precies op een rand: daar beslist de afronding)
        return p[0] + rnd.uniform(-far, far), p[1] + rnd.uniform(-far, far)

    def keys(self, *names):
        return {k: True for k in names if self.rnd.random() < 0.13}

    def drag(self, a, b, down=None, on=None):
        rnd = self.rnd
        self.do("down", *a, self.keys("shift", "alt", "ctrl") if down is None else down)
        shift = False
        if self.cv.edit is None and self.cv.drag:
            for k in range(rnd.randint(1, 3), 0, -1):
                keys = self.keys("shift", "alt") if on is None else on
                shift = keys.get("shift", False)
                self.do("move", a[0] + (b[0] - a[0]) / k, a[1] + (b[1] - a[1]) / k, keys)
            if rnd.random() < 0.3:
                self.do("insert")
        self.do("up", *b, shift)

    def click(self):
        p = self.spot()
        self.do("down", *p, self.keys("shift", "alt", "ctrl", "double"))
        self.do("up", *p, False)

    def box(self, text=None):
        self.do("new", self.rnd.uniform(0, 900), self.rnd.uniform(0, 700))
        self.do("text", text or self.rnd.choice(TEXTS))

    def step(self):
        rnd, cv, k = self.rnd, self.cv, self.rnd.random()
        if cv.edit is not None:
            return self.do("text", rnd.choice(TEXTS + [cv.edit.text] * 60))
        if cv.hanging:
            if rnd.random() < 0.2:
                return self.do("cancel")
            p = self.spot()
            self.do("move", *p, {})
            self.do("down", *p, {})
            return self.do("up", *p, False)
        if k < 0.10 or len(cv.graph.nodes) < 5:
            return self.box()
        if k < 0.42:
            return self.drag(self.spot(), self.spot())
        if k < 0.56:
            return self.click()
        if k < 0.60:
            a, b = self.spot(), self.spot()
            return self.drag((a[0] - 60, a[1] - 60), b)
        if k < 0.64:                                        # met Shift een box in een draad
            u = rnd.choice(sorted(cv.graph.nodes))
            if cv.graph.links:
                x, y, w, h = cv.rect(u)
                p = cv.routes()[rnd.choice(sorted(cv.graph.links))][12]
                return self.drag((x + 2, y + 1), (p[0] - w / 2 + 2, p[1] - h / 2 + 1), {"shift": True}, {"shift": True})
        if k < 0.66:
            return self.do("learn", rnd.choice([u for u in cv.graph.nodes if cv.widget(u) in ("slider", "knob", "num")] or [next(iter(cv.graph.nodes))])) if any(
                cv.widget(u) in ("slider", "knob", "num") for u in cv.graph.nodes) else None
        if k < 0.70:
            p = self.spot()
            self.do("hit", *p)
            if (cv.hit(*p) or ("link",))[0] != "link":
                self.do("menu", *p)
                items = [i for i, _ in cv.menu_items(*p) if not i.startswith(("learn", "unlearn"))]
                if rnd.random() < 0.5:
                    self.do("do", rnd.choice(items))
            return None
        if k < 0.73:
            for ch in rnd.choice(["12", "-3.5", "..5", "999", "-", "1-2"]):
                self.do("num", ch)
            return self.do("numdone", rnd.random() < 0.8)
        what = rnd.choice(["delete", "undo", "undo", "undo", "redo", "redo", "flip", "cycle", "block", "encapsulate", "encapsulate", "explode", "align", "align", "nudge", "copy", "copy", "paste", "paste",
                           "json", "all", "leave", "leave", "edit", "edit", "edit", "fix", "do"])
        if what == "json" and not cv.clipboard:
            return None
        args = {"encapsulate": lambda: [rnd.random() < 0.3], "align": lambda: [rnd.choice(ALIGN_MENU)[0]], "nudge": lambda: [rnd.choice([-10, -1, 0, 1, 10]), rnd.choice([-10, 0, 1])],
                "paste": lambda: [rnd.choice([None, [rnd.uniform(0, 500), rnd.uniform(0, 500)]])], "json": lambda: [[rnd.uniform(0, 500), rnd.uniform(0, 500)]],
                "do": lambda: [rnd.choice(["rate:auto", "rate:block", "rate:sample"])]}.get(what, list)()
        self.do(what, *args)
        if what == "edit" and cv.edit is not None and rnd.random() < 0.5:
            self.do("text", rnd.choice([cv.edit.text + " 1", cv.edit.text + "2", "x" + cv.edit.text]))
        return None


def play(seed):
    run = Run(seed)
    run.do("max", 40 if seed % 5 == 0 else 200)
    for _ in range(10):
        run.box()
    while len(run.log) < 400:
        run.step()
    return run.log


def texts():
    """Getypte tekst los: alle nodes met van alles erachter, en de keuzelijst bij elk begin van een naam."""
    rnd, names, out = random.Random(3), sorted({s for t in TYPES.values() for s in (t["name"], *t.get("aliases", ()))}), []
    tails = ["", " 1", " 1 2", " 0.5 3 4", " naam", " naam 2", " naam 2 3", " i", " i*2 1", " 1,5", " -1", " x col 2 2", " 1 2 3 4 5 6", "(1)", "(, 2)", "(adc(0), 1)", " nan", " 1_0", " 9 9", " i+onbekend", " 1.5"]
    every = TEXTS + [n + t for n in names for t in tails] + ["", " ", "\n", "(", ")", "1+", "a.b", "é", "sin 1 # x", "in(0", "for i 0 4 5", "if a b", "if 1", "in x 1", "out 1.5", "IN 0", "Sub Mix"]
    for t in every:
        loop = rnd.choice([(), ("i",), ("i", "naam")])
        try:
            spec, args = parse_box_text(t, loop)
            got = [spec["name"], args]
        except BoxTextError as e:
            got = str(e)
        out.append([t, loop, got])
    begins = sorted({n[:k] for n in names for k in range(1, len(n) + 1)} | {"slidr", "0.5", "sin ", " si", "ech", "mi", "x", "osclator", "zzz", "METRO"})
    subs = ["mix", "midas", "echo", "metro", "sin", "Sinus"]
    return out, [[b, s, [list(x) for x in suggestions(b, subs=s)], legacy_only(b)] for b in begins for s in ([], subs)]


def main(out, runs="60"):
    with ProcessPoolExecutor() as pool:
        logs = list(pool.map(play, range(int(runs))))
    typed, lists = texts()
    Path(out).write_text(json.dumps({"runs": logs, "texts": typed, "lists": lists}), encoding="utf-8")
    print(f"{sum(map(len, logs))} handelingen")


if __name__ == "__main__":
    main(*sys.argv[1:])
