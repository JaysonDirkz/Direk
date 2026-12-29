/** Een compilatie naar het MCU-programma, stap voor stap (editor/devcompile.py): controle, de pool, de celindeling, de volgorde, de
 *  blokplanning en de bytes van het programma.
 *
 *  Geheugenmodel van de MCU: een pool van woorden die de editor indeelt. Het begin is een rij float32-cellen: elke box heeft een eigen cel
 *  (onder out_cells), toestand en gedeelde constanten krijgen de hoogste vrije cellen. Daarachter staan de DaisySP-objecten en de buffers. */
import { A, be3, C, encLen, NTMP, OB, OB_ISLAND, OB_NONE, prepCap, prepWords, TMP_ADDR, type BindKey, type Byte, type Layout, type Ref, type Region } from "./common";
import type { Device } from "./device";
import { cellFid, EdgeSet, Graph, groupOrder, MIDI_OUTS, planBlocks, tarjan, type Analysis, type Segment } from "./graph";
import {
  BIND, BINDC, boxCells, bufMode, bufName, constValue, controlRate, DELAY_ID, DELAY_LATE, DELAY_RD, DELAY_WR, FAST_OBJ, GraphError, GRID_IN, GRID_OUT, GRID_READ,
  GRID_WRITE, gridCells, gridShape, gridWords, holdsValue, IDLE_OK, IDLE_SKIP, IF_FREE, IF_HOLD, IF_SKIP, isDsp, isValueWidget, mcArgsError, mcChannels, mcRole, midiBind,
  named, nInputsOf, nOuts, push, splitArgs, STATE_OUT, statesOf, TMP_GET, TMP_PUT, toRaw, typeOf, TYPES, ZB_IDS, ZB_RD, ZB_WORDS, ZB_WR, ZS, type GNode, type Spec,
} from "./nodespec";
import { checkPins } from "./pins";
import { absUid, cmp, cmpSeq, LinkMap, LinkSet, neg, sameLink, sortBy, sorted, type Link, type Uid } from "./py";

/** Het resultaat van een compilatie. */
export interface Compiled {
  program: Uint8Array;
  order: Uid[];                                        // boxen in uitvoervolgorde
  outCell: Map<Uid, number>;
  watchN: number;                                      // aantal uitgangscellen dat de MCU rapporteert
  delays: LinkSet;                                     // automatisch vertraagde draden
  writes: [number, number][];                          // (adres, waarde) te schrijven voor de programmawissel
  fresh: Set<number>;                                  // cellen die voor het eerst in gebruik zijn
  offsets: Map<number, Uid>;                           // byte-offset van een instructie -> box (voor foutmeldingen)
  views: Map<Uid, number>;                             // box -> cel die hij toont
  chan: Map<Uid, number[]>;                            // box -> cellen van al zijn kanalen
  ctrlLen: number;                                     // bytes aan het begin van het programma die een keer per blok draaien
  ctrl: Set<Uid>;                                      // de boxen in dat blokdeel
  mcuSets: Set<Uid>;                                   // bediening waarvan de MCU de stand zelf kan zetten
  flat: Graph;                                         // de opengeklapte graph
  owner: Map<Uid, Uid>;                                // box in een module -> de module-box op het hoogste niveau
  delayWires: Map<Graph, LinkSet>;                     // de vertraagde draden in elke (sub)graph
  blockWires: Map<Graph, LinkSet>;                     // en de draden die een keer per blok veranderen
  wire: (g: Graph, l: Link) => (number | null)[];      // de cellen met wat er door een draad gaat, een per kanaal
  boxesUsed: number;                                   // bezette uitgangscellen
  cellsUsed: number;                                   // bezette cellen in totaal
}

/** Een instructie in wording. mode: ctrl (blokdeel), blk (blok) of isl (eiland, per sample). */
interface Ins {
  b: Byte[]; uid: Uid; mode: "ctrl" | "blk" | "isl"; seg?: number; cond?: Uid | null; whole?: boolean;   // whole: het hele eiland zit in een if
  ob?: boolean; make?: string; base?: number; n?: number; obid?: number;                                // vult een tijdelijke buffer (make: sleutel)
  hold?: { key: string; off: number };
}
type Chan = number | Ref;
const addr = (x: Chan): Ref => (typeof x === "number" ? A(x) : x);
const isRef = (x: Byte): x is Ref => typeof x !== "number";
const typeAt = (x: Ins): Spec => TYPES.get(x.b[0] as number)!;
const dst = (x: Ins): number => (x.b[1] as Ref).v;
const Z = named("z"), SAH = named("sah"), CONST = named("const").id;

/** De cellen die instructie x schrijft. */
function outsOf(x: Ins): number[] {
  if (x.b[0] === DELAY_WR.id || x.b[0] === ZB_WR.id) return [];    // schrijft alleen y terug in de cel van de delay
  return Array.from({ length: nOuts(typeAt(x)) }, (_, k) => dst(x) + k);
}
/** De plekken van de ingangen in de bytes van instructie x. */
function inPos(x: Ins): number[] {
  const sp = typeAt(x), first = sp.state ? 4 : 3;
  return sp.inputs.map((_, i) => first + i);
}

/** De uitgang van een dac is dezelfde draad als zijn ingang: wie een dac leest, leest de bron ervan. Geeft (graph, omgelegde draad -> de
 *  getekende draad). Een draad met een vaste vertraging erin houdt de dac als bron. */
function throughDacs(g: Graph): [Graph, LinkMap<Link>] {
  const into = new Map<Uid, Link>(), drawn = new LinkMap<Link>();
  const dacs = new Set([...g.nodes].filter(([, n]) => ["audio.out", "usb.out"].includes(typeOf(n).name)).map(([u]) => u));
  for (const l of g.links) if (dacs.has(l[1]) && !g.blockDelays.has(l) && !g.fixedDelays.has(l)) into.set(l[1], l);
  const h = new Graph();
  h.nodes = g.nodes;
  h.nextUid = g.nextUid;
  h.outlets = new LinkMap(g.outlets);
  h.blockDelays = new LinkSet(g.blockDelays);
  h.fixedDelays = new LinkSet(g.fixedDelays);
  for (const l of g.links) {
    let src = l[0], o = g.outletOf(l);
    const seen = new Set<Uid>();
    for (let up; (up = into.get(src)) && !seen.has(src);) {          // (dacs achter elkaar)
      seen.add(src);
      [src, o] = [up[0], g.outletOf(up)];
    }
    const now: Link = [src, l[1], l[2]];
    if (seen.has(src) || src === l[0] || (g.blockDelays.has(l) && g.blockDelayOk(now))) {
      h.links.push(l);
      continue;
    }
    h.links.push(now);
    drawn.set(now, l);
    h.outlets.delete(l);
    if (o) h.outlets.set(now, o);
    for (const d of [h.blockDelays, h.fixedDelays]) if (d.delete(l)) d.add(now);
  }
  return drawn.size ? [h, drawn] : [g, drawn];
}

/** De boxen van het blokdeel die alleen veranderen als er MIDI of iets van de editor binnenkomt. Ze komen vooraan, achter idle.skip.
 *  never: boxen die toch elke tick moeten draaien. */
function idlePart(eg: Graph, delayed: Iterable<Link>, order: Uid[], name: (u: Uid) => string, cond: Map<Uid, Uid>, never: Set<Uid>): Uid[] {
  const late = new Set<Uid>(), ins = new Map<Uid, Link[]>(), idle = new Set<Uid>();
  for (const l of delayed) late.add(l[0]).add(l[1]);
  for (const l of eg.links) push(ins, l[1], l);
  for (const u of order) {
    if (IDLE_OK.has(name(u)) && !late.has(u) && !never.has(u) && !cond.has(u)
      && (ins.get(u) ?? []).every((l) => (idle.has(l[0]) || eg.node(l[0]).type === CONST) && !eg.blockDelays.has(l))) idle.add(u);
  }
  return [...idle];
}

/** Een compilatie van de opengeklapte graph voor `dev`, met de indeling `s` (die hij bijwerkt). run() doet de stappen in volgorde; elke
 *  stap legt zijn resultaat vast als velden voor de volgende. */
