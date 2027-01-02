#!/usr/bin/env python3
"""tools/listen.py: vinden de metingen een fout die er zeker in zit, en zwijgen ze bij goed geluid? Zonder kern en zonder Daisy (numpy nodig)."""
import json
import sys
import tempfile
import types
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import listen                                                          # noqa: E402

SR = listen.SR
bad = 0


def check(name, ok, info=""):
    global bad
    print(("ok   " if ok else "FOUT ") + name + ("" if ok else f": {info}"))
    bad += not ok


def sine(hz, sec=2, amp=0.5):
    return amp * np.sin(2 * np.pi * hz * np.arange(int(sec * SR)) / SR)


def saw(hz, sec=2):
    """Een zaagtand zonder aliasing: alleen boventonen onder de 24 kHz."""
    return sum(sine(hz * k, sec, 0.3 / k) for k in range(1, int(SR / 2 / hz)))


def main():
    for name, x in (("sinus", sine(440)), ("lage sinus", sine(50)), ("zaagtand", saw(220)), ("16 bits", np.round(sine(440) * 32768) / 32768),
                    ("blokgolf", np.sign(sine(200)) * 0.4), ("ruis", np.random.default_rng(1).uniform(-0.5, 0.5, 2 * SR)), ("stilte", np.zeros(SR)),
                    ("zachte bas", sine(50, amp=0.02)), ("stilte met ruis", np.random.default_rng(4).integers(-1, 2, SR) / 32768)):
        m = listen.measure(x)
        check(f"{name}: geen klikken of gaten", not m["klikken"] and not m["gaten"] and not m["vastgelopen"], m)
    for hz in (55, 440.37, 3000):
        m = listen.measure(sine(hz))
        check(f"toonhoogte {hz} Hz", abs(m["toon_hz"] - hz) < 0.05 and m["rest_db"] < -80, m)
    m = listen.measure(sine(440) + 0.1)
    check("gelijkspanning en piek", abs(m["dc"] - 0.1) < 1e-3 and abs(m["piek_db"] - listen.db(0.6)) < 0.1, m)

    x = sine(440)
    x[30000:] = np.roll(x, 37)[30000:]                                 # de golf verspringt
    m = listen.measure(x)
    check("een sprong is een klik, op de goede plek", m["klikken"] == 1 and abs(m["klik_op"][0] - 30000 / SR) < 1e-3, m)
    x = sine(440)
    x[40000:40048] = 0
    m = listen.measure(x)
    check("een blok stilte is een gat", m["gaten"] == 1 and abs(m["gat_op"][0][0] - 40000 / SR) < 1e-3, m)
    m = listen.measure(x + np.random.default_rng(3).integers(-1, 2, len(x)) / 32768)
    check("een gat met ruis op het laatste bit", m["gaten"] == 1, m)
    fade = sine(440, 1) * np.linspace(1, 0, SR) ** 2
    m = listen.measure(np.concatenate((fade, np.zeros(9600), fade)))
    check("stilte na een uitstervende klank is geen gat", not m["gaten"], m)
    check("te hard", listen.measure(np.clip(sine(440, amp=1.5), -1, 1))["vastgelopen"] > 1000)
    check("ongeldige waarde", listen.measure(np.where(np.arange(SR) == 5, np.nan, sine(440, 1)))["ongeldig"] == 1)
    naive = 0.3 * (2 * (1234.5 * np.arange(2 * SR) / SR % 1) - 1)      # zaagtand met aliasing
    a, b = listen.measure(naive)["rest_db"], listen.measure(saw(1234.5))["rest_db"]
    check("aliasing zit in de rest", a > -40 and b < -80, (a, b))

    a = np.random.default_rng(2).uniform(-0.5, 0.5, SR)
    late = np.concatenate((np.zeros(777), a))
    d = listen.compare([a * 0, a], [late * 0, late])
    check("vergelijken: verschoven, verder gelijk", d["verschoven_samples"] == 777 and d["kanalen"][1]["verschil_db"] < -120 and d["kanalen"][0]["stil"], d)
    d = listen.compare([a], [late * 0.5])["kanalen"][0]
    check("vergelijken: half zo hard", abs(d["sterkte"] - 0.5) < 1e-4, d)
    d = listen.compare([late], [a])
    check("vergelijken: de andere kant op", d["verschoven_samples"] == -777, d)

    with tempfile.TemporaryDirectory() as tmp:
        listen.report("proef", [sine(440), saw(220)], Path(tmp))
        back = listen.read_wav(Path(tmp) / "proef.wav")
        check("wav heen en terug", len(back) == 2 and np.abs(back[0] - sine(440)).max() < 1 / 32768, len(back))
        check("plaatje en metingen", (Path(tmp) / "proef.png").read_bytes()[:4] == b"\x89PNG" and len(json.loads((Path(tmp) / "proef.json").read_text(encoding="utf-8"))["kanalen"]) == 2)

    # kabelproef met een nagemaakte codec: 3 dB zachter, 50 samples later, rechts omgekeerd, overspraak, vervorming, ruis, en laag en DC eruit
    sig, where = listen.cable_signal()
    rng = np.random.default_rng(5)
    wire = lambda x, g: np.roll(g * (x + 0.001 * x ** 2), 50) + rng.normal(0, 1e-4, len(x)) + 0.002      # noqa: E731
    left, right = sig[:, 0], sig[:, 1]
    rec = [wire(left + 0.001 * right, 0.7079), wire(right, -0.7079), left, right]
    rec = [np.concatenate((np.zeros(5000), c, np.zeros(3000))) for c in rec]
    a, b = listen.cable_report(rec, sig, where)["kanalen"]
    check("kabel: sterkte, vertraging en richting", abs(a["sterkte_db"] + 3) < 0.05 and abs(a["vertraging_samples"] - 50) < 0.1 and not a["omgekeerd"] and b["omgekeerd"], (a, b))
    check("kabel: overspraak, ruis en gelijkspanning", abs(a["overspraak_db"] + 60) < 1 and abs(a["ruis_db"] + 80) < 0.5 and abs(a["dc"] - 0.002) < 1e-4, a)
    check("kabel: vervorming", abs(a["toon"]["-1"]["vervorming_db"] + 67) < 1 and abs(a["toon"]["-6"]["vervorming_db"] + 72) < 1, a["toon"])
    check("kabel: recht verloop, geen klikken", max(map(abs, a["verloop_db"].values())) < 0.1 and not a["klikken"] and not a["gaten"], a)
    swap = listen.cable_report([rec[1], rec[0], rec[2], rec[3]], sig, where)["kanalen"]
    check("kabel: verwisseld", [k["komt_van"] for k in swap] == [1, 0], swap)
    none = listen.cable_report([rec[0], rec[1] * 0, rec[2], rec[3]], sig, where)["kanalen"]
    check("kabel: een kabel los", none[1].get("geen_signaal") and "geen_signaal" not in none[0], none)
    keep = np.arange(len(rec[0])) // 48 % 20 != 7                      # elk twintigste pakket van 1 ms weg (gezien op een Daisy, 2027-01-02)
    try:
        why = listen.cable_report([c[keep] for c in rec], sig, where)
    except RuntimeError as e:
        why = str(e)
    check("kabel: verloren USB-pakketten worden gemeld", "pakketten" in why, why)
    listen.Device().compile(listen.Graph.from_dict(listen.cable_patch((0, 1))))

    port = lambda dev, where, vid=0x0483: types.SimpleNamespace(device=dev, location=where, vid=vid, pid=0x5740)      # noqa: E731
    b = object.__new__(listen.Board)
    b.where, seen = "1-4", [port("COM6", "1-1"), port("COM31", "1-4:x.0"), port("COM9", "1-4", 1)]
    b.link = types.SimpleNamespace(list_ports=types.SimpleNamespace(comports=lambda: seen))
    check("alleen de gekozen Daisy, ook op een nieuw poortnummer", b.ports() == ["COM31"], b.ports())
    seen = seen[:1]
    check("is hij weg, dan niet de andere", b.ports() == [], b.ports())

    for f in sorted((ROOT / "examples").glob("*.direk")):
        data = listen.load_patch(f)
        if any(n["type"].startswith("bus.audio") for n in listen.every(data)) or not any(n["type"] in ("audio.out", "usb.out") for n in listen.every(data)):
            continue
        new, names = listen.to_usb(data)
        kinds = {n["type"] for n in listen.every(new)}
        listen.Device().compile(listen.Graph.from_dict(new))
        check(f"{f.stem}: via USB, echte uitgangen stil", not kinds & {"audio.in", "audio.out"} and names, kinds)
    print("ALLES OK" if not bad else f"{bad} mislukt")
    return bad


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
