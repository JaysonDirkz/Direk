/** Overnemen wat er al op de MCU staat (editor/adopt.py): adopt en recall, uit een DUMP van programma, cellen en meta. */
import { Layout, OB_NONE, TMP_ADDR, type BindKey, type Region } from "./common";
import type { Compiled } from "./compile";
import { cellFid, flatten, Graph, hasLamp, lampFid } from "./graph";
import {
  argSlots, BIND, BIND_SRC, BINDC, countMax, DELAY_RD, DELAY_WR, delayLate, GraphError, GRID_IN, GRID_OUT, GRID_READ, GRID_WRITE, gridCells, gridCount, holdsValue, IDLE_SKIP,
  IF_HOLD, IF_SKIP, isDsp, isLevel, isValueWidget, LEARN_WIDGETS, named, NO_LIMIT, nOuts, STATE_OUT, statesOf, TMP_GET, TMP_PUT, toRaw, typeOf, TYPES, ZB_RD, ZB_WR, ZS,
  type Arg, type Cell, type Spec,
} from "./nodespec";
import { patchOffset, VREF, walkFids, type PatchRecord } from "./patchpack";
import { LinkMap, LinkSet, must, sortBy, sorted, toUid, type Link, type Uid } from "./py";

/** De mc-tabel uit de meta-ruimte. */
interface McTable {
  boxes: { type: number; args: number[]; x: number; y: number }[];     // bus.join en bus.split
  chans: { type: number; cells: number[] }[];                          // multikanaals boxes
  edges: { src: number; out: number; dst: number; slot: number }[];
}

/** Een instructie uit het programma, straks een box. */
interface Ins {
  spec: Spec; dst: number; st: number | null; nst: number; ins: number[]; imm: number | null; raw: number[];
  buf?: string; limits?: number[]; mcCells?: number[]; members?: Ins[]; uid: Uid;
}

const BROKEN = "the saved patch does not match the program on the device";
const range = (at: number, n: number): number[] => Array.from({ length: n }, (_, k) => at + k);
const u24 = (b: number[], at: number): number => (b[at] << 16) | (b[at + 1] << 8) | b[at + 2];
const int = (v: number): number => { if (!Number.isFinite(v)) throw new Error("not a whole number"); return Math.trunc(v); };

/** Leest de mc-tabel achter de posities, of null als er niets of iets onbegrijpelijks staat. */
function parseMcTable(meta: Uint8Array, outCells: number): McTable | null {
  const t = meta.subarray(2 * outCells, patchOffset(meta.length) ?? meta.length), r: McTable = { boxes: [], chans: [], edges: [] };
  const u16 = (i: number) => t[i] | (t[i + 1] << 8);
  for (let i = 0, n: number; i < t.length && t[i]; i += n) {
    n = t[i] === 1 ? 5 + t[i + 2] : t[i] === 2 ? 3 + 2 * t[i + 2] : t[i] === 3 ? 7 : NaN;
    if (!(i + n <= t.length)) return null;
    if (t[i] === 1) r.boxes.push({ type: t[i + 1], args: [...t.subarray(i + 3, i + n - 2)], x: t[i + n - 2], y: t[i + n - 1] });
    else if (t[i] === 2) r.chans.push({ type: t[i + 1], cells: range(0, t[i + 2]).map((k) => u16(i + 3 + 2 * k)) });
    else r.edges.push({ src: u16(i + 1), out: t[i + 3], dst: u16(i + 4), slot: t[i + 6] });
  }
  return r.boxes.length || r.chans.length || r.edges.length ? r : null;
}

/** Device-deel: een DUMP van de MCU overnemen (adopt) en de bewaarde patch terugzetten (recall). */
export abstract class DeviceAdopt {
  abstract outCells: number;
  abstract cells: number;
  abstract compile(g: Graph, dry?: boolean): Compiled;
  layout!: Layout;
  protected needReset = true;
  protected sent: { prog: Uint8Array; watch: number; ctrl: number } | null = null;   // wat de MCU nu heeft

