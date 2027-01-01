# Direk

Node-editor (webpagina in TypeScript, `web/`) die patches compileert naar bytecode voor een interpreter op de Daisy Seed (C++, `core/`).
`editor/` is dezelfde compiler in Python: alleen de referentie voor de tests, geen programma. De oude Python-editor staat in de branch `python-editor`.

`SPEC.md` beschrijft wat Direk moet kunnen (de wensen van de gebruiker); houd nieuw werk daaraan.
**Lees en volg `DESIGN.md` bij elke wijziging**: doelplatform, geheugenbudgetten, realtime-regels, taakverdeling editor/MCU,
bytecode/protocol en versiebeleid. Wijkt een wijziging daarvan af, werk `DESIGN.md` dan in dezelfde commit bij en zeg waarom.

- `shared/nodes.json` is de enige bron voor nodetypes, limieten en protocolnummers; genereer daarna `core/direk_types.h`
  (`python3 tools/gen_header.py`) en `NODES.md` (`python3 tools/gen_docs.py`). Bewerk die twee nooit met de hand.
- Draai voor een commit de tests die bij de wijziging horen (tabel in `DESIGN.md`, sectie 6); naar `main` alleen als alles op GitHub slaagt.
- Commentaar en meldingen in het Nederlands, commitberichten in het Engels.
- Is het gevraagde werk af en slagen die tests, commit en push dan zonder te vragen, op een eigen branch. Nooit rechtstreeks naar `main`, en nooit met force.
- Samenvoegen met `main`, flashen en SAVE op de Daisy: eerst vragen.
