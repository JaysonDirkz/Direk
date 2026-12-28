# Stappenplan: de editor naar TypeScript

Voorstel van 2026-12-27. **Stand: stap 0, 1 en 2 zijn af, stap 3 en 4 zijn gebouwd** (branch `typescript`), stap 5 is begonnen.

## Wat het oplevert

Eén editor, als één HTML-bestand van naar schatting 1 MB of minder, die op drie plekken draait:

- op je website;
- vanaf het schijfje van de Daisy (nu staat daar `Direk.exe` van 6,2 MB, alleen voor Windows);
- lokaal op Windows, Mac en Linux, zonder installeren en zonder internet.

De C++-kern op de Daisy, het protocol en het bestandsformaat blijven gelijk. Je patches werken dus in allebei de editors.

**Wat het niet oplost:** verbinden met de Daisy kan niet in elke browser.

| Browser | Verbinden (Web Serial) | Opslaan in een map |
|---|---|---|
| Chrome en Edge op de computer | ja | ja |
| Firefox op de computer | vanaf versie 151, na het toestaan van een add-on | nee, alleen als download |
| Safari, iPhone en iPad | nee | nee |

Chrome op Android lijkt het sinds versie 148 te kunnen, maar dat is niet bevestigd. Zonder verbinding kun je een patch nog wel openen en bekijken.
Bronnen: [caniuse](https://caniuse.com/web-serial), [Mozilla](https://hacks.mozilla.org/2026/05/web-serial-support-in-firefox/),
[web.dev](https://web.dev/blog/web-platform-05-2026), [caniuse over mappen](https://caniuse.com/mdn-api_window_showdirectorypicker).

## Hoe groot het is

De editor is nu 13.961 regels Python (eerder noemde ik ruim 11.000, dat was te laag).

| Deel | Regels | Stap |
|---|---|---|
| Compiler, protocol, boxtekst en bestandsformaat | 5.770 | 1 |
| Tekenen, draden leggen, bediening in boxes, kleuren | 2.668 | 2 |
| Bewerken, muis en toetsen | 3.529 | 3 |
| Daisy, bestanden, hulp | 1.577 | 4 |
| Auto-update, slepen vanuit de Verkenner, versienummer | 417 | 5 (vervalt grotendeels) |

Daarbij komen de tests van canvas en editor: ruim 4.000 regels.

**Tijd:** een ruwe schatting, als ik het doe. Het schrijven zelf is per stap een kwestie van minuten. Testen en fouten zoeken bepalen de duur:
reken op één tot enkele uren per stap. Daar komt jouw tijd bij om elke stap uit te proberen.

## Regels tijdens het omzetten

- Alles gebeurt in een eigen branch. `main` en `Direk.exe` blijven werken tot jij de nieuwe editor goedkeurt.
- Wat de compiler doet precies nabouwen: een verschil met de huidige editor is een fout, tenzij we het afspreken. De tekenstijl niet: daarvoor is de proef de basis.
- `shared/nodes.json` blijft de enige bron voor nodes, limieten en protocol.
- De pagina gebruikt geen internet en geen bibliotheken van anderen. Alleen voor het bouwen zijn `typescript` en `esbuild` nodig.
- Nieuwe functies in de editor wachten bij voorkeur tot na stap 4. Anders moeten ze op twee plekken gebouwd worden.
- De Daisy-kern kan gewoon doorontwikkeld worden, zolang de compiler niet mee hoeft te veranderen.

## De stappen

### Stap 0: voorbereiden

**Wat:** de mappen, het bouwen en een recorder die vastlegt wat de huidige compiler doet: patch erin, bytes eruit, inclusief de volgorde van wijzigingen.
Ook probeer ik de punten onder "Nog uit te zoeken" uit.

**Test:** de opnames opnieuw afspelen met de Python-compiler geeft precies dezelfde bytes, ook in een nieuw proces.

**Klaar als:** de opnames er zijn. De aanpak is al uitgeprobeerd: `test_if.py` alleen levert al 1.404 compilaties op. `test_daisy.py`,
`test_daisysp.py` en je eigen sequencer komen daarbij.

**Stopmoment:** stoppen kost hier vrijwel niets. De opnames blijven bruikbaar als extra test voor de huidige editor.

### Stap 1: de compiler

**Wat:** `nodespec`, `graph`, `devcompile`, `device`, `adopt`, `boxtext`, `patchfile`, `patchpack` en `protocol` in TypeScript, zonder scherm.

**Test:**
- elke opname geeft byte voor byte dezelfde berichten als Python, en dezelfde foutmelding als de patch niet kan;
- duizenden willekeurige patches en wijzigingen, met beide compilers vergeleken;
- elk patchbestand is na openen en opslaan gelijk aan dat van de huidige editor;
- je sequencer: gecompileerd, naar de Daisy en teruggelezen (niets bewaard).

**Klaar als:** er nul verschillen zijn.

**Stopmoment:** dit is het belangrijkste moment om te beslissen. Je ziet er nog niets van op het scherm, maar het moeilijkste deel is dan bewezen.
Lukt nul verschillen niet, dan stoppen we hier.

**Uitkomst:** nul verschillen. De compiler staat in `web/src/core`, `test/test_web.py` vergelijkt hem met Python (zie `DESIGN.md`, sectie 6). Je
sequencer is ermee gecompileerd, naar de Daisy gestuurd en teruggelezen: zelfde programma, zelfde patch. Bewust anders: een patchbestand met `NaN` erin geeft een andere melding (JSON in de browser kent dat niet).

De crashes die de vergelijking in de Python-compiler vond zijn in beide versies opgelost.

### Stap 2: bekijken en bedienen

**Wat:** de proefpagina (`web/proef.html`) wordt een echte weergave, op de compiler van stap 1. De tekenstijl van de proef blijft de basis:
die ziet er beter en vloeiender uit dan de Python-editor, dus die nemen we niet over. De verschillende kleurthema's vervallen: er is één
stijl, die van de proef. Knoppen, sliders en matrices kun je live bedienen.
Boxes veranderen kan nog niet.

**Test:**
- elk soort box, elke bediening en elke subpatch is te zien en te bedienen;
- draden komen bij de goede in- en uitgang uit, ook bij boxes met een vaste maat;
- 2048 boxes en 3000 draden blijven vlot. De proef haalde 48 beelden per seconde met eenvoudige boxes, dat moet 60 worden;
- jij bedient je sequencer ermee.

**Klaar als:** alles uit je patch te zien is en elke bediening werkt.

**Stopmoment:** ook als je hier stopt heb je iets bruikbaars: een bedieningspaneel voor je website en op de Daisy. De Python-editor blijft dan
de plek om te bewerken.

**Gebouwd (2026-12-28):** `py -3 tools/build_web.py` maakt `dist/Direk.html`, één bestand van 745 kB (met stap 3: 820 kB) dat zonder internet werkt.

| Controle | Uitkomst |
|---|---|
| Plaats, maat, tekst en aansluitingen van elke box, vergeleken met de Python-editor | 79.289 controles gelijk; ook je sequencer |
| Elke soort bediening met de muis (los, in matrices, subpatches, if en loop) op een nagemaakte Daisy | 255 keer bediend, stand op de Daisy klopt steeds |
| Een stand sturen zonder te compileren, vergeleken met compileren | dezelfde bytes |
| 2048 boxes en 3000 draden: schuiven, zoomen, van dichtbij schuiven | 60 beelden per seconde in Chrome en Edge, minder dan 1 ms rekenwerk per beeld |
| Je sequencer op de echte Daisy (gegevens doorgegeven via een hulpprogramma) | gelezen in 0,3 s, een knop gedraaid en teruggezet, daarna ongewijzigd |
| Tabblad op de achtergrond | even veel waarden per seconde (334), uitlezen even snel |

- De stilstaande delen worden in tegels getekend door een eigen thread; per beeld komen alleen de standen en waarden eroverheen.

### Stap 3: bewerken

**Wat:** boxes en draden maken, verplaatsen en verwijderen, tekst typen met suggesties, subpatches, loops, kopiëren en plakken, uitlijnen,
ongedaan maken, alle sneltoetsen en menu's. Elke wijziging gaat live naar de Daisy.

**Test:**
- de controles uit `test_canvas.py` en `test_boxtext.py` gelden ook voor de nieuwe versie;
- dezelfde reeks muis- en toetsacties geeft in beide editors dezelfde patch;
- een patch veranderen terwijl er geluid loopt: geen hapering en geen blok te laat;
- jij bouwt er een patch mee.

**Klaar als:** jij een patch kunt bouwen zonder de oude editor te missen.

**Stopmoment:** onhandig om hier te stoppen. Je hebt dan twee editors die allebei bijgehouden moeten worden. Begin alleen aan stap 3 als
stap 4 en 5 ook de bedoeling zijn.

**Gebouwd (2026-12-28):** de bewerkingen staan in `web/src/edit`, los van het scherm.

| Controle | Uitkomst |
|---|---|
| 60 reeksen willekeurige muis- en toetsacties in beide editors | 57.397 controles gelijk, dezelfde patch na elke actie |
| Een patch bouwen in de browser met muis en toetsen, op een nagemaakte Daisy | 73 controles goed; ook na 250 willekeurige bewerkingen heeft de Daisy precies wat er op het scherm staat |
| Op de echte Daisy: je sequencer, 60 keer een box erbij of eraf terwijl hij speelt | geen blok te laat; na alles ongedaan maken dezelfde patch |
| Een box slepen tussen 2048 boxes en 3000 draden | 8 ms rekenwerk per beeld, honderd boxes tegelijk 16 ms |

- Verbind je, dan komt de patch van de Daisy op het scherm en gaat elke wijziging meteen terug. Een bestand of nieuwe patch gaat pas naar de
  Daisy met de knop "Naar de Daisy", en daarna ook live. Bewaren: zie stap 4.
- Klopt de patch even niet, dan blijft de vorige versie spelen; de box met de fout krijgt een rode rand.
- Muis: slepen op een lege plek selecteert, het wiel zoomt, slepen met de middelste of rechter knop schuift, rechtsklikken geeft het menu.
- Toetsen zoals in de Python-editor. Nieuwe patch heeft geen toets maar staat in het menu Bestand. Een subpatch open je met Ctrl+klik.
- De waarde van een draad zie je als je er met de muis op staat. Elke verandering is een zachte witte gloed die een keer van uitgang naar ingang
  loopt, in 0,6 seconde, hoe lang de draad ook is (wens van de gebruiker, 2026-12-28). Verandert de waarde vaker dan vijf keer per seconde, dan gaat wat ertussen valt samen. De Daisy meldt zelf alleen meters en getalboxen; de cellen van de andere draden vraagt de pagina
  op, 20 keer per seconde en alleen van wat in beeld is. Op je sequencer kost dat geen meetbare cpu (17%), ook niet met alle 2048 cellen.
  Een puls die tussen twee vragen valt, zie je niet. Veranderen alle 3000 draden steeds, dan kost de gloed 3 ms rekenwerk per beeld.
- De vergelijking vond ook fouten in de Python-editor (onder andere een subpatch met draden kopiëren, en losse draden na het weghalen van een
  poort); die zijn daar hersteld. Drie soorten verschil zijn aanvaard: twee even dichtbije vrije plekken of uitlijnlijnen, en een liggende slider in een uitgerekte
  matrix, die de Python-editor als staand behandelt.

### Stap 4: de rest

**Wat:** projectmappen en subpatches als bestand, bewaren op de Daisy, MIDI-learn, samplerate en blokgrootte, USB-audio, overbelasting,
rekentijd per box, hulpvenster, voorkeuren en opnieuw verbinden.

**Test:**
- de controles uit `test_subfiles.py`, `test_link.py` en `test_editor_smoke.py`;
- op de Daisy: kabel eruit en erin, een andere USB-indeling, en een kwartier lopen met je sequencer. Bewaren test ik pas na jouw toestemming;
- `SPEC.md` regel voor regel nalopen: alles wat nu werkt, werkt ook in de nieuwe.

**Klaar als:** de lijst uit `SPEC.md` rond is.

**Stopmoment:** je kunt beide editors een tijd naast elkaar gebruiken en later pas overstappen.

**Gebouwd (2026-12-28):**

| Controle | Uitkomst |
|---|---|
| Vergelijking met de Python-compiler, nu ook de controle of een subpatch gelijk is aan zijn bestand | nul verschillen |
| Bewaren, instellingen, opnieuw verbinden, rekentijd, MIDI-learn, meldingen en hulp in de browser, op een nagemaakte Daisy | 60 controles goed |
| Los bestand, projectmap, subpatches als bestand en erin slepen, met een nagemaakte schijf | 37 controles goed |
| Bewaren op de echte Daisy: testpatch, herstart, daarna je sequencer teruggezet | bewaard na 10,2 s; na de herstart dezelfde patch en stand; de sequencer is weer gelijk aan de kopie |
| Een kwartier je sequencer op de echte Daisy, met de pagina open | 0 blokken te laat, nooit verbroken, geen kapotte berichten, hoogste cpu 19% |
| Kabel eruit en na 9 seconden erin, op de echte Daisy | vanzelf weer verbonden, de bewerkte patch ging gewoon verder |
| Andere USB-indeling op de echte Daisy: 4x4, 2x6 en uit | na ongeveer 0,5 s weer verbonden als de browser het apparaat al kent; Windows ziet de goede geluidskaart |

- Bewaren op de Daisy gaat vanzelf, 10 seconden na de laatste wijziging. In het venster "Daisy" kun je dat uitzetten en met een knop bewaren.
  Sluit je de pagina voordat er bewaard is, dan vraagt de browser of je dat zeker weet.
- Zet de Daisy zelf een stand (MIDI, of een draad op een toggle), dan wordt die ook bewaard, maar niet als "nog niet bewaard" getoond.
- Bestanden: een los bestand of een projectmap met `subpatchers/`. Een subpatch die in het bestand nieuwer is, wordt bij opslaan niet
  overschreven; een teken op de box laat dat zien, en rechtsklikken geeft "opnieuw laden" en "opslaan naar bestand".
- Elke USB-indeling heeft een eigen serienummer (`DESIGN.md`), en voor de browser is dat een nieuw apparaat. De eerste keer moet je dus op
  Verbinden klikken en de Daisy opnieuw kiezen; de pagina zegt dat.
- De pagina onthoudt de projectmap niet: na heropenen kies je hem opnieuw. Voor een los bestand op `file://` geldt daarvoor hetzelfde als voor de poort.
- De kleurthema's uit `SPEC.md` vervallen in de webpagina (besluit van de gebruiker); alle andere punten van de editor zijn nagelopen.

### Stap 5: overstappen

**Wat:** het HTML-bestand op het schijfje van de Daisy en klaar voor je website. Op de website met een offline-kopie, zodat de
browser de poort onthoudt en de editor ook zonder internet opent. De Python-editor gaat weg, maar pas als jij dat zegt.
De tests van de C++-kern gebruiken nu de Python-compiler. Die gaan dan de TypeScript-compiler gebruiken, zodat er maar één overblijft.

**Test:** alle 13 suites, de editor geopend vanaf het Daisy-schijfje, en offline in Chrome en Edge.

**Klaar als:** er nog maar één editor is.

**Stopmoment:** tot het weghalen van de Python-editor is alles terug te draaien.

**Gebouwd (2026-12-28):** de map voor je website (`tools/build_web.py --site`) en het schijfbeeld met `Direk.html` en een leesmij (0,9 MB in plaats
van 6,5). In Chrome, Edge en Brave getest: opent zonder website, meldt een nieuwe versie, laat andere pagina's in dezelfde map met rust en is als app
te installeren.

Het schijfje staat op de Daisy: `Direk.html` is teruggelezen gelijk en opent vandaar, en de sequencer bleef ongewijzigd.

De pagina heeft een knop om hem als app te installeren, een knop voor een nieuwe versie, en kan de firmware van de Daisy bijwerken (`README.md`, "Firmware
bijwerken"). Op de echte Daisy (2026-12-28): een beeld
waarin alle 70 sectoren anders waren stond er na 4,7 s op en na 9 s was de pagina weer verbonden; de sequencer die onder protocol 41 bewaard
was kwam uit de flash terug, gelijk aan de kopie, ook na een herstart. Een nieuwe Daisy inrichten (BOOT, WebUSB) en een afgebroken update zijn
alleen op een nagemaakte Daisy getest.

**Nog te doen:** als de gebruiker de Python-editor weg wil: de tests van de kern op de
TypeScript-compiler laten draaien, en dan pas `editor/`, `packaging/` en de vergelijkingen met Python weghalen.

## Waar het mis kan gaan

| Risico | Wat ik eraan doe |
|---|---|
| Python en JavaScript rekenen en ordenen op details anders (afronden, deling bij negatieve getallen, `1` en `1.0`, volgorde van verzamelingen). | De vergelijking op bytes in stap 1 vindt dit. Waar Python een toevallige volgorde gebruikt, maak ik die eerst in Python vast. |
| Expressies worden nu gelezen door Python zelf (`ast`). | Een eigen kleine lezer, met dezelfde goede en foute teksten getest. |
| De patch op de Daisy wordt door de browser net anders ingepakt: je sequencer werd 4.440 in plaats van 4.421 bytes. | Ik vergelijk de uitgepakte inhoud. Een patch die de ruimte helemaal vult, past dan misschien net niet meer. |
| De browser pakt sneltoetsen af (Ctrl+N en Ctrl+W bijvoorbeeld). | Chrome houdt Ctrl+N, Ctrl+T, Ctrl+W en die drie met Shift voor zichzelf (volgens de broncode van Chromium, niet zelf getest). De editor gebruikt die toetsen niet. |
| Een tabblad op de achtergrond wordt door de browser afgeremd. | Gemeten in stap 2: uitlezen en waarden gaan gewoon door. |

## Uitgezocht in stap 0

- Een klein programma met een eigen venster (WebView2, zit in Windows) kan met de seriële poort praten: het toont zelf een keuzevenster en daar
  staat de Daisy in. Een `Direk.exe` rond hetzelfde HTML-bestand kan dus.
- De pagina werkt in Chrome, Edge en Brave. Na het sluiten en opnieuw openen van de browser moet je zelf weer op Verbinden klikken (getest door
  de gebruiker). Dat ligt aan de browser: hij bewaart de toestemming per adres, en voor een los bestand is dat adres altijd `file:///`. Chromium
  keurt dat af (`ContentSettingsPattern` weigert een pad dat alleen `/` is) en bewaart dan niets, zonder melding. De pagina kan daar niets aan doen.
- Staat dezelfde pagina op een webadres, dan onthoudt de browser de poort wel. Gemeten in Chrome met een testprofiel waarin de toestemming al stond:
  los bestand 0 poorten, webadres 1 poort, ook na opnieuw starten. Met een offline-kopie (service worker) opent de pagina daar ook als de server
  uit staat. Op je website kan de editor dus vanzelf verbinden, ook zonder internet zodra je er een keer geweest bent. Dit hoort bij stap 5.
- Verbreken en daarna Verbinden werkte eerst niet: de pagina hield de lees- en schrijfstroom vast, en dan sluit de browser de poort niet. Hersteld;
  de nagemaakte Daisy in de test is nu net zo streng als de browser.
- De projectmap onthoudt de pagina niet (zie stap 4).

## Wat jij nog moet beslissen

1. **Vóór stap 2:** komt op je website de hele editor, of alleen een weergave van een patch? Mijn voorstel: de hele editor, het is hetzelfde bestand.
2. Besloten: nieuwe editorfuncties wachten tot na stap 4.
3. **Vóór stap 5:** wil je een `Direk.exe` houden? Mijn voorstel: alleen als het losse bestand in de praktijk onhandig blijkt.

## Advies

De vraag of het kan is beantwoord: ja, met nul verschillen. Na stap 3 zijn er twee editors om bij te houden; stap 4 en 5 maken daar weer één van.
