"""De complete patch in de meta-ruimte van de MCU (pack_patch, unpack_patch; de mc-tabel ervoor maakt build_mc_table in
device.py), en walk_fids (de nummering van flatten, ook in subpatches)."""
import json
import struct
import zlib

from graph import Compiled, FLAT_BASE, Graph, macro_sub, sub_name
from pdfile import dict_to_pd, pd_to_dict
from nodespec import GraphError, LOOP_MUL, MAX_LOOP, SYSTEM_CONSTS, TYPES, arg_value


# ---- de complete patch in de meta-ruimte ------------------------------------------------------------
# Meta: [posities 2 x out_cells][mc-tabel ... tot PATCH_OFF][NGP2][lengte u32][zlib(Pd-tekst NUL JSON)]. Alleen als de meta-ruimte groot
# genoeg is (16 kB); anders alleen posities en de mc-tabel. Verwijzingen in de mc-tabel zijn u16: een cel, of VREF + i voor de i-de virtuele box.
PATCH_MAGIC = b"NGP2"                                  # NGP2: zlib(Pd-tekst NUL JSON); NGP1: zlib(JSON), alleen nog lezen
OLD_MAGIC = b"NGP1"


PATCH_OFF = 4096


VREF = 0x8000


def patch_offset(meta_bytes: int):
    """Waar de patch in de meta-ruimte begint, of None als er geen ruimte voor is."""
    return PATCH_OFF if meta_bytes >= PATCH_OFF + 256 else None


def walk_fids(g: Graph, base=None, env=None):
    """(nummer in de platte graph, node) voor alle boxes, ook die in subpatches (zelfde nummering als flatten). Een box in
    een loop-box komt een keer per kopie."""
    env = dict(SYSTEM_CONSTS) if env is None else dict(env)
    todo = {sub_name(n): n["args"][1] for n in g.nodes.values() if TYPES[n["type"]]["kind"] == "param" and len(n["args"]) > 1}
    while todo:                                            # de parameterboxen hier (zoals flatten; fouten tellen niet)
        done = {}
        for k, v in todo.items():
            try:
                done[k] = float(arg_value(v, env))
            except GraphError:
                pass
        if not done:
            break
        env.update(done)
        todo = {k: v for k, v in todo.items() if k not in done}
    for u, n in g.nodes.items():
        f = u if base is None else (base + 1) * FLAT_BASE + u
        yield f, n
        if TYPES[n["type"]]["kind"] == "macro":              # lookup/bank: de nodes waar hij uit bestaat (zelfde nummers als flatten)
            yield from walk_fids(macro_sub(n, f), f, env)
            continue
        if n.get("sub") is None:
            continue
        if TYPES[n["type"]]["kind"] != "loop":
            sub_env = dict(env)
            for k, v in (n.get("params") or {}).items():
                try:
                    sub_env[k] = float(arg_value(v, env))
                except GraphError:
                    pass
            yield from walk_fids(n["sub"], f, sub_env)
            continue
        try:
            var, lo, hi = n["args"][0], int(arg_value(n["args"][1], env)), int(arg_value(n["args"][2], env))
        except (GraphError, IndexError, TypeError):
            continue
        for k in range(lo, min(hi, lo + MAX_LOOP)):
            yield from walk_fids(n["sub"], f * LOOP_MUL + (k - lo), dict(env, **{var: k}))


def _uid_tree(g: dict):
    """De uid's per box in bestandsvolgorde, een subgraph als geneste lijst direct na zijn box."""
    out = []
    for n in g["nodes"]:
        out.append(n["uid"])
        if n.get("sub") is not None:
            out.append(_uid_tree(n["sub"]))
    return out


def _restore_uids(g: dict, tree):
    """Zet de uid's van _uid_tree terug in een graph-dict uit pd_to_dict (die nummert 1, 2, ...)."""
    olds, subs, k = [], [], 0
    while k < len(tree):
        olds.append(tree[k])
        if k + 1 < len(tree) and isinstance(tree[k + 1], list):
            subs.append(tree[k + 1])
            k += 2
        else:
            subs.append(None)
            k += 1
    if len(olds) != len(g["nodes"]):
        raise ValueError("uid-lijst past niet bij de patch")
    m = {n["uid"]: int(o) for n, o in zip(g["nodes"], olds)}
    for n, sub in zip(g["nodes"], subs):
        n["uid"] = m[n["uid"]]
        if (n.get("sub") is None) != (sub is None):
            raise ValueError("uid-lijst past niet bij de subpatches")
        if sub is not None:
            _restore_uids(n["sub"], sub)
    for key in ("links", "outlets", "fixed_delays", "block_delays"):
        if key in g:
            g[key] = [[m[l[0]], m[l[1]]] + list(l[2:]) for l in g[key]]
    return g


def pack_patch(root: Graph, c: Compiled, bufs: dict, extra=None) -> bytes:
    """De complete patch (subpatches, namen, formaten, MIDI-learn) plus de celindeling, gecomprimeerd, voor in de meta-ruimte.
    NGP2: [NGP2][lengte u32][zlib(Pd-tekst NUL JSON)]. De Pd-tekst is de patch zoals in een .pd-bestand, zodat elke editor hem
    kan lezen (tot de NUL); de JSON erachter is de boekhouding van deze editor: de uid's (het .pd-bestand nummert de boxes
    opnieuw), de celindeling, de buffers en de bestandsnaam."""
    d = root.to_dict()
    book = {"v": 2, "uids": _uid_tree(d), "cells": {str(f): list(cl) for f, cl in sorted(c.chan.items())},
            "bufs": {k: list(v) for k, v in sorted(bufs.items())}}
    book.update(extra or {})
    body = dict_to_pd(d).encode("utf-8") + b"\0" + json.dumps(book, separators=(",", ":")).encode("utf-8")
    z = zlib.compress(body, 9)
    return PATCH_MAGIC + struct.pack("<I", len(z)) + z


def unpack_patch(meta):
    """Omgekeerde van pack_patch, uit de hele meta-ruimte; None als er geen (geldige) patch in staat. Geeft
    {"patch": graph-dict met de uid's van toen, "cells", "bufs", eventueel "file"}. Leest ook NGP1 (zlib(JSON), van voor .pd)."""
    off = patch_offset(len(meta))
    if off is None:
        return None
    t = bytes(meta[off:])
    if t[:4] not in (PATCH_MAGIC, OLD_MAGIC) or len(t) < 8:
        return None
    n = struct.unpack_from("<I", t, 4)[0]
    if 8 + n > len(t):
        return None
    try:
        body = zlib.decompress(t[8:8 + n])
        if t[:4] == OLD_MAGIC:
            data = json.loads(body.decode("utf-8"))
            return data if isinstance(data, dict) and data.get("v") == 1 and "patch" in data and "cells" in data else None
        text, _, rest = body.partition(b"\0")
        book = json.loads(rest.decode("utf-8"))
        if not isinstance(book, dict) or book.get("v") != 2 or "cells" not in book or "uids" not in book:
            return None
        patch = _restore_uids(pd_to_dict(text.decode("utf-8")), book.pop("uids"))
    except (zlib.error, ValueError, UnicodeDecodeError, KeyError, TypeError, IndexError):
        return None
    for k in ("update_hz", "rates", "file_version"):
        patch.pop(k, None)
    return dict(book, patch=patch)
