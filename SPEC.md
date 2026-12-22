# Direk: specificaties

specs
* node editor die een audio mcu live configureerd
* midi learn mogelijk op GUI objecten
    * note on/offs op toggles en trigger:
    * voor sliders, potmeters en numboxes:
        - cc normaal en cc nrpn
        - note velocity
        - pitchbend
        - aftertouch
        - program change
* ondersteuning voor subpatches:
    - openen door ctrl+linkermuisklik op de box
    - dubbelklik op de box opent hem niet, maar bewerkt de naam
    - ESC sluit de subpatch
    - een subpatch meteen in een box maken: `[naam code]` (de code mag meerdere regels hebben) is altijd een subpatch; de code
      klapt in de subpatch uit tot losse boxen. Code zonder naam vooraan is een expressiebox. Lege plekken worden vanzelf
      ingangen; `in(n)` kiest zelf de ingang. Bestaat de naam al: melding. `[sub naam]` maakt een lege; `[naam]` van een
      bestaande subpatch is nog een box ervan; een onbekende losse naam geeft een melding met suggestie
    - van buiten toont de box alleen de naam van de subpatch
    - in- en uitgangen heten `[in 0]`, `[in 1 naam]`, `[out 0]`: het nummer bepaalt de in-/uitgang (niet de plek); een gat of
      twee keer hetzelfde nummer is een fout
    - een patch staat in een projectmap (`naam/naam.pd`); subpatches staan als bestand in `naam/subpatchers/`
      (automatisch bij opslaan; een patch houdt een eigen kopie, en laat zien als hij niet synchroon is met het bestand)
* parameters (alleen lezen, vast bij het compileren: een andere waarde = opnieuw compileren)
    - in de main patcher: `[time_ms 6]`, `[fb 0.5]`, ook met rekenen: `[n 5 * samplerate]`; net als een constante, maar overal
      bruikbaar met de naam (ook in subpatchers), overal waar een getal mag: `[* fb]`, `wrap(, , time_ms)`, `for i 0 n`
    - in een subpatch: `[echo time_ms=6 fb=0.5]` (`delay` is een node, dus een subpatch heet anders); de waarden horen bij die box (twee delay-boxen delen de inhoud, met elk
      hun eigen waarden); binnen de subpatch gebruik je ze met de naam. Een waarde van de box wint van een main-parameter
      met dezelfde naam
    - onderscheid `[naam iets]`: is iets een vaste uitkomst (getallen, andere parameters, samplerate, rekenen), dan is het
      een parameter; anders is het een subpatch (`[naam code]`). Een bestaande nodenaam (`[clip 0 1]`) is altijd de node;
      een parameter mag niet heten als een node
    - een parameterbox heeft een uitgang, net als een constante
    - een parameter zonder waarde is een fout ("echo: 'fb' heeft hier geen waarde")
    - hernoemen van een parameter (of van een waarde van een subpatch-box) hernoemt ook waar hij gebruikt wordt
    - code editor: `param fb = 0.5` in de main; een subpatch-aanroep geeft ze bij naam: `echo(x, time_ms: 6, fb: 0.5)`
