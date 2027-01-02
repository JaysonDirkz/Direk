# Direk: metingen en onderzoek

Waarom de regels in `DESIGN.md` zijn zoals ze zijn: wat er gemeten en geprobeerd is, ook wat niet hielp. Dit is een logboek: de getallen horen bij de versie
van toen, en wat nu geldt staat in `DESIGN.md`. Een nieuwe meting komt hierbij; volgt er een regel uit, dan komt die in `DESIGN.md`.

"Sectie 4" en andere verwijzingen naar secties gaan over `DESIGN.md`.

## Snelle DaisySP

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
- **`osc` met een bewegende instelling, en de plek van de code (2027-01-02):** de patch van de gebruiker (13x `osc` in een FM-keten, 3 drums) mat per bouw 558 tot 608 us, ook als er aan die
  boxen niets veranderd was. Uitgezocht op de nieuwe Daisy (`dxc-mother`, 48 kHz, blok 48, `max_load_us`, mediaan van 4 of 5 STATS) met beelden die alleen in het linkerscript verschillen:
  code 4..28 bytes schuiven gaf 560..563, data 1 of 2 kB schuiven 560..561, maar de DaisySP-bibliotheek 2, 4 of 6 kB schuiven ten opzichte van de kern 587, 576 en 582. Bijna alles zat in de
  oscillatorketen: via `blockRun` liep elke sample door drie losse stukken code. Of het de instructiecache of de sprongvoorspelling is, is niet gemeten. `osc` heeft nu een eigen lus, met de
  sinus uit de header van de fork erin. Laagste en hoogste over vier indelingen (gewone bouw, en de bibliotheek 0, 2 en 6 kB verschoven):

  | vorm | patch van de gebruiker | SRAM (bytes) |
  |---|--:|--:|
  | `blockRun` (firmware 14) | 561..593 | 410636 |
  | eigen lus voor `osc` | 524..545 | 411004 |
  | eigen lus voor alle DaisySP-boxen | 529..540 | 422628 |
  | eigen lus voor `osc`, met de sinus erin (gekozen, firmware 16) | 486..487 | 411532 |

  Firmware 14 tegen dezelfde code met deze lus: 16x `osc` vast 283,5 -> 237, `freq` per sample 439 -> 333, `amp` per sample 414,5 -> 315. De voorbeelden: 8 us erbij (06) tot 6 us eraf (11). Het geluid is bit voor bit gelijk.
- **Herstel van `varshape` en `oscbank` (2027-01-01):** `dxc-mother` 11 tegen 12 op dezelfde Daisy, 48 kHz, blok 48, `max_load_us`: mediaan (laagste-hoogste) van 6 STATS,
  2 s na het laden. `oscbank` op 100 Hz terwijl een lfo `a1` beweegt: 12800 Hz met 11, 99,97 Hz met 12. `varshape` met om de seconde NaN op `syncfreq`: 12 loopt door en
  speelt ertussen weer 440 Hz; met 11 niet geprobeerd, want die loopt dan vast.

  | patch | 11 | 12 |
  |---|--:|--:|
  | 16x `varshape`, vast | 291 (291-291) | 291 (290-291) |
  | 16x `varshape`, `syncfreq` per sample | 507 (507-508) | 519 (519-521) |
  | 16x `oscbank`, vast | 270 (270-271) | 268 (268-268) |
  | 16x `oscbank`, `freq` per sample | 887 (886-888) | 877,5 (876-878) |
  | 16x `oscbank`, `a1` per sample | 819 (819-819) | 847 (846-848) |
  | 05 Oscillatoren | 254 (254-255) | 252 (252-255) |
  | 06 Meerstemmig | 459 (458-462) | 459 (458-459) |
  | 10 Filters | 256 (256-257) | 256 (256-257) |

  Geen te late blokken. `syncfreq` per sample kost dus ~7,5 cycli per sample per box extra. Bij `a1` per sample speelt 11 door de fout een andere toon dan 12, dus die twee
  zijn niet goed te vergelijken; waar het verschil vandaan komt is niet uitgezocht.

## Voorbereid programma

