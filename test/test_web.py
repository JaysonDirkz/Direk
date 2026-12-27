#!/usr/bin/env python3
"""De TypeScript-versie van de compiler (web/src/core) tegen de Python-versie: elke aanroep die tools/record.py opneemt moet in TypeScript
precies hetzelfde geven (dezelfde bytes, celindeling, tekst en foutmeldingen). Opnames staan in build/rec en worden opnieuw gemaakt als de
editor, nodes.json, de test of de recorder nieuwer is. Nodig: node, en een keer `npm ci --ignore-scripts` in web/."""
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB, REC = ROOT / "web", ROOT / "build" / "rec"
SUITES = ["daisysp", "daisy", "if", "patchfile", "editor_smoke", "canvas", "boxtext", "patchstore", "subfiles"]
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

    def both(what):
        _, out, how = record(what)
        return (what, 1, how) if out is None else (what, *run([NODE, js, out]), how)
    with ThreadPoolExecutor(max(2, min(8, (os.cpu_count() or 4) - 2))) as pool:
        types = pool.submit(tool, "typescript/bin/tsc", "-p", ".")
        code, text = tool("esbuild/bin/esbuild", "test/compare.ts", "--bundle", "--platform=node", "--format=esm", "--target=node18", f"--outfile={js}", "--log-level=warning")
        check("bouwen", code, text or "goed")
        for what, *rest in pool.map(both, SUITES + RANDOM) if not code else ():
            check(what, rest[0], rest[1] if rest[0] else f"{rest[1].splitlines()[-1]} ({rest[2]})")
        code, text = types.result()
        check("typecontrole", code, text or "goed")
    print(f"{'ALLES OK' if not failed else f'{failed} mislukt'} ({time.time() - t0:.0f} s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
