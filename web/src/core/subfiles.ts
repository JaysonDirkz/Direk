/** Modules als bestanden (editor/subfiles.py): naast de patch een map modules/ met een bestand <naam>.direk per module.
 *
 *  Een patch houdt zijn eigen kopie. Elke module-box onthoudt in `synced` welke versie (een hash van de inhoud) hij het laatst met zijn bestand
 *  deelde; daarmee is te zien wie er veranderd is:
 *    geen bestand -> nieuw; gelijk -> ok; alleen de patch veranderd -> lokaal; alleen het bestand -> nieuwer; allebei (of onbekend) -> beide.
 *  Opslaan schrijft nieuw en lokaal; voor nieuwer en beide vraagt de editor het eerst. */
import { copyDef, INSTANCE_KEYS, subName, walkPatchers, type Graph, type GraphDict } from "./graph";
import { typeOf, type GNode } from "./nodespec";
import { dumps } from "./patchfile";

/** De map met de modules van een project; de tweede is van oudere projecten en blijft daar in gebruik. */
export const SUB_DIRS = ["modules", "subpatchers"];
export type SubState = "nieuw" | "ok" | "lokaal" | "nieuwer" | "beide";
export const SUB_TEXT: Partial<Record<SubState, string>> = { nieuwer: "het bestand is nieuwer", beide: "de patch en het bestand zijn allebei veranderd" };
/** De bestanden van een project, zoals ze nu op schijf staan. */
export interface SubFiles { read(name: string): Graph | null; names(): string[]; dir: string;
  /** De hash van wat we zelf in dit bestand schreven: staat dat er nog, dan is het niet van een ander (na Ctrl+Z klopt `synced` niet meer). */
  wrote?(name: string): string | undefined }

/** De bestandsnaam van een module, zonder .direk. */
export const fileName = (name: string): string => name.replace(/[^\p{L}\p{N}_.-]/gu, "_");

function strip(d: GraphDict): GraphDict {
  return { ...d, nodes: d.nodes.map((n) => {
    const out = { ...n };
    for (const k of [...INSTANCE_KEYS, "synced"] as const) delete out[k];
    if (out.sub) out.sub = strip(out.sub);
    return out;
  }) };
}
/** De inhoud van het bestand: zonder standen, MIDI-learn en `synced`. */
export const subText = (g: Graph): string => dumps(strip(g.toDict()));
export const contentHash = (g: Graph): string => md5(new TextEncoder().encode(subText(g))).slice(0, 16);

const subs = (root: Graph): GNode[] => walkPatchers(root).map(([, , n]) => n).filter((n) => typeOf(n).kind === "sub" && subName(n));
/** naam -> de eerste box met die naam (alle boxen met dezelfde naam delen de inhoud). */
export function firstSubs(root: Graph): Map<string, GNode> {
  const out = new Map<string, GNode>();
  for (const n of subs(root)) if (!out.has(subName(n)!)) out.set(subName(n)!, n);
  return out;
}
export function subState(n: GNode, files: SubFiles): SubState {
  const file = files.read(subName(n)!);
  if (!file) return "nieuw";
  const mine = contentHash(n.sub!), theirs = contentHash(file);
  return mine === theirs ? "ok" : n.synced === theirs || files.wrote?.(subName(n)!) === theirs ? "lokaal" : n.synced === mine ? "nieuwer" : "beide";
}
export const subStates = (root: Graph, files: SubFiles): Map<string, SubState> => new Map([...firstSubs(root)].map(([k, n]) => [k, subState(n, files)]));
/** Onthoudt bij alle boxen met deze naam dat ze gelijk zijn aan hun bestand. */
export function markSub(root: Graph, name: string, hash: string) { for (const n of subs(root)) if (subName(n) === name) n.synced = hash; }
/** Alle boxen met deze naam krijgen de inhoud van het bestand. */
export function reloadSub(root: Graph, name: string, file: Graph) {
  const hash = contentHash(file);
  for (const n of subs(root)) {
    if (subName(n) !== name) continue;
    copyDef(file, n);
    n.synced = hash;
  }
}

const S = [7, 12, 17, 22, 5, 9, 14, 20, 4, 11, 16, 23, 6, 10, 15, 21], K = Int32Array.from({ length: 64 }, (_, i) => Math.floor(Math.abs(Math.sin(i + 1)) * 2 ** 32));
export function md5(data: Uint8Array): string {
  const len = ((data.length + 72) >> 6) << 6, all = new Uint8Array(len), v = new DataView(all.buffer), h = Int32Array.of(0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476);
  all.set(data);
  all[data.length] = 0x80;
  v.setUint32(len - 8, data.length << 3, true);
  v.setUint32(len - 4, data.length >>> 29, true);
  for (let at = 0; at < len; at += 64) {
    let [a, b, c, d] = h;
    for (let i = 0; i < 64; i++) {
      const r = i >> 4, f = r === 0 ? (b & c) | (~b & d) : r === 1 ? (d & b) | (~d & c) : r === 2 ? b ^ c ^ d : c ^ (b | ~d), g = r === 0 ? i : r === 1 ? (5 * i + 1) & 15 : r === 2 ? (3 * i + 5) & 15 : (7 * i) & 15;
      const x = (a + f + K[i] + v.getInt32(at + 4 * g, true)) | 0, s = S[4 * r + (i & 3)];
      [a, d, c, b] = [d, c, b, (b + ((x << s) | (x >>> (32 - s)))) | 0];
    }
    h[0] += a; h[1] += b; h[2] += c; h[3] += d;
  }
  return [...new Uint8Array(h.buffer)].map((x) => x.toString(16).padStart(2, "0")).join("");
}
