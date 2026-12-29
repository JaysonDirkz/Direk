/** Compilatie naar het MCU-programma (editor/device.py): Device houdt de celindeling en de pool bij (zie compile.ts) en maakt de berichten
 *  die alleen de verschillen sturen. Het overnemen van wat er al op de MCU staat zit in adopt.ts. */
import { DeviceAdopt } from "./adopt";
import { Layout, sizeTxt, type Region } from "./common";
import { Compilation, controlCells, type Compiled } from "./compile";
import { flatten, type Graph, type Part } from "./graph";
import { GraphError, LIM, mcRole, NBUF, numArg, splitArgs, typeOf, ZB_WORDS, type GNode, type Spec } from "./nodespec";
import { VREF } from "./patchpack";
import { MEM_WRITE_MAX, msgMemWrite, msgProgCommit, msgProgWrite, msgReset, PROG_CHUNK, SPEC, type Gpio, type Pong } from "./protocol";
import { linkKey, LinkMap, LinkSet, pyRound, sorted, sortBy, type Link, type Uid } from "./py";

export type { Compiled } from "./compile";

const sameBytes = (a: Uint8Array, b: Uint8Array): boolean => a.length === b.length && a.every((v, i) => v === b[i]);

/** Beheert de celindeling en de bijbehorende berichten voor een MCU. */
export class Device extends DeviceAdopt {
  outCells = LIM.out_cells;
  cells = LIM.cells;
  progBytes = LIM.prog_bytes;
  metaBytes = LIM.meta_bytes;
  supported: Set<number> | null = null;                // null = alles; anders de type-id's uit PONG
  poolFast = LIM.pool_fast_bytes;                      // de pool van de MCU (bytes): snel deel (begint met de cellen) en groot deel
  poolBig = LIM.pool_big_bytes;
  dspSize = new Map(SPEC.nodes.filter((n) => n.dsp).map((n) => [n.id, n.dsp!.size]));   // bytes per DaisySP-object

  gpio: Gpio | null = null;                            // de vrije pinnen uit PONG; null = onbekend

  constructor() {
    super();
    this.layout = new Layout(this.cells);
  }

  /** Past limieten en ondersteunde nodetypes aan op wat de MCU in PONG meldt. */
  configure(pong: Pick<Pong, "out_cells" | "cells" | "prog_bytes" | "supported"> & Partial<Pong>) {
    this.outCells = pong.out_cells;
    this.cells = pong.cells;
    this.progBytes = pong.prog_bytes;
    this.metaBytes = pong.meta_bytes ?? LIM.meta_bytes;
    this.supported = new Set(pong.supported);
    this.gpio = pong.gpio ?? null;
    this.poolFast = pong.pool_fast ?? this.poolFast;
    this.poolBig = pong.pool_big ?? this.poolBig;
    if (pong.dsp_size) this.dspSize = new Map(pong.dsp_size);
    this.reset();
  }

  /** Vergeet alles wat de MCU zou hebben (nieuwe sessie): het volgende frames() begint met RESET. */
  reset() {
    this.layout = new Layout(this.cells);
    this.needReset = true;
    this.sent = null;
  }

  // ---- compileren ---------------------------------------------------------------------------------------------------------
  compile(graph: Graph, dry = false): Compiled {
    const s = this.layout.clone(), prov = new LinkMap<Part[]>(), [flat, owner] = flatten(graph, prov);
    let c: Compiled;
    try { c = new Compilation(this, flat, s).run(); } catch (e) {
      if (e instanceof GraphError && e.uid !== null && owner.has(e.uid)) {   // een fout binnen een module: meld hem op de module-box
        e.innerUid = e.uid;
        e.uid = owner.get(e.uid)!;
      }
      throw e;
    }
    c.owner = owner;
    for (const [fl, parts] of prov) {                  // draden uit het blokdeel (of een vaste waarde): die staan binnen een blok stil
      if (!c.ctrl.has(fl[0]) && typeOf(flat.node(fl[0])).kind !== "const") continue;
      for (const [g, l] of parts) {
        if (!c.blockWires.has(g)) c.blockWires.set(g, new LinkSet());
        c.blockWires.get(g)!.add(l);
      }
    }
    for (const fl of c.delays) {                       // de vertraagde draden terug naar de (sub)graphs
      for (const [g, l] of prov.get(fl) ?? []) {
        if (!c.delayWires.has(g)) c.delayWires.set(g, new LinkSet());
        c.delayWires.get(g)!.add(l);
      }
    }
    const flatWire = c.wire, flatOf = new Map<Graph, Map<string, Link>>();   // getekende draad -> de (eerste) platte draad waar hij in zit
    for (const [fl, parts] of prov) {
      for (const [g, l] of parts) {
        let m = flatOf.get(g);
        if (!m) flatOf.set(g, (m = new Map()));
        if (!m.has(linkKey(l))) m.set(linkKey(l), fl);
      }
    }
    c.wire = (g, l) => { const fl = flatOf.get(g)?.get(linkKey(l)); return fl ? flatWire(g, fl) : []; };
    const unused = new Set([...s.free, ...s.pend]);    // pend: net vrijgekomen, dit programma gebruikt ze niet meer
    c.cellsUsed = this.cells - unused.size;
    c.boxesUsed = this.outCells - [...unused].filter((x) => x < this.outCells).length;
    if (!dry) this.layout = s;
    return c;
  }

