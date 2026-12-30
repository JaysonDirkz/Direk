# Direk: ontwerp en technische regels

Wat Direk moet kunnen (de wensen) staat in `SPEC.md`. Dit document beschrijft hoe het gebouwd is en waar elke wijziging zich aan moet houden. Verandert er iets aan een van deze punten, pas dan dit document in
dezelfde commit aan en zeg in de commit waarom. Getallen die uit `shared/nodes.json` komen staan daar; dit document noemt ze ter
oriëntatie en verwijst naar de bron.

## 1. Doelplatform

| | |
|---|---|
| MCU | Electrosmith Daisy Seed: STM32H750, Cortex-M7 op 480 MHz, enkele kern, FPU enkelvoudige precisie |
| Geheugen | intern RAM (budget voor de kern: 128 kB, zie 3), 64 MB SDRAM, QSPI-flash voor opslag |
| Audio | standaard 48 kHz, blokgrootte 48 (1 ms per blok); per patch te kiezen uit wat de firmware kan (`AUDIO`); 10 ingangen en 10 uitgangen in de kern (`DIREK_NADC`/`DIREK_NDAC`) |
| Verbinding | USB-CDC of UART naar de PC (115200 baud voor UART) |
| Bibliotheken | de originele libDaisy (v9) van Electro-Smith, en DaisySP (optioneel, `-DDIREK_DAISYSP`): de targets gebruiken onze [snelle fork](https://github.com/JaysonDirkz/DaisySP/tree/fast) (zie 4). De gewone DaisySP werkt ook, vanaf master, niet de tag v1.0.0 (`LadderFilter`, `PitchShifter::Process(const float&)`) |
| Programma | zonder DaisySP in de interne flash (128 kB, `APP_TYPE = BOOT_NONE`). Met DaisySP is de code ca. 160 kB: via de Daisy-bootloader uit het SRAM (`APP_TYPE = BOOT_SRAM`) met `targets/daisy/platform/STM32H750IB_sram_bss.lds` (libDaisy's `STM32H750IB_sram.lds` met `.bss` in het SRAM, want de statische data is groter dan het DTCM) |
| Editor | een webpagina in TypeScript (`web/`), voor browsers op basis van Chromium (Web Serial). `editor/` is de compiler in Python: geen programma, maar de referentie voor de tests (zie 6) |

Er zijn twee complete firmwares, een per bord in `targets/daisy/boards/`: `seed` (de gewone libDaisy) en `dxc-mother` (de fork). Allebei op de Daisy getest (2026-12-29, zie `core/README.md`).
192 kHz bieden we niet aan: libDaisy geeft de codec dan een klok van 49,152 MHz en de AK4556 van de Seed mag hooguit 27,648 MHz. Met een Seed3 (andere codec) kan het later wel.

## 2. Taakverdeling editor en MCU

- **Editor** (PC): compileert de graph naar bytecode, deelt **al het geheugen** in (cellen, DaisySP-objecten, buffers), weigert wat
  niet past (bij de box), en houdt bij wat de MCU heeft, zodat hij alleen verschillen stuurt.
  De editor valt nooit om en blijft nooit half staan: een onverwachte fout komt in de meldingen, een halve bewerking wordt teruggedraaid (een bewerking
  is een transactie, `web/src/edit/change.ts`) en daarna werkt de editor gewoon door. Valt de poort weg, dan verbindt hij opnieuw met dezelfde poort zodra die er weer is. Is het
  daarna hetzelfde apparaat (zelfde PONG-limieten), dan gaat de patch uit de editor zonder vraag mee; bij een ander apparaat komt de gewone vraag (laden of uploaden).
- **MCU** (`core/`): voert de bytecode uit, **deelt zelf niets uit** (geen allocator, geen heap) en **controleert** alles wat binnenkomt:
  een ongeldig programma geeft een `ERROR` en het draaiende programma blijft ongemoeid.
- De MCU meldt in `PONG` wat de editor moet weten: versie, limieten, ondersteunde nodetypes, poolgroottes en de grootte van elk
  DaisySP-object op deze firmware. De editor gebruikt die waarden, niet de standaardwaarden uit `nodes.json` (die gelden alleen zonder verbinding).

## 3. Geheugen

- **Een pool** van woorden van 4 bytes, in twee stukken achter elkaar in een adresruimte:
  - **snel** (intern RAM, `DIREK_POOL_FAST_BYTES`, standaard `limits.pool_fast_bytes` = 48 kB): eerst de cellen (`limits.cells`), daarna kleine objecten (tot 4 kB);
  - **groot** (SDRAM met `-DDIREK_POOL_SDRAM`, `DIREK_POOL_BIG_BYTES`): grote objecten en buffers. Standaard de hele SDRAM min 4 MB voor de gebruiker
    (`DIREK_SDRAM_RESERVE`) min het opslagbeeld en de meta.
- **Grote tabellen buiten het `Engine`-object** (statisch in `Engine.cpp`, dus een `Engine` per firmware): het voorbereide programma (`dec_`)
  staat met `-DDIREK_DTCM` in het DTCM (`.dtcmram_bss`, niet gewist bij het opstarten; de stack staat daar ook),
  de meta met `-DDIREK_POOL_SDRAM` in de SDRAM (alleen de hoofdlus gebruikt hem; `init()` wist hem, niet de constructor). Waarom: het SRAM
  zat bijna vol. Gelinkt (`targets/daisy/boards/seed` met DaisySP): SRAM 436648 -> 382248 bytes, DTCM 1572 -> 39804 (met een programma van 4096 bytes). Gemeten op de Daisy (2026-12-25, bs48): echte patches en `phasor` even snel (binnen 1 %), lange ketens van `+` 4 a 5 % trager
  (`add500` 130456 -> 136418 cycli per blok; oorzaak niet uitgezocht). `add1000` kost 53 % cpu: het programma raakt eerder vol dan de cpu.
  Protocol 37 (programma 16 kB): `dec_` heeft `kDecWords` = 11/16 woord per byte bytecode in plaats van 1 (patches gebruiken er 0,59 a 0,64), en de
  profilertellers zijn `u16` in het gewone SRAM. `validate()` telt de woorden na (`TOO_BIG`), de compiler ook (`prep_cap`). Gelinkt (`targets/daisy/boards/seed`):
  SRAM 419132, DTCM 91672 bytes, dus 39 kB voor de stack; zonder `-DDIREK_DTCM` past het niet meer in het SRAM. Gemeten: even snel als met 8 kB
  (`add1000` 253902 -> 253006, sequencer 66526 -> 66488 cycli per blok, zelfde uitvoer); `add2000` kost 101 % cpu, dus nu is de cpu de grens.
- **Adressen:** cellen `u16`; pool-adressen (objecten, buffers) `u24` in woorden. Objecten staan op een even woordadres (8 bytes uitgelijnd).
- **Budgetten** (afgedwongen door `test/test_daisysp.py`, met `arm-none-eabi-g++`):
  - snel deel van de pool + `sizeof(direk::Engine)` < 128 kB SRAM (gebouwd met `-DDIREK_DTCM`);
  - het voorbereide programma en de profilertellers ≤ 97 kB DTCM (dat laat 31 kB voor de stack);
  - alles in de SDRAM (`.sdram_bss`) ≤ 60 MB.
- **Vrijgeven:** geheugen dat bij een compilatie vrijkomt wordt pas bij de **volgende** compilatie weer uitgedeeld: het oude programma
  draait door tot de wissel, en de MCU start nieuwe objecten en wist nieuwe buffers vóór de wissel. De MCU weigert (`BAD_ADDR`) een
  nieuw object of een nieuwe buffer die iets van het draaiende programma overlapt.
- **Geen** `malloc`/`new` (behalve placement-new in de pool), geen statische constructors in `core/`, en de SDRAM **niet aanraken in een
  constructor** (de SDRAM is pas na `hw.Init()` bruikbaar).

## 4. Realtime-regels (`process()` draait in de audio-interrupt)

- Geen allocatie, geen blokkerende aanroepen, geen I/O, geen lussen over de hele pool of het hele programma behalve het uitvoeren zelf.
- Alles wat een nieuw programma voorbereidt (valideren, buffertabel, `decode()` van adressen naar pointers, objecten starten, buffers wissen)
  gebeurt in de **hoofdlus, vóór de wissel**. De wissel is een enkele schrijfactie (`active_`).
- **Programmawissel:** er zijn twee programmabuffers (bytecode en voorbereid programma). Patchen mag geen stilte of klik geven; de toestand
  van wat blijft (fase, filters, delay-inhoud, buffers) blijft behouden.
- Aanname: `process()` en de hoofdlus draaien op dezelfde kern (Daisy). Verandert dat, dan moet het vrijgeven van geheugen anders.
- **Aantal aansluitingen in de box** (`count` in `nodes.json`: `selector n`, `gate n`): alleen de editor kent n. De instructie heeft altijd
  alle ingangen/uitgangen; een ingang die er niet is leest de gedeelde constante 0, een uitgang die er niet is leest niemand. Zo hoeft de
  kern n niet elke sample na te kijken. `gate` bezet wel altijd acht cellen (en acht tijdelijke buffers als hij per sample gelezen wordt).
  `adopt` haalt n uit de laatste aangesloten draad (de bewaarde patch in de meta heeft het echte getal).
- Een feedbacklus moet een `z` bevatten (precies een sample vertraging); de uitvoering is per sample.
- **Block-rate (blokdeel):** een tweede samplerate naast de audio: een tick van ~1 ms (nu: elk blok van 48), voor de samples
  (`control_rate()` in de compiler, `clen_`/`dctl_` in de kern). Een box in het blokdeel rekent een keer per tick, met de regels van
  die rate: een puls duurt een tick, `counter`/`acc` tellen een keer per tick op, `delta`/`change` vergelijken met de vorige tick,
  `z` is een tick vertraging, voor elke lezer: hij rekent na zijn bron en voor zijn lezers (`z.blk`, met toestand), en in een lus voor
  zijn bron, als kopie van diens cel (`order_z`; test: `test_z_ctrl`). Een wijziging van een bedieningswaarde komt zo pas bij de volgende tick aan.
  - **Bronnen:** bedieningsboxen (`toggle`, `trigger` en `momentary` volgen hun ingang, zonder draad zijn ze een bron: de puls duurt een tick), `const`, `samplerate`, `blocksize`.
  - **MIDI is altijd block-rate** (niet naar sample-rate te forceren): de MIDI-ingangen (`midi.cc`, ..., ook `midi.clock`, en `midi.in`: een bericht per
    tick, meer berichten in een tick wachten in de ring van 64) en de MIDI-uit-boxen. Een MIDI-uit-box met een audio-ingang leest de
    laatste sample van de vorige tick (het blokdeel rekent voor het sampledeel): een tick (1 ms) later dan per sample.
  - **De rate volgt de ingangen** (zoals Max/Pd/Reaktor): een box waarvan alle ingangen block-rate zijn (via een gewone, niet
    vertraagde draad: een lus blijft per sample) is zelf block-rate. Dat geldt voor pure bewerkingen (`CTRL_PURE`), voor boxen met
    toestand die op hun ingangen reageren (`CTRL_EVENT`: `counter`, `acc`, `sah`, `latch`, `delta`, `change`, `posdelta`, `negdelta`,
    `z`), voor de MIDI-uit-boxen, en voor `read`/`write` op een buffer die alleen vanuit het
    blokdeel beschreven wordt. Eén audio-rate ingang en de box is sample-rate: er wordt nooit stilletjes gedownsampled. Een box
    zonder aangesloten ingangen (alleen constanten) is ook block-rate: een `counter` die per sample moet tellen (bijv. als schrijfindex)
    krijgt een audio-rate ingang of wordt geforceerd.
  - **Automatisch sample-rate** (tenzij geforceerd, zie hieronder): wat op samples loopt of audio maakt: `audio.in`, `audio.out`, `phasor`, `lfo`,
    `noise`, `uptime`, `slide` (de smoother van block naar audio), `meter`, delays, en alle DaisySP-nodes (gestart op de audio-samplerate).
  - **Achter een `audio.out`:** de uitgang van een `audio.out` is dezelfde draad als zijn ingang (keuze van de gebruiker, 2026-12-25). De compiler legt
    zulke draden vooraf om naar de bron (`through_dacs`), dus een `audio.out` kost geen tick, verandert de rate niet en breekt geen lus. Eerst was
    alles erachter sample-rate en zag een block-rate box het een tick later (een sysex met het nieuwe nummer en de oude waarde). Een `audio.out`
    zonder draad erin geeft 0; `bus.audio.out` geeft zijn kanalen nog zelf door.
  - **Block → audio:** de waarde blijft de hele tick staan (trapjes); smoothing is een box (`slide`).
  - **Forceren** (protocol 26): per box `"rate": "block"` of `"sample"` in de patch (editor: rechtsklik of R, een `b`/`s` rechtsboven in de
    box). Geforceerd sample-rate: nooit in het blokdeel, en wat erop volgt dus ook niet. Geforceerd block-rate: altijd in het blokdeel, ook met een audio-ingang (die levert de laatste
    sample van de vorige tick). Niet block-rate te forceren: DaisySP, `audio.in`, `audio.out`, `meter` en de interne blok-typen (`can_force` in
    `nodespec.py`). Een module-, expressie-, loop- of macrobox geeft zijn rate door aan alles erin zonder eigen rate.
  - **Een GPIO-pin heet in de box naar het pootje op het bordje** (`analog.out P29`, `digital.in P8 up`): dat kun je aftellen, de nummers van de chip (DAC 1) en de namen (D22, A7)
    moet je opzoeken. Alleen de tekst kent het pootje (`web/src/core/pins.ts`, en een kaal getal is dat ook); het bestand en de Daisy houden het nummer van de chip.
  - **GPIO is altijd block-rate** (`digital.in/out`, `analog.in/out`), ook niet naar sample-rate te forceren: een pin per sample lezen of zetten kost te veel en heeft geen
    vaste maat (de ADC loopt zelf door). `validate()` weigert ze buiten het blokdeel. Een audio-ingang op `digital.out` levert de laatste sample van de vorige tick.
  - **Tijd per rate:** een box rekent in de samples van zijn eigen rate. Hz is overal gelijk: een geforceerde `phasor`/`lfo` stapt met de
    tickduur (`oscInv_` in de kern, `n / samplerate` tijdens het blokdeel), dus 100 Hz blijft 100 Hz. Tijden in samples (`slide`,
    `counter`-stappen) tellen in het blokdeel in ticks; `ms2s` e.d. geven altijd audio-samples, `ticks2samps`/`samps2ticks` rekenen om
    (een tick = een blok, bij korte blokken een paar: zie hieronder). `samplerate` blijft de audio-samplerate.
  - **Tick bij korte blokken:** duurt een blok korter dan 1 ms, dan is een tick k blokken, met k = de blokken per ms afgerond
    (`Host::setAudio`, `Engine::setBlocksPerTick`). Zo kost een blok van 8 niet zes keer zoveel bediening als een van 48. Het blokdeel
    valt dan wel in een blok van de k: de piek per blok blijft, en die telt voor het budget. Vanaf 1 ms: een tick per blok.
  - **Editor:** sample-rate boxen hebben een dikke rand, block-rate boxen een gewone. Een draad is dik en licht (sample-rate) of dun en grijs (block-rate); de uitgang waar hij
    uit komt bepaalt dat (`blockWires` in `graph.ts`), ook door de rand van een module heen.
  - Waarom: gemeten (bench `--krate`/`--seq`, zie hieronder): modulatie met smoothing wint weinig, sequencer-logica zonder smoother veel.
    Een automatische "exacte" versie (alleen wat per tick hetzelfde geeft als per sample) bleek niet te kunnen: `counter`/`acc` tellen
    per sample op en `delta`/`change` geven pulsen van een sample, dus dan kwam bijna niets in het blokdeel.
- **Bediening en MIDI alleen na een gebeurtenis (`idle.skip`):** vooraan in het blokdeel staan de MIDI-learn-koppelingen en alle boxen die alleen
  veranderen door MIDI of door de editor: bediening, `midi.cc`, `midi.note` e.d., en rekenwerk dat alleen daarvan en van constanten afhangt (`IDLE_OK`,
  `idle_part()`). `idle.skip` slaat dat stuk over zolang er geen MIDI, `MEM_WRITE`, programmawissel of andere blokgrootte was. Na zo'n gebeurtenis
  draait het twee ticks: de tweede zet de puls van een trigger weer op 0. Boxen die uit zichzelf doorlopen (`counter`, `z`, `delta`, `slide`), die aan
  een vertraagde draad zitten of in een if staan horen er niet bij. Het gemiddelde daalt, de piek in de tick na een gebeurtenis niet: reken voor het
  budget dus met alles aan.
- **Profiler (cpu per box), steekproeven:** `runSample<true>` zet voor elke instructie haar nummer in `cur_` (in `process()` maar tussen
  de instructies: `kCurRest`, erbuiten `kCurIdle`); `runSample<false>` is de gewone lus, dus uit kost hij niets. Een timer van de firmware
  (`setProfiler`, hogere prioriteit dan de audio, een frequentie die geen veelvoud van de bloksnelheid is) roept `profileSample()` aan,
  dat bij `cur_` telt. Treffers / steekproeven = deel van de rekentijd. Exact meten met een klok per instructie kostte ~7,6% cpu, dit ~2%.
  Na een seconde zet de hoofdlus `kProfFreeze`; de volgende steekproef telt niet en bevestigt met `kProfFrozen`, daarna leest de hoofdlus
  de tellers zonder dat de interrupt ertussen schrijft, stuurt ze en zet de meting weer aan. Een programmawissel in de meting (`profDirty_`)
  gooit die meting weg. De editor koppelt instructie i aan de box via de gesorteerde `offsets` van zijn compilatie en telt voor een module
  alles erin op. De tests bouwen met `DIREK_PROFILE_EACH_INSTR`: een steekproef per uitgevoerde instructie, zodat de tellingen vastliggen.
- **Samplerate en blokgrootte (`AUDIO`):** horen bij de patch: in het bestand (alleen als ze anders zijn dan 48000 en 48) en in het
  opslagbeeld. De firmware meldt wat ze kan (`setAudioModes`, in PONG), de kern bewaart de keuze, en de firmware zet hem in de hoofdlus om
  (`Host::loop` -> `AudioFn`): audio stil, codec om, `Engine::init` met de nieuwe samplerate, audio aan. `init` begint alle DaisySP-boxen
  opnieuw en maakt de buffers leeg: hun coefficienten en tijden hangen van de samplerate af. De editor rekent `samplerate` en `blocksize` in uitdrukkingen
  zelf uit (`SYSTEM_CONSTS`), dus na een keuze compileert hij opnieuw. Kan een apparaat de keuze van een patch niet, dan neemt de editor de
  dichtstbijzijnde en meldt het. Buffers van de kern blijven `DIREK_BLOCK_MAX` (48): langere blokken gaan in stukken.
- **USB-audio (`USB_AUDIO`, `usb.in`/`usb.out`):** de verdeling van de kanalen hoort bij de patch, net als de samplerate, en gewoon staat het uit: aan
  kost het intern geheugen, en de computer ziet een geluidskaart. Voor de kern zijn het gewoon ingang en uitgang 10 t/m 17 van `process()`
  (`kAllIn`/`kAllOut`); een firmware die `setUsbAudio` niet aanroept geeft er 10 en krijgt nooit een programma met deze boxen.
  - **Samen 8 kanalen van 16 bits:** USB van de Seed is full speed. 6 heen en 6 terug op 48 kHz is met de verpakking ongeveer 1% meer dan er in een ms
    past (berekend); 4x4 laat ruimte voor de editor. Op 96 kHz past 8 kanalen niet, dus daar staat het uit.
    Achter twee hubs achter elkaar viel op 48 kHz de opname stil zodra er ook afgespeeld werd (32 kHz ging wel); rechtstreeks in de computer liep het
    een kwartier zonder gaten, samen met de sequencer (gemeten 2026-12-27).
  - **Open: 8x0 op Windows.** Kanaal 7 en 8 kwamen de ene keer goed aan, en op een andere USB-poort als 0,707 keer kanaal 1 en 2: Windows behandelt 8 kanalen
    als 7.1-surround. Andere luidsprekerplaatsen (`0xFF`) hielpen niet, en zonder plaatsen opent Windows de uitgang niet.
  - **De klok van de Daisy volgt de computer** (PLL3, bijgesteld op het ms-signaal van USB): dan gaan er precies evenveel samples in als uit en
    hoeft er niets omgerekend te worden. Alleen als USB-audio aan staat; anders blijft PLL3 zoals libDaisy hem zet. De breuk van PLL3 gaat pas bij het
    eerste audioblok aan: de HAL van ST rekent de deler van de SAI verkeerd uit als hij al aan staat (48 kHz werd 32 kHz).
  - **Andere verdeling = opnieuw aanmelden,** met een eigen serienummer per verdeling: Windows onthoudt per serienummer welk apparaat het was. De editor zoekt
    het apparaat daarna op het deel van het nummer dat van de chip is. Pakketten die nog klaarstaan gaan eerst weg
    (`cancelIn`), ook als de kabel eruit gaat terwijl de synth de Daisy aan houdt: anders bezetten ze de buffer van endpoint 0 en ziet Windows een
    onbekend apparaat.
  - **Een ms zonder pakket van de computer:** de HAL in libDaisy v9 zet het endpoint dan uit en meldt `IsoOUTIncomplete`; `DaisyUsb` zet het meteen
    weer klaar. Zonder dat zou het afspelen stil blijven (volgt uit de code van ST; alleen mét deze oplossing gemeten, 2026-12-28).
  - **Luistert of speelt de computer niet, dan kost die richting niets.** Het rekenwerk (`UsbAudioParts.h`) staat los van de hardware, zodat de pc-test
    klok, ringen en descriptors kan nagaan.
  - Met de gewone libDaisy bouwt alles, maar zonder USB-audio: `USBD_MAX_NUM_INTERFACES` moet minstens 5 zijn (`DaisyUsb::kAudio`).
- **Overbelasting:** wat er gebeurt als een blok te laat is, hoort bij de firmware (die meet de tijd en kent de buffers); de kern bewaart
  alleen de keuze (`OVERLOAD`, `overloadMode()`, byte 11 van het opslagbeeld), zodat de editor haar on the fly kan wisselen en ze een
  herstart overleeft. Zie `core/Host.h` (`audio()`) voor de twee modi (0 rafelig, 1 stilte).
  Er waren er vijf (tot protocol 41). Herhalen, halve snelheid en een lagere samplerate zijn weg: hun buffers kostten 28 kB SRAM (18 kanalen, blokken
  tot 128), en het belangrijkste is dat niets vastloopt. Die bescherming (hieronder) staat los van de modus.
  Of een blok te laat is, hoort over de hele audio-interrupt te gaan, niet alleen over `process()`: de driver zet er de samples omheen om
  (libDaisy met 10 in en 10 uit: ~38 us per blok van 1 ms). Anders is er een gebied net onder 100% waarin Host niets overslaat en de
  hoofdlus nul rondes krijgt: de editor krijgt dan geen antwoord meer (gemeten op de Daisy). De firmware meldt de volledige duur met
  `Host::audioIrq()`; op een Daisy doet `targets/daisy/platform/DaisyAudioTime.h` dat.
  Dat alleen is niet genoeg: precies op de grens zijn blokken om en om wel en niet te laat en blijft er gemiddeld toch niets over. De
  hoofdlus heeft daarom recht op 2% van de tijd (`kMainShare`); Host telt op wat hij tekortkomt en slaat dan een blok over (ongeveer
  een per 50 ms, alleen boven ~98%). Omdat die tijd kort is, gaan berichten verzameld naar USB (`Host::setWriter`, stukken tot 1 kB):
  een dump op de grens ging van 14 s naar hooguit 2 s. Ontvangen gaat met tegendruk (`Host::setRxHold`, NAK op USB): eerder viel weg wat
  niet in de ring paste (`BAD_CRC`). Draait de hoofdlus 250 blokken niet, dan laat Host de pc weer door, zodat een commando naar de
  bootloader nog aankomt.
- **Uitlezen (`DUMP`, `web/src/core/dump.ts`):** de editor vraagt de graph in stukken van 4 kB, een tegelijk, en controleert elk stuk (alle bytes binnen,
  CRC-32). Reden: op Windows kunnen bytes wegvallen die de Daisy al bevestigd kreeg. Staat er zo'n 13 kB ongelezen klaar (de pc hoeft bij een dump maar
  ~15 ms te haperen), dan annuleert `usbser.sys` zijn lopende leesopdracht van 4096 bytes en geeft het de 1 tot 5 pakketten die er al in zaten niet door
  (gezien in een USB-logboek van Windows, 2026-12-26; met en zonder hub, ook met een kale testfirmware). Een grotere ontvangstbuffer hielp niet, en de
  firmware kan het niet zien. Met stukken van 4 kB staat er nooit genoeg klaar om die grens met een dump te halen, en valt er toch iets weg, dan komt het opnieuw.
  Eerst laadde de editor een onvolledige dump soms zonder melding als platte patch. Lukt het ophalen niet, dan verbreekt hij nu de verbinding: anders zou de
  eerste wijziging de patch op de MCU overschrijven. Zendingen van een USB-pakket (geen half gevulde opdracht mogelijk) zijn ook gemeten: geen verschil in
  verlies of tijd bovenop de stukken, dus weggelaten.
- **Minder samples per blok (`process()` met `span`):** `Engine::process(in, out, n, span)` weet dat de `n` samples voor de tijd van `span`
  zijn. De patch merkt er niets van: `samplerate`, `blocksize`, `ms2s` enz. geven de gewone waarden (de editor vult die namen ook als vast
  getal in), en de boxen rekenen intern om met `rate_` = n / span en `up_` = span / n (phasor, lfo, slide, uptime). Het blokdeel telt in ticks
  en verandert dus niet. Host gebruikte dit voor overbelastingsmodus 4 (tot protocol 41); nu gebruikt niets het, en het kost bijna niets.
  Komt zo'n modus terug, dan kan het zonder extra buffers: de ingangen in hun eigen buffer indikken (van voor naar achter), en de uitgangen in hun eigen
  buffer uitrekken (van achter naar voor); alleen de laatste sample per uitgang moet bewaard blijven.
  - **DaisySP zonder `Init()`, ook met de gewone DaisySP:** `Init()` wist de toestand, dus dat zou elk blok tikken. Frequentie telt in DaisySP als
    f / samplerate en tijd als t x samplerate, dus de wrappers geven f x `gUp` en t x `gRate` door (`kRate` per wrapper zegt welke ingangen
    opnieuw gezet moeten worden als de samplerate verandert; op de gewone samplerate kost dat een vergelijking per blok).
  - **Delay:** wat al in de lijn staat is met de oude samplerate geschreven. De vertraging schuift daarom in precies een vertragingstijd naar zijn
    nieuwe lengte: dan klinkt de oude inhoud op toon en blijft de echo in de maat. Verandert de samplerate steeds opnieuw binnen een lange
    vertraging, dan is dat een benadering: de toonhoogte klopt, de echo loopt tijdelijk wat uit de pas (0,5 s delay tijdens het teruggroeien:
    berekend ~25 ms) en komt weer goed.
  - **Wat niet meeschuift:** wat al in de eigen lijn van `chorus`, `flanger`, `string`, `pitchshift` en `looper` staat (even een andere toonhoogte
    tijdens het schuiven; een opname in `looper` blijft zo zolang de samplerate anders is dan bij de opname), vaste tijden en ruis binnen DaisySP (zie de lijst hieronder), en alles wat een patch zelf per sample telt of terugkoppelt:
    `counter` en `acc` op audiosnelheid, `z`-lussen (een zelfgemaakt filter), `delta`.
  - **Gemeten (elke DaisySP-box op zijn standaardwaarden, 48 tegen 40 samples, 40 Hz .. 5 kHz per halve octaaf):** toonhoogte overal gelijk, en
    op deze na binnen ~2 dB per band: `phaser` (volgt zijn eigen lfo in vaste samples: tot 7 dB verschil in de filterdalen), `autowah`
    (vaste volgtijden: tot 6 dB), `hihat` en `hihat.ring` (ruis met een vaste klok: tot 5 en 3 dB), `dust`, `drip` en `stringvoice` (toeval en
    ruis per sample: tot 3 a 5 dB). Bij 24 samples wijken ook `snare`, `synthsd` en `bassdrum` hoorbaar af (vaste pulsen: 2 dB harder, 5 tot 8 dB in een band).
    Alleen voor deze zou een wijziging in DaisySP iets opleveren.
- **Snelle DaisySP (2026-12-29):** de submodule is een fork (branch `fast`) met dezelfde API en hetzelfde geluid. Waarom een fork: DaisySP rekent veel
  coefficienten elke sample opnieuw uit met `powf`, `sinf` en `tanf` van newlib, en daar kan de kern niets aan doen (met alleen een snellere kern ging
  `snare` van 7753 naar 7525 cycli). De fork rekent ze uit als een instelling verandert, met polynomen (fout ~1e-7), dus ook per sample
  gemoduleerd blijft het licht. Hij verhelpt ook inf/NaN bij uiterste instellingen (o.a. `snare` met een hoge freq) en `granular` die buiten zijn buffer las.
  In de kern heeft elke wrapper nu `set()` (instellingen) en `tick()` (een sample), en elk type zijn eigen bloklus (`blockT`): staan de instellingen stil,
  dan kost een sample alleen `tick()`. Gemeten op de DXC Mother, cycli per sample (vast / alles per sample gemoduleerd; voor -> na): `snare` 7753 / 7861 -> 426 / 1283,
  `modal` 3986 / 4156 -> 706 / 2918, `resonator` 3574 / 3705 -> 561 / 2494, `hihat` 3277 / 3366 -> 418 / 931, `synthsd` 3536 / 3634 -> 421 / 1267, `bassdrum` 2102 / 2295 -> 347 / 743,
  `svf` 198 / 1347 -> 136 / 386, `osc` 291 / 319 -> 136 / 222, `dcblock` 57 -> 14. Een patch met alleen een `snare`: 869 -> 111 µs per blok van 1000. De code groeide ~25 kB; daarom staan de profilertellers nu in het
  DTCM, wordt de fork met `-O2` gebouwd en delen alle typen de lus voor bewegende instellingen (`blockRun`). SRAM 99 % (4 kB vrij).
  De kern moet ook met de gewone DaisySP blijven bouwen en werken: `DAISYSP_DIR=... python3 test/test_daisysp.py`.
- **Voorbereid programma (`decode()`):** per instructie `[extra?][toestand?][kop][dst][ob][ingangen...]`, `w` wijst naar de kop. Ingangen staan
  op `w[3+k]` (sinds protocol 18; ervoor `w[2+k]`), toestand op `w[-1]`, extra (imm-bytes of DaisySP-object) op `w[-2]` (met extra is er altijd een toestandsplek). Zo vindt
  elk type alles op een vaste afstand, zonder `DIREK_NIN`/`DIREK_NSTATE` op te zoeken; de kop bevat de stap naar de volgende kop. `validate()`
  telt na dat het in `kDecWords` past. Gemeten op de Daisy (480 MHz, `targets/daisy/boards/dxc-mother/bench`), in cycli per
  instructie per sample, voor en na deze indeling: `+` 27,5 -> 20,5; `phasor` 68 -> 58; DaisySP `ladder` 729 -> 690; patch.json 31 -> 27.
  Een grote `switch` tegenover computed goto scheelde in een prototype niets (13,2 tegen 12,9): wat per sample overblijft is de
  pointer per ingang (ook voor een constante) en de sprong. Blokuitvoering (een box rekent een heel blok) kwam in hetzelfde prototype op
  4,5 cycli voor `+` en 28 voor `phasor`; een `ladder` kost in DaisySP zelf al ~580.
- **Blokuitvoering (ontwerp A, protocol 18).** `process()` rekent in stukken van `DIREK_BLOCK_MAX` (48) samples. Een instructie zonder
  eilandbit rekent het hele stuk achter elkaar (`runProg`: per type een keer kiezen, dan een lus over de samples, `step<true>`); haar
  ingangen zijn cellen of tijdelijke buffers (`tmp_`, 32 x 48 floats; bit 0 van de ingangspointer = buffer, sample s lezen), haar
  uitgang gaat naar de cel en, als de kop bit 30 heeft, naar de buffer `ob`. Een reeks instructies met eilandbit (bit 31) draait samen
  sample voor sample (`runIsland`, `step<false>`), zodat een draad terug in een lus de vorige sample leest, net als vroeger; een
  eiland leest alleen cellen. Ruwe MIDI (`midi.in`) wordt per stuk vooraf per sample uitgepakt (`rawSt_`...), zodat beide manieren
  hetzelfde zien. De kop is `op | nummer << 8 (14 bits) | stap << 22 (8 bits) | ob << 30 | eiland << 31`; het nummer is voor
  de profiler, die alleen een pointer naar de draaiende kop krijgt (`curW_`), geen teller per instructie. `noise` krijgt zijn
  pc-afhankelijke optelling in het extra-woord.
  Stap 1: de compiler zet nog alles in een eiland (zelfde gedrag als ervoor). Gemeten (bench, cycli per instructie per sample):
  `+` 20,5 -> 24,7; `phasor` 58 -> 61,5; `ladder` 690 -> 692; patch.json 27,4 -> 28,0. Wat in een eiland overblijft zijn echte
  instructies: de store van `curW_` en de ob-test (bit 30). Geprobeerd en niet gehouden: de uitvoerlussen in het ITCM (geen
  verschil, `ladder` 700 door de veneers) en een template zonder profiler-store (`+` 32,2, slechtere code). De teller vervangen door
  de pointer scheelde 1 cyclus.
  Stap 2 (protocol 19): de compiler (`plan_blocks`) maakt van elke lus (sterk samenhangend, ook via een z) een eiland, net als van
  draden met een vaste vertraging, gebruikers van een buffer die per sample beschreven wordt en de MIDI-uit-boxen (volgorde van de
  berichten); groepen die elkaar via een pad raken worden samengevoegd tot de samengetrokken graph geen lus meer heeft. Binnen een eiland
  blijft de volgorde van de analyse, dus dezelfde vertragingen. Een z buiten een lus wordt `z.blk` (toestand, na zijn bron); in een lus
  blijft hij een kopie die na zijn lezers draait. Tussen blok en eiland: `tmp.get` aan het begin van het eiland (in de cel van de bron) en
  `tmp.put` direct na het lid (bij een z ervoor: dan is de cel nog de vorige sample). Een z die door een ander eiland gelezen wordt, voegt
  de eilanden samen (`tmp.get` zou anders zijn cel overschrijven). Tijdelijke buffers leven van maker tot laatste lezer; meer dan 32
  tegelijk: alles per sample. `test_block_diff` vergelijkt 40 willekeurige patches (lussen, z, toestand, buffer) sample voor sample met
  alles-per-sample: gelijk. Gemeten: `+` 24,7 -> 21,6; `phasor` 61,5 -> 42,9; `ladder` 692 -> 716; patch.json 28,0 -> 24,7. De
  bloklus is nog algemeen (per sample per ingang een masker, de cel elke sample, de ob-test): 15 instructies voor `+`.
  Stap 3: `runFast()` (voor de algemene bloklus): kernels voor `+ - * / min max < > <= >= neg abs num clip scale slide phasor lfo
  z.blk audio.in audio.out`. Een ingang wordt een keer per blok bekeken (buffer: per sample; cel: het hele blok gelijk, want in het sampledeel
  komt een cel alleen uit het blokdeel of van de PC); geen test per sample, de cel krijgt aan het eind de laatste sample. Zonder ob
  rekent een type zonder toestand alleen de laatste sample (de cel is dan het enige dat telt); met toestand schrijft hij naar
  `junk_`. Twee-ingangen-kernels hebben vier varianten (buffer/cel) en zijn vier keer uitgerold (`DIREK_UNROLL`, ~6 kB code, `+` 10,0 ->
  8,7). DaisySP: `dsp::processBlock` (ingangen als pointer + stap, een bloklus per type: zie "Snelle DaisySP"). Dezelfde uitdrukkingen als in `step()`, dus `test_block_diff` blijft gelijk. Gemeten: `+` 21,6 -> 8,7 (waarvan ~2,4 de
  vaste kosten van `process()`); `phasor` 42,9 -> 34,5 (de Kahan-keten is per sample afhankelijk); `ladder` 716 -> 665 (voor stap 1:
  690); patch.json 24,7 -> 21,6, cpu 20,3 % (voor stap 1 ~26 %; 67 van zijn 94 instructies zitten in het blokdeel, het meeste
  rekenwerk is nu DaisySP). SRAM 93 %.
  Stap 4: kleine blokken gemeten (bench, `process()` in stukken van bs; `_isl` = dezelfde patch als een groot eiland). bs4: blok en
  eiland ongeveer gelijk (`+` 25 tegen 23, patch.json 53 tegen 53). bs1: blok veel trager (`+` 80 tegen 34, `ladder` 894 tegen 736,
  patch.json 150 tegen 131). Geprobeerd en weer weggehaald: een stuk van 1 sample als eiland laten draaien. Met een eigen kopie
  van de eilandlus (`step<true>`) kost dat 17 kB SRAM (96,8 %); met de bestaande eilandlus (`step<false>` haalt dan het merkbit van de
  ingang weg) maar 0,35 kB, maar dan worden eilanden op bs48 trager (`+`-eiland 19,7 -> 26,2, phasor 58,5 -> 64,5). bs1 werd zo
  10..50 % sneller. De firmware draait op bs48, dus gekozen voor snelle eilanden; bij 2 samples won het eiland al niet meer.
- **Delay in een lus (C, protocol 20).** Een `delay` met vertraging D leest sample s uit wat D (en D+1) samples eerder geschreven is.
  Gesplitst in `delay.rd` (lezen, op zijn plek) en `delay.wr` (schrijven, na de bronnen van in/feedback) breekt hij zo zelf een lus:
  de analyse (`delay_late`) knipt bij voorkeur de draad naar in/feedback van een delay in de lus, en zo'n draad is nooit vertraagd.
  Gekozen: precies D, niet D+1 zoals voorheen met de automatisch vertraagde draad (bestaande patches schuiven een sample). Per blok
  leest `delay.rd` eerst n samples (teller `rp`: lezen waar de schrijfpositie dan zou staan) en schrijft `delay.wr` er daarna n; dat is
  sample voor sample hetzelfde zolang D >= n. `decode()` zet de time-cel van elke `delay.rd` die niet met zijn `delay.wr` in hetzelfde
  eiland zit in `dlim_`; `process()` maakt de stukken niet langer dan de kleinste D (meer dan 32: stukken van 1). Een time die per sample
  verandert kan dat niet: dan zet de compiler lezen en schrijven samen in een eiland (zoals voorheen per sample). Een delay die niet in
  een lus zit blijft `delay` (lezen en schrijven samen, elke D). `delay.wr` komt na zijn laatste bron, maar een z telt niet mee: die rekent
  per sample als laatste, zijn cel is tot dan de vorige sample. De delaylijn is nu eigen code (zelfde rekenregels als DaisySP
  `DelayLine<float, 96000>`), omdat `rp` erbij moest; `delay` en `delay.rd` delen het object (`objType`), dus een delay die in of uit een
  lus gaat houdt zijn inhoud. Tests: `test_delay_loop` (echo's precies om de D, ook D = 1 en 10 < 48; adopt; validatie; blok == per
  sample voor korte D, time per sample en twee lussen) en `test_delay_random` (40 willekeurige patches; eenmalig 200 gedraaid).
  Gemeten (bench, cycli per blok van 48, `_isl` = alles per sample zoals voor C): echo met 20 boxen in de lus 52338 -> 30771 (cpu
  10,9 -> 6,4 %; zonder de vaste ~12400 van `process()` 2,2 keer zo snel); Karplus-achtig (delay 109, z-middeling) 36041 -> 26905
  (1,6 keer). Daarna eigen blokkernels: `delay` (`WDelay::runBlock`: een vaste time een keer bekijken), `delay.rd` (`readBlock`: de
  leesindex telt per sample een terug, geen deling) en `delay.wr` (`runFast`, `dsp::delayWriteBlock`); de schrijfpositie telt terug
  zonder deling. Zelfde uitkomst (`test_delay_random` met 200 patches). Gemeten: echo 30934 -> 26994, Karplus 26931 -> 23126,
  patch.json (een gewone delay) 99135 -> 95933 cycli per blok; SRAM 94,1 %.
- **Plek van de code (onderzocht na B).** Metingen schommelden tussen builds zonder dat de betrokken code veranderde. Met oude
  Direk-versies in dezelfde bench (bs48): `phasor100` per blok 34,5 (stap 4, C) -> 44,7 na B, en `add100_isl` 19,7 (stap 4) ->
  23,7 na C. Programma, data-indeling en de phasor-lus zelf waren instructie voor instructie gelijk; alle code 8..24 bytes
  verschuiven (bench `--pad`) gaf maar ~3 %, en `-falign-loops`/`-falign-jumps` (bench `--align`) hielp niet. Phasor: B maakte de code
  ervoor 2 bytes langer, de lus met drie sprongen per sample (omslag, phasor/lfo, vorm) werd 30 % trager. Opgelost door de lus
  zonder sprong te schrijven (een lus per vorm, `t -= floorf(t)` altijd; in [0, 1) verandert dat niets, alleen -0 wordt +0, ook
  per sample zo): phasor100 per blok 44,7 -> 22,9, als eiland 56,1 -> 36,5. Eiland: sinds C (een nieuw geval in `step` met een
  functieaanroep) laat GCC alle gevallen van `runIsland` naar een gedeelde staart springen in plaats van elk een eigen kopie (een
  sprong per instructie meer). Geprobeerd en teruggedraaid: de staart per geval uitschrijven (25,6, GCC voegde toch samen) en
  `optimize("no-crossjumping", "no-tree-tail-merge")` (30,6). Gelaten zo: eilanden zijn sinds B en C zeldzamer (alleen lussen van
  een sample). Les: korte hete lussen zonder sprong schrijven, dan hangt de snelheid niet van de plek af.
- **Blokvertraging op een draad (B, protocol 21).** Een lus zonder delay moet per sample (een eiland). Een draad met blokvertraging
  (de gebruiker zet hem: B of rechtsklik) breekt de lus met een vertraging van een blok: `zb.rd` (vooraan, met de andere lezers van de
  vorige sample) leest, `zb.wr` (na de bron) schrijft. D = `blk_` (de grootte van de `process()`-aanroep, hooguit 48), dus de stukken van
  `process()` (hooguit 48 en nooit langer dan de aanroep) zijn nooit langer dan D en lezen-voor-schrijven klopt altijd, zonder
  `dlim_`. Zelfde rekenregel als C: een ring (48 samples) met schrijfplek en een teller `rp` (vooruit gelezen); `zb.rd` leest
  `ring[(wi + rp + 48 - D) % 48]`, `zb.wr` schrijft `ring[wi]`. Eigen blokkernels in `runFast()`. Gekozen: een blok (niet instelbaar),
  en de ring in de pool (`regionOf`, gewist bij nieuw) in plaats van toestandscellen, zodat het aantal blokdraden niet apart begrensd
  is: de cel van `zb.rd` is een uitgangscel en telt mee voor het maximum aantal nodes. De editor bewaart de markering in de patch
  (`block_delays`), neemt hem mee bij herverbinden en samennemen, en `adopt`/`recall` maken van een `zb.rd`/`zb.wr`-paar (zelfde adres)
  weer een draad. Tests: `test_block_wire` (precies een blok bij bs 48/16/5/1 en 100 -> 48; echo's om de 48; per blok, geen eiland;
  adopt en recall; validatie; blok == per sample; ring wissen; telt als box) en canvas-tests (B, undo, herverbinden, samennemen).
  Gemeten (bench, lus van 20 `*` terug naar `+`): met blokdraad 26401 cycli per blok van 48 (cpu 5,5 %), met een gewone vertraagde
  draad (eiland) 43647 (9,0 %): 1,65 keer zo snel. Bij bs4 is D = 4 en is het voordeel weg (56732 tegen 57837).
  **Lezer in het blokdeel** (geforceerd block-rate, of MIDI-uit): geen ring en geen `zb.rd`/`zb.wr`, want het blokdeel rekent voor het
  sampledeel en leest dus vanzelf de vorige tick. Zit de bron ook in het blokdeel, dan zet `order_ctrl` de lezer voor zijn bron. Kan dat niet
  (de bron komt ook zonder vertraging bij de lezer), dan een melding. Kost de MCU niets. Test: `test_block_wire_ctrl`.
- **If-box (protocol 27).** De inhoud van een `[if]` wordt overgeslagen als zijn voorwaarde 0 is. Gekozen boven een apart "berichten"-domein:
  elke bestaande box is zo voorwaardelijk te gebruiken, met een extra begrip in plaats van een tweede set boxen.
  - **Editor:** `flatten()` maakt van de box een *poort*: een gewone `&&` (voorwaarde, poort van de if eromheen) met het uid van de box
    (`"gate"`), en geeft elke box erin `"cond"`: het nummer van die poort. Geneste ifs zijn dus een cel; de MCU kent geen nesting.
    `buffer`, `samplerate` en `blocksize` draaien altijd (`IF_FREE`): anders was hun cel 0 tot de if een keer aan was.
  - **De voorwaarde is block-rate** (de poort moet in het blokdeel staan, anders een fout bij de box): een beslissing per tick, zodat blokken
    heel blijven. Een voorwaarde die in dezelfde tick van de eigen inhoud afhangt is een fout; via het sampledeel mag het (het blokdeel
    leest daar de vorige tick), zo houdt een envelope zijn eigen if aan.
  - **Compiler:** `order_ctrl` en `plan_blocks(cond)` zetten de boxen van een if bij elkaar, zonder de volgorde van verbonden boxen te
    veranderen. `add_skips` zet voor elke reeks instructies met dezelfde poort een `if.skip` met de lengte. Een eiland dat helemaal in een if
    zit wordt in een keer overgeslagen; in een gemengd eiland (een lus door de rand van de if) staan de skips in het eiland.
    Zonder if-box verandert het programma niet.
  - **Vasthouden:** een overgeslagen box laat zijn cel staan, dus wie een cel leest krijgt vanzelf de laatste waarde. Leest iets buiten de if
    een tijdelijke buffer, dan volgt een `if.hold` die hem vult (ook audio houdt vast: keuze van de gebruiker, geen nul).
    Een `z` in een lus draait na zijn lezers: gaat de if uit, dan staat in zijn cel al de *volgende* sample. Lezers buiten de if krijgen
    daarom een kopie (`hold_z`): een `sah` aan het begin van het eiland die volgt zolang de poort aan is, zodat de laatst gehoorde waarde
    blijft staan (keuze van de gebruiker, 2026-12-25). Dat kost per zo'n `z` een instructie per sample en een uitgangscel, en alleen als iets
    buiten de if hem leest; een `z` buiten een lus (`z.blk`) houdt zelf al de goede waarde en kost niets extra. De kopie (te herkennen aan
    toestand = uitgang) staat niet in de patch; `recall` neemt zijn cel over (`seen_holds`).
  - **Kern:** `decode()` rekent het sprongdoel uit (`w[-2]`), dus uit kost een test en een sprong per reeks, hoeveel boxen er ook in zitten.
    `validate()` eist dat een sprong op een instructie eindigt, binnen het blokdeel/sampledeel en (in een eiland) in het eiland blijft.
    `if.skip` staat als eigen geval in de twee uitvoerlussen; de andere typen krijgen er geen test bij.
  - **Overnemen van de MCU:** `adopt` kan een if niet uit het programma terugbouwen (`has_if`); alleen `recall` met de bewaarde patch.
  - Tests: `test_if.py` (o.a. 80 willekeurige patches, blok == per sample, met aan- en uitzetten) en `test_if_box` in `test_daisysp.py`.
    Cycli zijn nog niet op de Daisy gemeten.
- **Een berekening per type, een blokkernel voor alle typen.** Elk type staat een keer in `step()` (de berekening van een sample).
  Een eiland roept het per sample aan met de cellen; in blokmodus doet `runGen<op>` het: die zet een keer per stuk alles klaar wat het
  hele stuk gelijk is (`Hoist`: ingangspointers en masker, uitgangscel, tijdelijke uitgangsbuffer, imm-bytes, en de toestand in een
  lokale kopie die na de lus teruggaat) en draait dan de lus. Daarvoor laadde de algemene weg elke sample de pointers opnieuw uit het
  programma (de compiler kan ze niet vasthouden: een uitgang kan er in zijn ogen naar wijzen) en schreef hij elke sample de uitgangscel.
  Een type zonder eigen aanroep heeft hooguit 9 ingangen (zo groot is `Hoist`; `selector`: de keuze en 8 signalen).
  Verder in `runGen`: een zuiver type (geen toestand, geen bijwerking) zonder tijdelijke uitgangsbuffer rekent alleen de laatste
  sample; het gewone geval (signaal op ingang 0, de rest vast) heeft een eigen lus zonder masker; de goedkoopste typen (`tinyOp`:
  `+ - * neg abs min max < > <= >= == != num z`) hebben een lus per combinatie van vaste en per-sample ingangen, vier samples per ronde.
  De oude losse kernels voor `+ - * / min max < > <= >= neg abs num clip scale slide` zijn weg; `runFast()` houdt alleen typen met een
  ander blokalgoritme (phasor, z buiten een lus, blokvertraging, audio.in/audio.out, delay in een lus, DaisySP); `runProg` kiest een keer per
  instructie (een `switch`), alleen die typen en DaisySP gaan naar `runFast()`. Eerst riep `runProg` voor elke instructie `runFast()`
  aan (een echte aanroep die bij de meeste typen `false` gaf): dat kostte ~15 cycli per instructie per blok (add100 +3,5 %).
  Gemeten (bench `--ops`: per type een keten van 16, cycli per node per sample na aftrek van een leeg programma): bijna alles
  10..40 % sneller (`==` 30,7 -> 19,5, `clip` 47,5 -> 29,0, `scale` 72 -> 44, `counter` 94 -> 73, `read` 83 -> 72, `posdelta` 40 -> 28,
  `?` 32 -> 19), de goedkoopste iets sneller (`+` 12,6 -> 12,1), `/` 30 -> 32 (de deling zelf bepaalt het; unroll hielp niet).
  Echte patches (bs48): `patch.json` 17,3 -> 14,5 % cpu, `add100` 9,1 -> 8,6 %, delay-lussen en DaisySP gelijk. Ook kleine
  blokken: bs4 `add100` 28,9 -> 22,1 %, bs1 96,6 -> 68,5 %, `patch.json` bs1 175,6 -> 167,2 %. Eilanden: gelijk, behalve `read`/`write`
  3..8 % trager (waarschijnlijk de plek van de code; niet onderzocht). Geheugen: unroll voor alle typen kostte 38 KB (past niet), voor
  de zuivere met hooguit 2 ingangen 18 KB; nu 94,96 -> 95,90 % SRAM. Daarbij `smallOp` (`! ? s2ms ms2s delta sah`): vier samples per
  ronde in de lus voor ingang 0, 1,2 KB, 5..13 % sneller (`delta` 14,2 -> 12,3, `ms2s` 16,1 -> 14,8). Geprobeerd en weggelaten: `&&` en
  `latch` werden er trager van (25,9 -> 29,7 en 19,5 -> 26,0), `||` lijkt op `&&`.
- **Control-rate-nodes (onderzocht, niet gebouwd).** Vraag: wat levert het op als boxen met toestand (`lfo`, `slide`, `counter`...)
  een keer per blok rekenen in plaats van per sample? Eerlijk vergeleken: c-rate naar audio heeft smoothing nodig. Bench
  `run.py --krate` (`targets/daisy/boards/dxc-mother/bench`), 8 stemmen, bs48, cycli per blok (budget 480000): *audio* = `lfo -> scale -> doel`;
  *c-smooth* = `knob -> scale` (blokdeel; de bench zet de knob elk blok op een nieuwe waarde, zoals een c-rate-lfo) `-> slide 48 -> doel`,
  plus wat 8 x lfo+scale een keer per blok kosten (3300, gemeten met een `process()` van 1 sample min een lege); *c-step* = zonder slide
  (trapjes per blok, ter vergelijking). Ladder-cutoff: audio 364264, c-smooth 359598 (0,12 % cpu per stem minder), c-step 322251
  (1,1 % per stem). VCA (`*`): audio 50731, c-smooth 46452 (0,11 % per stem), c-step 27321 (0,6 % per stem). Lfo+scale per sample kost
  ~60 cycli per stem per sample, de `slide` die ervoor in de plaats komt ~50 (een deling per sample): de ruil is bijna een op een, omdat
  de blokuitvoering per-sample-rekenen al goedkoop maakt. Bij de ladder kost `SetFreq` met een cutoff die per sample verandert ~120
  cycli per sample, in beide varianten.
  Lineaire ramp als smoother (*c-ramp*: knob nieuw en vorig blok -> scale, `d = t - p` in het blokdeel, per sample `p + d * r` met `*` en
  `+`; r = audio.in 1, de ramp zelf kost dan niets), zelfde meting (andere build, audio/c-smooth/c-step binnen 0,1 % gelijk): ladder 348619
  (0,41 % per stem minder dan audio), VCA 33771 (0,44 % per stem). Het `*`+`+`-paar kost ~16 cycli per stem per sample. Een echte
  ramp-kernel (`y += stap`) in het prototype van de bench: 4,1 cycli per sample, tegenover 30,6 voor de slide-kernel (zelfde VM).
  Een ramp-node zou dus ~0,5 % per pad schelen (geschat, dicht bij c-step bij de VCA). Bij de ladder blijft `SetFreq` per sample de
  grootste post; alleen een c-rate-ingang op de DSP-node zelf (`SetFreq` een keer per blok, zoals c-step: ~1,1 % per ladder, met
  trapjes in de coefficienten op 1 kHz) haalt die weg. Samengevat: met `slide` levert c-rate bijna niets op (~0,1 % per pad), met een
  ramp ~0,4..0,5 % per pad, met een c-rate-ingang op de DSP-node ~1 %.
  Sequencer (bench `--seq`, `bench/seq_metro.direk`): de metro (phasor) maakt alles erachter per sample (61 van de
  176 instructies). Nagebootst met een block-rate metro (een knob die de bench in tempo aan/uit zet) en de boxen met toestand erachter
  in het blokdeel (16 per sample over): 78044 -> 45307 + 1448 (de metro zelf een keer per blok) cycli per blok, 16,3 -> 9,7 % cpu.
  Geen smoother nodig (stappen zijn de bedoeling), dus de volle winst. Daarom gekozen voor block-rate als tweede samplerate (zie
  Block-rate in sectie 4). Met de echte compiler (protocol 26, bench-modus `forced`: de metro-module met de hand op block-rate,
  verder ongewijzigd): 76692 -> 44007 cycli per blok, 15,9 -> 9,1 % cpu; de metro zelf kost in het blokdeel vrijwel niets (de
  nagebootste versie zonder metro: 44021). Een lege `process()` (uitgangen op 0 en de piekmeters) kost al 12417 cycli (2,5 %).

## 5. Bytecode en protocol

De Python-namen hieronder (`flatten`, `fid`, `code_module`) heten in `web/src/core` hetzelfde in camelCase.

- **Een bron:** `shared/nodes.json`. `core/direk_types.h` (`python3 tools/gen_header.py`) en `NODES.md` (`python3 tools/gen_docs.py`) worden
  daaruit gegenereerd en **niet met de hand bewerkt**. Nieuwe DaisySP-nodes staan achteraan, in dezelfde volgorde als `DIREK_DSP_LIST`;
  de DaisySP-nodes zijn het laatste blok (de MCU herkent ze aan `op >= DIREK_DSP_FIRST`), dus een nieuwe gewone node komt ervoor en de nummers erna schuiven op.
  Uitzondering: de commentaarbox (`// tekst`, type `comment`) staat niet in `nodes.json` maar in `nodespec` (id -1): hij bestaat
  alleen in de editor, en zo veranderen de type-id's en `direk_types.h` van de MCU niet. `flatten()` laat hem weg.
  Een slider, knob of num met een draad (`level_in` in `nodes.json`, `is_level`) maakt `flatten()` tot een `num` die zijn ingang kopieert: hij toont
  de waarde en geeft hem door. Een num zonder draad leest zijn eigen cel, waar de editor (of `midi.bind`) de stand in schrijft: zo is een
  nodetype genoeg voor invoer en weergave (versie 28; eerder twee: `numbox` en `num`).
  Een toggle of trigger met een draad blijft wel te bedienen: een flank op de ingang werkt als een klik. De MCU zet de stand van zo'n
  toggle, dus hij staat in `views` en de editor neemt hem over (zoals bij MIDI-learn). Een puls van een trigger is te kort om terug te melden:
  `flatten()` zet er een `meter` aan (`lamp_fid`), waaraan de editor ziet dat hij afging; `adopt()` laat die meter weer weg.
  Een **momentary** heeft wel een stand in zijn eigen cel, zoals een toggle, maar die telt alleen zolang je drukt: de editor schrijft 1 bij indrukken en 0 bij
  loslaten, `midi.bind` volgt de noot (bron 3, actie 3), en de node schrijft alleen bij een wisseling op zijn ingang. Zo is er een plek waar alles samenkomt en
  hoeft de MCU niets bij te houden. `kept_val` laat de stand weg uit bestand en kopie, en een net geladen node zet zijn cel op 0 (toestand 0), zodat
  een knop die bij SAVE ingedrukt was niet blijft hangen. `momentaries` doet hetzelfde per cel.
  Een toggle met standen (`toggle 0 5 7`, `states` in `nodes.json`) is dezelfde node: achter zijn uitgang staan een cel met het nummer van de stand
  (`STATE_OUT`; `val` in de editor, en waar `midi.bind` in schrijft) en een cel per waarde. Zo kost het geen extra instructie, en een andere waarde stuurt
  alleen die cel. Vanaf drie standen (`is_stepped`) is hij voor het canvas een slider (`Canvas.widget`, `stepped`). MIDI schrijft bij een regelaar een
  waarde van 0 t/m n in die cel; de MCU en de editor (`state_index`) ronden die naar beneden af, zodat elke stand een even groot deel krijgt.
  **Kromme en stap** (`slider lo hi kromme stap`, ook `knob`, `sliders`, `knobs`): de editor rekent plek -> waarde (`lo + plek ^ kromme * (hi - lo)`, daarna op het raster vanaf `lo`), en
  `midi.bind`/`midi.bindc` doen precies hetzelfde voor een geleerde regelaar; daarom staan beide als ingangen in die instructies. De node zelf kent ze niet: een waarde die er met een draad
  in komt blijft zoals hij is, en zonder MIDI kosten ze niets.
  **Eigen naam** (`label`; de strook met de grenzen ernaast: `widgetSize`, `web/src/view/layout.ts`): bediening en alle in- en uitgangen hebben een naam achteraan in de tekst (`splitLabel`, `web/src/edit/boxes.ts`). Hij staat naast de argumenten, niet erin: hij gaat niet
  naar de MCU en verandert het programma niet. Een parameter of loopvariabele op een plek voor een argument is een waarde; zijn alle argumenten gegeven,
  dan is het woord de naam, ook als een parameter zo heet.
  Een matrix (`sliders 3 4 0 10`, ook `knobs`, `nums`, `toggles`, `triggers`, `momentaries`; `grid` in `nodes.json`) is een node op de MCU, altijd block-rate:
  `[op][dst][ob][toestand][rij][kolom][waarde][index][min][max][draden][rijen][kolommen]` (min en max niet bij toggles, triggers en momentaries). De uitgangscellen zijn rij, kolom,
  waarde, index en daarachter een cel per stand; `draden` zegt welke van rij, kolom, waarde en index (en stand, bij `toggles`) een draad hebben, de andere worden niet gelezen. De eerste
  toestandscel schrijft de editor: volgnummer x 128 + cel + 1 van de cel die je aanraakte; de derde schrijft `midi.bindc`. Zo is een veld van
  64 cellen een instructie in plaats van tientallen boxes.
  **Nummering:** bit 7 van `draden` (het woord `col` in de box) telt de cellen kolom voor kolom omlaag in plaats van rij voor rij. De cellen liggen in het geheugen
  (en in `node["cells"]`) in die volgorde, dus lezen op index is nooit omrekenen; alleen de box zelf rekent rij en kolom om (`grid_place`, `grid_index`). Wissel je de
  nummering, dan zet `renumber_cells` de standen en MIDI-learn om, zodat elke cel op zijn plek blijft.
  **`read` en `write` op een matrix** met een naam worden de interne nodes `grid.read` `[index][cellen]` en `grid.write` `[toestand][index][waarde][cellen][min][max]`, met
  `[modus][aantal cellen][standen]` erachter; `cellen` is het adres van de eerste cel (geen draad: het bepaalt geen volgorde, net als bij een buffer). `grid.write` schrijft
  alleen bij een verandering, anders is de cel niet meer te bedienen. Een matrix waar een `write` in schrijft valt buiten `idle.skip`, en zijn cellen staan in `views`. (Tot versie 30 was een matrix een veld losse boxes met een bus: `bus.knob`
  e.d. Kiezen op rij en kolom vroeg dan een `bus.read` erbij en alle cellen kostten elke tick rekentijd. `patchfile.py` zet zo'n oude box om in
  een module met dezelfde bediening, `OLD_GRIDS`.) Een bus heeft hoogstens 64 kanalen (`MAXCH`), een matrix hoogstens 64 cellen.
  De standen en MIDI-learn per cel staan als `cells` bij de box, en horen net als `val` en `learn` bij de box en niet bij het bestand van
  een module.
  De bediening in een module staat ook in de box van die module (`web/src/view/layout.ts`): een onderdeel heeft een pad (box, onderdeel, ...) en `fid()`
  geeft er het nummer in de platte graph bij, zodat er maar een stand is, waar je hem ook bedient.
  De plek volgt uit die in de module, tot je er een verzet (Ctrl+slepen): dan staat hij als `panel` bij de box in de module. Hij hoort dus bij de inhoud, en alle boxen van die module krijgen hem.
  Boxen in en uit een module slepen (`web/src/edit/modules.ts`): elke draad die de rand over gaat krijgt een in- of uitgang, een die er al was voor dezelfde bron wordt hergebruikt, en een die
  leeg raakt verdwijnt, behalve als de module vaker voorkomt (dan zou een andere box een aansluiting verliezen). De test eist dat de patch daarna hetzelfde blijft rekenen.
  Net zo de loop-box (`for i 0 8`, type `for`, id -2): `flatten()` rolt hem uit tot een kopie per waarde; kopie k van loop-box
  f krijgt basis `f * 1000 + k` (`LOOP_MUL`), een box erin dus `(f * 1000 + k + 1) * 100000 + uid`. Een argument dat van een
  loopvariabele afhangt staat als `{"expr": "i+2"}` in de patch; `flatten()` rekent het per kopie uit (`eval_expr`).
  De if-box (type `if`, id -9) staat er ook niet in; op de MCU bestaat hij als `&&`, `if.skip` en `if.hold` (zie sectie 4).
  En de expressiebox (meerdere nodes op een regel, `wrap(audio.in(0) + 5, change())`, type `expr`, id -3): het tekstargument is de
  expressie, `sub` de nodes erin met een inlet per lege plek en een outlet per uitgang (`boxtext.expr_graph`, dezelfde tekst
  geeft dezelfde uid's). `flatten()` klapt hem open als een module (zelfde nummering); hij deelt niets en je opent hem niet.
  Een box kan meerdere regels hebben (`_box_program`: regels zonder `=`, `naam = ...` en `out(k) = ...`); `expr_graph`
  bouwt ze met een gedeelde teller voor de pinnen, gelezen `out(n)` wordt intern de naam `"out(n)"` in de env van de builder, `program_text` is de vaste
  schrijfwijze (args[0]).
  `[naam code]` gebruikt dezelfde code voor een module: `code_module` (= `expr_graph` plus een indeling in lagen),
  `web/src/edit/change.ts` kiest tussen node, bestaande module, hernoemen en nieuwe module. In- en uitgangen hebben een nummer
  in hun args (`port_nr`); `ports_of` sorteert daarop, `number_ports` nummert oude patches (van links naar rechts) en
  `port_problem` meldt gaten en dubbele nummers (in `flatten`).
  Parameters gebruiken hetzelfde mechanisme als loopvariabelen: een parameterbox (type `param`, id -4, args `[naam, waarde]`)
  en `node["params"]` van een module-box (`{naam: waarde}`) vullen `ctx.env` in `flatten()` (`params()` rekent de
  parameterboxen van een graph uit, ook als ze elkaar gebruiken; `SYSTEM_CONSTS` = samplerate/blocksize). Een naam als getal
  staat als `{"expr": "fb"}` in de args. Een parameterbox met een draad wordt een constante.
  Modules als bestanden (`web/src/core/subfiles.ts`): een project is een map met `modules/` (heet hij in een ouder project `moduleers/`, dan blijft dat zo); elke module-box bewaart in
  `synced` de hash (`content_hash`: de inhoud zonder standen, MIDI-learn en synced) die hij het laatst met zijn bestand deelde.
  `status` vergelijkt inhoud, bestand en synced: nieuw, ok, lokaal (wordt geschreven), nieuwer of beide (niet synchroon: bij
  opslaan een vraag voor al die modules samen, bij opslaan als project meteen overschreven; na nee pas weer als het bestand opnieuw verandert). `Project.saveSubs` draait in `writePatch` voor het
  patchbestand geschreven wordt (synced staat er dan in). `Project` onthoudt ook wat hij zelf in elk bestand schreef: na Ctrl+Z is `synced` oud, maar
  het bestand nog steeds van deze patch, dus lokaal.
- **Bestandsformaat** (`.direk`, versie 7, `web/src/core/patchfile.ts`): JSON met een box en een draad per regel, zodat een wijziging in
  git een regel is. Het bestand volgt `Graph.to_dict()` (de vorm in het geheugen, ook van undo en klembord), maar alles staat er een keer in:
  - een box heeft een vast `id`, de **Direk-naam** van zijn type (`phasor`, `audio.in 0`), `args`, `pos` en wat er verder gezet is. Diezelfde
    naam staat in de box;
  - een draad is `[bron, uitgang, doel, ingang]`, met `"sample"` of `"block"` erachter bij een vaste vertraging. De volgorde telt
    (een lus breekt op de laatst gemaakte draad);
  - de inhoud van een module staat bij zijn naam in `subs`; de standen en MIDI-learn van boxes erin zijn per module-box eigen en staan
    bij die box in `state`, met het pad van id's als sleutel. De inhoud van een expressiebox volgt uit zijn tekst (`_expr_body`). Zou
    dat iets anders geven dan er is, dan schrijft `_Encoder` de inhoud in de box zelf (`sub`): opslaan verliest nooit iets;
  - vooraan staan het bord (`board`, het id uit `board.json`) en de instellingen van de patch. Een module, het klembord en de patch op de MCU hebben geen `board`: daar is het bord al bekend.
    Een oudere app slaat het veld over, dus de versie bleef 7;
  - getallen zijn exact (geen afronding zoals in Pd), dus lezen geeft precies dezelfde patch: zelfde uid's, zelfde programma, en de
    `content_hash` van een module is de md5 van zijn bestandstekst zonder standen;
  - `patchfile.write` schrijft naast het bestand en wisselt dan om: een mislukte opslag laat het oude bestand heel. Lezen controleert de
    vorm en geeft een `PatchFileError` met de box erbij, geen halve patch. Een bestand van een nieuwere versie wordt geweigerd.
  - De patch op de MCU (`patchpack`, in de meta vanaf byte 8192) is dezelfde inhoud: `NGP3` + lengte + zlib(JSON `{"patch", "cells",
    "bufs", "file"}`). De firmware ziet de meta als ondoorzichtige bytes, dus geen protocolwijziging. Een patch die nog als NGP2 (Pd-tekst)
    op de MCU staat komt terug als platte graph; opnieuw opslaan vanuit het bestand zet hem goed.
  - Waarom geen Pd-tekst meer (versie 3 en 4, 2026-12-21): die moest ook in Pd te openen zijn. Dat kostte `@`-attributen, boxen in draden,
    GUI-objecten met een ander aantal velden, nieuwe nummers bij elk openen, afgeronde posities en een kopie van elke subpatch per box, en
    elke nieuwe eigenschap van een box moest ook in Pd passen. De Pd-external ligt stil (`pd/README.md`), dus alleen de node-editor telt.
  - Versie 7 (protocol 44) heeft `label` en `panel` erbij. Versie 6 opent ook: er is alleen iets bijgekomen, dus dat kost geen leescode.
  - Direk is niet in productie: bij een nieuwe versie die iets verandert worden de patches omgezet, de editor heeft geen leescode voor oude formaten.
    Oude namen van nodes (`adc`, `map`) zijn aliassen in `nodes.json`. `tools/convert_patches.py` is de enige plek die `.pd` en `.json` nog leest.
- **Namen op het scherm:** een box heet overal hetzelfde: de Direk-naam uit nodes.json, in de box, in een expressie en in het bestand
  (`phasor`, `audio.in 0`; kanalen tellen vanaf 0). Van 2026-12-21 tot 2026-12-22 waren het Pd/cyclone-namen (`phasor~`, `adc~ 1`); zonder
  Pd-external gaf dat alleen verwarring, want `adc~ 1` was `adc(0)` in een expressie. `audio.in` en `audio.out` heetten tot protocol 44 `adc` en `dac`; dat
  verwarde met de ADC en DAC van de chip zelf, die nu `analog.in` en `analog.out` zijn. `ac.in 1..2` en `dc.in 1..8` (en `.out`) zijn andere namen voor dezelfde kanalen, met de koppeling erin. Alleen `tools/convert_patches.py` kent ze nog
  (`PD_NAMES`). De standaardwaarden van een ongekoppelde ingang van toen zijn gebleven, anders zouden patches anders klinken (`[*]` = maal
  0, `[phasor]` = 0 Hz, `[mtof]` = 0, `[scale]` inhi 127).
- **Stilgezet (2026-12-22):** de code editor (de hele patch als tekst) en de Pd-external. Reden: elke wijziging aan de node-editor moest
  ook daarin passen. De code editor is uit de editor gehaald en staat in git, commit `f2c51de` (`editor/textmode.py`, `textparse.py`,
  `text2graph.py`, `graph2text.py`, `ed_code.py`). De tekst in een box (expressiebox, `[naam code]`) hoort bij de node-editor en staat nu
  in `web/src/core/boxtext.ts`. `pd/` blijft zoals het was en wordt niet meegegenereerd.
- **Weg uit deze branch (2026-12-28):** de Python-editor met vensters, met zijn updater en bouwscripts. De webpagina is de editor; twee keer dezelfde
  bediening bijhouden kostte alleen tijd. Hij staat, zoals hij het laatst werkte, in de branch `python-editor` (protocol 43).
- **Interne nodes** (`"internal": true`, zoals `midi.bind`) maakt de compiler zelf; ze zijn niet te typen en staan niet in de hulp of `NODES.md`.
  `midi.bind` (MIDI-learn op een bedieningsbox) staat vooraan in het programma en schrijft via een ingang-pointer in de cel van de box;
  zijn eigen cel onthoudt de laatst geziene MIDI-waarde + 1, zodat alleen een nieuw bericht de box zet. Bij velocity (0 na noot uit) wisselt een bit per bericht
  (`nvel`, bit 7), anders deed een pad dat altijd even hard slaat niets. De MCU houdt daarvoor per kanaal
  velocity en polyfone aftertouch per noot, kanaal-aftertouch en program change bij (≈ 4 kB).
- **Instructie:** `[op][dst u16][toestand u16?][ingangen u16...][imm u8?][ruwe bytes]`; DaisySP: ruwe bytes `[adres u24][buffer-id?]`;
  `buffer`: `[id][adres u24][grootte u24]`. Lengte per type in `DIREK_ILEN` (≤ 255).
- **Waar code voor de firmware hoort:** zo hoog mogelijk in deze lijst, zodat een nieuw bord alleen een `board.json` en een kleine `main.cpp` is.
  1. `core/`: alles zonder hardware, voor elke MCU (`Host`, `FlashStore`, `Updater`).
  2. `targets/daisy/platform/`: alles wat op elke Daisy hetzelfde is, en werkt met de **gewone** libDaisy. `DaisyApp.h` is de hele firmware (opstarten, audio, USB, hoofdlus) en
     `firmware.mk` de hele Makefile; de losse headers zijn ook zonder te gebruiken.
  3. `targets/daisy/boards/<bord>/`: wat alleen dit bord heeft (codecs, MIDI-pinnen, versienummer).
  4. De libDaisy-fork: alleen wat in libDaisy zelf moet veranderen (TDM op de SAI, de omzetting van samples) en de codecs van de DXC Mother. Iets wat de losse Seed ook nodig heeft hoort
     daar niet, want die bouwt met de gewone libDaisy.
- **GPIO:** de kern raakt geen hardware aan maar praat met `direk::GpioPort` (`setGpio`); op een Daisy is dat `targets/daisy/platform/DaisyGpio.h`. De firmware houdt pinnen die hij zelf gebruikt apart
  (`reserve`) en meldt de vrije in `PONG`, zodat de editor bij de box kan zeggen wat niet kan; `validate()` controleert het nog een keer. Het programma zegt welke pinnen het gebruikt en hoe:
  bij `install()` gaat dat als geheel naar `setup()`, in de hoofdlus, en alleen als het anders is dan ervoor. Een pin die niet meer gebruikt wordt gaat terug naar een ingang zonder pull.
- **Het bord** (`board.json`, zie `BORDEN.md`): kanalen, pinnen en namen staan op een plek. De firmware kent ze bij het compileren (`board.h`), dus dat kost niets, en stuurt de tekst op verzoek
  (`BOARD`); de app gebruikt altijd wat het apparaat stuurt (`web/src/core/board.ts`). Er is een bord tegelijk: zonder apparaat kiest de gebruiker of het patchbestand het, en rekent de
  app de vrije pinnen uit de beschrijving (`freePins`), zodat een pin die niet kan ook dan een fout geeft; met een apparaat telt wat `PONG` meldt. Een audiokanaal dat er niet is wijst `decode()` naar een lege plek achter de andere, zodat het
  draaiende programma er niet naar hoeft te kijken. Zo'n kanaal is stil en geen fout, want de rest van een patch voor een ander bord blijft dan bruikbaar; een pin die niet kan
  blijft een fout, want die kan hardware beschadigen.
- **Frames:** `COBS(cmd | payload | crc8) 0x00`, CRC-8 poly 0x07, little-endian, payload ≤ 200 bytes.
- **Opnieuw sturen:** noemt STATS (1x per seconde) een andere programmalengte dan de editor stuurde, dan is de MCU herstart of ging er een
  frame verloren, en stuurt de editor RESET en alles opnieuw. Pas bij twee keer op rij sinds de laatste wijziging: een enkele STATS kan van
  vlak voor die wijziging zijn, en een onnodige RESET zet alle toestand terug (een sequencer begint dan hoorbaar opnieuw).
- **Versie:** verhoog `protocol_version` bij **elke** wijziging aan berichten, bytecode, PONG/STATS of het opslagbeeld, en beschrijf het in de
  versiegeschiedenis in `README.md` (sectie Protocol). Editor en firmware moeten dezelfde versie hebben; een opgeslagen beeld van een
  andere versie wordt bij het opstarten geweigerd.
- **Firmware bijwerken** (`core/Update.h`, `web/src/firmware.ts`): `UPDATE` valt buiten de protocolversie en mag niet veranderen. Het beeld komt eerst heel in
  het grote geheugen en gaat pas na CRC32 en bord naar de flash. Sector 0 wordt als eerste gewist en als laatste geschreven, zodat een afgebroken
  update geen half programma achterlaat dat de bootloader toch start. De firmware zit in de pagina, niet los op internet: zo werkt het
  offline en passen pagina en firmware altijd bij elkaar (GitHub laat een pagina een release-bestand ook niet ophalen).
  De app biedt alleen een hogere versie aan, dus CI eist een hoger nummer als het beeld anders is dan dat op de website (`tools/check_firmware.py`). Dat kan omdat dezelfde bron
  byte voor byte hetzelfde beeld geeft; zet daarom geen datum of tijd (`__DATE__`) in de firmware.
- **Limieten** (`limits` in `nodes.json`): 4096 cellen waarvan 2048 boxcellen, programma 16384 bytes, meta 24576 bytes (posities en mc-tabel
  tot byte 8192, daarna de complete patch), 16 buffers.

## 6. Tests (moeten allemaal slagen voor een commit)

```sh
python3 test/test_daisy.py        # kern tegen float-referenties, protocol, hot-patch, opslaan, dump/adopt (g++ voor de PC)
python3 test/test_if.py           # de if-box: overslaan, vasthouden, nesten, validatie, blok == per sample
python3 test/test_daisysp.py      # DaisySP-nodes, geheugenindeling, validatie, geheugenbudget op de Seed (DaisySP + arm-none-eabi-g++)
python3 test/test_examples.py     # de voorbeeldpatches: compileren voor hun bord, draaien in de kern, en elke node komt erin voor (DaisySP, g++ voor de PC)
python3 test/test_patchstore.py   # de complete patch in de meta
python3 test/test_link.py         # de seriele verbinding: alleen een leesfout (poort weg) stopt de leesthread
python3 test/test_subfiles.py     # projectmappen en modules als bestand
python3 test/test_patchfile.py    # het bestandsformaat (.direk): heen en terug, fouten, en het omzetten van .pd en .json
python3 test/test_boxtext.py      # de tekst in een box: expressies, meerdere regels, [naam code]
python3 test/test_usb_audio.py    # USB-audio: descriptors, ringen en klokregeling in nagebootste tijd (g++ voor de PC)
python3 test/test_firmware_version.py   # de controle op een vergeten firmwareversie
python3 test/test_web.py          # de webpagina: compiler gelijk aan die in Python, bewerken, en bedienen in een browser
```

`test_web.py` heeft Node en Chrome (of Edge) nodig, en een keer `npm ci --ignore-scripts` in `web/`. `tools/record.py` neemt op wat de Python-compiler doet in de andere
suites en in willekeurige patches, boxteksten en berichten; `web/test/compare.ts` doet dezelfde aanroepen in TypeScript. Verandert er iets aan de
compiler, boxtekst, het bestandsformaat of protocol, dan moet dat dus in `editor/` en in `web/src/core` gebeuren.
De Python-compiler blijft daarvoor bestaan: hij is los van de webpagina geschreven, dus een fout in een van beide valt op, en de tests van de kern gebruiken hem.
Het bewerken test `web/test/edit.ts` zonder Python: elke handeling met de uitkomst erbij, en willekeurige reeksen. Na elke stap moet de patch heel zijn (compileren, opslaan en
terughalen geeft hetzelfde), en na boxen in of uit een module moet hij hetzelfde blijven rekenen.
De pagina (`web/src/main.ts`, gebouwd door `tools/build_web.py`) stuurt bij bedienen alleen de cellen die veranderen (`Device.turn`), bij
bewerken wat er aan het programma verandert, en RESET alleen als de patch op het scherm die op de Daisy vervangt. SAVE volgt na 10 seconden rust,
of met de knop als "Vanzelf bewaren" uit staat; van de meta gaan alleen de stukken mee die veranderd zijn (`web/src/session.ts`). Het
stilstaande deel tekent een eigen thread in tegels (`view/paint.ts`), zodat schuiven en zoomen er niet op wachten; wat je bewerkt werkt de
pagina zelf meteen bij in die tegels.

De voorbeelden (`examples/*.direk`) zijn gewone patches: maak of wijzig ze in de app. De bestandsnaam geeft de volgorde en de naam in het menu
(`NN Naam`, of `Seed N Naam` en `DXC N Naam` voor een enkel bord; het bord staat ook in het bestand). `tools/build_web.py` zet ze in de pagina.
Een nieuwe node moet in minstens een voorbeeld zitten, anders faalt `test_examples.py`.

GitHub draait ze ook, bij elke pull request en op `main` (`.github/workflows/ci.yml`), samen met de firmware van elk bord (`seed` op de gewone
libDaisy, `dxc-mother` op de fork), of de versie daarvan verhoogd is, en een controle of alle gegenereerde bestanden bijgewerkt zijn. `test_web.py compiler` en `test_web.py pagina` draaien elk de helft.

DaisySP staat in `$DAISYSP_DIR` of in `third_party/` (submodule). Zonder `arm-none-eabi-g++` slaat de geheugentest zichzelf over; draai hem
dan ergens waar hij wel is voordat een wijziging aan geheugen of limieten wordt samengevoegd.

## 7. Afspraken

- Commentaar, meldingen en documentatie in het Nederlands; commitberichten in het Engels.
- C++14, geen exceptions of RTTI in `core/`; de kern compileert zonder waarschuwingen met `-Wall -Wextra`.
- Een wijziging aan het geheugen, de limieten of het protocol werkt ook `core/README.md`, `README.md` en dit document bij.