* welke objecten (nodes)?
    * alle c++ operators:
        ook kiezen tussen twee waarden: "?", en met haakjes (expressie, code) `if(c, a, b)`.
    * de box `[if]` of `[if naam]`: draait alleen als zijn eerste ingang waar is (zoals "berichten" in Pd, maar dan voor elke box)
        - werkt als een box met een subpatch erin: `[in 0]` is de voorwaarde, de andere ingangen en de uitgangen zijn gewoon;
          een selectie in een if zetten: Ctrl+Shift+E of rechtsklik
        - uit = de inhoud rekent niet en kost dus geen cpu
        - uit = de uitgangen houden hun laatste waarde vast, block-rate en ook audio
        - uit = de toestand (fase, teller, filter, delay) staat stil en gaat bij aan verder
        - beslist een keer per tick (1 ms): de voorwaarde is block-rate; op een audio-draad volgt een melding
        - een if in een if, subpatches, loops en parameters erin: mag allemaal
        - nog niet in de code editor: die weigert een patch met een if, met een melding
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
        - outVal, bufsize = [lookup 4 5 8 3], een buffer waarbij in dit voorbeeld, idx[0] = 4, idx[1] = 5, idx[2] = 8, etc..., met als input idx.
          idx wordt naar beneden afgerond naar een heel getal; buiten de tabel altijd clip (de eerste of laatste waarde). De waarden
          mogen ook parameters en rekenen zijn (vast bij het compileren). In de code editor: `v, n = lookup(idx, 4, 5, 8, 3)`
        - bufsize = [bank <buffernaam> <buffersize>], een buffer waarbij elke index zn eigen inputpin krijgt. Te lezen met [read <buffernaam>].
          bank declareert de buffer zelf (een aparte [buffer] met dezelfde naam is een fout). In de code editor: `bank("seq", 8, a, b)`
          (eerst de grootte, dan de ingangen; de rest blijft open)
    * GUI bedienings objecten:
        * slider
        * potmeter
        * number box
        * toggle switch die 0 of 1 geeft
        * trigger box die een flank geeft van 0 naar 1 naar 0 voor 1 tick
    * GUI weergave objecten
        * number box
        * VU meter verticaal (gewoon een simpele balk zonder getallen)
    * MIDI IO:
        - gateout, pitchout, velout = [midi.note ch]: de laatst ingedrukte noot (laat je een noot los terwijl er nog een
          ingedrukt is, dan gaat pitch terug naar die noot). Vervangt midi.gate, midi.pitch en midi.vel: een oude patch krijgt
          bij het laden midi.note met de draad op de goede uitgang. In de code editor: `gate, pitch, vel = midi.note(0)`
        - midi.cc
        - midi.nrpn
        - midi.pitchbend
        - midi.sysex
        - midi.noteout
        - midi.ccout
        - [midi.nrpnout ch 14b-nr 14b-val]
        - midi.sysexout: de box zet F0 ervoor en F7 erachter; versturen zodra een byte verandert (en bij het laden); de Daisy vergelijkt een keer per blok (1 ms), met de waarden van de laatste sample. Voorbeelden:
            - [midi.sysexout("text", )], vormt "text<in1>": in1 wordt gewoon als byte gestuurd (afgerond, begrensd op 0..127)
            - [midi.sysexout("text", , "text2", , )], vormt "text<in1>text2<in2><in3>"
            - een getal in de box is een vaste byte: [midi.sysexout("ab", 65, )]
        - [midi.sysexoutbuf <buffernaam>], heeft als ingang een gate die bepaalt of er verzonden wordt (stijgende flank; met
          modus steeds: zolang gate > 0; met modus verandering: een keer per blok als een byte van de eerste helft verandert, de tweede helft
          is de kopie van het laatst verstuurde). Elk element is een byte, tot de eerste negatieve waarde of het eind van de buffer
* audio IO limiet van 24 in 24 uit
    - nu: 10 in en 10 uit (de DXC Mother), vast bij het bouwen via `io.adc`/`io.dac` in `nodes.json`
    - nog te doen: tot 24 in en 24 uit kunnen kiezen
* feedback mogelijk zonder extra object:
    * patchkabel wel een duidelijke afwijkend kleur geven.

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
* ingevulde parameter haalt inputpinnen weg.
* een box met één node schrijf je zoals nu: `[clip 0 1]`, `[+ 3]`
* meerdere nodes op een regel in één box schrijf je zoals een expressie in de code editor (uitgewerkt onder "boxexpressies"):
    - `[wrap(adc(0) + 5, change(), )]` is in de tekst `wrap(adc(0) + 5, change(x), )`
    - `[wrap(add(, 5), wrap(, 0, 10), 100)]`
    - een ingang open laten met een lege plek: `[if(, , 5)]` laat in1 en in2 zien en in3 niet
