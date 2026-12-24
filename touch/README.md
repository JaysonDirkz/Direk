# Direk-touchscreen

De bediening van een patch (sliders, knobs, toggles, triggers, nums en hun matrices) op een los scherm van 800 x 480, dat alleen via MIDI met
de Daisy praat. De layout komt vanaf de PC; het scherm bewaart hem en werkt daarna zonder PC.

```
Direk op de PC  -- USB -->  touchscreen    de layout, eenmalig
touchscreen     <- MIDI ->  Daisy          de waarden
```

De firmware van de Daisy verandert niet: de editor bouwt de terugmelding uit gewone nodes. De firmware van het scherm (ESP32-S3) bestaat nog
niet; `panel.js` is het voorbeeld ervoor en de simulator draait het in de browser.

## Proberen zonder hardware
```sh
python touch/sim.py touch/demo.direk
```
Op Windows: `py -3 touch/sim.py touch/demo.direk`. Opent http://localhost:8733 met de layout van de patch. De patch draait op een nagebootste Daisy: de echte kern uit `core/`, met een MIDI-poort op
de echte snelheid (hiervoor is `g++` of `clang++` nodig; die van de
DaisyToolchain bouwt alleen voor de Daisy zelf. Windows met MSYS2: `pacman -S mingw-w64-ucrt-x86_64-gcc`). Een tweede tabblad is een tweede scherm op dezelfde Daisy.

Met een echte Daisy: start `python touch/sim.py`, stuur de layout vanuit de editor (poort *simulator*) en kies in de pagina de MIDI-poorten van je
interface (Chrome of Edge).

## Op een telefoon of tablet
```sh
py -3 touch/sim.py touch/demo.direk --lan
```
Open het adres dat achter `telefoon:` verschijnt op een telefoon in hetzelfde netwerk en houd hem liggend. Iedereen in dat netwerk kan het scherm dan
bedienen; zonder `--lan` luistert de simulator alleen op de PC. Vraagt de firewall van Windows om toegang voor Python, sta die dan toe.

Met een echte Daisy (Windows): zet er `--midi "naam van de poort"` bij. De PC geeft MIDI dan door tussen de telefoon en de Daisy, want een telefoon kan
niet bij de MIDI-interface van de PC. De patch moet al met *Send to Touchscreen* op de Daisy staan: de simulator stuurt hem niet. Een verkeerde naam
geeft een lijst van de poorten. Is de Daisy met zijn MIDI-in op een andere poort aangesloten dan met zijn MIDI-uit, geef die dan met `--midi-out`.
Beweegt de statusbalk wel, maar springen je standen terug na *sync*, dan is dat waarschijnlijk zo.

## In de editor
*Device > Send to Touchscreen...* geeft de bediening haar adressen, stuurt de patch naar de Daisy en de layout naar het scherm.
- **Pagina's:** elke subpatch op het hoogste niveau met een naam die met `touch` begint; `touch.mixer` heet op het scherm *mixer*. Volgorde: van
  boven naar onder. Zijn ze er niet, dan komt alle bediening op een pagina. Commentaar in zo'n subpatch is tekst op de pagina.
- De indeling volgt die in de patch; de richting van een slider ook.
- De adressen staan in de patch (`learn` met `"auto": 1`, en `fb`) en gaan mee in het bestand en de Daisy. *Koppeling uit de patch halen* haalt ze weg.
- Stuur de layout opnieuw als je bediening toevoegt, weghaalt, verplaatst of andere grenzen geeft.

## Grenzen
- Een losse slider, knob, num of toggle kost ongeveer 46 bytes programma (van de 4096). Een matrix kost per cel alleen zijn MIDI-learn (16 bytes): voor veel
  bediening is een matrix dus zuiniger.
