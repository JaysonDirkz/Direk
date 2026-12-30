#!/usr/bin/env python3
"""Hoe vol is het interne geheugen met deze firmware? Toont het per bord, met de grootste blokken, en faalt als het SRAM voller is dan SRAM_MAX: dan is er
nog tijd om iets te verplaatsen (zie DESIGN.md, sectie 3), in plaats van dat het linken op een dag mislukt.

    python3 tools/check_memory.py <map van het bord>/build/main.elf ...
"""
import os
import struct
import subprocess
import sys
from pathlib import Path

SRAM_MAX = 95                                                      # procent
REGIONS = {"SRAM": (0x24000000, 480 * 1024), "DTCM": (0x20000000, 128 * 1024)}   # zoals in STM32H750IB_sram_bss.lds
BLOCKS = 8                                                         # zoveel van de grootste blokken in het SRAM


def used(elf):
    """Bezette bytes per stuk geheugen, geteld zoals de linker: tot het laatste adres. De beginwaarden van .data (DTCM) staan ook in het SRAM."""
    if elf[:6] != b"\x7fELF\x01\x01":
        raise SystemExit("dit is geen ELF-bestand van 32 bits")
    at, = struct.unpack_from("<I", elf, 28)
    size, count = struct.unpack_from("<HH", elf, 42)
    out = dict.fromkeys(REGIONS, 0)
    for i in range(count):
        kind, _, virt, phys, nfile, nmem = struct.unpack_from("<6I", elf, at + i * size)
        if kind != 1:                                              # alleen PT_LOAD
            continue
        for name, (base, room) in REGIONS.items():
            for start, n in ((virt, nmem), (phys, nfile)):
                if n and base <= start < base + room:
                    out[name] = max(out[name], start + n - base)
    if not out["SRAM"]:
        raise SystemExit("er staat niets in het SRAM: is dit de firmware van een Daisy (BOOT_SRAM)?")
    return out


def blocks(path):
    """De grootste blokken in het SRAM: (bytes, naam)."""
    text = subprocess.run(["arm-none-eabi-nm", "-S", "-C", "--size-sort", "-r", path], capture_output=True, text=True, check=True).stdout
    base, room = REGIONS["SRAM"]
    rows = [line.split(None, 3) for line in text.splitlines()]
    return [(int(r[1], 16), r[3].split("(")[0]) for r in rows if len(r) == 4 and base <= int(r[0], 16) < base + room][:BLOCKS]


def main(*paths):
    bad = 0
    for path in paths:
        board = Path(path).resolve().parent.parent.name
        sizes = used(Path(path).read_bytes())
        lines = [f"### Geheugen: {board}", "", "| | bezet | van | |", "|---|--:|--:|--:|"]
        lines += [f"| {name} | {n} | {REGIONS[name][1]} | {100 * n / REGIONS[name][1]:.1f} % |" for name, n in sizes.items()]
        lines += ["", "Grootste blokken in het SRAM:", ""] + [f"- {n}: `{name}`" for n, name in blocks(path)]
        print("\n".join(lines) + "\n")
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n\n")
        if 100 * sizes["SRAM"] > SRAM_MAX * REGIONS["SRAM"][1]:
            bad = 1
            text = f"{board}: het SRAM is voller dan {SRAM_MAX} %; verplaats iets naar een ander geheugen (DESIGN.md, sectie 3)"
            print(f"::error::{text}" if os.environ.get("GITHUB_ACTIONS") else f"FOUT {text}")
    return bad


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    sys.exit(main(*sys.argv[1:]))
