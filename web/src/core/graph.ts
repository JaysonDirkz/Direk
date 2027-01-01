/** Het graph-model zonder MCU (editor/graph.py): de Graph zelf, de analyse (volgorde, feedback, blokken), flatten() en het delen van
 *  modules. Zie compile.ts voor het geheugenmodel van de MCU. */
import {
  argSlots, argValue, BUF_MAX, bankSize, cellsDict, clearArg, countError, delayLate, dropWiredArgs, firstStr, GraphError, gridCells, GRID_IN, gridLimits, hasSub,
  IO, isExpr, isLevel, keptVal, LOOKUP, LOOKUP_NODE, LOOP_MUL, macroError, MAX_LOOP, maxArgs, mcArgsError, mcRole, nInputsOf, nOutletsOf, nOuts, named, numArg, numberPorts,
  portName, portProblem, portsOf, push, renumberCells, splitArgs, strsError, SYSEX_MAX, SYSEX_TEXT, SYSTEM_CONSTS, toRaw, typeOf, unalias, visibleInputs,
  type Arg, type Cell, type Env, type GNode, type Learn, type Rate, type Spec,
} from "./nodespec";
import { cmpSeq, empty, Heap, LinkMap, LinkSet, minBy, sameLink, sortBy, sorted, sortedJson, uidCalc, type Link, type Uid } from "./py";

export type { Link, Uid } from "./py";

/** Een graph als gewone gegevens (Graph.toDict): voor opslaan, kopieren en vergelijken. */
export interface NodeDict {
  uid: Uid; type: string; args: Arg[]; pos: number[]; val?: number | null; w?: number | null; h?: number | null; flip?: boolean; label?: string; panel?: number[]; learn?: Learn | null; cells?: Cell[];
  params?: Record<string, Arg>; synced?: string; rate?: string; sub?: GraphDict | null;
}
export interface GraphDict {
  version: number; nodes: NodeDict[]; links: number[][]; outlets: number[][]; fixed_delays: number[][]; block_delays?: number[][];
  board?: string;                                      // het id van het bord (board.ts); alleen bij de hele patch, net als de instellingen hieronder
  update_hz?: number; samplerate?: number; blocksize?: number; usb_in?: number; usb_out?: number;
}

const isStr = (a: unknown): a is string => typeof a === "string";
const isRate = (r: unknown): r is Rate => r === "block" || r === "sample";
const txt = (e: unknown): string => (e as Error).message;

// ---- macro's ------------------------------------------------------------------------------------------------------------------------
/** De nodes waar een lookup-, bank- of midi.sysexout-box uit bestaat, als module. De waarden van lookup zijn dan al uitgerekend. */
export function macroSub(n: { type: number; args: Arg[] }, fid: Uid = 0): Graph {
  const spec = typeOf(n), g = new Graph(), num = (a: Arg) => (typeof a === "number" ? a : 0);
  const write = (name: string, at: number, src: () => Uid) => {          // een write op een vaste plek
    const w = g.addNode("write", [name]);
    g.connect(g.addNode("const", [at]), w, 0);
    g.connect(src(), w, 1);
  };
  if (spec === LOOKUP_NODE) {
    const vals = n.args.filter((a) => !isStr(a)).map(num), name = `lookup.${fid}`;
    if (!vals.length) vals.push(0);
    const inl = g.addNode("inlet", [0]), o0 = g.addNode("outlet", [0]), o1 = g.addNode("outlet", [1]);
    g.connect(g.addNode("buffer", [name, vals.length]), o1, 0);
    vals.forEach((v, k) => write(name, k, () => g.addNode("const", [v])));
    const r = g.addNode("read", [name]);
    g.connect(inl, r, 0);
    g.connect(r, o0, 0);
  } else if (spec === SYSEX_TEXT) {                    // eigen buffer van 2n: het bericht, en de kopie die de MCU bijhoudt
    const name = `sysex.${fid}`;
    let items: (number | null)[] = n.args.flatMap((a) => (isStr(a) ? [...a].map((c) => c.codePointAt(0)!) : [a === null ? null : num(a)])).slice(0, SYSEX_MAX);
    if (!items.length) items = [null];
    g.addNode("buffer", [name, 2 * items.length]);
    const so = g.addNode("midi.sysexoutbuf", [name, "change"]);
    g.connect(g.addNode("const", [1]), so, 0);
    let k = 0;
    items.forEach((v, p) => write(name, p, () => (v === null ? g.addNode("inlet", [k++]) : g.addNode("const", [v]))));
  } else {                                             // bank naam n: ingang k schrijft op plek k
    const name = firstStr(n) ?? "", size = bankSize(n), o = g.addNode("outlet", [0]);
    g.connect(g.addNode("buffer", [name, size]), o, 0);
    for (let k = 0; k < size; k++) {
      const inl = g.addNode("inlet", [k]);
      write(name, k, () => inl);
    }
  }
  return g;
}

// ---- volgorde -------------------------------------------------------------------------------------------------------------------------
export interface Analysis {
  order: Uid[];                                        // boxen in uitvoervolgorde (z-nodes laatst)
  broken: LinkSet;                                     // draden die automatisch een sample vertraging kregen
}