export class Compilation {
  private g: Graph;
  private drawn: LinkMap<Link>;
  private redrawn: LinkMap<Link> | null = null;        // andersom: getekende draad -> die in de graph van nu
  private nodes: Map<Uid, GNode>;
  private specs: Map<Uid, Spec>;
  private fresh = new Set<number>();                   // nieuwe cellen
  private writes = new Map<number, number>();          // cel -> beginwaarde die de MCU moet schrijven
  private memo = new Map<string, Chan[]>();            // kanaallijsten per (box, uitgang)
  private gates = new Map<Uid, Uid | null>();          // if-boxen: poort -> de poort van de if eromheen
  private cond = new Map<Uid, Uid>();                  // box -> poort van zijn if (vaste waarden draaien altijd)
  private virtual = new Set<Uid>();                    // bus.join en bus.split: alleen draadwerk
  private real: Uid[] = [];
  private nch = new Map<Uid, number>();                // aantal uitgangscellen
  private resolved = new Map<Uid, [number[], number | null]>();
  private busy: [number, number][] = [];
  private bufid = new Map<string, number>();
  private byDst = new Map<string, [Uid, number]>();    // (doel, ingang) -> (bron, uitgang)
  private zCopy = new Set<Uid>();                      // z's in een lus in het blokdeel: rekenen voor hun bron (zie orderZ)
  private late = new LinkSet();                        // draden met blokvertraging binnen het blokdeel: de lezer rekent voor de bron
  private eg = new Graph();                            // de graph van de echte boxen
  private an!: Analysis;
  private gridOf = new Map<Uid, Uid>();                // read of write -> de matrix waar hij op werkt
  private gridWritten = new Set<Uid>();
  private bwId = new LinkMap<[number, number]>();      // draad met blokvertraging -> nummers van zb.rd en zb.wr (negatief)
  private bwOf = new Map<Uid, { l: Link; rd: boolean }>();
  private bwIn = new Map<string, number>();            // (lezer, ingang) -> cel van zb.rd
  private bindBox = new Map<Uid, Uid>();               // koppeling -> de box (bij een cel van een matrix: de matrix)
  private ctrl = new Set<Uid>();
  private sample: Uid[] = [];
  private sset = new Set<Uid>();
  private split = new Map<Uid, Uid>();                 // delay in een lus -> de box waar delay.wr achter komt
  private sampleX: Uid[] = [];                         // het sampledeel met de schrijfdelen erbij
  private apos = new Map<Uid, number>();
  private ctrlOrder: Uid[] = [];
  private idle: Uid[] = [];
  private useIdle = false;
  private segs: Segment[] = [];
  private seq: Uid[] = [];
  private plan: Ins[] = [];
  private offsets = new Map<number, Uid>();
  private ctrlLen = 0;

  constructor(private dev: Device, graph: Graph, private s: Layout) {
    [this.g, this.drawn] = throughDacs(graph);
    this.nodes = this.g.nodes;
    this.specs = new Map([...this.nodes].map(([u, n]) => [u, typeOf(n)]));
    for (const [u, n] of this.nodes) {
      if (n.gate) this.gates.set(u, this.g.links.find((l) => l[1] === u && l[2] === 1)?.[0] ?? null);
      if ((n.cond ?? null) !== null && !IF_FREE.has(this.spec(u).name)) this.cond.set(u, n.cond!);
    }
  }

  run(): Compiled {
    this.check();
    this.placePool();
    this.analyze();
    this.findGrids();
    this.placeBoxes();
    this.placeBlockDelays();
    this.placeBinds();
    this.order();
    this.orderCtrl();
    this.splitIdle();
    this.planSegments();
    this.buildPlan();
    this.placeConsts();
    this.writeValues();
    return this.result();
  }

  private node(u: Uid): GNode { return this.nodes.get(u)!; }
  private spec(u: Uid): Spec { return this.specs.get(u)!; }
  private knows(...specs: Spec[]): boolean { return !this.dev.supported || specs.every((s) => this.dev.supported!.has(s.id)); }
  private wireTo(u: Uid, slot: number) { return this.byDst.get(`${u},${slot}`); }
  /** Het type dat de MCU uitvoert (bij een multikanaals box: het basistype per kanaal). */
  private unitSpec(u: Uid): Spec { const s = this.spec(u); return mcRole(s) === "chan" ? named(s.mc!.base) : s; }

  // ---- controle en de pool ------------------------------------------------------------------------------------------------------------
  private check() {
    const { g, dev } = this;
    for (const [u, n] of this.nodes) {
      const sp = this.spec(u), id = sp.kind === "mc" ? named(sp.mc!.base).id : n.type;
      if (dev.supported && sp.kind !== "virtual" && !dev.supported.has(id)) throw new GraphError(`de MCU-firmware kent '${sp.name}' niet`, u);
      const err = mcArgsError(sp, n.args);
      if (err) throw new GraphError(err, u);
    }
    for (const l of g.links) if (this.spec(l[0]).viewer) throw new GraphError("een meter heeft geen uitgang", l[0]);
    this.virtual = new Set([...this.nodes.keys()].filter((u) => this.spec(u).kind === "virtual"));
    this.real = sorted([...this.nodes.keys()].filter((u) => !this.virtual.has(u)));
    let total = g.blockDelays.size;                    // een draad met blokvertraging telt als een box (een uitgangscel)
    for (const u of this.real) {
      const n = this.node(u), sp = this.spec(u), k = mcRole(sp) === "chan" ? mcChannels(n, sp).length : boxCells(n, sp);
      this.nch.set(u, k);
      total += k;
    }
    if (total > dev.outCells) throw new GraphError(`te veel nodes: ${total} (max ${dev.outCells})`);
    for (const u of this.real) this.resolved.set(u, g.resolveArgs(u));
    checkPins(this.real.map((u) => [u, this.node(u), this.resolved.get(u)![1] ?? 0]), dev.gpio);
    if (this.gates.size && !this.knows(IF_SKIP, IF_HOLD)) throw new GraphError("de MCU-firmware kent de if-box niet (firmware bijwerken)", sorted(this.gates.keys())[0]);
  }

  /** Buffers en DaisySP-objecten in de pool. Wat het draaiende programma gebruikt blijft bezet tot de wissel, dus geheugen dat nu vrijkomt
   *  wordt pas bij een volgende compilatie weer uitgedeeld. */
  private placePool() {
    const { dev, s } = this;
    this.busy = dev.regions(s).map(([a, n]) => [a, a + n]);
    this.bufid = dev.placeBuffers(this.g, this.real, (u) => this.spec(u), s, this.busy);
    // een box houdt zijn adres (en dus zijn toestand op de MCU) zolang type en buffer gelijk blijven
    for (const [u, d] of [...s.dsp]) {
      const buf = this.nodes.has(u) && !this.virtual.has(u) && this.node(u).type === d.type ? this.dspBuffer(u) : undefined;
      if (buf === undefined || buf?.[0] !== d.buf?.[0] || buf?.[1] !== d.buf?.[1]) s.dsp.delete(u);
    }
    for (const u of this.real) {
      const sp = this.spec(u);
      if (!isDsp(sp) || s.dsp.has(u)) continue;
      const n = dev.dspWords(sp.id), at = dev.alloc(this.busy, n, 4 * n <= FAST_OBJ, `'${sp.name}'`, u);
      s.dsp.set(u, { type: sp.id, at, buf: this.dspBuffer(u) });
    }
  }

  private bufIdOf(name: string, u: Uid): number {
    const id = this.bufid.get(name);
    if (id === undefined) throw new GraphError(`buffer '${name}' bestaat niet: maak hem met 'buffer ${name} grootte'`, u);
    return id;
  }
  /** De buffer van een DaisySP-box (looper, granular), of null. */
  private dspBuffer(u: Uid): Region | null {
    if (!this.spec(u).strs.length) return null;
    const name = bufName(this.node(u));
    this.bufIdOf(name, u);
    return this.s.bufs.get(name)!;
  }
  /** Ruwe bytes achter een instructie: buffer-id met adres en grootte of modus; bij DaisySP het adres (en buffer-id). */
  private bufBytes(u: Uid): number[] {
    const sp = this.spec(u), strs = splitArgs(this.node(u).args)[0];
    if (isDsp(sp)) return [...be3(this.s.dsp.get(u)!.at), ...(sp.strs.length ? [this.bufid.get(strs[0])!] : [])];
    const id = this.bufIdOf(strs[0], u);
    if (sp.name !== "buffer") return [id, bufMode(sp, strs)];
    const [at, size] = this.s.bufs.get(strs[0])!;
    return [id, ...be3(at), ...be3(size)];
  }

