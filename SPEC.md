# Direk: specificaties

specs
* node editor die een audio mcu live configureerd
* midi learn mogelijk op GUI objecten
    * met meer objecten geselecteerd (ook een matrix) komen ze na een keer L een voor een aan de beurt
    * note on/offs op toggles, trigger en momentary:
    * voor sliders, potmeters en numboxes:
        - cc normaal en cc nrpn
        - note velocity
        - pitchbend
        - aftertouch
        - program change
* ondersteuning voor modules (heetten subpatches):
    - openen door ctrl+linkermuisklik op de box
    - dubbelklik op de box opent hem niet, maar bewerkt de naam
    - ESC of de knop Terug sluit de module
    - in- en uitgangen hebben een naam, ook van buiten te geven (dubbelklik op de aansluiting); die staat in de box
    - bediening in een module is van buiten aan te passen (dubbelklik erop): bereik en naam, voor elke module met die naam
    - boxen in een module slepen, en eruit halen met U: de verbindingen blijven bestaan
    - een module meteen in een box maken: `[naam code]` (de code mag meerdere regels hebben) is altijd een module; de code
      klapt in de module uit tot losse boxen. Code zonder naam vooraan is een expressiebox. Lege plekken worden vanzelf
      ingangen; `in(n)` kiest zelf de ingang. Bestaat de naam al: melding. `[module naam]` maakt een lege (`[sub naam]` mag ook); `[naam]` van een
      bestaande module is nog een box ervan; een onbekende losse naam geeft een melding met suggestie
    - van buiten toont de box de naam van de module, de namen van zijn in- en uitgangen en de bediening die erin zit
    - in- en uitgangen heten `[in 0]`, `[in 1 naam]`, `[out 0]`: het nummer bepaalt de in-/uitgang (niet de plek); een gat of
      twee keer hetzelfde nummer is een fout
    - een patch staat in een projectmap (`naam/naam.direk`); modules staan als bestand in `naam/modules/`
      (automatisch bij opslaan; een patch houdt een eigen kopie, en laat zien als hij niet synchroon is met het bestand). Is een bestand buiten de
      patch veranderd, dan is er bij opslaan een vraag voor al die modules samen; na ja gaat het weer vanzelf. Bij opslaan als
      project is er geen vraag: de map kiezen is al een ja
* parameters (alleen lezen, vast bij het compileren: een andere waarde = opnieuw compileren)
    - in de hoofdpatch: `[time_ms 6]`, `[fb 0.5]`, ook met rekenen: `[n 5 * samplerate]`; net als een constante, maar overal
      bruikbaar met de naam (ook in modules), overal waar een getal mag: `[* fb]`, `wrap(, , time_ms)`, `for i 0 n`
    - in een module: `[echo time_ms=6 fb=0.5]` (`delay` is een node, dus een module heet anders); de waarden horen bij die box (twee delay-boxen delen de inhoud, met elk
      hun eigen waarden); binnen de module gebruik je ze met de naam. Een waarde van de box wint van een main-parameter
      met dezelfde naam
    - onderscheid `[naam iets]`: is iets een vaste uitkomst (getallen, andere parameters, samplerate, rekenen), dan is het
      een parameter; anders is het een module (`[naam code]`). Een bestaande nodenaam (`[clip 0 1]`) is altijd de node;
      een parameter mag niet heten als een node
    - een parameterbox heeft een uitgang, net als een constante
    - een parameter zonder waarde is een fout ("echo: 'fb' heeft hier geen waarde")
    - hernoemen van een parameter (of van een waarde van een module-box) hernoemt ook waar hij gebruikt wordt
* for loops (nodes): `[for i 0 8]` is een loop-box, een soort module
    - binnenin staat één kopie; `i` is per kopie een vaste waarde en mag overal waar een getal mag (`audio.out i+2`, `wrap(audio.in(i) * (i + 1))`)
    - het aantal ligt vast bij het compileren (hoogstens 256 keer); `0 8` is 0 t/m 7; een grens mag een parameter of een buitenste
      loopvariabele gebruiken
    - een inlet en outlet met dezelfde naam (`[in 0 mix]`, `[out 0 mix]`) geven hun waarde door aan de volgende kopie
    - een loop deelt niets met andere loops; bedieningsboxen erin hebben één stand voor alle kopieën
