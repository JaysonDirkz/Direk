"""De complete patch in de meta-ruimte van de MCU (pack_patch, unpack_patch; de mc-tabel ervoor maakt build_mc_table in
device.py), en walk_fids (de nummering van flatten, ook in subpatches)."""
import json
import struct
import zlib

from graph import Compiled, FLAT_BASE, cell_fid, Graph, macro_sub, sub_name
from nodespec import grid_cells, GraphError, LOOP_MUL, MAX_LOOP, SYSTEM_CONSTS, TYPES, arg_value
from patchfile import decode, encode


# ---- de complete patch in de meta-ruimte ------------------------------------------------------------
# Meta: [posities 2 x out_cells][mc-tabel ... tot PATCH_OFF][NGP3][lengte u32][zlib(JSON)]. Alleen als de meta-ruimte groot
# genoeg is (24 kB); anders alleen posities en de mc-tabel. Verwijzingen in de mc-tabel zijn u16: een cel, of VREF + i voor de i-de virtuele box.
PATCH_MAGIC = b"NGP3"                                  # de patch zoals in een .direk-bestand (patchfile.encode)


PATCH_OFF = 8192


VREF = 0x8000


def patch_offset(meta_bytes: int):
    """Waar de patch in de meta-ruimte begint, of None als er geen ruimte voor is."""
    return PATCH_OFF if meta_bytes >= PATCH_OFF + 256 else None


def with_params(g: Graph, env):
    """De namen `env` met de parameterboxen van graph g erbij (zoals flatten; wat niet uit te rekenen is ontbreekt)."""
    env = dict(env)
    todo = {sub_name(n): n["args"][1] for n in g.nodes.values() if TYPES[n["type"]]["kind"] == "param" and len(n["args"]) > 1}
    while todo:                                            # ze mogen elkaar gebruiken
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
    return env


def walk_fids(g: Graph, base=None, env=None):
    """(nummer in de platte graph, node) voor alle boxes, ook die in subpatches (zelfde nummering als flatten). Een box in
    een loop-box komt een keer per kopie."""
    env = with_params(g, SYSTEM_CONSTS if env is None else env)
    for u, n in g.nodes.items():
        f = u if base is None else (base + 1) * FLAT_BASE + u
        yield f, n
        if TYPES[n["type"]].get("grid"):                     # de cellen van een matrix (zie cell_fid)
            for k, c in enumerate(grid_cells(n)):
                yield cell_fid(f, k), c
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


def pack_patch(root: Graph, c: Compiled, bufs: dict, extra=None) -> bytes:
    """De complete patch (subpatches, namen, formaten, MIDI-learn) plus de celindeling, gecomprimeerd, voor in de meta-ruimte.
    De JSON is {"patch": inhoud van het .direk-bestand, "cells", "bufs", eventueel "file"}."""
    book = {"patch": encode(root.to_dict()), "cells": {str(f): list(cl) for f, cl in sorted(c.chan.items())},
            "bufs": {k: list(v) for k, v in sorted(bufs.items())}}
    book.update(extra or {})
    z = zlib.compress(json.dumps(book, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9)
    return PATCH_MAGIC + struct.pack("<I", len(z)) + z


def unpack_patch(meta):
    """Omgekeerde van pack_patch, uit de hele meta-ruimte; None als er geen (geldige) patch in staat. Geeft
    {"patch": graph-dict, "cells", "bufs", eventueel "file"}."""
    off = patch_offset(len(meta))
    if off is None:
        return None
    t = bytes(meta[off:])
    if t[:4] != PATCH_MAGIC or len(t) < 8:
        return None
    n = struct.unpack_from("<I", t, 4)[0]
    if 8 + n > len(t):
        return None
    try:
        book = json.loads(zlib.decompress(t[8:8 + n]).decode("utf-8"))
        if not isinstance(book, dict) or "cells" not in book:
            return None
        patch = decode(book.get("patch"))
    except (zlib.error, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return None
    return dict(book, patch=patch)