/** De sterk samenhangende stukken van een graph (Tarjan, zonder recursie). */
export function tarjan(nodes: Iterable<Uid>, edges: Iterable<readonly [Uid, Uid, ...unknown[]]>): Uid[][] {
  const succ = new Map<Uid, Uid[]>();
  for (const u of nodes) succ.set(u, []);
  for (const [s, d] of edges) succ.get(s)!.push(d);
  const index = new Map<Uid, number>(), low = new Map<Uid, number>(), on = new Set<Uid>(), stack: Uid[] = [], out: Uid[][] = [];
  const todo: { v: Uid; i: number }[] = [];
  const enter = (v: Uid) => { low.set(v, index.size); index.set(v, index.size); stack.push(v); on.add(v); todo.push({ v, i: 0 }); };
  const lower = (v: Uid, k: number) => { if (k < low.get(v)!) low.set(v, k); };
  for (const root of sorted(succ.keys())) {
    if (index.has(root)) continue;
    enter(root);
    while (todo.length) {
      const top = todo[todo.length - 1], w = succ.get(top.v)![top.i++];
      if (w !== undefined) {
        if (!index.has(w)) enter(w);
        else if (on.has(w)) lower(top.v, index.get(w)!);
        continue;
      }
      todo.pop();
      const v = top.v;
      if (todo.length) lower(todo[todo.length - 1].v, low.get(v)!);
      if (low.get(v) !== index.get(v)) continue;
      const comp = stack.splice(stack.lastIndexOf(v)).reverse();
      for (const x of comp) on.delete(x);
      out.push(comp);
    }
  }
  return out;
}

/** Hun berichten moeten in de volgorde van de samples blijven. */
export const MIDI_OUTS = new Set(["midi.ccout", "midi.nrpnout", "midi.noteout", "midi.sysexoutbuf"]);
export type Edge = readonly [Uid, Uid];
const edgeKey = (a: Uid, b: Uid) => `${a},${b}`;
/** Draden zonder dubbele. */
export class EdgeSet {
  private m = new Map<string, Edge>();
  add(a: Uid, b: Uid) { this.m.set(edgeKey(a, b), [a, b]); }
  has(a: Uid, b: Uid) { return this.m.has(edgeKey(a, b)); }
  [Symbol.iterator]() { return this.m.values(); }
}

/** Volgorde van `units` waarin elke draad klopt: steeds de kleinste pos die kan, maar liefst een met dezelfde if als de vorige, zodat een if
 *  zo min mogelijk stukken heeft. null bij een lus. */
export function groupOrder(units: Uid[], edges: Iterable<Edge>, pos: (u: Uid) => number, cond: (u: Uid) => Uid | null): Uid[] | null {
  const indeg = new Map(units.map((u) => [u, 0])), succ = new Map<Uid, Uid[]>(units.map((u) => [u, []])), out: Uid[] = [];
  for (const [a, b] of edges) {
    succ.get(a)!.push(b);
    indeg.set(b, indeg.get(b)! + 1);
  }
  const ready = new Set(units.filter((u) => !indeg.get(u)));
  for (let cur: Uid | null = null; ready.size;) {
    const u: Uid = minBy(ready, (x) => [cond(x) !== cur, pos(x), x]);
    ready.delete(u);
    cur = cond(u);
    out.push(u);
    for (const d of succ.get(u)!) {
      indeg.set(d, indeg.get(d)! - 1);
      if (!indeg.get(d)) ready.add(d);
    }
  }
  return out.length === units.length ? out : null;
}

/** Een stuk van het sampledeel: een blok (een box rekent een heel stuk achter elkaar) of een eiland (per sample). */
export type Segment = [island: boolean, units: Uid[]];

/** Verdeelt het sampledeel in blokken en eilanden. sample: boxen in de volgorde van de analyse; edges: alle draden ertussen; together:
 *  groepen die samen per sample moeten; pos: plaats in de analyse; zset: de z-boxen; cond: box -> poort van zijn if.
 *  Een lus wordt een eiland; groepen die elkaar via een pad buiten de groep raken worden samengevoegd, want een eiland moet in een keer
 *  kunnen draaien. */
export function planBlocks(sample: Uid[], edges: EdgeSet, together: Uid[][], pos: Map<Uid, number>, zset: Set<Uid>, cond: Map<Uid, Uid | null> | null): Segment[] {
  const parent = new Map<Uid, Uid>(sample.map((u) => [u, u])), at = (u: Uid) => pos.get(u)!;
  const find = (u: Uid): Uid => {
    for (let p; (p = parent.get(u)!) !== u; u = p) parent.set(u, parent.get(p)!);
    return u;
  };
  const union = (a: Uid, b: Uid) => {
    const ra = find(a), rb = find(b);
    if (ra !== rb) at(ra) <= at(rb) ? parent.set(rb, ra) : parent.set(ra, rb);
  };
  const marked = new Set<Uid>();
  const group = (us: Uid[]) => { for (const u of us) { marked.add(u); union(us[0], u); } };
  for (const comp of tarjan(sample, edges)) if (comp.length > 1 || edges.has(comp[0], comp[0])) group(comp);
  for (const grp of together) group(grp.filter((u) => parent.has(u)));
  const zedges = [...edges].filter(([a, b]) => zset.has(a) && a !== b);
  let cedges: EdgeSet;
  for (;;) {
    cedges = new EdgeSet();
    for (const [a, b] of edges) if (find(a) !== find(b)) cedges.add(find(a), find(b));
    const units = new Set(sample.map(find));
    let merged = false;
    // een z in een eiland die door een ander eiland gelezen wordt: samen. Het andere eiland zou zijn cel met tmp.get overschrijven.
    for (const [a, b] of zedges) {
      if (marked.has(a) && marked.has(b) && find(a) !== find(b)) {
        union(a, b);
        merged = true;
      }
    }
    if (merged) continue;
    for (const comp of tarjan(units, cedges)) {
      if (comp.length < 2) continue;
      const inside = new Set(comp);
      for (const u of sample.filter((x) => inside.has(find(x)))) marked.add(u);
      for (const x of comp) union(comp[0], x);
      merged = true;
    }
    if (!merged) break;
  }
  const members = new Map<Uid, Uid[]>(), island = new Set([...marked].map(find));
  for (const u of sortBy(sample, at)) push(members, find(u), u);
  const first = (r: Uid) => at(members.get(r)![0]);
  const same = new Map([...members].map(([r, us]) => {
    const c = cond?.get(us[0]) ?? null;
    return [r, us.every((u) => (cond?.get(u) ?? null) === c) ? c : null];
  }));
  const order = cond ? groupOrder([...members.keys()], cedges, first, (r) => same.get(r)!) : kahn([...members.keys()], cedges, first);
  return order!.map((r) => [island.has(r), members.get(r)!]);
}

