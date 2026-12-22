#!/usr/bin/env python3
"""Genereert core/direk_types.h en pd/direk/daisy_names.h uit shared/nodes.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))
from protocol import load_spec  # noqa: E402

def instr_layout(n):
    """Instructie: [op][dst u16][ob u8][state-basis u16?][ingangen u16...][imm?][ruwe bytes]. Geeft (lengte, nstate, nin, imm-limiet).
    ob: bit 7 = per sample (eiland), bit 0..6 = tijdelijke uitgangsbuffer (0x7F = geen)."""
    if n["kind"] in ("const", "mc", "virtual", "sub", "port"):
        return 0, 0, 0, 0
    nin = len(n["inputs"])
    imm = n["imm"]
    return 4 + (2 if n["state"] else 0) + 2 * nin + (1 if imm else 0) + n["immlen"], n["state"], nin, (0 if not imm else 1)

IO_LIMIT = {"adc": "DIREK_NADC", "dac": "DIREK_NDAC"}

def main_daisy():
    """Genereert core/direk_types.h: alle nodetypes (id's als in nodes.json); wat alleen in de editor bestaat krijgt lengte 0."""
    spec = load_spec()
    nodes = spec["nodes"]
    lim = spec["limits"]
    assert [n["id"] for n in nodes] == list(range(len(nodes)))
    assert lim["cells"] <= 0x8000 and lim["out_cells"] <= lim["cells"], "celadressen zijn u16; mc-verwijzingen >= 0x8000 zijn voor virtuele boxes"
    assert lim["pool_fast_bytes"] % 8 == 0 and lim["pool_fast_bytes"] >= 4 * lim["cells"] and lim["pool_big_bytes"] % 8 == 0
    assert (lim["pool_fast_bytes"] + lim["pool_big_bytes"]) // 4 < 1 << 24, "pooladressen zijn 24 bit (woorden van 4 bytes)"
    assert 0 < lim["tmp_bufs"] < 0x7F and lim["cells"] <= 0xFF00 and lim["block_max"] >= 1, "ob-byte en tijdelijke-bufferadressen (0xFF00 + id)"
    assert lim["meta_bytes"] >= 2 * lim["out_cells"] + 2048 and lim["prog_bytes"] <= 65535 and lim["meta_bytes"] <= 65535   # u16 offsets in het protocol
    L = [
        "// GENERATED door tools/gen_header.py uit shared/nodes.json - niet met de hand bewerken",
        "#pragma once",
        "#include <stdint.h>",
        "",
        f"#define DIREK_PROTOCOL_VERSION {spec['protocol_version']}",
        f"#define DIREK_DEFAULT_SAMPLE_RATE {spec['sample_rate']}",
        f"#define DIREK_REPORT_HZ {spec['report_hz']}",
        f"#define DIREK_MAX_CELLS {lim['cells']}",
        f"#define DIREK_OUT_CELLS {lim['out_cells']}",
        f"#define DIREK_MAX_PROG {lim['prog_bytes']}",
        f"#define DIREK_META_BYTES {lim['meta_bytes']}",
        "// standaardgrootte van de geheugenpool (bytes): snel deel (intern RAM, begint met de cellen) en groot deel (SDRAM, met DIREK_POOL_SDRAM)",
        f"#define DIREK_POOL_FAST_DEFAULT {lim['pool_fast_bytes']}u",
        f"#define DIREK_POOL_BIG_DEFAULT {lim['pool_big_bytes']}u",
        f"#define DIREK_NBUF {lim['buffers']}",
        "// blokuitvoering: tijdelijke buffers (ingangsadres DIREK_TMP_ADDR + id, uitgang in de ob-byte) van DIREK_BLOCK_MAX samples;",
        "// process() rekent in stukken van hooguit DIREK_BLOCK_MAX samples",
        f"#define DIREK_TMP_BUFS {lim['tmp_bufs']}",
        f"#define DIREK_BLOCK_MAX {lim['block_max']}",
        "#define DIREK_TMP_ADDR 0xFF00u",
        "#define DIREK_OB_NONE 0x7Fu",
        "#define DIREK_OB_ISLAND 0x80u",
        f"#define DIREK_NADC {spec['io']['adc']}",
        f"#define DIREK_NDAC {spec['io']['dac']}",
    ]
    for group, prefix in (("commands", "DIREK_CMD_"), ("events", "DIREK_EVT_"), ("errors", "DIREK_ERR_")):
        for name, val in spec[group].items():
            L.append(f"#define {prefix}{name} {val}")
    L += ["", "enum NgNodeType {"] + [f"  DIREK_{n['cname']} = {n['id']}," for n in nodes] + ["};", f"#define DIREK_NTYPES {len(nodes)}", ""]
    on = [("pc" not in n["targets"]) for n in nodes]
    lay = [instr_layout(n) if on[i] else (0, 0, 0, 0) for i, n in enumerate(nodes)]
    assert max(x[0] for x in lay) <= 255
    L.append("static const uint8_t DIREK_ILEN[DIREK_NTYPES] = {" + ", ".join(str(x[0]) for x in lay) + "};")
    L.append("static const uint8_t DIREK_NSTATE[DIREK_NTYPES] = {" + ", ".join(str(x[1]) for x in lay) + "};")
    L.append("static const uint8_t DIREK_NIN[DIREK_NTYPES] = {" + ", ".join(str(x[2]) for x in lay) + "};")
    L.append("static const uint8_t DIREK_IMMLIM[DIREK_NTYPES] = {" + ", ".join(IO_LIMIT[n["imm"]["io"]] if (n["imm"] and on[i]) else "0" for i, n in enumerate(nodes)) + "};")
    L.append("// aantal uitgangscellen (dst, dst+1, ...): 1, of meer bij een node met meerdere uitgangen (midi.in)")
    L.append("static const uint8_t DIREK_NOUT[DIREK_NTYPES] = {" + ", ".join(str(max(1, len(n["outs"]))) for n in nodes) + "};")
    dsp = [bool(n.get("dsp")) for n in nodes]
    first = next((i for i, d in enumerate(dsp) if d), len(nodes))
    assert all(dsp[first:]), "DaisySP-nodes staan achteraan in nodes.json"
    assert all(n["immlen"] == 3 + len(n["strs"]) and not n["state"] and not n["imm"] for n in nodes if n.get("dsp"))
    L.append("// DaisySP-nodes (alleen met -DDIREK_DAISYSP en core/EngineDaisySP.cpp): [op][dst][ob][ingangen...][adres u24][buffer-id?]")
    L.append(f"#define DIREK_DSP_FIRST {first}")
    L.append(f"#define DIREK_DSP_MAXIN {max([len(n['inputs']) for n in nodes if n.get('dsp')] or [1])}")
    L.append("// alle nodetypes van de kern (geen DaisySP, geen IF_SKIP: die springt en staat zelf in de uitvoerlus): X(DIREK_ADD) X(DIREK_SUB) ...")
    L.append("#define DIREK_CORE_OPS(X) " + " ".join(f"X(DIREK_{n['cname']})" for i, n in enumerate(nodes) if lay[i][0] and not dsp[i] and n["cname"] != "IF_SKIP"))
    nb = (len(nodes) + 7) // 8

    def bitmap(sel):
        return [sum(1 << k for k in range(8) if 8 * b + k < len(nodes) and sel[8 * b + k]) for b in range(nb)]
    L.append("// PONG: welke nodetypes deze firmware kent (bitmap, bit i = type i); de DaisySP-nodes alleen met DIREK_DAISYSP")
    L.append(f"#define DIREK_BITMAP_BYTES {nb}")
    L.append("static const uint8_t DIREK_SUPPORTED[DIREK_BITMAP_BYTES] = {" + ", ".join(str(b) for b in bitmap([o and not d for o, d in zip(on, dsp)])) + "};")
    L.append("static const uint8_t DIREK_SUPPORTED_DSP[DIREK_BITMAP_BYTES] = {" + ", ".join(str(b) for b in bitmap([o and d for o, d in zip(on, dsp)])) + "};")
    out = ROOT / "core" / "direk_types.h"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("geschreven:", out, f"({len(nodes)} nodetypes, {sum(on)} op de MCU, waarvan {sum(dsp)} DaisySP)")

def main_pd():
    """Genereert pd/direk/daisy_names.h: de objectnamen die [direk/daisy] goedkeurt (wat de Daisy kent): alle Direk-namen,
    hun aliassen en Pd-/cyclone-namen (nodes.json, plus de types die alleen in de editor bestaan), en wat het .pd-bestand
    verder gebruikt (subpatches, Pd-GUI-objecten, draadvertragingen, [sig~] voor een constante)."""
    from nodespec import LOOKUP
    from pdfile import WIRE_Z, WIRE_ZB, META
    extra = ["pd", "inlet", "outlet", "sig~", "tgl", "bng", "vsl", "nbx", "vu", WIRE_Z, WIRE_ZB, META, "daisy"]
    names = sorted(set(LOOKUP) | set(extra))
    def c_str(n):
        return '"' + n.replace("\\", "\\\\").replace('"', '\\"') + '"'
    L = ["// Gegenereerd door tools/gen_header.py uit shared/nodes.json -- niet met de hand bewerken.",
         "// De objectnamen die [direk/daisy] goedkeurt: wat de Daisy kent (Direk-namen, aliassen, Pd-/cyclone-namen).",
         "static const char *direk_names[] = {"]
    L += ["    " + ", ".join(c_str(n) for n in names[i:i + 8]) + "," for i in range(0, len(names), 8)]
    L += ["    0", "};"]
    out = ROOT / "pd" / "direk" / "daisy_names.h"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("geschreven:", out, f"({len(names)} namen)")

def main():
    main_daisy()
    main_pd()

if __name__ == "__main__":
    main()
