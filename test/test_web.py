#!/usr/bin/env python3
"""De webpagina (web/). Compiler: de TypeScript-versie van de compiler (web/src/core) tegen de Python-versie (editor/): elke aanroep die tools/record.py opneemt moet in TypeScript
precies hetzelfde geven (dezelfde bytes, celindeling, tekst en foutmeldingen). Opnames staan in build/rec en worden opnieuw gemaakt als de
editor, nodes.json, de test of de recorder nieuwer is. Bewerken: de handelingen op het canvas zonder venster (web/test/edit.ts). En de pagina
zelf in een browser zonder venster met een nagemaakte Daisy. Nodig: node, Chrome of Edge, en een keer `npm ci --ignore-scripts` in web/.

    python3 test/test_web.py [compiler | pagina]        (standaard: allebei)
"""
import os
import shutil
import random
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB, REC = ROOT / "web", ROOT / "build" / "rec"
SUITES = ["daisysp", "daisy", "if", "patchfile", "boxtext", "patchstore", "subfiles"]
RANDOM = [f"rand:{seed}" for seed in (*range(1, 7), 22, 23)]   # (22 en 23: zeldzame kapotte uitlezingen)
NODE = shutil.which("node")


def run(cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)
    return r.returncode, (r.stdout + r.stderr).strip()


def record(what):
    """(naam, bestand of None, melding)"""
    out = REC / (what.replace(":", "") + ".jsonl.gz")
    src = [*(ROOT / "editor").glob("*.py"), ROOT / "shared" / "nodes.json", ROOT / "tools" / "record.py"]
    src += [] if ":" in what else [ROOT / "test" / f"test_{what}.py"]
    if out.exists() and out.stat().st_mtime > max(p.stat().st_mtime for p in src):
        return what, out, "opname van eerder"
    tmp = out.with_suffix(".nieuw")
    code, text = run([sys.executable, ROOT / "tools" / "record.py", what, tmp], cwd=ROOT)
    if code:
        return what, None, text[-1500:]
    os.replace(tmp, out)
    return what, out, "opgenomen"


