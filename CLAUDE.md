# Direk

Node-editor (Python, `editor/`) die patches compileert naar bytecode voor een interpreter op de Daisy Seed (C++, `core/`).

`SPEC.md` beschrijft wat Direk moet kunnen (de wensen van de gebruiker); houd nieuw werk daaraan.
**Lees en volg `DESIGN.md` bij elke wijziging**: doelplatform, geheugenbudgetten, realtime-regels, taakverdeling editor/MCU,
bytecode/protocol en versiebeleid. Wijkt een wijziging daarvan af, werk `DESIGN.md` dan in dezelfde commit bij en zeg waarom.

- `shared/nodes.json` is de enige bron voor nodetypes, limieten en protocolnummers; genereer daarna `core/direk_types.h`
  (`python3 tools/gen_header.py`) en `NODES.md` (`python3 tools/gen_docs.py`). Bewerk die twee nooit met de hand.
- Draai voor elke commit alle tests (lijst in `DESIGN.md`, sectie 6).
- Commentaar en meldingen in het Nederlands, commitberichten in het Engels.
