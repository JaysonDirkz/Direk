# core/: de kern

C++14 zonder heap, exceptions of libDaisy. Regels voor de audio-interrupt en het geheugen: `DESIGN.md`, sectie 3 en 4. Gebruiken in een eigen project: `README.md` hier.

| Bestand | Wat |
|---|---|
| `Engine.h` | de klasse `Engine`, met bovenaan welke functie in welke thread mag |
| `Engine.cpp` | alles van `Engine`; zoek op de kopjes `// ----` of op de functie (hieronder) |
| `EngineDaisySP.cpp` | de DaisySP-nodes (`DIREK_DSP_LIST`, dezelfde volgorde als `nodes.json`) |
| `Host.h` | wat elke firmware eromheen nodig heeft: overbelasting, MIDI per blok, opslaan |
| `Update.h` | nieuwe firmware ontvangen en flashen |
| `direk_types.h` | gegenereerd uit `shared/nodes.json`: niet bewerken |

In `Engine.cpp`:
- **Een bericht van de editor:** `handleFrame()`, dan `cmd...()`. Een nieuw programma gaat door `install()`: dat roept `validate()`, `prepare()` en `decode()` aan, in de hoofdlus.
- **Een node rekent** in `step()`, een `case` per type: de enige plek voor de berekening. `runGen()` en `runTiny()` maken daar de blokversie van;
  `runFast()` is alleen voor typen met een ander blokalgoritme.
- **Een blok audio:** `process()`, met `runProg()` (per blok) en `runIsland()` (per sample, voor lussen).

## Wat er mee moet veranderen
- Een nodetype: `README.md` in de hoofdmap, "Een nodetype toevoegen", met de float-referentie `ref_op7()` in `test/sim7.py`.
- Verandert de gebouwde firmware, ook door `targets/daisy/platform/`, verhoog dan de versie in `kFirmware` in de `main.cpp` van **elk** bord. Alleen commentaar telt niet mee. CI controleert dit.

## Controleren
`python3 test/test_daisy.py`, `test_if.py`, `test_daisysp.py` en `test_examples.py` (met `g++` voor de pc, en `git submodule update --init third_party/DaisySP`).
De geheugentest in `test_daisysp.py` heeft ook `arm-none-eabi-g++` nodig, en slaat zichzelf anders over.
