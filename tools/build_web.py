"""Maakt van web/ een enkel bestand dat zonder internet werkt: de pagina met het script, het lettertype en nodes.json erin. Nodig: node, en
een keer `npm ci --ignore-scripts` in web/.

    py -3 tools/build_web.py [uit.html]        (standaard: dist/Direk.html)
    py -3 tools/build_web.py --site [map]      (standaard: dist/website; voor op een website, met een kopie die ook zonder internet opent)

Met --firmware main.bin (mag vaker, een per bord) kan de pagina een Daisy bijwerken, met --bootloader x.bin ook een nieuwe inrichten, en
met --pc pc.wasm een patch zelf laten klinken.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import struct
import subprocess
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")


def bundle(entry):
    r = subprocess.run(["node", os.path.join(WEB, "node_modules", "esbuild", "bin", "esbuild"), entry, "--bundle", "--minify", "--format=iife",
                        "--target=chrome110", "--charset=utf8", "--log-level=warning"], cwd=WEB, capture_output=True, encoding="utf-8")
    if r.returncode:
        raise SystemExit(r.stderr)
    return r.stdout


def firmware_id(body, path):
    """(versie, bord) uit een firmwarebeeld (FirmwareId in core/Update.h)."""
    if body.count(b"DIREK-FWID1\0") != 1:
        raise SystemExit(f"{path}: hier zit geen (of meer dan een) FirmwareId in, zie core/Update.h")
    version, board = struct.unpack_from("<I16s", body, body.index(b"DIREK-FWID1\0") + 12)
    return version, board.split(b"\0")[0].decode()


def firmware(images, bootloader):
    """De firmware die in de pagina komt, als JSON. Bord en versie staan in het beeld zelf (FirmwareId in core/Update.h)."""
    def pack(body):
        return base64.b64encode(zlib.compress(body, 9)).decode()

    apps = []
    for path in images:
        with open(path, "rb") as f:
            body = f.read()
        version, board = firmware_id(body, path)
        apps.append({"board": board, "version": version, "size": len(body), "data": pack(body)})
    out = {"apps": apps}
    if bootloader:
        with open(bootloader, "rb") as f:
            out["bootloader"] = pack(f.read())
    return json.dumps(out)


def examples():
    """De voorbeelden (examples/) voor het menu Voorbeelden, als JSON. Het nummer in de bestandsnaam bepaalt de volgorde; eerst die voor elk bord."""
    out = []
    folder = os.path.join(ROOT, "examples")
    for file in sorted(f for f in os.listdir(folder) if f.endswith(".direk")):
        with open(os.path.join(folder, file), encoding="utf-8") as f:
            text = f.read()
        out.append({"name": re.sub(r"^(\w+ )?\d+ ", "", file[:-6]), "board": json.loads(text).get("board"), "data": base64.b64encode(zlib.compress(text.encode(), 9)).decode()})
    return json.dumps(sorted(out, key=lambda e: e["board"] is not None), ensure_ascii=False)


def wasm(path):
    """De kern voor de computer zelf (tools/build_pc.py), ingepakt."""
    with open(path, "rb") as f:
        return base64.b64encode(zlib.compress(f.read(), 9)).decode()


def build(images=(), bootloader=None, pc=None):
    with open(os.path.join(WEB, "index.html"), encoding="utf-8") as f:
        page = f.read()
    with open(os.path.join(ROOT, "shared", "DejaVuSansMono.ttf"), "rb") as f:
        font = base64.b64encode(f.read()).decode()
    for mark, text in (("/*FONT*/", font), ("/*TILES*/", bundle("src/view/tileworker.ts")), ("/*BUNDLE*/", firmware(images, bootloader)), ("/*VOORBEELDEN*/", examples()), ("/*PCWORKLET*/", bundle("src/pc/worklet.ts") if pc else ""), ("/*PCWASM*/", wasm(pc) if pc else ""), ("/*SCRIPT*/", bundle("src/main.ts"))):
        assert page.count(mark) == 1, mark
        page = page.replace(mark, text)
    return page


def site(out, page):
    """De map voor een website: dezelfde pagina, met sw.js (de offline-kopie) en wat nodig is om hem als app te installeren."""
    def once(text, old, new):
        assert text.count(old) == 1, old
        return text.replace(old, new)

    page = once(page, "worker-src blob:", "worker-src blob: 'self'; manifest-src 'self'; img-src 'self'")
    page = once(page, "<title>", '<link rel="manifest" href="manifest.webmanifest"><link rel="icon" href="icon.svg"><title>')
    manifest = {"name": "Direk", "short_name": "Direk", "lang": "nl", "start_url": "./", "scope": "./", "display": "standalone", "background_color": "#1b1d22",
                "theme_color": "#272a31", "icons": [{"src": "icon.svg", "sizes": "any", "type": "image/svg+xml"}]}
    files = {"index.html": page, "manifest.webmanifest": json.dumps(manifest, indent=1)}
    for name in ("icon.svg", "sw.js"):
        with open(os.path.join(WEB, name), encoding="utf-8") as f:
            files[name] = f.read()
    version = hashlib.sha256("".join(files.values()).encode()).hexdigest()[:12]
    files["sw.js"] = once(files["sw.js"], "/*VERSION*/", version)
    os.makedirs(out, exist_ok=True)
    for name, text in files.items():
        with open(os.path.join(out, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    print(f"{out}: versie {version}, {sum(len(t.encode()) for t in files.values()) / 1024:.0f} kB")


def main():
    a = argparse.ArgumentParser(description="De webpagina bouwen")
    a.add_argument("out", nargs="?")
    a.add_argument("--site", action="store_true")
    a.add_argument("--firmware", action="append", default=[])
    a.add_argument("--bootloader")
    a.add_argument("--pc", help="build/pc.wasm van tools/build_pc.py: dan kan de pagina een patch ook zelf laten klinken")
    a = a.parse_args()
    page = build(a.firmware, a.bootloader, a.pc)
    if a.site:
        return site(a.out or os.path.join(ROOT, "dist", "website"), page)
    out = a.out or os.path.join(ROOT, "dist", "Direk.html")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    print(f"{out}: {len(page.encode()) / 1024:.0f} kB{'' if a.firmware else ', zonder firmware'}")


if __name__ == "__main__":
    main()