  // ---- de pool ------------------------------------------------------------------------------------------------------------
  /** Woorden (4 bytes, even aantal) die een DaisySP-object van dit type op de MCU inneemt. */
  dspWords(type: number): number { return Math.floor(((this.dspSize.get(type) ?? 0) + 7) / 8) * 2; }

  /** Alles wat de indeling in de pool zet, na de cellen. */
  regions(s: Layout = this.layout): Region[] {
    return [...s.bufs.values(), ...[...s.dsp.values()].map((d): Region => [d.at, this.dspWords(d.type)]), ...[...s.bw].map(([, v]): Region => [v.at, ZB_WORDS])];
  }

  /** [bytes in gebruik, bytes in de pool]: cellen, objecten en buffers. */
  memUsage(): [number, number] {
    return [4 * this.regions().reduce((t, r) => t + r[1], this.cells), this.poolFast + this.poolBig];
  }

  /** Laagste vrije, even adres voor n woorden in het snelle of grote deel (voorkeur eerst); null als het nergens past. */
  private place(busy: Region[], n: number, fastFirst: boolean): number | null {
    const f = Math.floor(this.poolFast / 4), even = (x: number) => x + (x & 1);
    const parts = [[even(this.cells), f], [f, f + Math.floor(this.poolBig / 4)]], taken = sortBy(busy, (b) => b);
    for (const [lo, hi] of fastFirst ? parts : parts.reverse()) {
      let at = lo;
      for (const [a, e] of taken) {
        if (e <= at) continue;
        if (a >= at + n) break;
        at = even(e);
      }
      if (at + n <= hi) return at;
    }
    return null;
  }

  /** Geeft n woorden uit en zet ze in busy ([begin, eind]). */
  alloc(busy: [number, number][], n: number, fastFirst: boolean, what: string, uid: Uid): number {
    const at = this.place(busy, n, fastFirst);
    if (at === null) {
      const [used, cap] = this.memUsage();
      throw new GraphError(`het geheugen van de MCU is vol: ${what} (${sizeTxt(4 * n)}) past niet (${sizeTxt(used)} van ${sizeTxt(cap)} in gebruik)`, uid);
    }
    busy.push([at, at + n]);
    return at;
  }

  /** Plaatst de buffers in de pool en geeft naam -> id. Een buffer houdt zijn plek en inhoud zolang zijn grootte gelijk blijft. */
  placeBuffers(g: Graph, real: Uid[], specOf: (u: Uid) => Spec, s: Layout, busy: [number, number][]): Map<string, number> {
    const decl = new Map<string, { u: Uid; size: number }>();
    for (const u of real) {
      if (specOf(u).name !== "buffer") continue;
      const args = g.node(u).args, name = args[0] as string, nums = splitArgs(args)[1];
      if (decl.has(name)) throw new GraphError(`buffer '${name}' is al gedeclareerd`, u);
      decl.set(name, { u, size: Math.trunc(nums.length ? nums[0]! : specOf(u).nums[0].default) });
    }
    if (decl.size > NBUF) throw new GraphError(`maximaal ${NBUF} buffers`);
    const names = sorted(decl.keys()), now = new Map<string, Region>();
    for (const [name, { size }] of decl) {
      const prev = s.bufs.get(name);
      if (prev?.[1] === size) now.set(name, prev);
    }
    for (const name of names) {
      const { u, size } = decl.get(name)!;
      if (!now.has(name)) now.set(name, [this.alloc(busy, size, false, `buffer '${name}'`, u), size]);
    }
    s.bufs = now;
    return new Map(names.map((n, i) => [n, i]));
  }

