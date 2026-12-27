"""Maakt van web/ een enkel bestand dat zonder internet werkt: de pagina met het script, het lettertype en nodes.json erin. Nodig: node, en
een keer `npm ci --ignore-scripts` in web/.

    py -3 tools/build_web.py [uit.html]        (standaard: dist/Direk.html)
"""
import base64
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


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "dist", "Direk.html")
    page = build()
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    print(f"{out}: {len(page.encode()) / 1024:.0f} kB")