/** De inhoud van een nieuwe box met een subgraph: leeg, en bij een if de ingang voor de voorwaarde. */
export function newSub(spec: Spec): Graph {
  const g = new Graph();
  if (spec.kind === "if") g.addNode("inlet", ["on", 0], [20, 10]);
  return g;
}

// ---- de graph --------------------------------------------------------------------------------------------------------------------------
export class Graph {
  nodes = new Map<Uid, GNode>();
  links: Link[] = [];                                  // in volgorde van aanmaken
  fixedDelays = new LinkSet();                         // draden die vast een sample vertraging hebben (bij het laden uit de MCU)
  blockDelays = new LinkSet();                         // draden met een blokvertraging: de lezer krijgt de bron van een blok eerder
  outlets = new LinkMap<number>();                     // uitgangsnummer van de bron, alleen als dat niet 0 is
  nextUid = 1;
  hasIf = false;                                       // er staan if-boxen op de MCU die adopt niet terug kan halen

  node(u: Uid): GNode {
    const n = this.nodes.get(u);
    if (!n) throw new Error(`box ${u} does not exist`);
    return n;
  }
  spec(u: Uid): Spec { return typeOf(this.node(u)); }

  addNode(name: string, args: Arg[] = [], pos: [number, number] = [0, 0], uid: number = this.nextUid): number {
    const spec = LOOKUP.get(name.toLowerCase());
    if (!spec) throw new GraphError(`unknown node '${name}'`);
    this.nextUid = Math.max(this.nextUid, uid + 1);
    const n: GNode = { type: spec.id, args: [...args], pos };
    if (hasSub(spec)) n.sub = newSub(spec);
    this.nodes.set(uid, n);
    return uid;
  }

  /** Alleen de draden houden die aan `ok` voldoen. */
  private keepLinks(ok: (l: Link) => boolean) {
    const only = (s: LinkSet) => new LinkSet([...s].filter(ok));
    this.links = this.links.filter(ok);
    this.fixedDelays = only(this.fixedDelays);
    this.blockDelays = only(this.blockDelays);
    this.syncOutlets();
  }
  private syncOutlets() {
    if (!this.outlets.size) return;
    const keep = new LinkSet(this.links);
    this.outlets = new LinkMap([...this.outlets].filter(([l]) => keep.has(l)));
  }

  removeNode(uid: Uid) {
    this.nodes.delete(uid);
    this.keepLinks((l) => l[0] !== uid && l[1] !== uid);
  }

  outletOf(l: Link): number { return this.outlets.get(l) ?? 0; }

  connect(src: Uid, dst: Uid, slot: number, outlet = 0) {
    const s = this.nodes.get(src), d = this.nodes.get(dst);
    if (!s || !d) throw new GraphError("unknown node");
    if (typeOf(s).kind === "comment") throw new GraphError("a comment has no output", src);
    if (slot >= nInputsOf(d, typeOf(d))) throw new GraphError("this node does not have that input", dst);
    if (outlet >= Math.max(1, nOutletsOf(s, typeOf(s)))) throw new GraphError("this node does not have that output", src);
    if (this.links.some((l) => l[1] === dst && l[2] === slot)) this.keepLinks((l) => l[1] !== dst || l[2] !== slot);   // een draad per ingang
    this.links.push([src, dst, slot]);
    clearArg(d, slot);                                 // een ingang met een draad heeft geen getal in de box
    if (outlet) this.outlets.set([src, dst, slot], outlet);
  }

  disconnect(src: Uid, dst: Uid, slot: number) {
    const x: Link = [src, dst, slot];
    this.keepLinks((l) => !sameLink(l, x));
  }

  /** Draden naar in- of uitgangen die (na een andere argumentenlijst) niet meer bestaan vervallen. Geeft of er iets veranderde. */
  pruneLinks(): boolean {
    const before = this.links.length;
    this.keepLinks((l) => {
      const s = this.node(l[0]), d = this.node(l[1]);
      return visibleInputs(d, typeOf(d)).includes(l[2]) && this.outletOf(l) < nOutletsOf(s, typeOf(s));
    });
    return this.links.length !== before;
  }

  /** Waarom deze draad geen blokvertraging kan krijgen ("" = kan wel). */
  blockDelayOk(l: Link): string {
    const bad = [l[0], l[1]].some((u) => {
      const sp = this.spec(u);
      return ["sub", "port", "virtual", "expr", "if"].includes(sp.kind) || mcRole(sp) === "chan" || nOuts(sp) > 1;
    });
    return bad ? "block delay only works on a wire between two ordinary boxes (no module, expression box, bus or box with more outputs)" : "";
  }

  /** Blokvertraging op een draad aan/uit. Geeft een melding. */
  toggleBlockDelay(l: Link): string {
    if (!this.links.some((x) => sameLink(x, l))) return "";
    if (this.blockDelays.delete(l)) return "block delay off";
    const why = this.blockDelayOk(l);
    if (why) return why;
    this.blockDelays.add(l);
    this.fixedDelays.delete(l);
    return "block delay on: the wire delivers the source of one block earlier (a loop through it runs per block)";
  }

