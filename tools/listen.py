#!/usr/bin/env python3
"""Luistert naar een patch: neemt op, meet en tekent een spectrogram, zodat je een fout in het geluid kunt zien en vergelijken.

    listen.py pc <patch>              de echte kern op de pc (g++ voor de pc; geen Daisy nodig)
    listen.py daisy <patch>           de Daisy, digitaal via USB-audio, en daarna vergelijken met de kern op de pc
    listen.py kabel                   de echte uitgangen: kabels van audio.out 0 en 1 naar audio.in 0 en 1 van dezelfde Daisy
    listen.py meet <opname.wav>       alleen meten
    listen.py vergelijk <a> <b>       twee opnames (.wav) op elkaar leggen en het verschil meten

    --poort COM7           voor `daisy` en `kabel`, verplicht: welke Daisy; andere blijven met rust
    --sec 5                hoe lang
    --in sinus:220         signaal op alle ingangen: stil, sinus[:Hz], sweep, ruis, of een .wav (48 kHz)
    --stand volume=0.3     zet een knop of slider (label of nummer van de box); mag vaker
    --kanalen 0,1          voor `kabel`: welke twee kanalen (uitgang n zit aan ingang n)
    --uit <map>            waar de .wav, .png en .json komen (gewoon build/geluid)

Nodig: numpy, en voor de Daisy ook sounddevice en pyserial. Alleen patches op 48 kHz.
Op de Daisy worden audio.in en audio.out vervangen door usb.in en usb.out (hooguit 4 om 4): uit de echte uitgangen komt dus niets (bij `kabel` wel: toon en sweep tot -1 dB, dus geen luidsprekers aansluiten). Hij stuurt geen
SAVE. Toevalsboxen (noise, dsy.maytrig, ...) loten op de Daisy anders dan op de pc; die patches zijn dus nooit helemaal gelijk. Vooraf komt er een reservekopie van wat er draait in de uitvoermap; na afloop start de Daisy opnieuw en gaat terug wat er dan anders is."""
import argparse
import hashlib
import json
import math
import pickle
import queue
import shutil
import struct
import sys
import time
import wave
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "editor"), str(ROOT / "test")]
import patchfile                                                       # noqa: E402
import protocol as proto                                               # noqa: E402
from compiler import Device, Graph                                     # noqa: E402

SR, USB = 48000, 4                                                     # USB: kanalen heen en terug
STANDARD = {"usb_in": USB, "usb_out": USB}


# ---- meten ---------------------------------------------------------------------------------------------------------------
def db(x):
    return round(20 * math.log10(max(float(x), 1e-7)), 1)


def runs(mask, least):
    """[(begin, lengte)] van stukken van minstens `least` keer True achter elkaar."""
    e = np.flatnonzero(np.diff(np.concatenate(([0], mask.astype(np.int8), [0]))))
    return [(int(a), int(b - a)) for a, b in zip(e[::2], e[1::2]) if b - a >= least]