- **Voorbereid programma (`decode()`):** per instructie `[extra?][toestand?][kop][dst][ob][ingangen...]`, `w` wijst naar de kop. Ingangen staan
  op `w[3+k]` (sinds protocol 18; ervoor `w[2+k]`), toestand op `w[-1]`, extra (imm-bytes of DaisySP-object) op `w[-2]` (met extra is er altijd een toestandsplek). Zo vindt
  elk type alles op een vaste afstand, zonder `DIREK_NIN`/`DIREK_NSTATE` op te zoeken; de kop bevat de stap naar de volgende kop. `validate()`
  telt na dat het in `kDecWords` past. Gemeten op de Daisy (480 MHz, `targets/daisy/boards/dxc-mother/bench`), in cycli per
  instructie per sample, voor en na deze indeling: `+` 27,5 -> 20,5; `phasor` 68 -> 58; DaisySP `ladder` 729 -> 690; patch.json 31 -> 27.
  Een grote `switch` tegenover computed goto scheelde in een prototype niets (13,2 tegen 12,9): wat per sample overblijft is de
  pointer per ingang (ook voor een constante) en de sprong. Blokuitvoering (een box rekent een heel blok) kwam in hetzelfde prototype op
  4,5 cycli voor `+` en 28 voor `phasor`; een `ladder` kost in DaisySP zelf al ~580.

## Blokuitvoering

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

## Delay in een lus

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

## Plek van de code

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

## Een blokkernel voor alle typen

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

## Control-rate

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

## Geheugen verplaatst

- **Firmware 7 tegen 9 van de `dxc-mother` (2026-12-31):** bytecode en sectorbuffers in de SDRAM, buffers van USB en editor in RAM_D2, libDaisy met `-O2`.
  SRAM 487232 -> 408148 bytes (gcc 10.2.1). Gemeten op de Daisy, 48 kHz, blok 48, mediaan van `max_load_us` over 20 s (een blok duurt 1000 us):

  | voorbeeld | 7 | 9 |
  |---|--:|--:|
  | 04 Synth | 155 | 164,5 |
  | 06 Meerstemmig | 459 | 469 |
  | 07 Drums en sequencer | 201 | 210 |
  | 09 Effecten | 338,5 | 345 |
  | 10 Filters | 256 | 266 |
  | 12 Snaren en ruis | 256,5 | 251 |

  Geen te late blokken, ook niet in 30 minuten of bij 16 t/m 96 kHz met blok 8, 48 en 128 (hoogstens 70 %). Opslaan, 200 patchwissels, MIDI en USB-audio
  (digitaal heen en terug) gingen goed. De `seed` is niet getest.
- **Waar de vertraging zat (2027-01-01):** zelfde opstelling (gcc 10.2.1, 48 kHz, blok 48), gelijke knopstanden, per patch 3 s wachten en dan 20 keer STATS.
  Mediaan van `max_load_us`, tussen haakjes laagste en hoogste. 7 is aan het eind nog eens gemeten, met byte voor byte hetzelfde beeld.
  ff5b6d9 (firmware 8) = bytecode in de SDRAM; 3f6d88d = ook libDaisy met `-O2`; 9 = 9664dc5; 10 = 4511785; 10 + `-O3` = 10 met `audio.cpp` echt met `-O3`.

  | patch | 7 | 7 opnieuw | ff5b6d9 | 3f6d88d | 9 | 10 | 10 + `-O3` |
  |---|--:|--:|--:|--:|--:|--:|--:|
  | 04 Synth | 155 (155-157) | 155 (154-157) | 155 (155-157) | 165 (165-166) | 165 (164-166) | 166 (165-167) | 155 (155-157) |
  | 06 Meerstemmig | 459 (458-460) | 459 (458-461) | 461 (460-463) | 469 (468-470) | 470 (469-471) | 469 (468-471) | 459,5 (459-462) |
  | 07 Drums en sequencer | 202 (198-203) | 202 (200-203) | 200 (197-201) | 209,5 (207-212) | 210 (208-212) | 210 (206-211) | 200 (198-201) |
  | 09 Effecten | 339 (337-342) | 339 (336-343) | 339 (337-343) | 346 (344-349) | 345,5 (343-348) | 345 (344-347) | 337,5 (335-340) |
  | 10 Filters | 256 (255-257) | 256 (255-257) | 256 (255-257) | 266 (265-267) | 265,5 (265-266) | 266 (266-268) | 256 (255-258) |
  | 12 Snaren en ruis | 257 (255-258) | 256,5 (255-259) | 253 (252-256) | 251 (250-253) | 251 (250-253) | 252 (251-255) | 241 (240-244) |
  | patch van de gebruiker (704 bytes) | 580,5 (577-608) | 579 (578-598) | 582 (579-595) | 585 (585-588) | 580 (578-582) | 581 (579-583) | 572 (570-575) |
  | SRAM (bytes) | 487232 | 487232 | 453424 | 440572 | 408148 | 408228 | 410396 |

  Geen te late blokken. De vertraging komt erbij met `-O2` en is weg als alleen `audio.cpp` `-O3` krijgt (2168 bytes SRAM). In firmware 10 had dat al zo moeten zijn,
  maar `make libs` bouwde `build/audio.o`, terwijl libDaisy v9 `build/src/hid/audio.o` gebruikt: er zat een `-O2`-versie in. Hersteld in firmware 11 (`seed`: 6), met een
  controle in `make libs`. De imm-bytes in `dec_` (ook nieuw in 10) maken hooguit 1,5 us verschil. Waarom 12 en de patch van de gebruiker met `-O3` sneller zijn
  dan in 7 is niet uitgezocht. Met 10 gingen 50 patchwissels, opslaan en herstarten goed. Firmware 11 is op het versienummer na
  byte voor byte gelijk aan 10 + `-O3`.
