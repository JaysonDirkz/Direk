# Bordbeschrijvingen en voorbeeldpatches

Status: stap 1 (protocol 45), 2, 3 en 4 zijn gebouwd.

## Doel
- Elk bord vertelt zelf wat het is: naam, audiokanalen, pinnen en mogelijkheden. De app weet niets meer van een bepaald bord.
- Een bord toevoegen = een `board.json` en een kleine `main.cpp`. Geen wijziging in `core/`, `shared/` of `web/`.
- Je kunt zonder aangesloten apparaat een patch maken voor een gekozen bord.
- Het kost geen cpu op de Daisy: alles ligt vast bij het compileren.

## Wat er voor stap 1 vastlag

| Wat | Waar | Probleem |
|---|---|---|
| 10 audio in, 10 uit | `shared/nodes.json` (`io`) | een Daisy Seed heeft er 2; de andere 8 bestaan in de app wel, maar doen niets |
| `ac.in`/`ac.out` = kanaal 0 en 1, `dc.in`/`dc.out` = kanaal 2 en verder | `web/src/core/nodespec.ts`, `editor/nodespec.py` | dat is de indeling van de DXC Mother |
| pinnen: P-nummer, D-naam, analoge pinnen | `web/src/core/pins.ts`, `nodes.json` | dat is de Daisy Seed |
| pinnen die het bord zelf gebruikt | `kOwnPins` in `main.cpp` | de app weet dat een pin bezet is, maar niet waarvoor |

Limieten, geheugen, ondersteunde nodes, samplerates en vrije pinnen meldt het apparaat al wel (`PONG`).

## De beschrijving
Een bestand per bord, naast zijn firmware. Een bord op een Daisy Seed neemt de pinnen over met `module`.

```json
{
  "id": "dxc-mother",
  "name": "DXC Mother",
  "module": "daisy-seed",
  "audio": {
    "in":  [{ "count": 2, "coupling": "ac", "label": "Seed" }, { "count": 8, "coupling": "dc", "label": "Mother" }],
    "out": [{ "count": 2, "coupling": "ac", "label": "Seed" }, { "count": 8, "coupling": "dc", "label": "Mother" }],
    "rates": [16000, 32000, 48000, 96000],
    "blocks": [8, 128]
  },
  "reserved": { "MIDI": [5, 6], "I2C naar de codecs": [11, 12], "audio naar de codecs": [24, 25, 26, 27, 28] },
  "features": ["midi", "usb_audio", "save", "update"]
}
```

- `id` is dezelfde naam als in `FirmwareId`: zo horen beschrijving, firmware en update bij elkaar.
- `module` wijst naar `daisy-seed.json`: elk pootje met zijn P-nummer, D-naam en of het analoog in of uit kan.
- `reserved` geeft de reden, voor een duidelijke melding: "P7 kan niet: gebruikt voor MIDI".
- `features` beschrijft het bord voor als er niets is aangesloten. Met een apparaat eraan telt wat `PONG` meldt.

## Hoe het bij de firmware en de app komt
`tools/gen_board.py` maakt van `board.json` een header voor de firmware:
1. **Constanten:** het aantal kanalen (`DIREK_NADC`, `DIREK_NDAC`), de samplerates en de bezette pinnen. `kOwnPins` en `kRates` in `main.cpp` vervallen.
2. **De beschrijving zelf**, als compacte tekst van naar schatting 1 kB, al samengevoegd met de module.

Het bericht `BOARD` vraagt die tekst op na de `PONG`. De app gebruikt dus **altijd wat het apparaat stuurt**, ook voor een bord dat hij nooit gezien heeft.
De beschrijvingen uit deze repository zitten ook in de app (`shared/boards.json`), voor als er niets is aangesloten.

`board.h` en `shared/boards.json` staan in git, zodat bouwen zonder Python kan; CI controleert of ze bijgewerkt zijn.
Voor een eigen bord buiten deze repository: `py -3 tools/gen_board.py pad/board.json`.

Een doel zonder vaste kanalen, zoals later de browser-host, stuurt zijn beschrijving pas als hij weet welke geluidskaart er is.

## In de app
- **Er is één bord:** de patch op het scherm heeft altijd het bord waar je voor werkt.
- **Niets aangesloten:** in het venster Device kies je een bord. Standaard het laatst gebruikte, de eerste keer de Daisy Seed. De samplerates, blokgroottes en USB-audio die je daar
  kunt kiezen zijn dan die van het bord; een andere waarde die al in de patch staat blijft staan.
- **Wel aangesloten:** het apparaat bepaalt het bord, ook voor de patch op het scherm (met een melding als die voor een ander bord was). Kies je in het venster Device toch een ander bord,
  dan gaat het apparaat los en is de patch voor dat bord.