  // ---- de graph van de echte boxen -----------------------------------------------------------------------------------------------------------
  /** Volgorde en feedback op de echte boxen: een draad via bus.join/bus.split telt als draad van de echte bron. */
  private analyze() {
    const { g, eg, virtual } = this, into = new Map<Uid, Uid[]>(), seen = new LinkSet();
    for (const l of g.links) {
      const key = `${l[1]},${l[2]}`;
      if (virtual.has(l[1])) push(into, l[1], l[0]);
      this.byDst.set(key, [l[0], g.outletOf(l)]);
    }
    const sources = (u: Uid, been = new Set<Uid>(), out = new Set<Uid>()): Set<Uid> => {
      if (!virtual.has(u)) out.add(u);
      else if (!been.has(u)) {
        been.add(u);
        for (const src of into.get(u) ?? []) sources(src, been, out);
      }
      return out;
    };
    eg.nodes = new Map(this.real.map((u) => [u, this.node(u)]));
    for (const l of g.links) {
      if (virtual.has(l[1])) continue;
      for (const src of virtual.has(l[0]) ? sorted(sources(l[0])) : [l[0]]) {
        const x: Link = [src, l[1], l[2]];
        if (seen.has(x)) continue;
        seen.add(x);
        eg.links.push(x);
      }
    }
    eg.fixedDelays = new LinkSet([...g.fixedDelays].filter((l) => seen.has(l)));
    for (const l of [...g.blockDelays].sort(cmpSeq)) {
      const why = g.blockDelayOk(l);
      if (why) throw new GraphError(why, l[1]);
    }
    eg.blockDelays = new LinkSet([...g.blockDelays].filter((l) => seen.has(l)));
    this.an = eg.analyze();
    // Een lezer in het blokdeel heeft geen ring nodig: hij rekent voor het sampledeel, dus een bron daaruit is dan nog van een blok eerder.
    // Een bron uit het blokdeel zelf rekent na zijn lezer (late, zie orderCtrl).
    const ctrl = (this.ctrl = controlRate(eg, this.an, this.nodes, this.specs));
    this.late = new LinkSet([...eg.blockDelays].filter((l) => ctrl.has(l[0]) && ctrl.has(l[1])));
    eg.blockDelays = new LinkSet([...eg.blockDelays].filter((l) => !ctrl.has(l[1])));
    if (eg.blockDelays.size && !this.knows(ZB_RD, ZB_WR))
      throw new GraphError("de MCU-firmware kent blokvertraging op een draad niet (firmware bijwerken)", [...eg.blockDelays].sort(cmpSeq)[0][1]);
  }

  /** Matrices met een naam (knobs steps 4 2) en de read- en writeboxen erop. */
  private findGrids() {
    const names = new Map<string, Uid>();
    for (const u of this.real) {
      const sp = this.spec(u);
      if (!sp.grid) continue;
      if (this.wireTo(u, 3) && (this.wireTo(u, 0) || this.wireTo(u, 1))) throw new GraphError(`${sp.name}: kies een cel met index, of met row en col, niet met allebei`, u);
      const name = gridWords(this.node(u))[0];
      if (name === null) continue;
      if (names.has(name) || this.bufid.has(name)) throw new GraphError(`de naam '${name}' is al van een andere ${names.has(name) ? "matrix" : "buffer"}`, u);
      names.set(name, u);
    }
    for (const u of this.real) {
      const what = this.unitSpec(u).name, m = what === "read" || what === "write" ? names.get(bufName(this.node(u))) : undefined;
      if (m === undefined) continue;
      if (this.spec(m).grid === "trigger") throw new GraphError(`${what}: triggers hebben geen stand om te lezen of te schrijven`, u);
      if (!this.knows(GRID_READ, GRID_WRITE)) throw new GraphError(`de MCU-firmware kent ${what} op een matrix niet (firmware bijwerken)`, u);
      if (what === "write") {
        if (this.wireTo(m, 2) || this.wireTo(m, 4))
          throw new GraphError(`write: er zit een draad op ${this.wireTo(m, 2) ? "waarde" : "stand"} van '${this.spec(m).name} ${gridWords(this.node(m))[0]}'; die schrijft al in de cellen`, u);
        this.gridWritten.add(m);
      }
      this.gridOf.set(u, m);
    }
  }

  // ---- de celindeling -----------------------------------------------------------------------------------------------------------------------------
  /** Neemt een vrije cel in gebruik: nieuw, en (write) op 0 te zetten. */
  private takeCell(cell: number, write = true) {
    this.s.free.delete(cell);
    this.fresh.add(cell);
    if (write) this.writes.set(cell, 0);
  }
  /** De eerste van n vrije cellen achter elkaar: de laagste onder `below`, of (high) de hoogste. */
  private findCells(n: number, high: boolean, below = this.dev.cells): number | null {
    const free = this.s.free, all = (c: number) => { for (let k = 0; k < n; k++) if (!free.has(c + k)) return false; return true; };
    if (high) { for (let c = this.dev.cells - n; c >= 0; c--) if (all(c)) return c; } else for (let c = 0; c < below; c++) if (all(c)) return c;
    return null;
  }
  private lowestCell(what: string, u: Uid): number {
    const cell = this.findCells(1, false, this.dev.outCells);
    if (cell === null) throw new GraphError(`geen vrije cel voor ${what}`, u);
    this.takeCell(cell);
    return cell;
  }
  /** n toestandscellen voor box u. */
  private takeState(u: Uid, n: number) {
    const base = this.findCells(n, true);
    if (base === null) throw new GraphError("geheugen voor toestand is vol", u);
    for (let k = 0; k < n; k++) this.takeCell(base + k);
    this.s.blocks.set(u, [base, n]);
  }

  private releaseNode(u: Uid) {
    const s = this.s, [base, n] = s.blocks.get(u) ?? [0, 0];
    for (const c of s.chs.get(u) ?? [s.out.get(u)!.cell]) {
      s.pend.add(c);
      s.shadow.delete(c);
    }
    for (let k = 0; k < n; k++) s.pend.add(base + k);
    s.out.delete(u);
    s.chs.delete(u);
    s.blocks.delete(u);
  }

  /** Uitgangscellen (een per kanaal) en toestandscellen. Een box houdt zijn cellen zolang zijn type en aantal kanalen gelijk blijven. */
  private placeBoxes() {
    const { s, dev } = this;
    for (const c of s.pend) s.free.add(c);             // cellen die vorige keer vrijkwamen zijn nu pas herbruikbaar
    s.pend = new Set();
    for (const [u, o] of [...s.out])
      if (!this.nodes.has(u) || this.virtual.has(u) || o.type !== this.node(u).type || (s.chs.get(u)?.length ?? 1) !== this.nch.get(u)) this.releaseNode(u);
    for (const u of this.real) {
      if (s.out.has(u)) continue;
      const n = this.node(u), spec = this.spec(u), k = this.nch.get(u)!;
      let cells: number[] = [];
      if (spec.outs.length || statesOf(n, spec).length) {   // meerdere uitgangen (of standen): aaneengesloten (de MCU schrijft dst, dst+1, ...)
        const base = this.findCells(k, false, dev.outCells - k + 1);
        if (base === null) throw new GraphError("geen vrije cellen voor een box", u);
        cells = Array.from({ length: k }, (_, i) => base + i);
        for (const c of cells) this.takeCell(c);
      } else {
        for (let i = 0; i < k; i++) {
          const c = this.findCells(1, false, dev.outCells);
          if (c === null) throw new GraphError("geen vrije cel voor een box", u);
          this.takeCell(c, spec.kind !== "const");
          cells.push(c);
        }
      }
      s.out.set(u, { cell: cells[0], type: n.type });
      s.chs.set(u, cells);
      if (spec.state) this.takeState(u, spec.state);
    }
  }

  /** Draden met blokvertraging: een uitgangscel voor zb.rd en een ring in de pool (gedeeld met zb.wr); beide blijven zolang de draad blijft. */
  private placeBlockDelays() {
    const { s, eg } = this, delays = [...eg.blockDelays].sort(cmpSeq);
    for (const [l, v] of [...s.bw]) {
      if (eg.blockDelays.has(l)) continue;
      s.pend.add(v.cell);
      s.bw.delete(l);
    }
    delays.forEach((l, k) => {
      if (!s.bw.has(l)) {
        const cell = this.lowestCell("een draad met blokvertraging", l[1]);
        s.bw.set(l, { cell, at: this.dev.alloc(this.busy, ZB_WORDS, true, "blokvertraging", l[1]) });
      }
      const rd = -(ZB_IDS + 2 * k), wr = rd - 1;
      this.bwId.set(l, [rd, wr]);
      this.bwOf.set(rd, { l, rd: true }).set(wr, { l, rd: false });
      this.bwIn.set(`${l[1]},${l[2]}`, s.bw.get(l)!.cell);
    });
  }

