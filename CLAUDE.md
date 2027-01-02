# Direk

Node-editor (webpagina in TypeScript, `web/`) die patches compileert naar bytecode voor een interpreter op de Daisy Seed (C++, `core/`).
`editor/` is dezelfde compiler in Python: alleen de referentie voor de tests, geen programma. De oude Python-editor staat in de branch `python-editor`.

`SPEC.md` beschrijft wat Direk moet kunnen (de wensen van de gebruiker); houd nieuw werk daaraan.
**Lees en volg `DESIGN.md` bij elke wijziging**: doelplatform, geheugenbudgetten, realtime-regels, taakverdeling editor/MCU,
bytecode/protocol en versiebeleid. Wijkt een wijziging daarvan af, werk `DESIGN.md` dan in dezelfde commit bij en zeg waarom.

Waar wat staat: `README.md` (Mappen). Werk je in `web/` of `core/`, lees dan eerst `web/CLAUDE.md` of `core/CLAUDE.md`: welk bestand je nodig hebt, wat er mee moet veranderen en welke test erbij hoort.
Zoek gericht in `DESIGN.md` en `README.md` (bedieningshulp en de geschiedenis van het protocol): ze zijn lang.

- `shared/nodes.json` is de enige bron voor nodetypes, limieten en protocolnummers; genereer daarna `core/direk_types.h`
  (`python3 tools/gen_header.py`) en `NODES.md` (`python3 tools/gen_docs.py`). Bewerk die twee nooit met de hand.
- Test lokaal alleen wat je nodig hebt om te weten of je wijziging werkt; CI draait alles bij elke push naar een branch met een pull request (`DESIGN.md`, sectie 6).
- Werk is pas af als CI slaagt. Voor het flashen: lokaal bouwen, en bij een wijziging in de kern eerst de tests van de kern.
- Alles wat de gebruiker in de app ziet is Engels (ook `shared/nodes.json`, foutmeldingen en voorbeelden); commentaar en documentatie in het Nederlands, commitberichten in het Engels.
- Commit, push, maak een pull request en voeg hem samen zonder te vragen, op een eigen branch en alleen met een geslaagde CI. Nooit rechtstreeks naar `main`, en nooit met force.
- Flashen, herstarten en SAVE op de Daisy mogen zonder te vragen. Vraag wel eerst wat er op de in- en uitgangen zit, en zet de patch van de gebruiker daarna terug.