def moving(x, n):
    """Gemiddelde over n samples rond elk sample."""
    c = np.cumsum(np.concatenate(([0.0], x)))
    i = np.arange(len(x))
    lo, hi = np.maximum(i - n // 2, 0), np.minimum(i + n // 2 + 1, len(x))
    return (c[hi] - c[lo]) / (hi - lo)


def find_gaps(x):
    """Gaten: minstens een halve ms stil op een waarde (op 3 stapjes van 16 bits na: Windows doet er ruis bij), midden in geluid: de ms ervoor en
    erna beweegt het nog duidelijk. Stilte na een klank die uitsterft telt dus niet; een klank die in een keer afgekapt wordt wel."""
    w, out = 24, []
    if len(x) < 4 * w:
        return out
    v = np.lib.stride_tricks.sliding_window_view(x, w)
    for a, n in runs(v.max(1) - v.min(1) < 3.5 / 32768, 1):
        n += w - 1
        pre, post = x[max(0, a - 48):a], x[a + n:a + n + 48]
        if len(pre) > 20 and len(post) > 20 and min(np.std(pre), np.std(post)) > 3e-3:
            out.append((a, n))
    return out


def find_clicks(x):
    """Sprongen die niet bij het geluid eromheen passen: de vierde afgeleide steekt ver boven die van de 20 ms eromheen uit. Een aanslag of
    een langzame blokgolf telt dus ook mee; vergelijk met een goede opname om te weten of het een fout is."""
    d = np.abs(np.diff(x, 4))
    if not len(d):
        return []
    level = np.sqrt(moving(d * d, 960))
    hit = np.flatnonzero((d > 12 * level) & (d > 2e-3))
    return [int(h) + 2 for k, h in enumerate(hit) if k == 0 or h - hit[k - 1] > 240]


def tone(x):
    """(toonhoogte in Hz, rest in dB) van een stuk van hooguit 65536 samples uit het midden. De rest is alles wat geen veelvoud van de
    toon is (aliasing, ruis, brom), tegenover het geheel; die zegt alleen iets bij een enkele, vaste toon."""
    n = min(65536, 1 << int(math.log2(max(len(x), 2))))
    if n < 4096:
        return None, None
    at = (len(x) - n) // 2
    t = 2 * np.pi * np.arange(n) / n
    w = 0.35875 - 0.48829 * np.cos(t) + 0.14128 * np.cos(2 * t) - 0.01168 * np.cos(3 * t)       # Blackman-Harris: lekt onder -92 dB
    s = x[at:at + n]
    p = np.abs(np.fft.rfft((s - s.mean()) * w)) ** 2
    p[:5] = 0
    if p.max() < 1e-10 * n:
        return None, None
    k = int(p.argmax())
    if not 0 < k < len(p) - 1:
        return None, None
    a, b, c = np.log(p[k - 1:k + 2] + 1e-30)
    f = k + 0.5 * (a - c) / (a - 2 * b + c)
    rest = p.copy()
    for h in range(1, int(len(p) / f) + 1):
        m, r = f * h, 5 + 0.02 * h
        rest[max(0, int(m - r)):int(m + r) + 2] = 0
    return round(f * SR / n, 3), round(10 * math.log10(max(rest.sum() / p.sum(), 1e-14)), 1)


def measure(x):
    """Alle metingen van een kanaal; tijden in seconden."""
    bad = ~np.isfinite(x)
    x = np.where(bad, 0, x).astype(float)
    hz, rest = tone(x)
    clicks, gaps = find_clicks(x), find_gaps(x)
    return {"piek_db": db(np.abs(x).max(initial=0)), "rms_db": db(np.sqrt(np.mean(x * x))) if len(x) else -140.0, "dc": round(float(x.mean()), 5) if len(x) else 0.0,
            "toon_hz": hz, "rest_db": rest, "vastgelopen": sum(n for _, n in runs(np.abs(x) >= 0.99996, 2)), "ongeldig": int(bad.sum()),
            "klikken": len(clicks), "klik_op": [round(c / SR, 4) for c in clicks[:20]],
            "gaten": len(gaps), "gat_op": [[round(a / SR, 4), n] for a, n in gaps[:20]]}


def compare(a, b):
    """Legt b op a (zelfde geluid, andere starttijd) en meet het verschil per kanaal. `verschil_db` is tegenover het geluid zelf."""
    k = int(np.argmax([np.sum(c * c) for c in a]))                     # op het luidste kanaal uitlijnen
    n = 1 << (len(a[k]) + len(b[k])).bit_length()
    c = np.fft.irfft(np.fft.rfft(b[k], n) * np.conj(np.fft.rfft(a[k], n)), n)
    lag = int(c.argmax())
    lag -= n if lag > n // 2 else 0
    out = []
    for x, y in zip(a, b):
        y = y[lag:] if lag >= 0 else np.concatenate((np.zeros(-lag), y))
        m = min(len(x), len(y))
        x, y = x[:m], y[:m]
        e = float(np.dot(x, x))
        if e < 1e-9 * max(m, 1):
            out.append({"stil": True, "ander_db": db(np.abs(y).max(initial=0))})
            continue
        d = y - x
        worst = int(np.abs(d).argmax())
        out.append({"sterkte": round(float(np.dot(x, y)) / e, 5), "verschil_db": round(10 * math.log10(max(float(np.dot(d, d)) / e, 1e-14)), 1),
                    "grootste": round(float(abs(d[worst])), 6), "grootste_op": round(worst / SR, 4), "samen_s": round(m / SR, 2)})
    return {"verschoven_samples": lag, "kanalen": out}


# ---- bestanden -----------------------------------------------------------------------------------------------------------
def write_wav(path, chans):
    x = np.clip(np.nan_to_num(np.stack(chans, 1)), -1, 32767 / 32768)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(x.shape[1])
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(np.round(x * 32768).astype("<i2").tobytes())


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2 or w.getframerate() != SR:
            raise SystemExit(f"{path}: alleen 16 bits op {SR} Hz")
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, w.getnchannels())
    return [c / 32768 for c in x.T.astype(float)]


DIGITS = {c: r.split() for c, r in {"0": "111 101 101 101 111", "1": "010 110 010 010 111", "2": "111 001 111 100 111", "3": "111 001 111 001 111", "4": "101 101 111 001 001",
                                    "5": "111 100 111 001 111", "6": "111 100 111 101 111", "7": "111 001 010 010 010", "8": "111 101 111 101 111", "9": "111 101 111 001 111",
                                    ".": "000 000 000 000 010", "k": "100 101 110 101 101", "s": "011 100 010 001 110"}.items()}


def label(img, x, y, text):
    for c in text:
        for r, row in enumerate(DIGITS[c]):
            for k, v in enumerate(row):
                if v == "1":
                    img[y + 2 * r:y + 2 * r + 2, x + 2 * k:x + 2 * k + 2] = 255
        x += 8


