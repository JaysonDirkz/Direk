# Nodes

Gegenereerd door `tools/gen_docs.py` uit `shared/nodes.json`; niet met de hand bewerken.

Typ de naam met eventuele argumenten in een box, bijvoorbeeld `clip 0 1` of `+ 3`. Argumenten staan tussen haakjes met hun
standaardwaarde; een ingang waar een draad op zit negeert zijn argument. Ingangen zonder argument staan op 0.

Nodes met *(editor)* bestaan alleen in de editor; de MCU ziet hun inhoud als gewone boxes.

| naam | ook | ingangen (argument = standaard) | beschrijving |
|---|---|---|---|
| `const` |  | waarde = 0.5 | vaste waarde; typ gewoon een getal in een box (bijv. 0.5) |
| `slider` |  | min = 0, max = 1, curve = 1 (vast), step = 0 (vast) | schuif met eigen grenzen: een constante die je met de muis instelt (de stand staat in zijn eigen cel). Derde argument: de kromme (slider 20 20000 3 is fijner in het laag), vierde: de stapgrootte (slider 0 10 1 0.5); allebei gelden met de muis en met MIDI. Ingang: met een draad is de slider een statusbalk: hij toont de waarde van het signaal in zijn bereik en is niet te bedienen; de uitgang geeft die waarde door |
| `num` | `number` | v, min = 0 (vast), max = 0 (vast) | getalbox: sleep verticaal over een cijfer om de waarde in te stellen: het cijfer bepaalt de stap (Shift = tien keer zo fijn), of kies hem en typ een getal + Enter. Met een draad op de ingang toont hij die waarde en is er niets in te vullen. Ingang: met een draad toont de getalbox die waarde en is hij niet te bedienen; de uitgang geeft hem door |
| `+` | `add` | a, b = 0 | a + b, verzadigend |
| `-` | `sub` | a, b = 0 | a - b, verzadigend |
| `*` | `mul` | a, b = 0 | a * b, verzadigend |
| `/` | `div` | a, b = 0 | a / b; delen door 0 geeft 0 |
| `%` | `mod` | a, b = 0 | rest van a / b (teken van a, zoals fmod); b = 0 geeft 0 |
| `neg` |  | a = 0 | -a |
| `abs` |  | a = 0 | absolute waarde |
| `==` | `eq` | a, b = 0 | a == b |
| `!=` | `ne` | a, b = 0 | a != b |
| `<` | `lt` | a, b = 0 | a < b |
| `>` | `gt` | a, b = 0 | a > b |
| `<=` | `le` | a, b = 0 | a <= b |
| `>=` | `ge` | a, b = 0 | a >= b |
| `&&` | `and` | a, b = 0 | a && b (ongelijk aan 0 is waar) |
| `||` | `or` | a, b = 0 | a || b |
| `!` | `not` | a = 0 | !a |
| `&` | `band` | a, b = 0 | a & b op de gehele delen |
| `|` | `bor` | a, b = 0 | a | b op de gehele delen |
| `^` | `xor` | a, b = 0 | a ^ b op de gehele delen |
| `~` | `bnot` | a = 0 | ~a op het gehele deel |
| `<<` | `shl` | a, b = 1 | gehele deel van a << b (b begrensd op 0..15) |
| `>>` | `shr` | a, b = 1 | gehele deel van a >> b (b begrensd op 0..15) |
| `?` |  | c, a = 1, b = 0 | c ? a : b: kiest een van twee waarden (in de notatie met haakjes: if(c, a, b)); een deel van de patch aan- en uitzetten doe je met de box if |
| `if` |  | aan (de voorwaarde), daarna de ingangen van de inhoud | if-box: de inhoud rekent alleen als de eerste ingang niet 0 is, anders kost hij geen cpu. Beslist een keer per tick (de voorwaarde is block-rate). Staat hij uit, dan houden de uitgangen hun laatste waarde (ook audio) en blijft de toestand erin bevroren; een dac erin zwijgt dan *(editor)* |
| `min` |  | a, b = 0 | kleinste van a en b |
| `max` |  | a, b = 0 | grootste van a en b |
| `clip` |  | in, lo = 0, hi = 0 | begrenst in tot lo..hi |
| `wrap` |  | in, lo = 0, hi = 1 | vouwt in modulo-gewijs naar lo..hi |
| `fold` |  | in, lo = 0, hi = 1 | spiegelt in heen en weer tussen lo en hi |
| `scale` |  | in, inlo = 0, inhi = 127, outlo = 0, outhi = 1 | schaalt in van inlo..inhi naar outlo..outhi (zonder begrenzing) |
| `slide` |  | in, up = 1, down = 1 | loopt naar in toe: omhoog met vertraging up, omlaag met vertraging down (1 = direct) |
| `z` |  | in | een sample vertraging (op block-rate: een tick); maakt feedback expliciet |
| `delta` |  | in | in minus de vorige waarde van in |
| `change` |  | in | +1 als in steeg, -1 als in daalde, anders 0 |
| `counter` |  | inc, min = 0, max = 16, reset | telt per sample inc op (op block-rate: per tick) en geeft meteen de nieuwe stand; begint op min, blijft binnen min..max (max exclusief) en begint dan opnieuw bij min; reset > 0 zet hem op min |
| `acc` |  | in, lo = 0, hi = 1 | telt in op bij de som (per sample, op block-rate per tick), begrensd op lo..hi |
| `latch` |  | in, trig | neemt in over bij een stijgende flank van trig, en houdt die vast |
| `phasor` |  | freq = 0, phase = 0, reset | ramp 0..1 met freq Hz, verschoven met phase; reset > 0 zet hem op 0 |
| `lfo` |  | freq = 1 | driehoek 0..1 met freq Hz |
| `sin` |  | phase = 0 | sinus van fase 0..1 (een periode), geeft -1..1 |
| `bus.==` |  | v | meerkanaals: kanaal k van de ingang == argument k geeft 0 of 1, bijv. bus.== 4 3 6 7 |
| `bus.join` |  |  | voegt n ingangen samen tot een draad (kanalen achter elkaar), bijv. bus.join 3 |
| `bus.split` |  | v | knipt een draad in stukken: argument = aantal kanalen per uitgang, de laatste uitgang krijgt de rest, bijv. bus.split 4 3 1 2 |
| `audio.in` |  | n = 0 (vast nummer) | audio-ingang n (0..9): het huidige sample, -1..1. 0 en 1 zijn van de codec op de Daisy Seed zelf en zijn AC-gekoppeld (geen gelijkspanning, dus geen CV): ook te schrijven als ac.in 1 en 2. 2..9 zijn DC-gekoppeld: ook dc.in 1..8 |
| `audio.out` |  | v, n = 0 (vast nummer) | v naar audio-uitgang n (0..9); geeft v door; bij twee op dezelfde uitgang wint de laatste. 0 en 1 zijn van de codec op de Daisy Seed zelf en zijn AC-gekoppeld (geen gelijkspanning, dus geen CV): ook te schrijven als ac.out 1 en 2. 2..9 zijn DC-gekoppeld: ook dc.out 1..8 |
| `bus.audio.in` |  |  | meerkanaals: audio-ingangen, argumenten = kanaalnummers, bijv. bus.audio.in 0 1 |
| `bus.audio.out` |  | v | meerkanaals: kanaal k van de ingang naar audio-uitgang argument k, bijv. bus.audio.out 0 1 |
| `midi.cc` |  | ch = 1, cc = 1 | MIDI controller cc op kanaal ch (1..16): laatste waarde, 0..1 (0 voor de eerste ontvangst) |
| `midi.note` | `midi.notein` | ch = 1 | note-on en note-off op kanaal ch, letterlijk: het laatste bericht, elk bericht in een eigen tick. Onthoudt geen ingedrukte noten; zet er midi.keys achter om op te spelen. Uitgangen: 1 `gate`: 1 na een note-on (ook met vel 0), 0 na een note-off; 2 `pitch`: nootnummer 0..127 van het laatste bericht; 3 `vel`: vel 0..1 van het laatste bericht (ook van een note-off) |
| `midi.keys` |  | gate, pitch, vel | keyboard: onthoudt welke toetsen ingedrukt zijn (hooguit 32) en geeft de laatste; laat je die los, dan de vorige met zijn eigen vel. Hoort achter midi.note. Uitgangen: 1 `gate`: 1 zolang er een toets ingedrukt is; 2 `pitch`: de laatst ingedrukte toets die nog vast is; blijft staan als alles los is; 3 `vel`: vel van die toets |
| `midi.bend` |  | ch = 1 | pitch bend op kanaal ch, -1..1 |
| `midi.ccout` |  | v, ch = 1, cc = 1 | stuurt controller cc (waarde v*127, 0..1) op kanaal ch als de waarde, het kanaal of het nummer verandert; geeft v door |
| `midi.noteout` |  | note, gate, ch = 1, vel = 1 | stuurt een noot, letterlijk: gate > 0 geeft een note-on, anders een note-off, met noot, vel en kanaal zoals ze binnenkomen. Verstuurt bij het laden en als een van de ingangen verandert. Geeft gate door |
| `mtof` |  | note = 0 | MIDI-nootnummer naar frequentie in Hz (69 = 440 Hz) |
| `noise` |  |  | ruisgenerator: een nieuwe willekeurige waarde -1..1 per sample |
| `sah` |  | ctrl, sig | sample and hold: zolang ctrl niet 0 is volgt de uitgang sig, bij ctrl 0 blijft de laatste waarde staan |
| `posdelta` |  | in, min = 0, max = 1 | verschil met de vorige waarde van in; een negatief verschil telt als positief verschil dat om min..max (max exclusief) heen loopt |
| `negdelta` |  | in, min = 0, max = 1 | verschil met de vorige waarde van in; een positief verschil telt als negatief verschil dat om min..max (max exclusief) heen loopt |
| `samplerate` |  |  | systeemconstante: de samplerate in Hz |
| `blocksize` |  |  | systeemconstante: het aantal samples per audioblok (instelbaar in het menu Device) |
| `uptime` |  |  | systeemconstante: samples sinds het opstarten (telt tot 16777215 en begint dan opnieuw, vanwege float-precisie) |
| `s2ms` |  | in = 0 | samples naar milliseconden |
| `ms2s` |  | in = 0 | milliseconden naar samples |
| `ms2hz` |  | in = 0 | periode in milliseconden naar frequentie in Hz (0 geeft 0) |
| `hz2ms` |  | in = 0 | frequentie in Hz naar periode in milliseconden (0 geeft 0) |
| `s2hz` |  | in = 0 | periode in samples naar frequentie in Hz (0 geeft 0) |
| `hz2s` |  | in = 0 | frequentie in Hz naar periode in samples (0 geeft 0) |
| `buffer` |  | grootte = 1000 (vast) | declareert een buffer: buffer naam grootte (in samples). De inhoud blijft staan zolang naam en grootte gelijk blijven; de uitgang is de grootte |
| `write` |  | index, waarde | schrijft waarde op plek index van de buffer; modus voor index buiten de buffer: clip (vastzetten), wrap (omlopen), fold (heen en weer) of zero (niet schrijven). Uitgang = grootte van de buffer. De naam mag ook die van een matrix zijn (knobs steps 4 2): dan is index het nummer van de cel, en schrijft hij alleen als index of waarde verandert (binnen min en max, bij toggles de dichtstbijzijnde stand); dat kan niet als er aan de matrix een draad op waarde of stand zit |
| `read` |  | index | leest de buffer op plek index (afgerond naar beneden); modus voor index buiten de buffer: clip, wrap, fold of zero (geeft 0). De naam mag ook die van een matrix zijn (knobs steps 4 2): dan is index het nummer van de cel |
| `bus.read` |  | index, n = 2 (vast) | meerkanaals read: leest n indexen (kanalen van de ingang) uit de buffer, bijv. bus.read loop wrap 4 |
| `lookup` |  | idx, w0 w1 ... (waarden) | vaste tabel: lookup 4 5 8 3 geeft bij idx 0 de 4, bij idx 1 de 5, enz. De waarden mogen ook parameters en rekenen zijn (vast bij het compileren); idx wordt naar beneden afgerond, buiten de tabel de eerste of laatste waarde *(editor)*. Uitgangen: 1 `waarde`: de waarde op plek idx; 2 `grootte`: het aantal waarden |
| `bank` |  | grootte = 8 (vast) | buffer met een ingang per plek: bank naam 8 maakt buffer naam van 8 plekken en schrijft elke sample ingang k op plek k. Lees hem met read naam (of bus.read, dsy.looper, ...); een aparte buffer met dezelfde naam mag niet *(editor)* |
| `module` | `p` |  | module: een groep boxes met eigen ingangen ([in 0], [in 1], ...) en uitgangen ([out 0], ...). De box toont alleen de naam; [module naam] maakt een lege, [naam code] een met de code als losse boxen, [naam] nog een box van een bestaande, [naam k=v ...] een met eigen waarden voor parameters (zoals [echo time_ms=6]). Ctrl+klik opent hem, Ctrl+E maakt er een van de selectie. De MCU ziet gewoon alle boxes erin *(editor)* |
| `inlet` |  |  | ingang van de module: [in 0], [in 1 naam]. Het nummer bepaalt de ingang van de modulebox (een gat of twee keer hetzelfde nummer is een fout; zonder nummer: het eerste vrije). Een naam is optioneel; in een loop-box geeft een ingang met dezelfde naam als een uitgang de waarde door aan de volgende kopie *(editor)* |
| `outlet` |  | v | uitgang van de module: [out 0], [out 1 naam]. Het nummer bepaalt de uitgang van de modulebox *(editor)* |
| `midi.in` | `midiin`, `midi.raw` |  | ruwe MIDI-ingang (block-rate): elk ontvangen kanaalbericht (alle soorten, alle kanalen) komt in een eigen tick binnen; meer berichten in een tick wachten op de volgende ticks (hooguit 64). MIDI-clock, start, stop en continue komen uit midi.clock. Uitgangen: 1 `status`: statusbyte van het laatste bericht (128..239: soort + kanaal, bijv. 176 = CC op kanaal 1); 2 `d1`: eerste databyte (0..127: nootnummer, cc-nummer, ...); 3 `d2`: tweede databyte (0..127: aanslag, cc-waarde, ...; 0 bij berichten met een databyte); 4 `nieuw`: 1 in het sample waarin een bericht binnenkomt, anders 0 |
| `midi.nrpn` |  | ch = 1, num = 0, bits = 14 | NRPN-parameter num op kanaal ch: laatste waarde, 0..1 (0 voor de eerste ontvangst). CC 99 en 98 kiezen de parameter, die blijft gekozen; daarna is CC 6 het grove en CC 38 het fijne deel, en CC 96/97 een stap omhoog/omlaag. Met 14 bits verandert de waarde pas bij CC 38 (nooit half bijgewerkt); gebruik bits 7 voor een zender zonder CC 38: dan bij CC 6. Onthoudt tot 256 verschillende parameters. |
| `midi.nrpnout` |  | v, ch = 1, num = 0, bits = 14 | stuurt NRPN num op kanaal ch als een van de ingangen verandert (CC 99/98 parameter, CC 6/38 waarde); geeft v door. Bij een volle MIDI-uitgang wacht hij tot er ruimte is (de groep wordt nooit half verstuurd). |
| `knob` | `potmeter`, `dial` | min = 0, max = 1, curve = 1 (vast), step = 0 (vast) | draaiknop (potmeter) met eigen grenzen: een constante die je instelt door verticaal over de knop te slepen (Shift = fijn); de kop verplaatst de box. Derde argument: de kromme (knob 20 20000 3 is fijner in het laag), vierde: de stapgrootte (knob 0 10 1 0.5); allebei gelden met de muis en met MIDI. Ingang: met een draad toont de knop de waarde van het signaal in zijn bereik en is hij niet te bedienen; de uitgang geeft die waarde door |
| `toggle` |  | in, index | schakelaar: een klik of een flank op de ingang zet hem aan (1) of uit (0); slepen verplaatst de box. toggle 5 10 wisselt tussen 5 en 10. Met drie of meer waarden (toggle 0 5 7) is het een schuifregelaar met die standen, en komt er een ingang index bij |
| `trigger` | `bang`, `button` | in | knop: een klik of een flank op de ingang geeft een puls van een tick (block-rate, ~1 ms; met een sample-rate ingang een sample); slepen verplaatst de box |
| `momentary` | `mom` | in | drukknop die aan is zolang je hem ingedrukt houdt, met de muis, met een geleerde noot of via de ingang; aan de linker- of bovenrand (of met Ctrl) versleep je de box |
| `meter` | `vu` | in | VU-meter: verticale balk met de piek van het signaal (valt in ongeveer 0,3 s terug); geen uitgang |
| `midi.sysexoutbuf` |  | gate | stuurt de buffer naam als sysex (F0 ... F7): elk element is een byte (afgerond, begrensd op 0..127), tot de eerste negatieve waarde of het eind van de buffer (hooguit 254 bytes). modus flank (standaard): als gate boven 0 komt; steeds: zolang gate boven 0 is; verandering: de eerste helft van de buffer is het bericht (negatief = 0), de tweede helft houdt hij als kopie van het laatst verstuurde bij, en hij verstuurt (zolang gate boven 0 is) als een byte verandert. Bij een volle MIDI-uitgang wacht hij tot het hele bericht past; geeft gate door. |
| `midi.sysexout` |  | "tekst", bytes en lege plekken (ingangen) door elkaar | stuurt sysex F0 ... F7 als een ingang verandert (en bij het laden): midi.sysexout("abc", , 65, ) geeft F0 'a' 'b' 'c' <in1> 65 <in2> F7. Tekst (ascii) en getallen staan vast, elke lege plek is een ingang; een ingang wordt een byte (afgerond, begrensd op 0..127). Hoogstens 254 bytes *(editor)* |
| `ticks2samps` | `tick2samps` | in | ticks (block-rate samples, een tick = een blok) naar samples |
| `samps2ticks` |  | in | samples naar ticks (block-rate samples, een tick = een blok) |
| `selector` |  | n = 2, kies, in1 t/m in n | laat de ingang door die de linker ingang (kies) aanwijst: 0 = ingang 1, 1 = ingang 2, ...; naar beneden afgerond, buiten het bereik is het stil. n is het aantal ingangen, 1 t/m 8, bijv. selector 4 |
| `gate` |  | n = 2, kies, in | stuurt het signaal naar de uitgang die de linker ingang (kies) aanwijst: 0 = uitgang 1, 1 = uitgang 2, ...; naar beneden afgerond; de andere uitgangen zijn 0. n is het aantal uitgangen, 1 t/m 8, bijv. gate 4. Uitgangen: uit1 t/m uit n |
| `sliders` |  | naam (woord, mag weg), row|col (woord, mag weg), row, col, waarde, index, rijen = 1 (vast), kolommen = 4 (vast), min = 0 (vast), max = 1 (vast), curve = 1 (vast), step = 0 (vast) | schuiven in rijen en kolommen: sliders 3 4 0 10 geeft 3 rijen en 4 kolommen met bereik 0 tot 10 (een getal: een rij van zoveel; hoogstens 64 cellen). Kies met row en col, of met index, een cel: de uitgang waarde geeft zijn stand. Een ingang zonder draad verandert niets: dan kies je de cel door hem aan te raken (muis of MIDI). Block-rate. Een woord vooraan is een naam (sliders steps 4 2): dan leest en schrijft [read steps] en [write steps] de cellen op index. row of col (sliders steps col 4 2) kiest hoe de cellen geteld worden: rij voor rij (standaard) of kolom voor kolom omlaag. Achter min en max mogen een kromme en een stapgrootte, zoals bij slider. Uitgangen: 1 `row`: de gekozen rij; 2 `col`: de gekozen kolom; 3 `waarde`: de stand van de gekozen schuif; 4 `index`: het nummer van de gekozen cel, vanaf 0, geteld zoals de box zegt (row of col) |
| `knobs` |  | naam (woord, mag weg), row|col (woord, mag weg), row, col, waarde, index, rijen = 1 (vast), kolommen = 4 (vast), min = 0 (vast), max = 1 (vast), curve = 1 (vast), step = 0 (vast) | draaiknoppen in rijen en kolommen: knobs 2 4 0 10 geeft 2 rijen en 4 kolommen met bereik 0 tot 10 (een getal: een rij van zoveel; hoogstens 64 cellen). Kies met row en col, of met index, een cel: de uitgang waarde geeft zijn stand. Een ingang zonder draad verandert niets: dan kies je de cel door hem aan te raken (muis of MIDI). Block-rate. Een woord vooraan is een naam (knobs steps 4 2): dan leest en schrijft [read steps] en [write steps] de cellen op index. row of col (knobs steps col 4 2) kiest hoe de cellen geteld worden: rij voor rij (standaard) of kolom voor kolom omlaag. Achter min en max mogen een kromme en een stapgrootte, zoals bij knob. Uitgangen: 1 `row`: de gekozen rij; 2 `col`: de gekozen kolom; 3 `waarde`: de stand van de gekozen knop; 4 `index`: het nummer van de gekozen cel, vanaf 0, geteld zoals de box zegt (row of col) |
| `nums` |  | naam (woord, mag weg), row|col (woord, mag weg), row, col, waarde, index, rijen = 1 (vast), kolommen = 4 (vast), min = 0 (vast), max = 0 (vast) | getalboxen in rijen en kolommen: nums 2 4 geeft 2 rijen en 4 kolommen, nums 2 4 0 127 met bereik 0 tot 127 (een getal: een rij van zoveel; hoogstens 64 cellen). Kies met row en col, of met index, een cel: de uitgang waarde geeft zijn stand. Een ingang zonder draad verandert niets: dan kies je de cel door hem aan te raken (muis of MIDI). Block-rate. Een woord vooraan is een naam (nums steps 4 2): dan leest en schrijft [read steps] en [write steps] de cellen op index. row of col (nums steps col 4 2) kiest hoe de cellen geteld worden: rij voor rij (standaard) of kolom voor kolom omlaag. Uitgangen: 1 `row`: de gekozen rij; 2 `col`: de gekozen kolom; 3 `waarde`: het gekozen getal; 4 `index`: het nummer van de gekozen cel, vanaf 0, geteld zoals de box zegt (row of col) |
| `toggles` |  | naam (woord, mag weg), row|col (woord, mag weg), row, col, waarde, index, stand, rijen = 1 (vast), kolommen = 4 (vast) | schakelaars in rijen en kolommen: toggles 4 16 geeft 4 rijen en 16 kolommen (een getal: een rij van zoveel; hoogstens 64 cellen). Getallen daarachter zijn de standen, voor elke cel dezelfde: toggles 4 2 10 20 30 (drie of meer: schuifregelaars, met een ingang stand). Kies met row en col, of met index, een cel: de uitgang waarde geeft zijn stand. Een ingang zonder draad verandert niets: dan kies je de cel door hem aan te raken (muis of MIDI). Block-rate. Een woord vooraan is een naam (toggles steps 4 2): dan leest en schrijft [read steps] en [write steps] de cellen op index. row of col (toggles steps col 4 2) kiest hoe de cellen geteld worden: rij voor rij (standaard) of kolom voor kolom omlaag. Uitgangen: 1 `row`: de gekozen rij; 2 `col`: de gekozen kolom; 3 `waarde`: 1 als de gekozen schakelaar aan staat, anders 0; met standen: de waarde van zijn stand; 4 `index`: het nummer van de gekozen cel, vanaf 0, geteld zoals de box zegt (row of col) |
| `triggers` |  | naam (woord, mag weg), row|col (woord, mag weg), row, col, waarde, index, rijen = 1 (vast), kolommen = 4 (vast) | drukknoppen in rijen en kolommen: triggers 4 4 geeft 4 rijen en 4 kolommen (een getal: een rij van zoveel; hoogstens 64 cellen). Kies met row en col, of met index, een cel: de uitgang waarde geeft zijn stand. Een ingang zonder draad verandert niets: dan kies je de cel door hem aan te raken (muis of MIDI). Block-rate. row of col vooraan (triggers col 4 4) kiest hoe de cellen geteld worden: rij voor rij (standaard) of kolom voor kolom omlaag. Uitgangen: 1 `row`: de gekozen rij; 2 `col`: de gekozen kolom; 3 `waarde`: een puls van een tick (1) als de gekozen knop ingedrukt wordt, anders 0; 4 `index`: het nummer van de gekozen cel, vanaf 0, geteld zoals de box zegt (row of col) |
| `momentaries` | `moms` | naam (woord, mag weg), row|col (woord, mag weg), row, col, waarde, index, rijen = 1 (vast), kolommen = 4 (vast) | drukknoppen in rijen en kolommen die aan zijn zolang je ze ingedrukt houdt (zoals momentary): momentaries 4 4 geeft 4 rijen en 4 kolommen (een getal: een rij van zoveel; hoogstens 64 cellen). Kies met row en col, of met index, een cel: de uitgang waarde geeft zijn stand. Een ingang zonder draad verandert niets: dan kies je de cel door hem in te drukken (muis of MIDI). Block-rate. Een woord vooraan is een naam (momentaries pads 4 4): dan leest [read pads] de cellen op index, ook als je er meer tegelijk indrukt. row of col (momentaries col 4 4) kiest hoe de cellen geteld worden: rij voor rij (standaard) of kolom voor kolom omlaag. Uitgangen: 1 `row`: de gekozen rij; 2 `col`: de gekozen kolom; 3 `waarde`: 1 zolang de gekozen knop ingedrukt is, anders 0; 4 `index`: het nummer van de gekozen cel, vanaf 0, geteld zoals de box zegt (row of col) |
| `midi.clock` |  | div = 1 | MIDI-clock in (block-rate): clock met deler, start, stop en continue; song position zet de plek waar continue verdergaat. Uitgangen: 1 `clock`: een tick 1 bij elke div-de clock, geteld vanaf start (de eerste clock na start geeft een puls); loopt ook door als er na stop nog clock binnenkomt; 2 `run`: 1 na start of continue, 0 na stop; 3 `start`: een tick 1 bij start (het tellen begint opnieuw); 4 `continue`: een tick 1 bij continue (het tellen gaat verder waar stop het liet, of op de plek van song position) |
| `usb.in` |  | n = 0 (vast nummer) | geluid van de computer, kanaal n (0..7), -1..1; kies eerst een indeling in het venster Daisy (USB-audio), anders 0 |
| `usb.out` |  | v, n = 0 (vast nummer) | v naar de computer, kanaal n (0..7); geeft v door; bij twee op hetzelfde kanaal wint de laatste; kies eerst een indeling in het venster Daisy (USB-audio) |
| `digital.in` | `gpio.in` | pin = 0 (vast nummer), pull = 1 (vast) | digitale pin P1..P15 (D0..D14) of P22..P37 (D15..D30) van de Daisy Seed lezen: 1 = hoog, 0 = laag. Achter de pin: up = pull-up (standaard; een knop naar massa geeft dan 0), down = pull-down, none = geen. Altijd block-rate, zonder ontdendering |
| `digital.out` | `gpio.out` | v, pin = 0 (vast nummer) | digitale pin P1..P15 (D0..D14) of P22..P37 (D15..D30) van de Daisy Seed zetten: hoog (3,3 V) als v groter dan 0 is, anders laag; geeft v door. Altijd block-rate |
| `analog.in` |  | n = 0 (vast nummer) | analoge ingang P22..P32 (A0..A10) of P35 (A11) van de Daisy Seed (de ADC van de chip, voor potmeters en CV): 0 V = 0, 3,3 V = 1. Altijd block-rate. Dezelfde pinnen als D15..D25 en D28 |
| `analog.out` |  | v, n = 0 (vast nummer) | analoge uitgang van de Daisy Seed (de DAC van de chip, 12 bit): 0..1 wordt 0..3,3 V; geeft v door. Alleen op P29 (D22, DAC OUT 2) en P30 (D23, DAC OUT 1). Altijd block-rate |