  // ---- analyse -----------------------------------------------------------------------------------------------------------------------
  /** Uitvoervolgorde en feedback. Een draad uit een z leest de vorige sample. Een lus tussen gewone nodes wordt doorbroken op zijn laatst
   *  gemaakte draad (die leest dan ook de vorige sample). */
  analyze(): Analysis {
    const kinds = new Map([...this.nodes].map(([u, n]) => [u, typeOf(n).kind]));
    const ops = [...this.nodes.keys()].filter((u) => kinds.get(u) === "op" || kinds.get(u) === "mc");
    const zs = [...this.nodes.keys()].filter((u) => kinds.get(u) === "delay"), opset = new Set(ops), zset = new Set(zs);
    const wires = this.links.filter((l) => opset.has(l[0]) && opset.has(l[1]) && !this.blockDelays.has(l));
    const off = new LinkSet(wires.filter((l) => this.fixedDelays.has(l) && !delayLate(this, l)));   // telt niet voor de volgorde
    const fixed = new LinkSet(off);
    for (;;) {
      const active = wires.filter((l) => !off.has(l)), self = new Set(active.filter((l) => l[0] === l[1]).map((l) => l[0]));
      const bad = tarjan(ops, active).filter((c) => c.length > 1 || self.has(c[0])).map((c) => new Set(c));
      if (!bad.length) break;
      for (const comp of bad) {
        const cand = active.filter((l) => comp.has(l[0]) && comp.has(l[1])), late = cand.filter((l) => delayLate(this, l));
        const pick = late.length ? late : cand;        // een delay in de lus breekt hem zelf (geen extra sample)
        off.add(pick[pick.length - 1]);
      }
    }
    const active = wires.filter((l) => !off.has(l));
    // Een vaste vertraging blijft vertraagd, ook als hij geen lus breekt: de lezer moet dan voor de bron komen. Lukt dat niet, dan alleen
    // de gewone volgorde. midi.sysexoutbuf leest zijn buffer zonder draad van de writes: die moeten eerst.
    const rev = wires.filter((l) => fixed.has(l) && l[0] !== l[1]).map((l): Link => [l[1], l[0], l[2]]);
    const name = (u: Uid) => this.spec(u).name, buf = (u: Uid) => firstStr(this.node(u));
    const writes = ops.filter((u) => name(u) === "write");
    const after = ops.filter((u) => name(u) === "midi.sysexoutbuf").flatMap((u) => writes.filter((w) => buf(w) === buf(u)).map((w): Link => [w, u, -1]));
    const order = kahn(ops, [...active, ...rev, ...after]) ?? kahn(ops, [...active, ...rev]) ?? kahn(ops, active);
    if (!order) throw new GraphError("loop in the graph");
    // een draad leest de vorige sample precies als zijn bron later in de volgorde staat dan de lezer (of dezelfde node is)
    const pos = new Map(order.map((u, k) => [u, k]));
    const broken = new LinkSet(wires.filter((l) => pos.get(l[0])! >= pos.get(l[1])! && !delayLate(this, l)));
    // een z die uit een andere z leest moet eerst, anders ziet hij al de nieuwe waarde
    const zorder = kahn(zs, this.links.filter((l) => zset.has(l[0]) && zset.has(l[1])).map((l): Link => [l[1], l[0], l[2]]));
    if (!zorder) throw new GraphError("a loop of only z nodes is not possible; put another node in between", sorted(zs)[0]);
    return { order: [...order, ...zorder], broken };
  }

  /** (ingangswaarden per slot, imm of null) voor ongekoppelde ingangen; controleert aantal en bereik. */
  resolveArgs(uid: Uid): [number[], number | null] {
    const n = this.node(uid), spec = typeOf(n), raws = spec.inputs.map((i) => toRaw(i.default));
    const check = (err: string | null) => { if (err) throw new GraphError(err, uid); };
    if (mcRole(spec)) return check(mcArgsError(spec, n.args)), [raws, null];
    if (spec.kind === "macro") return check(macroError(spec, n.args)), [raws, null];
    if (n.args.length > maxArgs(spec)) check(`'${spec.name}' takes only ${maxArgs(spec)} argument(s)`);
    const [strs, args] = splitArgs(n.args);
    if (spec.strs.length) check(strsError(spec, strs));
    let k = 0;
    for (const i of argSlots(spec)) {
      if (k < args.length && args[k] !== null) raws[i] = toRaw(args[k]!);
      k++;
    }
    let imm: number | null = null;
    if (spec.imm) {
      const v = k < args.length ? args[k] : spec.imm.default, lim = IO[spec.imm.io];
      if (v === null || v !== Math.trunc(v) || v < 0 || v >= lim) check(`${spec.name} ${spec.imm.name}: choose 0..${lim - 1}`);
      imm = v;
      k++;
    }
    check(countError(spec, args));
    if (spec.grid && spec.nums.length > 2) raws.splice(GRID_IN, raws.length, ...gridLimits(n, spec).map(toRaw));   // min en max
    if (spec.name === "buffer") {
      const v = k < args.length ? args[k] : spec.nums[0].default;
      if (v === null || v !== Math.trunc(v) || v < 1 || v > BUF_MAX) check(`buffer: size 1 to ${BUF_MAX}`);
    }
    return [raws, imm];
  }

  // ---- opslaan / laden ------------------------------------------------------------------------------------------------------------------
  toDict(): GraphDict {
    const nums = (ls: Iterable<Link>) => [...ls].sort(cmpSeq).map((l) => l.map(Number));
    const nodes = sortBy(this.nodes, ([u]) => u).map(([uid, n]) => {
      const spec = typeOf(n), d: NodeDict = { uid, type: spec.name, args: [...n.args], pos: [...must2(n.pos)] }, val = keptVal(n, spec), cells = cellsDict(n);
      if (val !== null) d.val = val;
      if ((n.w ?? null) !== null) d.w = n.w;
      if ((n.h ?? null) !== null) d.h = n.h;
      if (n.flip) d.flip = true;                       // ingangen links, uitgangen rechts
      if (n.label) d.label = n.label;
      if (n.panel) d.panel = [...n.panel];             // plek in de box van de module eromheen
      if (!empty(n.learn)) d.learn = { ...n.learn! };
      if (cells.some((c) => !empty(c))) d.cells = cells;
      if (!empty(n.params)) d.params = { ...n.params };
      if (n.synced) d.synced = n.synced;               // versie die hij met zijn bestand deelt
      if (isRate(n.rate)) d.rate = n.rate;
      if (n.sub) d.sub = n.sub.toDict();
      return d;
    });
    const out: GraphDict = { version: 2, nodes, links: this.links.map((l) => l.map(Number)),
      outlets: [...this.outlets].map(([l, o]) => [...l.map(Number), o]).sort(cmpSeq), fixed_delays: nums(this.fixedDelays) };
    if (this.blockDelays.size) out.block_delays = nums(this.blockDelays);
    return out;
  }

