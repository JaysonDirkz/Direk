/** Wat er naast het programma op de Daisy bewaard wordt (editor/ed_device.py, meta_bytes): de plek van elke box, de mc-tabel, en als er ruimte
 *  is de complete patch met subpatches, namen en MIDI-learn. */
import type { Compiled } from "./compile";
import { buildMcTable, type Device } from "./device";
import { flatten, type Graph } from "./graph";
import { typeOf } from "./nodespec";
import { packPatch, patchOffset } from "./patchpack";
import { pyRound } from "./py";

/** lost: wat er niet in paste, voor een melding. c is de laatste compilatie van root op dev. De patch wordt meteen gelezen: wat er daarna aan
 *  verandert telt niet mee. */
export async function metaBytes(root: Graph, c: Compiled, dev: Device, file: string): Promise<{ meta: Uint8Array; lost: string }> {
  const meta = new Uint8Array(dev.metaBytes), out = dev.outCells, off = patchOffset(meta.length), [flat] = flatten(root), packed = packPatch(root, c, dev.layout.bufs, file ? { file } : {});
  let lost = "";
  for (const [u, cell] of c.outCell) {
    const pos = root.nodes.get(u)?.pos;                // nooit 0: (0, 0) betekent geen box
    if (pos && cell < out) meta.set(pos.map((v) => Math.max(1, Math.min(255, pyRound(v / 16)))), 2 * cell);
  }
  if ([...flat.nodes].every(([u, n]) => c.chan.has(u) || typeOf(n).kind === "virtual")) {
    const table = buildMcTable(flat, c, (off ?? meta.length) - 2 * out);
    if (table) meta.set(table, 2 * out);
    else lost = "de bus-boxen zijn te groot om terug te lezen van de Daisy: daar worden het gewone boxen";
  }
  if (off !== null) {
    const p = await packed;
    if (p.length <= meta.length - off) meta.set(p, off);
    else lost = `de patch is te groot om compleet op de Daisy te bewaren (${p.length} van ${meta.length - off} bytes): hij speelt wel, maar teruglezen geeft losse boxen zonder subpatches`;
  }
  return { meta, lost };
}