* commentaar: `// tekst` in een box (alleen tekst, zonder rand; gaat niet naar de mcu)
* welke objecten (nodes)?
    * alle c++ operators:
        ook kiezen tussen twee waarden: "?", en met haakjes (in een expressie) `if(c, a, b)`.
    * de box `[if]` of `[if naam]`: draait alleen als zijn eerste ingang waar is (zoals "berichten" in Pd, maar dan voor elke box)
        - werkt als een box met een module erin: `[in 0]` is de voorwaarde, de andere ingangen en de uitgangen zijn gewoon;
          een selectie in een if zetten: Ctrl+Shift+E of rechtsklik
        - uit = de inhoud rekent niet en kost dus geen cpu
        - uit = de uitgangen houden hun laatste waarde vast, block-rate en ook audio
        - uit = de toestand (fase, teller, filter, delay) staat stil en gaat bij aan verder
        - beslist een keer per tick (1 ms): de voorwaarde is block-rate; op een audio-draad volgt een melding
        - een if in een if, modules, loops en parameters erin: mag allemaal
    * alle objecten uit de DaisySP library
        - gaan altijd voor met dsy., bijvoorbeeld: dsy.looper, dsy.ladder
    * overige objecten:
        - phaseout = [phasor phaseIn resetIn] //phaseout van 0 (inclusief) tot 1 (exclusief), phase reset naar 0 wanner restIn > 0
        - count = [counter amount, min, max, resetin] //count van min (inclusief) tot max(exclusief), count reset naar min wanneer resetin > 0
        - change
        - delta
        - min
        - max
        - clip
        - wrap
        - fold
        - scale (heette map)
        - out = [selector n] kies, in1 .. in n: laat de ingang door die kies aanwijst; uit1 .. uit n = [gate n] kies, in: stuurt het signaal
          naar de uitgang die kies aanwijst, de andere zijn 0. n is 1 t/m 8 (zonder getal 2) en bepaalt hoeveel in- of uitgangen de box
          heeft; kies telt vanaf 0 en wordt naar beneden afgerond, buiten het bereik is het stil. Met alleen block-rate ingangen (knoppen,
          MIDI) zijn ze zelf block-rate
        - outVal, bufsize = [lookup 4 5 8 3], een buffer waarbij in dit voorbeeld, idx[0] = 4, idx[1] = 5, idx[2] = 8, etc..., met als input idx.
          idx wordt naar beneden afgerond naar een heel getal; buiten de tabel altijd clip (de eerste of laatste waarde). De waarden
          mogen ook parameters en rekenen zijn (vast bij het compileren).
        - bufsize = [bank <buffernaam> <buffersize>], een buffer waarbij elke index zn eigen inputpin krijgt. Te lezen met [read <buffernaam>].
          bank declareert de buffer zelf (een aparte [buffer] met dezelfde naam is een fout).
    * alle GUI-objecten en alle IO (audio, USB, MIDI, GPIO) kunnen een eigen naam krijgen, achteraan in de box: `[slider 0 1 volume]`, `[audio.in 2 gitaar]`
      (bij een matrix vooraan, zoals het was)
    * GUI bedienings objecten:
        * slider en potmeter, ook in een matrix: derde argument = kromme (1 is recht), vierde = stapgrootte (0 is traploos): `[knob 20 20000 3 1]`
        * slider: een balk die de box vult, verticaal of horizontaal; met een draad op zijn ingang is hij een statusbalk (toont de waarde, niet te bedienen)
        * potmeter; met een draad op zijn ingang toont hij die waarde (niet te bedienen)
        * number box: een node voor invoer en weergave; met een draad op zijn ingang toont hij die waarde en is er niets in te vullen.
          Zoveel cijfers als er in de box passen, zonder nullen aan het eind; slepen telt in stappen van het cijfer dat je vastpakt
        * toggle switch die 0 of 1 geeft (vierkante drukknop); een flank op de ingang (van <= 0 naar > 0) werkt als een klik
          [toggle waarde0 waarde1] geeft die twee waarden. Met drie of meer waarden is het een schuifregelaar met die standen: een flank op de eerste
          ingang geeft de volgende stand (na de laatste de eerste), een verandering op de tweede ingang kiest de stand (index vanaf 0)
        * trigger box (vierkant, met een bliksemschicht) die een flank geeft van 0 naar 1 naar 0 voor 1 tick; een flank op de ingang (van <= 0 naar > 0) werkt als een klik
        * momentary (mom), een ronde drukknop: 1 zolang je hem indrukt (muis of geleerde noot) of zolang de ingang boven 0 is, anders 0
        * alle GUI-boxen hebben een ingang
        * matrix van elk bedieningsobject: [sliders rows columns min max], ook [knobs], [nums], [toggles], [triggers] en [momentaries] (moms). In- en uitgangen: row, col, value en index.
          Cellen op nummer (index, vanaf 0): [knobs row 4 2] telt rij voor rij (standaard), [knobs col 4 2] kolom voor kolom omlaag. Met index in kies je
          een cel (in plaats van met row en col); index uit is de gekozen cel.
          Met een naam vooraan ([toggles steps col 4 2 0 1 2]) lezen en schrijven [read steps] en [write steps] de cellen op index, zonder aparte buffer.
          write schrijft alleen als index of waarde verandert, en kan niet als er een draad op waarde of stand zit.
          Een ingang zonder draad is niet 0 maar wordt niet geschreven: met rij en kolom kies je een cel en komt zijn waarde op de uitgang; zonder draad is
          het de cel die je het laatst aanraakte. Een verandering op de ingang waarde zet de gekozen cel.
          [toggles rows columns waarde0 waarde1 ...]: dezelfde standen voor elke cel, vanaf drie met een vijfde ingang state. (Vervangt de [bus]-varianten.)
        * GUI- en MIDI-boxen werken alleen als er iets binnenkomt van MIDI of van de editor (scheelt cpu)
        * bediening in een module is altijd zichtbaar en te bedienen in de patch erboven, en met ctrl+slepen daar op een eigen plek te zetten
    * GUI weergave objecten
        * number box
        * VU meter verticaal (gewoon een simpele balk zonder getallen)
    * MIDI IO (kanalen 1..16; de boxen vangen niets op, dat doet de patch):
        - [midi.note ch]: gate, pitch en vel van het laatste notenbericht, letterlijk; onthoudt niets
        - [midi.keys] achter midi.note: keyboard, onthoudt de ingedrukte toetsen en geeft de laatste (losgelaten: de vorige met zijn vel)
        - midi.cc
        - midi.nrpn: volgens de MIDI-standaard (ook CC 96/97); de 14-bits waarde wacht op CC 38
        - [midi.clock div]: MIDI-clock in, met uitgangen clock (gedeeld), run, start en continue
        - midi.pitchbend
        - midi.sysex
        - (alle: versturen als een van de ingangen het bericht verandert, ook kanaal, nummer en aanslag)
        - midi.noteout (letterlijk: gate kiest note-on of note-off, elke verandering van een ingang stuurt)
        - midi.ccout
        - [midi.nrpnout ch 14b-nr 14b-val]
        - midi.sysexout: de box zet F0 ervoor en F7 erachter; versturen zodra een byte verandert (en bij het laden); de Daisy vergelijkt een keer per blok (1 ms), met de waarden van de laatste sample. Voorbeelden:
            - [midi.sysexout("text", )], vormt "text<in1>": in1 wordt gewoon als byte gestuurd (afgerond, begrensd op 0..127)
            - [midi.sysexout("text", , "text2", , )], vormt "text<in1>text2<in2><in3>"
            - een getal in de box is een vaste byte: [midi.sysexout("ab", 65, )]
        - [midi.sysexoutbuf <buffernaam>], heeft als ingang een gate die bepaalt of er verzonden wordt (stijgende flank; met
          mode always: zolang gate > 0; met mode change: een keer per blok als een byte van de eerste helft verandert, de tweede helft
          is de kopie van het laatst verstuurde). Elk element is een byte, tot de eerste negatieve waarde of het eind van de buffer
