#!/usr/bin/env python3
"""Is de firmwareversie verhoogd als de firmware veranderd is? De app biedt alleen een hogere versie aan, dus zonder dat krijgt geen Daisy de nieuwe
firmware. Vergelijkt met wat er op de website staat: hetzelfde nummer moet hetzelfde beeld zijn. (Dezelfde bron geeft met dezelfde compiler
byte voor byte hetzelfde beeld, en alleen commentaar erbij ook.)

    python3 tools/check_firmware.py <index.html van de website> <main.bin> ...
"""
import base64
import json
import re
import sys
import zlib

from build_web import firmware_id


def published(page):
    """De firmware in een gebouwde pagina: bord -> (versie, beeld)."""
    m = re.search(r'<script id="bundle"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        raise SystemExit("in deze pagina zit geen firmware: is het de index.html van Direk?")
    return {a["board"]: (a["version"], zlib.decompress(base64.b64decode(a["data"]))) for a in json.loads(m[1])["apps"]}


def problem(old, board, version, body):
    """Wat er mis is met dit beeld naast wat er op de website staat, of None."""
    was, image = old.get(board, (0, None))
    if version < was:
        return f"{board}: firmware {version} is lager dan de {was} op de website; maak er minstens {was + 1} van als hij veranderd is"
    if version == was and body != image:
        return f"{board}: de firmware is anders dan firmware {was} op de website, maar heeft hetzelfde nummer; maak er {was + 1} van in FirmwareId (main.cpp van dit bord)"
    return None


def main(page, *images):
    with open(page, encoding="utf-8") as f:
        old = published(f.read())
    bad = 0
    for path in images:
        with open(path, "rb") as f:
            body = f.read()
        version, board = firmware_id(body, path)
        text = problem(old, board, version, body)
        bad += text is not None
        print(f"::error::{text}" if text else f"{board}: firmware {version} is goed (op de website: {old[board][0] if board in old else 'nog geen'})")
    return 1 if bad else 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    sys.exit(main(*sys.argv[1:]))