  /** Bouwt een Graph uit het programma en de cellen van de MCU en neemt diens celindeling over, zodat de volgende compilatie alleen
   *  verschillen stuurt (zonder RESET). Posities komen uit `meta` (per uitgangscel x/16 en y/16), anders worden de boxes automatisch
   *  gerangschikt. Een mc-tabel in `meta` brengt de multikanaals boxes en hun draden terug; klopt die niet, dan worden het gewone boxes. */
  adopt(plen: number, watch: number, prog: Uint8Array, cells: number[], meta: Uint8Array = new Uint8Array(0), ctrl = 0): Graph {
    const run = (table: McTable | null): Graph => {
      const a = new Adoption(this, prog.slice(0, plen), cells, meta), g = a.build(table);
      this.layout = a.layout;
      this.needReset = false;
      this.sent = { prog: a.prog, watch, ctrl };
      return g;
    };
    const table = meta.length > 2 * this.outCells ? parseMcTable(meta, this.outCells) : null;
    if (table) try { return run(table); } catch { /* de tabel klopt niet: zonder */ }
    return run(null);
  }

  /** Na adopt(): de complete patch uit de meta-ruimte (unpackPatch) terugzetten, met modules, namen en boxformaten. De celindeling van
   *  adopt() gaat over op de nummers van de patch, zodat er niets opnieuw gestuurd hoeft te worden en de toestand op de MCU blijft. Klopt de
   *  patch niet met het programma dat draait, dan GraphError en blijft de indeling van adopt() staan. */
  recall(rec: PatchRecord, prog: Uint8Array, cells: number[]): Graph {
    const a = this.layout;
    try {
      const g = Graph.fromDict(rec.patch), flat = flatten(g)[0];
      this.layout = this.renumber(rec, g, flat, cells);
      const now = this.compile(g, true).program;
      if (now.length !== prog.length || now.some((b, i) => b !== prog[i]))
        throw new GraphError("the saved patch is older than the program on the device (not saved after the last change)");
      return g;
    } catch (e) {
      this.layout = a;
      throw e instanceof GraphError ? e : new GraphError(`the saved patch is unreadable: ${(e as Error).message}`);
    }
  }

  /** De indeling van adopt() op de nummers van de bewaarde patch; de bedieningsboxen in g krijgen de stand van de MCU. */
  private renumber(rec: PatchRecord, g: Graph, flat: Graph, cells: number[]): Layout {
    const a = this.layout, s = a.clone(), byCell = new Map([...a.out].map(([u, o]) => [o.cell, u])), used = new Set<Uid>(), toFlat = new Map<Uid, Uid>();
    for (const k of ["out", "chs", "blocks", "dsp", "binds", "holds"] as const) s[k].clear();
    s.bufs = new Map(Object.entries(rec.bufs ?? {}).map(([k, v]) => [k, [int(must(v[0])), int(must(v[1]))]]));
    s.seenHolds = [];
    const boxes = Object.entries(rec.cells).map(([f, cl]) => ({ f: toUid(f), cl: cl.map(int) })), boxCells = new Set(boxes.flatMap((b) => b.cl));
    for (const { f, cl } of boxes) {
      const n = flat.nodes.get(f), au = byCell.get(cl[0]);
      if (!n || !cl.length) throw new GraphError("the saved patch contradicts itself");
      if (au !== undefined) {                          // deze box staat in het programma (of is een gebruikte constante)
        if (a.out.get(au)!.type !== n.type || String(a.chs.get(au) ?? [cl[0]]) !== String(cl)) throw new GraphError(BROKEN);
        if (a.blocks.has(au)) s.blocks.set(f, a.blocks.get(au)!);
        if (a.dsp.has(au)) s.dsp.set(f, a.dsp.get(au)!);
        if (a.binds.has(au)) s.binds.set(f, a.binds.get(au)!);
        for (const k of range(0, typeOf(n).grid ? gridCount(n) : 0)) {
          const b = a.binds.get(cellFid(au, k));
          if (b) s.binds.set(cellFid(f, k), b);
        }
        used.add(au);
        toFlat.set(au, f);
      } else {
        // Een const-box heeft geen instructie: niet aangesloten, of het programma leest zijn cel als ingang. adopt() zag die cel dan als
        // anonieme constante (in consts, of in pend als die waarde al een cel had). Hij hoort bij de box.
        const owned = new Map([...s.consts.values()].map((c) => [c.cell, c.raw]));
        if (cl.some((c) => !s.free.has(c) && !s.pend.has(c) && !owned.has(c)) || !holdsValue(n, typeOf(n))) throw new GraphError(BROKEN);
        for (const c of cl) {
          const raw = owned.get(c);
          if (raw === undefined) continue;
          s.consts.delete(raw);                        // een andere cel met dezelfde waarde (uit pend) wordt de anonieme constante
          const alt = sorted([...s.pend].filter((x) => !cl.includes(x) && cells[x] === raw && !boxCells.has(x)))[0];
          if (alt === undefined) continue;
          s.consts.set(raw, { cell: alt, raw });
          s.pend.delete(alt);
          s.shadow.set(alt, raw);
        }
        for (const c of cl) { s.free.delete(c); s.pend.delete(c); }
        s.shadow.set(cl[0], must(cells[cl[0]]));
      }
      s.out.set(f, { cell: cl[0], type: n.type });
      s.chs.set(f, cl);
    }
    for (const h of a.seenHolds) {                     // de kopie van een z in een if: geen box in de patch
      used.add(h.copy);
      s.holds.set(must(toFlat.get(h.z)), h.cell);
    }
    if ([...a.out.keys()].some((u) => !used.has(u))) throw new GraphError("the device has boxes that are not in the saved patch");
    s.bw = new LinkMap([...a.bw].map(([l, v]) => [[must(toFlat.get(l[0])), must(toFlat.get(l[1])), l[2]] as Link, v] as const));   // zelfde cel en ring
    for (const [f, n] of walkFids(g)) {                // bedieningsboxen: de stand op de MCU telt
      const spec = typeOf(n), at = s.out.get(f)?.cell;
      if (at === undefined) continue;
      if (isValueWidget(spec.grid)) gridCells(n).forEach((c, k) => { c.val = must(cells[at + GRID_OUT + k]); });
      if (isValueWidget(spec.widget) && !flat.node(f).follow) n.val = must(cells[at + (statesOf(n, spec).length ? STATE_OUT : 0)]);
    }
    return s;
  }
}