  static fromDict(data: GraphDict): Graph {
    const g = new Graph();
    for (const d of data.nodes) {
      const n = g.node(g.addNode(d.type, d.args, [d.pos?.[0] ?? 0, d.pos?.[1] ?? 0], Number(d.uid)));
      if ((d.val ?? null) !== null) n.val = Number(d.val);
      if ((d.w ?? null) !== null) n.w = Number(d.w);
      if ((d.h ?? null) !== null) n.h = Number(d.h);
      if (d.flip) n.flip = true;
      if (d.label) n.label = d.label;
      if (d.panel) n.panel = [d.panel[0], d.panel[1]];
      if (d.learn) n.learn = { ...d.learn };
      if (d.cells && typeOf(n).grid) {
        n.cells = d.cells.map((c) => ({ ...((c.val ?? null) !== null ? { val: Number(c.val) } : {}), ...(c.learn ? { learn: { ...c.learn } } : {}) }));
      }
      if (!empty(d.params)) n.params = { ...d.params };
      if (d.synced) n.synced = d.synced;
      if (isRate(d.rate)) n.rate = d.rate;
      if (d.sub) n.sub = Graph.fromDict(d.sub);
    }
    const link = (l: number[]): Link => [l[0], l[1], l[2]], outs = new LinkMap(data.outlets.map((o) => [link(o), o[3]] as const));
    for (const l of data.links) g.connect(l[0], l[1], l[2], outs.get(link(l)) ?? 0);
    const have = new LinkSet(g.links), known = (ls?: number[][]) => new LinkSet((ls ?? []).map(link).filter((l) => have.has(l)));
    g.fixedDelays = known(data.fixed_delays);
    g.blockDelays = known(data.block_delays);
    dropWiredArgs(g);
    numberPorts(g, false);
    return g;
  }
}

function must2(p: [number, number] | null): [number, number] {
  if (!p) throw new Error("a box without a position");
  return p;
}

/** Een volgorde waarin elke draad klopt, kleinste sleutel eerst (standaard het nummer); null bij een lus. */
function kahn(nodes: Uid[], edges: Iterable<readonly [Uid, Uid, ...unknown[]]>, key: (u: Uid) => Uid = (u) => u): Uid[] | null {
  const indeg = new Map(nodes.map((u) => [u, 0])), out = new Map<Uid, Uid[]>(nodes.map((u) => [u, []])), heap = new Heap<Uid>(), order: Uid[] = [];
  for (const [s, d] of edges) {
    indeg.set(d, indeg.get(d)! + 1);
    out.get(s)!.push(d);
  }
  for (const [u, k] of indeg) if (!k) heap.push(key(u), u);
  while (heap.size) {
    const u = heap.pop();
    order.push(u);
    for (const d of out.get(u)!) {
      indeg.set(d, indeg.get(d)! - 1);
      if (!indeg.get(d)) heap.push(key(d), d);
    }
  }
  return order.length === nodes.length ? order : null;
}

// ---- openklappen ---------------------------------------------------------------------------------------------------------------------------
export const FLAT_BASE = 100000;
/** Nummer van cel k van matrix f in de platte graph (voor MIDI-learn en terugmelden). */
export const cellFid = (f: Uid, k: number): Uid => uidCalc(f, 1, FLAT_BASE, k + 1);
/** Nummer van de meter aan een trigger met een draad op zijn ingang: die houdt een puls lang genoeg vast om de knop te laten oplichten. */
export const lampFid = (f: Uid): Uid => uidCalc(f, 1, FLAT_BASE, 1);
export const hasLamp = (g: Graph, u: Uid): boolean => g.spec(u).widget === "trigger" && g.links.some((l) => l[1] === u);

/** Een (sub)graph met de draad die erin zit. */
export type Part = [Graph, Link];
export type Prov = LinkMap<Part[]>;

let ctxCount = 0;
/** Een plek waar een graph opengeklapt wordt: een module-box, of een kopie van een loop. */
class Ctx {
  readonly id = ctxCount++;
  readonly children = new Map<Uid, Ctx | Ctx[]>();     // (een lijst: de kopieen van een loop)
  readonly cond: Uid | null;                           // de poort van de if eromheen
  readonly k: number;
  constructor(readonly g: Graph, readonly base: Uid | null, readonly parent: Ctx | null, readonly puid: Uid | null, readonly top: Uid | null, public env: Env,
    readonly copies: Ctx[] | null = null, readonly rate: Rate | null = null, cond: Uid | null = null) {
    this.cond = cond ?? parent?.cond ?? null;
    this.k = copies?.length ?? 0;
  }
  fid(u: Uid): Uid { return this.base === null ? u : uidCalc(this.base, 1, FLAT_BASE, u); }
}

type Source = { u: Uid; out: number; path: [Ctx, Link][] };

/** Klapt modules open tot een gewone graph. Een box in een module krijgt het nummer (nummer van de module-box + 1) * 100000 + eigen
 *  nummer. Geeft (platte graph, box in een module -> de module-box op het hoogste niveau). prov: platte draad -> de draden in de
 *  (sub)graphs waar hij uit bestaat. Een if-box wordt een poort (gate) met het nummer van de box; elke box erin krijgt cond: die poort. */
