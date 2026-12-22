# Pd-external: ligt stil

`[direk/daisy]` is een prototype van een Pd-external die een patch controleert op wat de Daisy kent. Sinds 2026-12-22 wordt hij niet
bijgehouden: alle aandacht gaat naar de node-editor (`editor/`). Deze map is de stand van commit `f2c51de`.

- `direk/daisy_names.h` werd gemaakt door `tools/gen_header.py`; dat gebeurt niet meer, dus nieuwe nodes staan er niet in.
- De editor bewaart patches niet meer als Pd-tekst maar als `.direk` (`editor/patchfile.py`). Pd opent die niet.
