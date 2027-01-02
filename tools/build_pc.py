#!/usr/bin/env python3
"""Bouwt de kern voor de computer zelf (targets/pc) als WebAssembly: build/pc.wasm, voor in de webpagina (tools/build_web.py --pc).

    py -3 tools/build_pc.py [uit.wasm]

Nodig: Zig, dat een C++-compiler voor WebAssembly meebrengt: $ZIG, zig in het PATH, of `pip install ziglang==0.17.1`."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "test"))
from sim7 import daisysp_dir                                       # noqa: E402

BOARD = ROOT / "targets" / "pc" / "boards" / "pc"


def zig():
    exe = os.environ.get("ZIG") or shutil.which("zig")
    return [exe] if exe else [sys.executable, "-m", "ziglang"]


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build" / "pc.wasm")
    out.parent.mkdir(parents=True, exist_ok=True)
    dsp = daisysp_dir()
    if not dsp:
        raise SystemExit("DaisySP niet gevonden: git submodule update --init third_party/DaisySP")
    sources = [BOARD / "main.cpp", ROOT / "core" / "Engine.cpp", ROOT / "core" / "EngineDaisySP.cpp", *sorted((dsp / "Source").rglob("*.cpp"))]
    includes = [BOARD, ROOT / "core", dsp / "Source", dsp / "Source" / "Utility"]
    subprocess.run([*zig(), "c++", "-target", "wasm32-wasi", "-mexec-model=reactor", "-mcpu=generic+simd128+bulk_memory", "-O3", "-std=gnu++17", "-fno-exceptions", "-fno-rtti",
                    "-DDIREK_BOARD", "-DDIREK_DAISYSP", "-DDIREK_POOL_BIG_BYTES=DIREK_POOL_BIG_DEFAULT", *(f"-I{p}" for p in includes), *map(str, sources), "-s", "-o", str(out)], check=True)
    print(f"{out}: {out.stat().st_size / 1024:.0f} kB")


if __name__ == "__main__":
    main()