export function flatten(root: Graph, prov: Prov | null = null): [Graph, Map<Uid, Uid>] {
  const plain = ![...root.nodes].some(([u, n]) => ["sub", "comment", "loop", "expr", "param", "macro", "if", "alias"].includes(typeOf(n).kind) || n.args.some(isExpr)
    || isLevel(root, u) || hasLamp(root, u));
  if (plain) {
    if (prov) for (const l of root.links) prov.set(l, [[root, l]]);
    return [root, new Map()];
  }
  const flat = new Graph(), owner = new Map<Uid, Uid>(), lamps = new Map<Uid, Uid>();
  const CONST = named("const").id, NUM = named("num").id, AND = named("&&").id, METER = named("meter").id;
  const nm = (n: GNode) => firstStr(n) ?? "None";

  /** De parameterboxen in deze graph erbij in de env (ze mogen elkaar gebruiken, in elke volgorde). */
  const params = (ctx: Ctx) => {
    const todo = new Map<string, Uid>(), env: Env = new Map(ctx.env);
    for (const [u, n] of ctx.g.nodes) {
      if (typeOf(n).kind !== "param") continue;
      if (todo.has(nm(n))) throw new GraphError(`two parameters are called '${nm(n)}'`, ctx.fid(u));
      todo.set(nm(n), u);
    }
    while (todo.size) {
      const done = new Map<string, number>();
      for (const [name, u] of todo) {
        const n = ctx.g.node(u);
        try { done.set(name, n.args.length > 1 ? numArg(n.args[1], env) : 0); } catch (e) { if (!(e instanceof GraphError)) throw e; }
      }
      if (!done.size) {                                // niets meer uit te rekenen: de eerste melding
        const [name, u] = [...todo][0], other = new Map(env);
        for (const k of todo.keys()) if (k !== name) other.set(k, 0);
        let msg = `parameter '${name}' uses itself (through other parameters)`;
        try { argValue(ctx.g.node(u).args[1], other); } catch (e) { msg = `parameter '${name}': ${txt(e)}`; }
        throw new GraphError(msg, ctx.fid(u));
      }
      for (const [k, v] of done) { env.set(k, v); todo.delete(k); }
    }
    ctx.env = env;
  };

  const build = (ctx: Ctx) => {
    params(ctx);
    for (const [u, n] of ctx.g.nodes) {
      const spec = typeOf(n), kind = spec.kind, top = ctx.top ?? u, f = ctx.fid(u), rate = n.rate ?? ctx.rate;
      const put = (id: Uid, node: GNode) => { flat.nodes.set(id, node); if (ctx.top !== null) owner.set(id, ctx.top); };
      if (kind === "if" && !portsOf(n.sub!, "inlet").length) throw new GraphError("if: [in 0] is missing; that is the condition", f);
      if (hasSub(spec)) {
        const bad = portProblem(n.sub!);
        if (bad) throw new GraphError(`${kind === "sub" ? nm(n) : kind}: ${bad}`, f);
      }
      if (kind === "if") {                             // de poort: && van de voorwaarde (ingang 0) en de poort eromheen
        put(f, { type: AND, args: ctx.cond === null ? [1] : [], pos: n.pos, gate: true });
        if (ctx.cond !== null) flat.links.push([ctx.cond, f, 1]);
      }
      if (kind === "sub" || kind === "expr" || kind === "if") {
        const env: Env = new Map(ctx.env);
        for (const [k, v] of Object.entries(n.params ?? {})) {   // [echo time_ms=6]: geldt binnen deze module
          try { env.set(k, numArg(v, ctx.env)); } catch (e) {
            if (e instanceof GraphError) throw new GraphError(`${nm(n)}: ${k}: ${e.message}`, f);
            throw e;
          }
        }
        const child = new Ctx(n.sub!, f, ctx, u, top, env, null, rate, kind === "if" ? f : null);
        ctx.children.set(u, child);
        try { build(child); } catch (e) {              // een ontbrekende waarde: zeg in welke module
          if (e instanceof GraphError && kind === "sub" && e.message.includes("no value") && !e.message.startsWith(`${nm(n)}:`))
            throw new GraphError(`${nm(n)}: ${e.message}`, e.uid ?? f);
          throw e;
        }
      } else if (kind === "loop") {                    // uitrollen: een kopie per waarde van de loopvariabele
        const name = firstStr(n);
        let lo: number, hi: number;
        try { [lo, hi] = [Math.trunc(numArg(n.args[1], ctx.env)), Math.trunc(numArg(n.args[2], ctx.env))]; } catch (e) {
          if (e instanceof GraphError) throw new GraphError(`loop: ${e.message}`, f);
          if (e instanceof RangeError) throw new GraphError("loop: use for name from to", f);
          throw e;
        }
        if (!name) throw new GraphError("loop: give the name of the loop variable (for i 0 8)", f);
        if (hi - lo > MAX_LOOP) throw new GraphError(`loop: at most ${MAX_LOOP} times`, f);
        const copies: Ctx[] = [];
        for (let k = lo; k < hi; k++) {
          const c = new Ctx(n.sub!, uidCalc(f, 0, LOOP_MUL, k - lo), ctx, u, top, new Map(ctx.env).set(name, k), copies, rate);
          copies.push(c);
          build(c);
        }
        ctx.children.set(u, copies);
      } else if (kind === "macro") {                   // klapt open tot buffer, write, read en constanten
        let args: Arg[];
        try { args = n.args.map((a) => argValue(a, ctx.env)); } catch (e) {
          if (e instanceof GraphError) throw new GraphError(`${spec.name}: ${e.message}`, f);
          throw e;
        }
        const err = macroError(spec, args);
        if (err) throw new GraphError(err, f);
        const child = new Ctx(macroSub({ type: n.type, args }, f), f, ctx, u, top, ctx.env, null, rate);
        ctx.children.set(u, child);
        build(child);
      } else if (kind === "param") {                   // een constante met zijn waarde (met een draad)
        if (ctx.g.links.some((l) => l[0] === u)) put(f, { type: CONST, args: [ctx.env.get(nm(n))!], pos: n.pos });
      } else if (kind !== "port" && kind !== "comment") {
        if (spec.grid) gridCells(n);                   // (de kopie deelt de cellen van de box zelf)
        const c: GNode = { ...n, args: [...n.args] };
        if (ctx.cond !== null) c.cond = ctx.cond;
        if (ctx.rate && !n.rate) c.rate = ctx.rate;
        put(f, c);
        try { c.args = n.args.map((a) => argValue(a, ctx.env)); } catch (e) {
          if (e instanceof GraphError) throw new GraphError(e.message, f);
          throw e;
        }
        if (kind === "alias") Object.assign(c, unalias(c));
        if (hasLamp(ctx.g, u)) lamps.set(lampFid(f), f);
        if (isLevel(ctx.g, u)) {                       // een slider of num met een draad toont het signaal; de stand telt dan niet
          Object.assign(c, { type: NUM, args: [], follow: true });
          delete c.val;
          delete c.learn;
        }
      }
    }
  };

  const into = (g: Graph, u: Uid, slot: number) => g.links.find((l) => l[1] === u && l[2] === slot);
  /** Een inlet van een loop met een outlet met dezelfde naam: de waarde komt uit de vorige kopie. */
  const carried = (g: Graph, u: Uid): Uid | undefined => { const p = portName(g, u); return p ? portsOf(g, "outlet").find((o) => portName(g, o) === p) : undefined; };

  /** De echte box (en uitgang) die uiteindelijk de waarde levert, en de draden waar dat langs ging. */
  const resolve = (ctx: Ctx, u: Uid, out: number, seen: Set<string>): Source | null => {
    const n = ctx.g.node(u), sp = typeOf(n);
    if (!["sub", "port", "loop", "expr", "macro", "if"].includes(sp.kind)) return { u: ctx.fid(u), out, path: [] };
    const key = `${ctx.id},${u},${out}`;
    if (seen.has(key)) return null;
    seen.add(key);
    if (sp.name === "inlet") {
      const o = ctx.copies && ctx.k > 0 ? carried(ctx.g, u) : undefined;
      if (o !== undefined) { const prev = ctx.copies![ctx.k - 1]; return follow(prev, into(prev.g, o, 0), seen); }
      return ctx.parent ? follow(ctx.parent, into(ctx.parent.g, ctx.puid!, portsOf(ctx.g, "inlet").indexOf(u)), seen) : null;
    }
    if (sp.kind === "port") return null;
    if (sp.kind !== "loop") {
      const child = ctx.children.get(u) as Ctx, o = portsOf(child.g, "outlet")[out];
      return o === undefined ? null : follow(child, into(child.g, o, 0), seen);
    }
    const body = n.sub!, copies = ctx.children.get(u) as Ctx[], o = portsOf(body, "outlet")[out];
    if (o === undefined) return null;
    if (copies.length) { const last = copies[copies.length - 1]; return follow(last, into(last.g, o, 0), seen); }
    const p = portName(body, o), k = p ? portsOf(body, "inlet").findIndex((i) => portName(body, i) === p) : -1;
    return k < 0 ? null : follow(ctx, into(ctx.g, u, k), seen);     // 0 keer: een doorgegeven waarde komt er ongewijzigd uit
  };
  const follow = (ctx: Ctx, l: Link | undefined, seen: Set<string>): Source | null => {
    const r = l ? resolve(ctx, l[0], ctx.g.outletOf(l), seen) : null;
    r?.path.push([ctx, l!]);
    return r;
  };

  const wire = (ctx: Ctx) => {
    for (const link of ctx.g.links) {
      const [s, d, slot] = link, kind = ctx.g.spec(d).kind;
      if (["sub", "port", "loop", "expr", "macro"].includes(kind) || (kind === "if" && slot !== 0)) continue;   // (ingang 0 van een if gaat ook naar zijn poort)
      const src = follow(ctx, link, new Set());
      if (!src) continue;
      const fl: Link = [src.u, ctx.fid(d), slot];
      flat.links.push(fl);
      if (src.out) flat.outlets.set(fl, src.out);
      if (src.path.some(([c, l]) => c.g.fixedDelays.has(l))) flat.fixedDelays.add(fl);
      if (ctx.g.blockDelays.has(link) && src.u === ctx.fid(s)) flat.blockDelays.add(fl);
      prov?.set(fl, src.path.map(([c, l]) => [c.g, l]));
    }
    for (const child of ctx.children.values()) (Array.isArray(child) ? child : [child]).forEach(wire);
  };

  const top = new Ctx(root, null, null, null, null, new Map(SYSTEM_CONSTS));
  build(top);
  wire(top);
  for (const [m, f] of lamps) {
    const t = flat.node(f), meter: GNode = { type: METER, args: [], pos: t.pos };
    if (t.cond !== undefined) meter.cond = t.cond;
    flat.nodes.set(m, meter);
    flat.links.push([f, m, 0]);
    owner.set(m, owner.get(f) ?? f);
  }
  return [flat, owner];
}