- **`seed` 6 en `dxc-mother` 11 op de Daisy (2027-01-01):** dezelfde Seed (AK4556), met kabels van de twee uitgangen van de Seed-codec naar zijn ingangen en een draad van D13 naar D14.
  `max_load_us` van de `seed` op 48 kHz, blok 48, mediaan (laagste-hoogste) van 10 STATS: 04 Synth 121 (121-123), 06 Meerstemmig 440 (439-442), 07 Drums en sequencer 163 (162-164),
  09 Effecten 299 (298-301), 10 Filters 223 (222-223), 12 Snaren en ruis 204 (203-205), patch van de gebruiker 565 (565-566). Geen te late blokken, 50 patchwissels goed.
  MIDI over de draad: 4548 berichten (cc en noten, 100 t/m 500 per seconde, ook met sysex ertussen), alle 4548 terug, en steeds de laatste 1000 van een reeks precies gelijk.
  Audio over de kabels: een toon van 0,5 per kanaal, kanalen niet verwisseld, geen te late blokken bij 16 t/m 96 kHz met blok 8, 48 en 128. Ruis en vervorming samen, in dB
  onder de toon (de slechtste en de beste van beide kanalen en alle blokken):

  | | 16 kHz | 32 kHz | 48 kHz | 96 kHz |
  |---|--:|--:|--:|--:|
  | `seed` 6 | 62 - 68 | 69 - 78 | 73 - 78 | 68 - 77 |
  | `dxc-mother` 11 | 60 - 72 | 68 - 81 | 74 - 82 | 67 - 77 |

  Beide borden geven dus ongeveer hetzelfde. Op 2026-12-29 was het 75 of beter; waarom het nu op sommige plekken lager is, is niet uitgezocht, en hoe er toen precies gemeten is staat er niet bij.

## USB-klok

USB loopt op HSI48, de interne oscillator van de chip. Die verschilt per exemplaar, en tot `dxc-mother` 13 en `seed` 8 stelde de firmware hem niet bij.
Gemeten op 2027-01-02 met `tools/listen.py kabel` (digitale kopie via `usb.out`, 9250 pakketten van 1 ms) en een ST-Link:

- Een nieuwe Seed (`336C36613333`) liep 0,49% te snel (CRS-teller, 219 tot 245 van 48000), terwijl USB 0,25% toestaat. De chip gaf elke ms een pakket af, maar
  de pc miste er een deel van. Een andere Seed verloor met dezelfde firmware, kabel en aansluiting niets; zijn afwijking is niet gemeten.

| | verloren pakketten, per opname |
|---|--:|
| zonder bijstelling, om en om met de volgende rij | 1168 en 40 |
| CRS tijdelijk aan via de ST-Link | 0 en 0 |
| `dxc-mother` 13, CRS aan in de firmware | 0 en 0 |
| `dxc-mother` 14 (13 met het herstel van `varshape` en `oscbank`) | 0 en 0 |

Met CRS blijft de afwijking onder 0,03%. `seed` 8 en 9 zijn gebouwd, niet op een Daisy getest.

## Foute bits op de ingangen van de Mother