def main():
    parts = sys.argv[1:] or ["compiler", "pagina"]
    if set(parts) - {"compiler", "pagina"}:
        print("gebruik: test_web.py [compiler | pagina]")
        return 2
    if not NODE or not (WEB / "node_modules").exists():
        print("FAIL node of web/node_modules ontbreekt: installeer Node en doe `npm ci --ignore-scripts` in web/")
        return 1
    REC.mkdir(parents=True, exist_ok=True)
    t0, js, failed = time.time(), ROOT / "build" / "compare.mjs", 0

    def tool(name, *args):
        return run([NODE, WEB / "node_modules" / name, *args], cwd=WEB)

    def check(name, code, text):
        nonlocal failed
        failed += bool(code)
        print(f"{'FAIL' if code else 'ok  '} {name}: {text}", flush=True)

    def done():
        print(f"{'ALLES OK' if not failed else f'{failed} mislukt'} ({time.time() - t0:.0f} s)")
        return 1 if failed else 0

    def bundle(name, *more):
        out = ROOT / "build" / f"{name}.mjs"
        return out, *tool("esbuild/bin/esbuild", f"test/{name}.ts", "--bundle", f"--outfile={out}", "--log-level=warning", *(more or ("--platform=node", "--format=esm", "--target=node18")))

    def steps(*cmds):
        """Opdrachten na elkaar, tot er een mislukt."""
        text = ""
        for cmd in cmds:
            code, text = cmd if isinstance(cmd[0], int) else run(cmd, cwd=ROOT)
            if code:
                return code, text
        return 0, text.splitlines()[-1]

    def script(name):
        js_, *built = bundle(name)
        return steps(built, [NODE, js_])

    def page(name):
        html, js_, fake = ROOT / "build" / "Direk-test.html", *pages[name]
        return steps(pages["built"], [NODE, js_, html, fake])

    def stored():
        """Een patch die de echte kern bewaarde (FlashStore), uit de flash gehaald zoals de pagina dat na een firmware-update doet."""
        js_, *built = bundle("stored")
        out = ROOT / "build" / "flash.json"
        return steps(built, [sys.executable, ROOT / "test" / "stored_case.py", out], [NODE, js_, out])

    def site():
        out = ROOT / "build" / "website"
        return steps(pages["built"], [sys.executable, ROOT / "tools" / "build_web.py", "--site", out], [NODE, site_js, out])

    def both(what):
        _, out, how = record(what)
        return (what, 1, how) if out is None else (what, *run([NODE, js, out]), how)

    def compiler(pool):
        code, text = tool("esbuild/bin/esbuild", "test/compare.ts", "--bundle", "--platform=node", "--format=esm", "--target=node18", f"--outfile={js}", "--log-level=warning")
        check("bouwen", code, text or "goed")
        for what, *rest in pool.map(both, SUITES + RANDOM) if not code else ():
            check(what, rest[0], rest[1] if rest[0] else f"{rest[1].splitlines()[-1]} ({rest[2]})")

    if "pagina" not in parts:
        with ThreadPoolExecutor(max(2, min(8, (os.cpu_count() or 4) // 2))) as pool:
            compiler(pool)
        return done()
    pages = {}
    fw, boot, rnd = ROOT / "build" / "proef.bin", ROOT / "build" / "proefboot.bin", random.Random(5)      # nagemaakte firmware: versie 2 voor bord "proefbord"
    fw.write_bytes(rnd.randbytes(1024) + b"DIREK-FWID1\0" + struct.pack("<I16s", 2, b"proefbord") + rnd.randbytes(70001))
    fw2 = ROOT / "build" / "proefdxc.bin"                    # en een voor een bord dat de pagina kent
    fw2.write_bytes(rnd.randbytes(64) + b"DIREK-FWID1\0" + struct.pack("<I16s", 3, b"dxc-mother") + rnd.randbytes(500))
    boot.write_bytes(rnd.randbytes(5003))
    fake, *made = bundle("fakedaisy", "--format=iife")
    todo = [made]
    for name in ("page", "pageedit", "pagemodule", "pagedaisy", "pagefiles", "pageupdate"):
        js_, *built = bundle(name)
        pages[name] = js_, fake
        todo.append(built)
    site_js, *built = bundle("pagesite")
    todo.append(built)
    pc, no_pc = ROOT / "build" / "pc.wasm", None             # de kern voor de computer zelf
    code, text = run([sys.executable, ROOT / "tools" / "build_pc.py", pc], cwd=ROOT)
    if code:
        no_pc = text if os.environ.get("CI") else ""          # op GitHub hoort Zig er te zijn
    else:
        js_, *built = bundle("pagepc")
        pages["pagepc"] = js_, fake
        todo.append(built)
    pages["built"] = steps(*todo, [sys.executable, ROOT / "tools" / "build_web.py", ROOT / "build" / "Direk-test.html", "--firmware", fw, "--firmware", fw2, "--bootloader", boot, *([] if code else ["--pc", pc])])
    with ThreadPoolExecutor(max(2, min(8, (os.cpu_count() or 4) // 2))) as pool:
        others = [("typecontrole", pool.submit(tool, "typescript/bin/tsc", "-p", ".")), ("bewerken zonder venster", pool.submit(script, "edit")),
                  ("alleen een stand sturen", pool.submit(script, "turn")), ("bedienen in een browser", pool.submit(page, "page")),
                  ("bewerken in een browser", pool.submit(page, "pageedit")), ("modules en menu's in een browser", pool.submit(page, "pagemodule")),
                  ("bewaren, instellingen en MIDI-learn in een browser", pool.submit(page, "pagedaisy")), ("bestanden en projectmap in een browser", pool.submit(page, "pagefiles")),
                  ("firmware bijwerken en een nieuwe Daisy", pool.submit(page, "pageupdate")),
                  ("de bewaarde patch uit de flash van de kern", pool.submit(stored))]
        if no_pc is None:
            others.append(("spelen op de computer zelf", pool.submit(page, "pagepc")))
        elif no_pc:
            check("spelen op de computer zelf", 1, no_pc)
        else:
            print("     overgeslagen: spelen op de computer zelf (Zig ontbreekt, zie tools/build_pc.py)")
        if "compiler" in parts:
            compiler(pool)
        for name, x in others:
            code, text = x.result()
            check(name, code, text or "goed")
    code, text = site()                                # alleen: op een overbelaste computer komt een nieuwe versie pas na 16 s in plaats van 2
    check("de website, ook zonder internet", code, text)
    return done()


if __name__ == "__main__":
    sys.exit(main())