// ---- modules met dezelfde naam delen hun inhoud ----------------------------------------------------------------------------------------------
/** Per module-box eigen: stand en MIDI-learn van bedieningsboxen erin. */
export const INSTANCE_KEYS = ["val", "learn", "cells"] as const;
/** De naam van een module-box, of null. */
export const subName = firstStr;

/** Hernoemt een parameternaam overal waar hij in graph g gebruikt wordt, ook dieper. Waar de naam iets anders betekent stopt het. In modules
 *  met een naam uit `keep` moet de gedeelde inhoud blijven: daar krijgt de box `old=new`. Geeft het aantal gewijzigde plekken. */
export function renameName(g: Graph, old: string, now: string, keep: Set<string> = new Set()): number {
  const pat = new RegExp(`(?<![\\p{L}\\p{N}_.])${old.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\p{L}\\p{N}_(])`, "gu");
  let count = 0;
  const ex = (a: Arg): Arg => {
    if (!isExpr(a)) return a;
    const t = a.expr.replace(pat, now), hit = a.expr.search(pat) >= 0;
    if (hit) count++;
    return hit ? { expr: t } : a;
  };
  for (const n of g.nodes.values()) {
    const kind = typeOf(n).kind;
    if (kind === "param") n.args = [...n.args.slice(0, 1), ...n.args.slice(1).map(ex)];
    else if (kind === "expr" && isStr(n.args[0])) {
      const t = n.args[0].replace(pat, now);
      if (t !== n.args[0]) {
        count++;
        n.args = [t, ...n.args.slice(1)];
      }
    } else n.args = n.args.map(ex);
    if (n.params) n.params = Object.fromEntries(Object.entries(n.params).map(([k, v]) => [k, ex(v)]));
    const own = Object.hasOwn(n.params ?? {}, old);
    if (kind === "sub" && keep.has(subName(n) ?? "") && !own) {
      n.params = { ...n.params, [old]: { expr: now } };
      count++;
      continue;
    }
    if (!n.sub || own || (kind === "loop" && n.args[0] === old) || [...n.sub.nodes.values()].some((m) => typeOf(m).kind === "param" && m.args[0] === old)) continue;
    count += renameName(n.sub, old, now, keep);
  }
  return count;
}

