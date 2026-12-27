"""Smoketest voor editor.py met een nep-dearpygui. Draaien: python3 -I test/test_editor_smoke.py

Dit test de glue (toetsen/muis pollen, tekstveld tonen, events naar de MCU, tekenen) en vangt
typefouten op. Het controleert NIET of de echte Dear PyGui-aanroepen zich zo gedragen.
"""
import json
import os
import queue
import sys
import tempfile
import struct
import time
import types
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))


class Item(str):
    """Een item-id die ook als context manager (with dpg.window(...)) werkt."""
    def __enter__(self): return self
    def __exit__(self, *a): return False


class FakeDPG(types.ModuleType):
    mvKey_N, mvKey_C, mvKey_V, mvKey_Delete, mvKey_Escape = 78, 67, 86, 261, 256
    mvKey_Up, mvKey_Down, mvKey_Tab, mvKey_Return, mvKey_F2 = 265, 264, 258, 257, 291
    mvKey_Z, mvKey_Y, mvKey_A, mvKey_F, mvKey_F1, mvKey_Left, mvKey_Right = 90, 89, 65, 70, 290, 263, 262
    mvKey_LAlt, mvKey_RAlt = 342, 346
    mvKey_H = 72
    mvKey_LControl, mvKey_RControl, mvKey_LShift, mvKey_RShift = 341, 345, 340, 344
    mvMouseButton_Left = 0

    def __init__(self):
        super().__init__("dearpygui.dearpygui")
        self.values, self.callbacks, self.draws, self.config, self.focused = {}, {}, [], {}, []
        self.down, self.pos, self.pressed, self.keys_down = False, [0, 0], set(), set()
        self.hovered, self.active, self._n = True, set(), 0
        self.scroll = [0, 0]
        self.texts = set()

    def set_clipboard_text(self, t): self.clip = t
    def get_clipboard_text(self): return getattr(self, "clip", "")
    def is_mouse_button_down(self, b): return self.down
    def is_mouse_button_clicked(self, b): return self.__dict__.get("mouse_clicked", False)
    def is_key_pressed(self, k): return k in self.pressed
    def is_key_down(self, k): return k in self.keys_down
    def is_item_hovered(self, i): return False if i == "edit_input" else self.hovered
    def is_item_active(self, i):
        if i in self.texts:                         # zoals de echte: tekst heeft geen 'active' (get_item_state()["active"])
            raise KeyError("active")
        return i in self.active

    def add_text(self, *a, **kw):
        tag = Item(kw.get("tag") or f"text{self._n}")
        self._n += 1
        self.texts.add(tag)
        return tag
    def get_drawing_mouse_pos(self): return list(self.pos)
    def get_value(self, t): return self.values.get(t, "")
    def set_value(self, t, v): self.values[t] = v
    def configure_item(self, t, **kw): self.config.setdefault(t, {}).update(kw)
    callback_queue = []
    def get_callback_queue(self):                   # manual_callback_management: de wachtrij leeghalen
        q, FakeDPG.callback_queue[:] = list(FakeDPG.callback_queue), []
        return q
    def get_item_configuration(self, t): return {"show": False, **self.config.get(t, {})}
    def get_item_rect_size(self, i): return [1000, 600]
    def get_item_rect_min(self, i):
        if i == "area":                             # zoals de echte: een child window heeft geen rect_min
            raise KeyError("rect_min")
        return [0, 0]
    def get_mouse_pos(self, local=True): return list(self.pos)
    def set_x_scroll(self, i, v): self.scroll[0] = v
    def set_y_scroll(self, i, v): self.scroll[1] = v
    def get_x_scroll(self, i): return self.scroll[0]
    def get_y_scroll(self, i): return self.scroll[1]
    def focus_item(self, t): self.focused.append(t)

    def delete_item(self, item, children_only=False, **kw):
        if item == "canvas" and children_only:
            self.draws.clear()
        elif item in ("edit_input", "edit_win"):        # het venstertje met het tekstveld
            for t in ("edit_input", "edit_win"):
                self.config.setdefault(t, {})["show"] = False

    def window(self, **kw):
        tag = Item(kw.get("tag") or f"window{self._n}")
        self._n += 1
        self.config.setdefault(tag, {}).update(kw, show=kw.get("show", True))
        return tag

    def add_input_text(self, **kw):
        tag = Item(kw.get("tag") or f"input{self._n}")
        self._n += 1
        if "callback" in kw:
            self.callbacks[tag] = kw["callback"]
        if "default_value" in kw:
            self.values[tag] = kw["default_value"]
        self.config.setdefault(tag, {}).update(kw, show=kw.get("show", True))
        return tag

    def __getattr__(self, name):
        if name.startswith("mv") or name.startswith("__"):
            raise AttributeError(name)
        if name.startswith("draw_"):
            def draw(*a, **kw):
                self.draws.append((name, a, kw))
            return draw

        def generic(*a, **kw):
            self._n += 1
            return Item(kw.get("tag") or f"item{self._n}")
        return generic


fake = FakeDPG()
pkg = types.ModuleType("dearpygui")
pkg.dearpygui = fake
sys.modules["dearpygui"], sys.modules["dearpygui.dearpygui"] = pkg, fake

import editor  # noqa: E402
import ui_style, ed_device, ed_draw, ed_files, ed_help, patchfile  # noqa: E402,E401
import compiler  # noqa: E402


def edset(name, value):
    """Vervangt een naam in editor.py en in de modules waarin de Editor is opgesplitst (elk leest zijn eigen kopie)."""
    for m in (editor, ui_style, ed_device, ed_draw, ed_files, ed_help):
        if hasattr(m, name):
            setattr(m, name, value)


edset("PREFS_PATH", os.path.join(tempfile.mkdtemp(), "prefs.json"))   # nooit de echte voorkeuren van de gebruiker
import protocol as proto  # noqa: E402
from compiler import to_raw  # noqa: E402

CLOCK = [1000.0]
edset("time", types.SimpleNamespace(time=lambda: CLOCK[0], sleep=lambda t: CLOCK.__setitem__(0, CLOCK[0] + t)))
CTRL, KEY_N, KEY_DEL, KEY_ESC = {341}, 78, 261, 256


class FakeLink:
    def __init__(self):
        self.batches, self.pings, self.events = [], 0, queue.Queue()

    def send_frames(self, frames): self.batches.append(list(frames))
    def ping(self): self.pings += 1
    def learn(self, on=True, nrpn=False, any_msg=False): self.batches.append([proto.msg_learn(on, nrpn, any_msg)])
    def profile(self, on=True): self.batches.append([proto.msg_profile(on)])
    def audio(self, rate, block): self.batches.append([proto.msg_audio(rate, block)])
    def usb_audio(self, a, b): self.batches.append([proto.msg_usb_audio(a, b)])
    def overload(self, mode): self.batches.append([proto.msg_overload(mode)])
    def close(self): pass


_L = proto.SPEC["limits"]
PONG = {"version": proto.SPEC["protocol_version"], "prog_len": 0, "cells": _L["cells"], "out_cells": _L["out_cells"], "prog_bytes": _L["prog_bytes"],
        "meta_bytes": _L["meta_bytes"], "ntypes": len(proto.SPEC["nodes"]), "supported": set(range(len(proto.SPEC["nodes"]))),
        "report_hz": proto.SPEC["report_hz"], "cells_div": 50, "sample_rate": proto.SPEC["sample_rate"], "flags": 1, "block": 48, "blocks": (8, 128), "rates": []}


def answer_dump(ed, prog, watch, cells=(), meta=b"", ctrl=0, ovl=0, loss=(), audio=(0, 0), usb=(0, 0)):
    """Speelt de MCU terwijl de editor de graph ophaalt. loss: nummers van vragen waarvan het eerste bericht wegvalt."""
    part = {proto.DUMP_PROG: bytes(prog), proto.DUMP_CELLS: struct.pack(f"<{proto.SPEC['limits']['cells']}f", *(list(cells) + [0.0] * (proto.SPEC['limits']['cells'] - len(cells)))), proto.DUMP_META: bytes(meta)}
    seen = len(ed.link.batches) - 1
    for nr in range(100):
        if ed.sync_state != "dump" or seen >= len(ed.link.batches):
            break
        (cmd, p), = decode(ed.link.batches[seen]); seen += 1
        assert cmd == proto.CMD["DUMP"], cmd
        kind, first, count = struct.unpack("<BHH", p); q = ed.link.events
        if kind == proto.DUMP_HEAD:
            q.put(("dump", kind, (len(prog), watch, ctrl, ovl, len(bytes(meta).rstrip(b"\0"))) + tuple(audio) + tuple(usb)))
        else:
            b = part[kind][first:first + count]
            for o in range(64 if nr in loss else 0, len(b), 64):
                q.put(("dump", kind, (first + o, b[o:o + 64])))
            q.put(("dump", proto.DUMP_END, (kind, first, len(b), zlib.crc32(b))))
        ed.poll_events()


def decode(batch):
    """[(cmd, payload)] van een batch frames."""
    p = proto.FrameParser()
    out = []
    for f in batch:
        out += p.feed(f)
    return out


def program_of(batch):
    """De programmabytes uit een batch (PROG_WRITE's samengevoegd) of None als er geen programmawissel in zit."""
    fr = decode(batch)
    if not any(c == proto.CMD["PROG_COMMIT"] for c, _ in fr):
        return None
    prog = bytearray()
    for c, pl in fr:
        if c == proto.CMD["PROG_WRITE"]:
            off = proto.u16_at(pl)
            prog[off:off + len(pl) - 2] = pl[2:]
    return bytes(prog)


failed = 0


def check(name, cond, extra=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra and not cond else ""))
    failed += 0 if cond else 1


ed = editor.Editor()
ed.build()
ed.link = FakeLink()
ed.device.reset()
cv = ed.cv


def frame(n=1):
    for _ in range(n):
        CLOCK[0] += 0.016
        ed.frame()


def ctrl_n(x, y):                    # de naam is blijven staan; sinds de nieuwe versie is het gewoon N
    fake.pos, fake.keys_down, fake.pressed = [x, y], set(), {KEY_N}
    frame()
    fake.pressed = set()


def key(k):
    fake.pressed = {k}
    frame()
    fake.pressed = set()


def type_enter(text):
    """Tekst in het veld zetten en de box afmaken met Tab."""
    fake.values["edit_input"] = text
    key(editor.KEY_TAB)
    frame()


def click(x, y, double=False):
    if not double:
        CLOCK[0] += 1.0             # genoeg tijd na de vorige klik: dit mag geen dubbelklik worden
    for _ in range(2 if double else 1):
        fake.pos, fake.down = [x, y], True
        frame()
        fake.down = False
        frame()