/** Een adopt in stappen: het programma `prog` en de cellen van de MCU terug naar een Graph (g) en de celindeling. */
class Adoption {
  readonly layout: Layout;
  private g = new Graph();
  private gridRefs = new Set<number>();                // eerste cel van de matrices waar een read of write op werkt
  private instrs: Ins[] = [];
  private bindIns: Ins[] = [];                         // MIDI-learn: horen bij een bedieningsbox, zijn geen eigen box
  private zbSrc = new Map<number, { src: number; at: number }>();      // cel van zb.rd -> bronscel en adres van de ring
  private zbLinks = new LinkMap<{ cell: number; at: number }>();
  private table: McTable = { boxes: [], chans: [], edges: [] };
  private byCell = new Map<number, Uid>();             // uitgangscel -> box
  private index = new Map<Uid, number>();              // plek in het programma (-1: geen instructie)
  private first = new Map<Uid, number>();              // box -> zijn eerste uitgangscel
  private vref = new Map<number, Uid>();               // virtuele boxes uit de mc-tabel
  private consts = new Map<number, number>();          // cel -> waarde
  private haveMeta: boolean;

  constructor(private dev: { outCells: number; cells: number }, readonly prog: Uint8Array, private cells: number[], private meta: Uint8Array) {
    this.layout = new Layout(dev.cells);
    // Een cel onder out_cells kan een const-box zijn of (als de pool overliep) een gedeelde constante. De posities in `meta` zijn alleen
    // voor boxes; ontbreken ze helemaal, dan gaan we uit van een const-box.
    this.haveMeta = meta.length >= 2 * dev.outCells && meta.subarray(0, 2 * dev.outCells).some(Boolean);
  }

  build(table: McTable | null): Graph {
    this.readProgram();
    if (table) this.mergeMc(table);
    this.makeBoxes();
    this.connect();
    this.takeBoxes();
    this.takePool();
    this.takeBinds();
    this.takeConsts();
    this.place();
    this.foldLamps();
    return this.g;
  }

  private cell(c: number): number { return must(this.cells[c], "address outside the memory"); }