/** Alle module-boxes, ook geneste, diepte eerst: [pad, graph waar hij in staat, node]. */
export function walkPatchers(g: Graph, path: Uid[] = []): [Uid[], Graph, GNode][] {
  return sorted(g.nodes.keys()).flatMap((u) => {
    const n = g.node(u), kind = typeOf(n).kind, p = [...path, u];
    if (kind === "sub") return [[p, g, n] as [Uid[], Graph, GNode], ...walkPatchers(n.sub!, p)];
    return kind === "loop" || kind === "if" ? walkPatchers(n.sub!, p) : [];      // deelt niets, maar modules erin wel
  });
}

/** pruneLinks() in de hele patch: haal je in een module een in- of uitgang weg, dan vervallen zijn draden buiten de box. */
export function pruneAll(g: Graph): boolean {
  const inner = [...g.nodes.values()].map((n) => (n.sub ? pruneAll(n.sub) : false));
  return g.pruneLinks() || inner.includes(true);
}

/** De inhoud van een module zonder wat per box eigen is: gelijk = dezelfde definitie. */
export function defKey(sub: Graph): string {
  const strip = (d: GraphDict): unknown => ({ ...d, nodes: d.nodes.map((n) => {
    const { val: _v, learn: _l, cells: _c, ...rest } = n;
    return rest.sub ? { ...rest, sub: strip(rest.sub) } : rest;
  }) });
  return sortedJson(strip(sub.toDict()));
}

/** Geeft module-box `node` de inhoud van `src`; standen en MIDI-learn van boxes die er al in zaten blijven. */
export function copyDef(src: Graph, node: GNode) {
  const now = Graph.fromDict(src.toDict());
  const keep = (old: Graph, g: Graph) => {
    for (const [u, m] of g.nodes) {
      const o = old.nodes.get(u), same = o && o.type === m.type ? o : null;
      for (const k of INSTANCE_KEYS) delete m[k];
      if (same) {
        if ((same.val ?? null) !== null) m.val = same.val;
        if (same.learn) m.learn = same.learn;
        if (same.cells) m.cells = renumberCells(same.cells, same, m).map((c) => ({ ...c }));
      }
      if (m.sub && (!same || same.sub)) keep(same?.sub ?? new Graph(), m.sub);
    }
  };
  keep(node.sub!, now);
  node.sub = now;
}

/** Houdt modules met dezelfde naam gelijk. edited: paden van modules waarin net iets veranderd is: hun inhoud gaat naar alle andere met
 *  die naam. renamed: paden van modules met een nieuwe naam: bestaat die al, dan nemen ze die inhoud over. Daarna krijgen modules met
 *  dezelfde naam maar een andere inhoud een eigen naam (naam_2). Geeft meldingen. */
export function shareModules(root: Graph, edited: Uid[][] = [], renamed: Uid[][] = []): string[] {
  const msgs: string[] = [];
  const at = (path: Uid[]) => path.slice(0, -1).reduce((g, u) => g.node(u).sub!, root).nodes.get(path[path.length - 1]);
  for (const path of edited) {
    const n = at(path), name = n && subName(n);
    if (!name) continue;
    for (const [p, , m] of walkPatchers(root)) {
      if (m === n || subName(m) !== name || !cmpSeq(p.slice(0, path.length), path)) continue;   // niet in zichzelf
      if (defKey(m.sub!) !== defKey(n.sub!)) copyDef(n.sub!, m);
    }
  }
  const fresh = renamed.map(at);
  for (const n of fresh) {
    const name = n ? subName(n) : null, src = n && walkPatchers(root).map((x) => x[2]).find((m) => m !== n && !fresh.includes(m) && subName(m) === name);
    if (!n || !src || defKey(src.sub!) === defKey(n.sub!)) continue;
    copyDef(src.sub!, n);
    msgs.push(`'${name ?? "None"}' already existed: this module now has that content (Ctrl+Z puts everything back)`);
  }
  const first = new Map<string, string>(), all = walkPatchers(root), used = new Set(all.map((x) => subName(x[2])));
  for (const [, , m] of all) {
    const name = subName(m);
    if (!name) continue;
    const key = defKey(m.sub!);
    if (!first.has(name)) first.set(name, key);
    else if (key !== first.get(name)) {
      let k = 2;
      while (used.has(`${name}_${k}`)) k++;
      const now = `${name}_${k}`;
      used.add(now);
      m.args = m.args.map((a) => (a === name ? now : a));
      first.set(now, defKey(m.sub!));
      msgs.push(`two modules were called '${name}' with different content: the second is now called '${now}'`);
    }
  }
  return msgs;
}