- Hoogstens 240 waarden (de MCU onthoudt 256 NRPN's).
- MIDI haalt ongeveer 260 waarden per seconde. Een statusbalk (slider met een draad) meldt zich daarom hoogstens 25 keer per seconde.
- Een matrix meldt de cel die het laatst gekozen is. Veranderen er meer cellen in dezelfde milliseconde, of schrijft `write` erin, dan ziet het scherm dat
  pas na *sync*.
- Het scherm kent `meter` nog niet, en een trigger die in de patch afgaat licht niet op.
- Een num zonder boven- en ondergrens gaat op het scherm van 0 t/m 16383 in hele getallen, zoals bij MIDI-learn. Geef hem grenzen.

## MIDI
Alles op kanaal 16 (`ch`), behalve wat de gebruiker zelf met MIDI-learn koppelde en noten boven de 128.

| Richting | Bericht | Betekenis |
|---|---|---|
| scherm -> Daisy | NRPN `tx` (CC 99, 98, 6, 38) | stand, 0..16383 over `lo`..`hi`; bij `steps` het midden van het vak: (k + 0,5) / n |
| scherm -> Daisy | noot `tx` aan, minstens 40 ms later uit | toggle omzetten, of een trigger |
| Daisy -> scherm | NRPN `rx` met CC 38 | de stand; bij een toggle 0..16383 tussen de laagste en hoogste van zijn waarden |
| Daisy -> scherm | NRPN `rx` zonder CC 38 | overslaan (tussenstap van sync) |
| scherm -> Daisy | CC 118 (`sync`) 127, wachten, 0 | stuur elke waarde opnieuw |
| scherm -> Daisy | CC 119 (`scan`) k | elke matrix meldt cel k |

Regels voor het scherm (zie `panel.js`):
1. Stuur alleen bij aanraken, nooit als antwoord op een terugmelding. Zo ontstaat er geen lus.
2. Negeer terugmeldingen van een onderdeel dat je vasthoudt, tot 150 ms na het loslaten; neem dan de laatste over.
3. MIDI-learn op de Daisy reageert alleen op een waarde die anders is dan de vorige langs dezelfde weg. Kan hij gelijk zijn, stuur dan eerst de waarde ernaast.
4. Vraag alles op (`sync`, daarna `scan` 127 en 0 t/m `cells` - 1) na het starten en na een nieuwe layout, en opnieuw zolang er niets terugkomt.
5. Komt er na een toggle geen terugmelding, vraag dan alles op.

Onder het scherm kies je bij **Look** hoe het scherm eruitziet: OLED (strak of met pixels), Vacuum Fluorescent Display, beeldbuis, lcd,
plasma, leds of neon. De hele pagina krijgt die stijl en elk apparaat onthoudt zijn eigen keuze. De looks staan in `LOOKS` in `panel.js`.

**Ledpaneel 32 x 24** is meer dan een look: een proef voor een paneel van printplaat (128 x 96 mm) met een led om de 4 mm en aanraakvlakjes ertussen, dat
toch elke layout kan tonen. De layout en de MIDI blijven gelijk; alleen het tekenen en de plek van de vinger gaan op hele leds.
- Te grof voor letters: een OLED'je van 128 x 32 erboven toont de naam en waarde van wat je aanraakt, en anders wat er op de pagina staat.
- De naam is de tekst vlak boven een onderdeel, anders die links ervan. Delen er meer dezelfde tekst, dan krijgen ze een nummer, per rij geteld.
- Knobs en nums zijn balken: ze springen naar je vinger, zoals een slider. De laatste led brandt naar verhouding.
- Een getal om af te lezen zonder grenzen is een aantal leds. Links- en rechtsboven zitten de tabladen en *sync*.
- De simulator meet de vinger nauwkeuriger dan zo'n paneel zou kunnen, en doet storing van de leds niet na.

## Layout
JSON: `{"format": "direk-touch", "version": 1, "name", "w", "h", "tab", "ch", "sync", "scan", "cells", "pages": [{"name", "items": [...]}]}`.
Elk onderdeel heeft `t` (`slider`, `knob`, `num`, `toggle`, `steps`, `trigger` of `text`) en een plek in pixels (`x`, `y`, `w`, `h`). Verder, waar het geldt:
`lo` `hi` `v` (grenzen en stand; bij toggle en steps is `v` het nummer van de stand), `states`, `vert`, `int` (hele getallen), `level` (alleen tonen),
`rx` (nummer van de terugmelding), `tx` (`[soort, kanaal 1..16, nummer]`, eventueel met `"raw"`) en `s` (de tekst).

## Upload
Over USB-serieel, met dezelfde frames als naar de Daisy (COBS en CRC-8, zie `editor/protocol.py`); getallen little-endian. `touch.Receiver` is een
werkend voorbeeld van de ontvanger.

| Frame | Inhoud | Antwoord |
|---|---|---|
| `HELLO` 0x40 | | `READY` 0xC0: versie u8, breedte u16, hoogte u16, hoogstens zoveel bytes u32 |
| `BEGIN` 0x41 | lengte u32, CRC-32 u32 | `ACK` 0xC1: het commando u8, fout u8 (0 = goed) |
| `DATA` 0x42 | offset u32, hoogstens 512 bytes | `ACK` |
| `END` 0x43 | | `ACK`; bij 0 is de layout bewaard en getoond |
