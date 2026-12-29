"""Bouwt en flasht de benchmark, leest de resultaten en zet daarna de gewone firmware terug. Editor moet dicht zijn.

    python run.py            bouwen, flashen, meten, gewone firmware terug
    python run.py --keep     de benchmark laten staan
    python run.py --align "..."  extra compileropties, bijv. "-falign-loops=8 -falign-jumps=8"
    python run.py --krate    modulatie: audio-rate tegenover nagebootste control-rate met smoothing (zie gen_patches.py)
    python run.py --seq      seq_metro.direk: metro per sample, nagebootst block-rate, met de hand geforceerd (forced), alleen de metro
    python run.py --ops      per audionode een keten van 16 (blok en eiland), om de uitvoerkern per node te meten
    python run.py --pad N    alle code N bytes verder in het geheugen (meten hoeveel de plek uitmaakt; zie DIREK_PAD in main.cpp)
"""
import os, subprocess, sys, time
import serial
from serial.tools import list_ports

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable


def make(cwd, *args):
    r = subprocess.run(["make", *args, f"PYTHON={PY}"], cwd=cwd, capture_output=True, text=True)
    out = r.stdout + r.stderr
    if r.returncode != 0 and "File downloaded successfully" not in out:
        print(out[-3000:]); raise SystemExit("make mislukt")
    return out


def port(timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        ps = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x0483, 0x5740)]
        if ps:
            return ps[0]
        time.sleep(0.2)
    raise SystemExit("geen Daisy-poort")


def read_bench():
    time.sleep(3)
    s = serial.Serial(port(), 115200, timeout=0.5); s.dtr = True
    buf, end = b"", time.time() + 15
    while time.time() < end:
        buf += s.read(4096)
        t = buf.decode(errors="replace")
        i = t.rfind("BENCH begin")
        if i >= 0 and "BENCH einde" in t[i:]:
            s.close()
            return t[i:t.index("BENCH einde", i)]
    s.close()
    raise SystemExit("geen resultaten")


def main():
    # patches.h opnieuw maken met de bewaarde PONG (de compiler kan veranderd zijn); zonder pong.json: van de Daisy halen
    args = ["--cached"] if os.path.exists(os.path.join(HERE, "pong.json")) else []
    args += [a for a in ("--ops", "--krate", "--seq") if a in sys.argv]
    subprocess.run([PY, os.path.join(HERE, "gen_patches.py"), *args], cwd=HERE, check=True)
    pad = [f"PAD={sys.argv[sys.argv.index('--pad') + 1]}"] if "--pad" in sys.argv else []
    if "--align" in sys.argv:                          # --align "-falign-loops=8 ...": extra compileropties (alles opnieuw bouwen)
        pad.append(f"ALIGN={sys.argv[sys.argv.index('--align') + 1]}")
        make(HERE, "clean")
    os.utime(os.path.join(HERE, "main.cpp"))           # PAD verandert alleen een define: main.cpp opnieuw compileren
    make(HERE, *pad)
    make(HERE, "flash", *pad)
    txt = read_bench()
    for line in txt.replace("$$", "").replace("BENCH ", "\nBENCH ").splitlines():
        if not line.strip():
            continue
        p = [x.strip() for x in line.replace("BENCH ", "", 1).split("|")]
        if len(p) < 5:
            print(line.strip()); continue
        try:
            per = int(p[4].split()[-1]) / 100
            int(p[5].split()[-1])
        except ValueError:                             # afgekapte regel (USB-log)
            print(line.strip()); continue
        q = p[6].split()[-1] if len(p) > 6 else ""
        extra = f"  probe {int(q) / 1000:g}" if q.lstrip("-").isdigit() and ("--krate" in sys.argv or "--seq" in sys.argv) else ""
        print(f"{p[0]:<32} {p[2]:<14} {per:7.2f} cycli/instr-sample  cpu {int(p[5].split()[-1]) / 10:5.1f}%{extra}")
    if "--keep" not in sys.argv:
        make(os.path.join(HERE, ".."), "flash")
        print("gewone firmware teruggezet")


if __name__ == "__main__":
    main()
