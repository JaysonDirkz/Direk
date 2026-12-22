"""Subpatches als bestanden: een map subpatchers/ naast het patchbestand, een bestand <naam>.direk per subpatch.

Een patch houdt zijn eigen kopie van elke subpatch. Elke subpatch-box onthoudt in "synced" welke versie (een hash van de
inhoud) hij het laatst met zijn bestand deelde. Daarmee is te zien wie er veranderd is:

  - geen bestand                      -> "nieuw"   (wordt bij het opslaan geschreven)
  - inhoud == bestand                 -> "ok"
  - alleen de patch veranderd         -> "lokaal"  (wordt bij het opslaan geschreven)
  - alleen het bestand veranderd      -> "nieuwer" (niet synchroon: het bestand is nieuwer)
  - allebei veranderd (of onbekend)   -> "beide"   (niet synchroon: niets wordt overschreven)
Zonder GUI, zodat het te testen is."""
import hashlib
import os
import re

import patchfile
from compiler import GraphError, INSTANCE_KEYS, TYPES, Graph, sub_name, walk_patchers
from patchfile import EXT

DIR_NAME = "subpatchers"
OUT_OF_SYNC = ("nieuwer", "beide")
TEXT = {"nieuwer": "het bestand is nieuwer", "beide": "de patch en het bestand zijn allebei veranderd"}


def sub_dir(patch_path):
    """De subpatch-map van het project waar het patchbestand in staat."""
    return os.path.join(os.path.dirname(os.path.abspath(patch_path or "patch" + EXT)), DIR_NAME)


def is_project(patch_path):
    """Staat de patch in een projectmap (een map met subpatchers/ erin)?"""
    return bool(patch_path) and os.path.isdir(sub_dir(patch_path))


def project_path(chosen):
    """Opslaan als: het gekozen pad (map + naam). Is de map al een project, dan komt de patch erin; anders wordt het
    een nieuwe projectmap met die naam: <map>/<naam>/<naam>.direk."""
    folder, name = os.path.split(os.path.abspath(chosen))
    name = patchfile.with_ext(name)
    if os.path.isdir(os.path.join(folder, DIR_NAME)):
        return os.path.join(folder, name)
    return os.path.join(folder, name[:-len(EXT)], name)


def file_of(folder, name):
    safe = re.sub(r"[^\w.-]", "_", name or "")
    return os.path.join(folder, safe + EXT)


def _strip(d):
    """De inhoud zonder wat per box eigen is (standen, MIDI-learn) en zonder de boekhouding (synced)."""
    for n in d["nodes"]:
        for k in INSTANCE_KEYS + ("synced",):
            n.pop(k, None)
        if n.get("sub") is not None:
            _strip(n["sub"])
    return d


def content_hash(g):
    """Hash van de inhoud zoals hij in het bestand staat: na opslaan geven de patch en zijn bestand dezelfde hash."""
    return hashlib.md5(patchfile.dumps(_strip(g.to_dict())).encode("utf-8")).hexdigest()[:16]


def read(folder, name):
    """De graph uit <naam>.direk, of None (geen bestand of onleesbaar)."""
    try:
        return Graph.from_dict(patchfile.read(file_of(folder, name)))
    except (OSError, ValueError, KeyError, TypeError, IndexError, GraphError):
        return None


def write(folder, name, g):
    os.makedirs(folder, exist_ok=True)
    patchfile.write(file_of(folder, name), _strip(g.to_dict()))


def names_in(folder):
    """Alle subpatchnamen in de map (voor de suggesties)."""
    try:
        return sorted(f[:-len(EXT)] for f in os.listdir(folder) if f.lower().endswith(EXT))
    except OSError:
        return []


def first_instances(root):
    """{naam: eerste subpatch-box met die naam} (alle boxen met dezelfde naam delen de inhoud)."""
    out = {}
    for _p, _g, n in walk_patchers(root):
        nm = sub_name(n)
        if nm and nm not in out and TYPES[n["type"]]["kind"] == "sub":
            out[nm] = n
    return out


def status(node, folder):
    cur = content_hash(node["sub"])
    fg = read(folder, sub_name(node))
    if fg is None:
        return "nieuw"
    f = content_hash(fg)
    if cur == f:
        return "ok"
    base = node.get("synced")
    if base == f:
        return "lokaal"
    if base == cur:
        return "nieuwer"
    return "beide"


def statuses(root, folder):
    """{naam: status} voor alle subpatches in de patch."""
    return {nm: status(n, folder) for nm, n in first_instances(root).items()}


def mark(root, name, h):
    for _p, _g, n in walk_patchers(root):
        if sub_name(n) == name and TYPES[n["type"]]["kind"] == "sub":
            n["synced"] = h


def save_all(root, folder):
    """Bij het opslaan van de patch: schrijft nieuwe en lokaal veranderde subpatches. Geeft {naam: status} van wat niet
    synchroon is (die blijven zoals ze zijn)."""
    left = {}
    for nm, n in first_instances(root).items():
        st = status(n, folder)
        if st in ("nieuw", "lokaal"):
            write(folder, nm, n["sub"])
            mark(root, nm, content_hash(n["sub"]))
        elif st == "ok":
            mark(root, nm, content_hash(n["sub"]))
        else:
            left[nm] = st
    return left


def save_one(root, folder, name):
    """Rechtsklik 'Opslaan naar bestand': overschrijft het bestand met de versie uit de patch."""
    n = first_instances(root).get(name)
    if n is None:
        return False
    write(folder, name, n["sub"])
    mark(root, name, content_hash(n["sub"]))
    return True


def load_one(root, folder, name, copy_def):
    """Rechtsklik 'Reload from File': alle boxen met die naam krijgen de inhoud uit het bestand."""
    fg = read(folder, name)
    if fg is None:
        return False
    h = content_hash(fg)
    for _p, _g, n in walk_patchers(root):
        if sub_name(n) == name and TYPES[n["type"]]["kind"] == "sub":
            copy_def(fg, n)
            n["synced"] = h
    return True