  // ---- het programma lezen ------------------------------------------------------------------------------------------------
  /** De instructies als boxes: tijdelijke buffers vervangen door hun cel, delay.rd/delay.wr weer een delay, zb.rd/zb.wr weer een draad. */
  private readProgram() {
    const { prog } = this, u16 = (i: number) => prog[i] | (prog[i + 1] << 8), all: Ins[] = [];
    const tmp = new Map<number, number>();             // tijdelijke buffer -> de cel die hij per sample draagt
    const delays = new Map<number, { x: Ins; full: boolean }>();       // delay in een lus, op objectadres: delay.wr vult in/feedback
    const zbRd = new Map<number, number>(), zbWr = new Map<number, number>();   // adres van de ring -> cel van zb.rd / bronscel van zb.wr
    for (let pc = 0, len: number; pc < prog.length; pc += len) {
      const spec = TYPES.get(prog[pc]);
      if (!spec || ["const", "mc", "virtual"].includes(spec.kind)) throw new GraphError("unknown node type in the program on the device");
      const nin = spec.inputs.length, ib = 4 + (spec.state ? 2 : 0), ia = ib + 2 * nin;   // ia: na de celadressen
      len = ia + (spec.imm ? 1 : 0) + spec.immlen;
      if (pc + len > prog.length) throw new GraphError("the program on the device is cut off");
      const ins = range(0, nin).map((k) => {
        const a = u16(pc + ib + 2 * k), c = a >= TMP_ADDR ? tmp.get(a - TMP_ADDR) : a;
        if (c === undefined) throw new GraphError("temporary buffer without a source in the program on the device");
        return c;
      });
      const raw = [...prog.subarray(pc + ia, pc + len)], obuf = prog[pc + 3] & OB_NONE, dst = u16(pc + 1), st = spec.state ? u16(pc + 4) : null;
      if (spec === TMP_PUT) tmp.set(obuf, ins[0]);     // alleen vervoer tussen blokken en eilanden, geen box
      if (spec === TMP_PUT || spec === TMP_GET || spec === IDLE_SKIP) continue;   // (idle.skip zet de compiler er vanzelf weer in)
      if (spec === IF_SKIP || spec === IF_HOLD) {      // een if-box: alleen terug te halen met de bewaarde patch (recall)
        this.g.hasIf = true;
        continue;
      }
      if (spec === ZB_WR) zbWr.set(u24(raw, 0), ins[0]);
      else if (spec === DELAY_WR) {                    // schrijfdeel van een delay in een lus: in en feedback horen bij de delay
        const d = delays.get(u24(raw, 0));
        if (!d) throw new GraphError("delay.wr without delay.rd in the program on the device");
        d.x.ins[0] = ins[0];
        d.x.ins[2] = ins[1];
        d.full = true;
      }
      if (spec === ZB_WR || spec === DELAY_WR) continue;
      if (obuf !== OB_NONE) for (const k of range(0, nOuts(spec))) tmp.set(obuf + k, dst + k);   // (ook zb.rd kan een tijdelijke buffer vullen)
      if (spec === ZB_RD) {
        zbRd.set(u24(raw, 0), dst);
        continue;
      }
      const x: Ins = { spec, dst, st, nst: spec.state, ins, imm: spec.imm ? raw[0] : null, raw, uid: 0 };
      if (spec === GRID_READ || spec === GRID_WRITE) { // read of write op een matrix: de naam is m<eerste cel van zijn standen>
        const k = spec === GRID_READ ? 1 : 2;
        this.gridRefs.add(ins[k]);
        Object.assign(x, { spec: named(spec === GRID_READ ? "read" : "write"), ins: ins.slice(0, k), raw: [ins[k], raw[0]], buf: "m", limits: ins.slice(k + 1) });
      } else if (spec === ZS) x.spec = named("z");
      else if (spec === DELAY_RD) {                    // leesdeel: de delay zelf (time)
        x.spec = named("dsy.delay");
        x.ins = [0, ins[0], 0];
        delays.set(u24(raw, 0), { x, full: false });
      }
      all.push(x);
    }
    if ([...delays.values()].some((d) => !d.full)) throw new GraphError("dsy.delay.rd without delay.wr in the program on the device");
    if (zbRd.size !== zbWr.size || [...zbRd.keys()].some((b) => !zbWr.has(b))) throw new GraphError("zb.rd without zb.wr (or the other way round) in the program on the device");
    for (const [at, c] of zbRd) this.zbSrc.set(c, { src: zbWr.get(at)!, at });
    const bind = (x: Ins) => x.spec === BIND || x.spec === BINDC;
    this.bindIns = all.filter(bind);
    this.instrs = all.filter((x) => !bind(x));
  }

  /** Multikanaals boxes uit de mc-tabel: de instructies van hun kanalen weer samenvoegen. */
  private mergeMc(table: McTable) {
    const byDst = new Map(this.instrs.map((x) => [x.dst, x]));
    this.table = table;
    for (const { type, cells } of table.chans) {
      const spec = must(TYPES.get(type)), base = named(must(spec.mc).base), members = cells.map((c) => byDst.get(c));
      const at = Math.min(...members.map((m) => (m ? this.instrs.indexOf(m) : -1)));
      if (spec.kind !== "mc" || !cells.length || members.some((m) => m?.spec !== base) || at < 0) throw new GraphError("the mc table does not match the program");
      this.instrs[at] = { spec, mcCells: cells, members: members as Ins[], dst: cells[0], st: null, nst: 0, ins: [], imm: null, raw: [], uid: 0 };
      this.instrs = this.instrs.filter((x) => !members.includes(x));
    }
  }