* schakelaar tussen nodes en de code editor (uitgewerkt onder "code editor")
* keuze uit: lightmode, darkmode, yellowmode, greenmode
* node editor bruikbaar op windows, mac, linux
    - alleen op windows getest; op mac en linux is vooral het erin slepen van een patch (GLFW) nog niet getest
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
* patch openen door de .pd file erin te slepen
* delen van de patch kunnen kopieren/plakken, ook naar andere openstaande editors toe
* objecten een nieuwe naam kunnen geven op deze verschillende manieren:
    - dubbelklik op text
    - box geselecteerd en dan enter
    - F2
    - je kan met je linkermuisknop ook altijd een deel van de text selecteren om te renamen
* bij een rechtermuisknopselectie van:
    - meerdere objecten met wel/niet patchkabels, optie met de rechtermuisknop:
        - subpatch maken
        - delete
    - 1 object:
        - subpatch maken
        - rename
        - delete
    - subpatch:
        - subpatch uitklappen
        - subpatch openen
        - rename
        - delete
* 1 of meerdere patchkabels kunnen selecteren en op een andere input of output kunnen aansluiten met de linkermuisknop, laat op de patchkabels ook altijd handvatten zien waar aan je kan slepen
* kopieren door linkermuisknop slepen terwijl alt ingedrukt is (volgorde maakt niet uit)
* ctrl+z, ctrl+y moet werken
* F1 hulp menu met een lijst van alle objecten
* nieuw object in canvas zetten met "N"
* patchkabels altijd om objecten heen routen
* objecten mogen elkaar niet overlappen
* objecten snappen naar een uitlijning van uitgelijnde IO punten
* weergave hoeveel object en verbindingen je nog kan plaatsen
* ESC deselecteerd de selectie

boxexpressies (boxes met meerdere nodes op een regel)
* stand: werkt (expressiebox), ook tekst -> nodes met één box per expressie
* zo'n box bevat een expressie in precies dezelfde notatie als de code editor: C++-achtig, zonder ; op het einde
* een open ingang is een pin:
    - een lege plek tussen komma's: `clip(, 0, 1)`
    - alles wat aan het einde niet is ingevuld: `wrap(adc(0) + 5)` heeft pinnen voor lo en hi
    - een naam zonder haakjes is het object met al zijn ingangen open: `change` = `change()`, `+` = `add()`
* een operator met een open kant schrijf je als functie: `add(, 5)`, `mul(, 0.5)` (zoals de tekst nu al doet)
* een getal is een argument in de box, geen pin; een box met alleen een getal is een constante
* geen namen van draden in een box: een draad komt altijd op een pin
* de pinnen staan van links naar rechts in de volgorde van de tekst
* in een box mogen operators en objecten (bij meer uitgangen: de eerste, zoals in de tekst), ook adc;
  niet: bedieningsboxen, dac/out, subpatches, loops, commentaar
* de box heeft de uitgang(en) van de buitenste aanroep
* meerdere regels in een box (Enter = nieuwe regel, Tab maakt de box af):
    - een regel zonder `=` gaat naar de volgende vrije uitgang: `[wrap(, , 100)` / `change()]` heeft wrap op uitgang 1 en
      change op uitgang 2
    - `out(0) = wrap(, , 100)` kiest de uitgang; `out(0)` rechts van `=` leest wat er naar uitgang 0 gaat: `change(out(0))`
    - `var1 = wrap(, , 100)` is een naam die alleen in de box bestaat (`out(0) = var1`, `change(var1)`)
    - de pinnen staan in de volgorde van de tekst: van links naar rechts, regel voor regel
    - in de code editor worden het gewone regels; terug naar de nodes zijn het losse expressieboxen
* cpu per box telt de hele expressie op
* van tekst naar nodes: elke expressie wordt één box; een naam uit een andere regel (`x`) wordt een draad naar de pin op die plek.
  Een nieuwe box begint bij: een naam die meer dan eens gebruikt wordt, dac/out, bedieningsboxen, subpatches, feedback, `f.band`,
  en een node met `blk(...)` op een ingang (een blokvertraging kan niet op een pin van een expressiebox).
  Een expressie met maar één node blijft een gewone box.