def write_png(path, img):
    h, w, _ = img.shape
    raw = b"".join(b"\0" + row.tobytes() for row in img)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))      # noqa: E731
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def picture(path, chans, width=1100, high=256):
    """Per kanaal de golfvorm met daaronder het spectrogram: 0 tot 24 kHz recht omhoog, zwart -110 dB tot geel 0 dB."""
    rows, n, left = [], 1024, 40
    stops = np.array([[0, 0, 0], [60, 10, 110], [190, 40, 90], [250, 140, 20], [255, 255, 170]], float)
    for x in chans:
        x = np.nan_to_num(x)
        x = np.pad(x, (0, max(0, 4 * n - len(x))))
        edge = np.linspace(0, len(x), width + 1).astype(int)
        top = np.full((80, left + width, 3), 20, np.uint8)
        for k in range(width):
            s = np.clip(x[edge[k]:max(edge[k + 1], edge[k] + 1)], -1, 1)
            top[int(39.5 - 39 * s.max()):int(39.5 - 39 * s.min()) + 1, left + k] = (90, 200, 255)
        at = np.linspace(0, len(x) - n, width).astype(int)
        m = np.abs(np.fft.rfft(x[at[:, None] + np.arange(n)] * np.hanning(n), axis=1))[:, :512] / (n / 4)
        lev = np.clip(1 + 20 * np.log10(m + 1e-9) / 110, 0, 1).T[::-1].reshape(high, 512 // high, width).max(1)
        rgb = np.stack([np.interp(lev, np.linspace(0, 1, 5), stops[:, c]) for c in range(3)], 2)
        bot = np.zeros((high, left + width, 3), np.uint8)
        bot[:, left:] = rgb
        for khz in (5, 10, 15, 20):
            y = high - int(high * khz / 24)
            bot[y, left::8] = 130
            label(bot, 4, y - 5, f"{khz}k")
        step = next(s for s in (0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60) if len(x) / SR / s <= 12 or s == 60)
        for k in range(1, int(len(x) / SR / step) + 1):
            px = left + int(k * step * SR / len(x) * width)
            if px < left + width - 40:
                top[::4, px] = 130
                label(top, px + 3, 2, f"{k * step:g}s")
        rows += [top, bot, np.full((6, left + width, 3), 90, np.uint8)]
    write_png(path, np.concatenate(rows))


def report(name, chans, out, extra=None):
    """Bewaart .wav, .png en .json, en print de metingen."""
    out.mkdir(parents=True, exist_ok=True)
    res = {"seconden": round(len(chans[0]) / SR, 2), "kanalen": [measure(c) for c in chans], **(extra or {})}
    write_wav(out / f"{name}.wav", chans)
    picture(out / f"{name}.png", chans)
    (out / f"{name}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{out / name}.wav/.png/.json")
    for k, m in enumerate(res["kanalen"]):
        show(k, m)
    return res


def show(k, m):
    print(f"  kanaal {k}: piek {m['piek_db']} dB, rms {m['rms_db']} dB, dc {m['dc']}, toon {m['toon_hz']} Hz, rest {m['rest_db']} dB, klikken {m['klikken']} {m['klik_op'][:4]}, "
          f"gaten {m['gaten']} {m['gat_op'][:4]}, vastgelopen {m['vastgelopen']}, ongeldig {m['ongeldig']}")


# ---- patch en testsignaal ------------------------------------------------------------------------------------------------
def load_patch(path, settings=()):
    """De patch als dict, met de standen uit --stand (label of nummer van een box op het hoogste niveau)."""
    text = Path(path).read_text(encoding="utf-8")
    data = patchfile.loads(text)
    if data.get("samplerate", SR) != SR:
        raise SystemExit("alleen patches op 48 kHz")
    names = {str(n.get("label")): n["id"] for n in json.loads(text)["nodes"] if n.get("label")}
    for s in settings:
        name, _, v = s.rpartition("=")
        uid = names.get(name, int(name) if name.isdigit() else None)
        box = next((n for n in data["nodes"] if n["uid"] == uid), None)
        if box is None:
            raise SystemExit(f"--stand: geen box '{name}'; er zijn {', '.join(names) or 'geen labels'}")
        box["val"] = float(v)
    return data


def every(data):
    for n in data["nodes"]:
        yield n
        if n.get("sub"):
            yield from every(n["sub"])


def to_usb(data):
    """Dezelfde patch met usb.in/usb.out in plaats van audio.in/audio.out. -> (patch, {usb-kanaal: naam van de uitgang})"""
    data = json.loads(json.dumps(data))
    nodes = list(every(data))
    for n in nodes:
        if n["type"] in ("bus.audio.in", "bus.audio.out"):
            raise SystemExit(f"{n['type']} kan niet via USB; gebruik `pc`")
        if n["type"] in ("audio.in", "audio.out", "usb.in", "usb.out") and n["args"] and not isinstance(n["args"][0], (int, float)):
            raise SystemExit(f"{n['type']}: het kanaal moet een getal zijn")
    chan = lambda n: int(n["args"][0]) if n["args"] else 0             # noqa: E731
    names = {chan(n): f"usb.out {chan(n)}" for n in nodes if n["type"] == "usb.out"}
    names = {c: t for c, t in names.items() if c < USB}
    place = {}
    for c in sorted({chan(n) for n in nodes if n["type"] == "audio.out"}):
        free = next((k for k in range(USB) if k not in names), None)
        if free is None:
            print(f"audio.out {c}: geen kanaal meer vrij, niet opgenomen")
        else:
            place[c], names[free] = free, f"audio.out {c}"
    for n in nodes:
        if n["type"] == "audio.in":
            n.update(type="usb.in", args=[chan(n) % USB])
        elif n["type"] == "audio.out":
            n.update(type="usb.out", args=[place.get(chan(n), 7)])     # 7 bestaat niet bij 4 om 4: stil
    if not names:
        raise SystemExit("de patch heeft geen audio.out of usb.out")
    return dict(data, **STANDARD), dict(sorted(names.items()))


def test_signal(kind, n):
    """Het signaal voor de ingangen, op 16 bits zoals over USB."""
    t = np.arange(n) / SR
    name, _, arg = kind.partition(":")
    if name == "stil":
        x = np.zeros(n)
    elif name == "sinus":
        x = 0.5 * np.sin(2 * np.pi * float(arg or 220) * t)
    elif name == "sweep":                                              # 20 Hz tot 20 kHz, elk octaaf even lang
        r = math.log(1000)
        x = 0.5 * np.sin(2 * np.pi * 20 * (n / SR) / r * (np.exp(t / (n / SR) * r) - 1))
    elif name == "ruis":
        x = np.random.default_rng(1).uniform(-0.5, 0.5, n)
    else:
        x = np.resize(read_wav(kind)[0], n)
    return np.round(x * 32768) / 32768


# ---- laag 1: de kern op de pc --------------------------------------------------------------------------------------------
def harness():
    """sim7 met het testprogramma uit build/, dat alleen opnieuw gebouwd wordt als de bron anders is (bouwen duurt ruim een minuut)."""
    import sim7
    src = [*(ROOT / "core").glob("*.[ch]*"), ROOT / "test" / "harness7.cpp", ROOT / "test" / "sim7.py", *sorted((sim7.daisysp_dir() or ROOT / "core").rglob("*.[ch]*"))]
    mark = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(src) if p.is_file())).hexdigest()[:16]
    exe = ROOT / "build" / f"harness-{mark}.exe"
    if not exe.is_file():
        print("de kern voor de pc bouwen (ruim een minuut) ...", flush=True)
        made = sim7.build_harness(True)
        exe.parent.mkdir(exist_ok=True)
        for old in exe.parent.glob("harness-*.exe"):
            old.unlink()
        shutil.copy2(made, exe) if Path(made).is_file() else shutil.copy2(f"{made}.exe", exe)
    sim7._EXE[True, ()] = exe
    return sim7.Harness7(dsp=True)