  /** MIDI-learn: per box een midi.bind-instructie met een eigen cel. Een nieuwe of gewijzigde koppeling krijgt een nieuwe cel, zodat de box
   *  pas bij het volgende bericht meegaat. */
  private placeBinds() {
    const { s } = this, binds = new Map<Uid, BindKey>();
    for (const u of this.real) {
      const n = this.node(u), spec = this.spec(u);
      if (spec.grid) {                                 // per cel, met de cel van de stand en waar de matrix ziet welke cel het was
        const base = s.out.get(u)!.cell + GRID_OUT, touch = s.blocks.get(u)![0] + 2;
        gridCells(n).forEach((c, k) => {
          const b = midiBind(c, typeOf(c));
          if (!b) return;
          const f = cellFid(u, k);
          this.bindBox.set(f, u);
          binds.set(f, [...[b[0], b[1], b[2] + 32 * k, ...b.slice(3)].map(toRaw), base + k, touch]);
        });
        continue;
      }
      const b = midiBind(n, spec);
      if (!b) continue;
      if (!this.knows(BIND)) throw new GraphError("de MCU-firmware kent MIDI-learn op bedieningsboxen niet (firmware bijwerken)", u);
      binds.set(u, [...b.map(toRaw), spec.widget === "trigger" ? s.blocks.get(u)![0] : this.valueCell(u)]);
      this.bindBox.set(u, u);
    }
    for (const [u, b] of [...s.binds]) {
      const key = binds.get(u);
      if (key && !cmpSeq(key, b.key)) continue;
      s.pend.add(b.cell);
      s.binds.delete(u);
    }
    for (const u of sorted(binds.keys())) if (!s.binds.has(u)) s.binds.set(u, { cell: this.lowestCell("MIDI-learn", u), key: binds.get(u)! });
  }

  /** De cel met de stand van een bedieningsbox: zijn uitgang, of bij een toggle met standen de cel erachter. */
  private valueCell(u: Uid): number { return this.s.out.get(u)!.cell + (statesOf(this.node(u), this.spec(u)).length ? STATE_OUT : 0); }

  // ---- kanaallijsten en instructies --------------------------------------------------------------------------------------------------------------------
  private cellsOf(u: Uid): number[] { return this.s.chs.get(u) ?? [this.s.out.get(u)!.cell]; }

  /** Kanaallijst van een box (uitgang): de cellen van zijn kanalen, of een gedeelde constante. */
  private chan(u: Uid, outlet = 0, stack: string[] = []): Chan[] {
    const key = `${u},${outlet}`, have = this.memo.get(key);
    if (have) return have;
    const spec = this.specs.get(u)!, n = this.node(u);
    const up = (slot: number) => { const w = this.wireTo(u, slot); return w && this.chan(w[0], w[1], [...stack, key]); };
    let r: Chan[];
    if (!this.virtual.has(u)) {
      r = [...this.cellsOf(u)];
      if (spec.outs.length) r = r.slice(outlet, outlet + 1);          // elke uitgang is een eigen cel
      else if (statesOf(n, spec).length) r = r.slice(0, 1);           // (de cellen achter de uitgang van een toggle zijn geen kanalen)
    } else if (stack.includes(key)) r = [];                           // een lus die alleen uit draadwerk bestaat levert niets
    else if (mcRole(spec) === "combine") {
      r = [];
      for (let slot = 0; slot < nInputsOf(n, spec); slot++) r.push(...(up(slot) ?? [C(0)]));
    } else {                                                          // split
      const full = up(0) ?? [], sizes = n.args.map((a) => Math.trunc(a as number)), start = sizes.slice(0, outlet).reduce((a, b) => a + b, 0);
      r = full.slice(start, outlet < sizes.length ? start + sizes[outlet] : undefined);
    }
    this.memo.set(key, r);
    return r;
  }

  /** De n kanalen voor een ingang: te veel vallen af, te weinig: het laatste wordt herhaald. */
  private inList(u: Uid, slot: number, n: number, dflt: number): Chan[] {
    const bw = this.bwIn.get(`${u},${slot}`), w = this.wireTo(u, slot);
    const full: Chan[] = bw !== undefined ? [bw] : w ? this.chan(w[0], w[1]) : [];
    return Array.from({ length: n }, (_, k) => (full.length ? full[Math.min(k, full.length - 1)] : C(dflt)));
  }
  private inRef(u: Uid, slot: number, dflt: number): Ref { return addr(this.inList(u, slot, 1, dflt)[0]); }

  /** De eerste toestandscel van een box waarvan het type er zelf geen heeft (z per blok, write op een matrix). */
  private stateOf(u: Uid, n: number): number {
    if (!this.s.blocks.has(u)) this.takeState(u, n);
    return this.s.blocks.get(u)![0];
  }

  /** read of write (het type `base`) van box u: op een buffer, of op de cellen van een matrix. */
  private bufIns(u: Uid, base: Spec, cell: number, ins: Ref[]): Byte[] {
    const m = this.gridOf.get(u);
    if (m === undefined) return [base.id, A(cell), OB, ...ins, ...this.bufBytes(u)];
    const n = this.node(m), spec = this.spec(m), stepped = spec.grid === "toggle" || spec.grid === "momentary";
    const first = A(this.s.out.get(m)!.cell + GRID_OUT);
    const tail = [bufMode(this.spec(u), splitArgs(this.node(u).args)[0]), gridCells(n).length, stepped ? statesOf(n, spec).length || 1 : 0];
    if (base.name === "read") return [GRID_READ.id, A(cell), OB, ...ins, first, ...tail];
    const lims = stepped ? [C(0), C(0)] : this.resolved.get(m)![0].slice(GRID_IN, GRID_IN + 2).map(C);
    return [GRID_WRITE.id, A(cell), OB, A(this.stateOf(u, GRID_WRITE.state)), ...ins, first, ...lims, ...tail];
  }

  /** De instructie(s) van een box (een per kanaal bij een multikanaals box). zs: een z die buiten een lus per blok draait. Een negatief nummer
   *  is het schrijfdeel van een gesplitste delay, of een deel van een draad met blokvertraging. */
  private emit(u: Uid, zs = false): Byte[][] {
    const s = this.s, bw = this.bwOf.get(u);
    if (bw) {
      const { cell, at } = s.bw.get(bw.l)!;
      if (bw.rd) return [[ZB_RD.id, A(cell), OB, ...be3(at)]];
      const w = this.wireTo(bw.l[1], bw.l[2])!;
      return [[ZB_WR.id, A(cell), OB, addr(this.chan(w[0], w[1])[0]), ...be3(at)]];
    }
    if (u < 0 || this.split.has(u)) {
      const d = absUid(u), raws = this.resolved.get(d)![0], cell = A(this.cellsOf(d)[0]), inp = (slot: number) => this.inRef(d, slot, raws[slot]);
      return u < 0 ? [[DELAY_WR.id, cell, OB, inp(0), inp(2), cell, ...this.bufBytes(d)]] : [[DELAY_RD.id, cell, OB, inp(1), ...this.bufBytes(d)]];
    }
    const n = this.node(u), spec = this.spec(u), [raws, imm] = this.resolved.get(u)!, cells = this.cellsOf(u);
    if (mcRole(spec) === "chan") {
      const base = named(spec.mc!.base), param = spec.mc!.param, args = mcChannels(n, spec);
      const all = spec.inputs.length ? this.inList(u, 0, cells.length, toRaw(spec.inputs[0].default)) : [];
      return cells.map((cell, k) => {
        const ins = base.inputs.map((_, i) => (param === i ? C(toRaw(args[k])) : addr(all[k])));
        return param === "buf" ? this.bufIns(u, base, cell, ins) : [base.id, A(cell), OB, ...ins, ...(param === "imm" ? [Math.trunc(args[k])] : [])];
      });
    }
    if (zs) return [[ZS.id, A(cells[0]), OB, A(this.stateOf(u, 1)), this.inRef(u, 0, raws[0])]];
    const ins = raws.map((raw, i) => this.inRef(u, i, raw));
    if (spec.name === "read" || spec.name === "write") return [this.bufIns(u, spec, cells[0], ins)];
    if (spec.name === "num" && holdsValue(n, spec)) ins[ins.length - 1] = A(cells[0]);   // getalbox zonder draad: hij leest zijn eigen cel
    const b: Byte[] = [spec.id, A(cells[0]), OB, ...(spec.state ? [A(s.blocks.get(u)![0])] : []), ...ins];
    if (spec.imm) b.push(imm!);
    if (spec.grid) {                                   // welke ingangen een draad hebben: de andere veranderen niets
      let wired = gridWords(n)[1] === "col" ? 128 : 0;
      for (let i = 0; i < nInputsOf(n, spec); i++) if (this.wireTo(u, i)) wired |= 1 << i;
      b.push(wired, ...gridShape(n), ...(spec.states ? [statesOf(n, spec).length] : []));
    } else if (spec.states) b.push(statesOf(n, spec).length + (this.wireTo(u, 1) ? 128 : 0));   // hoeveel standen, en of index een draad heeft
    else if (spec.name === "digital.in") b.push(((n.args[1] ?? 1) as number) & 255);   // pull-up (1), pull-down (255) of geen
    else if (spec.immlen) b.push(...this.bufBytes(u));
    return [b];
  }