* audio in en uit heten `audio.in 0..` en `audio.out 0..` (heetten adc en dac); hoeveel er zijn zegt het bord, en een kanaal dat er niet is, is stil
    - zonder apparaat kies je het bord zelf; een apparaat dat je aansluit bepaalt het. Wisselen van bord of target kan zonder eerst te verbreken, en koos je het laatst In app, dan speelt dat de volgende keer zonder op Connect te drukken. Een patch onthoudt zijn bord in het bestand, ook als je hem In app speelt en opslaat, en er verdwijnt niets uit als je hem voor een ander bord opent
    - op de DXC Mother: 0 en 1 zijn van de Daisy Seed zelf en AC-gekoppeld, 2 t/m 9 DC-gekoppeld; dat is te zien in de uitleg en in de andere namen:
      `ac.in 1..2`, `ac.out 1..2`, `dc.in 1..8`, `dc.out 1..8`
* GPIO van de Daisy Seed, altijd block-rate: `digital.in`, `digital.out`, `analog.in`, `analog.out`
    - de editor zegt het als een pin niet vrij is of voor twee dingen gebruikt wordt
* audio IO limiet van 24 in 24 uit
    - nu: 10 in en 10 uit (de DXC Mother), vast bij het bouwen via `io.adc`/`io.dac` in `nodes.json`
    - nog te doen: tot 24 in en 24 uit kunnen kiezen
