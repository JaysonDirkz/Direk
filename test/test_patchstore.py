"""Compiler-tests zonder C++-harnas: nodes met meerdere uitgangen (midi.in) en de complete patch in de meta-ruimte
(bewaren in en terughalen uit de Daisy). Draaien: python3 test/test_patchstore.py

De MCU wordt hier nagebootst met wat de compiler zelf stuurt (programma, celwaarden, meta), dus dit test de PC-kant:
dat adopt + recall precies dezelfde patch en hetzelfde programma teruggeven. De firmware zelf test test_daisy.py.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))

import protocol as proto  # noqa: E402
from compiler import (Device, Graph, GraphError, TYPES, flatten, n_outlets_of, pack_patch, patch_offset,  # noqa: E402
                      unpack_patch, walk_fids, PATCH_OFF)

failed = 0


def check(name, cond, info=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {info}"))
    if not cond:
        failed += 1


D = proto.SPEC["limits"]
PONG = {"version": proto.SPEC["protocol_version"], "cells": D["cells"], "out_cells": D["out_cells"], "prog_bytes": D["prog_bytes"], "meta_bytes": D["meta_bytes"],
        "supported": {n["id"] for n in proto.SPEC["nodes"] if "pc" not in n["targets"]}}


def daisy():
    d = Device()
    d.configure(PONG)
    return d


def name_of(n):
    return TYPES[n["type"]]["name"]


def mcu_image(g, c, dev, with_patch=True, earlier=()):
    """Wat er na het sturen en bewaren op de MCU staat: celwaarden (alle MEM_WRITEs, ook van eerdere compilaties) en meta
    (posities, mc-tabel, patch)."""
    cells = [0.0] * dev.cells
    for cc in list(earlier) + [c]:
        for a, r in cc.writes:
            cells[a] = r
    meta = bytearray(dev.meta_bytes)
    for u, cell in c.out_cell.items():
        if u in g.nodes:
            x, y = g.nodes[u]["pos"]
            meta[2 * cell], meta[2 * cell + 1] = max(1, round(x / 16)), max(1, round(y / 16))
    if with_patch:
        pk = pack_patch(g, c, dev._s.bufs, {"file": "test.json"})
        meta[PATCH_OFF:PATCH_OFF + len(pk)] = pk
    return cells, bytes(meta)


# ---- 1. midi.in: vier uitgangen, elk een eigen cel ------------------------------------------------------------
g = Graph()
mi = g.add_node("midi.in", [], (20, 20))
check("midi.in heeft 4 uitgangen en geen ingangen", n_outlets_of(g.nodes[mi], TYPES[g.nodes[mi]["type"]]) == 4 and TYPES[g.nodes[mi]["type"]]["inputs"] == [])
eq = g.add_node("==", [176], (20, 80)); g.connect(mi, eq, 0, 0)               # status == CC op kanaal 1
ml = g.add_node("*", [], (20, 140)); g.connect(eq, ml, 0); g.connect(mi, ml, 1, 2)
sh = g.add_node("sah", [], (20, 200)); g.connect(mi, sh, 0, 3); g.connect(ml, sh, 1)
cb = g.add_node("mc.combine", [2], (200, 80)); g.connect(mi, cb, 0, 1); g.connect(mi, cb, 1, 2)
dc = g.add_node("mc.dac", [0, 1], (200, 140)); g.connect(cb, dc, 0)
try:
    g.connect(mi, eq, 1, 4)
    bad = False
except GraphError:
    bad = True
check("uitgang 5 bestaat niet", bad)
dev = daisy()
c = dev.compile(g)
cl = c.chan[mi]
check("midi.in krijgt 4 aaneengesloten cellen", cl == list(range(cl[0], cl[0] + 4)), cl)
prog = c.program
k = prog.index(TYPES[g.nodes[mi]["type"]]["id"])
check("instructie [op][dst], 2 bytes", prog[k + 1] == cl[0] and k + 2 <= len(prog))
check("dst + 4 past in de boxcellen", cl[-1] < dev.out_cells)


def ins_of(uid):
    off = next(o for o, u in c.offsets.items() if u == uid)
    return prog[off:off + 13]


def cell_at(b, k):
    """k-de celadres (u16) van een instructie: 0 = dst, 1.. = toestand/ingangen (na de ob-byte)."""
    o = 1 if k == 0 else 2 + 2 * k
    return b[o] | (b[o + 1] << 8)


def src_at(b, k):
    """Wat ingang k leest: een cel, of ("tmp", id) bij blokuitvoering (adres 0xFF00 + id)."""
    a = cell_at(b, k)
    return a if a < 0xFF00 else ("tmp", a - 0xFF00)


mi_ob = prog[k + 3] & 0x7F                       # midi.in per blok: uitgang j in tijdelijke buffer ob + j


def mi_out(j):
    return ("tmp", mi_ob + j) if mi_ob != 0x7F else cl[j]


check("== leest uitgang 1 (status)", src_at(ins_of(eq), 1) == mi_out(0), ins_of(eq).hex())
check("* leest uitgang 3 (d2)", src_at(ins_of(ml), 2) == mi_out(2), ins_of(ml).hex())
check("sah leest uitgang 4 (nieuw)", src_at(ins_of(sh), 2) == mi_out(3), ins_of(sh).hex())
dac_ins = [prog[o:o + 6] for o, u in c.offsets.items() if u == dc]
check("mc.combine van uitgang 2 en 3 -> mc.dac leest d1 en d2", [src_at(x, 1) for x in dac_ins] == [mi_out(1), mi_out(2)], [x.hex() for x in dac_ins])

# adopt zonder patch (plat): de uitgangsnummers komen terug uit de cellen
cells, meta = mcu_image(g, c, dev, with_patch=False)
dev2 = daisy()
g2 = dev2.adopt(len(prog), c.watch_n, prog, cells, meta)
mi2 = next(u for u, n in g2.nodes.items() if name_of(n) == "midi.in")
outs = sorted((name_of(g2.nodes[d]), slot, g2.outlet_of((s, d, slot))) for s, d, slot in g2.links if s == mi2)
check("adopt: draden uit midi.in met de juiste uitgang", ("*", 1, 2) in outs and ("==", 0, 0) in outs and ("sah", 0, 3) in outs, outs)
c2 = dev2.compile(g2, dry=True)
check("adopt -> zelfde programma, niets te schrijven", c2.program == prog and c2.writes == [], (c2.program.hex(), prog.hex(), c2.writes))
# een midi.in later toevoegen naast andere boxes: de 4 cellen worden aaneengesloten gezocht
g3 = Graph()
for i in range(3):
    g3.add_node("abs", [], (0, 30 * i))
dev3 = daisy(); dev3.compile(g3)
g3.remove_node(2)
m3 = g3.add_node("midi.in", [], (0, 100))
c3 = dev3.compile(g3)
check("gat van 1 cel wordt overgeslagen voor midi.in", c3.chan[m3] == list(range(c3.chan[m3][0], c3.chan[m3][0] + 4)) and c3.chan[m3][0] != 1, c3.chan[m3])

# ---- 2. complete patch in de meta-ruimte -----------------------------------------------------------------
check("patch-ruimte alleen bij grote meta", patch_offset(D["meta_bytes"]) == PATCH_OFF and patch_offset(255) is None)


def sample():
    g = Graph()
    a = g.add_node("adc", [0], (10, 10))
    k = g.add_node("const", [0.75], (300, 10))                    # nergens op aangesloten: staat niet in het programma
    p = g.add_node("patcher", ["versterker"], (10, 80)); sg = g.nodes[p]["sub"]
    i_ = sg.add_node("inlet", pos=(0, 0)); sl = sg.add_node("slider", [0, 2], (0, 40)); m_ = sg.add_node("*", [], (0, 160))
    sg.nodes[sl]["val"] = 1.5; sg.nodes[sl]["w"] = 70.0
    q = sg.add_node("patcher", ["binnen"], (100, 160)); qg = sg.nodes[q]["sub"]     # genest subpatch
    qi = qg.add_node("inlet", pos=(0, 0)); qs = qg.add_node("slide", [100, 100], (0, 50)); qo = qg.add_node("outlet", pos=(0, 120))
    qg.connect(qi, qs, 0); qg.connect(qs, qo, 0)
    o_ = sg.add_node("outlet", pos=(0, 220))
    sg.connect(i_, m_, 0); sg.connect(sl, m_, 1); sg.connect(m_, q, 0); sg.connect(q, o_, 0)
    bf = g.add_node("buffer", ["lus", 4800], (200, 200)); wr = g.add_node("write", ["lus"], (200, 260))
    g.connect(a, wr, 1)
    cc = g.add_node("midi.cc", [2, 74], (300, 80)); g.nodes[cc]["learn"] = {"kind": "cc", "ch": 2, "num": 74}
    d0 = g.add_node("dac", [0], (10, 300)); g.connect(a, p, 0); g.connect(p, d0, 0)
    return g, {"patcher": p, "const": k, "slider": (p, sl), "buffer": bf, "cc": cc}


g, ids = sample()
dev = daisy()
c0 = dev.compile(g)
c = dev.compile(g)                                                   # tweede keer: indeling stabiel, niets meer te schrijven
check("tweede compilatie: niets te schrijven", c.writes == [] and c.program == c0.program)
cells, meta = mcu_image(g, c, dev, earlier=[c0])
rec = unpack_patch(meta)
check("pack/unpack: patch en bestandsnaam", rec is not None and rec["file"] == "test.json" and rec["patch"] == g.to_dict())
check("ingepakt klein genoeg (zlib)", len(pack_patch(g, c, dev._s.bufs)) < 1500, len(pack_patch(g, c, dev._s.bufs)))
# NGP2: de patch is Pd-tekst tot de NUL, leesbaar voor elke editor; daarna de boekhouding (uid's, cellen) van deze editor
import json as _json, struct as _struct, zlib as _zlib  # noqa: E401,E402
from patchpack import OLD_MAGIC, PATCH_OFF  # noqa: E402
from pdfile import pd_to_dict  # noqa: E402
_pk = pack_patch(g, c, dev._s.bufs)
_text = _zlib.decompress(_pk[8:]).partition(b"\0")[0].decode("utf-8")
check("NGP2: Pd-tekst voor de NUL", _pk[:4] == b"NGP2" and _text.startswith("#N canvas") and len(pd_to_dict(_text)["nodes"]) == len(g.nodes), _pk[:4])
_old = _zlib.compress(_json.dumps({"v": 1, "patch": g.to_dict(), "cells": {str(f): list(cl) for f, cl in c.chan.items()}, "bufs": {}}).encode(), 9)
_meta = bytearray(len(meta)); _meta[PATCH_OFF:PATCH_OFF + 8 + len(_old)] = OLD_MAGIC + _struct.pack("<I", len(_old)) + _old
check("NGP1 (van voor .pd) is nog te lezen", (unpack_patch(bytes(_meta)) or {}).get("patch") == g.to_dict())
_bad = bytearray(meta); _bad[PATCH_OFF + 4:PATCH_OFF + 8] = _struct.pack("<I", 10 ** 6)
check("kapotte lengte: geen patch", unpack_patch(bytes(_bad)) is None)
# de MCU-stand van de slider wijkt af van het patchbestand (na het bewaren nog geschoven): de MCU telt
sl_fid = next(f for f, n in walk_fids(g) if name_of(n) == "slider")
cells[c.out_cell[sl_fid]] = 0.5
dev2 = daisy()
flat = dev2.adopt(len(c.program), c.watch_n, c.program, cells, meta)
g2 = dev2.recall(rec, c.program, cells)
check("recall: patcher met naam", g2.nodes[ids["patcher"]]["args"] == ["versterker"])
sub2 = g2.nodes[ids["patcher"]]["sub"]
check("recall: genest subpatch met naam", any(n["args"] == ["binnen"] for n in sub2.nodes.values() if name_of(n) == "patcher"))
check("recall: boxformaat in het subpatch", sub2.nodes[ids["slider"][1]].get("w") == 70.0)
check("recall: sliderstand van de MCU", sub2.nodes[ids["slider"][1]].get("val") == 0.5, sub2.nodes[ids["slider"][1]].get("val"))
check("recall: losse const-box komt terug (zat niet in het programma)", name_of(g2.nodes[ids["const"]]) == "const" and g2.nodes[ids["const"]]["args"] == [0.75])
check("recall: buffernaam blijft 'lus' (plat zou b0 zijn)", g2.nodes[ids["buffer"]]["args"][0] == "lus" and any(n["args"][:1] == ["b0"] for n in flat.nodes.values() if name_of(n) == "buffer"))
check("recall: MIDI-learn-markering", g2.nodes[ids["cc"]].get("learn") == {"kind": "cc", "ch": 2, "num": 74})
c2 = dev2.compile(g2, dry=True)
check("recall: zelfde programma, niets te schrijven", c2.program == c.program and c2.writes == [], c2.writes)
check("recall: zelfde toestandscellen (slide)", dev2._s.blocks == {f: b for f, b in dev._s.blocks.items()}, (dev2._s.blocks, dev._s.blocks))
c3 = dev2.compile(g2)
g2.nodes[ids["const"]]["args"] = [0.25]
c4 = dev2.compile(g2)
check("na recall verder bewerken: alleen de waarde, geen nieuw programma", c4.program == c.program and c4.writes == [(c.out_cell[ids["const"]], 0.25)], c4.writes)
# 3. weigeren als de patch niet meer klopt
gx, _ = sample()
gx.add_node("abs", [], (0, 400))
devx = daisy(); cx = devx.compile(gx)
dev4 = daisy()
dev4.adopt(len(cx.program), cx.watch_n, cx.program, *mcu_image(gx, cx, devx, with_patch=False))
state = dev4._s
try:
    dev4.recall(rec, cx.program, mcu_image(gx, cx, devx)[0])
    msg = ""
except GraphError as e:
    msg = str(e)
check("oudere patch dan het programma: geweigerd", msg.startswith("op") and "patch" in msg, msg)
check("na weigeren: indeling van adopt blijft", dev4._s is state)
bad = bytearray(meta); bad[PATCH_OFF + 20] ^= 0xFF
check("beschadigde patch: unpack geeft None", unpack_patch(bytes(bad)) is None)
check("lege meta: geen patch", unpack_patch(bytes(D["meta_bytes"])) is None)
check("subpatches worden plat voor de MCU", all(TYPES[n["type"]]["kind"] not in ("sub", "port") for n in flatten(g2)[0].nodes.values()))

print("\n" + ("ALLES OK" if failed == 0 else f"{failed} TEST(S) GEFAALD"))
sys.exit(1 if failed else 0)
