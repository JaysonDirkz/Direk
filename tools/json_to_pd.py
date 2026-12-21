"""Zet patches in het oude JSON-formaat om naar .pd (het bestandsformaat van Direk sinds versie 3).

    py -3 tools/json_to_pd.py <bestand of map> ...        (Windows; elders python3)

Een map: alle .json-patches erin (ook in subpatchers/). Elke <naam>.json krijgt een <naam>.pd ernaast; het .json-bestand
blijft staan (weggooien doe je zelf als het .pd-bestand goed opent). Een bestaand .pd-bestand wordt niet overschreven
(tenzij --force). Andere JSON-bestanden (voorkeuren, nodes.json) worden overgeslagen."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "editor"))
from compiler import Graph  # noqa: E402
from pdfile import dict_to_pd, graph_to_pd, pd_to_dict  # noqa: E402


def convert(path, force=False):
    """Geeft een regel tekst over wat er gebeurde."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return f"overgeslagen (onleesbaar: {e}): {path}"
    if not isinstance(data, dict):
        return f"overgeslagen (geen patch): {path}"
    if data.get("subpatch") == 1 and isinstance(data.get("graph"), dict):   # een subpatch-bestand: een abstractie
        g = Graph.from_dict(data["graph"])
        text = graph_to_pd(g.to_dict())
    elif isinstance(data.get("nodes"), list) and data["nodes"] and "uid" in data["nodes"][0]:
        g = Graph.from_dict(data)
        extra = {k: data[k] for k in ("update_hz", "rates") if k in data}
        text = dict_to_pd(dict(g.to_dict(), **extra))
    else:
        return f"overgeslagen (geen patch): {path}"
    Graph.from_dict(pd_to_dict(text))                     # moet weer te lezen zijn
    out = os.path.splitext(path)[0] + ".pd"
    if os.path.exists(out) and not force:
        return f"bestaat al (gebruik --force): {out}"
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    return f"omgezet: {out}"


def main(args):
    force = "--force" in args
    paths = [a for a in args if a != "--force"]
    if not paths:
        print(__doc__)
        return 1
    for p in paths:
        files = [p] if os.path.isfile(p) else [os.path.join(d, f) for d, _, fs in os.walk(p) for f in fs if f.lower().endswith(".json")]
        for f in sorted(files):
            print(convert(f, force))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