  // ---- boxes en draden ----------------------------------------------------------------------------------------------------
  /** Een box per instructie en de virtuele boxes uit de mc-tabel. */
  private makeBoxes() {
    const { g } = this;
    this.instrs.forEach((x, k) => {
      const cells = x.mcCells ?? range(x.dst, this.nCells(x)), spec = x.spec;
      if (cells.some((c) => this.byCell.has(c))) throw new GraphError("two nodes on the device share an output cell");
      // het aantal standen bepaalt de ingangen, dus die argumenten nu al
      const args: Arg[] = spec.states ? [...(spec.grid ? this.gridHead(x) : []), ...this.states(x)] : spec.count ? [countMax(spec)] : [];
      x.uid = g.addNode(spec.name, args);
      for (const c of cells) this.byCell.set(c, x.uid);
      this.first.set(x.uid, cells[0]);
      this.index.set(x.uid, k);
    });
    this.table.boxes.forEach((b, i) => {
      const spec = must(TYPES.get(b.type));
      if (spec.kind !== "virtual") throw new GraphError("the mc table does not match the program");
      const uid = g.addNode(spec.name, b.args, [b.x * 16, b.y * 16]);
      this.vref.set(VREF + i, uid);
      this.index.set(uid, -1);
    });
  }

  /** De eerste argumenten van een matrix: een naam als een read of write hem gebruikt, col, en het aantal rijen en kolommen. */
  private gridHead(x: Ins): Arg[] {
    const first = x.dst + GRID_OUT;
    return [...(this.gridRefs.has(first) ? [`m${first}`] : []), ...(x.raw[0] & 128 ? ["col"] : []), x.raw[1], x.raw[2]];
  }
  /** Hoeveel standen een toggle (of matrix van toggles) in het programma heeft; 0 = gewoon 0 en 1. */
  private nStates(x: Ins): number { return x.spec.states ? x.raw[x.raw.length - 1] & 127 : 0; }
  /** Zoveel uitgangscellen heeft instructie x (een matrix: ook een per cel), met de standen van een toggle erbij. */
  private nCells(x: Ins): number {
    const k = this.nStates(x);
    return x.spec.grid ? GRID_OUT + x.raw[1] * x.raw[2] + k : nOuts(x.spec) + (k ? STATE_OUT + k : 0);
  }
  /** De waarden van die standen: ze staan in de laatste uitgangscellen. */
  private states(x: Ins): number[] {
    const end = x.dst + this.nCells(x);
    return this.cells.slice(end - this.nStates(x), end);
  }

  private isBox(c: number): boolean { return c < this.dev.outCells && (!this.haveMeta || !!(this.meta[2 * c] || this.meta[2 * c + 1])); }

  /** Box met uitgangscel c; een uitgangscel zonder instructie is een const-box. */
  private boxAt(c: number): Uid {
    if (c >= this.dev.cells) throw new GraphError("address outside the memory");
    const have = this.byCell.get(c);
    if (have !== undefined) return have;
    if (!this.isBox(c)) throw new GraphError("reference to an unknown box");
    const uid = this.g.addNode("const", [this.cell(c)]);
    this.byCell.set(c, uid);
    this.first.set(uid, c);
    this.index.set(uid, -1);
    return uid;
  }
  private refUid(r: number): Uid { return r >= VREF ? must(this.vref.get(r)) : this.boxAt(r); }
  /** De draad van box `src` (met cel c) naar een ingang: bij een node met meerdere uitgangen bepaalt de cel de uitgang. */
  private outletAt(src: Uid, c: number): number { return this.g.spec(src).outs.length ? c - this.first.get(src)! : 0; }

