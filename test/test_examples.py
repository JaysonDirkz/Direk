#!/usr/bin/env python3
"""De voorbeeldpatches (examples/): elk voorbeeld compileert voor elk bord waar het bij hoort en draait een paar seconden in de echte kern zonder
fouten of ongeldige waarden, en elke node die je kunt plaatsen zit in minstens een voorbeeld.   python3 test/test_examples.py [--hoor]
--hoor laat ook per voorbeeld de pieken op de uitgangen zien."""
import json
import math
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sim7 import Harness7, SR, build_harness                          # noqa: E402
import devcompile                                                      # noqa: E402
import patchfile                                                       # noqa: E402
import protocol as proto                                               # noqa: E402
from compiler import BANK, Device, Graph, GraphError, IF, LOOKUP_NODE, SYSEX_TEXT, TYPES      # noqa: E402
from test_daisy import connect                                         # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BOARDS = json.loads((ROOT / "shared" / "boards.json").read_text(encoding="utf-8"))
SECONDS, BLOCK = 2, 480
LOUD = {"Seed 1 Pinnen", "14 MIDI", "15 USB-geluidskaart", "DXC 1 Mixer", "DXC 2 CV", "02 Bediening", "03 Rekenen", "04 Synth"}      # stil zonder iets op de ingangen of een hand aan de knoppen
bad = 0


def check(name, ok, info=""):
    global bad
    print(("ok   " if ok else "FOUT ") + name + ("" if ok else f": {info}"))
    bad += not ok


def every(g):
    """Alle nodes, ook in modules, loops en expressies."""
    for n in g.nodes.values():
        yield n
        if n.get("sub") is not None:
            yield from every(n["sub"])


def play(data):
    """Draait de patch met geluid op alle ingangen en af en toe een MIDI-bericht. -> (fouten, piek per uitgang)"""
    h, wrong, peak = Harness7(dsp=True), [], [0.0] * 18
    try:
        h.cmd("USBDECL 1")
        h.cmd(f"GPIODECL {(1 << 31) - 1} 4095 3")
        dev, _ = connect(h)
        c = dev.compile(Graph.from_dict(data))
        h.events.clear()
        h.send_all(dev.frames(c))
        for k in range(int(SECONDS * SR / BLOCK)):
            tone = [0.5 * math.sin(2 * math.pi * 220 * (k * BLOCK + j) / SR) for j in range(BLOCK)]
            for ch in range(10):
                h.adc(ch, tone)
            if k % 40 == 10:
                h.cmd("MIDI 144 60 100")
            if k % 40 == 30:
                h.cmd("MIDI 128 60 0")
            for ch, y in enumerate(h.run(BLOCK)):
                if not all(map(math.isfinite, y)):
                    return [f"ongeldige waarde op uitgang {ch}"], peak
                peak[ch] = max([peak[ch], *map(abs, y)])
        wrong = [str(e) for e in h.errors()] + [f"cel {i} is {v}" for i, v in enumerate(h.cells) if not math.isfinite(v)][:3]
    finally:
        h.close()
    return wrong, peak


def main():
    files = sorted((ROOT / "examples").glob("*.direk"))
    check("er zijn voorbeelden", len(files) > 10, files)
    build_harness(True)
    used, patches = set(), {}
    with ThreadPoolExecutor(max(2, min(8, (os.cpu_count() or 4) // 2))) as pool:
        for f in files:
            try:
                data = patchfile.loads(f.read_text(encoding="utf-8"))
                nodes = list(every(Graph.from_dict(data)))
                used |= {TYPES[n["type"]]["name"] for n in nodes}
                check(f"{f.stem}: begint met uitleg", any(TYPES[n["type"]]["kind"] == "comment" for n in nodes))
                kind = {"DXC": "dxc-mother", "Seed": "seed"}.get(re.match(r"\w+", f.stem)[0])
                check(f"{f.stem}: het bord klopt met de naam", data.get("board") == kind, data.get("board"))
                for b in [data["board"]] if "board" in data else BOARDS:
                    proto.BOARD = devcompile.BOARD = BOARDS[b]
                    Device().compile(Graph.from_dict(data))
                    chans = [(TYPES[n["type"]]["name"], n["args"]) for n in nodes if re.fullmatch(r"(bus\.)?audio\.(in|out)", TYPES[n["type"]]["name"])]
                    over = [(t, a) for t, a in chans for x in a if isinstance(x, (int, float)) and x >= sum(g["count"] for g in BOARDS[b]["audio"][t.split(".")[-1]])]
                    check(f"{f.stem}: past op {b}", not over, over)
                patches[f.stem] = data
            except (GraphError, ValueError) as e:
                check(f.stem, False, e)
            finally:
                proto.BOARD = devcompile.BOARD = BOARDS["dxc-mother"]
        for name, job in {name: pool.submit(play, data) for name, data in patches.items()}.items():      # (pas nu: compileren kijkt naar BOARD)
            wrong, peak = job.result()
            check(f"{name}: draait {SECONDS} s", not wrong, wrong)
            check(f"{name}: niet te hard, en niet stil", max(peak) <= 1.0 and (max(peak) > 0.01 or name in LOUD), peak)
            if "--hoor" in sys.argv:
                print("     ", [round(p, 3) for p in peak])
    want = {n["name"] for n in proto.SPEC["nodes"] if not n.get("internal")} | {t["name"] for t in (IF, LOOKUP_NODE, BANK, SYSEX_TEXT)} | {"for", "expr", "comment", "param"}
    check("elke node zit in een voorbeeld", want <= used, f"niet gebruikt: {', '.join(sorted(want - used))}")
    print("ALLES OK" if not bad else f"{bad} mislukt")
    return bad




if __name__ == "__main__":
    sys.exit(1 if main() else 0)
