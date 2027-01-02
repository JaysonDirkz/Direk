# web/: de editor

Een webpagina in TypeScript zonder bibliotheken van anderen; `tools/build_web.py` maakt er een enkel HTML-bestand van. Bovenaan elk bestand staat wat erin zit.

## Waar wat staat (`src/`)

| Map of bestand | Wat |
|---|---|
| `core/` | compiler, protocol, boxtekst en bestandsformaat, zonder scherm. Importeer uit `core/index.ts` |
| `edit/` | bewerken met muis en toetsen, zonder scherm te testen: `state.ts` (toestand, ongedaan maken) <- `change.ts` (bewerkingen) <- `mouse.ts` (de klasse `Canvas`); `boxes.ts` (getypte tekst), `modules.ts` (boxen in en uit een module) |
| `view/` | tekenen: `layout.ts` (waar alles staat), `draw.ts` (standen en waarden, elk beeld), `paint.ts` en `tileworker.ts` (het stilstaande deel, in een eigen thread), `text.ts` (maten en tekst) |
| `main.ts` | knoopt alles aan elkaar: verbinden, bestanden, knoppen en menu's |
| `session.ts` | de patch op de Daisy: ophalen, wijzigingen sturen, bewaren |
| `link.ts`, `targets.ts`, `pc/` | waar een patch op speelt: Web Serial, de keuzes onder Connect, en de kern als WebAssembly in de pagina |
| `firmware.ts`, `dfu.ts`, `setup.ts` | firmware bijwerken, en een nieuwe Daisy inrichten |
| `project.ts` | los bestand of projectmap met `modules/` |
| `panels.ts`, `menu.ts`, `tips.ts`, `footer.ts`, `textfield.ts` | vensters, menu's, uitleg, de balk onderin, het tekstveld |
| `hands.ts`, `learn.ts`, `midi.ts` | muis en toetsen doorgeven, MIDI-learn, MIDI leesbaar maken |

## De compiler staat er twee keer

`src/core/` en `../editor/` moeten precies dezelfde bytes en foutmeldingen geven. Verander je er een, verander dan ook de andere. Namen zijn gelijk, op camelCase na
(`plan_blocks` -> `planBlocks`), en bestanden ook, behalve:

| TypeScript | Python |
|---|---|
| `compile.ts` | `devcompile.py` |
| `common.ts` | `devcommon.py` |
| `dump.ts` | `dumpread.py` |
| `py.ts`, `expr.ts` | geen: wat Python zelf al kan |
| `board.ts`, `pins.ts`, `meta.ts` | geen: alleen in de pagina |

`editor/canvas*.py` en `router.py` horen bij de oude Python-editor; alleen de tests en `tools/convert_patches.py` gebruiken er nog iets van. Nieuwe bediening komt alleen in `src/edit/`.

## Controleren

```sh
npm ci --ignore-scripts                  # een keer, in web/
npm run check                            # typen, in web/ (seconden)
python3 test/test_web.py compiler        # gelijk aan Python: na een wijziging in src/core of editor/
python3 test/test_web.py pagina          # bewerken, en de pagina in Chrome met een nagemaakte Daisy (test/fakedaisy.ts)
python3 tools/build_web.py               # dist/Direk.html, om zelf te bekijken
```

De tests staan in `test/`: `edit.ts` is het bewerken zonder scherm, elke `page*.ts` een onderwerp in de browser.