  // ---- volgorde en blokplanning ---------------------------------------------------------------------------------------------------------------------------
  /** Blokdeel (ctrl) en sampledeel, met delays in een lus gesplitst en de delen van gesplitste delays en blokdraden erbij (sampleX). */
  private order() {
    const { eg, an, apos, split } = this, delays = [...eg.blockDelays].sort(cmpSeq);
    this.sample = an.order.filter((u) => !this.ctrl.has(u));
    an.order.forEach((u, k) => apos.set(u, k));
    const sset = (this.sset = new Set(this.sample)), at = (u: Uid) => apos.get(u)!;
    // Een delay waarvan in/feedback uit een box komt die later rekent (een lus door de delay): delay.rd op zijn plek en delay.wr na de
    // laatste bron van in/feedback. Ook een lus via een z: gesplitst kan die lus per blok.
    const compOf = new Map<Uid, number>(), isDelay = (u: Uid) => this.spec(u).id === DELAY_ID;
    if (this.sample.some(isDelay))
      tarjan(this.sample, eg.links.filter((l) => sset.has(l[0]) && sset.has(l[1]) && !eg.blockDelays.has(l))).forEach((c, k) => { for (const x of c) compOf.set(x, k); });
    for (const u of this.sample.filter(isDelay)) {
      const late = eg.links.filter((l) => l[1] === u && DELAY_LATE.includes(l[2]) && sset.has(l[0]) && !eg.blockDelays.has(l)).map((l) => l[0]);
      const lateNz = late.filter((x) => this.spec(x).kind !== "delay");   // een z rekent per sample als laatste: die telt niet voor de plek
      if (!lateNz.some((x) => at(x) >= at(u)) && !late.some((x) => compOf.get(x) === compOf.get(u))) continue;
      if (!this.knows(DELAY_RD, DELAY_WR)) throw new GraphError("de MCU-firmware kent een delay in een lus niet (firmware bijwerken)", u);
      split.set(u, [...lateNz, u].reduce((a, b) => (at(b) > at(a) ? b : a)));
    }
    const x = this.sampleX, behind = new Map<Uid, Uid[]>();
    for (const [d, after] of split) push(behind, after, d);
    delays.forEach((l, k) => {
      const rd = this.bwId.get(l)![0];
      x.push(rd);
      apos.set(rd, -1 - (delays.length - k) * 1e-3);
    });
    for (const u of this.sample) {
      x.push(u);
      for (const d of sortBy(behind.get(u) ?? [], at)) {
        x.push(neg(d));
        apos.set(neg(d), at(u) + 0.5);
      }
    }
    delays.forEach((l, k) => {
      const wr = this.bwId.get(l)![1], inside = sset.has(l[0]);        // na de bron; bron uit het blokdeel of een constante: na de zb.rd's
      apos.set(wr, inside ? at(l[0]) + 0.25 : -0.5 + k * 1e-3);
      x.splice(inside ? x.indexOf(l[0]) + 1 : delays.length, 0, wr);
    });
  }

  /** De volgorde van het blokdeel. Met if-boxen: elke poort voor zijn inhoud, en de inhoud bij elkaar. Boxen met een draad ertussen, een
   *  gedeelde buffer of MIDI-uit houden hun onderlinge volgorde. */
  private orderCtrl() {
    const { an, eg, ctrl, apos, cond } = this, base = an.order.filter((u) => ctrl.has(u));
    this.ctrlOrder = base;
    const zs = new Set(base.filter((u) => this.spec(u).kind === "delay"));
    if (!this.gates.size && !this.late.size && !eg.links.some((l) => zs.has(l[0]) && ctrl.has(l[1]))) return;
    for (const u of sorted(this.gates.keys()))
      if (!ctrl.has(u))
        throw new GraphError("if: de voorwaarde (eerste ingang) moet block-rate zijn, want de if beslist een keer per tick. Zet de "
          + "box die hem levert op block-rate (selecteer hem en druk R)", u);
    const edges = new EdgeSet(), last = new Map<string, Uid>();
    for (const l of eg.links) {
      const [a, b] = l;
      if (a === b || !ctrl.has(a) || !ctrl.has(b) || this.late.has(l) || zs.has(a) || zs.has(b)) continue;
      apos.get(a)! < apos.get(b)! ? edges.add(a, b) : edges.add(b, a);
    }
    for (const u of base) {
      const sp = this.unitSpec(u), name = sp.strs.length && !this.spec(u).grid ? splitArgs(this.node(u).args)[0][0] : undefined;
      for (const key of [...(name !== undefined ? [`buf ${name}`] : []), ...(MIDI_OUTS.has(sp.name) ? ["midi"] : [])]) {
        if (last.has(key)) edges.add(last.get(key)!, u);
        last.set(key, u);
      }
    }
    for (const [u, c] of cond) if (ctrl.has(u)) edges.add(c, u);
    const rev = [...this.late].filter(([src, dst]) => src !== dst).map(([src, dst]) => [dst, src] as const);   // de lezer voor zijn bron: in die cel staat nog de vorige tick
    const own = this.orderZ(base, [...edges], rev, zs), plan = (e: (readonly [Uid, Uid])[]) => {
      const all = new EdgeSet();
      for (const [a, b] of e) all.add(a, b);
      return groupOrder(base, all, (u) => apos.get(u)!, (u) => cond.get(u) ?? null);
    };
    const order = plan([...own, ...rev]), plain = order ?? (rev.length ? plan(own) : null);
    if (!order && plain)
      throw new GraphError("blokvertraging: deze box rekent block-rate en krijgt de bron ook zonder vertraging binnen "
        + "(rechtstreeks of via andere boxen); gebruik voor de vertraagde draad een [z]", [...this.late].sort(cmpSeq)[0][1]);
    if (!order)                                        // een box in een if bepaalt (in dezelfde tick) de voorwaarde van die if
      throw new GraphError("if: de voorwaarde hangt af van de inhoud van de if zelf; zet er een [z] tussen (dan telt de vorige tick)", sorted(this.gates.keys())[0]);
    this.ctrlOrder = order;
  }

  /** De volgorde rond de z's van het blokdeel, zodat elke lezer de vorige tick ziet: een z (met toestand) komt na zijn bron en voor zijn lezers.
   *  In een lus kan dat niet: daar komt hij voor zijn bron en kopieert hij diens cel (zCopy), waar dan nog de vorige tick in staat. Hangt de
   *  poort van zijn if van de z af, dan kijkt hij naar de poort van de vorige tick. */
  private orderZ(base: Uid[], edges: (readonly [Uid, Uid])[], rev: (readonly [Uid, Uid])[], zs: Set<Uid>): (readonly [Uid, Uid])[] {
    const { ctrl, cond } = this, comp = new Map<Uid, number>();
    const links = this.eg.links.filter((l) => ctrl.has(l[0]) && ctrl.has(l[1]) && (zs.has(l[0]) || zs.has(l[1]))).map((l) => [l[0], l[1]] as const);
    tarjan(base, [...edges, ...rev, ...links]).forEach((c, k) => { for (const u of c) comp.set(u, k); });
    const loop = (a: Uid, b: Uid) => comp.get(a) === comp.get(b);
    for (const [a, b] of links) if (zs.has(b) && loop(a, b)) this.zCopy.add(b);
    return [...edges.filter(([a, b]) => !(zs.has(b) && cond.get(b) === a && loop(a, b))), ...links.map(([a, b]) => (this.zCopy.has(b) ? [b, a] as const : [a, b] as const))];
  }