  /** De draden en argumenten van elke box, de draden naar bus.join/bus.split, en welke draden vertraagd zijn. */
  private connect() {
    const { g, index } = this, into = new Map(this.table.edges.map((e) => [`${e.dst},${e.slot}`, e]));
    for (const x of this.instrs) {
      if (x.members) this.connectMc(x, x.members, into.get(`${x.dst},0`));
      else this.connectBox(x, (slot) => into.get(`${x.dst},${slot}`));
    }
    for (const e of this.table.edges) if (e.dst >= VREF) g.connect(this.refUid(e.src), must(this.vref.get(e.dst)), e.slot, e.out);
    g.blockDelays = new LinkSet([...this.zbLinks].map(([l]) => l));
    for (const l of g.links) {                         // achterwaartse draden tussen gewone nodes waren vertraagd
      const s = index.get(l[0])!, d = index.get(l[1])!, normal = (u: Uid) => ["op", "mc"].includes(g.spec(u).kind);
      if (!g.blockDelays.has(l) && d >= 0 && s >= d && normal(l[0]) && normal(l[1]) && !delayLate(g, l)) g.fixedDelays.add(l);
    }
    for (const [u, n] of g.nodes) {                    // selector/gate: het aantal staat niet in het programma, dus tot de laatste draad
      const count = typeOf(n).count;
      if (count === "in") n.args = [Math.max(2, ...g.links.filter((l) => l[1] === u).map((l) => l[2]))];
      else if (count === "out") n.args = [Math.max(2, ...g.links.filter((l) => l[0] === u).map((l) => g.outletOf(l) + 1))];
    }
  }

  /** Multikanaals box: draden uit de tabel, argumenten uit de kanalen. */
  private connectMc(x: Ins, members: Ins[], edge?: McTable["edges"][number]) {
    const { consts } = this, param = x.spec.mc!.param;
    const args = members.map((m) => {
      if (param === "imm") return m.imm!;
      const c = m.ins[param as number], v = this.cell(c);
      consts.set(c, v);
      return v;
    });
    if (x.spec.inputs.length) {
      if (edge) this.g.connect(this.refUid(edge.src), x.uid, 0, edge.out);
      for (const m of members) {                       // (met een draad: constanten die via draadwerk in gebruik zijn)
        const c = m.ins[0];
        if (!edge) consts.set(c, this.cell(c));
        else if (!this.byCell.has(c) && !this.isBox(c) && !consts.has(c)) consts.set(c, this.cell(c));
      }
    }
    this.g.node(x.uid).args = args;
  }

  /** Gewone box: elke ingang wordt een draad (van een box of een blokdraad) of een waarde (een gedeelde constante). */
  private connectBox(x: Ins, edge: (slot: number) => McTable["edges"][number] | undefined) {
    const { g, consts } = this, spec = x.spec, vals: (number | null)[] = [], links: [Uid, number, number][] = [];
    if (spec.name === "num" && x.ins.length === 1 && x.ins[0] === x.dst) return;   // een getalbox zonder draad leest zijn eigen cel
    x.ins.forEach((c, slot) => {
      const zb = this.zbSrc.get(c), e = zb ? undefined : edge(slot);
      vals.push(null);
      if (zb) {                                        // leest een blokdraad: de draad komt van de bron van zb.wr
        if (zb.src >= this.dev.cells || !(this.byCell.has(zb.src) || this.isBox(zb.src))) throw new GraphError("block wire without a source box in the program on the device");
        const src = this.boxAt(zb.src);
        links.push([src, slot, this.outletAt(src, zb.src)]);
        this.zbLinks.set([src, x.uid, slot], { cell: c, at: zb.at });
        return;
      }
      if (c >= this.dev.cells) throw new GraphError("address outside the memory");
      if (e) {
        links.push([this.refUid(e.src), slot, e.out]);
        if (!this.byCell.has(c) && !this.isBox(c) && !consts.has(c)) consts.set(c, this.cell(c));
      } else if (this.byCell.has(c) || this.isBox(c)) {
        const src = this.boxAt(c);
        links.push([src, slot, this.outletAt(src, c)]);
      } else {
        vals[slot] = this.cell(c);
        consts.set(c, this.cell(c));
      }
    });
    for (const c of x.limits ?? []) consts.set(c, this.cell(c));       // write op een matrix: de gedeelde constanten met zijn grenzen
    for (const [src, slot, out] of links) g.connect(src, x.uid, slot, out);
    if (spec.states) return;                           // toggle, toggles: al gedaan in makeBoxes
    if (spec.grid) {
      const lims = vals.slice(GRID_IN);
      const keep = lims.length !== 2 ? lims : lims[0] === lims[1] ? [] : lims[1] !== null && lims[1] >= NO_LIMIT * 0.99 ? lims.slice(0, 1) : lims;
      g.node(x.uid).args = [...this.gridHead(x), ...keep];
    } else if (!spec.count) g.node(x.uid).args = boxArgs(x, vals);
  }

  // ---- de celindeling overnemen -------------------------------------------------------------------------------------------
  private takeConsts() {
    const s = this.layout;
    for (const [cell, raw] of this.consts) {
      s.free.delete(cell);
      if (s.consts.has(raw)) s.pend.add(cell);
      else {
        s.consts.set(raw, { cell, raw });
        s.shadow.set(cell, raw);
      }
    }
  }

