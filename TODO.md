# Nog te doen

Stand 2027-01-02. Wat klaar is gaat eruit. Keuzes waar "vraag" bij staat zijn aan de gebruiker.

Niet hier, want daar wordt in een andere sessie aan gewerkt: boxen die na NaN of oneindig stil of kapot blijven (branch `jayclaude/nan-proef`).

## Klein
- [ ] **In app met echte apparaten proberen:** MIDI in en uit, een audio-interface lostrekken of uitzetten tijdens het spelen, en heen en weer wisselen tussen In app en een echte Daisy.
      Getest is het met nagemaakte MIDI-poorten, een nagemaakte Daisy, en wisselen tussen twee echte interfaces met een stille patch.
- [ ] **Twee Nederlandse namen in de DXC Mother:** `reserved` in `targets/daisy/boards/dxc-mother/board.json` ("I2C naar de codecs", "audio naar de codecs"), te zien in een foutmelding.
      Ze zitten in de firmware, dus meenemen met een volgende firmwareversie.
- [ ] **Het bord van een patch die je in de app bewaart:** In app is intern het bord `pc`, en dat komt dan in het bestand. Een patch voor de DXC Mother is daarna geen DXC Mother-patch meer.
      Vraag: moet het bestand zijn eigen bord houden?
- [ ] **USB-audio 8x0 op Windows:** kanaal 7 en 8 krijgen kanaal 1 en 2 erbij gemengd (0,707 keer) op een directe USB-poort. Het ligt niet aan een bepaalde firmwareversie.
- [ ] **Nieuwe Daisy inrichten** (BOOT en RESET, via WebUSB): nagaan of dit al op een echte, lege Daisy is geprobeerd, en het anders doen.
- [ ] **Wankele test:** "geinstalleerd: de knop is weg, met een melding" in `web/test/pagesite.ts` mislukte een keer op main en hield toen de website tegen.

## Fouten in de kern
Elke fout eerst met een test die zonder het herstel faalt. Uitgangspunt voor die tests: `C:\dev\direk-controleprogrammas.zip` (voor Linux en clang; `EngineFix.cpp` daarin is een oude kopie).
- [ ] **`midi.sysexoutbuf ... change`** (`core/Engine.cpp`): "verandering" vergelijkt de hele bufferhelft, maar er wordt minder gekopieerd als die langer is dan 254 elementen.
- [ ] **`midi.keys`** (`core/Engine.cpp`): het aantal toetsen komt ongecontroleerd uit de toestand. Staat daar iets boven 32, dan leest en schrijft de box buiten zijn eigen cellen.
- [ ] **`hasReader`** (`core/Engine.cpp`): leest `DIREK_ILEN` buiten de tabel als er verderop in de bytecode een ongeldige opdracht staat.
- [ ] **`dsy.harmosc`** (DaisySP-fork): een sterkte die heel langzaam verloopt (30 s naar 0) blijft op vol niveau. Alleen in onze fork.
      Bij een langzaam oplopende `freq` klopt het niveau ook niet; dat zit ook in de gewone DaisySP.
- [ ] **Onderbroken overdracht:** `patching_` blijft staan als een patchwissel halverwege stopt. Vraagt een protocolwijziging, dus als laatste.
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
- [ ] **Knop Optimize in de editor.** Hoort bij de slimmere compiler hieronder. Vraag: wat doet hij? Zelf de patch lichter maken met dezelfde klank, of voorstellen laten zien die je per stuk
      aanneemt (ook die de klank iets veranderen, zoals een deel per blok laten rekenen)?
- [ ] **Slimmere compiler**, met per sample exact dezelfde uitkomst: vaste sommen vooraf uitrekenen, dubbel werk samenvoegen, losse boxen weglaten, instructies samenvoegen, niet-gekozen ingangen
      zonder toestand overslaan. Elke stap apart meten op de Daisy. Alles achter een audio-ingang blijft per sample, en waarden van losse boxen blijven zichtbaar in de editor.
- [ ] **`[switch]`:** een box met meerdere takken waarvan er steeds een rekent, gekozen met een nummer of met voorwaarden. Bouwt voort op `if`. Eerst een proef met alleen het rekenwerk.
      Vraag: per blok of per sample kiezen, en staat een tak die uit is stil?
- [ ] **Machinecode in plaats van bytecode:** pas als een echte patch tegen de cpu-grens loopt.

## Uitgesteld
- [ ] **Eurorack-weergave:** modules met jacks, en volts bij de kabels. Uitgesteld door de gebruiker. Vraag: niet elke draad is een spanning; hoe geef je dat aan?
- [ ] **Andere editors:** Pd/plugdata (het prototype in `pd/` ligt stil) en Max.