* van nodes naar tekst: elke losse box is een eigen regel (met een naam), een expressiebox een regel met zijn expressie;
  op een pin staat de naam van wat erop aangesloten is
* oude patches laden zoals ze zijn (losse boxen); ook na de code editor blijven losse boxen los (alleen een regel die je
  zelf met meerdere nodes typt wordt een expressiebox)
* een draad op een ingang die ook een getal heeft (oude patch): het getal vervalt (de draad won al)

code editor
* C++-achtige tekst; je kan op elk moment wisselen tussen de node- en de tekstversie
* drie weergaven (menu View, Ctrl+T wisselt nodes -> code -> split):
    - nodes; code (de tekst met de bedieningsboxen ernaast); split: code links, nodes rechts, de rand ertussen sleepbaar
    - in de split volgt de code de nodes (zodra je niet in de code typt) en de nodes de code (na even niet typen)
    - een klik op een regel, of met de pijltjes naar een regel gaan, selecteert de boxes van die regel; geselecteerde boxes kleuren hun regelnummer blauw
* regelnummers naast de tekst; de regel met een fout is rood
* `@(x, y)` vooraan of aan het einde van een regel (optioneel; de code editor zet hem er niet bij): de plek van de box van die regel (bij `x = a * b` de *, bij `dac(0) = x` de dac);
  pas je hem aan, dan komt de box daar en schuiven de andere boxes van de regel even ver mee. Ook achter commentaar,
  `param` en `for ... {`; niet achter `sub` en `return`
    - zolang de tekst een fout bevat, wacht het wisselen; de foute regel wordt rood gemarkeerd
    - een geldige tekst gaat live naar de mcu, net als een wijziging in de nodes (na 50 ms, alleen het verschil)
    - GUI elementen (slider, knob, toggle, trigger, numbox, meter) staan in een paneel naast de tekst en blijven bedienbaar;
      midi learn hoort bij de naam van het element
* regels:
    - geen ; op het einde; een regeleinde sluit de opdracht af (binnen open haakjes mag een expressie doorlopen)
    - elke regel begint met een naam of een uitgang: `var1 = ...`, `dac(3) = ...`, `out(1) = ...`
    - objecten zijn functies: `osc1 = dsy.osc(440) * 0.5`; de editor schrijft `dsy.`-namen, oude namen (svf) werken ook
    - operators (+ * == ?: ...) worden de bestaande operator-nodes
    - een getal als argument wordt een argument in de box (geen ingang); een naam of expressie wordt een patchkabel
    - open ingangen: `dsy.svf(, , 0.5)`; lege ingangen aan het einde mag je weglaten
    - ingangen bij naam mag ook: `dsy.svf(x, res: 0.7)`
* meerdere uitgangen:
    - op volgorde, met lege plekken om over te slaan: `low, , band = dsy.svf(adc(0), 440, 0.5)` (low, high, band, ...)
    - of met een naam en een punt: `f = dsy.svf(...)` en dan `f.band`
    - zonder punt in een expressie: de eerste uitgang
    - genummerde uitgangen (mc.split, subpatches zonder namen): `s[0]`, `s[1]`
* feedback en hergebruik van namen:
    - elke toewijzing maakt een nieuwe versie van een naam
    - een naam lezen geeft de laatste versie erboven; staat er geen versie boven, dan is het de vorige sample (feedback, oranje patchkabel)
    - `blk(x)`: patchkabel met blokvertraging
    - van nodes naar tekst volgt de tekst de volgorde van de compiler, zodat de feedbackkabel op dezelfde plek terugkomt