  /** Het stuk van het blokdeel dat alleen draait na MIDI of een wijziging in de editor, vooraan. */
  private splitIdle() {
    if (!this.knows(IDLE_SKIP)) return;
    const idle = idlePart(this.eg, [...this.an.broken, ...this.late], this.ctrlOrder, (u) => this.unitSpec(u).name, this.cond, this.gridWritten), set = new Set(idle);
    if (idle.length + this.s.binds.size < 2) return;   // (overslaan kost zelf ook een instructie)
    this.idle = idle;
    this.useIdle = true;
    this.ctrlOrder = [...idle, ...this.ctrlOrder.filter((u) => !set.has(u))];
  }

  /** De poort van box u in het sampledeel (een draad met blokvertraging hoort bij een if als beide kanten erin zitten), of null. */
  private condOf(u: Uid): Uid | null {
    const bw = this.bwOf.get(u), at = (x: Uid) => this.cond.get(x) ?? null;
    return !bw ? at(absUid(u)) : at(bw.l[0]) === at(bw.l[1]) ? at(bw.l[0]) : null;
  }
  /** Zit de if met poort c in (of is het) de if met poort `gate`? */
  private inside(c: Uid | null, gate: Uid): boolean {
    while (c !== null && c !== gate) c = this.gates.get(c)!;
    return c !== null;
  }
  /** midi.sysexoutbuf in modus verandering kijkt alleen naar het eind van het blok: zijn buffer en hijzelf hoeven niet per sample. */
  private sxChange(u: Uid): boolean { return this.unitSpec(u).name === "midi.sysexoutbuf" && splitArgs(this.node(u).args)[0][1] === "verandering"; }

  /** Maakt de volgorde tussen de writes v niet uit: een write, of elke write op een eigen vaste plek. */
  private orderFree(v: Uid[]): boolean {
    if (v.length === 1) return true;
    const at = v.map((u) => {
      const l = this.eg.links.find((x) => x[1] === u && x[2] === 0);
      return l && this.spec(l[0]).kind === "const" ? this.node(l[0]).args[0] : undefined;
    });
    return !at.includes(undefined) && new Set(at).size === at.length;
  }

  /** Het sampledeel in blokken en eilanden (segs). */
  private planSegments() {
    const { eg, an, sample, sset, split } = this, edges = new EdgeSet(), late = (l: Link): Uid => (split.has(l[1]) && DELAY_LATE.includes(l[2]) ? neg(l[1]) : l[1]);
    this.segs = [[true, this.sampleX]];                // zonder blokuitvoering (oude firmware): alles per sample
    if (!this.knows(TMP_GET, TMP_PUT, ZS) || !sample.length) return;
    for (const l of eg.links) {
      if (eg.blockDelays.has(l)) {                     // blokdraad: bron -> zb.wr, zb.rd -> lezer, zb.rd voor zb.wr
        const [rd, wr] = this.bwId.get(l)!;
        edges.add(rd, late(l));
        edges.add(rd, wr);
        if (sset.has(l[0])) edges.add(l[0], wr);
      } else if (sset.has(l[0]) && sset.has(l[1])) edges.add(l[0], late(l));
    }
    for (const d of split.keys()) edges.add(d, neg(d));
    const together: Uid[][] = [...an.broken].filter((l) => sset.has(l[0]) && sset.has(l[1])).map((l) => [l[0], l[1]]);
    // een delay.rd per blok leest een heel stuk vooruit: dat kan alleen met een vaste vertraging; anders lezen en schrijven samen per sample
    for (const d of split.keys()) if (eg.links.some((l) => l[1] === d && l[2] === 1 && sset.has(l[0]))) together.push([d, neg(d)]);
    const lazy = new Map<string, Uid[]>(), users = new Map<string, Uid[]>(), written = new Set<string>(), readers = new Set<string>();
    for (const u of sample) if (this.sxChange(u)) push(lazy, bufName(this.node(u)), u);
    for (const u of sample) {
      const bs = this.unitSpec(u);
      if (bs.name === "write") for (const x of lazy.get(bufName(this.node(u))) ?? []) edges.add(u, x);
      if (!["read", "write", "midi.sysexoutbuf"].includes(bs.name) && !(isDsp(bs) && bs.strs.length)) continue;
      const name = splitArgs(this.node(u).args)[0][0];
      if (name === undefined) continue;
      push(users, name, u);
      if (bs.name !== "read" && bs.name !== "midi.sysexoutbuf") written.add(name);
      if (bs.name !== "write") readers.add(name);
    }
    // alleen writes op een buffer: geen eiland nodig, als de volgorde tussen de writes niet uitmaakt
    for (const [k, v] of users) if (written.has(k) && v.length > 1 && !lazy.has(k) && (readers.has(k) || !this.orderFree(v))) together.push(v);
    const midi = sample.filter((u) => MIDI_OUTS.has(this.unitSpec(u).name) && !this.sxChange(u));
    if (midi.length > 1) together.push(midi);
    this.segs = planBlocks(this.sampleX, edges, together, this.apos, new Set(sample.filter((u) => this.spec(u).kind === "delay")),
      this.gates.size ? new Map(this.sampleX.map((u) => [u, this.condOf(u)])) : null);
  }

  // ---- het programma ------------------------------------------------------------------------------------------------------------------------------------------
  /** Het programma als lijst instructies, met de box op elke byte-offset. Zijn er te veel tijdelijke buffers nodig, dan alles per sample. */
  private buildPlan() {
    let plan = this.layout(this.segs);
    if (!plan) {
      this.segs = [[true, this.sampleX]];
      plan = this.layout(this.segs)!;
    }
    this.seq = [...this.ctrlOrder, ...this.segs.flatMap(([, us]) => us.filter((u) => u > 0))];
    let pos = 0, ctrl = -1, words = 0;
    for (const x of plan) {
      if (x.mode !== "ctrl" && ctrl < 0) ctrl = pos;
      this.offsets.set(pos, x.uid);
      pos += encLen(x.b);
      words += prepWords(typeAt(x));
    }
    if (pos > this.dev.progBytes) throw new GraphError(`programma te groot: ${pos} bytes (max ${this.dev.progBytes})`);
    const cap = prepCap(this.dev.progBytes);
    if (words > cap) throw new GraphError(`programma te groot: voorbereid ${4 * words} bytes op de MCU (max ${4 * cap})`);
    this.plan = plan;
    this.ctrlLen = ctrl < 0 ? pos : ctrl;
  }

  /** Instructies met tmp.get/tmp.put en tijdelijke buffers; null als er meer buffers tegelijk nodig zijn dan de MCU heeft. */
  private layout(segs: Segment[]): Ins[] | null {
    const all = this.instructions(segs), linked = this.tmpLinks(all);
    return this.tmpBuffers(all, this.gates.size ? this.addSkips(linked) : linked);
  }

  /** Alle instructies in volgorde: MIDI-learn, het blokdeel, dan de stukken van het sampledeel. */
  private instructions(segs: Segment[]): Ins[] {
    const s = this.s, out: Ins[] = [];
    for (const [u, { cell, key }] of [...s.binds].sort((a, b) => cmp(a[1].cell, b[1].cell)))   // op celvolgorde: adopt geeft hetzelfde programma
      out.push({ b: [(key.length > 8 ? BINDC : BIND).id, A(cell), OB, ...key.slice(0, 7).map(C), ...key.slice(7).map(A)], uid: this.bindBox.get(u)!, mode: "ctrl", cond: null });
    this.ctrlOrder.forEach((u, k) => {                 // een z in het blokdeel: met toestand, een tick vertraging
      if (k === this.idle.length) this.skipIdle(out);
      for (const b of this.emit(u, this.spec(u).name === "z" && !this.zCopy.has(u))) out.push({ b, uid: u, mode: "ctrl", cond: this.cond.get(u) ?? null });
    });
    if (this.idle.length === this.ctrlOrder.length) this.skipIdle(out);
    segs.forEach(([isl, us], seg) => {
      const whole = isl && us.every((u) => this.condOf(u) === this.condOf(us[0]));   // een eiland helemaal in een if: in een keer over te slaan
      for (const u of us) {
        const bw = this.bwOf.get(u), uid = bw ? bw.l[bw.rd ? 1 : 0] : absUid(u);
        for (const b of this.emit(u, !isl && u > 0 && this.spec(u).kind === "delay")) out.push({ b, uid, mode: isl ? "isl" : "blk", seg, cond: this.condOf(u), whole });
      }
    });
    return this.holdZ(out);
  }