* feedback mogelijk zonder extra object:
    * patchkabel wel een duidelijke afwijkend kleur geven.
* samplerate- en blockrate-draden zijn te onderscheiden; de uitgang bepaalt wat het is

specs van de c++ core
* laag cpu verbuik van de mcu bij veel nodes (100+ nodes moet zeker kunnen)
* geen bugs
* nooit vastlopen
* zo veel mogelijk objecten kunnen gebruik
* midi IO
* aantal audio kanalen configureerbaar
    - nu alleen bij het bouwen (`nodes.json` aanpassen, `direk_types.h` opnieuw maken); nog te doen: instelbaar zonder dat
* bruikbaar op verschillende mcu's, sbc's of andere software zonder specifiek ondersteuning hiervoor moeten inbouwen en een makkelijk c++ interface is dan fijn. Dat houdt in, makkelijke connectie op:
    - audio callback
    - nvs geheugen
    - midi IO

specs van de node editor:
* uiterlijk van een box: afgeronde hoeken, een dunne rand; in- en uitgangen zijn kleine cirkels die net los van de rand zweven (niet aangesloten:
  lichter van kleur). Aan de rechterrand maak je een box breder of smaller; in een smallere box loopt de tekst over meer regels
* bediening heeft bovenin een regel met links het minimum, in het midden zijn naam en rechts het maximum, ook een matrix en de bediening in een module; een
  knop wordt daar breed genoeg voor, bij een schuif of matrix alleen als het past. Aan welk MIDI-bericht hij gekoppeld is staat er niet bij, tot je op M drukt.
  De waarde van een schuif of knop staat er alleen naast terwijl hij verandert, met de muis of via MIDI
* per box kunnen de in- en uitgangen een kwartslag gedraaid worden: ingangen links, uitgangen rechts (nummer 1 boven); de tekst blijft horizontaal
* de editor blijft vlot, ook met honderd boxen: tekenen kost alleen iets als er iets verandert
* inzoomen en uitzoomen houdt de tekst scherp
* meer kanalen op een draad heet een bus: `bus.audio.in`, `bus.audio.out`, `bus.join`, `bus.split`, `bus.==`, `bus.read`
* ingevulde parameter haalt inputpinnen weg.
* een box met één node schrijf je zoals nu: `[clip 0 1]`, `[+ 3]`
* meerdere nodes op een regel in één box schrijf je als een expressie (uitgewerkt onder "boxexpressies"):
    - `[wrap(audio.in(0) + 5, change(), )]`: vier nodes in een box
    - `[wrap(add(, 5), wrap(, 0, 10), 100)]`
    - een ingang open laten met een lege plek: `[if(, , 5)]` laat in1 en in2 zien en in3 niet
* node editor is een webpagina, bruikbaar op windows, mac en linux in Chrome, Edge of Brave (de Python-editor staat in de branch `python-editor`)
* er staat een menu tegelijk open: een ander openen sluit het vorige
* node editor bevat:
    - globale signaalweergave van:
        - alle audio kanalen
        - midi IO activiteit
        - laatst ontvangen midi data
        - laatste uitgaande midi data
    - weergave terminal van error berichten
    - opslaan knop voor de patch
    - openen knop voor een patch
    - cpu verbruik van de mcu
    - instellingen interval GUI weergave (nu alleen number box)