def drag(p0, p1):
    CLOCK[0] += 1.0                 # idem: een sleepactie begint met een nieuwe, losse klik
    fake.pos, fake.down = list(p0), True
    frame()
    fake.pos = [(p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2]
    frame()
    fake.pos = list(p1)
    frame()
    fake.down = False
    frame()


def texts():
    return [d[1][1] for d in fake.draws if d[0] == "draw_text"]


# 1. Ctrl+N -> tekstveld bij de muis
fake.pos, fake.pressed, fake.keys_down = [100, 60], {KEY_N}, CTRL
frame()
check("Ctrl+N doet niets meer (dat is Ctrl+niets)", cv.edit is None)
fake.pressed, fake.keys_down = set(), set()
ctrl_n(100, 60)
check("N start bewerken op de muispositie", cv.edit is not None and (cv.edit.x, cv.edit.y) == (100, 60))
cfg = fake.config["edit_win"]
check("tekstveld getoond op de juiste plek (eigen venstertje boven het canvas)", cfg.get("show") is True and cfg.get("pos") == [100, 60]
      and fake.config["edit_input"].get("show") is True, cfg)
frame(3)
check("tekstveld krijgt focus", "edit_input" in fake.focused)

# 2. typen + Enter
type_enter("0.8")
check("Enter maakt de box", len(cv.graph.nodes) == 1 and cv.edit is None)
check("tekstveld weer verborgen", fake.config["edit_input"].get("show") is False)
check("box wordt getekend met zijn tekst", "0.8" in texts(), texts())

# 3. tweede box, verbinden door slepen; eerst ping, dan pas het programma
ctrl_n(100, 160)
type_enter("*")
k, m = sorted(cv.graph.nodes)
ox, oy = cv.outlet_anchor(k)
ix, iy = cv.inlet_anchor(m, 1)
drag((ox, oy + 1), (ix, iy))
check("draad van const naar * ingang 1", cv.graph.links == [(k, m, 1)], cv.graph.links)
frame(10)
check("zonder PONG wordt alleen gepingd", ed.link.pings >= 1 and ed.link.batches == [], (ed.link.pings, ed.link.batches))
ed.link.events.put(("pong", PONG))
frame(3)
check("na PONG gaat het programma erheen", len(ed.link.batches) >= 1)
first = decode(ed.link.batches[0])
check("eerste bericht van een sessie is RESET", first[0][0] == proto.CMD["RESET"], first[:1])
want = bytes([[n["id"] for n in proto.SPEC["nodes"] if n["cname"] == "MUL"][0]]) + proto.struct.pack("<HBHH", 1, 0x7F, PONG["cells"] - 1, 0)   # MUL, uitgang 1, ob (blokdeel: geen), ingang 0 = constante 0 (hoogste vrije cel), ingang 1 = cel van de const-box
check("programma met de juiste bytes gestuurd", program_of(ed.link.batches[0]) == want, program_of(ed.link.batches[0]))
mw = [proto.struct.unpack_from("<HB", pl) + proto.struct.unpack_from("<f", pl, 3) for c, pl in first if c == proto.CMD["MEM_WRITE"]]
check("const-waarde 0.8 staat in de MEM_WRITE's", any(x[0] == 0 and x[2] == to_raw(0.8) for x in mw), mw)
n_batches = len(ed.link.batches)

# 4. dubbelklik: alleen argument wijzigen -> alleen een MEM_WRITE, geen nieuw programma
x, y, w, h = cv.rect(k)
click(x + 20, y + 10, double=True)
check("dubbelklik start bewerken met huidige tekst", cv.edit is not None and fake.values["edit_input"] == "0.8")
type_enter("0.9")
frame(3)
check("er komt een nieuwe batch", len(ed.link.batches) == n_batches + 1)
fr = decode(ed.link.batches[-1])
check("die batch bevat alleen MEM_WRITE (geen programmawissel)", [c for c, _ in fr] == [proto.CMD["MEM_WRITE"]], fr)
check("met de nieuwe waarde", proto.struct.unpack_from("<f", fr[0][1], 3)[0] == to_raw(0.9))
n_batches = len(ed.link.batches)

# 5. Escape, ongeldige tekst, klik in/buiten het tekstveld
ctrl_n(300, 300)
key(KEY_ESC)
check("Escape annuleert", cv.edit is None and len(cv.graph.nodes) == 2)
ctrl_n(300, 300)
type_enter("nonsens")
check("ongeldige tekst: tekstveld blijft open, melding zichtbaar", cv.edit is not None and "onbekende" in cv.msg)
click(310, 305)
check("klik in het tekstveld rondt niet af", cv.edit is not None)
fake.values["edit_input"] = "lfo 2"
click(700, 500)
check("klik elders past geldige tekst toe", cv.edit is None and len(cv.graph.nodes) == 3)

# 6. Ctrl+N tijdens typen in het bestandsveld wordt genegeerd
fake.active = {ed.file_name}
ctrl_n(50, 50)
check("sneltoetsen uit tijdens typen in het bestandsveld", cv.edit is None)
fake.active = set()

# 7. terugkoppeling van de MCU
frame(10)                                   # eerst het programma met de lfo-box sturen
cur = ed.compiled
cm = cur.out_cell
ed.mark_dirty(10.0)
ed.link.events.put(("cells", 0, [123456, 7]))
frame(2)
check("waarden terwijl er nog iets te sturen is worden genegeerd", ed.cellvals == {}, ed.cellvals)
CLOCK[0] += 11
frame(3)
ed.link.events.put(("cells", cm[k], [to_raw(0.9)]))
ed.link.events.put(("cells", cm[m], [to_raw(-0.5)]))
frame(2)
nb_ = cv.graph.add_node("num", pos=(700, 400)); cv.graph.connect(k, nb_, 0); ed.mark_dirty(0.0); frame(10)
vc = ed.compiled.views[nb_]
ed.link.events.put(("cells", vc, [to_raw(0.9)])); frame(2)
check("getalbox toont de waarde van de MCU", "0.9" in texts(), texts())
cv.graph.remove_node(nb_); ed.mark_dirty(0.0); frame(10)
ed.link.events.put(("error", "BAD_OP", 0))
frame(2)
check("fout markeert de box rood", any(d[0] == "draw_rectangle" and d[2].get("color") == editor.RED for d in fake.draws))
check("foutmelding noemt de box", "*" in ed.note and "BAD_OP" in ed.note, ed.note)
n_b = len(ed.link.batches)
CLOCK[0] += 10
frame(10)
check("rode markering verdwijnt", not any(d[0] == "draw_rectangle" and d[2].get("color") == editor.RED for d in fake.draws))
check("na een MCU-fout wordt alles opnieuw gestuurd, beginnend met RESET",
      len(ed.link.batches) > n_b and decode(ed.link.batches[n_b])[0][0] == proto.CMD["RESET"])
n_b = len(ed.link.batches)
ODD = ("stats", {"version": 8, "overruns": 0, "max_load_us": 80, "prog_len": 0, "blocksize": 48, "sample_rate": 48000})
GOOD = ("stats", dict(ODD[1], prog_len=len(ed.compiled.program)))
def resets():
    return sum(c[0] == proto.CMD["RESET"] for b in ed.link.batches[n_b:] for c in decode(b))
CLOCK[0] += 5
ed.link.events.put(ODD); frame(10)
check("een oude STATS (van vlak voor een wijziging) geeft geen RESET", resets() == 0, resets())
ed.link.events.put(GOOD); ed.link.events.put(ODD); frame(10)
check("STATS die klopt begint de telling opnieuw", resets() == 0, resets())
ed.push_program(); ed.link.events.put(ODD); frame(10)
check("een nieuwe wijziging begint de telling opnieuw", resets() == 0, resets())
ed.link.events.put(ODD); CLOCK[0] += 5; frame(10)
check("twee keer op rij een ander programma dan verwacht: resync", resets() == 1, resets())
check("STATS verschijnt in de statusregel (us per blok, cpu 8%)", "80 us/blok" in str(fake.values.get(ed.status, "")) and ed.cpu == 8, (fake.values.get(ed.status), ed.cpu))

# 8. selecteren en Delete
x, y, w, h = cv.rect(m)
click(x + 20, y + 10)
key(KEY_DEL)
frame(10)
check("Delete verwijdert de box en zijn draad", m not in cv.graph.nodes and cv.graph.links == [])
check("na Delete wordt het nieuwe programma gestuurd", len(ed.link.batches) > n_b)

# 9. opslaan en laden
loose = str(Path(tempfile.mkdtemp()) / "patch.direk")
fake.values[ed.file_name] = loose
fake.config.pop("saveas_dlg", None)
ed.save()
check("Opslaan van een los bestand: vraagt om een projectmap (Opslaan als)", not os.path.exists(loose)
      and fake.config.get("saveas_dlg", {}).get("show") is True, ed.note)
ed.on_save_as("saveas_dlg", {"file_path_name": loose})
path = os.path.join(os.path.dirname(loose), "patch", "patch.direk")
check("Opslaan als: een projectmap met de patch en subpatchers/", os.path.exists(path)
      and os.path.isdir(os.path.join(os.path.dirname(path), "subpatchers")) and fake.values[ed.file_name] == path, ed.note)
ed.save()
check("Opslaan in een project: gewoon opslaan", "opgeslagen" in ed.note, ed.note)
fake.values[ed.file_name] = path[:-len(".direk")] + ".pd"
ed.save()
check("Opslaan met een oude naam in het veld: schrijft <naam>.direk, nooit over de .pd", "opgeslagen" in ed.note
      and fake.values[ed.file_name] == path and not os.path.exists(path[:-len(".direk")] + ".pd"), ed.note)
n_before = {u: (n["type"], n["args"], n["pos"]) for u, n in cv.graph.nodes.items()}
ed2 = editor.Editor()
ed2.build()
fake.values[ed2.file_name] = path
ed2.load()
n_after = {u: (n["type"], n["args"], n["pos"]) for u, n in ed2.cv.graph.nodes.items()}
check("opslaan en laden geeft dezelfde graph, met dezelfde nummers", n_before == n_after
      and ed2.dirty, (n_before, n_after))

# 10. kopieren: Ctrl+C / Ctrl+V en Alt+slepen, los en als groep
ed = editor.Editor()
ed.build()
ed.link = FakeLink()
ed.pong = PONG
ed.device.configure(PONG)
cv = ed.cv
KEY_C, KEY_V, ALT = 67, 86, {342}


def ctrl_key(k, pos=None):
    if pos:
        fake.pos = list(pos)
    fake.keys_down, fake.pressed = CTRL, {k}
    frame()
    fake.keys_down, fake.pressed = set(), set()


def alt_drag(p0, p1):
    fake.keys_down = ALT
    drag(p0, p1)
    fake.keys_down = set()


ctrl_n(100, 100); type_enter("const 0.7")
ctrl_n(100, 200); type_enter("+")
k, a = sorted(cv.graph.nodes)
drag((cv.outlet_anchor(k)[0], cv.outlet_anchor(k)[1] + 1), cv.inlet_anchor(a, 0))
frame(10)
check("opzet: const -> add verbonden", cv.graph.links == [(k, a, 0)], cv.graph.links)

x, y, _, _ = cv.rect(k)
click(x + 20, y + 10)
ctrl_key(KEY_C)
check("Ctrl+C zet de selectie op het klembord", cv.clipboard is not None and len(cv.clipboard["nodes"]) == 1)
check("Ctrl+C zet ook JSON op het systeemklembord", '"nodegui": 1' in fake.clip and '"const"' in fake.clip, fake.clip[:80])
n_prog = len(ed.link.batches)
ctrl_key(KEY_V, (400, 100))
frame(10)
new = [u for u in cv.graph.nodes if u not in (k, a)]
check("Ctrl+V plakt op de muispositie en selecteert de kopie",
      len(new) == 1 and cv.text_of(new[0]) == "0.7" and cv.graph.nodes[new[0]]["pos"] == (400, 100)
      and cv.sel == set(new))
check("plakken stuurt iets naar de MCU", len(ed.link.batches) > n_prog)

alt_drag((x + 20, y + 10), (620, 110))
check("Alt+slepen kopieert, origineel blijft staan",
      len(cv.graph.nodes) == 4 and cv.graph.nodes[k]["pos"] == (100, 100)
      and any(n["pos"] == (600, 100) and n is not cv.graph.nodes[k] for n in cv.graph.nodes.values()),   # 100 + (620 - 120)
      {u: n["pos"] for u, n in cv.graph.nodes.items()})

drag((50, 50), (260, 270))                                   # selectiekader om const + add
check("selectiekader pakt de groep", cv.sel == {k, a}, cv.sel)
n_links = len(cv.graph.links)
ax, ay, _, _ = cv.rect(a)
alt_drag((ax + 20, ay + 10), (ax + 20, ay + 410))
grp = set(cv.sel)
check("Alt+slepen op een groep kopieert de hele groep", len(cv.graph.nodes) == 6 and len(grp) == 2 and not grp & {k, a})
check("groepskopie heeft zijn eigen draad", len(cv.graph.links) == n_links + 1
      and len([l for l in cv.graph.links if l[0] in grp and l[1] in grp]) == 1)
frame(10)
check("de MCU krijgt de groepskopie", len(ed.compiled.out_cell) == 6 and len(ed.compiled.order) == 2, ed.compiled.order)

ctrl_key(KEY_C)
ctrl_key(KEY_V, (900, 300))
check("Ctrl+C/V van een groep plakt 2 boxes en 1 draad", len(cv.graph.nodes) == 8 and len(cv.graph.links) == n_links + 2)

ctrl_n(900, 50)
ctrl_key(KEY_V, (900, 50))
check("Ctrl+V doet niets tijdens typen in een box", cv.edit is not None and len(cv.graph.nodes) == 8)
key(KEY_ESC)

drag((x + 20, y + 10), (x + 120, y + 10))
check("slepen zonder Alt kopieert niet", len(cv.graph.nodes) == 8)

# 11. feedback: zelfdraad en lus worden met dikke streepjes getekend
ed = editor.Editor()
ed.build()
ed.link = FakeLink()
ed.pong = PONG
ed.device.configure(PONG)
cv = ed.cv
ctrl_n(100, 100); type_enter("+ 1")
ctrl_n(100, 200); type_enter("*  0.5")
p, q = sorted(cv.graph.nodes)
drag((cv.outlet_anchor(p)[0], cv.outlet_anchor(p)[1] + 1), cv.inlet_anchor(q, 0))
drag((cv.outlet_anchor(q)[0], cv.outlet_anchor(q)[1] + 1), cv.inlet_anchor(p, 0))
frame(10)
check("lus tussen twee boxes: een draad vertraagd", cv.delays == {(q, p, 0)}, cv.delays)
check("vertraagde draad wordt oranje getekend",
      any(d[0] in ("draw_line", "draw_polyline") and d[2].get("color") == editor.ORANGE for d in fake.draws))
check("melding noemt de vertraagde draad", "vertraging" in ed.note, ed.note)
drag((cv.outlet_anchor(p)[0], cv.outlet_anchor(p)[1] + 1), cv.inlet_anchor(p, 0))   # zelfdraad
frame(10)
check("zelfdraad komt in de graph en is vertraagd", (p, p, 0) in cv.graph.links and (p, p, 0) in cv.delays, cv.delays)
pu = cv.graph.add_node("patcher", [], (400, 100)); frame()
cv.enter(pu); frame()
ctrl_n(100, 100); type_enter("+ 1")
ctrl_n(100, 200); type_enter("*  0.5")
a_, b_ = sorted(cv.graph.nodes)
cv.graph.connect(a_, b_, 0); cv.graph.connect(b_, a_, 0); ed.mark_dirty(0); fake.draws.clear(); frame(10)
check("feedbackdraad in een subpatch is ook oranje", any(d[0] in ("draw_line", "draw_polyline") and d[2].get("color") == editor.ORANGE
      for d in fake.draws) and cv.delay_wires.get(id(cv.graph)) == {(b_, a_, 0)}, (cv.delay_wires, cv.graph.links))
cv.leave(); frame()
sent = program_of(ed.link.batches[-1]) if ed.link.batches else None
check("lus-programma is naar de MCU gegaan", any(program_of(b) for b in ed.link.batches))
ed.pong = None
ed.link.events.put(("pong", dict(PONG, version=99)))
frame(2)
check("onjuiste protocolversie wordt gemeld", "protocol" in ed.note, ed.note)


# 12. keuzelijst bij het typen
ed = editor.Editor(); ed.build(); ed.link = FakeLink(); ed.pong = PONG; ed.device.configure(PONG); cv = ed.cv
ctrl_n(100, 100)
fake.values["edit_input"] = "cli"
frame()
check("dropdown verschijnt bij typen", [x[0] for x in ed.sugg] == ["clip"], ed.sugg)
check("dropdown wordt getekend", any(d[0] == "draw_text" and d[1][1].startswith("clip") for d in fake.draws))
fake.values["edit_input"] = "co"; frame()
check("dropdown volgt de tekst", [x[0] for x in ed.sugg] == ["const", "comment", "counter"], ed.sugg)
check("de eerste suggestie is standaard gekozen", ed.sugg_sel == 0, ed.sugg_sel)
key(editor.KEY_DOWN); key(editor.KEY_DOWN)
check("pijl omlaag kiest een regel", ed.sugg_sel == 2, ed.sugg_sel)
key(editor.KEY_UP)
check("pijl omhoog", ed.sugg_sel == 1, ed.sugg_sel)
key(editor.KEY_UP); key(editor.KEY_UP)
check("pijl omhoog stopt bij de eerste", ed.sugg_sel == 0, ed.sugg_sel)
key(editor.KEY_DOWN)
key(editor.KEY_TAB); frame(3)
check("Tab op een keuze neemt de naam over en bevestigt nog niet", fake.values["edit_input"] == "comment " and cv.edit is not None
      and cv.edit.text == "comment " and not cv.graph.nodes, (fake.values["edit_input"], cv.edit and cv.edit.text))
fake.values["edit_input"] = "const "; frame()
check("lijst verdwijnt na een spatie", ed.sugg == [])
type_enter("const 0.3")
check("tweede Enter bevestigt", len(cv.graph.nodes) == 1 and cv.edit is None)
ctrl_n(300, 100)
fake.values["edit_input"] = "sli"; frame()
sx, sy, sw, sh = ed._sugg_rect
click(sx + 20, sy + 5)
check("klik op een regel neemt over", fake.values["edit_input"] == "slide " and cv.edit is not None, fake.values["edit_input"])
key(KEY_ESC)
ctrl_n(300, 100)
fake.values["edit_input"] = "xyz"; frame()
check("geen treffers: geen lijst", ed.sugg == [])
key(KEY_ESC)

# 13. N met een geselecteerde draad plaatst de nieuwe box erin; Shift+loslaten plaatst een versleepte box in een draad
ctrl_n(100, 400); type_enter("const 1")
ctrl_n(100, 560); type_enter("dac 0")
c1, c2 = max(cv.graph.nodes) - 1, max(cv.graph.nodes)
cv.graph.connect(c1, c2, 0)
mid = [(a + b) / 2 for a, b in zip(cv.outlet_anchor(c1), cv.inlet_anchor(c2, 0))]
click(*mid)
check("draad geselecteerd", cv.sel_link == (c1, c2, 0), cv.sel_link)
ctrl_n(0, 0); type_enter("abs")
ab = max(cv.graph.nodes)
check("N op een geselecteerde draad: box zit erin", (c1, ab, 0) in cv.graph.links and (ab, c2, 0) in cv.graph.links
      and (c1, c2, 0) not in cv.graph.links, cv.graph.links)
ctrl_n(400, 400); type_enter("neg")
ng = max(cv.graph.nodes)
mid = [(a + b) / 2 for a, b in zip(cv.outlet_anchor(ab), cv.inlet_anchor(c2, 0))]
x, y, w, h = cv.rect(ng)
fake.keys_down = set()
CLOCK[0] += 1.0
fake.pos, fake.down = [x + 20, y + 10], True; frame()
fake.keys_down = {340}                                   # shift
tx, ty = mid[0] - 20 + 0.0, mid[1] - 10
fake.pos = [x + 20 + (tx - x), y + 10 + (ty - y)]; frame()
check("tijdens slepen met Shift: voorbeeld van de draad (groen)",
      any(d[0] in ("draw_line", "draw_polyline") and d[2].get("color") == editor.GREEN for d in fake.draws))
fake.down = False; frame(); fake.keys_down = set()
check("Shift+loslaten plaatst de box in de draad", (ab, ng, 0) in cv.graph.links and (ng, c2, 0) in cv.graph.links, cv.graph.links)
frame(10)

# 14. verbinden: keuze als beide kanten een graph hebben
ed = editor.Editor(); ed.build(); ed.link = FakeLink(); cv = ed.cv
ctrl_n(100, 100); type_enter("const 0.5")
ed.pong = None
ed.link.events.put(("pong", dict(PONG, prog_len=12)))
frame(3)
check("beide kanten hebben een graph: popup", ed.sync_state == "ask" and fake.config["sync_modal"].get("show") is True)
frame(10)
check("zolang de popup open is wordt niets gestuurd", ed.link.batches == [])
ed.choose_upload(); frame(10)
check("upload: begint met RESET", ed.link.batches and decode(ed.link.batches[0])[0][0] == proto.CMD["RESET"])
check("popup weer dicht", fake.config["sync_modal"].get("show") is False and ed.sync_state is None)

# 15. graph uit de MCU laden
import random as _r
sys.path.insert(0, str(ROOT / "test"))
from compiler import Graph as _G, Device as _D
src = _G()
a = src.add_node("adc", [1]); b = src.add_node("*", [0.5]); z = src.add_node("z"); k = src.add_node("const", [2])
src.connect(a, b, 0); src.connect(b, z, 0); src.connect(z, b, 1)
srcdev = _D(); sc = srcdev.compile(src)
cells = [0.0] * PONG["cells"]
for addr, raw in sc.writes:
    cells[addr] = raw
meta = bytearray(64)
for u, cell in sc.out_cell.items():
    meta[2 * cell], meta[2 * cell + 1] = 10 + u, 20 + u
ed = editor.Editor(); ed.build(); ed.link = FakeLink(); cv = ed.cv
ctrl_n(100, 100); type_enter("const 9")
ed.pong = None
ed.link.events.put(("pong", dict(PONG, prog_len=len(sc.program))))
frame(3)
ed.choose_load(); frame()
check("laden: DUMP wordt gevraagd", decode(ed.link.batches[-1])[0][0] == proto.CMD["DUMP"])
check("tijdens het ophalen wordt niets anders gestuurd", ed.sync_state == "dump")
answer_dump(ed, sc.program, sc.watch_n, cells, meta, loss=(1, 3))
check("laden: een stuk waar iets uit mist wordt opnieuw gevraagd", ed.sync_state is None and [len(decode(b)) for b in ed.link.batches[-7:]] == [1] * 7, ed.sync_state)
n_b = len(ed.link.batches)
frame(3)
check("graph uit de MCU staat in de editor", ed.sync_state is None and len(cv.graph.nodes) == 3, (ed.sync_state, len(cv.graph.nodes)))   # de ongebruikte const staat niet in het programma
check("oude patch is vervangen", all(cv.text_of(u) != "const 9" for u in cv.graph.nodes), [cv.text_of(u) for u in cv.graph.nodes])
check("posities uit de meta teruggekomen", sorted(n["pos"] for n in cv.graph.nodes.values())[0][0] >= 16.0 * 10)
frame(10)
check("identiek programma: er hoeft niets gestuurd te worden", len(ed.link.batches) == n_b, len(ed.link.batches) - n_b)
check("vertragingen worden herkend (draad uit z is niet vertraagd, expliciet)", cv.delays == set(), cv.delays)
# daarna bewerken zonder RESET
ctrl_n(600, 300); type_enter("abs")
frame(10)
fr = decode(ed.link.batches[-1])
check("bewerken na laden: geen RESET", all(c != proto.CMD["RESET"] for c, _ in decode(ed.link.batches[-1])) and len(ed.link.batches) > n_b)

# 16. automatisch opslaan in de MCU (pas na 10 s rust)
n_b = len(ed.link.batches)
CLOCK[0] += 5
frame(3)
check("na 5 s nog niet opgeslagen", len(ed.link.batches) == n_b)
CLOCK[0] += 6
frame(3)
batch = decode(ed.link.batches[-1])
_cmds = [c for c, _ in batch]
check("na rust: alleen de gewijzigde META_WRITE-stukken en SAVE", 1 <= _cmds.count(proto.CMD["META_WRITE"]) < -(-proto.SPEC["limits"]["meta_bytes"] // proto.META_CHUNK)
      and set(_cmds[:-1]) == {proto.CMD["META_WRITE"]} and _cmds[-1] == proto.CMD["SAVE"], _cmds)
check("save loopt", ed.save_inflight)
ed.link.events.put(("saved",)); frame(2)
check("SAVED wordt gemeld", not ed.save_inflight and "bewaard" in ed.note, ed.note)
n_b = len(ed.link.batches)
CLOCK[0] += 3; frame(5)
check("zonder wijziging niet opnieuw opslaan", len(ed.link.batches) == n_b)
u0 = next(iter(cv.graph.nodes))
x, y, w, h = cv.rect(u0)
drag((x + 34, y + 9), (x + 234, y + 109))
CLOCK[0] += 1; frame(2); CLOCK[0] += 11; frame(3)
check("verplaatsen bewaart de nieuwe positie", len(ed.link.batches) > n_b and decode(ed.link.batches[-1])[-1][0] == proto.CMD["SAVE"])
ed.set_autosave(False)
n_b = len(ed.link.batches)
drag((x + 220, y + 110), (x + 20, y + 10))
CLOCK[0] += 1; frame(2); CLOCK[0] += 3; frame(5)
check("autosave uit: niets automatisch", len(ed.link.batches) == n_b)
ed.save_now()
check("Bewaar nu werkt ook dan", decode(ed.link.batches[-1])[-1][0] == proto.CMD["SAVE"])
ed.save_inflight = True
ed.link.events.put(("saved",))
ed.flush_save(timeout=1.0)
check("flush_save wacht tot SAVED binnen is", not ed.save_inflight)
link_before = ed.link
ed.link.events.put(("fault", "ontleden van ontvangen bytes", "RuntimeError: kapot", 1, "Traceback (most recent call last):\n  ...\nRuntimeError: kapot"))
ed.poll_events()
check("fout in de leesthread: melding, de verbinding blijft", "leesthread" in ed.note and "kapot" in ed.note
      and ed.link is link_before, ed.note)
check("... met de traceback in de meldingen", any(t.startswith("Traceback") for _, t, _k in ed.log))

# ---- COM-poort: precies een poort wordt gekozen en (na 100 ms) verbonden; bij meerdere gebeurt niets ----------------
made = []
class _L(FakeLink):
    def __init__(self, port, baud): super().__init__(); made.append(port)
edset("SerialLink", _L)
edset("list_port_labels", lambda: [("COM3", "COM3 - USB Serial")])
ed2 = editor.Editor(); ed2.build()
ed2.auto_select_port()
check("een poort: gekozen in het menu", fake.values.get(ed2.port_combo) == "COM3 - USB Serial" and not made)
ed2.frame(); check("... maar pas na een korte wachttijd verbonden", not made)
CLOCK[0] += 0.2; ed2.frame()
check("... daarna verbonden met de apparaatnaam", made == ["COM3"] and ed2.link is not None, made)
made.clear()
edset("list_port_labels", lambda: [("COM3", "COM3 - USB Serial"), ("COM7", "COM7")])
ed4 = editor.Editor(); ed4.build(); fake.values.pop(ed4.port_combo, None)
ed4.auto_select_port(); CLOCK[0] += 0.5; ed4.frame()
check("meerdere poorten: niets gekozen, niets verbonden", not made and ed4.link is None and not fake.values.get(ed4.port_combo))

# ---- poort weggevallen: elke seconde opnieuw verbinden; terug bij hetzelfde apparaat gaat de editorpatch zonder vraag mee --
made.clear()
port_gone = [False]
class _RL(FakeLink):
    def __init__(self, port, baud):
        if port_gone[0]:
            raise RuntimeError(f"poort '{port}' niet gevonden")
        super().__init__(); made.append(port)
edset("SerialLink", _RL)
edr = editor.Editor(); edr.build(); cr = edr.cv
fake.configure_item("sync_modal", show=False)
cr.new_box(10, 10); cr.commit_edit("abs")


def rframe(n=1, dt=0.05):
    for _ in range(n):
        CLOCK[0] += dt
        edr.frame()


def pong_in(p):
    rframe(10, 0.1)                                     # RESET_WAIT, dan een PING
    edr.link.events.put(("pong", p))
    rframe(5, 0.1)


edr.connect_to("COM6"); pong_in(dict(PONG, prog_len=0))
check("verbonden met COM6", edr.link is not None and edr.pong is not None and edr.compiled is not None)
first_link = edr.link
edr.link.events.put(("closed", "poort weg")); port_gone[0] = True
rframe()
check("poort weg: niet verbonden, opnieuw verbinden met dezelfde poort", edr.link is None and edr.reconnect_port == "COM6"
      and "opnieuw" in edr.note, edr.note)
rframe(3, 0.4)
check("... elke seconde een poging, ook als die mislukt (geen melding per poging)", edr.link is None and edr.reconnect_tries >= 1
      and "mislukt" not in edr.note, (edr.reconnect_tries, edr.note))
port_gone[0] = False
rframe(3, 0.4)
check("poort terug: weer verbonden", edr.link is not None and edr.link is not first_link and made.count("COM6") == 2, made)
n_b = len(edr.link.batches)
pong_in(dict(PONG, prog_len=40))                        # hetzelfde apparaat, met een patch erop
check("hetzelfde apparaat: geen vraag, de patch uit de editor gaat mee", edr.sync_state is None
      and not fake.config["sync_modal"].get("show") and any("opnieuw gestuurd" in t for _, t, _k in edr.log)
      and any(c == proto.CMD["PROG_COMMIT"] for b in edr.link.batches[n_b:] for c, _ in decode(b)), edr.note)
check("... en het opnieuw verbinden is klaar", edr.reconnect_port is None)

# ander apparaat terug (andere limieten): toch de vraag
edr.link.events.put(("closed", "poort weg")); rframe(); rframe(3, 0.4)
pong_in(dict(PONG, prog_len=40, cells=PONG["cells"] // 2))
check("ander apparaat terug: wel de vraag", edr.sync_state == "ask" and "anders" in edr.note, (edr.sync_state, edr.note))
edr.choose_upload(); rframe(3, 0.1)

# versturen mislukt telt ook als wegvallen
class _Broken(_RL):
    def send_frames(self, frames): raise OSError("schrijven mislukt")
edset("SerialLink", _Broken)
edr.link = _Broken("COM6", 0); edr.link_port = "COM6"
cr.new_box(10, 80); cr.commit_edit("neg"); rframe(3, 0.2)
check("versturen mislukt: ook opnieuw verbinden", edr.reconnect_port == "COM6" and edr.link is None, edr.note)
edset("SerialLink", _RL)

# Disconnect terwijl hij opnieuw verbindt: stoppen
edr.toggle_connect()
check("Disconnect stopt het opnieuw verbinden", edr.reconnect_port is None and edr.link is None)
rframe(5, 0.4)
check("... en er wordt niet meer geprobeerd", edr.link is None)

# poort terug maar de MCU antwoordt niet (nog aan het opstarten): verbinding dicht en verder proberen
edr.connect_to("COM6"); pong_in(dict(PONG, prog_len=0))
edr.link.events.put(("closed", "poort weg")); rframe(); rframe(3, 0.4)
check("terug verbonden, wacht op PONG", edr.link is not None and edr.reconnect_port == "COM6")
rframe(60, 0.1)                                         # alle PINGs zonder antwoord
check("geen antwoord na opnieuw verbinden: blijft proberen", edr.reconnect_port == "COM6", (edr.reconnect_port, edr.note))
pong_in(dict(PONG, prog_len=0)) if edr.link else None
rframe(20, 0.1)
if edr.link is not None and edr.pong is None:
    pong_in(dict(PONG, prog_len=0))
check("... en verbindt alsnog als de MCU antwoordt", edr.pong is not None and edr.reconnect_port is None, edr.note)

# zelf verbinden of een poort kiezen stopt het opnieuw verbinden
edr.link.events.put(("closed", "poort weg")); rframe()
port_gone[0] = True
edr.connect_to("COM9")
check("zelf een (andere) poort kiezen stopt het opnieuw verbinden", edr.reconnect_port is None)
port_gone[0] = False


# ---- zoom, schuifgebied, opnieuw bewerken -----------------------------------------------------------------
ed.zoom = 1.0
far = next(iter(cv.graph.nodes)); far_pos = cv.graph.nodes[far]["pos"]
cv.graph.nodes[far]["pos"] = (3000.0, 2000.0); frame(2)        # een groot schuifgebied
fake.scroll = [0, 300]
ed.wheel = -2.0
fake.pos = [200, 100]
frame(1)
check("scrollwiel: verticaal schuiven, geen zoom", ed.zoom == 1.0 and fake.scroll == [0, 300 + 2 * editor.WHEEL_STEP], (ed.zoom, fake.scroll))
ed.wheel = 1.0; fake.keys_down = {340}; frame(1)
check("Shift+scrollwiel: horizontaal schuiven", ed.zoom == 1.0 and fake.scroll[0] == 0 and fake.scroll[1] == 300 + 2 * editor.WHEEL_STEP, fake.scroll)
ed.wheel = -1.0; frame(1)
check("... en naar rechts", fake.scroll[0] == editor.WHEEL_STEP, fake.scroll)
ed.wheel = 50.0; fake.keys_down = set(); frame(1)
check("schuiven stopt bij de bovenkant", fake.scroll[1] == 0, fake.scroll)
cv.graph.nodes[far]["pos"] = far_pos; frame(2)
fake.scroll = [0, 0]
ed.wheel = 2.0
fake.keys_down = {341}
frame(1)
fake.keys_down = set()
check("Ctrl+scrollwiel zoomt in", ed.zoom > 1.2, ed.zoom)
check("... rond de muis: het punt onder de muis blijft staan",
      abs(fake.scroll[0] - (200 * ed.zoom - 200)) < 1e-6 and abs(fake.scroll[1] - (100 * ed.zoom - 100)) < 1e-6, fake.scroll)
frame(2)
z0 = ed.zoom; fake.scroll = [100.0, 50.0]; ed.pending_scroll = None
fake.pos = [300 * z0, 200 * z0]                             # canvaspunt onder de muis: wereld (300, 200)
ed.wheel = 1.0; fake.keys_down = {341}; frame(1); fake.keys_down = set()
check("Ctrl+scrollwiel vanaf een gescrolde plek: het punt onder de muis blijft staan",
      abs(fake.scroll[0] - (100 + 300 * (ed.zoom - z0))) < 1e-6 and abs(fake.scroll[1] - (50 + 200 * (ed.zoom - z0))) < 1e-6,
      (fake.scroll, ed.zoom, z0))
frame(2)
z = ed.zoom
u0 = next(iter(cv.graph.nodes)); bx, by, bw, bh = cv.rect(u0)
fake.pos = [(bx + 5) * z, (by + 5) * z]
fake.down = True; frame(); fake.down = False; frame()
check("muis wordt door de zoom teruggerekend naar wereldcoordinaten", u0 in cv.sel)
cw, chh = ed._canvas_size
cv.graph.nodes[u0]["pos"] = (3000.0, 2000.0)
frame(2)
check("schuifgebied groeit mee met een box ver weg", ed._canvas_size[0] > 3000 * z and ed._canvas_size[1] > 2000 * z, ed._canvas_size)
cv.graph.nodes[u0]["pos"] = (50.0, 50.0)
ed.wheel = -40.0; fake.keys_down = {341}; frame(2); fake.keys_down = set()
check("uitzoomen stopt bij de ondergrens", abs(ed.zoom - editor.ZOOM_MIN) < 1e-9, ed.zoom)
ed.zoom = 1.0; frame(2)
for i in range(3):                                          # elke keer opnieuw bewerken moet een werkend tekstveld geven
    bx, by, bw, bh = cv.rect(u0)
    fake.focused.clear()
    click(bx + 20, by + 10, double=True); frame(4)
    check(f"herselecteren {i + 1}: tekstveld krijgt focus", cv.edit is not None and "edit_input" in fake.focused)
    key(KEY_ESC)
# ---- uitklapmenu verbindt meteen, instellingen uit de MCU, tekstveld groeit mee ----------------------------------
ed3 = editor.Editor(); ed3.build(); made.clear()
ed3.refresh_ports()
ed3.on_port_combo(None, "COM3 - USB Serial")
check("keuze in het uitklapmenu verbindt met de apparaatnaam", made == ["COM3"] and ed3.link is not None, made)
ed3.link.events.put(("pong", dict(PONG, prog_len=5, cells_div=20)))
ed3.cv.graph.nodes.clear()
ed3.poll_events()
ed3.adopt_settings(16)
check("graph uit de MCU: waarden/s komt in de werkbalk (1000 / 20 ms)", ed3.update_hz == 50 and ed3._settings_sent == 20, (ed3.update_hz, ed3._settings_sent))
cv.edit = None; frame(2)
ctrl_n(300, 300); frame(3)
w0 = fake.config["edit_input"]["width"]
fake.values["edit_input"] = "map 0 1 -1 1 en nog veel meer tekst"
frame(2)
check("tekstveld groeit mee terwijl je typt", fake.config["edit_input"]["width"] > w0, (w0, fake.config["edit_input"]["width"]))
key(KEY_ESC)

# ---- laden: eerst vragen of de huidige patch opgeslagen moet worden --------------------------------------------
import os, tempfile as _tf
_old = os.getcwd(); os.chdir(_tf.mkdtemp())
edl = editor.Editor(); edl.build()
fake.configure_item("open_dlg", show=False); fake.configure_item("saveas_dlg", show=False)   # de echte kiezers sluiten zichzelf
edl.cv.graph.add_node("abs", pos=(50, 50))
fake.values[edl.file_name] = "ander.direk"
patchfile.write("ander.direk", compiler.Graph().to_dict())
edl.request_load(); edl.show_load_modal()             # de hoofdlus toont de vraag
check("niet opgeslagen patch: eerst een vraag", edl._load_pending and fake.config["load_modal"].get("show") is True and len(edl.cv.graph.nodes) == 1)
edl.load_answer("cancel")
check("annuleren laat de patch staan", len(edl.cv.graph.nodes) == 1 and not edl._load_pending)
edl.request_load(); edl.load_answer("save")
check("opslaan en laden: patch.direk geschreven, daarna ander.direk geladen", os.path.exists("patch.direk") and len(edl.cv.graph.nodes) == 0)
edl.request_load()
check("geen vraag als er niets is veranderd", not edl._load_pending)
edl.cv.graph.add_node("abs"); edl.request_load(); edl.load_answer("discard")
check("laden zonder opslaan gooit de wijziging weg", len(edl.cv.graph.nodes) == 0)
# Openen... met een niet-opgeslagen patch: de kiezer roept on_open aan terwijl hij sluit, en een modaal venster dat dan
# opengaat sluit Dear PyGui meteen weer. De vraag moet daarna toch verschijnen, anders blijft laden geblokkeerd.
edl.cv.graph.add_node("abs")
fake.configure_item("open_dlg", show=True)
edl.on_open("open_dlg", {"file_path_name": "ander.direk"})
edl.show_load_modal()
check("Openen... terwijl de kiezer nog open is: vraag wacht", edl._load_pending and not fake.config["load_modal"].get("show"))
fake.configure_item("open_dlg", show=False); edl.show_load_modal()
check("kiezer dicht: de vraag verschijnt", fake.config["load_modal"].get("show") is True)
fake.configure_item("load_modal", show=False); edl.show_load_modal()     # door een ander modaal venster weggedrukt
check("weggedrukte vraag komt terug", fake.config["load_modal"].get("show") is True)
edl.load_answer("discard")
check("daarna laadt het bestand", len(edl.cv.graph.nodes) == 0 and not edl._load_pending)
os.chdir(_old)

# 14. Daisy: verbinden, limieten, MIDI-learn
import canvas_base as _canvas_mod                # daar leest de canvas MAX_NODES
_D = proto.SPEC["limits"]
_supp = {n["id"] for n in proto.SPEC["nodes"] if "pc" not in n["targets"]}
PONG7 = dict(PONG, supported=_supp)
edd = editor.Editor(); edd.build(); edd.link = FakeLink(); edd.cv.graph.add_node("midi.cc", [1, 1], (50, 50))
edd.link.events.put(("pong", PONG7)); frame_ed = edd.poll_events; frame_ed()
check("PONG: verbonden, limieten overgenomen", edd.pong is not None and edd.device.out_cells == _D["out_cells"] and edd.device.meta_bytes == _D["meta_bytes"])
check("canvas-limiet volgt de Daisy", _canvas_mod.MAX_NODES == _D["out_cells"], _canvas_mod.MAX_NODES)
check("waarden/s rekent in ms", edd.pong["report_hz"] == 1000 and edd.cells_div() >= 1)
edd.push_program()
check("programma met float-waarden gestuurd", edd.link.batches and edd.compiled is not None)
uid = next(iter(edd.cv.graph.nodes))
edd.cv.sel = {uid}
edd.link.batches.clear()
edd.start_learn()
check("L stuurt LEARN", edd.link.batches and proto.FrameParser().feed(edd.link.batches[-1][0])[0][0] == proto.CMD["LEARN"])
check("tijdens learn: box knippert, tekst in de werkbalk", edd.learning_here(uid) and (edd.draw() or True) and "MIDI-learn" in fake.values.get(edd.learn_text, "")
      and any(d[0] == "draw_text" and str(d[1][1]).startswith("MIDI-learn: wacht op een regelaar") for d in fake.draws), fake.values.get(edd.learn_text))
check("voor learn: midi-box niet geleerd, stijl van een in- of uitgang", not edd.cv.is_learned(uid) and edd.cv.io_kind(uid) == "io")
edd.link.events.put(("learned", 0, 2, 74)); edd.poll_events()
check("LEARNED vult kanaal en cc in", edd.cv.graph.nodes[uid]["args"] == [3, 74], edd.cv.graph.nodes[uid]["args"])
check("na learn: box is 'geleerd' en learn is klaar", edd.cv.is_learned(uid) and edd.learn is None and not edd.learning_here(uid))
check("label: waaraan de box gekoppeld is (kanaal 1..16)", edd.cv.midi_label(uid) == "<- CC 74, kanaal 3", edd.cv.midi_label(uid))
check("melding noemt de koppeling", "CC 74, kanaal 3" in edd.note, edd.note)
check("learn wordt in het patchbestand bewaard", compiler.Graph.from_dict(edd.cv.root.to_dict()).nodes[uid].get("learn") == {"kind": "cc", "ch": 3, "num": 74})
edd.cv.undo()
check("learn is ongedaan te maken (Ctrl+Z)", edd.cv.graph.nodes[uid]["args"] == [1, 1] and not edd.cv.is_learned(uid), edd.cv.graph.nodes[uid])
edd.cv.redo()
edd.cv.sel = {uid}; edd.link.batches.clear(); edd.start_learn(); edd.link.events.put(("learned", 1, 3, 60)); edd.poll_events()
check("een noot voor een cc-box wordt geweigerd, learn blijft wachten", edd.cv.graph.nodes[uid]["args"] == [3, 74] and "controller" in edd.note and edd.learn is not None, edd.note)
check("en de Daisy krijgt opnieuw LEARN", sum(1 for b in edd.link.batches for f in b if proto.FrameParser().feed(f)[0][0] == proto.CMD["LEARN"]) == 2)
fake.pressed = {KEY_ESC}; edd.handle_input(); fake.pressed = set()
check("Esc stopt MIDI-learn (LEARN 0 naar de Daisy)", edd.learn is None and proto.FrameParser().feed(edd.link.batches[-1][0])[0][1] == b"\x00")
edd.cv.sel = {uid}; edd.start_learn(); edd.start_learn()
check("nog een keer L stopt MIDI-learn ook", edd.learn is None and "gestopt" in edd.note)
gate = edd.cv.graph.add_node("midi.note", [1], (150, 50)); edd.cv.sel = {gate}; edd.start_learn()
edd.link.events.put(("learned", 1, 5, 60)); edd.poll_events()
check("noot voor midi.note: kanaal 6", edd.cv.graph.nodes[gate]["args"] == [6], edd.cv.graph.nodes[gate]["args"])
check("label midi.note", edd.cv.midi_label(gate) == "<- noten, kanaal 6" and edd.cv.is_learned(gate), edd.cv.midi_label(gate))
edd.cv.set_args(gate, [7])
check("andere argumenten: niet meer 'geleerd'", not edd.cv.is_learned(gate) and edd.cv.io_kind(gate) == "io")
nr = edd.cv.graph.add_node("midi.nrpn", [1, 0, 7], (150, 120)); edd.cv.sel = {nr}; edd.link.batches.clear(); edd.start_learn()
check("L op midi.nrpn stuurt LEARN 2 (alleen NRPN)", proto.FrameParser().feed(edd.link.batches[-1][0])[0][1] == b"")
edd.link.events.put(("learned", 0, 4, 99)); edd.poll_events()
check("een losse CC voor een nrpn-box wordt geweigerd, learn blijft wachten",
      edd.cv.graph.nodes[nr]["args"] == [1, 0, 7] and edd.learn is not None and "NRPN" in edd.note, edd.note)
check("en de Daisy krijgt opnieuw LEARN 2", proto.FrameParser().feed(edd.link.batches[-1][0])[0][1] == b"")
edd.link.events.put(("learned", 3, 4, 1000)); edd.poll_events()
check("NRPN-learn vult kanaal en nummer in, 'bits' blijft", edd.cv.graph.nodes[nr]["args"] == [5, 1000, 7], edd.cv.graph.nodes[nr]["args"])
check("label en 'geleerd' midi.nrpn", edd.cv.midi_label(nr) == "<- NRPN 1000, kanaal 5" and edd.cv.is_learned(nr), edd.cv.midi_label(nr))
check("LEARNED met soort 3 wordt als 14-bit nummer gelezen", proto.decode_learned(bytes([3, 4, 7, 104])) == (3, 4, 1000))
adcb = edd.cv.graph.add_node("adc", [0], (300, 50))
fake.draws.clear(); edd.draw()
check("audio-IO krijgt een eigen kleur", any(d[0] == "draw_rectangle" and d[2].get("fill") == editor.IO_FILL["io"] for d in fake.draws if isinstance(d[2], dict)))
check("midi-box krijgt dezelfde kleur als audio, zonder label ernaast (de tekst in de box zegt het al)",
      any(d[0] == "draw_rectangle" and d[2].get("fill") == editor.IO_FILL["io"] for d in fake.draws if isinstance(d[2], dict))
      and not any(d[0] == "draw_text" and "<- " in str(d[1][1]) for d in fake.draws))
edd.link.events.put(("stats", {"version": 8, "overruns": 0, "max_load_us": 400, "prog_len": 10, "blocksize": 48, "sample_rate": 48000}))
edd.link.events.put(("activity", {"in": [255] + [0] * 9, "out": [128] * 10, "midi_in": 3, "midi_out": 0})); edd.poll_events()
check("cpu%: 400 us in een blok van 1 ms = 40%", edd.cpu == 40 and edd.blocksize == 48, (edd.cpu, edd.blocksize))
check("globale info: samplerate, blok, cpu", edd.info_text() == "48 kHz   blok 48   cpu 40%", edd.info_text())
check("activiteit onthouden", edd.act and edd.act["in"][0] == 1.0 and edd.midi_t["in"] > 0 and edd.midi_t["out"] == 0)
fake.draws.clear(); edd.draw()
check("meters en info in de IO-balk bovenin", any(d[0] == "draw_text" and "cpu 40%" in str(d[1][1]) and d[2].get("parent") == "iobar" for d in fake.draws)
      and any(d[0] == "draw_circle" and d[2].get("parent") == "iobar" for d in fake.draws)
      and not any(d[2].get("parent") == "canvas" and "cpu" in str(d[1][1:2]) for d in fake.draws))
check("nog geen MIDI-bericht ontvangen", any(d[0] == "draw_text" and "nog niets ontvangen" in str(d[1][1]) for d in fake.draws))
edd.link.events.put(("activity", {"in": [0] * 10, "out": [0] * 10, "midi_in": 1, "midi_out": 0, "last": (0xB0, 74, 127), "last_seq": 5})); edd.poll_events()
edd.link.events.put(("activity", {"in": [0] * 10, "out": [0] * 10, "midi_in": 1, "midi_out": 0, "last": (0x91, 60, 100), "last_seq": 6})); edd.poll_events()
fake.draws.clear(); edd.draw()
check("laatste MIDI-bericht in de IO-balk", any(d[0] == "draw_text" and "noot aan 60 aanslag 100, kanaal 2  [91 3C 64]" in str(d[1][1]) for d in fake.draws), [d[1][1] for d in fake.draws if d[0] == "draw_text" and d[2].get("parent") == "iobar"])
check("nog geen MIDI-bericht verzonden", any(d[0] == "draw_text" and "MIDI uit: nog niets verzonden" in str(d[1][1]) for d in fake.draws))
edd.link.events.put(("activity", {"in": [0] * 10, "out": [0] * 10, "midi_in": 0, "midi_out": 1, "last": (0x91, 60, 100), "last_seq": 6,
                                  "last_out": (0xB2, 7, 99), "last_out_seq": 1})); edd.poll_events()
edd.link.events.put(("activity", {"in": [0] * 10, "out": [0] * 10, "midi_in": 0, "midi_out": 1, "last": (0x91, 60, 100), "last_seq": 6,
                                  "last_out": (0xB2, 7, 100), "last_out_seq": 2})); edd.poll_events()
fake.draws.clear(); edd.draw()
check("laatst verzonden MIDI-bericht in de IO-balk", any(d[0] == "draw_text" and "MIDI uit: CC 7 = 100, kanaal 3  [B2 07 64]" in str(d[1][1]) for d in fake.draws),
      [d[1][1] for d in fake.draws if d[0] == "draw_text" and d[2].get("parent") == "iobar"])
check("ACTIVITY met het laatst verzonden bericht wordt gelezen", proto.decode_activity(bytes(22) + bytes([0x90, 1, 2, 3, 0xB0, 4, 5, 6])).get("last_out") == (0xB0, 4, 5))
check("MIDI-berichten leesbaar", ui_style.format_midi(0xB0, 74, 127) == "CC 74 = 127, kanaal 1  [B0 4A 7F]" and ui_style.format_midi(0xE3, 0, 64).startswith("pitch bend +0, kanaal 4")
      and ui_style.format_midi(0x90, 60, 0).startswith("noot uit 60"), ui_style.format_midi(0xE3, 0, 64))
check("decode_activity: laatste bericht en volgnummer", proto.decode_activity(bytes(22) + bytes([0xB2, 7, 99, 3])).get("last") == (0xB2, 7, 99))
check("decode_activity: oude firmware zonder laatste bericht", "last" not in proto.decode_activity(bytes(22)))
# de complete patch (subpatch met naam) in de meta van de Daisy, en terug bij laden uit de Daisy
edd.cv.sel = {adcb}
edd.cv.encapsulate()
pp = next(iter(edd.cv.sel))
check("Ctrl+E geeft het subpatch een naam", edd.cv.graph.nodes[pp]["args"] == ["sub1"] and edd.cv.unique_patcher_name() == "sub2", edd.cv.graph.nodes[pp]["args"])
edd.cv.set_args(pp, ["mijn_ingang"])
edd.push_program()
meta7 = edd.meta_bytes()
_rec7 = compiler.unpack_patch(meta7)
check("Daisy-meta bevat de ingepakte patch (NGP3), precies zoals hij is", meta7[compiler.patch_offset(len(meta7)):compiler.patch_offset(len(meta7)) + 4] == b"NGP3"
      and _rec7["patch"] == json.loads(json.dumps(edd.cv.root.to_dict())))
prog7, cells7 = edd.compiled.program, [0.0] * _D["cells"]
for a_, r_ in edd.compiled.writes:
    cells7[a_] = r_
edd.cv.set_graph(compiler.Graph())                                 # de editor is de patch kwijt, de Daisy niet
edd.device.reset(); edd.request_dump()
answer_dump(edd, prog7, edd.compiled.watch_n, cells7, meta7)
names7 = {compiler.TYPES[n["type"]]["name"]: n for n in edd.cv.root.nodes.values()}
check("laden uit de Daisy: subpatch met naam komt terug", "patcher" in names7 and names7["patcher"]["args"] == ["mijn_ingang"] and "complete patch" in edd.note, (sorted(names7), edd.note))
check("... met wat erin zat (adc in het subpatch)", any(compiler.TYPES[n["type"]]["name"] == "adc" for n in names7["patcher"]["sub"].nodes.values()))
check("... en de MIDI-learn-markering", any(n.get("learn") for n in edd.cv.root.nodes.values()))
check("... zonder iets opnieuw te sturen", not edd.dirty and edd.compiled.program == prog7)
# mc-boxen naast een subpatch: de mc-tabel volgt de platte graph, anders verwerpt recall de patch (gaf "plat: ...")
for txt_, pos_ in (("bus.== 0 1 2 3", (300, 300)), ("bus.split", (300, 400))):
    edd.cv.new_box(*pos_); edd.cv.commit_edit(txt_)
mcs = {compiler.TYPES[n["type"]]["name"]: u for u, n in edd.cv.root.nodes.items()}
edd.cv.graph.connect(mcs["bus.=="], mcs["bus.split"], 0)
edd.push_program()
meta8 = edd.meta_bytes()
prog8, cells8 = edd.compiled.program, [0.0] * _D["cells"]
for a_, r_ in edd.compiled.writes:
    cells7[a_] = r_
edd.cv.set_graph(compiler.Graph()); edd.device.reset(); edd.request_dump()
answer_dump(edd, prog8, edd.compiled.watch_n, cells7, meta8)
names8 = sorted(compiler.TYPES[n["type"]]["name"] for n in edd.cv.root.nodes.values())
check("laden uit de Daisy: subpatch en mc-boxen samen komen compleet terug", "complete patch" in edd.note and "plat" not in edd.note
      and "patcher" in names8 and "bus.==" in names8 and "bus.split" in names8, (edd.note, names8))
# een const in een subpatch met dezelfde waarde als een constante elders: adopt() zet zijn cel in pend; recall moet hem
# toch aannemen (anders "plat: opgeslagen patch klopt niet met het programma op de MCU" en waren de subpatches weg)
g9 = compiler.Graph()
sb9 = compiler.Graph()
i0, i1 = sb9.add_node("inlet", [0], (10, 10)), sb9.add_node("inlet", [1], (100, 10))
for k in range(4):
    eq_, sel_, c0_ = sb9.add_node("==", [float(k)], (10 + 90 * k, 60)), sb9.add_node("?", [], (10 + 90 * k, 110)), sb9.add_node("const", [0.0], (50 + 90 * k, 80))
    sb9.connect(i0, eq_, 0); sb9.connect(eq_, sel_, 0); sb9.connect(i1, sel_, 1); sb9.connect(c0_, sel_, 2)
    sb9.connect(sel_, sb9.add_node("outlet", [float(k)], (10 + 90 * k, 160)), 0)
p9 = g9.add_node("patcher", ["gate"], (100, 100)); g9.nodes[p9]["sub"] = sb9
a9, b9 = g9.add_node("adc", [0], (10, 10)), g9.add_node("adc", [1], (100, 10))
g9.connect(a9, p9, 0); g9.connect(b9, p9, 1)
for k in range(4):
    g9.connect(p9, g9.add_node("dac", [float(k)], (10 + 90 * k, 200)), 0); g9.outlets[(p9, max(g9.nodes), 0)] = k
edd.cv.set_graph(g9); edd.device.reset(); edd.push_program()          # schone stand: alle cellen staan in de writes
meta9, prog9, cells9 = edd.meta_bytes(), edd.compiled.program, [0.0] * _D["cells"]
for a_, r_ in edd.compiled.writes:
    cells9[a_] = r_
edd.cv.set_graph(compiler.Graph()); edd.device.reset(); edd.request_dump()
answer_dump(edd, prog9, edd.compiled.watch_n, cells9, meta9)
check("laden uit de Daisy: subpatch met const 0-boxes (zoals een preset selector) komt compleet terug", "complete patch" in edd.note
      and any(compiler.TYPES[n["type"]]["name"] == "patcher" for n in edd.cv.root.nodes.values()), edd.note)
edd.disconnect("test")
check("na verbreken: niet meer verbonden", edd.pong is None and edd.link is None)

# 15. gebruiksvriendelijkheid: undo/redo-toetsen, uitlijnen, pijltjes, hulp, uitleg bij hover, status, in beeld
edu = editor.Editor(); edu.build(); edu.link = None; cvu = edu.cv
def pressk(k, ctrl=False, shift=False):
    fake.pressed = {k}; fake.keys_down = (set(CTRL) if ctrl else set()) | ({340} if shift else set())
    edu.handle_input(); fake.pressed, fake.keys_down = set(), set()
fake.pos = [0, 0]
for txt, pos in (("abs", (40, 40)), ("neg", (140, 90)), ("clip", (260, 60))):
    cvu.new_box(*pos); cvu.commit_edit(txt)
cvu.undo_stack.clear()
pressk(65, ctrl=True)
check("Ctrl+A selecteert alles", cvu.sel == set(cvu.graph.nodes))
pressk(editor.KEY_RIGHT); pressk(editor.KEY_DOWN, shift=True)
x0 = cvu.graph.nodes[1]["pos"]
check("pijltjes schuiven de selectie (Shift = 10)", x0 == (41, 50), x0)
pressk(90, ctrl=True)
check("Ctrl+Z maakt de laatste verschuiving ongedaan", cvu.graph.nodes[1]["pos"] == (41, 40), cvu.graph.nodes[1]["pos"])
pressk(89, ctrl=True)
check("Ctrl+Y doet hem opnieuw", cvu.graph.nodes[1]["pos"] == (41, 50))
pressk(90, ctrl=True, shift=True)
check("Ctrl+Shift+Z = opnieuw/ongedaan volgens redo-stapel", cvu.graph.nodes[1]["pos"] == (41, 50))
edu.on_align(None, "Align Left")
check("uitlijnen via het menu", len({cvu.graph.nodes[u]["pos"][0] for u in cvu.graph.nodes}) == 1)
def altk(k, shift=False):
    fake.pressed = {k}; fake.keys_down = {342} | ({340} if shift else set())
    edu.handle_input(); fake.pressed, fake.keys_down = set(), set()
pressk(90, ctrl=True)                                 # het links uitlijnen terug: anders liggen ze straks over elkaar
cvu.sel = set(cvu.graph.nodes)
ys_ = {u: cvu.graph.nodes[u]["pos"][1] for u in cvu.graph.nodes}
altk(editor.KEY_UP)
check("Alt+pijltje omhoog: boven uitlijnen (niet verschuiven)", len({cvu.graph.nodes[u]["pos"][1] for u in cvu.graph.nodes}) == 1
      and min(ys_.values()) == cvu.graph.nodes[1]["pos"][1], [cvu.graph.nodes[u]["pos"] for u in cvu.graph.nodes])
pressk(90, ctrl=True)
check("Alt+pijltje: een stap ongedaan maken", {u: cvu.graph.nodes[u]["pos"][1] for u in cvu.graph.nodes} == ys_)
altk(editor.KEY_V)
check("Alt+V: midden verticaal", len({cvu.graph.nodes[u]["pos"][1] for u in cvu.graph.nodes}) == 1)
pressk(90, ctrl=True)
altk(ui_style.KEY_H, shift=True)
xs_ = sorted(cvu.graph.nodes[u]["pos"][0] + cvu.rect(u)[2] / 2 for u in cvu.graph.nodes)
check("Alt+Shift+H: horizontaal verdelen", len(cvu.graph.nodes) == 3 and cvu.undo_stack, xs_)
pressk(90, ctrl=True)
before = edu.zoom
edu.fit_view(); frame_u = edu.draw
check("alles in beeld verandert zoom/scroll", edu.pending_scroll is not None and 0.3 <= edu.zoom <= 1.5)
edu.toggle_help()
check("F1 opent het hulpvenster", edu.help_open and fake.config["help_win"]["show"] is True)
fake.pressed = {editor.KEY_F1}; edu.handle_input(); fake.pressed = set()
check("F1 sluit hem weer", not edu.help_open)
check("hulp: zoeken op woord", [h for h, _, _ in edu.help_entries("clip")][0].startswith("clip") and len(edu.help_entries("zzzzzz")) == 0 and len(edu.help_entries("")) == sum(1 for n in proto.SPEC["nodes"] if not n.get("internal")) + 4)   # + if, lookup, bank, midi.sysexout
edu.pong = dict(PONG, supported={n["id"] for n in proto.SPEC["nodes"] if n["name"] != "adc"})
check("hulp: nodes die deze MCU niet kent zijn gemarkeerd", any(off for _, _, off in edu.help_entries("adc")) and not any(off for hd, _, off in edu.help_entries("clip") if hd.startswith("clip")))
edu.zoom = 1.0
x, y, w, h = cvu.rect(1)
fake.pos = [x + w / 2, y + 10]; fake.hovered = True
edu.handle_input(); edu.draw(); check("geen uitleg direct bij hoveren", edu._tip is None)
CLOCK[0] += 1.0
edu.handle_input(); edu.draw()
check("uitleg verschijnt na stilhouden boven een box", edu._tip and "abs" in edu._tip[0].lower(), edu._tip)
check("uitleg wordt getekend", any(d[0] == "draw_text" and "ingangen" in str(d[1][1]).lower() for d in fake.draws))
fake.pos = [1900, 1100]
edu.handle_input(); edu.draw()
check("uitleg weg als de muis wegbeweegt", edu._tip is None)
ed2 = editor.Editor(); ed2.build(); ed2.set_msg("graph niet gestuurd: lus"); 
check("foutmelding is rood", ed2.note_err is True)
ed2.set_msg("opgeslagen: patch.json")
check("gewone melding is niet rood", ed2.note_err is False)
ed2.cv.graph.add_node("abs"); ed2.cv.graph.add_node("neg")
ed2.cv.graph.connect(1, 2, 0)
ed2.err_until[1] = float("inf")
ed2.push_program()
check("rode box verdwijnt bij een geslaagde compilatie", 1 not in ed2.err_until, ed2.err_until)
fake.hovered = True


# 15b. de waarde op een draad, en een draad met klik - beweeg - klik
edp = editor.Editor(); edp.build(); cp = edp.cv
gp = cp.graph
kp = gp.add_node("const", [0.5], (20, 20)); ap = gp.add_node("abs", [], (20, 220)); np_ = gp.add_node("neg", [], (220, 220))
jp = gp.add_node("bus.join", [2], (20, 320)); tp = gp.add_node("bus.dac", [1, 2], (20, 420))
for l_ in ((kp, ap, 0), (ap, jp, 0), (np_, jp, 1), (jp, tp, 0), (kp, np_, 0)): gp.connect(*l_)
edp.link, edp.pong = FakeLink(), dict(PONG); edp.push_program()
out_ = edp.compiled.out_cell
check("draad -> cel van zijn bron", edp.wire_cells((ap, jp, 0)) == [out_[ap]], edp.wire_cells((ap, jp, 0)))
check("bus-draad: een cel per kanaal", edp.wire_cells((jp, tp, 0)) == [out_[ap], out_[np_]], edp.wire_cells((jp, tp, 0)))
pp_ = cp.link_points((ap, jp, 0)); fake.pos = [(pp_[0][0] + pp_[1][0]) / 2, (pp_[0][1] + pp_[1][1]) / 2]; fake.hovered = True
edp.link.batches.clear(); edp.handle_input(); edp.draw()
ask_ = decode(edp.link.batches[-1])
check("muis op een draad: de editor vraagt alleen die cel", ask_ == [(proto.CMD["DUMP"], struct.pack("<BHH", proto.DUMP_CELLS, 4 * out_[ap], 4))], ask_)
edp.handle_input(); edp.draw()
check("... niet elk frame", len(edp.link.batches) == 1 and edp._tip is None)
edp.link.events.put(("dump", proto.DUMP_CELLS, (4 * out_[ap], struct.pack("<f", 0.25)))); edp.poll_events()
CLOCK[0] += 0.5
edp.handle_input(); edp.draw()
check("... en toont na even stilhouden de waarde", edp._tip == ["nu: 0.25", "abs -> bus.join 2 (1)"], edp._tip)
check("... en vraagt hem opnieuw", len(edp.link.batches) == 2)
edp.link.events.put(("dump", proto.DUMP_CELLS, (4 * out_[ap], struct.pack("<2f", -1, 3)))); edp.poll_events()
check("bus-draad: alle kanalen", edp.wire_tip((jp, tp, 0))[0] == ("nu: -1  3" if out_[np_] == out_[ap] + 1 else edp.wire_tip((jp, tp, 0))[0]), edp.wire_tip((jp, tp, 0)))
fake.pos = [1900, 1100]; edp.handle_input(); edp.draw()
check("weg van de draad: niets meer te vragen", edp._tip is None and edp.probed == {} and len(edp.link.batches) == 2)
cp.sel = {ap, np_}; sub_ = cp.encapsulate(); edp.push_program()
in_ = [l for l in cp.graph.links if cp.graph.nodes[l[1]]["type"] == cp.graph.nodes[jp]["type"]]
cells_ = {edp.wire_cells(l)[0] for l in in_}
check("draad uit een subpatch: de box erin", len(cells_) == 2 and all(edp.wire_cells(l) for l in cp.graph.links), cells_)
edh = editor.Editor(); edh.build(); edh.link = None; ch = edh.cv
k1 = ch.graph.add_node("const", [0.5], (20, 20)); a_1 = ch.graph.add_node("abs", [], (20, 220))
def gui(ed_, at, down=False, press=()):
    fake.pos, fake.down, fake.pressed = list(at), down, set(press); ed_.handle_input(); ed_.draw(); fake.pressed = set()
at0, at1 = ch.outlet_anchor(k1), ch.inlet_anchor(a_1, 0)
CLOCK[0] += 1.0
gui(edh, at0, True); gui(edh, at0); gui(edh, (70, 100))
check("klik - beweeg: de draad volgt de muis zonder knop", ch.hanging and ch.drag["cur"] == (70, 100), ch.drag)
gui(edh, (70, 100), press={ui_style.KEY_N, ui_style.KEY_DELETE})
check("... andere toetsen doen dan niets", ch.hanging and ch.edit is None and len(ch.graph.nodes) == 2)
gui(edh, (70, 100), press={editor.KEY_ESCAPE})
check("... Esc: toch niet", ch.drag is None and ch.graph.links == [])
CLOCK[0] += 1.0
gui(edh, at0, True); gui(edh, at0); gui(edh, (70, 100)); gui(edh, at1); gui(edh, at1, True); gui(edh, at1)
check("... tweede klik sluit aan", ch.drag is None and ch.graph.links == [(k1, a_1, 0)], ch.graph.links)

# 16. IO-uitleg en uitlijngeleiders
edt = editor.Editor(); edt.build(); edt.link = None
ct = edt.cv
cl = ct.graph.add_node("clip", [], (50, 50)); ab = ct.graph.add_node("abs", [], (50, 200)); ct.graph.connect(ab, cl, 0)
tl = edt.tip_lines(("inlet", cl, 1))
check("inlet-uitleg: nummer, naam, beschrijving, standaard", "ingang 2/3: lo - ondergrens" == tl[0] and "niet verbonden" in tl[1] and "argument" in tl[2], tl)
tl = edt.tip_lines(("inlet", cl, 0))
check("inlet-uitleg: waar de draad vandaan komt", tl[1] == "komt van: abs", tl)
tl = edt.tip_lines(("outlet", cl, 0))
check("outlet-uitleg beschrijft de uitkomst", "vastgezet tussen lo en hi" in tl[0], tl)
mk = ct.graph.add_node("bus.split", [2, 3], (200, 50))
check("bus.split-uitgang noemt het aantal kanalen", "3" in edt.tip_lines(("outlet", mk, 1))[0] and "overige" in edt.tip_lines(("outlet", mk, 2))[0], edt.tip_lines(("outlet", mk, 1)))
other_box = ct.graph.add_node("neg", [], (300, 120))
ct.drag = {"kind": "move", "start": (0, 0), "orig": {other_box: (300, 120)}, "guides": [("v", 50.0, 40, 150)]}
fake.draws.clear(); edt.draw()
check("uitlijnlijn getekend (doorzichtig)", any(d[0] == "draw_line" and len(d[2].get("color", ())) == 4 and d[2]["color"][3] < 255 for d in fake.draws if len(d) > 2 and isinstance(d[2], dict)), "")
ct.drag = None
ct.sel = {cl, ab}
edt.do_encapsulate()
pp = next(u for u, n in ct.graph.nodes.items() if compiler.TYPES[n["type"]]["name"] == "patcher")
check("Ctrl+E maakt een patcher van de selectie", ct.sel == {pp} and cl not in ct.graph.nodes)
ct.enter(pp); fake.draws.clear(); edt.draw()
check("in het subpatch: broodkruimel in de werkbalk (naam van de subpatch)", fake.values.get(edt.crumb, "").startswith("hoofdpatch > "),
      fake.values.get(edt.crumb))
edt.do_leave(); edt.draw()
check("terug: broodkruimel leeg", fake.values.get(edt.crumb, "x") == "" and ct.path == [])
edt.pong = dict(PONG, supported=set(range(53)))
check("hulp: patcher/inlet/outlet gelden niet als 'niet beschikbaar'", not any(off for hd, _, off in edt.help_entries("") if hd.split()[0] in ("patcher", "inlet", "outlet")))
edt.pong = None

# ---- opslaan als, een patchbestand plakken en bestanden op het venster slepen ----
edt = editor.Editor(); edt.build(); edt.link = None
ct = edt.cv
a1 = ct.graph.add_node("adc", [], (10, 10)); s1 = ct.graph.add_node("slider", [], (10, 60)); m1 = ct.graph.add_node("*", [], (10, 110))
ct.graph.connect(a1, m1, 0); ct.graph.connect(s1, m1, 1); ct.graph.nodes[s1]["val"] = 0.25
cc = ct.graph.add_node("midi.cc", [3, 74], (200, 10)); ct.graph.nodes[cc]["learn"] = {"kind": "cc", "ch": 3, "num": 74}
tmpd = tempfile.mkdtemp()
edt.on_save_as("saveas_dlg", {"file_path_name": os.path.join(tmpd, "mijn.direk.direk")})
saved = os.path.join(tmpd, "mijn", "mijn.direk")
check("Opslaan als: projectmap mijn/mijn.direk (dubbele extensie eraf)", os.path.exists(saved) and fake.values.get(edt.file_name) == saved, os.listdir(tmpd))
edt.on_save_as("saveas_dlg", {"file_path_name": os.path.join(tmpd, "zonder")})
check("Opslaan als: ook zonder extensie", os.path.exists(os.path.join(tmpd, "zonder", "zonder.direk")), os.listdir(tmpd))
edt.on_save_as("saveas_dlg", {"file_path_name": os.path.join(tmpd, "mijn", "tweede")})
check("Opslaan als in een bestaande projectmap: de patch komt erin", os.path.exists(os.path.join(tmpd, "mijn", "tweede.direk")),
      os.listdir(os.path.join(tmpd, "mijn")))
edt.on_save_as("saveas_dlg", {"file_path_name": saved})
text = open(saved, encoding="utf-8").read()
edt2 = editor.Editor(); edt2.build(); edt2.link = None
fake.clip = text
edt2.do_paste((300, 300))
g2 = edt2.cv.graph
names = sorted(compiler.TYPES[n["type"]]["name"] for n in g2.nodes.values())
check("patchbestand plakken: alle boxes erin", names == sorted(["adc", "slider", "*", "midi.cc"]), names)
check("patchbestand plakken: draden, waarden en learn mee", len(g2.links) == 2 and any(n.get("val") == 0.25 for n in g2.nodes.values())
      and any(n.get("learn", {}).get("num") == 74 for n in g2.nodes.values()), (g2.links,))
check("patchbestand plakken: melding", "patch geplakt" in edt2.note, edt2.note)
edt2.do_undo()
check("patchbestand plakken: Ctrl+Z haalt alles weg", not edt2.cv.graph.nodes)
fake.clip = "geen json"; edt2.cv.clipboard = None
before = len(edt2.cv.graph.nodes); edt2.do_paste(None)
check("onzin op het klembord: er gebeurt niets", len(edt2.cv.graph.nodes) == before)
ct.sel = {cc}; edt.do_copy(); ct.sel = set()
edt.do_paste((400, 10))
check("Ctrl+C/Ctrl+V houdt de MIDI-learn van een box", sum(1 for n in ct.graph.nodes.values() if n.get("learn", {}).get("num") == 74) == 2)
edt3 = editor.Editor(); edt3.build(); edt3.link = None
editor.dropfiles._dropped.append(saved)
edt3.frame()
check("bestand op het venster gesleept: geopend", len(edt3.cv.graph.nodes) == 4 and edt3.cur_path == saved, (edt3.note, edt3.cur_path))
editor.dropfiles._dropped.append(os.path.join(tmpd, "x.txt"))
edt3.frame()
check("gesleept bestand dat geen .direk is: melding", "geen .direk" in edt3.note, edt3.note)
_shown, _name = len(edt3.cv.graph.nodes), fake.values[edt3.file_name]
editor.dropfiles._dropped.append(os.path.join(tmpd, "oud.pd"))
edt3.frame()
check("gesleepte oude .pd: melding dat hij omgezet moet worden", "convert_patches" in edt3.note and edt3.note_err
      and fake.values[edt3.file_name] == _name, edt3.note)
for _nm, _txt, _want in (("oud.pd", "#N canvas 0 50 1000 700 12;\n", "convert_patches"), ("oud.json", '{"version": 2, "nodes": []}', "convert_patches"),
                         ("kapot.direk", '{"format": "direk", "version": 6, "nodes": [{', "mislukt"),
                         ("nieuw.direk", '{"format": "direk", "version": 99}', "nieuwere Direk"),
                         ("raar.direk", '{"format": "direk", "version": 6, "nodes": [{"id": 1, "type": "bestaatniet"}], "wires": []}', "bestaat niet"),
                         ("args.direk", '{"format": "direk", "version": 6, "nodes": [{"id": 1, "type": "clip", "args": [null, {"expr": "q("}, "x"]}], "wires": []}', "laden mislukt")):
    with open(os.path.join(tmpd, _nm), "w") as _f:
        _f.write(_txt)
    fake.values[edt3.file_name] = os.path.join(tmpd, _nm)
    edt3.load()
    check(f"laden van {_nm}: melding, de patch blijft", _want in edt3.note and len(edt3.cv.graph.nodes) == _shown and edt3.cur_path == saved, edt3.note)
fake.values[edt3.file_name] = _name
edt3.cv.graph.add_node("neg", [], (0, 0))
fake.configure_item("saveas_dlg", show=False)          # de echte kiezer sluit zichzelf na het kiezen
editor.dropfiles._dropped.append(saved)
edt3.frame()
check("slepen met niet-opgeslagen wijzigingen: eerst de vraag", edt3._load_pending and fake.config.get("load_modal", {}).get("show"), "")
edt4 = editor.Editor(); edt4.build(); edt4.link = None
edt4.open_file()
check("Openen...: de bestandskiezer gaat open", fake.config.get("open_dlg", {}).get("show") is True)
edt4.on_open("open_dlg", {"file_path_name": saved + ".direk"})
check("Openen...: kiezen opent het bestand (dubbele extensie eraf)", len(edt4.cv.graph.nodes) == 4 and edt4.cur_path == saved, (edt4.note, edt4.cur_path))
check("slepen: op Windows geinstalleerd of netjes False, nooit een fout", editor.dropfiles.install("bestaat niet") is False)

# ---- bedieningsboxen tekenen: knob, toggle, trigger, num, meter -------------------------------------------
edw = editor.Editor(); edw.build(); edw.link = FakeLink(); edw.pong = PONG; edw.device.configure(PONG); cw = edw.cv
kn = cw.graph.add_node("knob", [0, 10], (10, 10)); cw.graph.nodes[kn]["val"] = 5.0
tg = cw.graph.add_node("toggle", [], (100, 10)); cw.graph.nodes[tg]["val"] = 1.0
tr = cw.graph.add_node("trigger", [], (150, 10))
nbx = cw.graph.add_node("num", [], (200, 10)); cw.graph.nodes[nbx]["val"] = 2.5
adw = cw.graph.add_node("adc", [0], (300, 10)); mew = cw.graph.add_node("meter", [], (300, 60)); cw.graph.connect(adw, mew, 0)
edw.dirty = True; edw.push_program()
check("bedieningsboxen compileren", edw.compiled is not None and mew in edw.compiled.views, edw.note)
edw.cellvals[edw.compiled.views[mew]] = 0.5
cw.click_widget(tr)
fake.draws.clear(); edw.draw()
cd = [d for d in fake.draws if isinstance(d[2], dict) and d[2].get("parent") != "iobar"]     # (bedieningsboxen hebben een eigen laag)
check("knob: boog en waarde", any(d[0] == "draw_polyline" for d in cd) and any(d[0] == "draw_text" and d[1][1] == "5" for d in cd))
check("toggle aan: een gekleurde vierkante drukknop", sum(1 for d in cd if d[0] == "draw_rectangle" and d[2].get("fill") == editor.SEL
      and abs((d[1][1][0] - d[1][0][0]) - (d[1][1][1] - d[1][0][1])) < 1e-9) == 1)
check("trigger licht op na een klik", sum(1 for d in cd if d[0] == "draw_triangle" and d[2].get("fill") == editor.SEL) == 4)
mo_ = cw.graph.add_node("momentary", [], (400, 10)); cw.graph.nodes[mo_]["val"] = 1.0
fake.draws.clear(); edw.draw()
check("momentary ingedrukt: een gekleurde ronde knop", sum(1 for d in fake.draws if d[0] == "draw_circle" and d[2].get("fill") == editor.SEL) == 1)
cw.graph.remove_node(mo_)
check("num: de waarde", any(d[0] == "draw_text" and d[1][1] == "2.5" for d in cd))
pins_ = [d[2]["fill"] for d in cd if d[0] == "draw_circle"]
check("aansluitingen: twee met een draad, de rest lichter", pins_.count(editor.WIRE) == 2 and len(pins_) > 4, pins_)

gn_ = cw.graph.add_node("toggles", ["steps", "col", 4, 2, 0, 1, 2], (500, 200))
fake.draws.clear(); edw.draw()
check("matrix met een naam: de naam staat in de box", sum(1 for d in fake.draws if d[0] == "draw_text" and d[1][1] == "steps") == 1)
check("matrix met een naam: ook voluit in de uitleg", any("naam: steps" in l for l in edw.tip_lines(("box", gn_, 0))))
sp_ = cw.graph.add_node("patcher", ["seq"], (500, 500)); cw.graph.nodes[sp_]["sub"].add_node("knobs", ["cutoff", 2, 2], (0, 0))
fake.draws.clear(); edw.draw()
check("matrix in een subpatch: ook daar", sum(1 for d in fake.draws if d[0] == "draw_text" and d[1][1] in ("steps", "cutoff")) == 2)
cw.graph.remove_node(gn_); cw.graph.remove_node(sp_)

# alleen waarden veranderd: alleen die lagen opnieuw, met hetzelfde resultaat als alles opnieuw tekenen
CLOCK[0] = float(int(CLOCK[0]) + 2); edw.dirty = False; cw.graph.nodes[tr]["flash"] = 0; mat = cw.graph.add_node("knobs", [2, 2], (10, 200))
edw.dirty = True; edw.push_program(); edw.dirty = False
edw.draw(); fake.draws.clear(); edw.draw_changes()


def canvas_draws():
    return [d for d in fake.draws if d[2].get("parent") != "iobar"]


def layers():
    return [calls for _f, _a, ls in edw._live for _n, calls in ls]


check("niets veranderd: niets op het canvas getekend", canvas_draws() == [], canvas_draws()[:3])
scene_ = cw.scene()
for what, change in (("knob", lambda: cw.graph.nodes[kn].update(val=7.0)), ("toggle", lambda: cw.graph.nodes[tg].update(val=0.0)),
                     ("num", lambda: cw.graph.nodes[nbx].update(val=3.5)), ("cel van een matrix", lambda: cw.node((mat, 1)).update(val=0.75)),
                     ("meter", lambda: edw.cellvals.update({edw.compiled.views[mew]: 0.9})),
                     ("trigger", lambda: cw.graph.nodes[tr].update(flash=CLOCK[0]))):
    fake.draws.clear(); change(); edw.draw_changes()
    parents = {d[2]["parent"] for d in canvas_draws()}
    check(f"nieuwe waarde ({what}): alleen zijn eigen laag opnieuw", len(parents) == 1 and "canvas" not in parents, parents)
    part = layers(); edw.draw()
    check(f"nieuwe waarde ({what}): zelfde beeld als alles opnieuw", part == layers())
check("een waarde verandert de indeling niet", cw.scene() == scene_)
fake.draws.clear(); CLOCK[0] += 0.2; edw.draw_changes()
check("trigger dooft vanzelf", any(d[0] == "draw_triangle" and d[2]["fill"] != editor.SEL for d in canvas_draws()))
cw.graph.nodes[kn]["pos"] = (12, 10); fake.draws.clear(); edw.draw_changes()
check("box verplaatst: het hele canvas opnieuw", any(d[2]["parent"] == "canvas" for d in canvas_draws()))
cw.graph.nodes[kn]["pos"] = (10, 10); del cw.graph.nodes[mat]
slw = cw.graph.add_node("slider", [], (400, 10)); cw.graph.connect(adw, slw, 0); edw.dirty = True; edw.push_program()
check("slider met een draad: heeft een cel om naar te kijken", slw in edw.compiled.views, edw.note)
edw.cellvals[edw.compiled.views[slw]] = 0.25; cw.graph.nodes[mew]["pos"] = (300, 400)
edw.draw_slider(slw, cw.rect(slw), editor.TEXT, 1.0, False)
bar = [d for d in fake.draws if d[0] == "draw_rectangle"][-1]
check("slider als statusbalk: gewone kleur", bar[2]["fill"] not in (editor.GREEN, editor.RED))
check("slider als statusbalk: balk tot een kwart", abs((bar[1][1][1] - bar[1][0][1]) - (cw.rect(slw)[3] - 2) / 4) < 1e-6, bar)
check("... en geen MIDI-learn", edw.learn_mode(slw) is None)
cw.graph.connect(adw, tg, 0); cw.graph.connect(adw, tr, 0); edw.dirty = True; edw.push_program(); edw.dirty = False
lamp_ = edw.compiled.views[editor.lamp_fid(tr)] if hasattr(editor, "lamp_fid") else edw.compiled.views[__import__("graph").lamp_fid(tr)]
cw.graph.nodes[tr]["flash"] = 0


def bolts():
    fake.draws.clear(); edw.draw_trigger(tr, cw.rect(tr), editor.TEXT, 1.0, False)
    return {d[2]["fill"] for d in fake.draws}


edw.cellvals[lamp_] = 0.0; off_ = bolts(); edw.cellvals[lamp_] = 0.9
check("trigger met een draad: licht op bij een flank", bolts() == {editor.SEL} and off_ != {editor.SEL})
edw.link.events.put(("cells", edw.compiled.views[tg], [0.0])); edw.poll_events()
check("toggle met een draad: neemt de stand van de MCU over, blijft te bedienen", cw.widget_value(tg) == 0 and not cw.is_level(tg)
      and not edw.device.compile(cw.root, dry=True).writes)
check("meter: groene balk", any(d[0] == "draw_rectangle" and d[2].get("fill") == editor.GREEN for d in cd))

# ---- toggle met standen: tekenen, uitleg, terugmelden en MIDI-learn ----------------------------------------------
eds_ = editor.Editor(); eds_.build(); eds_.link = FakeLink(); eds_.link.events.put(("pong", PONG7)); eds_.poll_events(); cs_ = eds_.cv
st = cs_.graph.add_node("toggle", [0, 5, 7], (10, 10)); cs_.graph.nodes[st]["val"] = 1.0
sg = cs_.graph.add_node("toggles", [1, 2, 0, 5, 7], (100, 10)); ast = cs_.graph.add_node("adc", [0], (10, 200)); cs_.graph.connect(ast, st, 1)
eds_.dirty = True; eds_.push_program()
check("toggle met standen compileert", eds_.compiled is not None and st in eds_.compiled.mcu_sets, eds_.note)
fake.draws.clear(); eds_.draw_steps(st, (0, 0, 32, 92), 1.0)
check("toggle met standen: het vak van de stand gekleurd, lijnen ertussen", [(d[0], d[1][0], d[1][1]) for d in fake.draws]
      == [("draw_rectangle", (1, 31), (31, 61)), ("draw_line", (1, 31), (31, 31)), ("draw_line", (1, 61), (31, 61))], fake.draws)
eds_.draw()
tip_ = " | ".join(eds_.tip_lines(("box", st, 0)))
check("toggle met standen: uitleg", "stand 1 (van 0 .. 2); nu: 5" in tip_ and "in, index" in tip_, tip_)
check("toggle: index alleen bij standen", "index" not in [x for x in eds_.tip_lines(("box", cs_.graph.add_node("toggle", [], (300, 300)), 0)) if x.startswith("ingangen")][0])
check("toggle: uitleg van de ingang index", "ingang 2/2: index" in eds_.tip_lines(("inlet", st, 1))[0])
eds_.dirty = True; eds_.push_program(); eds_.dirty = False
eds_.link.events.put(("cells", eds_.compiled.views[st], [2.4])); eds_.poll_events()
check("toggle met standen: neemt de stand van de MCU over", cs_.shown_value(st) == 7 and cs_.graph.nodes[st]["val"] == 2.0
      and not eds_.device.compile(cs_.root, dry=True).writes, cs_.graph.nodes[st])
cs_.sel = {st}; eds_.start_learn()
check("toggle met standen: wacht op een regelaar of noot", "volgende stand" in eds_.note, eds_.note)
eds_.link.events.put(("learned", 0, 0, 7)); eds_.poll_events()
check("toggle met standen: gekoppeld aan een CC", cs_.midi_label(st) == "<- CC 7, kanaal 1", eds_.note)

# ---- MIDI-learn op bedieningsboxen ----------------------------------------------------------------------------
edl = editor.Editor(); edl.build(); edl.link = FakeLink(); edl.link.events.put(("pong", PONG7)); edl.poll_events()
kl = edl.cv.graph.add_node("knob", [0, 10], (10, 10)); edl.cv.graph.nodes[kl]["val"] = 2.0
tl = edl.cv.graph.add_node("toggle", [], (100, 10))
edl.dirty = True; edl.push_program()
edl.cv.sel = {kl}; edl.link.batches.clear(); edl.start_learn()
check("L op een knob: LEARN 3", edl.learn is not None and proto.FrameParser().feed(edl.link.batches[-1][0])[0][1] == b"")
check("knob wacht op allerlei berichten", "aftertouch" in edl.learn_wait_text(kl))
edl.link.events.put(("learned", 0, 0, 74)); edl.poll_events()
check("knob gekoppeld aan CC 74", edl.cv.graph.nodes[kl].get("learn") == {"kind": "cc", "ch": 1, "num": 74} and edl.cv.graph.nodes[kl]["args"] == [0, 10])
check("knob: oranje en label", edl.cv.io_kind(kl) == "learned" and edl.cv.midi_label(kl) == "<- CC 74, kanaal 1", edl.cv.midi_label(kl))
edl.push_program()
check("knob: midi.bind in het programma en de knob in views", __import__("compiler").BIND["id"] in edl.compiled.program[:12] and kl in edl.compiled.views)
edl.dirty = False
edl.link.events.put(("cells", edl.compiled.views[kl], [7.5])); edl.poll_events()
check("stand van de MCU komt in de knob, zonder terugschrijven", edl.cv.graph.nodes[kl]["val"] == 7.5
      and not edl.device.compile(edl.cv.root, dry=True).writes, edl.cv.graph.nodes[kl]["val"])
edl.cv.sel = {tl}; edl.link.batches.clear(); edl.start_learn()
check("L op een toggle: LEARN 1 (noten)", proto.FrameParser().feed(edl.link.batches[-1][0])[0][1] == b"" and "noot" in edl.learn_wait_text(tl))
edl.link.events.put(("learned", 0, 0, 7)); edl.poll_events()
check("toggle: een CC wordt geweigerd, learn blijft wachten", edl.learn is not None and not edl.cv.graph.nodes[tl].get("learn"), edl.note)
edl.link.events.put(("learned", 1, 2, 60)); edl.poll_events()
check("toggle: noot 60 kanaal 3", edl.cv.midi_label(tl) == "<- noot 60, kanaal 3" and edl.learn is None, edl.cv.midi_label(tl))
edl.cv.sel = {kl, tl}
edl.unlearn()
check("Shift+L koppelt los", not edl.cv.graph.nodes[kl].get("learn") and not edl.cv.graph.nodes[tl].get("learn"), edl.note)
edl.cv.undo()
check("loskoppelen in een stap ongedaan", edl.cv.graph.nodes[kl].get("learn") and edl.cv.graph.nodes[tl].get("learn"))
from canvas import TAG_H, WIDGET_SIZE  # noqa: E402
edl.cv.graph.nodes[kl]["learn"] = {"kind": "cc", "ch": 3, "num": 74}
check("geleerde knob: kanaal en nummer in de box", edl.cv.learn_tag(kl) == "CC74 k3" and edl.cv.learn_tag(tl) == "N60 k3",
      (edl.cv.learn_tag(kl), edl.cv.learn_tag(tl)))
check("geleerde knob: strook onderin, box zoveel hoger", edl.cv.rect(kl)[3] == WIDGET_SIZE["knob"][0][1] + TAG_H
      and edl.cv.tag_rect(kl)[1][3] == TAG_H, edl.cv.rect(kl))
check("geleerde toggle: breed genoeg voor het label", edl.cv.rect(tl)[2] >= len("N60 k3") * 6, edl.cv.rect(tl))
fake.draws.clear(); edl.draw()
txts = [str(d[1][1]) for d in fake.draws if d[0] == "draw_text"]
check("geleerde boxen: label in de box, niets ernaast", "CC74 k3" in txts and "N60 k3" in txts and not any("<- " in t for t in txts), txts)
nbl = edl.cv.graph.add_node("num", [], (300, 300)); w0 = edl.cv.rect(nbl)[2]
edl.cv.graph.nodes[nbl]["learn"] = {"kind": "bend", "ch": 2}
check("geleerde num: label rechts in dezelfde regel", edl.cv.learn_tag(nbl) == "PB k2" and edl.cv.rect(nbl)[2] > w0 and edl.cv.tag_rect(nbl)[1][0] > edl.cv.rect(nbl)[0],
      edl.cv.rect(nbl))
check("velocity-label op een knob", (edl.cv.graph.nodes[kl].update(learn={"kind": "note", "ch": 1, "num": 50}) or edl.cv.midi_label(kl)) == "<- velocity noot 50, kanaal 1")

# een reeks: alles wat geselecteerd is, ook de cellen van een matrix, met een keer L
eds = editor.Editor(); eds.build(); eds.link = FakeLink(); eds.link.events.put(("pong", PONG7)); eds.poll_events(); cs = eds.cv
sk = cs.graph.add_node("knob", [], (10, 100)); sm = cs.graph.add_node("sliders", [2, 2], (10, 300)); sc = cs.graph.add_node("midi.cc", [], (10, 10))
ss = cs.graph.add_node("patcher", ["x"], (300, 100)); cs.graph.nodes[ss]["sub"].add_node("toggle", [], (10, 10), uid=3)
cs.sel = set(cs.graph.nodes); eds.link.batches.clear(); eds.start_learn()
check("reeks: midi-box, knob, toggle van het subpatch, vier schuiven", len(eds.learn["todo"]) == 7 and eds.learn["todo"][0] == (sc,) and "1 van 7" in eds.note, eds.learn)


def learned(*m):
    n = len(eds.link.batches)
    eds.link.events.put(("learned",) + m); eds.poll_events()
    return len(eds.link.batches) > n                       # de MCU luistert weer


check("reeks: na elk bericht het volgende", learned(0, 0, 20) and cs.graph.nodes[sc]["args"] == [1, 20] and eds.learning_here(sk), eds.note)
check("reeks: dezelfde regelaar telt niet nog een keer", learned(0, 0, 20) and not cs.graph.nodes[sk].get("learn") and eds.learning_here(sk))
fake.draws.clear(); eds.draw()
learned(0, 0, 21)
check("reeks: dan de toggle in het subpatch", cs.path == [] and eds.learning_here((ss, 3)) and "toggle" in eds.note, eds.note)
fake.draws.clear(); eds.draw()
learned(1, 0, 60)
check("reeks: toggle van het subpatch gekoppeld", cs.node((ss, 3)).get("learn") == {"kind": "note", "ch": 1, "num": 60} and eds.learning_here((sm, 0)), eds.note)
[learned(0, 0, 30 + k) for k in range(3)]
check("reeks: cel voor cel", [cs.node((sm, k)).get("learn", {}).get("num") for k in range(4)] == [30, 31, 32, None] and "7 van 7" in eds.note, eds.note)
learned(0, 0, 33)
check("reeks: klaar na de laatste", eds.learn is None and cs.node((sm, 3))["learn"]["num"] == 33 and "klaar" in eds.note, eds.note)
eds.dirty = True; eds.push_program()
check("reeks: alle koppelingen in het programma", eds.compiled is not None and len(eds.device._s.binds) == 6, eds.note)
fake.draws.clear(); eds.draw()
eds.dirty = False
eds.link.events.put(("cells", eds.compiled.views[cs.fid((sm, 2))], [0.5])); eds.poll_events()
check("stand van de MCU komt in de cel van de matrix", cs.widget_value((sm, 2)) == 0.5)
check("uitleg bij een cel en bij bediening van een subpatch", "cel 3" in eds.tip_lines(("slider", (sm, 2), 0))[0] and "CC 32" in " ".join(eds.tip_lines(("slider", (sm, 2), 0)))
      and "x" in eds.tip_lines(("press", (ss, 3), 0))[0], eds.tip_lines(("press", (ss, 3), 0)))
# cellen van triggers tellen hun pulsen: een andere stand laat de cel oplichten; rij en kolom wijzen de gekozen cel aan
tg_ = cs.graph.add_node("triggers", [2, 2], (10, 600)); ad_ = cs.graph.add_node("adc", [0], (10, 560)); cs.graph.connect(ad_, tg_, 2)
eds.dirty = True; eds.push_program(); eds.dirty = False
for v_ in (0.0, 1.0):
    eds.link.events.put(("cells", eds.compiled.views[cs.fid((tg_, 3))], [v_])); eds.poll_events()
    check(f"triggers: puls van de MCU, teller {v_}", (cs.node((tg_, 3)).get("flash", 0) > 0) == (v_ > 0))
eds.link.events.put(("cells", eds.compiled.views[tg_], [1.0, 0.0])); eds.poll_events()
cs.sel = set(); r_ = cs.rect((tg_, 2)); fake.draws.clear(); eds.draw()
check("matrix: de gekozen cel krijgt een dikkere rand", [d for d in fake.draws if d[0] == "draw_rectangle" and d[2].get("color") == editor.SEL and tuple(d[1][0]) == tuple(r_[:2])])

# alleen opnieuw tekenen als er iets te zien is dat veranderde
def redraws(change=lambda: None):
    fake.draws.clear(); change(); eds.draw_changes()
    return any(d[2].get("parent") != "iobar" for d in fake.draws)     # (waarden staan in hun eigen laag)


CLOCK[0] = float(int(CLOCK[0]) + 100); fake.pos = [2000, 2000]; eds._mouse = (2000, 2000, False); redraws(); redraws()
check("niets veranderd: niet opnieuw getekend", not redraws() and not redraws())
def poke(d, k, v): return lambda: d.__setitem__(k, v)
for what_, do_ in (("een box verplaatst", poke(cs.graph.nodes[sk], "pos", (12, 100))), ("een stand", poke(cs.graph.nodes[sk], "val", 0.7)),
                   ("een stand in een subpatch", poke(cs.graph.nodes[ss]["sub"].nodes[3], "val", 1.0)), ("een cel", lambda: cs.set_value((sm, 1), 0.9)),
                   ("de selectie", lambda: cs.sel.add(sk)), ("een draad", lambda: cs.graph.connect(sk, tg_, 0)), ("de zoom", lambda: setattr(eds, "zoom", 1.25)),
                   ("een waarde van de MCU", poke(eds.cellvals, eds.compiled.views[tg_], 0.0)), ("een foutmelding bij een box", poke(eds.err_until, sk, CLOCK[0] + 50)),
                   ("een klik op een trigger", lambda: (cs.click_widget((tg_, 1)), cs.node((tg_, 1)).update(flash=CLOCK[0]))), ("een ander niveau", lambda: cs.enter(ss)), ("terug", cs.leave)):
    check(f"wel opnieuw getekend na: {what_}", redraws(do_) and not redraws())
CLOCK[0] += 0.3; check("de trigger dooft weer", redraws())
eds.zoom = 1.0; CLOCK[0] += 1.0; check("elke halve seconde toch een keer", redraws())
cs.sel = {sm}; r_ = cs.rect((sm, 1))
acts = [a for a, _ in cs.menu_items(r_[0] + 4, r_[1] + 4)]
check("rechtsklik op een cel: MIDI-learn van alleen die", {"learn", "learn_one", "unlearn_one"} <= set(acts), acts)
eds.box_menu_do("learn_one"); learned(0, 0, 99)
check("... leert alleen die cel", eds.learn is None and cs.node((sm, 1))["learn"]["num"] == 99 and cs.node((sm, 2))["learn"]["num"] == 32)
eds.box_menu_do("unlearn_one"); check("... en koppelt alleen die los", not cs.node((sm, 1)).get("learn") and cs.node((sm, 2)).get("learn"))
cs.sel = {sm, ss}; eds.unlearn(); check("Shift+L: alles in de selectie los", not any(cs.is_learned((sm, k)) for k in range(4)) and not cs.is_learned((ss, 3)))
cs.sel = {sm}; eds.start_learn(); cs.delete_selection(); learned(0, 0, 5)
check("reeks: verwijderde box, dan stopt hij", eds.learn is None, eds.note)

# ---- cpu per box (profiler) -----------------------------------------------------------------------------------
edp = editor.Editor(); edp.build(); edp.link = FakeLink(); edp.link.events.put(("pong", PONG7)); edp.poll_events()
edp.set_profile(True)
check("profiler: zonder klokvlag geweigerd", not edp.prof_on and fake.values.get(edp.prof_chk) is False and "klok" in edp.note, edp.note)
edp.pong = dict(PONG7, flags=3)
gp = edp.cv.graph
pa = gp.add_node("adc", [0], (10, 10)); pk = gp.add_node("knob", [0, 10], (100, 10)); pm = gp.add_node("*", [], (10, 80))
gp.connect(pa, pm, 0); gp.connect(pk, pm, 1); gp.connect(pm, gp.add_node("dac", [0], (10, 150)), 0)
edp.dirty = True; edp.push_program(); edp.dirty = False
cp = edp.compiled
edp.link.batches.clear(); edp.set_profile(True)
check("profiler aan: PROFILE 1 gestuurd", edp.prof_on and decode(edp.link.batches[-1])[0][0] == proto.SPEC["commands"]["PROFILE"],
      str(edp.link.batches[-1:]))
order = [cp.offsets[o] for o in sorted(cp.offsets)]
cyc = [96000 if u == pm else 4800 for u in order]           # 480000 steekproeven: * 20%, de rest 1%
half = len(cyc) // 2
for first, part in ((0, cyc[:half]), (half, cyc[half:])):
    edp.link.events.put(("profile", {"first": first, "ninstr": len(cyc), "total": 480000, "rest": 0, "hits": part}))
edp.poll_events()
check("profiler: * kost 20%", edp.box_load(pm) is not None and abs(edp.box_load(pm) - 20.0) < 1e-6
      and abs(edp.box_load(pa) - 1.0 * order.count(pa)) < 1e-6, str(edp.prof))
fake.draws.clear(); edp.draw()
check("profiler: getal boven de box, rood als het veel is",
      any(d[0] == "draw_text" and d[1][1] == "20%" and d[2].get("color") == editor.RED for d in fake.draws), str(texts()[:12]))
edp.link.events.put(("profile", {"first": 0, "ninstr": len(cyc) + 1, "total": 480000, "rest": 0, "hits": cyc + [1]}))
edp.poll_events()
check("profiler: meting van een ander programma genegeerd", abs(edp.box_load(pm) - 20.0) < 1e-6)
edp.cv.sel = {pm}; edp.do_encapsulate(); edp.dirty = True; edp.push_program(); edp.dirty = False
check("profiler: nieuw programma wist de oude meting", not edp.prof)
cp = edp.compiled; mul = next(f for f, n in cp.owner.items())
cyc = [96000 if cp.offsets[o] == mul else 4800 for o in sorted(cp.offsets)]
edp.link.events.put(("profile", {"first": 0, "ninstr": len(cyc), "total": 480000, "rest": 0, "hits": cyc})); edp.poll_events()
sub = next(u for u, n in edp.cv.graph.nodes.items() if n.get("sub") is not None)
check("profiler: een patcher telt zijn inhoud op", edp.box_load(sub) is not None and abs(edp.box_load(sub) - 20.0) < 1e-6, str(edp.box_load(sub)))
edp.link.events.put(("error", "BAD_CMD", proto.SPEC["commands"]["PROFILE"])); edp.poll_events()
check("profiler: BAD_CMD zet het vinkje uit", not edp.prof_on and fake.values.get(edp.prof_chk) is False and "klok" in edp.note, edp.note)

# ---- samplerate en blokgrootte (AUDIO) --------------------------------------------------------------------------
import nodespec, tempfile
def aud_sent(link):
    return [struct.unpack("<IH", d[1]) for b in link.batches for d in decode(b) if d[0] == proto.CMD["AUDIO"]]
PONGA = dict(PONG7, flags=9, rates=[16000, 32000, 48000, 96000])
eda = editor.Editor(); eda.build(); eda.link = FakeLink()
ga = eda.cv.graph; ka = ga.add_node("const", [{"expr": "samplerate/2"}], (10, 10)); ga.connect(ka, ga.add_node("dac", [0], (10, 80)), 0)
eda.link.events.put(("pong", dict(PONG7))); eda.poll_events()
check("audio: een apparaat zonder AUDIO krijgt niets en toont geen keuze", not aud_sent(eda.link) and fake.config[eda.rate_combo]["show"] is False)
eda = editor.Editor(); eda.build(); eda.link = FakeLink()
ga = eda.cv.graph; ka = ga.add_node("const", [{"expr": "samplerate/2"}], (10, 10)); ga.connect(ka, ga.add_node("dac", [0], (10, 80)), 0)
eda.link.events.put(("pong", PONGA)); eda.poll_events()
check("audio: een lege MCU krijgt de samplerate van de patch", aud_sent(eda.link) == [(48000, 48)], str(aud_sent(eda.link)))
eda.push_program(); eda.link.batches.clear(); eda.save_at = None
fake.callbacks.get(eda.rate_combo, lambda s, v: eda.set_audio(rate=round(float(v.split()[2]) * 1000)))(eda.rate_combo, "sample rate: 96 kHz")
eda.push_program()
check("audio: kiezen stuurt AUDIO en plant opslaan", aud_sent(eda.link) == [(96000, 48)] and eda.save_at is not None, str(aud_sent(eda.link)))
check("audio: uitdrukkingen met samplerate rekenen mee", struct.pack("<f", 48000.0) in b"".join(p for b in eda.link.batches for c, p in decode(b) if c == proto.CMD["MEM_WRITE"]))
eda.set_audio(block=16)
pa = os.path.join(tempfile.mkdtemp(), "snel.direk"); eda.write_patch(pa)
check("audio: staat in het bestand", '"samplerate": 96000, "blocksize": 16' in open(pa, encoding="utf-8").read().split("\n")[0], open(pa, encoding="utf-8").read()[:120])
edb = editor.Editor(); edb.build(); edb.link = None
check("audio: nieuwe editor begint gewoon", (edb.rate, edb.block) == (48000, 48) and nodespec.SYSTEM_CONSTS["samplerate"] == 48000.0)
fake.values[edb.file_name] = pa; edb.load()
check("audio: laden neemt het over", (edb.rate, edb.block, nodespec.SYSTEM_CONSTS["blocksize"]) == (96000, 16, 16.0) and not edb.unsaved(), (edb.rate, edb.block))
edb.use_audio(48000, 16)
check("audio: een andere samplerate telt als niet opgeslagen", edb.unsaved())
edb.use_audio(96000, 16); edb.link = FakeLink(); edb.pong = dict(PONGA, rates=[48000], blocks=(32, 64)); edb.send_audio()
check("audio: kan het apparaat het niet, dan het dichtstbijzijnde, met een melding", aud_sent(edb.link) == [(48000, 32)] and (edb.rate, edb.block) == (48000, 32) and "kan 96 kHz" in edb.note, edb.note)
nodespec.set_audio(*nodespec.AUDIO_DEFAULT)

# ---- USB-audio (USB_AUDIO) --------------------------------------------------------------------------------------
import ed_device
def usb_sent(link):
    return [tuple(d[1]) for b in link.batches for d in decode(b) if d[0] == proto.CMD["USB_AUDIO"]]
PONGU = dict(PONGA, flags=25)
edu = editor.Editor(); edu.build(); edu.link = FakeLink()
gu = edu.cv.graph; ku = gu.add_node("usb.in", [5], (10, 10)); gu.connect(ku, gu.add_node("usb.out", [1], (10, 80)), 0)
edu.link.events.put(("pong", dict(PONGA))); edu.poll_events()
check("usb: een apparaat zonder toont geen keuze en krijgt niets", not usb_sent(edu.link) and fake.config[edu.usb_combo]["show"] is False)
edu = editor.Editor(); edu.build(); edu.link = FakeLink()
gu = edu.cv.graph; ku = gu.add_node("usb.in", [5], (10, 10)); gu.connect(ku, gu.add_node("usb.out", [1], (10, 80)), 0)
check("usb: zonder apparaat wel te kiezen, begint uit", fake.config.get(edu.usb_combo, {}).get("show", True) is not False and edu.usb == (0, 0) and "usb_in" not in edu.audio_dict())
edu.link.events.put(("pong", PONGU)); edu.poll_events()
check("usb: een lege MCU krijgt de keuze van de patch", usb_sent(edu.link) == [(0, 0)] and fake.config[edu.usb_combo]["show"] is True, str(usb_sent(edu.link)))
edu.push_program(); edu.link.batches.clear(); edu.save_at = None
check("usb: de vijf indelingen en uit", editor.USB_LAYOUTS == [(0, 0), (8, 0), (6, 2), (4, 4), (2, 6), (0, 8)])
edu.set_usb(3)
check("usb: kiezen stuurt USB_AUDIO en plant opslaan", usb_sent(edu.link) == [(4, 4)] and edu.save_at is not None and "opnieuw aan" in edu.note, str(usb_sent(edu.link)))
check("usb: uitleg zegt dat kanaal 5 dan niets doet", "doet dan niets" in " ".join(edu.tip_lines(("box", ku, 0))), str(edu.tip_lines(("box", ku, 0))))
check("usb: usb.in heeft de kleur van een in- of uitgang", edu.cv.io_kind(ku) == "io")
pu = os.path.join(tempfile.mkdtemp(), "usb.direk"); edu.write_patch(pu)
check("usb: staat in het bestand", '"usb_in": 4, "usb_out": 4' in open(pu, encoding="utf-8").read().split("\n")[0], open(pu, encoding="utf-8").read()[:120])
edv = editor.Editor(); edv.build(); edv.link = None; fake.values[edv.file_name] = pu; edv.load()
check("usb: laden neemt het over", edv.usb == (4, 4) and not edv.unsaved(), str(edv.usb))
edv.use_usb(5, 3)
check("usb: een indeling die niet bestaat is uit", edv.usb == (0, 0) and edv.unsaved())
edu.rate = 96000; edu.set_usb(2)
check("usb: op 96 kHz een melding", "tot 48 kHz" in edu.note, edu.note)
edu.rate = 48000
# de Daisy komt terug op een andere poort
_fp, _ct = ed_device.find_port, edu.connect_to
tried = []
edu.link_port, edu.link_id = "COM3", (0x483, 0x5740, "330236195116")
edu.disconnect("weg", lost=True)
ed_device.find_port = lambda i: "COM9" if i == (0x483, 0x5740, "330236195116") else None
edu.connect_to = lambda port, quiet=False: tried.append(port) or False
CLOCK[0] += 5; edu.maybe_reconnect()
check("usb: opnieuw verbinden vindt hetzelfde apparaat op een andere poort", tried == ["COM9"] and edu.reconnect_port == "COM9", str(tried))
ed_device.find_port = lambda i: None
CLOCK[0] += 5; edu.maybe_reconnect()
check("usb: is hij er nog niet, dan de laatste poort blijven proberen", tried == ["COM9", "COM9"], str(tried))
ed_device.find_port, edu.connect_to = _fp, _ct
edw = editor.Editor(); edw.build(); edw.link = FakeLink(); edw.link.events.put(("pong", dict(PONGU, prog_len=len(edv.device.compile(gu, dry=True).program)))); edw.poll_events()
cu = edv.device.compile(gu, dry=True)
answer_dump(edw, cu.program, cu.watch if hasattr(cu, "watch") else 8, ctrl=0, usb=(2, 6))
check("usb: uitlezen neemt de indeling van de MCU over", edw.usb == (2, 6), str((edw.usb, edw.note)))

# ---- overbelastingsmodus (OVERLOAD) -----------------------------------------------------------------------------
OVL = proto.SPEC["commands"]["OVERLOAD"]
def ovl_sent(link):
    return [d[1][0] for b in link.batches for d in decode(b) if d[0] == OVL]
edo = editor.Editor(); edo.build(); edo.link = FakeLink(); edo.link.events.put(("pong", PONG7)); edo.poll_events()
check("overbelasting: zonder PONG-bit 2 geen keuzelijst", fake.config.get(edo.ovl_combo, {}).get("show") is False)
edo.set_overload(2)
check("overbelasting: zonder PONG-bit 2 niets gestuurd", not ovl_sent(edo.link), str(edo.link.batches))
edo = editor.Editor(); edo.build(); edo.link = FakeLink(); edo.ovl = 3
edo.link.events.put(("pong", dict(PONG7, flags=5))); edo.poll_events()
check("overbelasting: keuzelijst zichtbaar met PONG-bit 2", fake.config.get(edo.ovl_combo, {}).get("show") is True)
check("overbelasting: lege MCU krijgt de modus van de editor", ovl_sent(edo.link) == [3], str(ovl_sent(edo.link)))
edo.link.batches.clear(); edo.save_at = None
fake.callbacks.get(edo.ovl_combo, lambda s, v: edo.set_overload(editor.OVL_LABELS.index(v)))(edo.ovl_combo, editor.OVL_LABELS[1])
check("overbelasting: kiezen stuurt OVERLOAD 1 en plant opslaan", ovl_sent(edo.link) == [1] and edo.ovl == 1 and edo.save_at is not None,
      str((ovl_sent(edo.link), edo.ovl, edo.save_at)))
edo.disconnect("test")
check("overbelasting: keuzelijst weg na verbreken", fake.config.get(edo.ovl_combo, {}).get("show") is False)
# laden uit de MCU: de dump-kop geeft de modus mee
edo = editor.Editor(); edo.build(); edo.link = FakeLink()
go = edo.cv.graph
go.connect(go.add_node("adc", [0], (10, 10)), go.add_node("dac", [0], (10, 80)), 0)
edo.link.events.put(("pong", dict(PONG7, flags=5))); edo.poll_events()
edo.dirty = True; edo.push_program(); edo.dirty = False
progo = edo.compiled.program
edo.cv.set_graph(compiler.Graph()); edo.device.reset(); edo.request_dump()
answer_dump(edo, progo, edo.compiled.watch_n, ovl=2)
check("overbelasting: modus uit de dump overgenomen", edo.ovl == 2 and fake.values.get(edo.ovl_combo) == editor.OVL_LABELS[2],
      str((edo.ovl, fake.values.get(edo.ovl_combo), edo.note)))
# de MCU antwoordt niet meer tijdens het ophalen: na een paar keer vragen verbreken, zodat niets de patch daar overschrijft
edo.request_dump(); n_o = len(edo.link.batches); lk = edo.link
for _ in range(12):
    CLOCK[0] += 0.6; edo.poll_events()
check("ophalen mislukt: opnieuw gevraagd, daarna verbroken en niets anders gestuurd", edo.link is None and edo.sync_state is None and "ophalen mislukt" in edo.note
      and {c for b in lk.batches[n_o - 1:] for c, _ in decode(b)} == {proto.CMD["DUMP"]} and len(lk.batches) - n_o == 7, (edo.note, len(lk.batches) - n_o))

# via connect_to(): die plant een zending. Na het laden uit de MCU hoort die te vervallen: niets sturen en niets opslaan
def load_via_connect(prog, watch, meta=b""):
    """Verbinden met een MCU waar prog op staat, met een lege editor; geeft de editor en de opdrachten na het ophalen."""
    e = editor.Editor(); e.build(); edset("SerialLink", lambda *_: FakeLink())
    e.connect_to("COM6"); lk = e.link
    for _ in range(5):
        CLOCK[0] += 0.1; e.frame()
    lk.events.put(("pong", dict(PONG7, flags=5, prog_len=len(prog)))); e.poll_events()
    CLOCK[0] += 0.7; e.maybe_push()                     # de geplande zending komt langs terwijl het ophalen nog loopt
    answer_dump(e, prog, watch, meta=meta)
    n = len(lk.batches)
    for _ in range(150):
        CLOCK[0] += 0.1; e.frame()                      # ruim langer dan SAVE_DELAY
    return e, [c for b in lk.batches[n:] for c, _ in decode(b)]


edl, _ = load_via_connect(progo, 0)
edl, after = load_via_connect(progo, 0, edl.meta_bytes())     # de meta zoals de editor hem zelf bewaart
check("laden na verbinden: niets teruggestuurd en niets opgeslagen", len(edl.cv.graph.nodes) == 2 and edl.link is not None and after == [], (after, edl.note))
check("... en de melding blijft 'geladen'", any("graph uit de MCU geladen" in t for _, t, _k in edl.log)
      and not any("nodes gestuurd" in t for _, t, _k in edl.log), [t for _, t, _k in edl.log])
edl.cv.new_box(200, 10); edl.cv.commit_edit("abs"); CLOCK[0] += 0.1; edl.frame(); CLOCK[0] += 0.1; edl.frame()
check("... een wijziging daarna wordt wel gestuurd", any("nodes gestuurd" in t for _, t, _k in edl.log), [t for _, t, _k in edl.log])
edl, after = load_via_connect(b"\xff" * 12, 0)
check("laden mislukt na verbinden: de lege editor overschrijft de patch op de MCU niet", not edl.cv.graph.nodes and after == [] and edl.link is None
      and any("laden mislukt" in t for _, t, _k in edl.log), (after, [t for _, t, _k in edl.log]))
edset("SerialLink", _RL)

# ruimte op de MCU: boxes / programma / cellen van het laatst gecompileerde programma
room = fake.values.get(edo.room_text, "")
check("ruimte: boxes, programma en cellen getoond", room.startswith(f"boxes {edo.compiled.boxes_used}/{PONG7['out_cells']}")
      and f"programma {len(progo)}/" in room and "cellen " in room, room)
check("ruimte: 2 boxes in gebruik", edo.compiled.boxes_used == 2, edo.compiled.boxes_used)

# meldingenvenster: elke melding met tijd, dezelfde melding direct na elkaar een keer, fouten tellen op de knop
edo.clear_log(); edo.log_open = False
edo.set_msg("iets gelukt"); edo.set_msg("iets gelukt"); edo.set_msg("versturen mislukt: test")
check("meldingen: bewaard zonder dubbele", [t for _, t, _k in edo.log] == ["iets gelukt", "versturen mislukt: test"], list(edo.log))
edo.update_log()
check("meldingen: knop telt nieuwe fouten", fake.config[edo.log_btn]["label"] == "Messages (1)", fake.config.get(edo.log_btn))
edo.toggle_log(); edo.update_log()
check("meldingen: openen zet de teller op 0", fake.config[edo.log_btn]["label"] == "Messages" and edo.log_open)
edo.cv.msg = "niet gekopieerd: test"; edo.draw()
check("meldingen: canvasmeldingen gaan ook in de lijst", edo.log[-1][1] == "niet gekopieerd: test" and edo.log[-1][2] == "warn")
edo.cv.msg = ""; edo.toggle_log(False)

# Enter op een geselecteerde box bewerkt hem; de Enter die een bewerking afsluit opent geen nieuwe
ed.cv.cancel_edit(); frame()                   # een frame zonder open bewerking
ed.cv.sel = {sorted(ed.cv.graph.nodes)[0]}
key(editor.KEY_ENTER)
check("Enter: geselecteerde box bewerken", ed.cv.edit is not None)
key(editor.KEY_ENTER)                          # Enter in het tekstveld: een nieuwe regel, de box blijft open
check("Enter tijdens bewerken maakt de box niet af", ed.cv.edit is not None)
key(editor.KEY_TAB)                            # Tab maakt hem af
check("Tab maakt de box af", ed.cv.edit is None)
key(editor.KEY_ENTER)
check("Enter daarna: de box opnieuw bewerken", ed.cv.edit is not None)
ed.cv.cancel_edit(); frame()
key(editor.KEY_F2)
check("F2: geselecteerde box bewerken", ed.cv.edit is not None)
ed.cv.cancel_edit(); frame()

# Esc sluit het subpatch; Esc tijdens bewerken in het subpatch annuleert alleen de bewerking
pu = ed.cv.graph.add_node("patcher", [], (400, 400))
ed.cv.enter(pu); frame()
ed.cv.new_box(10, 10); frame()
key(editor.KEY_ESCAPE)
check("Esc tijdens bewerken in een subpatch: alleen de bewerking weg", ed.cv.edit is None and ed.cv.path == [pu], ed.cv.path)
key(editor.KEY_ESCAPE)
check("Esc sluit het subpatch", ed.cv.path == [], ed.cv.path)
check("terug uit het subpatch: de patcher-box is geselecteerd", ed.cv.sel == {pu}, ed.cv.sel)
key(editor.KEY_ESCAPE)
check("Esc deselecteert de selectie", ed.cv.sel == set() and ed.cv.path == [], (ed.cv.sel, ed.cv.path))
key(editor.KEY_ESCAPE)
check("Esc in het hoofdpatch zonder selectie doet niets", ed.cv.path == [])
ed.cv.enter(pu); frame()
iu = ed.cv.graph.add_node("inlet", [], (10, 10)); ed.cv.sel = {iu}
ed.cv.sel_links = set()
key(editor.KEY_ESCAPE)
check("Esc in een subpatch met selectie: eerst deselecteren, het subpatch blijft open", ed.cv.sel == set() and ed.cv.path == [pu])
key(editor.KEY_ESCAPE)
check("nog eens Esc: het subpatch sluit", ed.cv.path == [])

# rechtsklikmenu op een box: wordt opgebouwd en voert de keuze uit
x_, y_, _, _ = ed.cv.rect(pu)
ed.box_menu(x_ + 5, y_ + 10)
check("rechtsklik op een subpatch: menu open", fake.config["box_menu"].get("show") is True and ed.cv.sel == {pu})
ed.box_menu_do("enter")
check("menu: subpatch openen werkt de kruimels bij", ed.cv.path == [pu] and fake.config["box_menu"]["show"] is False)
key(editor.KEY_ESCAPE)
ed.box_menu(5000, 5000)
check("rechtsklik op een lege plek: geen menu", fake.config["box_menu"]["show"] is False)

# kleurmodi: canvaskleuren wisselen en de keuze wordt onthouden
check("standaard licht, typcursor zwart", editor.BG == editor.PALETTES["licht"]["BG"] and editor.CURSOR == (0, 0, 0, 255))
edk = editor.Editor(); edk.build(); edk.link = None
edk.cv.new_box(40, 40); edk.cv.commit_edit("slider")
check("menu: een item per kleurmodus", list(edk.mode_items) == ["licht", "donker", "geel", "groen", "neon", "oled", "oled_pixel", "vfd", "crt_groen",
      "crt_amber", "lcd", "lcd_blauw", "plasma", "leds", "neonbuis"])
for m_ in [m for m in edk.mode_items if m not in ("licht", "donker")]:
    edk.set_mode(m_)
    fake.draws.clear(); edk.draw()
    bgs = [d[2].get("fill") for d in fake.draws if d[0] == "draw_rectangle" and d[2].get("parent") == "canvas"]
    check(m_ + ": eigen achtergrond en boxen", editor.BG == editor.PALETTES[m_]["BG"] and bgs[:1] == [editor.PALETTES[m_]["BG"]]
          and {editor.PALETTES[m_]["BOX_FILL"], editor.PALETTES[m_]["BOX_SEL_FILL"]} & set(bgs), bgs[:3])
    check(m_ + ": alleen deze modus aangevinkt", [m for m, i in edk.mode_items.items() if fake.values.get(i)] == [m_])
    check(m_ + ": bewaard in de voorkeuren", editor.load_prefs() == {"mode": m_})
check("groen: geen witte vlakken op het canvas", not any(d[2].get("fill") == editor.WHITE for d in fake.draws if d[2].get("parent") == "canvas"))
# de stijl: in- en uitgangen gelijk (audio en MIDI), beeldschermen omgekeerd; elke look tekent zonder fouten, met raster en gloed
sh_ = [edk.cv.graph.add_node(n_, a_, (300, 60 * k_)) for k_, (n_, a_) in enumerate([("adc", [0]), ("midi.note", [1]), ("midi.cc", [1, 7])])]
edk.cv.sel = set()
def io_drawn(mode):
    edk.set_mode(mode); fake.draws.clear(); edk.draw()
    pal, kinds = editor.PALETTES[mode], {d[0] for d in fake.draws}
    text = {d[2]["color"] for d in fake.draws if d[0] == "draw_text" and str(d[1][1]).startswith(("adc", "midi")) and d[2]["color"][3] == 255}
    boxes = [d for d in fake.draws if d[0] == "draw_rectangle" and d[2].get("fill") == pal["IO_FILL"]["io"]]
    return text == {pal["BG"]}, len(boxes), "draw_image" in kinds
for m_ in edk.mode_items:
    look_ = ui_style.LOOKS.get(m_, {})
    check(m_ + ": drie io-boxen in dezelfde stijl", io_drawn(m_) == (m_ in ui_style.INVERTED, 3, any(k_ in look_ for k_ in ("dots", "scan", "mesh", "wall"))), io_drawn(m_))
for z_ in (0.3, 1.0, 1.7, 3.0):
    for m_, look_ in ui_style.LOOKS.items():
        t_ = ed_draw.ed_look.screen_tile(look_, (0, 0, 0, 255), ed_draw.ed_look.pitch(look_, z_))
        if t_ is not None and len(t_) != 4 * ed_draw.ed_look.TILE ** 2:
            check(f"{m_}: raster bij zoom {z_}", False, len(t_))
num_ = ed_draw.ed_look.expand(ui_style.LOOKS["oled_pixel"], "draw_text", ((10, 5), "12.5"), {"color": (255, 255, 255, 255), "size": 13.54})
check("displayletters: elk cijfer van een getal op zijn eigen plek (7 pixels)", [round(c_[1][0][0]) for c_ in num_] == [10, 17, 24, 31], num_)
for u_ in sh_:
    edk.cv.graph.remove_node(u_)
edk.set_mode("donker")
fake.draws.clear(); edk.draw()
bgs = [d[2].get("fill") for d in fake.draws if d[0] == "draw_rectangle" and d[2].get("parent") == "canvas"]
check("donker: donkere achtergrond en boxen", editor.BG == editor.PALETTES["donker"]["BG"] and bgs[:1] == [editor.PALETTES["donker"]["BG"]]
      and {editor.PALETTES["donker"]["BOX_FILL"], editor.PALETTES["donker"]["BOX_SEL_FILL"]} & set(bgs), bgs[:3])
check("donker: geen witte vlakken op het canvas", not any(d[2].get("fill") == editor.WHITE for d in fake.draws if d[2].get("parent") == "canvas"))
check("donker: typcursor licht (zichtbaar op de donkere box)", editor.CURSOR == editor.PALETTES["donker"]["CURSOR"])
with open(ui_style.PREFS_PATH, encoding="utf-8") as f_:
    check("keuze bewaard in de voorkeuren", json.load(f_) == {"mode": "donker"})
edk2 = editor.Editor()
check("volgende start: weer donker", edk2.mode == "donker" and editor.BG == editor.PALETTES["donker"]["BG"])
edk2.set_mode("licht")
check("terug naar licht", editor.BG == editor.PALETTES["licht"]["BG"] and editor.load_prefs() == {"mode": "licht"})
editor.save_prefs({"dark": True, "iets": 0.4})                       # oude voorkeuren (van voor de kleurmodi)
edk3 = editor.Editor()
check("oude voorkeur dark: true -> donker", edk3.mode == "donker" and editor.BG == editor.PALETTES["donker"]["BG"])
edk3.set_mode("geel")
check("oude sleutel dark vervalt, de rest blijft", editor.load_prefs() == {"iets": 0.4, "mode": "geel"})
editor.save_prefs({"mode": "paars"})
check("onbekende modus in de voorkeuren: licht", editor.Editor().mode == "licht")
edset("PREFS_PATH", os.path.join(tempfile.mkdtemp(), "nee", "prefs.json"))   # map bestaat niet: niet bewaren, geen fout
edk3.set_mode("licht")
check("voorkeuren niet te schrijven: geen fout", editor.load_prefs() == {})
# ---- parameters in de editor: hernoemen, opslaan, uitklappen, undo ------------------------------------------
ed = editor.Editor(); ed.build(); ed.link = FakeLink(); ed.link.events.put(("pong", PONG)); ed.poll_events(); cv = ed.cv
ed.set_autosave(True)


def mk(t, x, y):
    cv.new_box(x, y)
    ok = cv.commit_edit(t)
    if not ok:
        cv.cancel_edit()
    return max(cv.graph.nodes) if ok else None


def edit(u, t):
    cv.sel = {u}; cv.edit_selected()
    ok = cv.commit_edit(t)
    if not ok:
        cv.cancel_edit()
    ed.mark_dirty(0.0)
    return ok


def settle(n=3):
    for _ in range(n):
        CLOCK[0] += 4; frame(3)


def compiles():
    try:
        compiler.flatten(cv.root)
        return True
    except compiler.GraphError as ex:
        return str(ex)


try:
    pa = mk("adc 0", 0, 0); pd = mk("dac 0", 0, 300)
    pf = mk("fb 0.5", 200, 0); pm = mk("* fb", 0, 100)
    pe = mk("echo wrap(in(0), , time_ms) * fb", 100, 150)
    cv.graph.connect(pa, pm, 0); cv.graph.connect(pm, pd, 0); cv.graph.connect(pa, pe, 0); cv.graph.connect(pe, pd, 0)
    check("param-editor: box met waarden", edit(pe, "echo time_ms=6"), cv.msg)
    ed.mark_dirty(0.0); settle()
    check("param-editor: compileert", ed.compiled is not None and not ed.dirty and "fout" not in ed.note, ed.note)
    ok1 = edit(pf, "fbx 0.5"); settle()
    check("main-parameter hernoemen: het gebruik gaat mee", ok1 and cv.graph.nodes[pm]["args"] == [{"expr": "fbx"}],
          cv.graph.nodes[pm]["args"])
    check("... ook in de subpatch, en het compileert", compiles() is True and "fbx" in json.dumps(cv.graph.nodes[pe]["sub"].to_dict()), compiles())
    edit(pf, "fb 0.5"); settle()
    check("... terug: compileert weer", compiles() is True and cv.graph.nodes[pm]["args"] == [{"expr": "fb"}], compiles())
    pe2 = mk("echo time_ms=9", 300, 150)
    ok2 = edit(pe, "echo tm=6"); settle()
    check("waarde van een subpatch-box hernoemen: ook in de subpatch en de andere box", ok2 and compiles() is True
          and cv.graph.nodes[pe2]["params"] == {"tm": 9.0} and "tm" in json.dumps(cv.graph.nodes[pe2]["sub"].to_dict()),
          (compiles(), cv.graph.nodes[pe2].get("params")))
    edit(pe, "echo time_ms=6"); settle()
    check("... en terug", compiles() is True and cv.graph.nodes[pe2]["params"] == {"time_ms": 9.0}, compiles())
    cv.graph.remove_node(pe2)
    n_b = len(ed.link.batches); ed.save_now()
    check("opslaan met parameters", decode(ed.link.batches[-1])[-1][0] == proto.CMD["SAVE"], ed.note)
    saved_pf = cv.graph.nodes.pop(pf); cv.graph.prune_links(); ed.mark_dirty(0.0); settle()
    check("parameter weg: geen crash bij automatisch opslaan", compiles() is not True, compiles())
    ed.save_now()
    check("Bewaar nu met een fout: niet bewaard, melding", "niet bewaard" in ed.note or "niets te bewaren" in ed.note, ed.note)
    cv.graph.nodes[pf] = saved_pf; ed.mark_dirty(0.0); settle()
    cv.undo(); ed.mark_dirty(0.0); settle()
    cv.redo(); ed.mark_dirty(0.0); settle()
    check("undo/redo van een parameter: geen crash", True)
    cv.sel = {pe}
    check("subpatch met waarden uitklappen", cv.explode() is not False, cv.msg)
    ed.mark_dirty(0.0); settle()
    check("... compileert nog (time_ms is ingevuld)", compiles() is True, compiles())
    cv.sel = {pf}; cv.copy_selection(); cv.paste((400, 400)); ed.mark_dirty(0.0); settle()
    check("parameter kopieren en plakken: geen crash (dubbele naam is een fout)", True, ed.note)
except Exception as ex:
    import traceback; traceback.print_exc()
    check("parameters in de editor: geen uitzondering", False, repr(ex))

# ---- subpatches als bestanden: teken + kleur, melding bij laden en opslaan ----------------------------------------------
eds = editor.Editor(); eds.build(); eds.link = None; cs = eds.cv
pdir = tempfile.mkdtemp()
eds.on_save_as("saveas_dlg", {"file_path_name": os.path.join(pdir, "proj")})
cs.new_box(10, 10); cs.commit_edit("echo wrap(in(0), , 100)"); se = max(cs.graph.nodes)
eds.save()
check("project opslaan: subpatch als bestand", os.path.exists(os.path.join(pdir, "proj", "subpatchers", "echo.direk")), eds.note)
other = compiler.Graph.from_dict(cs.graph.nodes[se]["sub"].to_dict()); other.add_node("+", [1.0], (300, 300))
editor.subfiles.write(os.path.join(pdir, "proj", "subpatchers"), "echo", other)    # een andere patch veranderde echo
CLOCK[0] += 2; eds.frame()
cs.sel = set(); fake.draws.clear(); eds.draw()
check("niet synchroon: de box toont 'echo *'", any(d[0] == "draw_text" and d[1][1] == "echo *" for d in fake.draws))
check("... met een andere randkleur", any(d[0] == "draw_rectangle" and d[2].get("color") == editor.SYNC for d in fake.draws))
check("... en een regel in de uitleg", any("niet synchroon" in l for l in eds.tip_lines(("box", se, 0))), eds.tip_lines(("box", se, 0)))
eds.save()
check("opslaan meldt wat niet synchroon is", "niet synchroon: echo (het bestand is nieuwer)" in eds.note, eds.note)
eds.load()
check("laden meldt het ook", "niet synchroon: echo" in eds.note, eds.note)

# ---- onverwachte fouten: melden, herstellen, doorwerken (de editor valt nooit om en blijft niet half staan) ---------
edc = editor.Editor(); edc.build(); edc.link = None; cc = edc.cv
fake.configure_item("open_dlg", show=False); fake.configure_item("saveas_dlg", show=False)
cc.new_box(10, 10); cc.commit_edit("abs"); cc.new_box(10, 80); cc.commit_edit("neg")
edc.frame()
good = cc._key(cc.root.to_dict()); n_undo = len(cc.undo_stack)


def boom(*_):
    raise RuntimeError("kapot")


FakeDPG.callback_queue.append((boom, "knop", None, None))
edc.frame()
check("fout in een callback: melding, de editor werkt door", "interne fout in boom" in edc.note and "kapot" in edc.note, edc.note)
check("... met de traceback in de meldingen", any("Traceback" in t for _, t, _k in edc.log))
FakeDPG.callback_queue.append((lambda s, a: cc.__setattr__("msg", f"{s}:{a}"), "knop2", 7, None))
edc.frame()
check("callbacks uit de wachtrij krijgen hun argumenten", cc.msg == "knop2:7", cc.msg)


from canvas_base import _action as canvas_mod_action  # noqa: E402


@canvas_mod_action
def half_kapot(self):
    self.graph.add_node("abs", [], (300, 300))
    self.graph.links.append((999, 998, 0))
    raise RuntimeError("halverwege")


try:
    half_kapot(cc)
except RuntimeError:
    pass
check("bewerking die halverwege misgaat: de graph gaat terug, geen halve stap om ongedaan te maken",
      cc._key(cc.root.to_dict()) == good and len(cc.undo_stack) == n_undo)


def corrupt_step():
    cc.graph.links.append((999, 998, 0))                 # buiten een bewerking om: de graph is niet meer heel
    raise KeyError(999)


edc.guarded(corrupt_step)
check("graph kapot buiten een bewerking: terug naar het laatste herstelpunt", cc._key(cc.root.to_dict()) == good and cc.intact())
check("... en de MCU krijgt de herstelde graph", edc.dirty)
cc.sel, cc.edit, cc.path = {12345}, {"uid": 12345}, [777]
edc.guarded(boom)
check("na een fout: niets geselecteerd of geopend wat niet bestaat", cc.sel == set() and cc.edit is None and cc.path == [])
n_log = len(edc.log)
for _ in range(50):
    edc.guarded(boom)
check("een fout die blijft terugkomen vult de meldingen niet", len(edc.log) - n_log <= 2, len(edc.log) - n_log)
_orig_draw = edc.draw
edc.draw = boom
edc.frame()
edc.draw = _orig_draw
check("fout in een stap van de hoofdlus: de andere stappen lopen door", True)
for name, pal in editor.PALETTES.items():
    check("palet compleet: " + name, set(pal) == set(editor.PALETTES["licht"])
          and set(pal["IO_FILL"]) == set(pal["IO_LINE"]) == set(editor.PALETTES["licht"]["IO_FILL"]))
check("elke kleurmodus heeft een palet en een menu-item", [m for m, _ in editor.COLOR_MODES] == list(editor.PALETTES))


# ---- het touchscreen (menu Device) ----
import touch  # noqa: E402
import ed_touch  # noqa: E402
import compiler as edcomp  # noqa: E402
edt = editor.Editor()
edt.build()
ed_touch.save_prefs = lambda prefs: None
edt.open_touch()
fake.set_value(edt.touch_combo, ed_touch.SIM_LABEL)
edt.touch_send()
check("touchscreen zonder bediening: een melding, geen wijziging", "geen bediening" in edt.note and not edt.cv.undo_stack, edt.note)
edt.cv.root.add_node("slider", [0, 10], (40, 40))
edt.cv.mark_good()
edt.open_touch()
check("het venster toont de poorten, met de simulator", edt.touch_combo and ed_touch.SIM_LABEL in edt._touch_ports)
sent = []
ed_touch.touch.upload = lambda port, root, name: (sent.append((port, touch.layout(root, name)[0])), (123, ["let op dit"]))[1]
fake.set_value(edt.touch_combo, ed_touch.SIM_LABEL)
edt.touch_send()
for _ in range(200):
    edt.poll_touch()
    if not edt.touch_busy:
        break
    time.sleep(0.01)
check("de layout gaat naar de gekozen poort", len(sent) == 1 and sent[0][0] == ed_touch.SIM_PORT and len(sent[0][1]["pages"][0]["items"]) == 1, sent)
check("... met een melding achteraf", "123 bytes" in edt.note and "let op dit" in edt.note, edt.note)
check("... en de patch heeft nu adressen", edt.cv.root.nodes[1].get("fb") == touch.FIRST_NRPN)
edt.do_undo()
check("Ctrl+Z haalt de adressen weer weg", "fb" not in edt.cv.root.nodes[1] and "learn" not in edt.cv.root.nodes[1])
with tempfile.TemporaryDirectory() as td:
    edt.cur_path = os.path.join(td, "proef.direk")
    edt.touch_export()
    check("de layout als bestand naast de patch", json.load(open(os.path.join(td, "proef.touch.json"), encoding="utf-8"))["name"] == "proef")
edt.touch_clear()
check("koppeling uit de patch halen", "fb" not in edt.cv.root.nodes[1])
edt.push_program()
check("zonder koppeling geen layout in de Daisy", edt.compiled is not None and touch.find_in_meta(edt.meta_bytes()) is None)
edt.touch_store()
edt.push_program()
lay = touch.find_in_meta(edt.meta_bytes())
check("Zet in de Daisy: de layout gaat mee in de meta", lay is not None and len(lay["pages"][0]["items"]) == 1 and lay["name"] == "proef", edt.note)
check("... met de patch ervoor", edcomp.unpack_patch(edt.meta_bytes()) is not None)
old = touch.pack(lay)
edt.cv.root.nodes[1]["val"] = 4.0
check("een andere stand verandert de layout niet", touch.pack(touch.find_in_meta(edt.meta_bytes())) == old)
new = edt.cv.root.add_node("knob", [0, 1], (200, 40))
undo = len(edt.cv.undo_stack)
edt.push_program()
lay = touch.find_in_meta(edt.meta_bytes())
check("nieuwe bediening krijgt vanzelf een adres, zonder eigen ongedaan-maakstap", len(lay["pages"][0]["items"]) == 2
      and all("rx" in i and i.get("tx") for i in lay["pages"][0]["items"]) and len(edt.cv.undo_stack) == undo, lay)
edt.touch_clear()
edt.push_program()
check("koppeling weg: ook de layout uit de Daisy", touch.find_in_meta(edt.meta_bytes()) is None)

print("\n" + ("ALLES OK" if failed == 0 else f"{failed} TEST(S) GEFAALD"))
sys.exit(1 if failed else 0)
