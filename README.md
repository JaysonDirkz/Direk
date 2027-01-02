# Direk

Van DXC (DirkXoniC); heette eerder DaisyVizz. Daisy is een platform van Electro-Smith; Direk werkt ermee, maar is er niet van.

Live-patchbare node-graph voor microcontrollers (geoptimaliseerd voor de Daisy Seed / STM32H7): een editor op een webpagina (Chrome, Edge of Brave)
en een kleine float-interpreter per sample op de MCU, verbonden via USB-CDC of UART. De kern (`core/`) is een `.h`/`.cpp` zonder
afhankelijkheden (geen libDaisy, geen heap, geen exceptions, C++14) en draait dus in elk C++-project; zie [core/README.md](core/README.md).
Alle operatoren en DSP-nodes (`change`, `delta`, `counter`, `min`, `max`, `clip`, `wrap`, `fold`, `slide`, `scale`, ...) staan in
[NODES.md](NODES.md). Feedback (lussen) werkt. De objecten uit Electrosmiths **DaisySP** (oscillatoren, envelopes, drums, filters, effecten, physical modeling,
delay/looper/granular) zijn ook nodes als je firmware met `-DDIREK_DAISYSP` gebouwd is: zie [core/README.md](core/README.md#daisysp-nodes) en [NODES.md](NODES.md#daisysp).

## Mappen
- `core/`: de bibliotheek (`Engine.h/.cpp`; `direk_types.h` is gegenereerd). Integratie: [core/README.md](core/README.md)
- `core/Update.h`: optioneel, nieuwe firmware ontvangen van de editor en zelf in de flash zetten
- `core/Host.h`: optionele hulpjes rond de graph, zonder libDaisy (audio met overbelastingsmodi, MIDI per blok, opslaan in twee vakken)
- `targets/daisy/platform/`: alleen voor Daisy-firmware (gewone libDaisy): `DaisyMidiUart.h`, UART-MIDI per audioblok voor `direk::Host`, en
  `DaisyAudioTime.h`, de cpu-meting over de hele audio-interrupt, `DaisyUsbFlow.h`, de pc laten wachten als de ontvangst vol is,
  `DaisyUsb.h`, de USB-poort als seriele poort en geluidskaart (`DaisyUsbAudio.h`) tegelijk, `DaisyQspiPause.h`, de flash veilig schrijven,
  `DaisyMemory.h`, buffers in RAM_D2, `DaisyFirmware.h`, de kleine stukken die elke firmware nodig heeft, en `DaisyApp.h`, dat alles samen een hele firmware maakt. `firmware.mk` is de Makefile van elk bord
- `targets/daisy/boards/dxc-mother/`: de firmware voor de DXC Mother (10 in, 10 uit, UART-MIDI, USB-audio), met een eigen libDaisy; zie [CLAUDE.md](targets/daisy/boards/dxc-mother/CLAUDE.md)
- `examples/`: de voorbeeldpatches uit het menu Examples
- `targets/daisy/boards/seed/`: de firmware voor een losse Daisy Seed (2 in, 2 uit, UART-MIDI, USB-audio) met de gewone libDaisy; ook het voorbeeld voor een eigen bord
- `targets/pc/`: proef: dezelfde kern als WebAssembly in de webpagina, om zonder Daisy te spelen (`tools/build_pc.py`, en dan `tools/build_web.py --pc build/pc.wasm`)
- `shared/nodes.json`: de enige definitie van nodetypes, protocol-ID's, limieten, aantal I/O en foutcodes
- `tools/gen_board.py`: maakt van elke `targets/*/boards/<bord>/board.json` een `board.h` voor de firmware, en `shared/boards.json` voor de app (zie [BORDEN.md](BORDEN.md))
- `tools/gen_header.py`: maakt `core/direk_types.h` uit nodes.json (opnieuw draaien na elke wijziging); `tools/gen_docs.py`: maakt `NODES.md`
- `web/`: de editor. `src/core/` leest patches en maakt er bytecode van, `src/edit/` is alles wat je met de muis en toetsen doet (zonder scherm te
  testen; boxen in en uit een module: `modules.ts`), `src/view/` tekent, en daaromheen de verbinding, bestanden en vensters
- `editor/`: de compiler en het bestandsformaat in Python. Dat is geen programma meer, maar de referentie waar de tests de kern en de webpagina mee
  vergelijken. De oude Python-editor met vensters staat in de branch `python-editor`
- `tools/listen.py`: luistert naar een patch, op de pc of op de Daisy: opname, metingen en spectrogram (zie [Tests](#tests))
- `tools/convert_patches.py`: zet oude patches (`.pd`, `.json`, `.direk` versie 5) om naar de nieuwste `.direk`
- `pd/`: een prototype van een Pd-external; ligt stil, zie [pd/README.md](pd/README.md)
- `core/EngineDaisySP.cpp/.h`: de DaisySP-objecten als nodes (alleen met `-DDIREK_DAISYSP`)
- `test/`: de kern op de PC getest tegen een Python-referentie (`test_daisysp.py`: de DaisySP-nodes), en de webpagina (`test_web.py`, `web/test/`)

Gebruik je Direk in een eigen project, dan levert dat project libDaisy (en eventueel DaisySP) en verwijst het naar `core/`. De submodules in `third_party/`
(gewone libDaisy, de libDaisy voor de DXC Mother, en een [snellere DaisySP](https://github.com/JaysonDirkz/DaisySP/tree/fast)) zijn alleen voor de tests en `targets/`.

## Starten
1. Bouw en flash een firmware die `core/` gebruikt (bijv. `targets/daisy/boards/seed/`, of je eigen project)
2. Open https://jaysondirkz.github.io/direk/ of een eigen `Direk.html` in Chrome, Edge, Brave of een andere browser op basis van Chromium, en klik op Connect. Zonder Daisy kan het ook: kies daar In app
3. **N** maakt een box; elke wijziging gaat meteen live naar de MCU (zie Bediening).

**Zelf bouwen:** `py -3 tools/build_web.py` maakt `dist/Direk.html`, een enkel bestand dat zonder internet en zonder installeren werkt (nodig: Node, en een
keer `npm ci --ignore-scripts` in `web/`).

**Op een website:** `py -3 tools/build_web.py --site` maakt de map `dist/website`; zet de inhoud in een eigen map op je website, bijvoorbeeld
`https://jouwsite.nl/direk/`. Direk zelf staat op https://jaysondirkz.github.io/direk/ (map `direk` in de repository `jaysondirkz.github.io`). De verbinding met de Daisy werkt alleen op `https`. De browser onthoudt daar de Daisy, en na het eerste bezoek
opent de pagina ook zonder internet. Een nieuwe versie zet je er gewoon overheen: de pagina haalt hem zelf op en toont dan een knop Install new app version. In Chrome, Edge en
Brave verschijnt een knop Install: dan is het een app met een eigen venster en pictogram. Zet het adres van je website in `web/index.html`
(`<meta name="website">`), dan heeft het losse `Direk.html` ook zo'n knop, die naar je website gaat. In een andere pagina tonen kan met `<iframe src="/direk/" allow="serial">`.

**Vanzelf bijwerken:** na elke wijziging op `main` draait GitHub de tests (`.github/workflows/ci.yml`). Slagen ze allemaal, dan bouwt hij de website met de
firmware voor elk bord; het resultaat staat als `website` bij die run. Online zetten staat uit tot je dit een keer instelt:
1. Maak een sleutel met `ssh-keygen -t ed25519 -N "" -C direk-website -f website_key` (in Git Bash; in PowerShell is het `-N '""'`).
2. Zet de inhoud van `website_key.pub` in de repository `jaysondirkz.github.io` bij Settings > Deploy keys, met schrijfrechten.
3. Zet de inhoud van `website_key` in de repository Direk bij Settings > Secrets and variables > Actions als secret `WEBSITE_KEY`, en gooi beide bestanden weg.
4. Maak daar bij Variables een variabele `WEBSITE` met de waarde `aan`.

Verandert de firmware, verhoog dan in dezelfde wijziging de versie in `FirmwareId`: de app biedt alleen een hogere versie aan.
CI wordt rood als je dat vergeet (`tools/check_firmware.py`): hij vergelijkt de gebouwde firmware met die op de website. Alleen commentaar wijzigen telt niet mee.

### Firmware bijwerken
De webpagina kan firmware meenemen en die op de Daisy zetten:

    py -3 tools/build_web.py --firmware targets/daisy/boards/seed/build/main.bin --firmware targets/daisy/boards/dxc-mother/build/main.bin --bootloader third_party/libDaisy-dxc/core/dsy_bootloader_v6_4-intdfu-2000ms.bin

(met `--site` erbij voor de website; `--firmware` een keer per bord). Heeft de Daisy een lagere versie van hetzelfde bord, dan verschijnt de knop
Install new firmware. In het venster Device staat bij Versions of alles bij is. Is er een nieuwere pagina, dan gaat die eerst. Het gaat over de gewone verbinding, zonder driver of knoppen: de Daisy
controleert het beeld voordat hij iets wist, en je patch blijft staan.
- **Een uitgave maken:** verhoog de versie in `FirmwareId` (in de `main.cpp` van het bord, bij een wijziging in `core/` of `targets/daisy/platform/` in allebei), bouw de firmware en dan de pagina.
- **In je eigen firmware:** `core/Update.h` (uitleg bovenin). De app moet uit het RAM draaien (`APP_TYPE = BOOT_SRAM`).
- **De eerste keer** moet er firmware op staan die dit al kan. Op een lege Daisy zet je bootloader en firmware met Device > Set up a new Daisy
  (BOOT en RESET, via WebUSB). Windows heeft daarvoor soms de driver WinUSB nodig (Zadig), Linux een udev-regel voor 0483:df11.
- Valt de stroom weg tijdens het schrijven, dan start de firmware niet meer; met Set up a new Daisy zet je hem er weer op.

### USB-audio
Firmware met `targets/daisy/platform/DaisyUsb.h` is ook een geluidskaart van 16 bits met 8 kanalen, zonder driver. Kies in het venster Device hoe die verdeeld zijn:
8, 6, 4, 2 of 0 kanalen van de computer naar de patch, en de rest terug; gewoon staat het uit. De keuze hoort bij de patch.
- `usb.in 0` t/m `usb.in 7`: van de computer; `usb.out 0` t/m `usb.out 7`: naar de computer. Een kanaal dat er in de gekozen verdeling niet is, geeft
  stilte of doet niets. Staat er zo'n box in de patch terwijl USB-audio uit staat, dan verschijnt er bovenin een knop om het aan te zetten.
- Na een andere keuze meldt de Daisy zich opnieuw aan bij de computer. De seriele poort is dan even weg en krijgt een ander COM-nummer; de editor
  vindt hem zelf terug en stuurt de patch opnieuw.
- Het werkt op 16, 32 en 48 kHz, niet op 96 kHz: dan is de geluidskaart er niet.
- De audioklok van de Daisy volgt die van de computer. De vertraging is ongeveer een blok plus 1 ms heen en anderhalf blok plus 1 ms terug, en wat de computer erbij doet.
- De gewone libDaisy laat te weinig USB-interfaces toe. `targets/daisy/platform/UsbInterfaces.c` lost dat op zonder libDaisy te wijzigen (twee regels in je Makefile,
  zie bovenin dat bestand). Zonder dat bouwt en werkt de rest gewoon, en toont de editor de keuze niet.

## Bediening
**F1** opent in de editor een lijst met alle toetsen en alle nodes, doorzoekbaar. Kort: **Ctrl+Z / Ctrl+Y** (ongedaan maken, 100 stappen; een schuifstand telt niet mee), **Ctrl+A**,
pijltjestoetsen (Shift = 10), **F** = alles in beeld, uitleg bij een box na 0,7 s stilhouden (kort; de hele tekst staat in Help). Tijdens het typen in een box staan zijn argumenten eronder, met uitleg bij dat waar de cursor staat. Een selectiekader kiest boxes en, als er geen box in zit, de draden erdoor (met **Alt**
ingedrukt altijd de draden).
- **N**: nieuwe box op de muispositie (is een draad geselecteerd, dan komt de box midden op die draad en wordt erin geplaatst). Typ de naam en eventueel
  argumenten, bijvoorbeeld `0.8` (een los getal is een constante), `clip 0 0.5`, `+ 3`, `scale 0 1 -1 1`, `audio.in 1`, `slider 0 10`, `num`. Tab bevestigt, Esc
  annuleert. Ongeldige tekst blijft open met een melding; klik je ernaast, dan vervalt ongeldige tekst.
- **Keuzelijst**: zodra je de naam typt klapt een lijst met passende nodes en modules uit (met argumentnamen en uitleg). Pijltjes of klik kiezen, Tab neemt de
  naam over zodat je de argumenten typt; nog een Tab bevestigt de box.
- **Eigen naam achteraan:** `slider 0 1 volume`, `audio.in 2 gitaar`, `midi.cc 1 74 filter`, `digital.in P8 voetschakelaar`. Alle bediening en alle in- en uitgangen
  (audio, USB, MIDI, GPIO) kunnen er een hebben. Hij begint bij het eerste woord dat geen getal of bekende parameter is; begint hij wel zo, zet hem dan tussen
  aanhalingstekens (`slider 0 1 "3 dB"`). Bij bediening staat hij in een strook boven de box (daar pak je de box ook vast), bij in- en uitgangen in de tekst. De
  naam doet verder niets. Een matrix heeft zijn naam vooraan, die geldt ook voor `read` en `write`.
- **DaisySP-objecten** heten `dsy.` + naam, bijv. `dsy.ladder`, `dsy.looper buf`, `dsy.osc 220` (zie [NODES.md](NODES.md#daisysp)).
  In de keuzelijst vind je ze ook zonder `dsy.` te typen (`lad` geeft `dsy.ladder`). Oude patches met namen zonder `dsy.` laden
  gewoon; de boxes krijgen dan de nieuwe naam (en worden iets breder, dus het laden zet ze waar nodig uit elkaar).
- **Argumenten** zijn de standaardwaarde van ingangen zonder draad, van links naar rechts (`clip` = ingangen `lo` en `hi`).
  Een ingang met een draad negeert zijn argument. Bij `audio.in` en `audio.out` is het argument het kanaalnummer.
- **Dubbelklik** op een box bewerkt de tekst; **Enter** of **F2** doet hetzelfde met de geselecteerde box (precies een). Verandert alleen een argument, dan gaat alleen die waarde naar de MCU en
  blijft de toestand van alle nodes behouden.
- **Draad**: sleep van een uitgang (onderrand) naar een ingang (bovenrand), of andersom, of klik op een aansluiting, beweeg en klik op de andere (Esc,
  rechtsklik of een klik op een lege plek: toch niet). Klik op een draad om hem te selecteren.
  **Dik en licht** is een draad met een waarde per sample (audio), **dun en grijs** een draad die een keer per blok verandert. Dat bepaalt de uitgang waar hij uit
  komt: zie je een dikke draad uit een regeling komen, dan kun je die met **R** op block-rate zetten.
- **Geen overlap:** boxes liggen nooit over elkaar. Laat je een box (of groep, of Alt-kopie) los op een bezette plek, dan
  schuift hij naar de dichtstbijzijnde vrije plek (minstens 8 px van andere boxes); net zo bij een nieuwe box, plakken,
  samennemen, uitlijnen en een box die door nieuwe tekst breder wordt. Schalen stopt tegen een andere box en een pijltje
  schuift niet tegen een box aan. Bij het laden (bestand of Daisy) worden boxes die over elkaar liggen uit elkaar gezet,
  ook in modules; de melding zegt hoeveel, en Ctrl+Z zet ze terug.
- **Shift ingedrukt loslaten** na het slepen van een box (of groep) over een bestaande draad plaatst die box in de draad: bron -> box -> bestemming,
  met behoud van het ingangsnummer. Bij een groep krijgt de box die het dichtst bij het midden van de draad ligt de verbinding, de rest
  beweegt mee (maximaal een box per draad). Tijdens het slepen met Shift kleurt de draad groen. Werkt ook met Alt (een kopie in de draad).
- **Raakzone**: ingangen en uitgangen hebben een ruimere raakzone, en een losgelaten draad kiest de dichtstbijzijnde ingang binnen 18 px.
- **Shift ingedrukt slepen** haalt een box (of groep) uit zijn keten: de draad loopt door van de bron naar de bestemmingen (ingangsnummer blijft, bij een box met
  meerdere ingangen telt de laagste aangesloten ingang; draden binnen een groep blijven). Laat je de box boven een andere draad los, dan komt hij daar in.
- **Esc** heft de selectie op (boxes en draden). Is er niets geselecteerd, dan ga je met Esc uit de module waar je in zit; tijdens het
  bewerken van een box annuleert Esc de bewerking en tijdens MIDI-learn stopt Esc het learnen.
- **Delete** verwijdert de selectie en verbindt de draden door zoals hierboven (een geselecteerde draad wordt gewoon verwijderd). Slepen op leeg vlak maakt een selectiekader, Shift voegt toe.
- **Alt+slepen** sleept een kopie weg (bij een groepsselectie de hele groep). De kopie ontstaat pas als je echt sleept (Alt+klik zonder slepen kopieert niets); Alt mag ook pas tijdens het slepen: de originelen springen dan terug en de kopie hangt aan de muis. **Ctrl+C / Ctrl+V** kopieert en plakt op
  de muispositie. Bij een groep gaan de draden tussen de gekopieerde boxes mee.
- **Audio in en uit:** `audio.in 0`, `audio.in 1`, ... en `audio.out 0`, ... Hoeveel er zijn hangt van het bord af: een Daisy Seed heeft er 2 in en 2 uit, de DXC Mother 10 en 10.
  Achter de naam verschijnt een lijst met de kanalen van je bord. Een **AC-gekoppeld** kanaal (zoals die van de Daisy Seed zelf) laat alleen geluid door, geen gelijkspanning; een
  **DC-gekoppeld** kanaal is ook bruikbaar voor CV. Er zijn ook namen die dat zeggen en vanaf 1 tellen: op de DXC Mother zijn `ac.in 1` en `ac.in 2` audiokanaal 0 en 1, en `dc.in 1` t/m `8`
  kanaal 2 t/m 9. Een kanaal dat je bord niet heeft is stil, en de box krijgt een oranje streepjesrand.
- **GPIO, de pinnen van de Daisy Seed:** altijd een keer per blok, dus niet voor audio.
  - De pin heet naar het pootje op het bordje, zoals je het aftelt: `P1` t/m `P15` en `P22` t/m `P37` (de andere zijn audio, massa en voeding). Achter de naam van de
    node verschijnt een lijst met de pinnen die kunnen, met de namen van de pinout erbij en welke je al gebruikt. `analog.out 29`, `D22` of `A7` typen mag ook: dat wordt `analog.out P29`.
  - `digital.in P8`: pin 8 (D7) als ingang, 0 of 1. Gewoon staat de pull-up aan (`up`: een knop naar massa geeft 0 als je drukt); `digital.in P8 down` kiest de pull-down, `digital.in P8 none` geen.
  - `digital.out P9`: pin 9 (D8), hoog (3,3 V) zolang de ingang boven 0 is. `gpio.in` en `gpio.out` zijn andere namen voor deze twee.
  - `analog.in P22` t/m `P32` en `P35`: een ADC-pin (A0 t/m A11), 0..1 voor 0..3,3 V. `analog.out P29` en `analog.out P30`: de twee DAC-pinnen, 0..1.
  - In een loop rekent `digital.in i` met het nummer van de chip: 0 is D0, dus P1.
  - Een pin kan maar een ding tegelijk, en alleen als de firmware hem niet zelf gebruikt; anders zegt de editor dat bij de box. De uitleg bij de muis noemt de pin.
    In je eigen firmware: zie [core/README.md](core/README.md).
- **Getalbox** (`num`, of `num min max` met grenzen): zonder draad op zijn ingang stel je er een getal mee in: sleep verticaal over een cijfer, of typ een getal zoals in Max/Pd: kies de box, typ cijfers (`.`, `-` vooraan) en druk Enter; de waarde wordt begrensd op de grenzen, Esc of een klik elders annuleert. De linker- en bovenrand slepen de box, en Ctrl+slepen overal.
  **Het cijfer dat je vastpakt bepaalt de stap:** bij `123.45` telt het meest linkse cijfer in stappen van 100 en het meest rechtse in stappen van 0,01 (2 px per stap; Shift = tien keer zo fijn). Een streepje onder het cijfer laat zien welk je pakt. Rechts van het laatste cijfer telt het gewoon door: daar staan de nullen die niet getekend worden, dus ook bij `0` kies je zo tienden, honderdsten, enz.
  De breedte van de box bepaalt hoeveel cijfers je ziet (hoogstens 7, meer heeft een float32 niet); nullen aan het eind worden niet getekend. Past het deel voor de punt niet, dan staat er bijv. `1.2e6`.
  Met een draad op zijn ingang toont hij de waarde die binnenkomt en geeft hij die ongewijzigd door; er is dan niets in te vullen. Alleen cellen met een getalbox worden teruggestuurd; hoe vaak staat bij *Values per second* in het venster **Device**. De oude naam `numbox` werkt nog en wordt `num`. Een box wordt 3 s rood bij een foutmelding.
- **Slider** (`slider lo hi kromme stap`): schuif met eigen grenzen: een balk die de box vult tot de stand. Is de box breder dan hoog, dan is hij horizontaal (schalen, of rechtsklik > Slider horizontal / vertical). Hij is een echt nodetype met de stand in zijn eigen cel: een constante die je met de muis instelt (verslepen stuurt alleen die waarde). Tijdens het slepen staat de waarde ernaast. Stand en grenzen worden bewaard en komen terug bij laden uit de MCU. De linker- en bovenrand slepen de box zelf, en Ctrl+slepen overal.
  Met een draad op zijn ingang is hij een **statusbalk**: hij toont de waarde die binnenkomt binnen zijn eigen bereik, in dezelfde kleur. Het signaal komt er ongewijzigd uit; met de muis bedienen en MIDI-learn kan dan niet. (Voor een piekmeter in dB is er `meter`.)
  **Kromme en stapgrootte** (ook bij `knob`, `sliders` en `knobs`): het derde argument is de kromme, 1 is recht, groter is fijner aan de onderkant (`knob 20 20000 3` voor een
  frequentie) en tussen 0 en 1 fijner aan de bovenkant: `waarde = lo + plek ^ kromme * (hi - lo)`. Het vierde is de stapgrootte, 0 is traploos: `slider 0 10 1 0.5` geeft 0, 0.5, 1, ...
  Beide gelden ook voor een regelaar die je met MIDI-learn koppelt; een waarde die er met een draad in komt blijft zoals hij is.
- **Draaiknop** (`knob lo hi kromme stap`, ook `potmeter`): net als de slider, maar rond; sleep verticaal over de knop (omhoog = meer, 150 px = het hele bereik, Shift = tien keer zo fijn). De kop sleept de box. Met een draad op zijn ingang toont hij de waarde die binnenkomt en geeft hij die ongewijzigd door, net als een slider.
- **Toggle** (`toggle`): een vierkante drukknop: een klik zet hem aan (1, gekleurd) of uit (0). **Trigger** (`trigger`, ook `bang`): een klik geeft een puls van een tick (0, 1, 0) en de bliksemschicht licht even op. Beide zijn altijd vierkant.
  Beide hebben een ingang die werkt als een druk op de knop: elke stijgende flank (van <= 0 naar > 0) zet de toggle om of geeft een puls van de trigger. Klikken en MIDI-learn blijven ernaast werken. Met een sample-rate ingang (audio) rekenen ze per sample en duurt de puls een sample. Staat de ingang al hoog bij het laden, dan telt dat niet als flank.
  Bij beide verplaatst slepen de box; alleen een klik zonder slepen bedient hem.
- **Momentary** (`momentary`, kort `mom`): een ronde drukknop die 1 geeft zolang je hem ingedrukt houdt en 0 zodra je loslaat, met de muis of met een geleerde noot (**L**). De ingang doet hetzelfde: boven 0 is ingedrukt, daarna los.
  Muis, noot en ingang bedienen dezelfde knop: wat het laatst gebeurt telt. Omdat klikken hem bedient, versleep je de box aan zijn linker- of bovenrand, of met Ctrl. Ingedrukt wordt niet bewaard: na het laden is hij los (of volgt hij zijn ingang).
- **Toggle met standen** (`toggle 5 10`, `toggle 0 5 7`): de argumenten zijn de waarden die hij geeft. Met twee blijft het een knop: uit is de eerste waarde, aan de tweede. Met drie of meer (hoogstens 64) wordt het een **schuifregelaar** met een vak per stand, de eerste onderaan (of links, als de box breder is dan hoog); klik of sleep naar een stand.
  Hij heeft dan twee ingangen. **in**: elke stijgende flank geeft de volgende stand, en na de laatste weer de eerste. **index**: een *verandering* van dit signaal kiest de stand, vanaf 0 (naar beneden afgerond, begrensd); bij het laden verandert er niets, en met de muis bedienen blijft kunnen.
- **VU-meter** (`meter`, ook `vu`): verticale balk met de piek van het aangesloten signaal, van -60 dB (leeg) tot 0 dB (vol), rood vanaf 0 dB. De MCU houdt de piek bij en laat hem
  in ongeveer 0,3 s terugvallen; de editor leest hem net als een getalbox (zo vaak als *Values per second* in het venster **Device**).
- De stand van slider, knob, toggle en num wordt bewaard (in het patchbestand en in de Daisy) en komt terug bij laden uit de MCU; een trigger en een momentary hebben niets om te bewaren.
- **Matrix van bediening** (`sliders`, `knobs`, `nums`, `toggles`, `triggers`, `momentaries` of kort `moms`): de argumenten zijn rijen en kolommen, en bij de eerste drie dan min en max. `sliders 3 4 0 10` is een veld van 3 rijen en 4 kolommen schuiven van 0 t/m 10; met een enkel getal is het een rij (`toggles 8`). Hoogstens 64 cellen.
  Er zijn vier in- en uitgangen: **row**, **col**, **value** en **index** (row, col en index tellen vanaf 0). De uitgangen geven de gekozen cel en zijn stand. Een ingang zonder draad verandert niets:
  - index met een draad kiest de cel op nummer, in plaats van row en col (niet samen). De box zegt hoe er geteld wordt: `knobs row 4 2` rij voor rij (standaard),
    `knobs col 4 2` kolom voor kolom omlaag. Verander je dat, dan houdt elke knop zijn stand.
  - met een naam vooraan (`toggles steps col 4 2 0 1 2`) leest `read steps` de cellen op index, ook cellen die nooit gekozen zijn en meteen na het opstarten; een aparte
    `buffer` is niet nodig. De naam staat boven de cellen in de box. `write steps` zet ze, alleen als index of value verandert. Dat kan niet als er een draad op value of state van de matrix zit.
  - row en col met een draad: die cel is gekozen (naar beneden afgerond, buiten het veld de laatste). Zonder draad: de cel die je het laatst aanraakte, met de muis of via MIDI. Je kunt ook maar een van de twee aansluiten.
  - value met een draad: een *verandering* van dat signaal zet de gekozen cel. Een andere cel kiezen schrijft dus niets, en je kunt de cellen gewoon blijven bedienen. Bij `toggles` is meer dan 0 aan, bij `triggers` geeft een flank een puls.
    Bij `momentaries` is de gekozen knop ingedrukt zolang value boven 0 is; kies je intussen een andere, dan gaat de vorige los. Loslaten kiest niets. Met een naam (`moms pads 4 4`) leest `read pads` elke knop, ook als je er meer tegelijk indrukt.
  - `toggles` met standen: `toggles 4 2 10 20 30` is een veld van 4 rijen en 2 kolommen schuiven met de standen 10, 20 en 30, voor elke cel dezelfde. Vanaf drie standen geeft een flank op value de volgende stand van de gekozen cel, en is er een vijfde ingang **state** die bij een verandering zijn stand kiest. `toggles 4 2 5 10` blijft een veld knoppen.

  De gekozen cel heeft een blauwe rand (als er iets op de box is aangesloten). Een matrix rekent block-rate. Elke cel bedien je zoals de losse box, zonder label in de cel (te klein): een geleerde cel is oranje (bij de beeldschermen: een stipje), en de uitleg bij de muis noemt de koppeling. De rand of Ctrl+slepen versleept het geheel; aan de rechter- en onderrand schaal je het.
  Oude patches met `bus.slider`, `bus.knob`, `bus.toggle`, `bus.trigger`, `bus.num` of `bus.meter` blijven werken: zo'n box wordt bij het laden een module met losse bediening en een bus.
- **Bediening in een module** is altijd zichtbaar in de box van die module (ook die van een module daar weer in, een if of een loop), en je bedient hem daar direct.
  Gewoon staat alles op dezelfde plek ten opzichte van elkaar als erin, zonder lege ruimte. **Ctrl+slepen** aan een stuk bediening verzet hem in die box, zonder dat de
  plek in de module zelf verandert; alle boxen met dezelfde module krijgen die indeling. Rechtsklik > Place controls automatically again haalt dat weer weg. Ctrl+klik
  opent de module. Bij een loop bedien je de box die voor alle kopieen geldt.
- **Schuiven en zoomen:** het scrollwiel zoomt rond de muis, slepen met de middelste of rechter knop schuift; **F** of Fit zet alles in beeld.
- **Connect** is een lijst met alles waar een patch op kan spelen: een Daisy, of de app zelf (In app). De knop wordt groen zodra er een Daisy aangesloten is die je al eens gekozen hebt (een nieuwe kan de browser pas zien als je hem kiest). Eenmaal verbonden staat daar
  de naam van het bord, met dezelfde lijst eronder: zo wissel je zonder eerst te verbreken. **Disconnect** is een kleine knop helemaal rechts.
- **De balk bovenin:** **Connect**, **File** (openen, opslaan), **Examples** en **Edit** zijn menu's (met een pijltje): een klik ernaast sluit ze. **Device** (bord, samplerate, blokgrootte, USB-audio, overbelasting,
  bewaren) en **Help** zijn vensters: die blijven open terwijl je werkt, tot je op het kruisje, op Esc of nog eens op de knop drukt. Daarnaast waar je
  bent: in een module staat er een knop **Back**. Rechts de laatste melding; klik erop voor alle meldingen. Er staat een menu of venster tegelijk open.
- **Het bord:** in het venster Device staat bij **Choose target** voor welk bord de patch is. Zit er een Daisy aan, dan bepaalt die het. Kies je een ander bord dan wat eraan zit, dan gaat de Daisy los.
  Kies je daar **In app**, dan speelt de patch meteen, zonder Connect, en staan er geen instellingen die alleen over een bord gaan. Koos je dat het laatst, dan speelt de app de volgende keer vanaf je eerste klik, zonder Connect. De lijsten met kanalen, pinnen en samplerates laten dan
  alleen zien wat dat bord heeft, en een pin die er niet is of bezet is geeft een fout bij de box. De patch onthoudt zijn bord: openen zonder Daisy kiest het weer.
- **De balk onderin:** peilmeters voor alle audio-ingangen en -uitgangen, lampjes voor MIDI, het laatst ontvangen en verzonden bericht, de belasting en de ruimte op de MCU.
- **Uitlijnen en verdelen:** rechtsklik op een groep geselecteerde boxes. Sneltoetsen: **Alt+pijltjes** = links, rechts, boven, onder uitlijnen; **Alt+H** / **Alt+V** =
  midden horizontaal / verticaal; **Alt+Shift+H** / **Alt+Shift+V** = horizontaal / verticaal verdelen (vanaf drie boxes).
- **Voorbeelden:** patches met uitleg erin, van een eerste toon tot synth, drums, effecten, sampler en MIDI. Je opent een kopie zonder bestand; hij gaat pas
  naar de Daisy als je op **Send to device** klikt. Voorbeelden met de naam van een bord erachter werken alleen op dat bord.
- **Projecten:** een patch staat in een projectmap: `delay/delay.direk` met de map `delay/modules/` ernaast. **File > Save as project** vraagt een map en een
  naam (`delay`) en maakt dat aan. Kies je een bestaande projectmap, dan komt de patch daarin (een project kan meer patches hebben). Een ouder project met
  een map `subpatchers/` blijft die gebruiken. **Projectmap openen** opent patch en modules; een los bestand kan ook.
- **Bestandsformaat:** een patch is een `.direk`-bestand: JSON met een box en een draad per regel, dus goed te lezen en met git te
  vergelijken (een box verplaatsen verandert een regel). De inhoud van een module staat er een keer in. Mislukt het opslaan
  halverwege, dan blijft het oude bestand heel. Vooraan staat ook voor welk bord hij is (`"board": "dxc-mother"`).
  De vorm staat bovenin [editor/patchfile.py](editor/patchfile.py); versie 7 kent ook de eigen namen en
  de plek van bediening in de box van een module, en versie 6 opent gewoon.
- **Oude patches (`.pd`, `.json`) omzetten:** `py -3 tools/convert_patches.py <map of bestand>` (Windows; elders `python3`). Elke
  `<naam>.pd` krijgt een `<naam>.direk` ernaast, ook in `subpatchers/`; het oude bestand blijft staan. De editor zelf opent alleen `.direk`.
- **Namen van boxes:** een box heet in de editor zoals in [NODES.md](NODES.md), in een expressie en in het bestand: `phasor`, `clip 0 1`,
  `audio.in 0`, `audio.out 0` (kanalen tellen vanaf 0). De oude namen `adc`, `dac`, `map`, `gpio.in` en `patcher` worden bij het typen en laden
  `audio.in`, `audio.out`, `scale`, `digital.in` en `module`. De Pd-namen (`phasor~`, `adc~ 1`) kent de editor niet meer; oude `.pd`-patches krijgen
  bij het omzetten de goede namen. Een ingang zonder draad of argument is meestal 0: `[*]` vermenigvuldigt dan met 0.
- **Modules als bestanden:** in een project schrijft de editor bij elke keer opslaan elke module van de patch als `modules/<naam>.direk` (nieuwe, en die je in deze
  patch veranderd hebt). `[naam]` typen haalt een module uit die map als hij nog niet in de patch zit; de namen staan ook in de keuzelijst. Een patch houdt zijn
  eigen kopie. Is het bestand intussen veranderd (door een andere patch), dan wordt het niet overschreven: de box krijgt een oranje hoekje, de uitleg en de melding zeggen
  wat er is ("the file is newer" of "have both changed"), en rechtsklik geeft *Reload from file* of *Save to file*. Standen van knoppen en
  MIDI-learn in een module horen bij de box en tellen niet als verandering.
- **Slepen:** sleep een `.direk`-patch of een projectmap uit de Verkenner op de pagina om hem te openen.
- **Herverbinden:** geselecteerde draden hebben een handvat aan beide
  uiteinden. Sleep een handvat naar een andere ingang of uitgang; loslaten op niets zet de draad terug. Alt+slepen vanaf een aangesloten
  ingang pakt die draad ook.
  **Meerdere draden tegelijk:** selecteer ze (Shift+klik of een selectiekader) en sleep een handvat: die kant van alle geselecteerde
  draden gaat mee. Op een uitgang komen ze allemaal uit die uitgang; op een ingang krijgt elke draad zijn eigen ingang, van links naar
  rechts vanaf de aangewezen ingang (op volgorde van hun bron). Zijn er te weinig ingangen, dan gaat de rest terug.
- **In- en uitgangen draaien:** toets **T** (of rechtsklik) zet van de geselecteerde boxen de ingangen links en de uitgangen rechts, nummer 1
  bovenaan; nog eens T zet ze terug. Hoger of lager maken doe je dan aan de onderrand; de tekst blijft horizontaal.
- **Box schalen:** sleep de rechterrand van een box om hem breder of smaller te maken; de ingangen en uitgangen verdelen zich gelijk over de breedte. Maak je hem smaller
  dan zijn tekst, dan loopt die over meer regels (niet smaller dan het langste woord). Laat je hem bij zijn gewone breedte los, dan volgt hij de tekst weer.
  Bediening (`slider`, `knob`, ...) en `num` hebben ook een onderrand om te slepen. Ook schalen lijnt uit: de breedte zo dat de aansluitingen onder die van andere
  boxen komen (of de rechterrand gelijk ligt), de onderrand op de rand of het midden van een andere box.
- **Uitlijnen tijdens slepen:** een ingang klikt recht onder de uitgang waar zijn draad vandaan komt (en een uitgang recht boven de ingang waar zijn draad heen gaat),
  binnen 10 px. Anders klikken onder elkaar de in- en uitgangen vast op die van andere boxes, en naast elkaar de boven- en onderranden en middens (binnen 6 px). Een
  dunne grijze stippellijn laat zien waarop.
- **Klembord:** Ctrl+C zet de selectie als JSON-tekst op het systeemklembord; Ctrl+V plakt die weer, ook in een andere geopende editor. Je kunt ook de complete inhoud van een patchbestand (bijv. `patch.direk`) kopieren en met Ctrl+V plakken: de boxes komen dan bij wat er al staat, in de weergave waar je bent (Ctrl+Z maakt het ongedaan). MIDI-learn-koppelingen gaan mee.
- **Module (Ctrl+E):** de selectie wordt een module: een box met een naam (`module1`, `module2`, ...; dubbelklik bewerkt hem). Elke draad die de selectie in- of uitgaat wordt een
  `[in n]` of `[out n]`. **Ctrl+klik** opent de module; de knop **Back**, **Esc** (zonder selectie) of Backspace gaat terug. (Eerder heette dit een subpatch.)
- **Boxen erin en eruit:** sleep een of meer boxen op een module, if of loop en laat los: ze gaan erin, met alle verbindingen. Tijdens het slepen krijgt de module een groene rand. In een
  module haalt **U** (of rechtsklik) de selectie eruit: die komt ernaast te staan, ook met alle verbindingen. Aansluitingen komen erbij, worden hergebruikt of
  verdwijnen vanzelf. Een box die de voorwaarde van een if maakt kan er niet in, en uit een loop halen kan niet (daar bestaat de box een keer per kopie). Een
  blokvertraging kan niet over de rand van een module: die vervalt, met een melding. Komt de module vaker voor, dan verandert hij overal en blijven lege aansluitingen staan.
- **Aansluitingen een naam geven:** dubbelklik op een in- of uitgang van een module-box (of rechtsklik > Name), of typ de naam in de module: `[in 0 geluid]`. De namen
  staan klein in de box naast de aansluitingen, en in de uitleg bij de muis.
- **Bediening in een module aanpassen:** dubbelklik erop in de box van de module (bij een schuif of knop: op zijn naam mag ook), of rechtsklik > Edit this control. Je wijzigt zijn tekst
  (bereik, naam) zonder de module te openen; het geldt voor elke module met die naam. **Naam geven** in hetzelfde menu wijzigt alleen de naam, ook bij een losse box.
- **If-box (`[if]` of `[if naam]`):** een module die alleen rekent als zijn eerste ingang niet 0 is. Typ `if`, of zet een selectie erin
  met Ctrl+Shift+E (of sleep er boxen op); Ctrl+klik opent hem, rechtsklik > Unpack haalt de if weer weg.
  - Uit kost de inhoud geen cpu (een test per stuk programma). De uitgangen houden hun laatste waarde, ook audio, en de toestand
    (fase, teller, filter, delay) staat stil tot hij weer aan gaat. Een `audio.out` *in* een if zwijgt als hij uit is (hij schrijft dan niet);
    een `trigger` erin gaat pas af als de if weer aan is, en `midi.in` erin mist de berichten van die tijd.
  - De voorwaarde is block-rate: hij beslist een keer per tick (1 ms). Komt er een audio-draad op `[in 0]`, dan meldt de editor dat; zet de box
    ervoor op block-rate (R). Niets aangesloten = uit.
  - Audio die blijft staan is een gelijkspanning: wil je stilte zonder klik, laat dan eerst een envelope uitklinken. Dat kan vanzelf:
    maak de voorwaarde `gate || env > 0`, met de envelope *in* de if en de `>` *erbuiten* op block-rate. De if gaat dan uit zodra
    de envelope 0 is.
- **Module typen:** `[module naam]` (of `[sub naam]`) maakt een lege module, `[naam code]` een met de code als losse boxen erin (de code zoals in
  een expressiebox, ook met meerdere regels: lege plekken en `in(n)` worden de ingangen, regels zonder `=` en `out(n) =` de
  uitgangen). `[naam]` van een bestaande module is nog een box met dezelfde inhoud; `[naam code]` met een naam die al bestaat
  geeft een melding. Een nodenaam (`[clip 0 1]`, `[delay ...]`) is altijd de node. `patcher naam` werkt ook nog.
- **Parameters (vast bij het compileren):** `[fb 0.5]` of `[n 5 * samplerate]` is een parameter: een naam met een vaste
  waarde (getallen, andere parameters, `samplerate`, `blocksize`, `+ - * / %`). De box heeft een uitgang zoals een constante, en
  de naam mag overal waar een getal mag, ook in modules: `[* fb]`, `wrap(, , n)`, `for i 0 n`. Een module kan namen
  gebruiken die nergens een waarde krijgen (`[echo wrap(in(0), , time_ms) * fb]`); de box geeft ze: `[echo time_ms=6 fb=0.5]`.
  Twee echo-boxen delen de inhoud, elk met eigen waarden; een waarde van de box wint van een parameter met dezelfde naam.
  Ontbreekt een waarde, dan geeft compileren een fout.
  **Hernoemen** (`[fb 0.5]` wordt `[gain 0.5]`, of `[echo time_ms=6]` wordt `[echo tm=6]`) hernoemt ook waar de naam gebruikt
  wordt: in boxes, expressieboxen, loopgrenzen en modules. Geeft een andere box van een gedeelde module zelf een waarde
  met die naam, dan blijft de inhoud gelijk en krijgt de box die de parameter van buiten gebruikte `fb=gain` (of `tm=time_ms`).
  Ctrl+Z zet alles terug.
- **In- en uitgangen:** `[in 0]`, `[in 1 mix]`, `[out 0]`: het nummer bepaalt de in-/uitgang van de module-box, niet de plek.
  Een gat (`[in 0]` en `[in 2]`) of twee keer hetzelfde nummer geeft een fout; zonder nummer krijgt hij het eerste vrije. Oude
  patches krijgen bij het laden nummers van links naar rechts (zoals hun volgorde was).
  In een expressiebox kiest `in(n)` ook de pin: `wrap(in(1), , 100)`. De compiler klapt alles open: de MCU ziet gewoon alle boxes. Een fout in een module kleurt de box rood.
- **Rechtsklikmenu:** rechtsklik op een box (die nog niet geselecteerd is, wordt dan de selectie) geeft wat er met die box of de selectie kan; op een draad:
  blokvertraging en verwijderen; op een aansluiting van een module ook: naam geven.
- **Module uitklappen:** de boxes uit de module komen terug als losse boxes op de plek van de module-box (het omgekeerde
  van Ctrl+E). Draden via een `inlet` of `outlet` worden rechtstreekse draden, een blokvertraging blijft alleen op draden die al
  binnen de module liepen (net als bij het compileren, dus de patch klinkt hetzelfde). Ctrl+Z zet de module terug.
- **Modules bewaren in en terughalen uit de Daisy:** bij elke opslag zet de editor de complete patch (modules met namen, boxformaten, MIDI-learn, buffernamen en de bestandsnaam) gecomprimeerd in de meta-ruimte van de Daisy (24 kB, vanaf byte 8192).
  Laad je de graph uit de Daisy (bij verbinden), dan komt die patch terug in plaats van een platte graph, zonder iets opnieuw te sturen: de toestand op de Daisy blijft. De editor controleert eerst of de bewaarde patch precies het programma geeft dat draait; zo niet (bijv. gewijzigd en nog niet bewaard),
  dan komt de platte graph terug en staat de reden in de melding. Opslaan stuurt alleen de stukken meta die veranderd zijn.
- **Kleuren:** alle in- en uitgangen (audio, USB, MIDI, GPIO) zijn groen, een module is blauw, en bediening en MIDI-boxen die via MIDI-learn gekoppeld zijn paars. Waar een midi-box aan gekoppeld is staat al in zijn tekst (`midi.cc 2 74`: kanaal 2, CC 74). Een via MIDI-learn
  gekoppelde bedieningsbox toont kanaal en nummer in de box zelf, in een strook onderin (bij een num rechts in de regel; een cel van een matrix krijgt alleen de kleur), bijv.
  `CC74 k3`, `N60 k1` (noot), `PB k2` (pitch bend), `AT k1` (aftertouch), `PC k1` (program change), `NRPN1000 k5`; k = kanaal 1..16
  zoals op apparaten. De box wordt daarvoor iets hoger (of breder) en schuift opzij als hij dan een andere box raakt. De uitleg bij
  de box (muis stilhouden) noemt de koppeling voluit.
- **MIDI-learn (L):** de geselecteerde midi-box knippert met `MIDI learn: waiting for a controller (CC)...` erboven en de melding bovenin zegt waar hij op wacht. Speel een noot of beweeg een regelaar: de box krijgt kanaal (en cc-nummer), te zien in zijn tekst. Een noot voor een cc-box wordt genegeerd en learn blijft wachten. Nog eens **L** of **Esc** stopt. Ctrl+Z maakt een learn ongedaan; verander je de argumenten zelf, dan is de box niet meer 'geleerd'.
- **Een reeks inleren:** selecteer meer boxen en druk een keer op **L**: ze komen een voor een langs in leesvolgorde (rij voor rij, van links naar rechts), ook alle cellen van een matrix en de bediening in een module. Na elk bericht knippert de volgende en de melding telt mee (`3 van 12`). Een regelaar die in de reeks al gebruikt is telt niet nog een keer, dus je kunt gerust doordraaien. **L** of **Esc** stopt; wat al geleerd is blijft.
  Rechtsklik op een cel of op bediening in een module: MIDI-learn (of loskoppelen) van alleen dat onderdeel.
- **MIDI-learn op bedieningsboxen (L):** selecteer een box en druk op **L**. Bij een **toggle** of **trigger** wacht hij op een noot: elke aanslag zet de toggle om of geeft een puls. Een **momentary** geeft 1 zolang de noot ingedrukt is.
  Een **toggle met drie of meer standen** neemt beide: een noot geeft de volgende stand, een regelaar (CC, NRPN, enz.) verdeelt zijn bereik gelijk over de standen.
  Een **slider**, **knob** of **num** neemt een regelaar (CC), een NRPN (14 bit als er CC 38 komt), pitch bend, kanaal- of polyfone aftertouch, program change of de
  velocity van een noot (elke aanslag zet de box, ook een even harde; noot uit zet hem op 0); de waarde wordt geschaald naar de grenzen van de box (een num zonder grenzen krijgt de ruwe waarde, 0..127 of 0..16383).
  Een noot telt pas als je hem loslaat: geef je terwijl je hem vasthoudt aftertouch, dan wordt het aftertouch. De MCU zet de stand zelf
  (ook zonder editor); de editor toont hem en bewaart hem. De box houdt zijn stand tot er een nieuw bericht komt (geen sprong bij het laden).
  **Shift+L** koppelt de geselecteerde boxen los. De koppeling gaat mee in het patchbestand, het klembord en de Daisy.
- **Waarde op een draad:** houd de muis even stil op een draad: je ziet wat er nu doorheen gaat (bij een bus elk kanaal, tot acht) en van waar
  naar waar hij loopt. De editor leest die cellen tien keer per seconde uit de MCU; bij audio is het dus een momentopname.
- **Uitleg bij in- en uitgangen:** houd de muis stil boven een ingang/uitgang voor naam, beschrijving, standaardwaarde, waar de draad vandaan komt en (bij uitgangen) de actuele waarde.
- **Pinnen:** een ingang met een getal in de box heeft geen pin (`clip 0 1`: alleen `in`). Een draad op een ingang wist het getal ervan.
- **Expressiebox (meerdere nodes in een box):** met haakjes typ je een expressie, bijv. `wrap(audio.in(0) + 5, change(), 1)`.
  Elke lege plek is een pin (van links naar rechts), ook de ingangen die aan het einde van een aanroep ontbreken; een naam zonder
  haakjes (`change`) heeft al zijn ingangen open. De box heeft de uitgang(en) van de buitenste aanroep (`dsy.svf(audio.in(0))`: alle
  uitgangen van svf). Niet in een expressiebox: bedieningsboxen, audio-, GPIO- en midi-uitgangen, modules, loops, bus-boxen en namen van draden.
  cpu per box telt de hele expressie. Is het maar een node (`clip(, 0, 1)`), dan wordt het een gewone box in de gewone notatie
  (behalve met een lege plek: `if(, , 5)`).
- **sysex uit:** `midi.sysexout("abc", , 65, )` stuurt `F0 'a' 'b' 'c' <in1> 65 <in2> F7` zodra een ingang verandert (en bij het
  laden). Tekst (ascii) en getallen staan vast, elke lege plek is een ingang; een ingang wordt een byte (afgerond, begrensd op
  0..127). `[midi.sysexoutbuf naam]` stuurt buffer `naam` als sysex als gate stijgt (`midi.sysexoutbuf naam always`: zolang gate
  > 0), elk element een byte tot de eerste negatieve waarde. midi.sysexout klapt open tot een eigen buffer met
  `midi.sysexoutbuf ... always`; de firmware haalt de berichten op met `sysexOut()` (zie `core/README.md`). Een bericht gaat
  nooit half: past het niet meer in de wachtrij (1 kB), dan wacht de box. Hoogstens 254 bytes tussen F0 en F7.
- **midi.clock:** `[midi.clock 6]` heeft vier uitgangen: clock (hier een puls per zes clock-berichten, dus zestienden; 24 = kwartnoten), run
  (1 na start of continue, 0 na stop), start en continue (elk een puls). De clock telt vanaf start; continue gaat verder waar stop het liet, of
  op de plek van song position. De pulsen duren een tick (1 ms) en komen ook als er na stop nog clock binnenkomt: vermenigvuldig met run als je dat niet wilt.
- **midi.noteout:** letterlijk wat erin gaat: gate > 0 is een note-on, anders een note-off, met noot, vel en kanaal zoals ze binnenkomen. Hij stuurt bij
  het laden en als een van de ingangen verandert, ook bij lage gate. Een vorige noot uitzetten doe je zelf in de patch.
- **midi.note:** `[midi.note 1]` geeft het laatste notenbericht op kanaal 1 letterlijk: gate (1 = note-on, ook met vel 0; 0 = note-off), pitch en vel.
  Elk bericht krijgt een eigen tick. Hij onthoudt geen ingedrukte noten.
- **midi.keys:** `[midi.keys]` achter `midi.note` (gate, pitch en vel op gate, pitch en vel) maakt er een keyboard van: de laatst ingedrukte toets, en laat je
  die los, dan de vorige met zijn eigen vel. Een note-on met vel 0 telt als loslaten.
- **midi.nrpn:** volgens de MIDI-standaard. CC 99 en 98 kiezen de parameter en die blijft gekozen, tot een RPN (CC 101/100) of null (127, 127). CC 6 is het
  grove deel, CC 38 het fijne, CC 96/97 een stap omhoog/omlaag; andere berichten ertussen mogen. Een verschil: met 14 bits wacht de box na CC 6 op
  CC 38, anders schiet de waarde bij elke verandering heen en weer. Stuurt een zender geen CC 38: `[midi.nrpn 1 300 7]`. Een geleerde bediening
  volgt de 14-bits waarde.
- **lookup en bank:** `[lookup 4 5 8 3]` is een vaste tabel: ingang idx (naar beneden afgerond, buiten de tabel de eerste of
  laatste waarde), uitgang 1 de waarde, uitgang 2 het aantal waarden; de waarden mogen parameters en rekenen zijn. `[bank seq 8]`
  maakt buffer `seq` van 8 plekken met een ingang per plek (elke sample geschreven), uitgang = grootte; lees hem met `read seq`.
  Beide bestaan alleen in de editor: de compiler klapt ze open tot `buffer`, `write`, `read` en constanten (zoals een expressiebox),
  dus de firmware hoeft niet te veranderen. Een lookup kost een eigen buffer (`lookup.<nummer>`, van de 16) en per waarde een
  `write` die een keer per blok draait.
- **Meerdere regels in een box:** Enter geeft een nieuwe regel, Tab maakt de box af (ook voor een keuze uit de lijst).
  Elke regel zonder `=` is de volgende uitgang (`wrap(, , 100)` en `change()` op twee regels: twee uitgangen);
  `out(1) = x` kiest de uitgang, `out(1)` rechts van `=` leest hem, en `var1 = ...` is een naam die alleen in de box bestaat.
- Decimale komma mag (`0,5`). Namen zijn niet hoofdlettergevoelig; `add`, `mul`, `and` enz. werken als alias. Kiezen tussen twee waarden is
  `? a b` (met haakjes ook `if(, a, b)`); `if` zonder haakjes is de if-box.

## Bus: meer kanalen op een draad (bus.*)
Een multikanaals draad is een rij cellen. De editor klapt bus-boxen bij het compileren uit naar gewone instructies, dus de firmware
verandert niet; elk kanaal kost wel een boxcel en een instructie (maximaal 64 kanalen per box).
- `bus.== 4 3 6 7`: kanaal k van de ingang == argument k geeft 0 of 1 op kanaal k van de uitgang.
- `bus.join n`: n ingangen worden een draad (de kanalen komen achter elkaar). `bus.split 4 3 1 2`: knipt een draad in stukken van 4, 3, 1 en 2 kanalen
  op uitgang 1 t/m 4; de laatste uitgang (altijd aanwezig, dus 5 bij dit voorbeeld) krijgt de rest, of niets als er niets overblijft.
- Verschilt het aantal kanalen van uitgang en ingang, dan wordt het laatste kanaal herhaald naar de lege kanalen (een gewone draad gaat dus naar alle kanalen)
  en vallen overtollige kanalen af. Een gewone (niet-bus) node leest van een bus-draad alleen kanaal 1.
- `bus.join` en `bus.split` kosten geen cel of instructie. Draden via een split hebben een uitgangsnummer (in het patchbestand het tweede getal van een draad).
- `bus.audio.in 0 1`: audio-ingang 0 en 1 op een draad; `bus.audio.out 0 1`: kanaal k naar audio-uitgang argument k; `bus.read naam [modus] n`: leest n plekken uit een buffer.
- Bij laden uit de MCU komen bus-boxen terug: de editor bewaart een kleine tabel (de bus-boxen, hun kanalen en alle draden eraan) achter de posities in de meta-ruimte van de MCU. Past hij niet (grote bus-structuur) of klopt hij niet met het programma, dan komen het gewone boxes terug die hetzelfde doen; de editor meldt dat.
- Tot 22 december 2026 heetten ze `mc.*` (`bus.join` was `mc.combine`), en `bus.audio.in` en `bus.audio.out` heetten `bus.adc` en `bus.dac`. Oude patches openen gewoon; bij opslaan krijgen ze de nieuwe naam.

## Feedback
Een draad terug naar een eerdere box (of naar de box zelf, bijvoorbeeld `+` naar zijn eigen ingang) is toegestaan.
Zo'n draad leest de waarde van de **vorige sample** en wordt met dikke streepjes getekend. Bij een lus kiest de editor
automatisch de laatst gemaakte draad van die lus. Wil je het zelf bepalen, zet dan een `z` in de lus: die vertraagt
precies een sample en wordt altijd als laatste uitgevoerd. Een lus van alleen `z`'s kan niet.
Een lus door de **in**- of **feedback**-ingang van een `delay` heeft geen vertraagde draad nodig: de delay breekt hem zelf (eerst lezen,
later schrijven), dus de echo komt precies `time` samples later. Zo'n lus rekent per blok (zie versie 20).
Een draad kan ook een **blokvertraging** krijgen: selecteer hem en druk B, of rechtsklik erop. Hij levert de bron dan een blok later
(48 samples; bij een kleinere `process()` die grootte) en wordt dik gestippeld getekend. Een lus erdoor rekent per blok in plaats van per
sample (een lus van 20 boxen: cpu 9,0 -> 5,5 %). Zo'n draad telt als een box voor het maximum aantal nodes; hij gaat tussen twee gewone boxen
(geen module-in/uitgang, bus-box of box met meer uitgangen) en wordt met de patch bewaard (`block_delays`).

## Protocol (versie 45)
Frame: `COBS(cmd | payload | crc8) 0x00`, little-endian, CRC-8 poly 0x07. Celwaarden zijn `float32`; celadressen, offsets en lengtes `u16`.
PC -> MCU: `PING`, `RESET`, `MEM_WRITE(adres, n, n x float32)` (bit 7 van n: toestand, niet bewaren), `PROG_WRITE(offset, bytes)`, `PROG_COMMIT(lengte, watch_n, blokdeel)`,
`SAVE`, `META_WRITE(offset, bytes)` (ondoorzichtig voor de MCU: posities en de complete patch), `DUMP(soort, eerste, aantal)`, `SETTINGS(report_hz, cells_div)` (`report_hz` wordt genegeerd, `cells_div` telt in ms), `LEARN(aan)`, `PROFILE(aan)`, `OVERLOAD(modus)`, `AUDIO(samplerate u32, blok u16)`, `USB_AUDIO(in u8, uit u8)`, `UPDATE(soort, ...)`, `BOARD(plek u16)`.
MCU -> PC: `PONG` (versie, limieten, bitmap van ondersteunde nodetypes, lengte van het draaiende programma, samplerate, MIDI-vlag, grootte van de geheugenpool en van elk DaisySP-object), `SAVED`, `DUMP(soort, ...)` (kop, of een gevraagd stuk van programma, cellen of meta met een eindbericht), `ERROR(code, detail)`, `STATS` (1 Hz),
`CELLS(eerste, n, waarden)` (de eerste `watch_n` uitgangscellen), `COMMITTED`, `LEARNED(soort, kanaal, nummer)`, `ACTIVITY`, `PROFILE`, `BOARD`.
`LEARN(2)` wacht alleen op een NRPN (CC 6, 38, 96 of 97 terwijl er een NRPN gekozen is); dat komt terug als `LEARNED(3, kanaal, MSB, LSB)` (4 bytes, nummer = MSB * 128 + LSB).
`LEARN(3)` wacht op alles: CC (0), noot (1, pas bij het loslaten), bend (2), NRPN (3), kanaal-aftertouch (4), polyfone aftertouch (5, nummer = noot) en
program change (6, nummer = programma); de CC's van een NRPN tellen dan niet los.
`ACTIVITY` (20 keer per seconde): aantal in- en uitgangen, piek van alle audio-in- en uitgangen, aantal MIDI-berichten in/uit, het laatst ontvangen en het laatst verzonden MIDI-bericht (status, d1, d2), elk met een volgnummer.
De meta-ruimte is 24 kB; de editor haalt hem maar op tot de laatste byte die niet 0 is (staat in de dump-kop). Een instructie mag meer dan een uitgangscel hebben (`midi.in`: `dst` t/m `dst+3`, tabel `DIREK_NOUT`).
Een programma wordt in een tweede buffer opgebouwd en tussen twee audioblokken omgezet: geen stilte tijdens het patchen, en een ongeldig programma laat het draaiende ongemoeid.
Een overdracht die halverwege stopte vervalt bij de volgende `PING`; na een beschadigd bericht wordt de eerstvolgende `PROG_COMMIT` geweigerd (`ERROR(BAD_CRC)`).
De editor stuurt bij een verbinding eerst `PING`, past zich aan de PONG aan en begint met `RESET`. Meldt de MCU een fout of een ander programma in `STATS` dan verwacht, dan stuurt de editor alles opnieuw.

Versie 45: **bordbeschrijvingen.** `BOARD(plek u16)` vraagt de beschrijving van het bord op (JSON, zie [BORDEN.md](BORDEN.md)); het antwoord is `BOARD(plek u16, lengte van alles u16, hooguit
128 bytes)`. De editor doet dat na `PONG`, stuk voor stuk, als bit 5 van de PONG-vlaggen aan staat (`setBoard`); zonder antwoordt de MCU `ERROR(BAD_CMD, BOARD)`. `ACTIVITY` begint met het aantal
in- en uitgangen (`u8`, `u8`), want dat verschilt per bord. `audio.in` en `audio.out` mogen elk nummer t/m 31 noemen: een kanaal dat het bord niet heeft is stil (was `ERROR(BAD_IMM)` vanaf 10).
Een opgeslagen beeld van versie 44 wordt bij het opstarten geweigerd; de webpagina haalt de patch er dan uit en zet hem terug.

Versie 44: **GPIO, kromme en stap.** Vier nieuwe nodes: `digital.in` (111), `digital.out` (112), `analog.in` (113) en `analog.out` (114), alleen in het blokdeel; de DaisySP-nodes schuiven
vier nummers op (vanaf 115). Achteraan `PONG` staat welke pinnen vrij zijn: `digitaal u32` (bit n = pin Dn), `ain u16`, `aout u8`; alles 0 = de firmware kan geen GPIO, en dan ontbreken de nodes ook in
de bitmap. Gebruikt een programma een pin die niet vrij is, of een pin voor twee dingen, dan antwoordt de MCU `ERROR(BAD_IMM)`. `midi.bind` en `midi.bindc` hebben twee ingangen erbij, `kromme`
en `stap`, voor geleerde sliders en knobs. `map`, `adc`, `dac`, `bus.adc`, `bus.dac` en `patcher` heten nu `scale`, `audio.in`, `audio.out`, `bus.audio.in`, `bus.audio.out` en `module`; de nummers blijven, en
oude patches openen gewoon. Het bestandsformaat is nu versie 7 (eigen namen `label`, en `panel`: de plek van bediening in de box van een module); versie 6 opent ook.
Een opgeslagen beeld van versie 43 wordt bij het opstarten geweigerd.

Versie 43: **firmware bijwerken.** `UPDATE(soort u8, ...)` en het antwoord `UPDATE(soort u8, ...)`; zonder `core/Update.h` antwoordt de MCU `ERROR(BAD_CMD, UPDATE)`.
Deze berichten staan los van de protocolversie en veranderen niet meer: een editor moet ook firmware met een ander protocol kunnen bijwerken.

| Soort | Naar de MCU | Antwoord |
|---|---|---|
| 0 info | - | versie u32, ruimte voor firmware u32, leesbare bytes met patches u32, naam van het bord |
| 1 begin | lengte u32, CRC32 u32 | status u8 |
| 2 gegevens | plaats u32, tot 195 bytes | hoeveel er tot nu toe goed is u32 (na een gat: verder vanaf daar) |
| 3 klaar | - | status u8; bij 0 begint het schrijven |
| 4 lezen | plaats u32, aantal u8 (hooguit 128) | plaats u32, bytes uit het deel met patches |
| 5 | | voortgang: sectoren klaar u32, totaal u32 |
| 6 | | status u8: 0 = het staat erop, de MCU begint opnieuw |

Status: 0 goed, 1 te groot, 2 CRC klopt niet, 3 ander bord, 4 niet compleet, 5 flash-fout (3 mag dan opnieuw zonder alles te sturen).
Een opgeslagen beeld van versie 42 wordt bij het opstarten geweigerd; de webpagina haalt de patch er dan uit en zet hem terug.

Versie 42: **minder overbelastingsmodi.** `OVERLOAD` kent alleen nog 0 (rafelig doorrekenen) en 1 (een blok stilte); 2, 3 en 4 (herhalen, halve snelheid,
lagere samplerate) geven `BAD_VALUE`. Ze kostten veel geheugen: drie blokken audio voor alle kanalen. De berichten veranderen verder niet.
Een opgeslagen beeld van versie 41 wordt bij het opstarten geweigerd.

Versie 41: **USB-audio.** `USB_AUDIO(in u8, uit u8)` verdeelt de 8 kanalen van de geluidskaart: `in` van de computer naar `usb.in`, `uit` van `usb.out`
terug; 8/0, 6/2, 4/4, 2/6, 0/8, of 0/0 = uit (de rest geeft `BAD_VALUE`). De keuze staat ook in het opslagbeeld (byte 22 en 23) en achteraan in de dump-kop. Bit 4
van de PONG-vlaggen zegt of de firmware het kan (`setUsbAudio`); zo niet, dan ontbreken `usb.in` en `usb.out` in de bitmap en antwoordt hij `ERROR(BAD_CMD, USB_AUDIO)`.
Een opgeslagen beeld van versie 40 wordt bij het opstarten geweigerd.

Versie 40: **samplerate en blokgrootte kiezen.** `AUDIO(samplerate u32, blok u16)` zegt waarop de audio van deze patch loopt; het staat ook in het
opslagbeeld (na de kop van 16 bytes) en achteraan in de dump-kop. Bit 3 van de PONG-vlaggen zegt of de firmware dat kan (`setAudioModes`), en achter de
DaisySP-groottes staat wat er kan: gekozen, kleinste en grootste blok (u16), het aantal samplerates (u8) en de samplerates (u32). Wat niet kan geeft
`ERROR(BAD_VALUE, blok)`; een firmware zonder antwoordt `ERROR(BAD_CMD, AUDIO)`. `STATS` noemt achteraan de samplerate waarop de MCU nu echt rekent (u32).
Een opgeslagen beeld van versie 39 wordt bij het opstarten geweigerd.

Versie 39: **de graph ophalen in gecontroleerde stukken.** `DUMP(soort u8, eerste u16, aantal u16)` vraagt de kop (soort 0) of een stuk van het programma (1),
de cellen (2) of de meta (3); `eerste` en `aantal` in bytes, ook bij de cellen. De MCU antwoordt met `DUMP(0, lengte, watch_n, blokdeel, overbelasting, meta-lengte)`, of met
`DUMP(soort, offset, bytes)` van hooguit 64 bytes en als laatste `DUMP(4, soort, eerste, aantal, crc32)` over de gestuurde bytes. Een nieuwe vraag vervangt een
lopende. De editor vraagt stukken van 4 kB, een tegelijk, en opnieuw als er iets ontbreekt; lukt het na 8 keer niet, dan verbreekt hij de verbinding en laadt hij niets. Dat doet hij ook als de graph wel binnenkomt maar niet te laden is; na een geslaagde keer stuurt en bewaart hij niets tot je iets wijzigt.
Zie DESIGN.md, "Uitlezen". Een opgeslagen beeld van versie 38 wordt bij het opstarten geweigerd.

Versie 38: **overbelasting: lagere samplerate.** `OVERLOAD` kent een vijfde modus, 4: is de patch te zwaar, dan rekent elk blok een sample minder dan het
vorige tot het past (hooguit tot een kwart), en worden de samples uitgerekt tot het hele blok. Toonhoogte en tempo blijven gelijk, het klinkt alleen doffer.
Zie DESIGN.md, "Overbelasting". De berichten veranderen verder niet. Een opgeslagen beeld van versie 37 wordt bij het opstarten geweigerd.

Versie 37: **twee keer zoveel ruimte.** 4096 cellen waarvan 2048 boxcellen (was 2048/1024), programma 16384 bytes (was 8192) en meta 24576 bytes, met de complete
patch vanaf byte 8192. Een programma dat voorbereid te groot is (heel veel boxes zonder ingangen, zoals `adc`) geeft `TOO_BIG`. De berichten en het bestandsformaat
veranderen niet. Een opgeslagen beeld van versie 36 wordt bij het opstarten geweigerd, en de vakken van `FlashStore` zijn nu 60 kB.

Versie 36: **momentary en momentaries.** `momentary` (82) is `[op][dst][ob][toestand][in]` met een toestandscel; de editor en `midi.bind` (bron 3, actie 3: ruw)
schrijven 1 of 0 in zijn uitgangscel. `momentaries` (105) heeft de vorm van `triggers`; de vierde toestandscel is de cel (+ 1) die de ingang `waarde` ingedrukt houdt.
De nummers na `trigger` schuiven een plek op, die na `triggers` twee. Verder zet een noot uit een geleerde num, knob of slider nu op 0 en telt een even harde aanslag ook.
Het bestandsformaat verandert niet. Een opgeslagen beeld van versie 35 wordt bij het opstarten geweigerd.

Versie 35: **phasor met fase en reset.** `phasor` heeft twee ingangen erbij: `phase` (verschuift de uitgang, 1 = een hele periode) en `reset`
(zolang > 0 staat de fase op 0 en geeft de uitgang `phase`): `[op][dst][toestand][freq][phase][reset]`. Bestaande patches blijven gelijk
klinken; het bestandsformaat verandert niet. Een opgeslagen beeld van versie 34 wordt bij het opstarten geweigerd.

Versie 34: **matrices op nummer.** De matrices hebben een uitgangscel `index` erbij (`dst+3`, de cellen beginnen op `dst+4`) en een ingang `index` na `waarde`
(bit 3 van `draden`; `stand` van `toggles` is nu bit 4). Bit 7 van `draden`: de cellen zijn kolom voor kolom genummerd. Nieuw: `grid.read` (105)
`[op][dst][ob][index][cellen][modus][n][standen]` en `grid.write` (106) `[op][dst][ob][toestand][index][waarde][cellen][min][max][modus][n][standen]`, voor `read` en
`write` op een matrix met een naam. De DaisySP-nodes schuiven twee nummers op (vanaf 107). Een opgeslagen beeld van versie 33 wordt bij het opstarten geweigerd.
Het bestandsformaat blijft versie 6; alleen een draad op de oude ingang `index` van `toggles` komt nu op `index` van de cel uit in plaats van op `stand`.

Versie 33: **MIDI letterlijk, kanalen 1..16, clock in.** `midi.ccout`, `midi.nrpnout` en `midi.noteout` versturen als een van hun ingangen het
bericht verandert (eerder alleen waarde, noot en gate). `midi.noteout` stuurt bij gate > 0 een note-on en anders een note-off, met noot, vel en
kanaal zoals ze binnenkomen. `midi.note` (50, drie uitgangscellen) vervangt `midi.pitch`, `midi.vel` en `midi.gate` en geeft het laatste
notenbericht letterlijk; `midi.keys` (51, drie uitgangscellen, 34 toestandscellen) onthoudt de ingedrukte toetsen. NRPN in volgt de MIDI-standaard
(ook CC 96/97), maar de 14-bits waarde wacht op CC 38. Het kanaal van elke midi-node (ook `midi.bind`) is 1..16; in `LEARNED` en in de ruwe berichten blijft het 0..15. Nieuw:
`midi.clock` (104, vier uitgangscellen: clock gedeeld door `div`, run, start, continue). De nummers van de nodes na 51 veranderen. Een opgeslagen
beeld van versie 32 wordt bij het opstarten geweigerd. Het bestandsformaat is nu versie 6: `tools/convert_patches.py` zet de kanalen in oudere
patches om.

Versie 32: **standen voor toggle en toggles.** `toggle` is nu `[op][dst][ob][toestand][in][index][n]` met twee toestandscellen. `n` is het aantal
standen (0 = gewoon 0 en 1), + 128 als `index` een draad heeft. Met standen is `dst` de waarde, `dst+1` de gekozen stand (vanaf 0; die schrijft de editor)
en `dst+2...` zijn de waarden. `toggles` heeft een ingang `index` erbij (bit 3 van `draden`), een vijfde toestandscel en een byte `n` achteraan; de waarden
staan achter de cellen. `midi.bind` met actie 1 zet zijn doel op de volgende van `hi` standen (een gewone toggle: 2). De nummers van de nodes veranderen
niet. Een opgeslagen beeld van versie 31 wordt bij het opstarten geweigerd.

Versie 31: **matrices en `idle.skip`.** Nieuw: `idle.skip` (98) `[op][0][ob][n u16]`, alleen als eerste instructie van het blokdeel: slaat de n bytes erachter
over zolang er geen MIDI, `MEM_WRITE` of programmawissel was; `midi.bindc` (99), een `midi.bind` op een cel van een matrix; en de matrices `sliders` (100),
`knobs` (101), `nums` (102), `toggles` (103) en `triggers` (104), zie `DESIGN.md`, sectie 5. `knob` heeft een ingang (alleen in de editor). De DaisySP-nodes
schuiven zeven nummers op (vanaf 105). Een opgeslagen beeld van versie 30 wordt bij het opstarten geweigerd.

Versie 30: **gate en selector.** Twee nieuwe nodetypes: `selector` (96) `[op][dst][ob][kies][in1..in8]` laat de ingang door die `kies`
aanwijst, `gate` (97) `[op][dst][ob][kies][in]` zet het signaal op een van zijn acht uitgangen (dst..dst+7) en 0 op de rest. `kies` telt
vanaf 0 en wordt naar beneden afgerond; buiten 0..7 is alles 0. Het aantal in de box (`selector 4`, `gate 4`) kent alleen de editor. De
DaisySP-nodes schuiven twee nummers op (vanaf 98). Een opgeslagen beeld van versie 29 wordt bij het opstarten geweigerd.

Versie 29: **ingang voor toggle en trigger.** `toggle` (`[op][dst][ob][toestand][in]`, een toestandscel) en `trigger` (nu drie
toestandscellen) reageren op een stijgende flank van hun ingang. De toestandscel onthoudt 1 (laag) of 2 (hoog); 0 is net gemaakt. Een
opgeslagen beeld van versie 28 wordt bij het opstarten geweigerd.

Versie 28: **een getalbox.** `num` en `numbox` zijn een nodetype geworden: `num` (ingang, min, max, uitgang). Zonder draad leest hij zijn
eigen cel (de stand), met een draad kopieert hij de ingang. De nummers na `knob`, `toggle` en `trigger` schuiven daardoor een plek op
(`meter` is 83, de DaisySP-nodes beginnen een nummer eerder). Een opgeslagen beeld van versie 27 wordt bij het opstarten geweigerd;
patchbestanden met `numbox` laden gewoon.

Versie 27: **if-box.** Twee nieuwe interne nodetypes: `if.skip` (95, `[op][dst][ob][voorwaarde][n u16]`) en `if.hold` (96,
`[op][dst][ob][voorwaarde]`); de DaisySP-nodes schuiven twee nummers op. Is de cel `voorwaarde` 0, dan springt `if.skip` over de volgende
`n` bytes programma (hele instructies, binnen hetzelfde deel of eiland, zonder `if.skip` erin; `dst` is de voorwaarde zelf en verandert
niet), en vult `if.hold` de tijdelijke buffer `ob` met de waarde van cel `dst`: de laatste waarde van de overgeslagen box. Klopt er iets
niet: `ERROR(BAD_ADDR)`. Laden uit de Daisy brengt een if alleen terug met de complete patch uit de meta; zonder die patch weigert de
editor te laden (plat zou alles altijd aan staan). Een opgeslagen beeld van versie 26 wordt bij het opstarten geweigerd.

Versie 26: **block-rate forceren en ticks.** Twee nieuwe nodetypes, `ticks2samps` (93) en `samps2ticks` (94): een tick is een
block-rate sample (nu een blok); de DaisySP-nodes schuiven twee nummers op. `ticks` heet nu `uptime` (samples sinds het opstarten,
zelfde nummer). In het blokdeel stappen `phasor` en `lfo` met de tickduur (zo kan de editor ze block-rate forceren); `midi.in` is
block-rate: een bericht per tick, de rest wacht in de ring. Een opgeslagen beeld van versie 25 wordt bij het opstarten geweigerd.

Versie 25: **slanker opslagbeeld.** `MEM_WRITE` heeft een vlag (bit 7 van `n`): de editor zet zo uitgangen en toestand van nieuwe
boxes alleen op een beginwaarde. De MCU onthoudt welke cellen de editor beheert (constanten, standen van knoppen/sliders/numboxen,
triggers) en bewaart bij SAVE alleen die, plus de meta tot de laatste gebruikte byte: een paar kB in plaats van 29 kB. Toestand
(fases, tellers) begint na een herstart op 0, en een SAVE terwijl de patch loopt maar niets veranderd is schrijft niets. Opslaan kan in
stappen (`setSaver(..., SaveStepFn)`), zodat de editor tussendoor zijn meters krijgt. Een opgeslagen beeld van versie 24 wordt bij het
opstarten geweigerd.

Versie 24: **counter telt eerst op.** `counter` heeft een vierde ingang `reset` (`[op][dst][st][inc][min][max][reset]`) en geeft
meteen de nieuwe stand: een trigger op `inc` laat in dezelfde sample de volgende stap zien (eerder pas een sample later). Hij begint op
`min` (de toestand is de afstand tot `min`), dus de eerste stap geeft `min + inc`; zolang `reset` > 0 staat hij op `min`. Oude patches
gebruiken de nieuwe counter (alles komt een sample eerder). Een opgeslagen beeld van versie 23 wordt bij het opstarten geweigerd.

Versie 23: **sysex uit.** Een nieuw nodetype `midi.sysexoutbuf` (nummer 92, `[op][dst][st][gate][buffer-id][modus]`, modus 0
flank, 1 steeds); de DaisySP-nodes schuiven een nummer op. Sysex gaat niet via `midiOut()` maar via `sysexOut()`. `ACTIVITY` meldt
een verzonden sysex als `F0` met de eerste twee bytes. Een opgeslagen beeld van versie 22 wordt bij het opstarten geweigerd.

Versie 22: **laatst verzonden MIDI-bericht.** `ACTIVITY` is 4 bytes langer (30): na het laatst ontvangen bericht en zijn volgnummer
volgen het laatst verzonden bericht (status, d1, d2, zoals het in de wachtrij van `midiOut()` ging) en zijn eigen volgnummer. De editor
toont het onder het ontvangen bericht. Een opgeslagen beeld van versie 21 wordt bij het opstarten geweigerd (de Daisy begint leeg).

Versie 21: **blokvertraging op een draad.** Twee nieuwe interne nodetypes: `zb.rd` (nummer 90, `[op][dst][ob][adres u24]`) en `zb.wr`
(nummer 91, `[op][dst][ob][in][adres u24]`); de DaisySP-nodes beginnen nu bij 92. Ze delen een ring van 2 + 48 woorden in de pool
(schrijfplek, vooruit gelezen, 48 samples; de MCU wist hem als hij nieuw is). `zb.rd` staat vooraan en leest wat D samples eerder
geschreven is (D = de grootte van de `process()`-aanroep, hooguit 48), `zb.wr` komt na de bron en schrijft hem; `dst` van beide is de
cel van `zb.rd` (een uitgangscel, telt als een box). `zb.wr` zonder `zb.rd` op hetzelfde adres: `ERROR(BAD_ADDR)`. Bij laden uit de
MCU wordt het paar weer een draad met die markering.

Versie 20: **delay in een lus.** Twee nieuwe interne nodetypes: `delay.wr` (nummer 89, `[op][dst][ob][in][feedback][y][adres u24]`:
schrijft `in + feedback * y` in de delaylijn op dat adres; `dst` is de cel van de delay) en `delay.rd` (het laatste DaisySP-type,
`[op][dst][ob][time][adres u24]`: alleen lezen; hetzelfde object als `delay`). De DaisySP-nodes beginnen nu bij 90. Een delay waarvan
in/feedback uit een box komt die later rekent (een lus door de delay, ook via een z) wordt `delay.rd` op zijn plek en `delay.wr` na zijn
bronnen; een draad naar in/feedback van een delay is nooit meer vertraagd (de echo is precies `time`, was `time + 1`). `delay.wr` zonder
`delay.rd` op hetzelfde adres, of een `delay.rd` met een tijdelijke buffer als time: `ERROR(BAD_ADDR)`. Staan ze niet samen in een
eiland, dan leest `delay.rd` een heel stuk vooruit; `process()` maakt de stukken dan niet langer dan de kortste vertraging (de time-cel
komt uit het blokdeel of is een constante; wordt time per sample berekend, dan zet de editor ze samen in een eiland). De delay heeft nu
een eigen lijn met dezelfde rekenregels als DaisySP `DelayLine` (384032 bytes); een delay die in of uit een lus gaat houdt zijn inhoud.

Versie 19: **blokken en eilanden.** Drie nieuwe interne nodetypes (nummers 86 t/m 88; de DaisySP-nodes beginnen nu bij 89):
`tmp.get` (in een eiland: sample s van een tijdelijke buffer in een cel, `[op][dst][ob][buffer]`), `tmp.put` (in een eiland: een cel per
sample naar buffer `ob`, `dst` = dezelfde cel) en `z.blk` (een z buiten een lus, met een toestandscel, zodat hij per blok na zijn bron
kan draaien). In een eiland heeft alleen `tmp.put` een uitgangsbuffer en leest alleen `tmp.get` een buffer; anders `ERROR(BAD_ADDR)`.
De editor deelt het sampledeel nu echt in: lussen (ook via een z), draden met een sample vertraging, gebruikers van een buffer die per
sample beschreven wordt en alle MIDI-uit-boxen worden eilanden; de rest rekent per blok. Meer dan 32 tijdelijke buffers tegelijk, of
een firmware zonder deze nodetypes: alles per sample, zoals in versie 18. De uitkomst is sample voor sample gelijk (`test_block_diff`),
behalve `noise`, die van de plek in het programma afhangt.

Versie 18: **blokuitvoering.** Elke instructie heeft na `dst` een byte `ob`: `[op][dst u16][ob][toestand u16?][ingangen u16...][imm?][ruwe bytes]`.
Bit 7 = eiland (deze instructies draaien samen sample voor sample); bits 0..6 = tijdelijke uitgangsbuffer (0..31), 0x7F = geen. Een
ingangsadres vanaf 0xFF00 is tijdelijke buffer `adres - 0xFF00`. Een instructie zonder eilandbit rekent een heel stuk (tot 48 samples)
in een keer; een eiland leest alleen cellen, en het blokdeel (`PROG_COMMIT`) heeft altijd `ob = 0x7F` en geen buffers. Een instructie met
meer uitgangen schrijft uitgang k naar buffer `ob + k`. Fout: `ERROR(BAD_ADDR, ...)`. De editor zet voorlopig alles in een eiland.

Versie 17: **overbelasting kiezen.** `OVERLOAD(modus)` (1 byte, 0..3) zegt wat de audio doet als een blok langer rekent dan het duurt:
0 rafelig doorrekenen, 1 een blok overslaan met stilte, 2 overslaan en het vorige blok herhalen, 3 halve snelheid. De kern bewaart alleen
de keuze (`overloadMode()`, ook in het opslagbeeld en als achtste byte van de dump-kop); de audio-callback van de firmware doet het werk.
Bit 2 van de PONG-vlaggen zegt of de firmware dat kan (`setOverloadModes(true)`); zonder antwoordt `OVERLOAD` met `ERROR(BAD_CMD, OVERLOAD)`.
De editor toont dan een keuzelijst in het menu **Device**, stuurt de keuze meteen en slaat hem op; uit een dump neemt hij de modus van de MCU over.

Versie 16: **cpu per box.** `PROFILE(1)` zet de profiler aan, `PROFILE(0)` uit. De firmware neemt dan met een timer zo'n 20000 steekproeven per seconde
van de instructie die draait, en de MCU stuurt elke seconde `PROFILE(eerste u16, n u8, aantal instructies u16, steekproeven u32, in process() buiten de
instructies u32, n x treffers u32)`, in stukken van 40 instructies in programmavolgorde. Treffers / steekproeven = het deel van de rekentijd. Een meting
waarin het programma wisselde wordt niet gestuurd. Bit 1 van de PONG-vlaggen zegt of de firmware een profiler heeft (`setProfiler`); zonder antwoordt
`PROFILE` met `ERROR(BAD_CMD, PROFILE)`. Uit kost de profiler niets (een aparte uitvoerlus, en de timer staat stil).

Versie 15: **blokdeel.** `PROG_COMMIT` heeft een derde `u16`: hoeveel bytes aan het begin van het programma maar een keer per audioblok draaien
(bedieningsboxen, MIDI-waarden en pure bewerkingen daarop; de rest per sample). De dump-kop en het opslagbeeld bewaren die lengte ook.
Een oud opgeslagen beeld wordt bij het opstarten geweigerd.

Versie 14: **MIDI-learn op bedieningsboxen.** Nieuw intern nodetype `midi.bind` (nummer 85, niet te typen; de DaisySP-nodes beginnen nu bij 86): de editor
zet per gekoppelde box een `midi.bind` vooraan in het programma, met kanaal, nummer, modus (bron + 8 x actie), grenzen en de doelcel (de stand van de box,
of de klikteller van een trigger). Zijn eigen cel onthoudt de laatst geziene MIDI-waarde + 1; alleen een verandering zet de box. `LEARN(3)` en
`LEARNED`-soorten 4 t/m 6 (aftertouch, program change) zijn nieuw.

Versie 13: **bedieningsboxen.** Nieuwe nodetypes `knob`, `toggle`, `trigger`, `numbox` en `meter` (nummers 80 t/m 84); de DaisySP-nodes schuiven
daardoor vijf nummers op en beginnen nu bij 85 (ze moeten het laatste blok zijn: de MCU herkent ze aan `DIREK_DSP_FIRST`). Een `trigger` heeft twee
toestandscellen: de editor schrijft bij elke klik een nieuwe stand van een teller in de eerste, de MCU geeft een sample lang 1 als die verandert.

Versie 12: **celadressen zijn 2 bytes.** Een instructie is `[op][dst u16][toestand u16?][ingangen u16...][imm?][ruwe bytes]`; ook `MEM_WRITE`, `CELLS`, de `watch_n`
van `PROG_COMMIT` en `DUMP` gebruiken `u16`-adressen, `ERROR` heeft een `u16`-detail (de offset in het programma) en `PONG` meldt cellen en boxcellen als `u16`.
Daarmee zijn er 2048 cellen, waarvan 1024 boxcellen (was 250/120), en een programma van 4096 bytes.

Versie 11: **een geheugenpool voor alles, ingedeeld door de editor.** De MCU heeft een pool van woorden (4 bytes) in twee stukken: snel (intern RAM; de eerste woorden zijn
de cellen: in- en uitgangen, parameters, constanten, toestand) en groot (SDRAM). PONG meldt de grootte van beide en hoeveel bytes elk DaisySP-object op deze firmware
inneemt; de editor plaatst daarmee de DaisySP-objecten (`[op][dst][ingangen...][adres u24][buffer-id?]`, nodetypes 80 en hoger) en de buffers (`buffer`: `[id][adres u24][grootte u24]`).
De MCU deelt zelf niets uit: hij controleert alleen of alles binnen de pool ligt, 8-byte uitgelijnd is en niets overlapt, en of een nieuw object of een nieuwe buffer
niets overlapt wat het draaiende programma nog gebruikt (hij start/wist die voor de wissel); anders `ERROR(BAD_ADDR, offset)` en blijft het oude programma.
Past iets niet, dan meldt de editor dat zelf bij de box. Een firmware zonder `DIREK_DAISYSP` meldt de nodes niet in de PONG-bitmap en weigert ze (`BAD_OP`).
Versies 9 t/m 11 zijn onderling niet compatibel.
Versie 8 verschilde van 7 alleen in de nummering van de nodetypes (de Arduino Nano-nodes zijn eruit). Editor en firmware moeten dezelfde versie hebben;
een graph die een oudere firmware in het flash bewaarde wordt niet geladen (patchbestanden wel: die gebruiken namen).

## Tests
Zie ook [SPEC.md](SPEC.md) (wat Direk moet kunnen) en [DESIGN.md](DESIGN.md) (ontwerp en technische regels waar elke wijziging zich aan houdt) en [METINGEN.md](METINGEN.md) (wat er gemeten en geprobeerd is).

- `python3 test/test_daisysp.py`: de DaisySP-nodes met echte DaisySP-code (DaisySP in `$DAISYSP_DIR` of in `third_party/`), plus een geheugencheck voor de Seed met `arm-none-eabi-g++` als die er is
- `python3 test/test_usb_audio.py`: USB-audio zonder hardware: de descriptors, en een minuut geluid met verschillende klokken en blokken zonder gat of sprong
- `python3 test/test_daisy.py`: de bibliotheek (`test/harness7.cpp`, per sample, `test/sim7.py` met float-referenties): elke node tegen de referentie, audio in/uit, bus.audio.in/out, GPIO, kromme en stap, MIDI in/uit, learn,
  hot-patch, ongeldige programma's, programma > 255 bytes, u16-celadressen, opslaan/herstarten, dump -> adopt, CELLS bij een volle buffer. Vereist een `g++` voor de PC (niet de ARM-g++).
- `python3 test/test_subfiles.py` (zonder C++): projectmappen, modules als bestand, `[naam]` uit een bestand, synchroon of niet, opnieuw laden en overschrijven.
- `python3 test/test_patchstore.py` (zonder C++): `midi.in` met vier uitgangen (cellen, draden, adopt) en de complete patch in de meta: inpakken, terughalen met modules/namen/formaten/learn/buffernamen, zelfde programma en toestandscellen, weigeren bij een oudere patch.
- `python3 test/test_web.py`: de webpagina. De TypeScript-compiler tegen de Python-referentie (elke aanroep moet dezelfde bytes geven), bewerken zonder scherm (`web/test/edit.ts`: elke
  handeling, en willekeurige reeksen waarbij de patch na boxen in of uit een module hetzelfde moet blijven rekenen), en de pagina in een echte browser met een nagemaakte Daisy
- `python3 test/test_listen.py` (zonder C++, met `numpy`): vindt `tools/listen.py` klikken, gaten, aliasing en verschillen die er zeker in zitten, en zwijgt het bij goed geluid

Het geluid van een patch nakijken, met `pip install numpy sounddevice pyserial`:
```sh
python3 tools/listen.py pc "examples/10 Filters.direk"                       # de kern op de pc: .wav, .png en .json in build/geluid
python3 tools/listen.py daisy "examples/10 Filters.direk" --poort COM7       # de Daisy via USB-audio, vergeleken met de pc
python3 tools/listen.py kabel --poort COM7                                   # de echte uitgangen: kabels van audio.out 0 en 1 naar audio.in 0 en 1
```

## Een nodetype toevoegen
1. Regel in `shared/nodes.json` (naam, aliassen, ingangen met standaardwaarde en `arg`, `state`, `imm`, `"targets": ["daisy"]`)
2. `python3 tools/gen_header.py` en `python3 tools/gen_docs.py`
3. `case` in `runSample()` in `core/Engine.cpp` en `ref_op7()` in `test/sim7.py`
4. Een nieuw nodetype dat geen DaisySP-node is, komt vóór de DaisySP-nodes (die moeten het laatste blok zijn); de nummers erna schuiven op. Patchbestanden
   gebruiken namen, dus die blijven werken, maar het is een protocolwijziging (versie ophogen).
De editor en de tests pakken het nieuwe type automatisch op.

## Let op
- Patchbestanden en boxnamen uit de eerste versie (`slew`, de oude `lfo`, `smooth`) zijn niet compatibel; `slide` vervangt `slew`.