def play_pc(data, sig):
    """Draait de patch in de echte kern. -> {uitgang 0..17: signaal} (10 en hoger: usb.out), alleen wat de patch gebruikt."""
    h = harness()
    try:
        h.cmd("USBDECL 1")
        h.cmd(f"GPIODECL {(1 << 31) - 1} 4095 3")
        h.events.clear()
        h.send(proto.msg_ping())
        dev = Device()
        dev.configure(proto.decode_pong(h.of("PONG")[-1]))
        block = int(data.get("blocksize", 48))                         # precies die van de Daisy: het block-rate deel tikt een keer per blok
        nin, nout = data.get("usb_in", 0), data.get("usb_out", 0)
        h.send(proto.msg_usb_audio(nin, nout))
        h.events.clear()
        h.send_all(dev.frames(dev.compile(Graph.from_dict(data))))
        silent, parts = not sig.any(), [[] for _ in range(18)]
        for at in range(0, len(sig) - block + 1, block):
            lines = [f"RUN {block}"]
            if not silent:
                text = " ".join(f"{v:.9g}" for v in sig[at:at + block])
                lines[:0] = [f"ADC {ch} {text}" for ch in range(10)] + [f"UIN {ch} {text}" for ch in range(nin)]
            h.p.stdin.write("\n".join(lines) + "\n")                    # zonder h.cmd: die haalt elke keer ook alle 4096 cellen op
            h.p.stdin.flush()
            while True:
                _, ch, *y = h.p.stdout.readline().split()              # "OUT <kanaal> <waarden>", voor 0 t/m 17
                parts[int(ch)].append(np.array(y, float))
                if ch == "17":
                    break
        h.cmd("POLL 1000")
        if h.errors():
            raise SystemExit(f"de kern meldt: {h.errors()}")
    finally:
        h.close()
    return {ch: np.concatenate(p) for ch, p in enumerate(parts) if p and len(p[0])}


def used_outputs(data):
    out = set()
    for n in every(data):
        if n["type"] in ("audio.out", "bus.audio.out", "usb.out"):
            out |= {int(a) + (10 if n["type"] == "usb.out" else 0) for a in (n["args"] or [0]) if isinstance(a, (int, float))}
    return out


