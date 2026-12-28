"""Maakt van web/ een enkel bestand dat zonder internet werkt: de pagina met het script, het lettertype en nodes.json erin. Nodig: node, en
een keer `npm ci --ignore-scripts` in web/.

    py -3 tools/build_web.py [uit.html]        (standaard: dist/Direk.html)
    py -3 tools/build_web.py --site [map]      (standaard: dist/website; voor op een website, met een kopie die ook zonder internet opent)
"""
import base64
import hashlib
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")


def bundle(entry):
    r = subprocess.run(["node", os.path.join(WEB, "node_modules", "esbuild", "bin", "esbuild"), entry, "--bundle", "--minify", "--format=iife",
                        "--target=chrome110", "--charset=utf8", "--log-level=warning"], cwd=WEB, capture_output=True, encoding="utf-8")
    if r.returncode:
        raise SystemExit(r.stderr)
    return r.stdout


def build():
    with open(os.path.join(WEB, "index.html"), encoding="utf-8") as f:
        page = f.read()
    with open(os.path.join(ROOT, "shared", "DejaVuSansMono.ttf"), "rb") as f:
        font = base64.b64encode(f.read()).decode()
    for mark, text in (("/*FONT*/", font), ("/*TILES*/", bundle("src/view/tileworker.ts")), ("/*SCRIPT*/", bundle("src/main.ts"))):
        assert page.count(mark) == 1, mark
        page = page.replace(mark, text)
    return page


def site(out):
    """De map voor een website: dezelfde pagina, met sw.js (de offline-kopie) en wat nodig is om hem als app te installeren."""
    def once(text, old, new):
        assert text.count(old) == 1, old
        return text.replace(old, new)

    page = once(build(), "worker-src blob:", "worker-src blob: 'self'; manifest-src 'self'; img-src 'self'")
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


if __name__ == "__main__":
    if sys.argv[1:2] == ["--site"]:
        sys.exit(site(sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "dist", "website")))
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "dist", "Direk.html")
    page = build()
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    print(f"{out}: {len(page.encode()) / 1024:.0f} kB")