Alle waarden zijn float32; de graph draait per sample (samplerate, standaard 48 kHz), dus `z` is een sample vertraging en `phasor`/`lfo`/`sin` werken in Hz van het audiosignaal. Audio-ingangen `audio.in` en -uitgangen `audio.out` zijn -1..1. Waar = 1, onwaar = 0; elke waarde ongelijk aan 0 is waar. MIDI-kanalen zijn 1..16, de pitch van `midi.note` is een nootnummer (gebruik `mtof` voor Hz), `midi.cc` en de vel van `midi.note` zijn 0..1, `midi.bend` is -1..1.

## DaisySP

De objecten uit [DaisySP](https://github.com/electro-smith/DaisySP) van Electrosmith. Ze werken alleen met een firmware die met
`-DDIREK_DAISYSP` en `core/EngineDaisySP.cpp` gebouwd is (zie `core/README.md`); anders weigert de editor ze.
Er is geen vast aantal per type: elk object krijgt een plek in de geheugenpool van de MCU, die de editor indeelt (op de Daisy Seed standaard 60 MB SDRAM plus 48 kB intern RAM, gedeeld met cellen en buffers). Een trigger-ingang (`trig`, `sync`, `rec`, `clear`)
reageert op de stijgende flank (van 0 of minder naar meer dan 0); een `gate` telt zolang hij meer dan 0 is. Frequenties zijn in Hz, tijden van envelopes in seconden.
Hun namen beginnen altijd met `dsy.` (bijv. `dsy.ladder`, `dsy.looper`). De oude namen zonder `dsy.` (bijv. `ladder`) werken nog bij het laden en typen, zodat oude patches blijven werken, maar staan niet in de keuzelijst; de box krijgt dan de `dsy.`-naam. DaisySP's `Phasor` en `WhiteNoise` zijn er al als `phasor` en `noise`; `FIR` (een tabel coefficienten) ontbreekt. De LGPL-objecten (`ReverbSc`, `MoogLadder`, ...) staan in een aparte repository (DaisySP-LGPL) en zitten er niet in.

### Oscillatoren

| naam | ook | ingangen (argument = standaard) | beschrijving |
|---|---|---|---|
| `dsy.osc` | `dsy.oscillator` | freq = 440, amp = 1, wave = 0, pw = 0.5, sync | oscillator met acht golfvormen (de polyblep-vormen zijn bandbegrensd) (DaisySP Oscillator) |
| `dsy.fm2` |  | freq = 440, ratio = 2, index = 1 | FM met twee operators (een sinus moduleert een sinus) (DaisySP Fm2) |
| `dsy.formantosc` |  | freq = 220, formant = 880, phase = 0 | formant-oscillator (plaits) (DaisySP FormantOscillator) |
| `dsy.harmosc` |  | freq = 220, first = 1, a1, a2, a3, a4, a5, a6, a7, a8 | additieve oscillator: acht sinussen op veelvouden van freq (DaisySP HarmonicOscillator<8>) |
| `dsy.oscbank` |  | freq = 110, gain = 1, a0, a1, a2, a3, a4, a5, a6 | string-machine-achtige bank van zeven zaag- en blokgolven in octaven (DaisySP OscillatorBank) |
| `dsy.varsaw` |  | freq = 220, pw = 0, shape = 0 | zaagtand met variabele vorm (plaits) (DaisySP VariableSawOscillator) |
| `dsy.varshape` |  | freq = 220, pw = 0.5, shape = 0, syncfreq = 440, sync = 0 | oscillator die continu van zaag via driehoek naar blok gaat, met hard sync (plaits) (DaisySP VariableShapeOscillator) |
| `dsy.vosim` |  | freq = 110, form1 = 1000, form2 = 2000, shape = 0 | VOSIM-formantoscillator (plaits) (DaisySP VosimOscillator) |
| `dsy.zosc` |  | freq = 110, formant = 440, shape = 0.5, mode = 0 | Z-oscillator: formant met een sync-achtige klank (plaits) (DaisySP ZOscillator) |
| `dsy.grainlet` |  | freq = 220, formant = 1000, shape = 0.5, bleed = 0.5 | grainlet-oscillator (plaits) (DaisySP GrainletOscillator) |

### Envelopes en besturing

| naam | ook | ingangen (argument = standaard) | beschrijving |
|---|---|---|---|
| `dsy.adsr` |  | gate, attack = 0.1, decay = 0.1, sustain = 0.7, release = 0.3 | ADSR-envelope (DaisySP Adsr) |
| `dsy.adenv` |  | trig, attack = 0.01, decay = 0.5, curve = 0, min = 0, max = 1 | attack/decay-envelope (DaisySP AdEnv) |
| `dsy.metro` |  | freq = 2 | metronoom: geeft regelmatig een tik (DaisySP Metro) |
| `dsy.maytrig` |  | gate, prob = 0.5 | kanstrigger: bij elke stijgende flank wordt (met kans prob) besloten of deze gate/trigger doorkomt (DaisySP Maytrig) |
| `dsy.samplehold` |  | trig, in, mode = 0 | sample and hold / track and hold (DaisySP SampleHold) |
| `dsy.smoothrand` |  | freq = 1 | vloeiend willekeurig signaal (DaisySP SmoothRandomGenerator) |

### Drums

| naam | ook | ingangen (argument = standaard) | beschrijving |
|---|---|---|---|
| `dsy.bassdrum` |  | trig, freq = 60, tone = 0.5, decay = 0.5, accent = 0.8, attackfm = 0.5, selffm = 0.5, sustain | analoge (808-achtige) basdrum (DaisySP AnalogBassDrum) |
| `dsy.snare` |  | trig, freq = 200, tone = 0.5, decay = 0.5, accent = 0.8, snappy = 0.5, sustain | analoge (808-achtige) snaredrum (DaisySP AnalogSnareDrum) |
| `dsy.synthbd` |  | trig, freq = 60, tone = 0.5, decay = 0.5, accent = 0.8, dirt = 0, fmamount = 0.5, fmdecay = 0.5, sustain | synthetische basdrum (DaisySP SyntheticBassDrum) |
| `dsy.synthsd` |  | trig, freq = 200, fmamount = 0.5, decay = 0.5, accent = 0.8, snappy = 0.5, sustain | synthetische snaredrum (DaisySP SyntheticSnareDrum) |
| `dsy.hihat` |  | trig, freq = 3000, tone = 0.5, decay = 0.2, accent = 0.8, noise = 0.8, sustain | hihat (blokgolf-ruis, 808-achtig) (DaisySP HiHat<SquareNoise, LinearVCA>) |
| `dsy.hihat.ring` |  | trig, freq = 3000, tone = 0.5, decay = 0.2, accent = 0.8, noise = 0.8, sustain | hihat met ringmodulatie-ruis (metaliger) (DaisySP HiHat<RingModNoise, SwingVCA>) |

### Effecten

| naam | ook | ingangen (argument = standaard) | beschrijving |
|---|---|---|---|
| `dsy.autowah` |  | in, wah = 0.5, level = 0.5, drywet = 100 | auto-wah (envelope-gestuurd filter) (DaisySP Autowah) |
| `dsy.chorus` |  | in, rate = 0.3, depth = 0.9, delay = 0.75, feedback = 0.2, spread = 0.5 | stereo-chorus (DaisySP Chorus). Uitgangen: 1 `l`: linkerkanaal; 2 `r`: rechterkanaal |
| `dsy.decimator` |  | in, down = 0.5, crush = 0.5, smooth = 0 | lo-fi: lagere samplerate en minder bits (DaisySP Decimator) |
| `dsy.flanger` |  | in, rate = 0.3, depth = 0.5, delay = 0.75, feedback = 0.2 | flanger (DaisySP Flanger) |
| `dsy.overdrive` |  | in, drive = 0.5 | overdrive / zachte vervorming (DaisySP Overdrive) |
| `dsy.phaser` |  | in, rate = 0.3, depth = 0.9, freq = 300, feedback = 0.2, poles = 4 | phaser (DaisySP Phaser) |
| `dsy.pitchshift` |  | in, semitones = 7, size = 16384, fun = 0 | toonhoogte verschuiven (delay-based) (DaisySP PitchShifter) |
| `dsy.srr` | `dsy.sampleratereducer` | in, freq = 0.5 | samplerate verlagen (zonder interpolatie) (DaisySP SampleRateReducer) |
| `dsy.tremolo` |  | in, freq = 5, depth = 1, wave = 0 | tremolo (DaisySP Tremolo) |
| `dsy.wavefolder` |  | in, gain = 1, offset = 0 | wavefolder (DaisySP Wavefolder) |
| `dsy.xfade` | `dsy.crossfade` | a, b, pos = 0.5, curve = 0 | crossfade tussen twee signalen (DaisySP CrossFade) |
| `dsy.limiter` |  | in, pregain = 1 | limiter (piekvolger, houdt het signaal binnen -1..1) (DaisySP Limiter) |

### Filters

| naam | ook | ingangen (argument = standaard) | beschrijving |
|---|---|---|---|
| `dsy.svf` |  | in, freq = 1000, res = 0.5, drive = 0.5 | state-variable filter met vijf uitgangen (DaisySP Svf). Uitgangen: 1 `low`: laagdoorlaat; 2 `high`: hoogdoorlaat; 3 `band`: banddoorlaat; 4 `notch`: bandstop; 5 `peak`: piek |
| `dsy.ladder` |  | in, freq = 1000, res = 0.4, mode = 0, drive = 0.5, pbg = 0.5 | ladderfilter (moog-achtig, 4 polen) (DaisySP LadderFilter) |
| `dsy.onepole` |  | in, freq = 1000, mode = 0 | eenpolig filter (6 dB/oct) (DaisySP OnePole) |
| `dsy.soap` |  | in, freq = 1000, bw = 100 | tweede-orde allpass-gebaseerd band-/stopfilter (DaisySP Soap). Uitgangen: 1 `bp`: banddoorlaat; 2 `br`: bandstop |
| `dsy.dcblock` |  | in | haalt gelijkspanning (dc) uit een signaal (DaisySP DcBlock) |

### Ruis

| naam | ook | ingangen (argument = standaard) | beschrijving |
|---|---|---|---|
| `dsy.clockednoise` |  | freq = 1000, sync | ruis die met een klok van waarde wisselt (sample and hold op ruis) (DaisySP ClockedNoise) |
| `dsy.dust` |  | density = 0.5 | willekeurige impulsen (DaisySP Dust) |
| `dsy.fractal` |  | freq = 10, color = 0.5 | fractale ruis (vijf octaven klokruis) (DaisySP FractalRandomGenerator<ClockedNoise, 5>) |
| `dsy.particle` |  | freq = 440, res = 0.9, randfreq = 1000, density = 0.5, gain = 1, spread = 1, sync | gefilterde stof-deeltjes (plaits) (DaisySP Particle). Uitgangen: 1 `out`: het gefilterde signaal; 2 `noise`: de ruwe ruis |

### Physical modeling

| naam | ook | ingangen (argument = standaard) | beschrijving |
|---|---|---|---|
| `dsy.string` |  | in, freq = 110, nonlin = 0, brightness = 0.5, damping = 0.5 | Karplus-Strong-snaar (heeft een excitatie aan de ingang nodig) (DaisySP String) |
| `dsy.drip` |  | trig, dettack = 0.01 | druppelgeluid (DaisySP Drip) |
| `dsy.modal` |  | trig, freq = 220, accent = 0.5, structure = 0.5, brightness = 0.5, damping = 0.5, sustain | modale stem (plaits): metaal, hout, glas (DaisySP ModalVoice). Uitgangen: 1 `out`: het signaal; 2 `aux`: de excitatie |
| `dsy.resonator` |  | in, freq = 220, structure = 0.5, brightness = 0.5, damping = 0.5, position = 0.5 | resonator met 24 modi (rings) (DaisySP Resonator) |
| `dsy.stringvoice` |  | trig, freq = 220, accent = 0.5, structure = 0.5, brightness = 0.5, damping = 0.5, sustain | snaarstem met eigen excitatie (plaits) (DaisySP StringVoice). Uitgangen: 1 `out`: het signaal; 2 `aux`: de excitatie |

### Delay, looper en samples

| naam | ook | ingangen (argument = standaard) | beschrijving |
|---|---|---|---|
| `dsy.delay` | `dsy.delayline` | in, time = 4800, feedback = 0 | delay tot 2 s bij 48 kHz (lineaire interpolatie; zelfde rekenregels als DaisySP DelayLine<float, 96000>). In een lus breekt hij die zelf: de echo komt precies time samples later, zonder extra sample, en de lus kan per blok rekenen |
| `dsy.looper` |  | naam (buffer), in, rec, mode = 0, reverse = 0, half = 0, clear | looper op een buffer: dsy.looper naam (maak de buffer met buffer naam grootte) (DaisySP Looper) |
| `dsy.granular` |  | naam (buffer), speed = 1, cents = 0, grain = 100 | granulaire speler van een buffer: dsy.granular naam (vul de buffer met write of dsy.looper) (DaisySP GranularPlayer) |
| `dsy.delay.rd` |  | time | intern (delay in een lus): het leesdeel van delay, zelfde object; delay.wr schrijft later in de sample (of het blok). Zo breekt de delay zelf de lus, zonder extra sample |