- **Firmware 18 tegen 19 van de `dxc-mother` (2027-01-02).** Op `audio.in` 2 t/m 9 kwamen losse foute samples binnen, ongeveer een per seconde over de 8 ingangen samen: steeds
  een bit die 0 was in plaats van 1. Geteld op de Daisy: sprongen boven 0,02 (een foute sample telt meestal als 2), met een toon van 100 Hz op de uitgangen. Opzettelijke tikken telden allemaal mee.

  | stand | 18 | 19 |
  |---|--:|--:|
  | 48 kHz, direct na het opstarten | 0 | 0 |
  | 48 kHz, na een andere samplerate of blokgrootte en terug | 6 tot 16 per 5 s | 0 in 42 s |
  | 96 kHz | 8 tot 16 per 5 s | 0 in 42 s |

  Er waren twee oorzaken, allebei in de libDaisy-fork. De golfvormen komen van de chip zelf: hij las zijn pinnen 400.000 keer, gevouwen op een frame.
  - Een SAI die uit en weer aan gaat houdt zijn klokdelers vast. MCLK kwam daarna 20 ns na de dalende flank van SCK op, en na het opstarten 39 ns. De ADC's schuiven hun data mee, tot op het
    moment van inlezen. De registers van de chip en de codecs waren in beide standen gelijk, en een reset van de ADC's hielp niet. Nu reset `StopDmaTransfer()` het SAI-blok.
  - Op 96 kHz is er hoe dan ook weinig ruimte: de ADC's laten een bit al een paar ns voor die flank los, ook tussen twee enen. Met snellere flanken op SCK gaat het goed.

  `make` linkt niet opnieuw als alleen de library anders is: gooi na een wijziging in libDaisy `build/main.elf` weg, anders meet je het oude beeld.

## Proef: NaN en oneindig niet onthouden

- **Kosten per sample (2027-01-01):** `dxc-mother`, 48 kHz, blok 48, `max_load_us`, mediaan van 6 STATS. `DIREK_GUARD` in `core/Finite.h` (zoals in commit d363748): 0 = geen controle, 1 = naar 0, 2 = `phasor`,
  `lfo` en `slide` houden hun vorige waarde (`z`, draad met blokvertraging en `delay`: altijd 0). Cycli: extra per sample per box tegenover 0.

  | patch | firmware 12 | 0 | 1 | 2 | cycli 1 | cycli 2 |
  |---|--:|--:|--:|--:|--:|--:|
  | 64x `phasor`, vast | 238 | 238,5 | 244 | 308 | 0,9 | 10,9 |
  | 64x `phasor`, `freq` per sample | 253 | 253,5 | 260 | 325 | 1,0 | 11,2 |
  | 64x `slide` | 386 | 386 | 499 | 500 | 17,7 | 17,8 |
  | 64x `z` | 109 | 111 | 187,5 | 187 | 12,0 | 11,9 |
  | 16x `delay` met feedback | 203 | 203,5 | 224 | 224 | 12,8 | 12,8 |
  | 32x lus met `z` | 385 | 386 | 410 | 411 | 7,5 | 7,8 |
  | 32x lus met `z` en `phasor` | 509 | 509,5 | 601 | 605 | 28,6 | 29,8 |
  | patch van de gebruiker (704 bytes) | 571 | 573 | 575 | 577,5 | | |
  | 04 Synth | 155 | 157 | 154,5 | 155 | | |
  | 06 Meerstemmig | 459 | 460 | 461,5 | 460 | | |
  | 07 Drums en sequencer | 200 | 200,5 | 200,5 | 200,5 | | |
  | 09 Effecten | 337,5 | 338 | 337 | 338,5 | | |

  Geen te late blokken. SRAM: 410468 (0), 411580 (1) en 411484 (2) bytes. Firmware 12 en 0 rekenen hetzelfde; hun verschil (hooguit 2 us) is de ruis. De controle is nog niet
  op snelheid geschreven, en de andere boxen met een geheugen (`acc`, de meeste DaisySP-boxen) zitten niet in de proef.

- **Snellere controle (2027-01-01):** `DIREK_GUARD` is nu 0 of 1 (1 = `phasor`, `lfo` en `slide` houden hun vorige waarde, de rest 0). De blokkernels kijken eerst
  hun hele ingang na op de bits (`finiteAll`, 19 instructies per 4 samples) en draaien dan de lus zonder controle; `delay` kijkt achteraf na wat hij schreef als hij dat in dit blok
  niet terugleest. Het resultaat is dat van een controle per sample. SRAM op `dxc-mother`: 410684 (0) en 412284 (1) bytes.

  | patch | 0 | 1 | cycli nu | cycli eerst |
  |---|--:|--:|--:|--:|
  | 64x `phasor`, vast | 238,5 | 241 | 0,4 | 10,9 |
  | 64x `phasor`, `freq` per sample | 254,5 | 281 | 4,1 | 11,2 |
  | 64x `slide` | 386 | 450 | 10,0 | 17,8 |
  | 64x `z` | 111 | 126,5 | 2,4 | 11,9 |
  | 16x `delay` met feedback | 194 | 219 | 15,6 | 12,8 |
  | 32x lus met `z` | 386,5 | 390 | 1,1 | 7,8 |
  | 32x lus met `z` en `phasor` | 509 | 527,5 | 5,8 | 29,8 |
  | patch van de gebruiker (704 bytes) | 592 | 558 | | |
  | 04 Synth | 155 | 156 | | |
  | 06 Meerstemmig | 458,5 | 458 | | |
  | 07 Drums en sequencer | 200,5 | 200 | | |
  | 09 Effecten | 337,5 | 339 | | |

  Zelfde meting als hierboven; "eerst" is de kolom cycli 2 daarvan. Geen te late blokken. De patch van de gebruiker werd met controle juist sneller, en gaf zonder controle in
  twee bouwen 573 en 592 us: tussen twee bouwen verschilt die patch dus tot zo'n 35 us om een andere reden (vermoedelijk de plek van de code, niet uitgezocht). Aan die patch is de
  prijs van de controle dus niet af te lezen. `delay` won niets: de controle achteraf leest de lijn terug uit de SDRAM, en een write zet die niet in de cache (niet los gemeten).

