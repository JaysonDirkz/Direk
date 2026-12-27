"""Maakt van web/proef.html een enkel bestand dat zonder internet werkt: lettertype en protocol zitten erin.

    py -3 tools/build_web.py [uit.html]        (standaard: dist/Direk-proef.html)
"""
import base64
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "editor"))
from patchfile import SETTINGS                           # noqa: E402
from protocol import SPEC                                # noqa: E402


def build():
    with open(os.path.join(ROOT, "web", "proef.html"), encoding="utf-8") as f:
        page = f.read()
    with open(os.path.join(ROOT, "shared", "DejaVuSansMono.ttf"), "rb") as f:
        font = base64.b64encode(f.read()).decode()
    spec = {k: SPEC[k] for k in ("protocol_version", "baud", "commands", "events")}
    spec["inputs"] = {n["name"]: len(n["inputs"]) for n in SPEC["nodes"]}
    spec["settings"] = ["format", "version", *SETTINGS]      # wat bovenaan een patchbestand kan staan, in deze volgorde
    for mark, text in (("/*FONT*/", font), ("/*SPEC*/", json.dumps(spec, separators=(",", ":")))):
        assert page.count(mark) == 1, mark
        page = page.replace(mark, text)
    return page


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "dist", "Direk-proef.html")
    page = build()
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    print(f"{out}: {len(page.encode()) / 1024:.0f} kB")
