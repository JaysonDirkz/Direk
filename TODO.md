# Nog te doen

Stand 2027-01-02. Wat klaar is gaat eruit. Keuzes waar "vraag" bij staat zijn aan de gebruiker.

Niet hier, want daar wordt in een andere sessie aan gewerkt: boxen die na NaN of oneindig stil of kapot blijven (branch `jayclaude/nan-proef`).

## Klein
- [ ] **In app met echte apparaten proberen:** MIDI in en uit, een audio-interface lostrekken of uitzetten tijdens het spelen, en heen en weer wisselen tussen In app en een echte Daisy.
      Getest is het met nagemaakte MIDI-poorten, een nagemaakte Daisy, en wisselen tussen twee echte interfaces met een stille patch.
- [ ] **USB-audio 8x0 op Windows:** kanaal 7 en 8 krijgen kanaal 1 en 2 erbij gemengd (0,707 keer) op een directe USB-poort. Het ligt niet aan een bepaalde firmwareversie.
- [ ] **Nieuwe Daisy inrichten** (BOOT en RESET, via WebUSB): nagaan of dit al op een echte, lege Daisy is geprobeerd, en het anders doen.
- [ ] **Balk onderin de app:** tekst en statussen verschuiven erg veel horizontaal bij MIDI-activiteit. Summierder weergeven, op een vaste plek, zodat er niets verschuift.

## Fouten in de kern
Elke fout eerst met een test die zonder het herstel faalt. Uitgangspunt voor die tests: `C:\dev\direk-controleprogrammas.zip` (voor Linux en clang; `EngineFix.cpp` daarin is een oude kopie).
- [ ] **NaN en oneindig tonen in de editor:** een rode draad, de box die de bron is, en een melding onderin.

## Nieuwe targets
Hoe een target in de app past staat in `DESIGN.md` ("Targets in de app"). Voorgestelde volgorde:
- [ ] **Plug-in.** Eerst een proef: stereo audio en MIDI, te kiezen onder Connect, live te patchen over een netwerkverbinding op de eigen pc. Daarna automatisering van knoppen en de patch
      bewaren in het project van de DAW. Vraag: welke DAW? Bitwig en Reaper laden CLAP, Ableton alleen VST3.
- [ ] **De overige Daisy-borden:** Patch, Patch SM, Pod, Field, Petal, Versio. Per bord een `board.json` en de knoppen en schermpjes. Een bord om op te testen is nodig.
- [ ] **Bela:** de Bela Gem (Stereo en Multi) en de oude Bela's (Bela en Bela Mini), over het netwerk (dezelfde soort verbinding als de plug-in).
- [ ] **Raspberry Pi**, zonder scherm, alle oude en nieuwe borden: kan waarschijnlijk veel met Bela delen. De oudste (Pi 1, Zero) hebben een trage kern, dus daar passen kleinere patches.
- [ ] **Raspberry Pi Pico 1 en 2.** De Pico 2 (RP2350) rekent met kommagetallen in hardware. De Pico 1 (RP2040) kan dat niet en wordt dus veel trager: eerst meten wat erop past.
- [ ] **ESP32:** beginnen met een DevKitC. Vraag: welke, of allemaal? De gewone ESP32 en de S3 rekenen met kommagetallen in hardware, de S2, C3 en C6 niet.
- [ ] **Teensy:** beginnen met de 4.1 en 4.0; oudere daarna bekijken.
- [ ] **Tablet of telefoon** met dezelfde pagina: uitzoeken wat er werkt. Op een iPad waarschijnlijk geen MIDI.
- [ ] **192 kHz op een Seed3**, zodra er een is om op te testen.

## Verbinden zonder kabel
- [ ] **Wifi en bluetooth:** elke target die het heeft (ESP32, Raspberry Pi, Pico W) moet je ook zo met de editor kunnen verbinden. Uitzoeken: een pagina op `https` mag meestal geen gewone,
      onbeveiligde verbinding maken met een apparaat in je netwerk. Bluetooth kan in Chrome alleen met de zuinige soort (BLE); nagaan of dat snel genoeg is voor de waarden op de draden.

## Taal en compiler
- [ ] **Namen voor in- en uitgangen:** alles volgens `in.<type>` en `out.<type>`. Voorbeelden, geen volledige lijst: `in.audio` (0 t/m 9), `in.audio.ac` en `in.audio.dc`, `in.analog`, `in.logic` (ook zoekbaar met "digital") en `in.trigger`.
      `in.audio` telt vanaf 0, `.ac` en `.dc` tellen vanaf 1: op de DXC Mother is `in.audio.ac` 1 en 2 (Seed) en `in.audio.dc` 1 t/m 8 (Mother).
      In een module zijn `[in]` en `[out]` gewoon de in- en uitgang van de module.
- [ ] **Knop Optimize in de editor:** optimaliseert de patch zelf (de boxen en draden). Dat staat los van de slimmere compiler hieronder, die vanzelf werkt en de patch niet verandert.
      Twee manieren, allebei: meteen aanpassen met dezelfde klank, en voorstellen tonen die je per stuk aanneemt (ook die de klank iets veranderen, zoals een deel per blok laten rekenen).
- [ ] **Slimmere compiler**, met per sample exact dezelfde uitkomst: vaste sommen vooraf uitrekenen, dubbel werk samenvoegen, losse boxen weglaten, instructies samenvoegen, niet-gekozen ingangen
      zonder toestand overslaan. Elke stap apart meten op de Daisy. Alles achter een audio-ingang blijft per sample, en waarden van losse boxen blijven zichtbaar in de editor.
- [ ] **`[switch]`:** een box met meerdere takken waarvan er steeds een rekent, gekozen met een nummer of met voorwaarden. Bouwt voort op `if`. Eerst een proef met alleen het rekenwerk.
      Vraag: per blok of per sample kiezen, en staat een tak die uit is stil?
- [ ] **Machinecode in plaats van bytecode:** pas als een echte patch tegen de cpu-grens loopt.

## Uitgesteld
- [ ] **Eurorack-weergave:** modules met jacks, en volts bij de kabels. Uitgesteld door de gebruiker. Vraag: niet elke draad is een spanning; hoe geef je dat aan?
- [ ] **Andere editors:** Pd/plugdata (het prototype in `pd/` ligt stil) en Max.
