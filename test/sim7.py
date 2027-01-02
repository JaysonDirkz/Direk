"""Hulpmiddelen voor de Daisy-tests: C++-bibliotheek als subproces + float-referentie van de nodes."""
import math
import os
import struct
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT / "editor"))
import protocol as proto  # noqa: E402

SR = 48000.0


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def daisysp_dir():
    """De DaisySP-bron (map met Source/daisysp.h): $DAISYSP_DIR of de submodule; None als hij er niet is."""
    for d in (os.environ.get("DAISYSP_DIR"), ROOT / "third_party" / "DaisySP"):
        if d and (Path(d) / "Source" / "daisysp.h").is_file():
            return Path(d)
    return None


_EXE = {}
BOUNDS = ["-fsanitize=bounds", "-fsanitize-undefined-trap-on-error"]   # de kern stopt bij lezen of schrijven buiten een tabel (zonder extra bibliotheek)


def build_harness(dsp=False, defs=()):
    """Bouwt de harnas (een keer per proces en variant); dsp=True: met DaisySP (-DDIREK_DAISYSP); defs: extra -D's (bijv. poolgroottes)."""
    key = (dsp, tuple(defs))
    if key in _EXE:
        return _EXE[key]
    tmp = Path(tempfile.mkdtemp())
    exe = tmp / "harness7"
    lib = ROOT / "core"
    cmd = ["g++", "-std=c++14", "-O1", "-Wall", *BOUNDS, "-DDIREK_PROFILE_EACH_INSTR", "-I", str(lib), "-o", str(exe), str(ROOT / "test" / "harness7.cpp"), str(lib / "Engine.cpp")]
    if dsp:
        d = daisysp_dir()
        if d is None:
            raise RuntimeError("DaisySP niet gevonden: doe `git submodule update --init third_party/DaisySP`, of zet DAISYSP_DIR")
        src = sorted((d / "Source").rglob("*.cpp"))
        objs = [str(tmp / f"dsp{k}.o") for k in range(len(src))]
        # DaisySP los vertalen (zonder -Wall: niet onze waarschuwingen). _USE_MATH_DEFINES: MinGW (Windows) geeft M_E/M_PI anders niet bij -std=c++14
        flags = ["g++", "-std=c++14", "-O1", "-c", "-D_USE_MATH_DEFINES", "-I", str(d / "Source"), "-I", str(d / "Source" / "Utility")]
        with ThreadPoolExecutor(max(2, min(8, (os.cpu_count() or 4) // 2))) as pool:
            list(pool.map(lambda x: subprocess.run([*flags, "-o", x[0], str(x[1])], check=True), zip(objs, src)))
        # op de PC is er geen SDRAM: geef het grote deel van de pool 16 MB (veel delays), tenzij de test zelf iets kiest
        defs = list(defs) or ["DIREK_POOL_BIG_BYTES=16777216u"]
        cmd = cmd[:-1] + ["-DDIREK_DAISYSP", "-D_USE_MATH_DEFINES"] + [f"-D{d}" for d in defs] + ["-isystem", str(d / "Source"), str(lib / "Engine.cpp"), str(lib / "EngineDaisySP.cpp")] + objs
    else:
        cmd += [f"-D{d}" for d in defs]
    subprocess.run(cmd, check=True)
    _EXE[key] = exe
    return exe


class Harness7:
    def __init__(self, dsp=False, defs=()):
        exe = build_harness(dsp, defs)
        self.p = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.parser = proto.FrameParser()
        self.events, self.out, self.midi_out, self.sysex_out = [], [[] for _ in range(10)], [], []
        self.cells, self.plen, self.booted, self.flash, self.learning = [0.0] * proto.SPEC["limits"]["cells"], 0, None, 0, None
        self.timer = []                 # profiler: aan/uitzetten van de timer (setProfiler), in volgorde
        self.ovl = None                 # laatste OVLMODE (overloadMode())
        self.misc = []                  # overige regels (Host/FlashStore: HP, FSB, FSSTAT, FSPEEK)

    def cmd(self, line):
        self.p.stdin.write(line + "\nV\n")
        self.p.stdin.flush()
        while True:
            o = self.p.stdout.readline().strip()
            if o.startswith("VAL"):
                self.cells = [float(x) for x in o.split()[1:]]
            elif o.startswith("PLEN"):
                self.plen = int(o.split()[1])
                return self.cells
            elif o.startswith("TX "):
                for c, pl in self.parser.feed(bytes.fromhex(o[3:])):
                    self.events.append((c, pl))
            elif o.startswith("OUT "):
                parts = o.split()
                while len(self.out) <= int(parts[1]):       # 10..17: alleen met USB-audio (USBDECL 1)
                    self.out.append([])
                self.out[int(parts[1])] = [float(x) for x in parts[2:]]
            elif o.startswith("MO "):
                self.midi_out.append(tuple(int(x) for x in o.split()[1:]))
            elif o.startswith("SX "):
                self.sysex_out.append(bytes.fromhex(o[3:]))
            elif o.startswith("BOOT"):
                self.booted = bool(int(o.split()[1]))
            elif o.startswith("FLASH"):
                self.flash = int(o.split()[1])
            elif o.startswith("OVLMODE"):
                self.ovl = int(o.split()[1])
            elif o.startswith("TIMER"):
                self.timer.append(bool(int(o.split()[1])))
            elif o.startswith("LEARNING"):
                self.learning = bool(int(o.split()[1]))
            elif o == "":
                raise RuntimeError("harnas gestopt")
            else:
                self.misc.append(o)

    def send(self, frame):
        return self.cmd("F " + frame.hex())

    def send_all(self, frames):
        for f in frames:
            self.send(f)
        return self.cells

    def adc(self, ch, vals):
        self.cmd(f"ADC {ch} " + " ".join(f"{v:.9g}" for v in vals))

    def usb(self, ch, vals):
        self.cmd(f"UIN {ch} " + " ".join(f"{v:.9g}" for v in vals))

    def run(self, n=1):
        self.cmd(f"RUN {n}")
        return self.out

    def poll(self, ms):
        self.cmd(f"POLL {ms}")

    def errors(self):
        return [proto.decode_error(pl) for c, pl in self.events if c == proto.EVT["ERROR"]]

    def of(self, evt):
        return [pl for c, pl in self.events if c == proto.EVT[evt]]

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=5)


def _fl(x):
    return math.floor(x)


def _ib(x):
    x = max(-1e9, min(1e9, x))
    return int(math.floor(x))


def _fmod(a, b):
    return math.fmod(a, b)


def ref_bufidx(i, n, mode):
    """Index in een buffer van n plaatsen met een out-of-bounds-modus (clip/wrap/fold/zero); None = buiten (zero)."""
    if 0 <= i < n:
        return i
    if mode == "clip": return 0 if i < 0 else n - 1
    if mode == "wrap": return i % n
    if mode == "fold":
        if n == 1: return 0
        per = 2 * (n - 1)
        i %= per
        return per - i if i > n - 1 else i
    return None


def ref_op7(cname, v, st):
    """Referentie van een node in doubles. v = ingangen (al afgerond naar float32), st = toestand (lijst). -> (uitvoer, nieuwe toestand)."""
    st = list(st)
    a = v[0] if v else 0.0
    b = v[1] if len(v) > 1 else 0.0
    B = lambda x: 1.0 if x else 0.0                                   # noqa: E731
    if cname == "ADD": return a + b, st
    if cname == "SUB": return a - b, st
    if cname == "MUL": return a * b, st
    if cname == "DIV": return (0.0 if b == 0 else a / b), st
    if cname == "MOD": return (0.0 if b == 0 else _fmod(a, b)), st
    if cname == "NEG": return -a, st
    if cname == "ABS": return abs(a), st
    if cname == "EQ": return B(a == b), st
    if cname == "NE": return B(a != b), st
    if cname == "LT": return B(a < b), st
    if cname == "GT": return B(a > b), st
    if cname == "LE": return B(a <= b), st
    if cname == "GE": return B(a >= b), st
    if cname == "LAND": return B(a != 0 and b != 0), st
    if cname == "LOR": return B(a != 0 or b != 0), st
    if cname == "LNOT": return B(a == 0), st
    if cname == "BAND": return float(_ib(a) & _ib(b)), st
    if cname == "BOR": return float(_ib(a) | _ib(b)), st
    if cname == "BXOR": return float(_ib(a) ^ _ib(b)), st
    if cname == "BNOT": return float(~_ib(a)), st
    if cname == "SHL": return float(_ib(a) * (1 << max(0, min(15, _ib(b))))), st
    if cname == "SHR": return float(_ib(a) >> max(0, min(15, _ib(b)))), st
    if cname == "SEL": return (v[1] if a != 0 else v[2]), st
    if cname == "MIN": return min(a, b), st
    if cname == "MAX": return max(a, b), st
    if cname == "CLIP":
        x = v[1] if a < v[1] else a
        return (v[2] if x > v[2] else x), st
    if cname == "WRAP":
        r = v[2] - v[1]
        if r <= 0: return v[1], st
        t = _fmod(a - v[1], r)
        return v[1] + (t + r if t < 0 else t), st
    if cname == "FOLD":
        r = v[2] - v[1]
        if r <= 0: return v[1], st
        t = _fmod(a - v[1], 2 * r)
        if t < 0: t += 2 * r
        if t > r: t = 2 * r - t
        return v[1] + t, st
    if cname == "MAP":
        d = v[2] - v[1]
        return (v[3] if d == 0 else v[3] + (a - v[1]) * (v[4] - v[3]) / d), st
    if cname == "SLIDE":
        y = st[0]
        s = v[1] if a > y else v[2]
        y = a if (s <= 1 or a == y) else y + (a - y) / s
        return y, [y]
    if cname == "Z": return (st[0] if st else 0.0), [a]               # een sample vertraging
    if cname == "NUM": return a, st
    if cname == "SELECTOR": return (v[1 + int(a)] if 0 <= a < 8 else 0.0), st     # v = [kies, ingang 1..8]
    if cname == "GATE": return (v[1] if 0 <= a < 1 else 0.0), st                   # v = [kies, signaal]; dit is uitgang 1
    if cname == "DELTA": return a - st[0], [a]
    if cname == "CHANGE": return (1.0 if a > st[0] else (-1.0 if a < st[0] else 0.0)), [a]
    if cname == "COUNTER":                     # telt op en geeft meteen de nieuwe stand; toestand = afstand tot min; reset > 0: naar min
        t, r = st[0], f32(v[2] - v[1])
        if v[3] > 0 or not r > 0:
            t = 0.0
        else:
            t = f32(t + a)
            if not (0 <= t < r):
                t = _fmod(t, r)
                t = f32(t + r) if t < 0 else t
                if not (0 <= t < r): t = 0.0
        return f32(v[1] + t), [t]
    if cname == "SAH":
        x = v[1] if a != 0 else st[0]
        return x, [x]
    if cname in ("POSDELTA", "NEGDELTA"):
        d, r = a - st[0], v[2] - v[1]
        if r > 0:
            if cname == "POSDELTA" and d < 0: d += r
            if cname == "NEGDELTA" and d > 0: d -= r
        return d, [a]
    if cname == "S2MS": return a * (1000.0 / SR), st
    if cname == "MS2S": return a * (SR / 1000.0), st
    if cname in ("MS2HZ", "HZ2MS"): return (0.0 if a == 0 else 1000.0 / a), st
    if cname in ("S2HZ", "HZ2S"): return (0.0 if a == 0 else SR / a), st
    if cname == "ACC":
        c = st[0] + a
        c = v[1] if c < v[1] else c
        c = v[2] if c > v[2] else c
        return c, [c]
    if cname == "LATCH":
        cur = v[1] > 0
        x = a if (cur and st[1] == 0) else st[0]
        return x, [x, 1.0 if cur else 0.0]
    if cname in ("PHASOR", "LFO"):
        t = st[0] + a / SR
        t -= math.floor(t)
        if cname == "PHASOR":
            t = 0.0 if v[2] > 0 else t
            return t + v[1] - math.floor(t + v[1]), [t, 0.0]
        return (t * 2 if t < 0.5 else (1 - t) * 2), [t, 0.0]
    if cname == "SIN": return math.sin(2 * math.pi * (a - math.floor(a))), st
    if cname == "MTOF": return 440.0 * 2 ** ((a - 69) / 12), st
    raise KeyError(cname)
