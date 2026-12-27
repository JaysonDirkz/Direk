/** De complete patch in de meta-ruimte van de MCU (editor/patchpack.py), en walkFids: de nummering van flatten, ook in subpatches.
 *  Meta: [posities 2 x out_cells][mc-tabel ... tot PATCH_OFF][NGP3][lengte u32][zlib(JSON)]. Alleen als de meta-ruimte groot genoeg is; anders
 *  alleen posities en de mc-tabel. Verwijzingen in de mc-tabel zijn u16: een cel, of VREF + i voor de i-de virtuele box. */
import type { Compiled } from "./compile";
import { cellFid, FLAT_BASE, macroSub, subName, type Graph, type GraphDict } from "./graph";
import { gridCells, GraphError, LOOP_MUL, MAX_LOOP, numArg, SYSTEM_CONSTS, typeOf, type Arg, type Env, type GNode } from "./nodespec";
import type { Region } from "./common";
import { decode, encode } from "./patchfile";
import { viewOf } from "./protocol";
import { pyJson, sortBy, uidCalc, type Uid } from "./py";

export const PATCH_OFF = 8192, VREF = 0x8000;
const MAGIC = [..."NGP3"].map((c) => c.charCodeAt(0));

/** Waar de patch in de meta-ruimte begint, of null als er geen ruimte voor is. */
export const patchOffset = (metaBytes: number): number | null => (metaBytes >= PATCH_OFF + 256 ? PATCH_OFF : null);

/** De waarde van een argument, of null als die (nog) niet uit te rekenen is. */
function known(a: Arg, env: Env): number | null {
  try { return numArg(a, env); } catch (e) {
    if (e instanceof GraphError) return null;
    throw e;
  }
}

/** De namen `env` met de parameterboxen van graph g erbij (zoals flatten; wat niet uit te rekenen is ontbreekt). */
export function withParams(g: Graph, from: Env): Env {
  const env: Env = new Map(from), todo = new Map<string, Arg>();
  for (const n of g.nodes.values()) if (typeOf(n).kind === "param" && n.args.length > 1) todo.set(subName(n)!, n.args[1]);
  for (let more = true; more && todo.size;) {          // ze mogen elkaar gebruiken
    const done = [...todo].map(([k, a]) => [k, known(a, env)] as const).filter((x): x is [string, number] => x[1] !== null);
    for (const [k, v] of done) { env.set(k, v); todo.delete(k); }
    more = done.length > 0;
  }
  return env;
}

/** (nummer in de platte graph, node) voor alle boxes, ook die in subpatches. Een box in een loop-box komt een keer per kopie. */
export function* walkFids(g: Graph, base: Uid | null = null, from: Env = SYSTEM_CONSTS): Generator<[Uid, GNode]> {
  const env = withParams(g, from);
  for (const [u, n] of g.nodes) {
    const f = base === null ? u : uidCalc(base, 1, FLAT_BASE, u), spec = typeOf(n);
    yield [f, n];
    if (spec.grid) for (const [k, c] of gridCells(n).entries()) yield [cellFid(f, k), c];
    if (spec.kind === "macro") {                       // lookup/bank: de nodes waar hij uit bestaat
      yield* walkFids(macroSub(n, f), f, env);
      continue;
    }
    if (!n.sub) continue;
    if (spec.kind !== "loop") {
      const inner: Env = new Map(env);
      for (const [k, a] of Object.entries(n.params ?? {})) {
        const v = known(a, env);
        if (v !== null) inner.set(k, v);
      }
      yield* walkFids(n.sub, f, inner);
      continue;
    }
    let lo: number, hi: number;
    try { [lo, hi] = [Math.trunc(numArg(n.args[1], env)), Math.trunc(numArg(n.args[2], env))]; } catch { continue; }
    for (let k = lo; k < Math.min(hi, lo + MAX_LOOP); k++) yield* walkFids(n.sub, uidCalc(f, 0, LOOP_MUL, k - lo), new Map(env).set(n.args[0] as string, k));
  }
}

/** De bewaarde patch met zijn celindeling. */
export interface PatchRecord { patch: GraphDict; cells: Record<string, number[]>; bufs?: Record<string, number[]>; file?: string }

/** De JSON die in de meta-ruimte komt: {"patch": inhoud van het .direk-bestand, "cells", "bufs", eventueel "file"}. */
export function packText(root: Graph, c: Compiled, bufs: Map<string, Region>, extra: Record<string, unknown> = {}): string {
  const book = { patch: encode(root.toDict()), cells: new Map(sortBy(c.chan, (e) => e[0]).map(([f, cl]) => [String(f), cl])), bufs: new Map(sortBy(bufs, (e) => e[0])), ...extra };
  return pyJson(book, ",", ":");
}

const pipe = async (b: Uint8Array, by: CompressionStream | DecompressionStream) =>
  new Uint8Array(await new Response(new Blob([b as BlobPart]).stream().pipeThrough(by as ReadableWritablePair<Uint8Array<ArrayBuffer>, Uint8Array<ArrayBuffer>>)).arrayBuffer());

/** De complete patch (subpatches, namen, formaten, MIDI-learn) plus de celindeling, gecomprimeerd, voor in de meta-ruimte. */
export async function packPatch(root: Graph, c: Compiled, bufs: Map<string, Region>, extra: Record<string, unknown> = {}): Promise<Uint8Array> {
  const z = await pipe(new TextEncoder().encode(packText(root, c, bufs, extra)), new CompressionStream("deflate")), out = new Uint8Array(8 + z.length);
  out.set(MAGIC);
  viewOf(out).setUint32(4, z.length, true);
  out.set(z, 8);
  return out;
}

/** Omgekeerde van packPatch, uit de hele meta-ruimte; null als er geen (geldige) patch in staat. */
export async function unpackPatch(meta: Uint8Array): Promise<PatchRecord | null> {
  const off = patchOffset(meta.length);
  if (off === null) return null;
  const t = meta.subarray(off), n = viewOf(t).getUint32(4, true);
  if (MAGIC.some((b, i) => t[i] !== b) || 8 + n > t.length) return null;
  try {
    const book = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(await pipe(t.slice(8, 8 + n), new DecompressionStream("deflate"))));
    return book && typeof book === "object" && Object.hasOwn(book, "cells") ? { ...book, patch: decode(book.patch) } : null;
  } catch { return null; }
}