* patch openen door het .direk-bestand erin te slepen
* delen van de patch kunnen kopieren/plakken, ook naar andere openstaande editors toe
* objecten een nieuwe naam kunnen geven op deze verschillende manieren:
    - dubbelklik op text
    - box geselecteerd en dan enter
    - F2
    - je kan met je linkermuisknop ook altijd een deel van de text selecteren om te renamen
* bij een rechtermuisknopselectie van:
    - meerdere objecten met wel/niet patchkabels, optie met de rechtermuisknop:
        - module maken
        - delete
    - 1 object:
        - module maken
        - uit de module halen (U), als je in een module bent
        - rename
        - delete
    - module:
        - module uitklappen
        - module openen
        - rename
        - delete
* 1 of meerdere patchkabels kunnen selecteren en op een andere input of output kunnen aansluiten met de linkermuisknop, laat op de patchkabels ook altijd handvatten zien waar aan je kan slepen
* kopieren door linkermuisknop slepen terwijl alt ingedrukt is (volgorde maakt niet uit)
* ctrl+z, ctrl+y moet werken
* F1 hulp menu met een lijst van alle objecten
* nieuw object in canvas zetten met "N"
* patchkabels altijd om objecten heen routen
* objecten mogen elkaar niet overlappen
* objecten snappen naar een uitlijning, bij slepen en bij groter of kleiner maken, met subtiele grijze stippellijnen:
    - onder elkaar: op de IO-punten (niet op de randen van boxen)
    - naast elkaar: op de randen en het midden van boxen
* weergave hoeveel object en verbindingen je nog kan plaatsen
* ESC deselecteerd de selectie

boxexpressies (boxes met meerdere nodes op een regel)
* stand: werkt (expressiebox)
* zo'n box bevat een expressie: C++-achtig, zonder ; op het einde
* een open ingang is een pin:
    - een lege plek tussen komma's: `clip(, 0, 1)`
    - alles wat aan het einde niet is ingevuld: `wrap(audio.in(0) + 5)` heeft pinnen voor lo en hi
    - een naam zonder haakjes is het object met al zijn ingangen open: `change` = `change()`, `+` = `add()`
* een operator met een open kant schrijf je als functie: `add(, 5)`, `mul(, 0.5)`
* een getal is een argument in de box, geen pin; een box met alleen een getal is een constante
* geen namen van draden in een box: een draad komt altijd op een pin
* de pinnen staan van links naar rechts in de volgorde van de tekst
* in een box mogen operators en objecten (bij meer uitgangen: de eerste, of met een punt: `svf(, 440).band`), ook audio.in;
  niet: bedieningsboxen, audio.out/out, modules, loops, commentaar
* de box heeft de uitgang(en) van de buitenste aanroep
* meerdere regels in een box (Enter = nieuwe regel, Tab maakt de box af):
    - een regel zonder `=` gaat naar de volgende vrije uitgang: `[wrap(, , 100)` / `change()]` heeft wrap op uitgang 1 en
      change op uitgang 2
    - `out(0) = wrap(, , 100)` kiest de uitgang; `out(0)` rechts van `=` leest wat er naar uitgang 0 gaat: `change(out(0))`
    - `var1 = wrap(, , 100)` is een naam die alleen in de box bestaat (`out(0) = var1`, `change(var1)`)
    - de pinnen staan in de volgorde van de tekst: van links naar rechts, regel voor regel
* cpu per box telt de hele expressie op
* een draad op een ingang die ook een getal heeft (oude patch): het getal vervalt (de draad won al)

even stilgezet (sinds 2026-12-22), om alle ontwerptijd aan de node-editor te geven:
* code editor: de hele patch als C++-achtige tekst, naast of in plaats van de nodes. De uitgewerkte specificatie en de code staan in
  git: commit `f2c51de` (`SPEC.md`, onder "code editor", en `editor/textmode.py`)
* pd-external: `[direk/daisy]`, een prototype in `pd/`

toekomst
* sample player met mogelijkheid:
    - om samples in te laden vanuit de editor
    - om een audio sample op te nemen uit de mcu
    - samples af te spelen uit flash of sd kaart
    - nvs opslag in flash of sd kaart
* mogelijkheid om module te compileren tot een object die meegenomen kan worden in de compilatie van de c++ core, wat de cpu efficientie toen goede komt en waardoor je het gewoon als object kan kiezen in de editor:
    - met flash knop in de editor
        - en altijd optie om originele firmware terug te flashen
* editor openen vanuit flash geheugen van Daisy