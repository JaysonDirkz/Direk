"""De controle op de firmwareversie (tools/check_firmware.py), met een nagemaakte website: python3 test/test_firmware_version.py"""
import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import build_web  # noqa: E402
import check_firmware as cf  # noqa: E402

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))
    failed += not cond


def image(version, code, board=b"proefbord"):
    return code + b"DIREK-FWID1\0" + struct.pack("<I16s", version, board) + code


def page(*images):
    """Zoals build_web hem maakt: de firmware in het script met id bundle."""
    paths = []
    for k, body in enumerate(images):
        paths.append(os.path.join(TMP, f"{k}.bin"))
        with open(paths[-1], "wb") as f:
            f.write(body)
    with open(os.path.join(build_web.WEB, "index.html"), encoding="utf-8") as f:
        return f.read().replace("/*BUNDLE*/", build_web.firmware(paths, None))


def said(old, body):
    version, board = build_web.firmware_id(body, "proef")
    return cf.problem(old, board, version, body)


with tempfile.TemporaryDirectory() as TMP:
    old = cf.published(page(image(5, b"oud"), image(2, b"ander", b"tweede")))
check("leest de firmware uit de pagina", {k: v[0] for k, v in old.items()} == {"proefbord": 5, "tweede": 2} and old["proefbord"][1] == image(5, b"oud"), old)
check("niets veranderd", said(old, image(5, b"oud")) is None)
check("veranderd met een hoger nummer", said(old, image(6, b"nieuw")) is None)
check("veranderd met hetzelfde nummer: fout, met het nummer dat het moet worden", "maak er 6 van" in (said(old, image(5, b"nieuw")) or ""), said(old, image(5, b"nieuw")))
check("een lager nummer: fout", "lager dan de 5" in (said(old, image(4, b"nieuw")) or ""))
check("een bord dat er nog niet op staat", said(old, image(1, b"x", b"derde")) is None)
print("ALLES OK" if not failed else f"{failed} mislukt")
sys.exit(1 if failed else 0)