  /** Uitgangscellen van de boxes; bedieningsboxen krijgen hun stand. */
  private takeBoxes() {
    const s = this.layout, insOf = new Map(this.instrs.map((x) => [x.uid, x])), virtual = new Set(this.vref.values());
    for (const [uid, n] of this.g.nodes) {
      if (virtual.has(uid)) continue;
      const c = this.first.get(uid)!, spec = typeOf(n), x = insOf.get(uid), all = x ? x.mcCells ?? range(c, this.nCells(x)) : [c];
      const keep = (at: number) => { const v = this.cell(at); s.shadow.set(at, v); return v; };
      if (Math.max(...all) >= this.dev.outCells) throw new GraphError("address outside the memory");
      s.out.set(uid, { cell: c, type: n.type });
      for (const y of all) s.free.delete(y);
      if (x?.mcCells || all.length > 1) s.chs.set(uid, all);
      if (spec.grid) gridCells(n).forEach((y, k) => { if (isValueWidget(spec.grid)) y.val = keep(c + GRID_OUT + k); });
      const k = statesOf(n, spec).length;
      if (k) all.slice(-k).forEach(keep);
      if (!holdsValue(n, spec) || isLevel(this.g, uid)) continue;
      const v = keep(c + (k ? STATE_OUT : 0));
      if (isValueWidget(spec.widget)) n.val = v;
    }
  }

  /** Buffers, DaisySP-objecten, toestandscellen en blokdraden. */
  private takePool() {
    const s = this.layout, bufs = new Map<number, Region>(), byDst = new Map(this.instrs.map((x) => [x.dst, x.uid]));
    for (const { spec, raw } of this.instrs) if (spec.name === "buffer") bufs.set(raw[0], [u24(raw, 1), u24(raw, 4)]);
    s.bufs = new Map([...bufs].map(([k, v]) => [`b${k}`, v]));   // de buffers houden hun plek (en inhoud) bij de volgende compilatie
    for (const x of this.instrs) {
      if (isDsp(x.spec)) s.dsp.set(x.uid, { type: x.spec.id, at: u24(x.raw, 0), buf: x.spec.strs.length ? bufs.get(x.raw[3]) ?? null : null });
      if (x.st === null) continue;
      const n = x.nst;                                 // (z.blk: een z met een toestandscel)
      if (x.st + n > this.dev.cells) throw new GraphError("state cells outside the memory");
      s.blocks.set(x.uid, [x.st, n]);
      for (const c of range(x.st, n)) s.free.delete(c);
      const z = byDst.get(x.ins[1]);
      if (x.spec.name === "sah" && x.st === x.dst && z !== undefined) s.seenHolds.push({ z, copy: x.uid, cell: x.dst });
    }
    for (const [l, v] of this.zbLinks) {               // blokdraden houden hun cel en hun ring (en de inhoud daarvan)
      s.bw.set(l, v);
      s.free.delete(v.cell);
    }
  }

  /** MIDI-learn: de koppeling terug op de bedieningsbox (learn), met zijn cel. */
  private takeBinds() {
    const { g } = this, s = this.layout;
    for (const x of this.bindIns) {
      if (x.dst >= this.dev.outCells || x.ins.some((c) => c >= this.dev.cells)) throw new GraphError("address outside the memory");
      const t = x.ins[7];
      let uid = this.byCell.get(t);
      if (x.spec === BINDC) {                          // een cel van een matrix
        const k = uid !== undefined && g.spec(uid).grid ? t - this.first.get(uid)! - GRID_OUT : -1;
        if (k < 0 || must(s.blocks.get(uid!))[0] + 2 !== x.ins[8]) throw new GraphError("MIDI learn without a matrix in the program on the device");
        this.takeBind(x, must(gridCells(g.node(uid!))[k]), cellFid(uid!, k));
        continue;
      }
      uid ??= [...s.blocks].find(([, b]) => b[0] === t)?.[0];           // trigger: het doel is zijn eerste toestandscel
      const widget = uid !== undefined ? g.spec(uid).widget : undefined;
      if (uid === undefined || !widget || !LEARN_WIDGETS.includes(widget)) throw new GraphError("MIDI learn without a control in the program on the device");
      const raw = this.takeBind(x, g.node(uid), uid);
      if (widget === "num" && Math.floor(int(raw[2]) / 8) === 0) g.node(uid).args = [raw[3], raw[4]];   // de grenzen staan alleen hier
    }
  }

