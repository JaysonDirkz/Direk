# Direk core: integratie

De graph uit de node-editor draait hier als **float-graph per sample** (graph-snelheid = samplerate): `z` is een sample vertraging,
`phasor`/`lfo` rekenen in Hz van het audiosignaal. Je krijgt **audio-ingangen en -uitgangen** (`audio.in`, `audio.out`; standaard 10 en 10, hooguit 31 en 31),
**MIDI in/uit met learn**, de pinnen van je bord als je die aansluit, en de editor uit `web/`.

De bibliotheek is los van libDaisy: een `.h`/`.cpp` plus een gegenereerde `direk_types.h`, geen heap, geen exceptions, C++14.

## Toevoegen aan je eigen project
1. Voeg Direk toe aan je project (bijv. als git-submodule) en verwijs naar `core/`.
2. Makefile (libDaisy-stijl):
   ```make
   CPP_SOURCES += Direk/core/Engine.cpp
   C_INCLUDES  += -IDirek/core
   ```
3. In je code:
   ```cpp
   #include "Engine.h"
   direk::Engine graph;

   // eenmalig
   graph.init(hw.AudioSampleRate());
   graph.setWriter(MijnUsbWrite);        // bool(const uint8_t*, size_t, void*): true = in de verzendbuffer, false = bezig
   graph.setSaver(MijnOpslaan);          // optioneel: bool(const uint8_t* blob, size_t, void*), bijv. QSPI-flash; met een derde
                                         // argument (int(void*): 0 bezig, 1 klaar, -1 mislukt) in stappen vanuit poll()
   graph.setProfiler(MijnTimerAanUit);   // optioneel, voor 'cpu per box' in de editor: void(bool) zet een timer aan/uit die
                                         // graph.profileSample() ~20000x/s aanroept, met een hogere interruptprioriteit dan de audio
                                         // (zie targets/daisy/boards/dxc-mother/main.cpp: TIM5 op 19997 Hz)
   graph.setOverloadModes(true);         // optioneel: de editor kiest wat jouw audio-callback bij overbelasting doet;
                                         // lees het met graph.overloadMode() (0 of 1; direk::Host doet het al, zie stap 4)
   graph.setAudioModes(rates, n, 8, 128, 48000, 48);   // optioneel: de editor kiest samplerate en blokgrootte uit deze; vraag dan in de
                                         // hoofdlus graph.takeAudio(&rate, &blok) en zet je codec om (direk::Host vraagt het voor je)
   graph.setUsbAudio(true);              // optioneel: usb.in en usb.out; process() krijgt dan 18 in- en uitgangen (kAllIn/kAllOut): 10..17 zijn
                                         // de USB-kanalen, nullptr = dat kanaal is er niet. usbIn()/usbOut(): de gekozen verdeling; takeAudio
                                         // meldt ook als die verandert (dus samen met setAudioModes)
   graph.setGpio(&mijnPinnen);           // optioneel: digital.in/out en analog.in/out, een direk::GpioPort (zie "GPIO"); voor deserialize()
   graph.deserialize(blob, len);         // optioneel: de bewaarde graph terugladen, voor de audio start

   // audio-callback (interrupt): 10 ingangen en 10 uitgangen, elk n samples; nullptr = stilte / overslaan
   graph.process(in10, out10, n);        // met een vierde argument, span: n samples voor de tijd van span samples (lagere samplerate,
                                         // zelfde toonhoogte en tempo; direk::Host gebruikt het niet)

   // hoofdlus
   graph.feed(byte);                     // alles wat uit USB/UART van de editor komt
   graph.midiIn(status, d1, d2);         // MIDI die jij ontvangt (of graph.midiIn(bytes, n) voor een ruwe UART-stroom)
   uint8_t m[3]; while (graph.midiOut(m)) { /* stuur m (status, d1, d2) naar je MIDI-uitgang */ }
   uint8_t sx[direk::Engine::kSysexMax]; size_t n;
   while ((n = graph.sysexOut(sx, sizeof sx)) > 0) { /* stuur sx[0..n) (F0 ... F7) */ }
   graph.poll(System::GetNow());         // waarden, dump, opslaan en statistieken naar de editor
   ```
   `targets/daisy/boards/seed/` is een volledig voorbeeld (USB-CDC, UART-MIDI, USB-audio, bewaren, bijwerken, codec op kanaal 0/1);
   de aansluitingen staan in `targets/daisy/platform/DaisyApp.h`.

