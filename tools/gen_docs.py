#!/usr/bin/env python3
"""Genereert NODES.md (overzicht van alle nodes) uit shared/nodes.json."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))
from protocol import load_spec  # noqa: E402


def fmt(v):
    return f"{v:g}" if isinstance(v, float) else str(v)


def main():
    spec = load_spec()
    L = ["# Nodes", "", "Gegenereerd door `tools/gen_docs.py` uit `shared/nodes.json`; niet met de hand bewerken.", "",
         "Typ de naam met eventuele argumenten in een box, bijvoorbeeld `clip 0 1` of `+ 3`. Argumenten staan tussen haakjes met hun",
         "standaardwaarde; een ingang waar een draad op zit negeert zijn argument. Ingangen zonder argument staan op 0.", "",
         "Nodes met *(editor)* bestaan alleen in de editor; de MCU ziet hun inhoud als gewone boxes.", "",
         "| naam | ook | ingangen (argument = standaard) | beschrijving |", "|---|---|---|---|"]
    def row(n):
        ins = []
        for i in n["inputs"]:
            ins.append(f"{i['name']}" + (f" = {fmt(i['default'])}" if i["arg"] else ""))
        if n["kind"] == "const":
            ins += [f"{a['name']} = {fmt(a['default'])}" for a in n["args"]]
        if n["imm"]:
            ins.append(f"{n['imm']['name']} = {fmt(n['imm']['default'])} (vast nummer)")
        if n["count"]:
            ins = [f"n = {fmt(n['nums'][0]['default'])}"] + ([i["name"] for i in n["inputs"]] if n["count"] == "out" else ["kies", "in1 t/m in n"])
        also = ", ".join(f"`{a}`" for a in n["aliases"])
        doc = n["doc"] + (f". Ingang: {n['level_in']}" if n.get("level_in") else "") + (" *(editor)*" if "pc" in n["targets"] else "")
        if n["count"] == "out":
            doc += ". Uitgangen: uit1 t/m uit n"
        elif n["outs"]:                                   # meerdere uitgangen: van links naar rechts
            doc += ". Uitgangen: " + "; ".join(f"{k + 1} `{o['name']}`: {o['doc']}" for k, o in enumerate(n["outs"]))
        if n.get("dsp") and n["strs"]:
            ins.insert(0, " ".join(d["name"] for d in n["strs"]) + " (buffer)")
        return f"| `{n['name']}` | {also} | {', '.join(ins)} | {doc} |"
    from compiler import BANK, GRIDS, IF, LOOKUP_NODE, MIDI_NOTE, OLD_NOTE, SYSEX_TEXT   # alleen in de editor (niet in nodes.json)
    for n in spec["nodes"]:
        if n["name"] in OLD_NOTE:                             # midi.gate/pitch/vel: nu de uitgangen van midi.note
            if n["name"] == "midi.gate":
                L.append(row(MIDI_NOTE))
            continue
        if not n.get("dsp") and not n.get("internal"):        # interne nodes (midi.bind) maakt de editor zelf
            L.append(row(n))
            if n["name"] == "?":
                L.append(row(IF).replace("| `if` |  |  |", "| `if` |  | aan (de voorwaarde), daarna de ingangen van de inhoud |"))
            if n["name"] == "midi.sysexoutbuf":
                L.append(row(SYSEX_TEXT).replace("| `midi.sysexout` |  |  |", "| `midi.sysexout` |  | \"tekst\", bytes en lege plekken (ingangen) door elkaar |"))
            if n["name"] == "bus.read":
                L += [row(LOOKUP_NODE).replace("| idx |", "| idx, w0 w1 ... (waarden) |"), row(BANK).replace("| `bank` |  |  |", "| `bank` |  | naam, grootte = 8 (een ingang per plek) |")]
                for n_ in GRIDS:
                    what = "rijen, kolommen" + (", min, max" if n_["grid"] in ("slider", "knob", "num") else "")
                    L.append(re.sub(r"^(\| `[^|]*\| [^|]*\|) [^|]*\|", lambda m: m[1] + f" {what}" + ("; in" if n_["inputs"] else "") + " |", row(n_)))
    L.append("")
    L.append("Alle waarden zijn float32; de graph draait per sample (samplerate, standaard 48 kHz), dus `z` is een sample vertraging en `phasor`/`lfo`/`sin` "
             "werken in Hz van het audiosignaal. Audio-ingangen `adc` en -uitgangen `dac` zijn -1..1. Waar = 1, onwaar = 0; elke waarde ongelijk aan 0 is waar. MIDI-kanalen zijn 0..15, "
             "de pitch van `midi.note` is een nootnummer (gebruik `mtof` voor Hz), `midi.cc` en de vel van `midi.note` zijn 0..1, `midi.bend` is -1..1.")
    groups = {"synth": "Oscillatoren", "control": "Envelopes en besturing", "drums": "Drums", "effects": "Effecten", "filters": "Filters",
              "noise": "Ruis", "physical": "Physical modeling", "time": "Delay, looper en samples"}
    L += ["", "## DaisySP", "",
          "De objecten uit [DaisySP](https://github.com/electro-smith/DaisySP) van Electrosmith. Ze werken alleen met een firmware die met",
          "`-DDIREK_DAISYSP` en `core/EngineDaisySP.cpp` gebouwd is (zie `core/README.md`); anders weigert de editor ze.",
          "Er is geen vast aantal per type: elk object krijgt een plek in de geheugenpool van de MCU, die de editor indeelt (op de Daisy Seed standaard 60 MB SDRAM plus 48 kB intern RAM, gedeeld met cellen en buffers). Een trigger-ingang (`trig`, `sync`, `rec`, `clear`)",
          "reageert op de stijgende flank (van 0 of minder naar meer dan 0); een `gate` telt zolang hij meer dan 0 is. Frequenties zijn in Hz, tijden van envelopes in seconden.",
          "Hun namen beginnen altijd met `dsy.` (bijv. `dsy.ladder`, `dsy.looper`). De oude namen zonder `dsy.` (bijv. `ladder`) werken nog bij het laden en typen, zodat oude patches blijven werken, maar staan niet in de keuzelijst; de box krijgt dan de `dsy.`-naam. "
          "DaisySP's `Phasor` en `WhiteNoise` zijn er al als `phasor` en `noise`; `FIR` (een tabel coefficienten) ontbreekt. De LGPL-objecten (`ReverbSc`, `MoogLadder`, ...) staan in een aparte repository (DaisySP-LGPL) en zitten er niet in.", ""]
    for key, title in groups.items():
        rows = [row(n) for n in spec["nodes"] if n.get("dsp") and n["dsp"]["group"] == key]
        if rows:
            L += [f"### {title}", "", "| naam | ook | ingangen (argument = standaard) | beschrijving |", "|---|---|---|---|"] + rows + [""]
    (ROOT / "NODES.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("geschreven: NODES.md")


if __name__ == "__main__":
    main()