  // ---- berichten ----------------------------------------------------------------------------------------------------------
  /** Bytes om te versturen, in volgorde. Roep dit direct na compile() aan, en alleen als de verbinding er is. */
  frames(c: Compiled): Uint8Array[] {
    const out = this.needReset ? [msgReset()] : [], old = this.sent;
    this.needReset = false;
    out.push(...this.writeFrames(c.writes));
    if (old && sameBytes(old.prog, c.program) && old.watch === c.watchN && old.ctrl === c.ctrlLen) return out;
    // De MCU heeft een programmabuffer en staat stil tussen de eerste PROG_WRITE en de COMMIT: stuur alleen de stukken die veranderd zijn.
    for (let off = 0; off < c.program.length; off += PROG_CHUNK) {
      const now = c.program.subarray(off, off + PROG_CHUNK);
      if (!old || !sameBytes(old.prog.subarray(off, off + PROG_CHUNK), now)) out.push(msgProgWrite(off, now));
    }
    out.push(msgProgCommit(c.program.length, c.watchN, c.ctrlLen));
    this.sent = { prog: c.program, watch: c.watchN, ctrl: c.ctrlLen };
    return out;
  }

  /** Alleen standen die veranderd zijn, zonder te compileren: [nummer in de platte graph, box in de patch]. Geeft dezelfde berichten als
   *  compile() en frames(); `c` is de laatste compilatie, en die moet al verstuurd zijn. */
  turn(c: Compiled, changed: Iterable<readonly [Uid, GNode]>): Uint8Array[] {
    const { shadow } = this.layout, writes = new Map<number, number>();
    for (const [f, { val, hits, touch, cells }] of changed) {
      const n = c.flat.nodes.get(f);
      if (!n) continue;
      Object.assign(n, { val, hits, touch }, cells ? { cells: cells.map((x) => ({ ...x })) } : {});
      for (const [cell, raw] of controlCells(this.layout, f, n, typeOf(n)).mine) {
        if (shadow.get(cell) === raw) continue;
        writes.set(cell, raw);
        shadow.set(cell, raw);
      }
    }
    return this.writeFrames(sortBy(writes, (w) => w[0]));
  }

  /** De waarden voor in de cellen, op adres; opvolgende cellen samen in een bericht. */
  private writeFrames(writes: [number, number][]): Uint8Array[] {
    const out: Uint8Array[] = [];
    // Cellen die de editor beheert (shadow: constanten, standen, triggers) bewaart de MCU bij SAVE; de rest krijgt alleen een beginwaarde.
    let run: { at: number; vals: number[]; keep: boolean } | null = null;
    const flush = () => { if (run) out.push(msgMemWrite(run.at, run.vals, run.keep)); };
    for (const [addr, raw] of writes) {
      const keep = this.layout.shadow.has(addr);
      if (run && addr === run.at + run.vals.length && run.vals.length < MEM_WRITE_MAX && keep === run.keep) run.vals.push(raw);
      else {
        flush();
        run = { at: addr, vals: [raw], keep };
      }
    }
    flush();
    return out;
  }
}

/** Bytes voor de mc-tabel in de meta-ruimte van de MCU (zodat multikanaals boxes bij laden uit de MCU terugkomen, ook als de patch zelf er
 *  niet in past); leeg als er geen mc-boxen zijn, null als het niet in `cap` bytes past. */
export function buildMcTable(g: Graph, c: Compiled, cap: number): Uint8Array | null {
  const pick = (ok: (s: Spec) => boolean) => sorted([...g.nodes].filter(([, n]) => ok(typeOf(n))).map(([u]) => u));
  const virtual = pick((s) => s.kind === "virtual"), chan = pick((s) => mcRole(s) === "chan" && s.mc!.param !== "buf");
  const vidx = new Map(virtual.map((u, i) => [u, VREF + i])), special = new Set([...virtual, ...chan]), out: number[] = [];
  const u16 = (v: number) => [v & 255, v >> 8], byte = (v: number, lo: number) => Math.max(lo, Math.min(255, v));
  const ref = (u: Uid) => u16(vidx.get(u) ?? c.chan.get(u)![0]);
  for (const u of virtual) {
    const n = g.node(u), args = n.args.map((a) => byte(Math.trunc(numArg(a)), 0));
    out.push(1, n.type, args.length, ...args, ...n.pos!.map((v) => byte(pyRound(v / 16), 1)));
  }
  for (const u of chan) out.push(2, g.node(u).type, c.chan.get(u)!.length, ...c.chan.get(u)!.flatMap(u16));
  for (const l of g.links) if (special.has(l[0]) || special.has(l[1])) out.push(3, ...ref(l[0]), g.outletOf(l), ...ref(l[1]), l[2]);
  return out.length <= cap ? Uint8Array.from(out) : null;
}