- **`slide` zonder sprongen, `delay` eerst in intern geheugen (2027-01-02):** `slide` met vaste tijden heeft een eigen lus zonder sprongen; `delay` rekent een blok uit in intern geheugen,
  kijkt het daar na en schrijft het dan naar de lijn. Beide gelden ook zonder controle. Zelfde meting, geen te late blokken:

  | patch | firmware 12 | 0 | 1 | cycli 1 tegenover 0 | cycli 1 tegenover firmware 12 |
  |---|--:|--:|--:|--:|--:|
  | 64x `phasor`, vast | 238 | 238 | 240 | 0,3 | 0,3 |
  | 64x `phasor`, `freq` per sample | 253 | 254 | 282 | 4,4 | 4,5 |
  | 64x `slide` | 386 | 396 | 429 | 5,2 | 6,7 |
  | 64x `z` | 109 | 110 | 126,5 | 2,6 | 2,7 |
  | 16x `delay` met feedback | 203 | 165 | 176 | 6,9 | -16,9 |
  | 32x lus met `z` | 385 | 374,5 | 379 | 1,4 | -1,9 |
  | 32x lus met `z` en `phasor` | 509 | 510 | 528 | 5,6 | 5,9 |
  | patch van de gebruiker (704 bytes) | 571 | 576 | 607,5 | | |
  | 04 Synth | 155 | 155 | 158 | | |
  | 06 Meerstemmig | 459 | 460 | 458 | | |
  | 07 Drums en sequencer | 200 | 201 | 200,5 | | |
  | 09 Effecten | 337,5 | 335 | 336 | | |

  De patch van de gebruiker liep over de bouwen van deze proef uiteen van 558 tot 607,5 us, zonder verband met de controle; de oorzaak is niet uitgezocht.

- **Ook `acc` en de DaisySP-boxen (2027-01-02, met de eigen lus voor `osc`):** foute ingangen van een DaisySP-box tellen als 0; `acc` blijft staan. Op de branch `jayclaude/nan-boxen` is fout: NaN en
  oneindig. Op `jayclaude/nan-boxen-grens` ook alles vanaf 2^24 (16,7 miljoen), want een lus die ontploft komt daar eerst langs; die heeft ook grenzen voor de `decay` van `snare` (-2), `semitones`
  van `pitchshift` (72), `curve` van `adenv` (90) en een negatieve `freq` van `modal`, `stringvoice` en `resonator` (0). Gemeten met de tweede branch op `dxc-mother`, 48 kHz, blok 48,
  `max_load_us`, mediaan van 4 STATS, `DIREK_GUARD` 0 tegen 1. SRAM 411948 en 413900 bytes. `acc` is niet los gemeten.

  | patch | 0 | 1 |
  |---|--:|--:|
  | patch van de gebruiker (704 bytes) | 489 | 507 |
  | 16x `osc`, vast | 238 | 241 |
  | 16x `osc`, `freq` per sample | 333,5 | 346,5 |
  | 16x `dcblock` | 95 | 103 |
  | 16x `onepole` | 168 | 179 |
  | 16x `svf` | 263 | 275 |
  | 16x `svf`, `freq` per sample | 453 | 467,5 |
  | 16x `snare`, vast | 715 | 724,5 |
  | 06 Polyphony | 471 | 475,5 |
  | 09 Effects | 334 | 344,5 |
  | 11 Sampler | 241 | 253 |

  De andere voorbeelden: -0,5 tot +5 us. Zonder controle mislukken 36 van de 50 boxen in `test_bad_recover` (met alleen NaN en oneindig); met controle geen.