# ---- laag 2: de Daisy ----------------------------------------------------------------------------------------------------
class Board:
    """De verbinding met de Daisy, met een reservekopie van wat er draaide."""

    def __init__(self, port):
        import link
        self.link = link
        found = {p.device: where for p, where in self.daisies()}
        if port not in found:
            raise SystemExit(f"geen Daisy op {port}; gevonden: {', '.join(found) or 'geen'}")
        self.where = found[port]
        self.l = link.SerialLink(port)

    def daisies(self):
        """[(poort, USB-aansluiting)]. Niet op serienummer: met USB-audio geeft Windows er soms een verzonnen nummer aan (gezien 2027-01-01). De
        aansluiting blijft gelijk als de COM-poort na opnieuw aanmelden een ander nummer krijgt."""
        return [(p, (p.location or "").split(":")[0]) for p in self.link.list_ports.comports() if (p.vid, p.pid) == (0x0483, 0x5740)]

    def ports(self):
        """De poort van deze Daisy; een andere, waar misschien iemand mee bezig is, telt niet mee."""
        return [p.device for p, where in self.daisies() if where and where == self.where]

    def wait(self, kind, t=2.0, seen=None):
        end = time.monotonic() + t
        while time.monotonic() < end:
            try:
                ev = self.l.events.get(timeout=0.05)
            except queue.Empty:
                continue
            if seen is not None:
                seen.append(ev)
            if ev[0] == kind:
                return ev
            if ev[0] == "closed":
                raise RuntimeError(f"de poort is weg: {ev[1]}")
        return None

    def pong(self, t=2.0):
        self.l.ping()
        ev = self.wait("pong", t)
        return ev and ev[1]

    def reopen(self, t=20):
        """Na opnieuw aanmelden of herstarten, misschien op een andere poort."""
        self.l.close()
        time.sleep(1.5)
        end, why = time.monotonic() + t, "geen antwoord"
        while time.monotonic() < end:
            found = self.ports()
            if len(found) == 1:
                try:
                    self.l = self.link.SerialLink(found[0])
                    p = self.pong(1)
                    if p:
                        return p
                    self.l.close()
                except Exception as e:                                 # de poort komt en gaat nog
                    why = e
            time.sleep(0.3)
        raise RuntimeError(f"de Daisy komt niet terug: {why}")

    def usb_audio(self, n_in, n_out):
        self.l.usb_audio(n_in, n_out)
        time.sleep(0.7)
        return self.reopen()

    def dump(self):
        from dumpread import DumpReader
        p = self.pong()
        if not p or p["version"] != proto.SPEC["protocol_version"]:
            raise RuntimeError(f"de Daisy antwoordt niet, of de firmware heeft een ander protocol dan {proto.SPEC['protocol_version']}: {p}")
        r = DumpReader(p["prog_bytes"], p["cells"], p["meta_bytes"])
        self.l._send(r.start(time.time()))
        end = time.monotonic() + 30
        while not (r.done or r.failed) and time.monotonic() < end:
            f = None
            try:
                ev = self.l.events.get(timeout=0.02)
                if ev[0] == "dump":
                    f = r.feed(ev[1], ev[2], time.time())
            except queue.Empty:
                pass
            f = f or r.tick(time.time())
            if f:
                self.l._send(f)
        if not r.done:
            raise RuntimeError("uitlezen van de Daisy mislukt")
        d = {k: getattr(r, k) for k in ("prog", "cells", "meta", "rate", "block", "usb", "ovl", "watch", "ctrl")}
        return dict(d, pong=p, keep=self._keep(d, p))

    @staticmethod
    def _keep(d, pong):
        """De cellen met standen en constanten; de rest is toestand die vanzelf verandert."""
        from patchpack import unpack_patch
        dev = Device()
        dev.configure(pong)
        dev.adopt(len(d["prog"]), d["watch"], d["prog"], d["cells"], d["meta"], d["ctrl"])
        rec = unpack_patch(d["meta"])
        if rec:
            try:
                dev.recall(rec, d["prog"], d["cells"])
            except Exception:                                          # patch gewijzigd en niet bewaard: de indeling van adopt() geldt
                pass
        return sorted(dev._s.shadow)

    def restore(self, was):
        """Herstart (dan laadt de Daisy zijn bewaarde patch) en zet terug wat daarna nog anders is dan vooraf. -> tekst voor het verslag"""
        try:
            self.l._send(b"\0DXC-RESET\0")
        except Exception:                                              # de poort was al weg
            self.reopen()
            self.l._send(b"\0DXC-RESET\0")
        self.reopen()

        def differs(d):
            return [k for k in ("prog", "meta", "rate", "block", "usb", "ovl", "watch", "ctrl") if d[k] != was[k]] + \
                [a for a in was["keep"] if d["cells"][a] != was["cells"][a]][:5]
        bad = differs(self.dump())
        if not bad:
            return "herstart; alles is weer zoals vooraf"
        first = bad
        if (was["rate"], was["block"]) != (48000, 48) or "rate" in bad or "block" in bad:
            self.l.audio(was["rate"], was["block"])
            time.sleep(0.5)
        if "usb" in bad:
            self.usb_audio(*was["usb"])
        prog, meta = was["prog"], was["meta"].rstrip(b"\0")
        fr = [proto.msg_overload(was["ovl"]), proto.msg_reset()] + [proto.msg_mem_write(a, [was["cells"][a]]) for a in was["keep"]]
        fr += [proto.msg_prog_write(o, prog[o:o + 64]) for o in range(0, len(prog), 64)] + [proto.msg_prog_commit(len(prog), was["watch"], was["ctrl"])]
        self.l.send_frames(fr)
        self.wait("committed", 3)
        self.l.send_frames([proto.msg_meta_write(o, meta[o:o + 64]) for o in range(0, len(meta), 64)])
        bad = differs(self.dump())
        if bad:
            raise RuntimeError(f"terugzetten lukte niet helemaal, nog anders: {bad}")
        return f"herstart; niet alles was bewaard ({first}), dat is teruggezet"