  /** Zet idle.skip voor de instructies die er nu staan (MIDI-learn en idle). */
  private skipIdle(all: Ins[]) {
    if (!this.useIdle) return;
    const n = all.reduce((t, x) => t + encLen(x.b), 0);
    all.unshift({ b: [IDLE_SKIP.id, A(0), OB, n & 255, n >> 8], uid: all[0].uid, mode: "ctrl", cond: null });
  }

  /** Een if die uit is houdt de laatst gehoorde waarde vast. Bij een z per sample staat in zijn cel dan al de volgende (hij draait na zijn
   *  lezers). Lezers buiten de if krijgen daarom een kopie: een sah aan het begin van het eiland, die volgt zolang de poort aan is. */
  private holdZ(all: Ins[]): Ins[] {
    const s = this.s, copies = new Map<number, Ins[]>(), held = new Set<Uid>(), zs = new Map<number, Ins>();
    if (this.gates.size) for (const x of all) if (x.mode === "isl" && x.b[0] === Z.id && x.cond !== null) zs.set(dst(x), x);
    for (const [cell, z] of zs) {
      const gate = z.cond!, readers: [Ins, number][] = [];
      for (const x of all) {
        if (this.inside(x.cond ?? null, gate)) continue;
        for (const k of inPos(x)) { const a = x.b[k]; if (isRef(a) && a.t === "a" && a.v === cell) readers.push([x, k]); }
      }
      if (!readers.length) continue;
      if (!s.holds.has(z.uid)) s.holds.set(z.uid, this.lowestCell("een z in een if", z.uid));
      held.add(z.uid);
      const c = A(s.holds.get(z.uid)!);                // uitgang en toestand in een: daaraan herkent recall hem
      for (const [x, k] of readers) x.b[k] = c;
      push(copies, z.seg!, { ...z, b: [SAH.id, c, OB, c, A(this.cellsOf(gate)[0]), A(cell)], cond: z.whole ? gate : null });
    }
    for (const [u, c] of [...s.holds]) {
      if (held.has(u)) continue;
      s.holds.delete(u);
      s.pend.add(c);
      s.shadow.delete(c);
    }
    return all.flatMap((x) => {
      const extra = x.mode === "isl" ? copies.get(x.seg!) : undefined;
      if (extra) copies.delete(x.seg!);
      return extra ? [...extra, x] : [x];
    });
  }

  /** Waar een waarde tussen blokken en eilanden gaat: een blok schrijft in een tijdelijke uitgangsbuffer (ob), een eiland haalt een buffer op
   *  (tmp.get) en zet zijn waarde erin (tmp.put). Sleutels: "ob p" en "put p c" (p: de instructie die hem maakt). */
  private tmpLinks(all: Ins[]): Ins[] {
    const prod = new Map<number, number>(), gets = new Map<number, { key: string; c: number }[]>(), puts = new Map<number, number[]>();
    const addTo = <V>(m: Map<number, V[]>, k: number, v: V, same: (x: V) => boolean) => { if (!m.get(k)?.some(same)) push(m, k, v); };
    all.forEach((x, i) => { if (x.mode !== "ctrl") for (const c of outsOf(x)) prod.set(c, i); });
    all.forEach((x, i) => {
      if (x.mode === "ctrl") return;
      for (const k of inPos(x)) {
        const a = x.b[k], p = isRef(a) && a.t === "a" ? prod.get(a.v) : undefined;
        if (p === undefined || p === i) continue;      // (een getalbox zonder draad leest zijn eigen cel)
        const c = (a as Ref).v, maker = all[p];
        if (maker.mode === "isl" && x.mode === "isl" && maker.seg === x.seg) continue;   // in hetzelfde eiland: gewoon de cel
        const key = maker.mode === "blk" ? `ob ${p}` : `put ${p} ${c}`;
        if (maker.mode === "blk") maker.ob = true;
        else addTo(puts, p, c, (y) => y === c);
        if (x.mode === "blk") x.b[k] = { t: "t", v: c, key };
        else addTo(gets, x.seg!, { key, c }, (y) => y.key === key && y.c === c);
      }
    });
    const out: Ins[] = [], done = new Set<number>();
    all.forEach((x, i) => {
      if (x.mode === "ctrl") { out.push(x); return; }
      const cond = x.whole ? x.cond : null;            // in een gemengd eiland: altijd
      if (x.mode === "isl" && !done.has(x.seg!)) {
        done.add(x.seg!);
        for (const { key, c } of gets.get(x.seg!) ?? [])
          out.push({ b: [TMP_GET.id, A(c), OB, { t: "t", v: c, key }], uid: all[Number(key.split(" ")[1])].uid, mode: "isl", seg: x.seg, whole: x.whole, cond });
      }
      const pl = (puts.get(i) ?? []).map((c): Ins => ({ b: [TMP_PUT.id, A(c), OB, A(c)], uid: x.uid, mode: "isl", make: `put ${i} ${c}`, base: c, n: 1, seg: x.seg, whole: x.whole, cond }));
      if (x.ob) Object.assign(x, { make: `ob ${i}`, base: dst(x), n: outsOf(x).length });
      out.push(...(x.b[0] === Z.id ? [...pl, x] : [x, ...pl]));   // z in een lus: de cel is nog de vorige sample (z draait na zijn lezers)
    });
    return out;
  }

  /** De if-boxen: voor elke reeks instructies van dezelfde if een if.skip, en erna een if.hold voor elke tijdelijke buffer die iets buiten de
   *  if leest: die krijgt dan de laatste waarde. In een eiland met boxen van buiten de if staat de if.skip in het eiland (per sample). */
  private addSkips(list: Ins[]): Ins[] {
    const readers = new Map<string, Map<number, (Uid | null)[]>>();   // tijdelijke buffer -> cel -> de poorten van de lezers
    for (const x of list) {
      for (const a of x.b) {
        if (!isRef(a) || a.t !== "t") continue;
        if (!readers.has(a.key!)) readers.set(a.key!, new Map());
        push(readers.get(a.key!)!, a.v, x.cond ?? null);
      }
    }
    const level = (x: Ins) => (x.mode !== "isl" ? x.mode : x.whole ? "blk" : `isl ${x.seg}`), out: Ins[] = [];
    for (let i = 0; i < list.length;) {
      const c = list[i].cond ?? null, lv = level(list[i]), start = i++;
      while (i < list.length && (list[i].cond ?? null) === c && level(list[i]) === lv) i++;
      const run = list.slice(start, i);
      if (c === null) { out.push(...run); continue; }
      const gate = A(this.cellsOf(c)[0]), n = run.reduce((t, x) => t + encLen(x.b), 0);
      out.push({ b: [IF_SKIP.id, gate, OB, gate, n & 255, n >> 8], uid: c, mode: lv === "ctrl" || lv === "blk" ? lv : "isl" }, ...run);
      for (const x of run) {
        for (const [cell, conds] of x.make ? sortBy(readers.get(x.make) ?? [], (e) => e[0]) : [])
          if (!conds.every((r) => this.inside(r, c))) out.push({ b: [IF_HOLD.id, A(cell), OB, gate], uid: c, mode: "blk", hold: { key: x.make!, off: cell - x.base! } });
      }
    }
    return out;
  }

