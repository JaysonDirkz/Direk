#!/usr/bin/env python3
"""Maakt van elke targets/*/boards/<bord>/board.json een board.h voor de firmware, en van alle samen shared/boards.json voor de app.

    py -3 tools/gen_board.py                    alle borden in deze repository
    py -3 tools/gen_board.py pad/board.json     een eigen bord ergens anders: alleen de board.h ernaast

Een bord op een Daisy Seed neemt de pinnen over met "module": "daisy-seed" (targets/daisy/daisy-seed.json). Wat elk veld betekent staat in BORDEN.md."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = json.loads((ROOT / "shared" / "nodes.json").read_text(encoding="utf-8"))
FEATURES = {"midi", "usb_audio", "save", "update"}


def read(path: Path) -> dict:
    """De beschrijving met de module erin, nagekeken."""
    b = json.loads(path.read_text(encoding="utf-8"))

    def need(good, why):
        if not good:
            raise SystemExit(f"{path}: {why}")

    def ints(v, lo, hi):
        return isinstance(v, list) and all(type(x) is int and lo <= x <= hi for x in v)

    need(set(b) <= {"id", "name", "module", "pins", "audio", "reserved", "features"}, f"onbekend veld: {set(b)}")
    need(re.fullmatch(r"[a-z0-9-]{1,23}", b.get("id", "")), "id: kleine letters, cijfers en streepjes, hooguit 23")
    need(b.get("name"), "name ontbreekt")
    if "module" in b:
        m = json.loads((ROOT / "targets" / "daisy" / f"{b['module']}.json").read_text(encoding="utf-8"))
        b["module"], b["pins"] = m["name"], m["pins"]
    for way in ("in", "out"):
        groups = b["audio"][way]
        need(all(type(g["count"]) is int and g["count"] > 0 and g["coupling"] in ("ac", "dc") and g["label"] for g in groups), f"audio.{way}: count, coupling (ac of dc) en label")
        # het laatste nummer blijft vrij: daar wijst de app een kanaal naar toe dat er niet is
        need(1 <= sum(g["count"] for g in groups) < SPEC["io"]["adc" if way == "in" else "dac"], f"audio.{way}: 1 t/m {SPEC['io']['adc'] - 1} kanalen")
    need(ints(b["audio"]["rates"], 8000, 192000) and 1 <= len(b["audio"]["rates"]) <= 8, "audio.rates: 1 t/m 8 samplerates")
    need(ints(b["audio"]["blocks"], 1, 4096) and len(b["audio"]["blocks"]) == 2, "audio.blocks: kleinste en grootste blok")
    b.setdefault("reserved", {})
    b.setdefault("features", [])
    if p := b.get("pins"):
        n = len(p["legs"])
        need(n <= SPEC["io"]["gpio"] and len(set(p["legs"])) == n, "pins.legs: elk pootje een keer")
        need(ints(p["analog_in"], 0, n - 1) and len(p["analog_in"]) <= SPEC["io"]["ain"], "pins.analog_in")
        need(ints(p["analog_out"], 0, n - 1) and len(p["analog_out"]) <= SPEC["io"]["aout"], "pins.analog_out")
        used = [x for v in b["reserved"].values() for x in v]
        need(ints(used, 0, n - 1) and len(set(used)) == len(used), "reserved: elke pin hooguit een keer")
    else:
        need(not b["reserved"], "reserved zonder pins")
    need(set(b["features"]) <= FEATURES, f"features: alleen {', '.join(sorted(FEATURES))}")
    return b


def header(b: dict) -> str:
    text = json.dumps(b, ensure_ascii=False, separators=(",", ":"))
    assert ')board"' not in text and len(text.encode()) < 4096
    a, own = b["audio"], sorted(x for v in b["reserved"].values() for x in v)
    count = {w: sum(g["count"] for g in a[w]) for w in ("in", "out")}
    pins = f"static constexpr uint8_t kReserved[] = {{{', '.join(map(str, own))}}};       // pinnen die de firmware zelf gebruikt" if own else "// geen pinnen in gebruik door de firmware"
    return f"""// GENERATED door tools/gen_board.py uit board.json - niet met de hand bewerken
#pragma once
#include <stdint.h>

#define DIREK_BOARD_ID "{b['id']}"
#define DIREK_NADC {count['in']}
#define DIREK_NDAC {count['out']}

namespace direk {{ namespace board {{
static constexpr uint32_t kRates[] = {{{', '.join(map(str, a['rates']))}}};
static constexpr uint16_t kBlockMin = {a['blocks'][0]}, kBlockMax = {a['blocks'][1]};
{pins}
// de hele beschrijving, voor de app (Engine::setBoard)
static constexpr char kJson[] = R"board({text})board";
}} }}
"""


def write(path: Path, text: str):
    path.write_text(text, encoding="utf-8", newline="\n")


def main():
    if len(sys.argv) > 1:
        for p in map(Path, sys.argv[1:]):
            write(p.with_name("board.h"), header(read(p)))
        return
    boards = {}
    for p in sorted((ROOT / "targets").glob("*/boards/*/board.json")):
        b = read(p)
        assert p.parent.name == b["id"] and b["id"] not in boards, f"{p}: de map heet anders dan het id"
        boards[b["id"]] = b
        write(p.with_name("board.h"), header(b))
    body = ",\n".join(f" {json.dumps(k)}: {json.dumps(b, ensure_ascii=False)}" for k, b in boards.items())
    write(ROOT / "shared" / "boards.json", "{\n" + body + "\n}\n")


if __name__ == "__main__":
    main()