def sound_card(sd, t=12):
    """De invoer en uitvoer van de Daisy bij WASAPI; Windows heeft soms een paar seconden nodig."""
    end = time.monotonic() + t
    while True:
        sd._terminate()                                                # anders kent PortAudio een nieuw apparaat niet
        sd._initialize()
        api = next(k for k, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"])
        devs = [(k, d) for k, d in enumerate(sd.query_devices()) if d["hostapi"] == api and "Direk" in d["name"]]
        i = [k for k, d in devs if d["max_input_channels"] == USB]
        o = [k for k, d in devs if d["max_output_channels"] == USB]
        if len(i) > 1 or len(o) > 1:
            raise RuntimeError("er is meer dan een Daisy met USB-audio; zet die van de andere uit")
        if i and o:
            return i[0], o[0]
        if time.monotonic() > end:
            raise RuntimeError(f"Windows toont de geluidskaart van de Daisy niet ({[d['name'] for _, d in devs]})")
        time.sleep(0.5)


def play_daisy(data, sig, out, port, trim=True):
    """Speelt sig (een kanaal voor alles, of 4 naast elkaar) naar de Daisy, zet tijdens de opname de patch erop, en neemt op.
    trim: laat de opname beginnen bij het eerste geluid. -> (4 kanalen, gegevens voor het verslag)"""
    import sounddevice as sd
    graph = Graph.from_dict(data)
    Device().compile(graph)                                            # een fout in de patch: voordat er iets met de Daisy gebeurt
    b = Board(port)
    was, info = None, {}
    try:
        was = b.dump()
        out.mkdir(parents=True, exist_ok=True)
        spare = out / time.strftime("reserve-%Y%m%d-%H%M%S.pickle")
        spare.write_bytes(pickle.dumps(was))
        print(f"reservekopie van wat er draaide: {spare}")
        b.l.audio(SR, data.get("blocksize", 48))
        time.sleep(0.5)
        pong = b.usb_audio(USB, USB)
        time.sleep(4)                                                  # Windows laat een nieuwe geluidskaart soms even weg
        dev_in, dev_out = sound_card(sd)
        lead = SR
        play = np.zeros((lead + len(sig) + SR, USB), np.int16)
        play[lead:lead + len(sig)] = np.round(sig * 32768).clip(-32768, 32767).astype(np.int16).reshape(len(sig), -1)
        rec, pos, sent, flags = np.zeros_like(play), [0], [0], []

        def take(data, n, _time, status):
            if status:
                flags.append(f"opname: {status}")
            m = min(n, len(rec) - pos[0])
            rec[pos[0]:pos[0] + m] = data[:m]
            pos[0] += m

        def give(data, n, _time, status):
            if status:
                flags.append(f"afspelen: {status}")
            m = min(n, len(play) - sent[0])
            data[:m], data[m:] = play[sent[0]:sent[0] + m], 0
            sent[0] += m

        dev, seen = Device(), []
        dev.configure(pong)
        frames = dev.frames(dev.compile(graph))
        same = dict(samplerate=SR, channels=USB, dtype="int16", latency=0.1)
        # Afspelen exclusief, zodat er geen ander geluid van de computer bij komt. Opnemen kan op Windows met 4 kanalen alleen gedeeld.
        with sd.InputStream(device=dev_in, callback=take, **same) as s, \
                sd.OutputStream(device=dev_out, callback=give, extra_settings=sd.WasapiSettings(exclusive=True), **same):
            end = time.monotonic() + 5
            while pos[0] < lead // 2 and time.monotonic() < end:
                time.sleep(0.01)
            b.l.send_frames(frames)
            started = pos[0]
            if not b.wait("committed", 3, seen):
                raise RuntimeError(f"de Daisy nam de patch niet over: {[e for e in seen if e[0] == 'error']}")
            b.wait("stats", 2)                                         # deze gaat deels nog over de vorige patch
            seen = [e for e in seen if e[0] != "stats"]
            end = time.monotonic() + len(play) / SR + 5
            while pos[0] < len(rec) and s.active and time.monotonic() < end:
                b.wait("stats", 0.3, seen)
        if pos[0] < len(play):
            raise RuntimeError(f"de opname stopte na {pos[0] / SR:.1f} s {flags}; ziet Windows deze geluidskaart voor het eerst, probeer het dan nog eens")
        stats = [e[1] for e in seen if e[0] == "stats"]
        info = {"cpu_procent": round(100 * max([s["max_load_us"] * SR / s["blocksize"] / 1e6 for s in stats] or [0]), 1), "te_laat": sum(s["overruns"] for s in stats),
                "fouten": [e[1:] for e in seen if e[0] in ("error", "fault")], "opname_haperde": flags}
        if not trim:
            return [c / 32768 for c in rec[started:].T.astype(float)], info
        loud = np.flatnonzero((np.abs(rec[started:].astype(int)) > 4).any(1))      # Windows doet er ruis van een paar stapjes bij
        at = started + (max(0, int(loud[0]) - 48) if len(loud) else 0)
        return [c / 32768 for c in rec[at:at + len(sig)].T.astype(float)], info
    finally:
        if was is not None:
            try:
                print("Daisy:", b.restore(was))
            except Exception as e:
                print(f"LET OP: de Daisy is niet teruggezet ({e}); de reservekopie staat in {out}")
        b.l.close()


# ---- laag 3: de echte uitgangen, met een kabel terug naar de ingangen ----------------------------------------------------
HZ, PART = 997, 48000                                                  # toon van de proef; samples per stuk, met 0,25 s stilte ertussen
PARTS = ("stil", "links", "rechts", "-20", "-6", "-1", "sweep")


def cable_patch(pair):
    """USB naar de twee uitgangen, de twee ingangen terug, en op usb.out 2 en 3 wat er de Daisy in kwam (de digitale kopie)."""
    a, b = pair
    boxes = [("usb.in", 0), ("usb.in", 1), ("audio.out", a), ("audio.out", b), ("audio.in", a), ("audio.in", b), *(("usb.out", k) for k in range(4))]
    return dict({"version": 2, "nodes": [{"uid": k + 1, "type": t, "args": [c]} for k, (t, c) in enumerate(boxes)],
                 "links": [[1, 3, 0], [2, 4, 0], [5, 7, 0], [6, 8, 0], [1, 9, 0], [2, 10, 0]]}, **STANDARD)


def cable_signal():
    """-> (signaal van 4 kanalen, {stuk: (begin, lengte)})"""
    t, rows, where, at = np.arange(PART) / SR, [], {}, 0
    edge = np.minimum(1, np.minimum(np.arange(PART), np.arange(PART)[::-1]) / 480)       # 10 ms in en uit, anders klikt het
    tone_, no = np.sin(2 * np.pi * HZ * t) * edge, np.zeros(PART)
    for name in PARTS:
        x = {"links": (0.5 * tone_, no), "rechts": (no, 0.5 * tone_), "stil": (no, no)}.get(name)
        if name == "sweep":
            x = (test_signal("sweep", 3 * PART) * np.interp(np.arange(3 * PART), [0, 480, 3 * PART - 240, 3 * PART - 1], [0, 1, 1, 0]),) * 2
        elif x is None:
            x = (10 ** (float(name) / 20) * tone_,) * 2
        where[name] = (at, len(x[0]))
        rows.append(np.pad(np.stack([*x, no[:1].repeat(len(x[0])), no[:1].repeat(len(x[0]))], 1), ((0, SR // 4), (0, 0))))
        at += len(rows[-1])
    return np.concatenate(rows), where


def sine_quality(x):
    """(sterkte in dB, vervorming in dB, ruis in dB) van de toon van HZ in het midden van x; vervorming (2e t/m 10e boventoon) en ruis
    (de rest, 20 Hz tot 20 kHz) tegenover de toon."""
    n = 32768
    s = x[(len(x) - n) // 2:][:n]
    w = 2 * np.pi * np.arange(n) / n
    w = 0.35875 - 0.48829 * np.cos(w) + 0.14128 * np.cos(2 * w) - 0.01168 * np.cos(3 * w)
    p = np.abs(np.fft.rfft((s - s.mean()) * w)) ** 2 / (n * np.sum(w * w) / 2)          # opgeteld: het vermogen
    f = np.arange(len(p)) * SR / n
    p[(f < 20) | (f > 20000)] = 0
    near = lambda h: np.abs(f - h * HZ) < 9                            # noqa: E731
    base, harm = p[near(1)].sum(), sum(p[near(h)].sum() for h in range(2, 11))
    ratio = lambda v: round(10 * math.log10(max(v / max(base, 1e-20), 1e-14)), 1)       # noqa: E731
    return round(10 * math.log10(max(2 * base, 1e-14)), 2), ratio(harm), ratio(p.sum() - base - harm)


def shift_of(x, y):
    """Hoeveel samples y later is dan x, op een fractie van een sample, en of hij omgekeerd is (-1)."""
    n = 1 << (len(x) + len(y)).bit_length()
    c = np.fft.irfft(np.fft.rfft(y, n) * np.conj(np.fft.rfft(x, n)), n)
    k = int(np.abs(c).argmax())
    a, b, d = (abs(c[(k + j) % n]) for j in (-1, 0, 1))
    return round((k if k < n // 2 else k - n) + 0.5 * (a - d) / (a - 2 * b + d), 2), int(np.sign(c[k]))


def response(x, y):
    """Frequentieverloop van y tegenover x in dB, ten opzichte van 1 kHz."""
    n = 1 << len(x).bit_length()
    f, px, py = np.arange(n // 2 + 1) * SR / n, np.abs(np.fft.rfft(x, n)) ** 2, np.abs(np.fft.rfft(y, n)) ** 2
    out = {}
    for hz in (1000, 30, 50, 100, 300, 3000, 10000, 15000, 19000):
        m = np.abs(np.log2(np.maximum(f, 1e-9) / hz)) < 1 / 12
        out[hz] = 10 * math.log10(max(py[m].sum(), 1e-20) / px[m].sum())
    return {str(hz): round(out[hz] - out[1000], 2) for hz in sorted(out)}


def cable_report(rec, sig, where):
    """Alle metingen van de kabelproef uit de 4 opgenomen kanalen."""
    same = compare([sig[:, 0]], [rec[2]])
    lag = same["verschoven_samples"]
    if lag < 0 or same["kanalen"][0].get("verschil_db", 0) > -40:      # de digitale kopie hoort gelijk te zijn aan wat er verstuurd is
        raise RuntimeError("de opname mist stukken: er gaan pakketten van USB-audio verloren (de digitale kopie klopt niet), dus metingen hieraan zeggen niets")
    rec = [np.pad(c[lag:lag + len(sig)], (0, max(0, len(sig) - len(c) + lag))) for c in rec]
    part = lambda c, name, more=0: rec[c][where[name][0]:where[name][0] + where[name][1] + more]       # noqa: E731
    solo = [[sine_quality(part(c, name))[0] for name in ("links", "rechts")] for c in (0, 1)]
    out = {"kanalen": [], "digitaal": {"ruis_db": db(np.std(part(2, "stil"))), "toon": sine_quality(part(2, "-1"))}}
    for c in (0, 1):
        src = int(solo[c][1] > solo[c][0])
        if solo[c][src] < -60:
            out["kanalen"].append({"geen_signaal": True, "hoogste_db": solo[c][src]})
            continue
        silent = part(c, "stil")[4800:]
        late, sign = shift_of(part(2 + src, "sweep", 4800), part(c, "sweep", 4800))
        tones = {n: sine_quality(part(c, n)) for n in ("-20", "-6", "-1")}
        m = [measure(part(c, n)[4800:-4800]) for n in ("-20", "-6", "-1")]
        out["kanalen"].append({
            "komt_van": src, "sterkte_db": round(tones["-20"][0] + 20, 2), "omgekeerd": sign < 0, "vertraging_samples": late, "vertraging_ms": round(late / SR * 1000, 3),
            "overspraak_db": round(solo[c][1 - src] - solo[c][src], 1), "ruis_db": db(np.std(silent)), "dc": round(float(silent.mean()), 5),
            "toon": {n: {"sterkte_db": q[0], "vervorming_db": q[1], "ruis_db": q[2]} for n, q in tones.items()},
            "verloop_db": response(part(2 + src, "sweep", 4800), part(c, "sweep", 4800)), "klikken": sum(x["klikken"] for x in m), "gaten": sum(x["gaten"] for x in m),
            "vastgelopen": sum(x["vastgelopen"] for x in m)})
    return out


def cable(pair, out, port):
    sig, where = cable_signal()
    rec, info = play_daisy(cable_patch(pair), sig, out, port, trim=False)
    name = f"kabel {pair[0]} {pair[1]}"
    write_wav(out / f"{name} ruw.wav", rec)                            # eerst bewaren: dan is een fout in het meten geen verloren opname
    res = cable_report(rec, sig, where)
    picture(out / f"{name}.png", rec[:3])
    (out / f"{name}.json").write_text(json.dumps({**res, **info}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{out / name}.png/.json; de digitale kopie zelf: ruis {res['digitaal']['ruis_db']} dB, toon -1 dB (sterkte, vervorming, ruis) {res['digitaal']['toon']}")
    for c, k in enumerate(res["kanalen"]):
        print(f"audio.in {pair[c]}:" + (f" geen signaal (hoogste {k['hoogste_db']} dB)" if "geen_signaal" in k else f" komt van audio.out {pair[k['komt_van']]}"))
        for what, v in k.items():
            if what not in ("komt_van", "geen_signaal", "hoogste_db"):
                print(f"   {what}: {v}")
    print(f"Daisy: cpu {info['cpu_procent']}%, te laat {info['te_laat']}, fouten {info['fouten']}, opname haperde {len(info['opname_haperde'])} keer")


# ---- opdrachten ----------------------------------------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wat", choices=("pc", "daisy", "kabel", "meet", "vergelijk"))
    ap.add_argument("bestand", nargs="*")
    ap.add_argument("--kanalen", default="0,1")
    ap.add_argument("--poort")
    ap.add_argument("--sec", type=float, default=5)
    ap.add_argument("--in", dest="signal", default="sinus:220")
    ap.add_argument("--stand", action="append", default=[])
    ap.add_argument("--uit", type=Path, default=ROOT / "build" / "geluid")
    a = ap.parse_args()
    if len(a.bestand) != {"vergelijk": 2, "kabel": 0}.get(a.wat, 1):
        ap.error("vergelijk heeft twee bestanden nodig, kabel geen, de rest een")
    if a.wat in ("daisy", "kabel") and not a.poort:
        ap.error("--poort is nodig (bijvoorbeeld COM7): zo raakt hij nooit een Daisy aan waar iemand anders mee bezig is")
    if a.wat == "kabel":
        pair = [int(x) for x in a.kanalen.split(",")]
        if len(pair) != 2 or pair[0] == pair[1]:
            ap.error("--kanalen: twee verschillende nummers, bijvoorbeeld 0,1")
        a.uit.mkdir(parents=True, exist_ok=True)
        cable(pair, a.uit, a.poort)
        return
    if a.wat == "meet":
        for k, c in enumerate(read_wav(a.bestand[0])):
            show(k, measure(c))
        return
    if a.wat == "vergelijk":
        print(json.dumps(compare(*map(read_wav, a.bestand)), indent=1))
        return
    name = Path(a.bestand[0]).stem
    data = load_patch(a.bestand[0], a.stand)
    sig = test_signal(a.signal, int(a.sec * SR))
    if a.wat == "pc":
        used = sorted(used_outputs(data))
        got = play_pc(data, sig)
        used = [c for c in used if c in got]
        if not used:
            raise SystemExit("de patch heeft geen uitgang om op te nemen")
        print("kanalen:", ", ".join(f"{k} = " + (f"usb.out {c - 10}" if c > 9 else f"audio.out {c}") for k, c in enumerate(used)))
        report(f"{name} pc", [got[c] for c in used], a.uit)
        return
    data, names = to_usb(data)
    print("kanalen:", ", ".join(f"{k} = {t}" for k, t in enumerate(names.values())))
    got = play_pc(data, sig)
    want = [got[10 + c] for c in names]
    rec, info = play_daisy(data, sig, a.uit, a.poort)
    rec = [rec[c] for c in names]
    report(f"{name} pc", want, a.uit)
    d = compare([np.clip(w, -1, 32767 / 32768) for w in want], rec)
    report(f"{name} daisy", rec, a.uit, {**info, "tegenover_pc": d})
    print(f"Daisy: cpu {info['cpu_procent']}%, te laat {info['te_laat']}, fouten {info['fouten']}, opname haperde {len(info['opname_haperde'])} keer")
    for k, c in enumerate(d["kanalen"]):
        print(f"  kanaal {k} tegenover de pc: {c}")


if __name__ == "__main__":
    main()