  /** Tijdelijke buffers: van de maker tot de laatste lezer, daarna weer vrij. Zet de sleutels om in adressen; null als ze niet passen. */
  private tmpBuffers(all: Ins[], list: Ins[]): Ins[] | null {
    const last = new Map<string, number>(), ends = new Map<number, string[]>(), free = Array<boolean>(NTMP).fill(true), ids = new Map<string, { at: number; base: number }>();
    list.forEach((x, j) => {
      for (const a of x.b) if (isRef(a) && a.t === "t") last.set(a.key!, j);
      if (x.hold) last.set(x.hold.key, j);
    });
    for (const [key, j] of last) push(ends, j, key);
    for (const [j, x] of list.entries()) {
      if (x.make && last.has(x.make)) {
        const n = x.n!;
        let at = 0;
        while (at + n <= NTMP && !free.slice(at, at + n).every(Boolean)) at++;
        if (at + n > NTMP) return null;
        free.fill(false, at, at + n);
        ids.set(x.make, { at, base: x.base! });
        x.obid = at;
      }
      if (x.hold) x.obid = ids.get(x.hold.key)!.at + x.hold.off;     // if.hold vult de buffer van een overgeslagen box
      for (const key of ends.get(j) ?? []) {
        const id = ids.get(key), [kind, p] = key.split(" ");
        if (id) free.fill(true, id.at, id.at + (kind === "ob" ? outsOf(all[Number(p)]).length : 1));
      }
    }
    for (const x of list) x.b = x.b.map((a) => { if (!isRef(a) || a.t !== "t") return a; const { at, base } = ids.get(a.key!)!; return { t: "t", v: TMP_ADDR + at + a.v - base }; });
    return list;
  }

  // ---- waarden in de cellen ----------------------------------------------------------------------------------------------------------------------------------
  /** Een waarde die de editor beheert: alleen schrijven als hij anders is dan wat de MCU heeft. */
  private setValue(cell: number, raw: number) {
    if (this.s.shadow.get(cell) === raw) return;
    this.writes.set(cell, raw);
    this.s.shadow.set(cell, raw);
  }

  /** Constante-cellen voor losse ingangen (gedeeld per waarde). */
  private placeConsts() {
    const s = this.s, needed = new Map<number, number>();
    for (const x of this.plan) for (const b of x.b) if (isRef(b) && b.t === "c" && !needed.has(b.v)) needed.set(b.v, b.v);
    for (const [raw, { cell }] of [...s.consts]) {
      if (needed.has(raw)) continue;
      s.consts.delete(raw);
      s.pend.add(cell);
      s.shadow.delete(cell);
    }
    for (const raw of needed.values()) {
      if (s.consts.has(raw)) continue;
      const cell = this.findCells(1, true);
      if (cell === null) throw new GraphError("geheugen voor constanten is vol");
      this.takeCell(cell, false);
      s.consts.set(raw, { cell, raw });
    }
    for (const { cell, raw } of s.consts.values()) this.setValue(cell, raw);
  }

  /** Const-nodes en bediening: waarde in de eigen uitgangscel; triggers: de klikteller. */
  private writeValues() {
    const s = this.s;
    for (const u of this.real) {
      const n = this.node(u), spec = this.spec(u), { mine, mcu } = controlCells(s, u, n, spec);
      for (const c of mcu) s.shadow.delete(c);
      for (const [c, raw] of mine) this.setValue(c, raw);
      // een nieuwe trigger krijgt de klikteller ook in cel 1 (wat de MCU al gezien heeft): geen puls bij het maken
      const base = spec.widget === "trigger" && (n.hits ?? null) !== null ? s.blocks.get(u)![0] : null;
      if (base !== null && this.fresh.has(base)) this.setValue(base + 1, toRaw(n.hits!));
    }
  }

  /** De cellen met wat er door de platte draad l gaat, een per kanaal. */
  private wireCells(l: Link): (number | null)[] {
    if (!this.redrawn) {
      this.redrawn = new LinkMap();
      for (const [now, old] of this.drawn) if (!this.redrawn.has(old)) this.redrawn.set(old, now);
    }
    const now = this.redrawn.get(l) ?? l, src = this.wireTo(now[1], now[2]);   // (uit een dac: de bron ervan)
    return src ? this.chan(...src).map((c) => (typeof c === "number" ? c : this.s.consts.get(c.v)?.cell ?? null)) : [];
  }

  /** De bytes van het programma en wat de editor erbij moet weten. */
  private result(): Compiled {
    const { s, real, eg } = this, prog: number[] = [];
    for (const x of this.plan) {
      x.b.forEach((a, k) => {
        if (k === 2) prog.push((x.obid ?? OB_NONE) | (x.mode === "isl" ? OB_ISLAND : 0));
        else if (isRef(a)) { const v = a.t === "c" ? s.consts.get(a.v)!.cell : a.v; prog.push(v & 255, v >> 8); } else prog.push(a);
      });
    }
    const outCell = new Map(real.map((u) => [u, s.out.get(u)!.cell])), views = new Map<Uid, number>(), mcuSets = new Set<Uid>();
    const into = new Set(eg.links.map((l) => l[1])), touched = new Set(eg.links.flatMap((l) => [l[0], l[1]])), wired = (u: Uid, k: number) => eg.links.some((l) => l[1] === u && l[2] === k);
    const mcuValue = (u: Uid) => { views.set(u, this.valueCell(u)); mcuSets.add(u); };
    for (const u of real) if (this.spec(u).viewer || this.node(u).follow) views.set(u, outCell.get(u)!);   // meter, en num met een draad
    for (const u of s.binds.keys()) if (this.bindBox.get(u) === u && isValueWidget(this.spec(u).widget)) mcuValue(u);
    for (const u of real) {                            // matrix: de cellen die de MCU kan zetten, en met een draad welke cel er gekozen is
      if (!this.spec(u).grid) continue;
      if (touched.has(u)) views.set(u, outCell.get(u)!);
      const all = this.gridWritten.has(u) || wired(u, 2) || wired(u, 4);
      gridCells(this.node(u)).forEach((_, k) => {
        const f = cellFid(u, k);
        if (!all && !s.binds.has(f)) return;
        views.set(f, outCell.get(u)! + GRID_OUT + k);
        mcuSets.add(f);
      });
    }
    for (const u of real) if (["toggle", "momentary"].includes(this.spec(u).widget ?? "") && into.has(u)) mcuValue(u);   // die zet de MCU ook zelf om
    let watchN = 0;
    for (const [u, c] of views) watchN = Math.max(watchN, c + (this.specs.get(u)?.grid ? 2 : 1));
    return {
      program: Uint8Array.from(prog), order: this.seq, outCell, watchN, delays: new LinkSet([...this.an.broken].map((l) => this.drawn.get(l) ?? l)),
      writes: [...this.writes].sort((a, b) => a[0] - b[0]), fresh: this.fresh, offsets: this.offsets, views, chan: new Map(real.map((u) => [u, [...this.cellsOf(u)]])),
      ctrlLen: this.ctrlLen, ctrl: this.ctrl, mcuSets, wire: (_g, l) => this.wireCells(l), flat: this.g, owner: new Map(), delayWires: new Map(), blockWires: new Map(), boxesUsed: 0, cellsUsed: 0,
    };
  }
}

/** Van een box in de platte graph: de cellen die de editor zet, met hun waarde (mine), en de uitgangen die van de MCU zijn. Ook om alleen een
 *  stand te sturen, zonder te compileren (Device.turn). */
export function controlCells(s: Layout, u: Uid, n: GNode, spec: Spec): { mine: [number, number][]; mcu: number[] } {
  const mine: [number, number][] = [], out = s.out.get(u)?.cell, states = statesOf(n, spec) as number[];
  if (out === undefined) return { mine, mcu: [] };
  const put = (cell: number, v: number) => { mine.push([cell, toRaw(v)]); };
  let mcu: number[] = [];
  if (spec.grid) {                                     // de stand van elke cel, en welke cel de editor het laatst aanraakte
    const base = out + GRID_OUT, cells = gridCells(n);
    mcu = Array.from({ length: GRID_OUT }, (_, k) => out + k);                        // rij, kolom, waarde en index
    if (isValueWidget(spec.grid)) cells.forEach((c, k) => put(base + k, constValue(c, typeOf(c))));   // (bij triggers een teller van de MCU)
    states.forEach((v, k) => put(base + cells.length + k, v));
    if ((n.touch ?? null) !== null) put(s.blocks.get(u)![0], n.touch!);
  } else if (holdsValue(n, spec)) {
    const cell = out + (states.length ? STATE_OUT : 0);
    if (states.length) mcu = [out];                    // de uitgang zelf
    put(cell, constValue(n, spec));
    states.forEach((v, k) => put(cell + 1 + k, v));
  } else mcu = s.chs.get(u) ?? [out];
  if (spec.widget === "trigger" && (n.hits ?? null) !== null) put(s.blocks.get(u)![0], n.hits!);
  return { mine, mcu };
}
