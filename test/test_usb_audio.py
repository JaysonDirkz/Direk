"""Test targets/daisy/platform/UsbAudioParts.h: de descriptors van de geluidskaart, en de ringen met de klokregeling in een nagebootste tijd."""
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
FAILS = 0


def ok(name, cond, info=""):
    global FAILS
    FAILS += not cond
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def main():
    exe = str(Path(tempfile.mkdtemp()) / ("usb_audio" + (".exe" if os.name == "nt" else "")))
    subprocess.run(["g++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", "-o", exe, str(HERE / "usb_audio.cpp")], check=True)
    run = lambda *a: subprocess.run([exe, *map(str, a)], capture_output=True, text=True, check=True).stdout.split()
    ok("omzetten: grenzen, oneindig en NaN", list(map(int, run("conv"))) == [0, 16384, -16384, 32767, -32768, 32767, -32768, 32767, -32768, 32767, -32768, 0], str(run("conv")))

    for rate in (16000, 32000, 48000):
        for i, o in ((8, 0), (6, 2), (4, 4), (2, 6), (0, 8)):
            nitf, fits, hexs = run("desc", i, o, rate)
            b, parts = bytes.fromhex(hexs), []
            at = 0
            while at < len(b):
                parts.append(b[at:at + b[at]]); at += b[at]
            streams = (i > 0) + (o > 0)
            itf = [p for p in parts if p[1] == 4]
            good = at == len(b) and fits == "1" and int(nitf) == 1 + streams and parts[0][2:4] == bytes([3, 1 + streams])
            good &= [(p[2], p[3], p[4]) for p in itf] == [(3, 0, 0)] + [(4 + k, a, a) for k in range(streams) for a in (0, 1)]
            head = next(p for p in parts if p[1] == 0x24 and p[2] == 1 and p[0] >= 9)       # besturing: zijn lengte telt alles tot de eerste stroom
            ac = parts[parts.index(head):parts.index(itf[1])]
            good &= sum(map(len, ac)) == head[5] | head[6] << 8 and head[7] == streams and list(head[8:]) == list(range(4, 4 + streams))
            eps = {p[2]: p[4] | p[5] << 8 for p in parts if p[1] == 5}
            want = {k: rate // 1000 * n * 2 for k, n in ((0x04, i), (0x84, o)) if n}
            fmt = [(p[4], p[8] | p[9] << 8 | p[10] << 16) for p in parts if p[0] == 11]
            good &= eps == want and max(eps.values()) <= 1023 and fmt == [(n, rate) for n in (i, o) if n]
            ok(f"descriptors {i}x{o} op {rate}", good, str([p.hex() for p in parts]))

    cases = [(i, o, r, b, ppm, load) for i, o in ((4, 4), (8, 0), (0, 8)) for r in (16000, 48000) for b in (8, 48, 128) for ppm, load in ((-100, 10), (293, 95), (0, 50))]
    with ThreadPoolExecutor(4) as pool:
        res = list(pool.map(lambda c: run("sim", *c, 60), cases))
    for c, x in zip(cases, res):
        lost, _, ja, jb = map(int, x[:4])
        ok("minuut geluid zonder gat of sprong: {}x{} op {}, blok {}, klok {} ppm, {}% cpu".format(*c), lost == ja == jb == 0 and abs(float(x[8]) + c[4]) < 8, " ".join(x))
    print("ALLES OK" if not FAILS else f"{FAILS} FOUT")
    return FAILS


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