- **In app** (`targets/pc`) heeft intern ook een beschrijving, maar is voor de gebruiker geen bord: je kiest het onder Connect of bij Choose target, en zolang de patch daar speelt toont het venster Device niets wat alleen over een bord gaat.
- **De patch onthoudt zijn bord** (`"board": "dxc-mother"` in het bestand). Openen zonder apparaat kiest dat bord. In het bestand verandert het pas als je opslaat.
- **Geen bord in het bestand, of een dat de app niet kent:** het gekozen bord blijft, bij een onbekend bord met een melding.
- **De keuzelijst** toont alleen kanalen en pinnen die er zijn, met hun label: `audio.in 2` "Mother 1".
- `ac.*` en `dc.*` volgen uit `coupling`. Heeft een bord geen DC-kanalen, dan staan `dc.in` en `dc.out` niet in de lijst.

### Een patch van een ander bord
Er verdwijnt nooit iets uit de patch.
- **Audiokanaal dat er niet is:** de patch draait; een ingang geeft stilte, een uitgang doet niets, en de box krijgt een oranje streepjesrand.
- **Pin die er niet is of bezet is:** een fout bij de box, zoals nu. Een verkeerde pin aansturen kan hardware beschadigen.

## Mappen
```
targets/daisy/
  daisy-seed.json          de pinnen van de module
  platform/                wat elke Daisy hetzelfde doet: DaisyApp.h (de hele firmware) en firmware.mk (de Makefile)
  boards/
    seed/
      board.json  main.cpp  Makefile  examples/
    dxc-mother/
      board.json  main.cpp  Makefile  examples/  bench/
examples/                  patches die op elk bord werken
```

## Seed-firmware
De Seed-firmware kan hetzelfde als die van de DXC Mother: bewaren, bijwerken vanuit de app en USB-audio, met de gewone libDaisy. Wat elk bord hetzelfde doet staat in `targets/daisy/platform/DaisyApp.h`;
een `main.cpp` bevat alleen wat bij het bord hoort. Op hardware getest op 2026-12-29 (zie `core/README.md`), en hij gaat als tweede firmware mee op de website.

## Voorbeeldpatches
De meeste voorbeelden gebruiken alleen `audio.in/out 0` en `1` en werken dus op elk bord. Per bord komen er een paar bij voor wat alleen daar kan.
In de app staan ze onder Examples; openen maakt een kopie en stuurt nog niets naar de Daisy. In elke patch staat uitleg als commentaar.

| Voor elk bord | Laat zien |
|---|---|
| 1. First sound | oscillator, knop, slider, meter, commentaar |
| 2. Controls | alle knoppen en schuiven, ook als matrix, met kromme, stappen en eigen naam; MIDI-learn |
| 3. Maths | operatoren, expressies, `lookup`, `scale`, `selector` en `gate`, parameters |
| 4. Synth | MIDI-noten, envelope, filter, pitchbend |
| 5. Oscillators | alle oscillatoren naast elkaar |
| 6. Polyphony | `for`, stemmen verdelen, bussen |
| 7. Drums and sequencer | block-rate, tellers, matrix als patroon, MIDI-klok, zelf gemaakte snare en hihat |
| 8. Drum sounds | DaisySP-drums, elk in een `if` zodat alleen de gekozen rekent |
| 9. Effects | audio-ingang, delay, DaisySP-effecten |
| 10. Filters | DaisySP-filters, feedback met `z` |
| 11. Sampler | `buffer`, `bank`, `read`, `write`, looper, granular |
| 12. Strings and noise | physical modeling, ruisbronnen |
| 13. Modules | modules met eigen parameters, `if` die cpu spaart |
| 14. MIDI | noten, cc, nrpn en sysex, in en uit |
| 15. USB audio interface | geluidskaart voor de computer (`usb.*`) |

| Alleen op | Laat zien |
|---|---|
| Daisy Seed | knop, potmeter en led op de pinnen (`digital.*`, `analog.*`) |
| DXC Mother | mixer met 10 kanalen (`bus.audio.*`) |
| DXC Mother | CV in en uit (uitgang en ingang 2 en hoger) en de vrije pinnen |

**CI bewaakt ze.** Elk voorbeeld moet compileren voor elk bord waar het bij hoort, en in de kern een paar seconden draaien zonder ongeldige waarden.
Een tweede controle eist dat **elke node die je kunt plaatsen in minstens een voorbeeld zit**. Een nieuwe node zonder voorbeeld maakt CI dus rood.

## Stappen
Elke stap is een eigen pull request. `main` gaat meteen live, dus elke stap moet op zichzelf werken.
1. **Beschrijving en protocol 45:** `board.json`, `gen_board.py`, `BOARD`, en de app en Python-compiler die hem gebruiken. Firmware 5 voor de DXC Mother, eerst op de Daisy testen.
2. **Bord kiezen zonder apparaat**, en het bord in het patchbestand.
3. **Mappen en Seed-firmware:** verhuizen, `Updater` en USB-audio erbij, testen op hardware, op de website.
4. **Voorbeeldpatches** met de twee controles in CI, en het menu Examples.

## Besloten
- De patch en het apparaat hebben nooit een verschillend bord: het apparaat wint (2026-12-29).
- Een audiokanaal dat het bord niet heeft is stil, met een markering (2026-12-29).
- De Seed-firmware wordt eerst op hardware getest; pas daarna komt hij op de website (2026-12-29). Getest op de Seed in de DXC Mother, met patchkabels.
- 192 kHz kan alleen op een Seed3 en komt erbij als er een is om op te testen (2026-12-29).