  /** Een koppeling: learn op de box (of cel) node, en zijn cel onder nummer key in de indeling. Geeft de ruwe waarden. */
  private takeBind(x: Ins, node: Cell, key: Uid): BindKey {
    const raw = x.ins.slice(0, 7).map((c) => this.cell(c)), src = ((int(raw[2]) % 8) + 8) % 8;
    const kind = src === 3 ? "note" : Object.entries(BIND_SRC).find(([, v]) => v === src)?.[0];
    if (kind === undefined) throw new GraphError("unknown MIDI learn in the program on the device");
    node.learn = { kind, ch: int(raw[0]), num: int(raw[1]) };
    this.layout.binds.set(key, { cell: x.dst, key: [...raw, ...x.ins.slice(7)] });
    this.layout.free.delete(x.dst);
    x.ins.slice(0, 7).forEach((c, k) => this.consts.set(c, raw[k]));
    return raw;
  }

  /** De meter die flatten aan een trigger met een draad zet is geen eigen box: weg uit de patch, met behoud van zijn cel. */
  private foldLamps() {
    const { g } = this, s = this.layout;
    for (const u of [...g.nodes.keys()].filter((x) => hasLamp(g, x))) {
      const m = g.links.find((l) => l[0] === u && g.spec(l[1]).name === "meter")?.[1];
      if (m === undefined) continue;
      g.removeNode(m);
      for (const d of [s.out, s.chs, s.blocks] as Map<Uid, unknown>[]) {
        if (!d.has(m)) continue;
        d.set(lampFid(u), d.get(m));
        d.delete(m);
      }
    }
  }

  // ---- posities -----------------------------------------------------------------------------------------------------------
  /** Posities uit `meta` (per uitgangscel x/16 en y/16); boxes zonder positie worden in lagen gerangschikt. */
  private place() {
    const { g, meta, index } = this, have = meta.length >= 2 * this.dev.outCells, virtual = new Set(this.vref.values());
    for (const [u, n] of g.nodes) {
      if (virtual.has(u)) continue;
      const c = 2 * this.first.get(u)!;
      n.pos = have && (meta[c] || meta[c + 1]) ? [meta[c] * 16, meta[c + 1] * 16] : null;
    }
    const depth = new Map<Uid, number>(), rows = new Map<number, number>();
    for (const u of sortBy(g.nodes.keys(), (x) => index.get(x)!)) {
      const n = g.node(u), above = g.links.filter((l) => l[1] === u && depth.has(l[0]) && index.get(l[0])! < index.get(u)!).map((l) => depth.get(l[0])! + 1), d = Math.max(0, ...above);
      depth.set(u, d);
      if (n.pos) continue;
      const col = rows.get(d) ?? 0;
      rows.set(d, col + 1);
      n.pos = [30 + 130 * col, 30 + 70 * d];
    }
  }
}

/** De argumenten van een box uit de waarden op zijn ingangen (null: een draad) en de bytes achter de instructie. */
function boxArgs(x: Ins, vals: (number | null)[]): Arg[] {
  const { spec, raw } = x, slots = argSlots(spec), args = slots.map((i) => vals[i]), dflt = slots.map((i) => toRaw(spec.inputs[i].default));
  if (spec.imm) {
    args.push(x.imm);
    dflt.push(spec.imm.default);
  }
  while (args.length && (args[args.length - 1] === null || args[args.length - 1] === dflt[args.length - 1])) args.pop();
  const out: Arg[] = args.map((a, k) => (k >= slots.length ? a ?? dflt[k] : a === dflt[k] ? null : a));   // de standaardwaarde: een lege plek (een pin)
  if (isDsp(spec)) return spec.strs.length ? [`b${raw[3]}`, ...out] : out;   // DaisySP: [adres u24][buffer-id?]
  if (!spec.immlen) return out;
  if (spec.name === "digital.in") return raw[1] === 1 ? [raw[0]] : [raw[0], raw[1] > 127 ? raw[1] - 256 : raw[1]];
  const name = `${x.buf ?? "b"}${raw[0]}`;             // buffers: de namen zijn niet op de MCU bewaard, b<id> neemt hun plaats in
  if (spec.name === "buffer") return [name, u24(raw, 4)];
  if (raw.length < 2 || !raw[1]) return [name];
  const mode = spec.strs[1].choices![raw[1]];
  if (mode === undefined) throw new GraphError(`${spec.name}: unknown mode in the program on the device`);
  return [name, mode];
}