* subpatches:
    - `sub verb(time, drywet, feedback) { ... return left, right }`: de parameters zijn de inlets (op volgorde), de return-waarden de outlets
    - in(n) en out(n) werken ook: `ding = in(0)`, `out(1) = luidsignaal`
    - aanroep: `l, r = verb(adc(0), 0.5, 0.3)`
    - de naam is de definitie: een wijziging van de inhoud geldt altijd voor alle subpatches met dezelfde naam (in nodes en tekst);
      elke aanroep houdt wel zijn eigen toestand (delays, filters)
    - hernoemen naar een nieuwe naam maakt een losse kopie; hernoemen naar een bestaande naam neemt die inhoud over (met waarschuwing)
    - oude patches met verschillende subpatches onder dezelfde naam: bij het laden krijgt de tweede naam_2
    - een sub staat altijd los (geen sub in een sub), maar mag wel andere subs aanroepen; zichzelf aanroepen kan niet
    - een sub die nergens aangeroepen wordt bestaat in de nodes niet: de editor meldt dat
    - een subpatch-naam die ook een functie is (metro) krijgt in de tekst een nummer (metro1); in de nodes blijft hij metro
    - de standen van bedieningsboxen in een subpatch zijn per aanroep eigen (alleen de inhoud wordt gedeeld)
    - een lus door een subpatch zonder vertraging (kan in de nodes) krijgt in de tekst een sample vertraging; de editor waarschuwt
* for loops:
    - `for i in 0..8 { dac(i + 2) = dsy.svf(adc(i + 2), 200 * (i + 1), 0.5) }`
    - het aantal herhalingen ligt vast bij het compileren (geen signaal); de loop wordt uitgerold tot N kopieën
    - `i` is per kopie een vaste waarde, dus rekenen met `i` geeft argumenten in de boxen
    - optellen over de herhalingen: `mix = 0` voor de loop, `mix = mix + ...` erin (zie de versieregel bij feedback)
    - in de nodes wordt een loop een loop-box (een soort subpatch met kop `for i 0 8`); binnenin staat één kopie met `i` als constante;
      een wijziging binnenin geldt voor alle kopieën en de tekst krijgt de loop terug
    - `0..8` is 0 t/m 7 (tot, zonder 8); hoogstens 256 keer; van en tot mogen een buitenste loopvariabele gebruiken (`for j in 0..i + 1`)
    - namen van buiten die de loop leest worden inlets van de loop-box; namen die de loop een waarde geeft en die buiten bestaan of
      erna gebruikt worden, outlets. Een inlet en outlet met dezelfde naam geven hun waarde door aan de volgende kopie (`mix`)
    - in de nodes: typ `for i 0 8`; binnenin mag een argument `i` gebruiken (`dac i+2`, `const i`), en `inlet mix` / `outlet mix`
      geven de naam; een loop deelt niets met andere loops (geen naam als bij subpatches)
    - bedieningsboxen in een loop hebben één stand voor alle kopieën
* commentaar:
    - `//` in de tekst wordt in de nodes een commentaarbox (alleen in de editor, gaat niet naar de mcu)
    - terug naar tekst komt het commentaar boven de regel van de box die er het dichtst onder staat
    - commentaar achter een regel (`x = 1 // uitleg`) wordt ook een commentaarbox; terug in tekst staat het boven die regel
    - in de nodes: typ `// tekst` in een box (alleen tekst, zonder rand; geen in- en uitgangen)
* van nodes naar tekst:
    - een uitgang die één keer gebruikt wordt komt in de expressie; meer gebruikt of in een feedbacklus: een naam (bijv. svf1)
    - posities van de boxen worden per naam bewaard; een nieuwe naam krijgt automatisch een plek

toekomst
* sample player met mogelijkheid:
    - om samples in te laden vanuit de editor
    - om een audio sample op te nemen uit de mcu
    - samples af te spelen uit flash of sd kaart
    - nvs opslag in flash of sd kaart
* mogelijkheid om subpatch te compileren tot een object die meegenomen kan worden in de compilatie van de c++ core, wat de cpu efficientie toen goede komt en waardoor je het gewoon als object kan kiezen in de editor:
    - met flash knop in de editor
        - en altijd optie om originele firmware terug te flashen
* editor openen vanuit flash geheugen van Daisy