4. Of laat het werk rond de graph over aan `core/Host.h` (alleen een header, zonder libDaisy of HAL, dus ook voor andere MCU's).
   Je levert alleen de aansluitingen: een klok, en kleine klassen voor je MIDI-poort (`direk::MidiPort`: ruwe bytes lezen, ruimte, schrijven,
   flush) en je flash (`direk::Flash`: lezen, sector wissen, schrijven).
   ```cpp
   #include "Host.h"
   direk::Engine graph;
   direk::HostBuffers bufs;                              // ring en zendbuffers van de editor; mag in trager geheugen
   direk::Host host(graph, bufs);                         // audio + MIDI per blok, overbelastingsmodi, cpu-meting, editorring, hoofdlus
   MijnFlash flash;                                   // : direk::Flash
   static uint8_t sector[4096];                       // alleen voor de hoofdlus; mag in de SDRAM
   direk::FlashStore<4096> store(flash, 0, sector);      // sectorgrootte, offset (op een sectorgrens); twee vakken van kSlot bytes

   graph.init(sr); host.setWriter(MijnUsbWrite);      // verzamelt berichten; de bytes blijven geldig tot de volgende geslaagde aanroep
   host.setRxHold(MijnUsbHold);                       // optioneel: de pc laten wachten als de ontvangstring bijna vol is
   host.setClock(MijnTeller, tikkenPerUs);            // vrijlopende teller; zet ook de overbelastingsmodi aan
   host.setMidi(&mijnPoort);                          // optioneel: MIDI in voor en uit na elk blok, in de audio-callback
   host.setAudioModes(ZetAudio, rates, n, 8, 128, 48000, 48);   // optioneel: samplerate en blokgrootte uit de editor; ZetAudio(rate, blok) stopt
                                                      // de audio, zet de codec om, roept host.setAudio(rate, blok) aan en start weer
   host.setUsbAudio(true);                            // optioneel: 8 kanalen USB-audio, 18 in- en uitgangen voor host.audio (zie graph.setUsbAudio);
                                                      // op een Daisy doet targets/daisy/platform/DaisyUsb.h de geluidskaart (direk::DaisyUsb::kAudio)
   store.begin(graph);                                // SAVE aansluiten en de bewaarde patch laden, voor de audio start

   audio-callback:      host.audio(in10, out10, n);
   USB-ontvangst (ISR): host.rx(buf, n);
   hoofdlus:            host.loop(nuInMs);            // feed + poll
   ```
   Met MIDI per blok loopt MIDI in de maat door, ook als de hoofdlus stilstaat (flash schrijven, overbelasting). Je MIDI-poort mag dan
   niet blokkerend versturen (bijv. de bytes in de UART-FIFO zetten in `flush()`). Op een Daisy: `targets/daisy/platform/DaisyMidiUart.h`
   (gewone libDaisy; start de ontvangst zelf opnieuw na een ontvangstfout, bijv. een kabel in- of uitpluggen).

   Host meet zelf alleen `process()`. Het werk eromheen (samples omzetten in de audiodriver, MIDI) moet ook in het blok passen: meld aan
   het eind van elke audio-interrupt de volledige duur met `host.audioIrq(tikken)`, dan telt het mee in het cpu-percentage en de
   overbelasting. Anders kan een patch net te zwaar zijn zonder dat Host ingrijpt, en dan krijgt de editor geen antwoord meer. Op een
   Daisy: `direk::DaisyAudioTime::begin(host, Ticks)` uit `targets/daisy/platform/DaisyAudioTime.h` (alleen bij `BOOT_SRAM`).
   De hoofdlus houdt altijd 2% van de tijd: vlak onder de 100% slaat Host daarvoor af en toe een blok over. `host.setWriter()` verstuurt
   de berichten per ronde in een keer, zodat de editor ook dan vlot antwoord krijgt. Zonder `setRxHold()` vallen bytes weg als de
   ontvangstring (4 kB) volloopt; op een Daisy: `direk::daisyUsbHold` uit `targets/daisy/platform/DaisyUsbFlow.h`.

   `FlashStore` bewaart in twee vakken, elk met een kop (volgnummer, lengte, CRC32): opslaan gaat in het andere vak en de kop komt als
   laatste, dus valt de stroom weg tijdens een SAVE, dan laadt de vorige patch. Alleen sectoren die anders zijn worden gewist en
   geschreven, en een beeld dat gelijk is aan het bewaarde schrijft niets. Het gaat in stappen (per `poll()` hooguit een sector wissen
   of schrijven), zodat de editor tussendoor zijn meters en waarden krijgt.
   Getest op de PC (`test_host`, `test_flashstore`, ook stroomuitval en een beschadigd vak) en in `targets/daisy/boards/dxc-mother`
   op de Daisy.

Threads: `process()` mag in de audio-interrupt, `feed`, `poll` en `serialize` in je hoofdlus. `midiIn`, `midiOut` en `sysexOut` horen bij elkaar:
allemaal in de hoofdlus, of allemaal in de audio-callback (`midiIn` voor `process()`, de andere erna; zo doet `direk::Host` het). Een nieuw programma wordt in de ongebruikte
buffer opgebouwd en tussen twee audioblokken omgezet; cellen schrijven (sliders, constanten) gebeurt direct. Een patch kost dus geen stilte en de toestand (fases, filters) blijft behouden.
Een ander aantal kanalen? Beschrijf je bord in een `board.json` (zie [BORDEN.md](../BORDEN.md)), draai `python3 tools/gen_board.py pad/naar/board.json`, en bouw met `-DDIREK_BOARD` en de map van
`board.h` in je include-pad. Met `graph.setBoard(direk::board::kJson, sizeof direk::board::kJson - 1)` ziet de app welk bord het is, met de namen van je kanalen en pinnen. Alleen het aantal
kiezen kan ook: `-DDIREK_NADC=4 -DDIREK_NDAC=2` (voor alle bestanden gelijk).

## GPIO
`digital.in`, `digital.out`, `analog.in` en `analog.out` werken als je een `direk::GpioPort` meegeeft met `graph.setGpio()`; zonder meldt de firmware die nodes niet en weigert de editor ze.
Op een Daisy Seed staat hij klaar in `targets/daisy/platform/DaisyGpio.h` (gewone libDaisy; `DaisyApp.h` sluit hem aan):
```cpp
static direk::DaisyGpio gpio;
gpio.reserve(13); gpio.reserve(14);      // pinnen die je firmware zelf gebruikt: de editor biedt ze dan niet aan
graph.setGpio(&gpio);                    // voor graph.deserialize()
```
Voor een ander bord maak je zelf een `GpioPort`: welke pinnen vrij zijn, `setup()` (in de hoofdlus, als een patch andere pinnen gebruikt dan de vorige) en vier korte functies die in de
audio-interrupt draaien, een keer per tick, dus zonder te wachten. Analoog is 0..1.

## MIDI
Jij biedt MIDI aan en krijgt MIDI terug; de bibliotheek raakt geen hardware aan.

| node | doet |
|---|---|
| `midi.cc ch cc` | laatste waarde van controller `cc` op kanaal `ch` (1..16), 0..1 |
| `midi.note ch` | het laatste notenbericht, letterlijk: gate (1 = note-on, 0 = note-off), nootnummer 0..127, vel 0..1; elk bericht een eigen tick |
| `midi.keys gate pitch vel` | keyboard achter `midi.note`: gate zolang er een toets vast is, en noot en vel van de laatste (losgelaten: de vorige) |
| `midi.bend ch` | pitch bend -1..1 |
| `midi.ccout v ch cc` | stuurt een controller (v*127) zodra de waarde, het kanaal of het nummer verandert |
| `midi.noteout note gate ch vel` | gate > 0: note-on, anders note-off, met noot, vel en kanaal zoals ze binnenkomen; bij elke verandering |
| `midi.clock div` | MIDI-clock in, vier uitgangen: een puls per `div` clocks (24 per kwartnoot), run, start en continue |
| `midi.sysexoutbuf naam [flank\|steeds\|verandering]` | stuurt buffer `naam` als sysex (F0 ... F7, elk element een byte 0..127, tot de eerste negatieve waarde): bij de stijgende flank van gate, of steeds zolang gate > 0. Modus verandering: de eerste helft van de buffer is het bericht, de tweede helft de kopie van het laatst verstuurde; een keer per blok (laatste sample) versturen als een byte veranderde. Haal de berichten op met `sysexOut()`; een bericht wacht in de box tot het helemaal in de wachtrij past (1 kB) |
| `midi.sysexout("abc", , 65, )` | sysex met vaste tekst/bytes en ingangen (elke lege plek), verstuurd als een byte verandert (een keer per blok vergeleken). In de editor: een eigen buffer met `midi.sysexoutbuf ... verandering`; de writes op een vaste plek kosten per blok maar een schrijfactie |
| `midi.in` | ruwe MIDI-ingang met vier uitgangen: `status` (128..239), `d1`, `d2` en `nieuw` (1 in het sample waarin het bericht binnenkomt). Elk kanaalbericht krijgt een eigen sample, ook als er meer in een blok binnenkomen (ring van 63 berichten; wat er niet in past valt weg). Bijv. `midi.in` -> `== 176` op uitgang 1 voor CC's op kanaal 1 |
| `mtof note` | nootnummer naar Hz |

**Learn:** selecteer een midi-box in de editor, druk op **L** en beweeg een regelaar of speel een noot: de editor vult kanaal (en bij `midi.cc`/`midi.ccout` het cc-nummer) in en past de graph meteen aan.
De box knippert zolang learn loopt (nog eens L of Esc stopt) en toont daarna het kanaal en nummer.
De bibliotheek vangt het eerstvolgende controller-/noot-/bend-bericht op uit wat jij met `midiIn` aanbiedt en meldt het als `LEARNED`. Voor `midi.nrpn`/`midi.nrpnout` wacht hij in plaats daarvan op een NRPN (CC 6, 38, 96 of 97 terwijl er met CC 99/98 een NRPN gekozen is).
`midiIn` neemt kanaalberichten (0x80..0xEF), clock, start, stop, continue en song position aan; het laatste (behalve clock) bericht gaat met `ACTIVITY` mee naar de editor, die het bovenin toont,
net als het laatste bericht dat de patch naar `midiOut()` stuurde.

## DaisySP-nodes
De objecten uit [DaisySP](https://github.com/electro-smith/DaisySP) (Electrosmith) zijn nodes; hun namen beginnen met `dsy.`:
oscillatoren (`dsy.osc`, `dsy.fm2`, `dsy.varshape`, `dsy.zosc`, ...), envelopes (`dsy.adsr`, `dsy.adenv`), drums (`dsy.bassdrum`,
`dsy.snare`, `dsy.hihat`, ...), effecten (`dsy.chorus`, `dsy.flanger`, `dsy.phaser`, `dsy.pitchshift`, `dsy.overdrive`, ...),
filters (`dsy.svf` met vijf uitgangen, `dsy.ladder`, `dsy.onepole`, `dsy.soap`), ruis, physical modeling (`dsy.string`, `dsy.modal`,
`dsy.stringvoice`, `dsy.resonator`), `dsy.delay`, `dsy.looper` en `dsy.granular` (die laatste twee op een `buffer`). De oude namen
zonder `dsy.` werken nog bij het laden, zodat oude patches blijven werken. De volledige lijst met ingangen staat in [NODES.md](../NODES.md#daisysp).

Aanzetten in je firmware (zonder deze stappen meldt de firmware de nodes niet en weigert de editor ze):
```make
CPP_SOURCES += Direk/core/EngineDaisySP.cpp
C_DEFS      += -DDIREK_DTCM                          # voorbereid programma in het DTCM (scheelt 88 kB SRAM)
C_DEFS      += -DDIREK_DAISYSP -DDIREK_POOL_SDRAM   # optioneel: -DDIREK_POOL_FAST_BYTES=... -DDIREK_POOL_BIG_BYTES=...
DAISYSP_DIR ?= pad/naar/DaisySP          # libDaisy-stijl; bouw DaisySP eerst (make in DAISYSP_DIR)
C_INCLUDES  += -I$(DAISYSP_DIR)/Source
LIBDIR      += -L$(DAISYSP_DIR)/build
LIBS        += -ldaisysp
APP_TYPE     = BOOT_SRAM                 # de code past niet meer in de interne flash, zie hieronder
LDSCRIPT     = Direk/targets/daisy/platform/STM32H750IB_sram_bss.lds
```
`targets/daisy/platform/firmware.mk` doet dit allemaal al (`USE_DAISYSP = 0` zet het uit).

- **DaisySP-versie:** het liefst de branch `fast` van [onze fork](https://github.com/JaysonDirkz/DaisySP/tree/fast): hetzelfde geluid voor veel minder cpu (`snare` 18 keer).
  De **master** van Electro-Smith werkt ook. De laatste tag (v1.0.0) is te oud: daar ontbreekt `LadderFilter`
  en neemt `PitchShifter::Process` een `float&`. Bouw DaisySP na het bijwerken opnieuw (`make` in `DAISYSP_DIR`).
- **Bootloader:** met de DaisySP-nodes is de code ca. 160 kB (zonder ca. 97 kB), meer dan de 128 kB interne flash. De firmware draait daarom
  via de [Daisy-bootloader](https://github.com/electro-smith/libDaisy/blob/master/doc/md/_a7_Getting-Started-Daisy-Bootloader.md) uit het SRAM
  (`APP_TYPE = BOOT_SRAM`, uit de originele libDaisy): flash eenmalig de bootloader met `make program-boot`, daarna je firmware met
  `make program-dfu` (de bootloader staat bij het opstarten even open voor DFU). `make program` (ST-Link naar de interne flash) werkt dan niet.
- **Linkerscript:** libDaisy's eigen `STM32H750IB_sram.lds` zet `.bss` in het DTCM (128 kB), maar de statische data van een firmware met
  Direk is groter (`sizeof(direk::Engine)` ca. 19 kB, het snelle deel van de pool 56 kB, ...). `targets/daisy/platform/STM32H750IB_sram_bss.lds` is dezelfde kopie met `.bss` in het SRAM (480 kB, waarvan de code ook een deel gebruikt).
  Het voorbeeld komt met `-DDIREK_DTCM` (voorbereid programma in het DTCM) uit op ca. 435 kB SRAM (91%); zonder past het niet.
- **QSPI:** de bootloader zet je programma vanaf `0x90040000`; de eerste 256 kB van de QSPI laat hij vrij. `direk::FlashStore` op offset 0
  (twee vakken van 60 kB) past daar.

Hoe het werkt:
- **Een geheugenpool voor alles**, ingedeeld door de editor: de cellen (in- en uitgangen van de boxes, parameters, constanten, toestand), de DaisySP-objecten en de buffers.
  De MCU meldt in PONG hoe groot de pool is en hoeveel bytes elk DaisySP-object op deze firmware inneemt (`sizeof`); de editor kiest het adres van elk object en elke
  buffer en zet het in de instructie. De MCU deelt zelf niets uit en heeft geen allocator of heap: hij controleert alleen de indeling (binnen de pool, uitgelijnd,
  niets overlapt; anders `BAD_ADDR` en blijft het oude programma). Past iets niet, dan meldt de editor dat bij de box, voordat er iets verstuurd wordt.
- De pool heeft twee stukken: **snel** (intern RAM, `DIREK_POOL_FAST_BYTES`, standaard 56 kB, begint met de 4096 cellen = 16 kB) voor kleine objecten (tot 4 kB: oscillatoren,
  filters, envelopes, drums, ...) en **groot** (`DIREK_POOL_BIG_BYTES`) voor grote objecten en buffers; is het ene vol, dan kiest de editor het andere. Met `-DDIREK_POOL_SDRAM`
  staat het grote stuk in de SDRAM en krijgt het standaard **alles van de 64 MB SDRAM van de Seed** op `DIREK_SDRAM_RESERVE` na (4 MB voor je eigen `DSY_SDRAM_BSS`) = 60 MB.
  Eigen geheugen: `graph.setPool(fast, n, big, m)` (voor de eerste commit). Ter indicatie (Cortex-M7): een `delay` kost 384 kB, `pitchshift` 128 kB, `phaser` 75 kB,
  `chorus` 19 kB, `string`/`stringvoice` 5 kB, een `osc` 72 bytes.
- Een object houdt zijn plek en toestand zolang het in het programma blijft (zelfde type, adres en buffer). Patchen houdt dus fase, filter en delay-inhoud vast,
  en een nieuwe box begint schoon (`Init` in de hoofdlus, voor de wissel). Er valt geen audio weg. Omdat het oude programma doorloopt tot de wissel, geeft de editor
  geheugen dat vrijkomt pas bij de volgende compilatie weer uit: een object vervangen kost even ruimte voor oud en nieuw samen.
- De statusregel van de editor toont het gebruik (`geheugen 1.2 / 60 MB`); dat rekent de editor zelf uit, want hij maakt de indeling.
- Setters (`SetFreq`, `SetRes`, ...) worden alleen aangeroepen als hun ingang verandert; trigger-ingangen reageren op de stijgende flank.
- Geen heap en geen statische constructors: objecten worden met placement-new in de pool gebouwd (de SDRAM is pas na `hw.Init()` bruikbaar).
- Aanname: `process()` draait in de audio-interrupt op dezelfde kern als de hoofdlus (zoals op de Daisy), zodat het geheugen van een oud object na de wissel vrij is.
- `dsy.looper naam` en `dsy.granular naam` werken op een buffer uit `buffer naam grootte`; een looper wist zijn buffer als hij (opnieuw) start.
- Rekentijd: elk object kost wat het in DaisySP kost (per sample). Het zwaarst zijn `modal`, `resonator` en `snare`, vooral als hun instellingen per sample bewegen; objecten in de SDRAM zijn iets trager dan in het interne RAM. Meet `process()` en houd de cpu-meter in de editor in de gaten.

## Meer nodes, buffers en meters
- **Signaal/besturing:** `noise` (ruis -1..1), `sah ctrl sig` (sample and hold: bij `ctrl` niet 0 volgt hij `sig`), `counter inc min max reset` (telt `inc` per sample en geeft meteen de nieuwe stand; begint op `min`, `max` exclusief, begint dan weer bij `min`; `reset` > 0 zet hem op `min`),
  `posdelta in min max` / `negdelta in min max` (verschil met de vorige waarde; een negatief (posdelta) of positief (negdelta) verschil telt om het bereik heen, handig voor fases).
- **Systeemconstanten:** `samplerate`, `blocksize` (grootte van het laatste blok dat `process()` kreeg, = samples per tick) en `uptime` (samples sinds het opstarten, telt door tot 16777215 en begint dan opnieuw vanwege de float-precisie). `ticks2samps` en `samps2ticks` rekenen tussen ticks (block-rate samples, een tick = een blok) en samples.
- **Omrekenen:** `s2ms`, `ms2s`, `ms2hz`, `hz2ms`, `s2hz`, `hz2s` (delen door 0 geeft 0).
- **Buffers:** `buffer naam grootte` declareert een buffer (bijv. `buffer loop 48000`), `write naam [modus]` (inputs `index`, `waarde`; uitgang = grootte) en `read naam [modus]` (input `index`), `bus.read naam [modus] n` leest n indexen tegelijk.
  Modus voor een index buiten de buffer: `clip` (vastzetten, standaard), `wrap` (omlopen), `fold` (heen en weer) of `zero` (niet schrijven / 0 lezen). De index wordt naar beneden afgerond.
  Een buffer houdt zijn inhoud bij patchen zolang zijn naam en grootte gelijk blijven; een nieuwe of van grootte veranderde buffer begint leeg. Na een herstart zijn buffers leeg.
  Buffers staan in de geheugenpool (meestal het grote stuk), op de plek die de editor kiest. Zonder SDRAM is het grote stuk 4 MB en past het niet in het interne RAM:
  zet het in de SDRAM met `C_DEFS += -DDIREK_POOL_SDRAM` in je Makefile (let op: libDaisy's Makefile leest `C_DEFS`, niet `CPP_DEFS`), of geef eigen geheugen met
  `graph.setPool(...)`. Laad je de graph uit de Daisy terug in de editor, dan komen buffers met hun naam terug als de editor de patch in de Daisy bewaard had;
  anders als `b0`, `b1`, ... en `bus.read` als losse `read`-boxes.
- **Meters in de editor:** de bibliotheek meldt 20 keer per seconde de piek van alle 10 ingangen en uitgangen, het aantal MIDI-berichten in/uit en het laatst ontvangen en verzonden MIDI-bericht; de editor toont dat bovenin, samen met samplerate, blokgrootte en cpu%.
  Voor het cpu-percentage meet jij de duur van een blok (`process()` en het werk eromheen) en zet je `graph.stats.max_load_us` (zie het voorbeeld); zonder meting toont de editor `cpu ?`.

## Limieten (shared/nodes.json, sectie `daisy`)
4096 cellen waarvan 2048 boxcellen (celadressen zijn `u16`), programma 16384 bytes (twee keer: de programmawissel), meta 24576 bytes (posities en mc-tabel tot byte 8192,
daarna de complete patch van de editor), 16-bit offsets in het protocol. De kern zelf (`sizeof(direk::Engine)`) is ca. 19 kB, plus 56 kB voor het snelle deel van de pool, 88 kB voor het voorbereide programma (twee keer; met `-DDIREK_DTCM` in het DTCM), 32 kB voor de ontvangen bytecode en 24 kB meta (die twee met `-DDIREK_POOL_SDRAM` in de SDRAM). Die laatste drie staan statisch in `Engine.cpp`: een `Engine` per firmware.
Opslagbeeld: hooguit `direk::kBlobMax` (ca. 57 kB), meestal een paar kB: het programma, alleen de cellen die de editor beheert (een bitmap
van 512 bytes en hun waarden; toestand begint na een herstart op 0) en de meta tot de laatste gebruikte byte. De kern bouwt het in de SDRAM
op, in `blobBuffer()`, die `direk::FlashStore` ook gebruikt om te laden (geen extra kopie in het RAM). Een beeld van een oudere versie wordt
bij het opstarten geweigerd: de Daisy start dan een keer leeg.
Alle waarden zijn float32; delen door 0 geeft 0, `%` is `fmodf`, bit-nodes werken op het gehele deel (naar beneden afgerond).

## Wat getest is en wat niet
Getest op de PC (`python3 test/test_daisy.py`): de bibliotheek zelf, tegen de echte Python-compiler en het protocol, inclusief elke node tegen een float-referentie.
DaisySP (`python3 test/test_daisysp.py`, met DaisySP in `$DAISYSP_DIR` of in `third_party/`): elke DaisySP-node draait met echte DaisySP-code (eindig, maakt geluid),
`osc`/`delay`/`adsr`/`svf`/`metro` tegen een referentie, toestand behouden bij patchen, nieuwe objecten starten opnieuw, een volle pool (de editor weigert, oud programma blijft) en geen lek bij vervangen, de controle van de indeling op de MCU, looper/granular op buffers,
bewaren + herstarten, terughalen uit de MCU (ook met de complete patch), en of het geheugen op een Daisy Seed past (compileren met `arm-none-eabi-g++`).
Gelinkt met libDaisy en arm-none-eabi-gcc: `targets/daisy/boards/seed` en `dxc-mother`.
Op de Daisy (2026-12-29, beide borden op dezelfde Seed): geluid op beide kanalen van de Seed-codec bij 16, 32, 48 en 96 kHz en blokken van 8 t/m 128 (uitgang met een kabel naar de ingang: ruis en vervorming
-75 dB of beter), USB-audio 4x4 beide kanten op, en patches bewaren met een herstart erna. Op de Seed-firmware ook MIDI in en uit (2058 berichten heen en terug, niets kwijt) en bijwerken over USB (nieuwere versie, terug, en een
beeld voor een ander bord wordt geweigerd).
**Niet getest:** de GPIO (`DaisyGpio.h`) met iets op de pinnen, en de Seed 1.1 en Seed3 (getest is de Seed met de AK4556).
