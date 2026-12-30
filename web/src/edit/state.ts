/** De toestand van het canvas: de patch, wat er open en geselecteerd is, ongedaan maken, en waar alles zit. Zonder scherm,
 *  dus los te testen. change.ts bewerkt, mouse.ts is de muis. */
import {
  cmpSeq, Graph, gridCells, linkKey, LinkSet, LIM, pinChoices, pinNumber, placeOf, pruneAll, sameLink, shapeOf, shareModules, sorted, sortedJson, stateIndex, SYSTEM_CONSTS, LOOKUP, typeOf, valueAt, walkFids,
  type Arg, type Cell, type GNode, type Gpio, type GraphDict, type Link, type Uid,
} from "../core";
import { enter, limitsOf, makeBox, numField, opens, rootPlace, tagRect, valueOf, wraps, type Box, type Part, type Pin, type Place, type Rect, type Scene, type Wire } from "../view/layout";
import { along, bend } from "../view/paint";
import { CHAR_W, IO_W, numUnit } from "../view/text";
import { FREE_NOT } from "./boxes";
import { segDist, type Point } from "./geometry";

export type { Point };
export const IO_OUT = 4;                               // zo ver buiten de box telt een aansluiting als aangewezen
const HIT = 4, IO_PAD_X = 6, IO_PAD_Y = 15, EDGE = 5, WIRE_STEPS = 24, UNDO_MAX = 100;
const KNOB_PX = 150, NUM_PX = 2;                       // knob: zoveel pixels slepen is het hele bereik; getalbox: een stap van het cijfer
const USABLE: Record<string, "slider" | "value" | "press"> = { slider: "slider", knob: "value", num: "value", toggle: "press", trigger: "press", momentary: "press" };
let hits = 1 + Math.floor(Math.random() * 1e6);        // kliktellers: een willekeurig begin, dan is een eerste klik altijd een nieuwe stand

/** Wat er veranderde: het programma, of alleen een stand. */
export type Change = { k: "structure" } | { k: "value"; n: GNode; click: boolean };
/** Een bediening: de box waar hij in zit en zijn nummer in de platte graph. Blijft kloppen als de indeling opnieuw gemaakt wordt. */
export interface Ref { uid: Uid; fid: Uid }
export type Hit = { k: "outlet" | "inlet"; uid: Uid; slot: number } | { k: "box"; uid: Uid; at?: Point } | { k: "resize"; uid: Uid; w: boolean; h: boolean } | { k: "slider" | "value" | "press"; uid: Uid; p: Part }
  | { k: "link"; link: Link };
export type Drag =
  | { k: "link"; from?: { uid: Uid; out: number }; to?: { uid: Uid; slot: number }; start: Point; cur: Point; moved?: boolean; hang?: boolean; rewire?: Loose[] }
  | { k: "rubber"; start: Point; cur: Point; base: Set<Uid>; baseLinks: LinkSet }
  | { k: "resize"; uid: Uid; w: boolean; h: boolean; start: Point; w0: number; h0: number; touching?: boolean; guides: Guide[] }
  | { k: "slider" | "press"; ref: Ref } | { k: "value"; ref: Ref; fine: boolean; y0: number; v0: number; unit: number }
  | { k: "move"; start: Point; toggle: Uid | null; click: Uid | null; orig: Map<Uid, Point>; alt: boolean; moved?: boolean; copied?: boolean; detached?: boolean; bridged?: number; shift?: boolean; into?: Uid | null; guides: Guide[] }
  | { k: "part"; uid: Uid; child: Uid; start: Point; orig: Point; moved?: boolean; guides: Guide[] };
/** Een losgehaalde draad, om hem zo nodig terug te zetten. */
export interface Loose { link: Link; out: number; fixed: boolean; block: boolean }
export type Guide = { up: boolean; at: number; from: number; to: number };
/** port: de tekst is de naam van deze in- of uitgang van module `of`. inner: de box zit in deze modules, en wordt van buiten bewerkt; at: waar hij staat.
 *  name: de tekst is alleen de eigen naam van de box. */
export interface Edit { uid: Uid | null; x: number; y: number; text: string; insert: Link | null; port?: { of: Uid; kind: "inlet" | "outlet"; nr: number }; inner?: Uid[]; at?: Rect; name?: boolean }

/** Zet de standen van de boxen in `old` over naar dezelfde boxen in `now`. */
export function keepValues(old: Graph, now: Graph) {
  for (const [u, n] of old.nodes) {
    const m = now.nodes.get(u);
    if (!m) continue;
    if ((n.val ?? null) !== null) m.val = n.val;
    if (n.hits !== undefined) m.hits = n.hits;
    if (n.touch !== undefined) m.touch = n.touch;
    if (n.cells?.length && typeOf(m).grid && typeOf(n).grid) {
      const from: Cell[] = gridCells(n);
      gridCells(m).forEach((c, k) => {
        if (k >= from.length) return;
        delete c.val;
        if ((from[k].val ?? null) !== null) c.val = from[k].val;
      });
    }
    if (n.sub && m.sub) keepValues(n.sub, m.sub);
  }
}

const same = (a: Rect, x: number, y: number) => x >= a[0] && y >= a[1] && x <= a[0] + a[2] && y <= a[1] + a[3];
export const inside = (p: Part, x: number, y: number): boolean => same(p.at, x, y);
/** Onder de strook met zijn naam: daar bedien je hem, aan de strook pak je de box. */
const working = (p: Part, y: number): boolean => y > p.at[1] + p.strip || !p.strip;
const NAME = /(?<![\p{L}\p{N}_.])[A-Za-z_][\p{L}\p{N}_]*(?![\p{L}\p{N}_.(])/gu, ASSIGNED = /(?<![\p{L}\p{N}_.])([A-Za-z_][\p{L}\p{N}_]*)\s*=(?!=)/gu;
const clamp = (v: number, [a, b]: [number, number]) => Math.max(Math.min(a, b), Math.min(Math.max(a, b), v));

export class State {
  path: Uid[] = [];                                    // de modules waar je in zit
  sel = new Set<Uid>();
  selLinks = new LinkSet();
  edit: Edit | null = null;                            // de box waarvan je de tekst typt
  drag: Drag | null = null;
  focus: Ref | null = null;                            // de cel of bediening in een box waar je het laatst op klikte
  typing: { ref: Ref; text: string } | null = null;    // een getal typen in een getalbox
  msg = "";
  changes: Change[] = [];
  version = 0;                                         // gaat omhoog als er iets anders getekend moet worden
  maxNodes = LIM.out_cells;
  zoom = 1;                                            // schermpixels per eenheid: draaien aan een knop gaat bij elke vergroting even snel
  protected edits: Uid[][] = [];                       // modules die van buiten veranderd zijn (niet geopend): die inhoud geldt voor alle met die naam
  protected renamed: Uid[][] = [];                     // modules die in de lopende bewerking een andere naam kregen
  private undos: GraphDict[] = [];
  private redos: GraphDict[] = [];
  private pre: GraphDict | null = null;                // de patch aan het begin van de lopende bewerking

  constructor(public root = new Graph()) {}

  // ---- wat je ziet ----------------------------------------------------------------------------------------------------------
  get graph(): Graph { return this.path.reduce((g, u) => g.node(u).sub!, this.root); }
  get selLink(): Link | null { return this.selLinks.size === 1 ? [...this.selLinks][0] : null; }
  get steps(): readonly [undo: number, redo: number] { return [this.undos.length, this.redos.length]; }
  /** De laatste bewerking: zolang die dezelfde is, is er niets veranderd. */
  get mark(): unknown { return this.undos[this.undos.length - 1] ?? null; }
  /** Staat er iets op de ongedaan-maakstapel (dus: is deze patch bewerkt)? */
  get edited(): boolean { return this.undos.length + this.redos.length > 0; }

  /** Een andere patch. Boxen die over elkaar liggen gaan meteen uit elkaar; dat telt niet als bewerking. */
  setGraph(g: Graph) {
    this.root = g;
    this.path = [];
    this.undos = [];
    this.redos = [];
    this.pre = null;
    this.changes = [];
    this.clear();
    this.changed();
    const said = shareModules(g).pop(), moved = this.fixOverlaps();        // zelfde naam met een andere inhoud: een eigen naam
    this.msg = said ?? (moved ? `${moved} overlappende ${moved === 1 ? "box" : "boxen"} uit elkaar gezet` : "");
    this.undos = [];
    this.changes = [];
  }
  private clear(sel: Uid[] = []) {
    this.sel = new Set(sel);
    this.selLinks = new LinkSet();
    this.edit = this.drag = this.typing = this.focus = null;
    this.msg = "";
  }
  /** Opent een module, loop of if. */
  enter(uid: Uid): boolean {
    const n = this.graph.nodes.get(uid);
    if (!n || !opens(n)) return false;
    this.path.push(uid);
    this.clear();
    this.changed();
    return true;
  }
  leave(): boolean {
    const left = this.path.pop();
    if (left === undefined) return false;
    this.clear([left]);
    this.changed();
    this.fixOverlaps();                                // er kan bediening bij gekomen zijn: dan is de box groter geworden
    return true;
  }
  protected fixOverlaps(): number { return 0; }

  // ---- namen ----------------------------------------------------------------------------------------------------------------
  loopVars(): string[] {
    let g = this.root;
    return this.path.flatMap((u) => { const n = g.node(u); g = n.sub!; return typeOf(n).kind === "loop" ? n.args.slice(0, 1).filter((a) => typeof a === "string") : []; });
  }
  private paramNames(g = this.root, out = new Set<string>()): Set<string> {
    for (const n of g.nodes.values()) {
      if (typeOf(n).kind === "param" && n.args.length) out.add(n.args[0] as string);
      for (const k of Object.keys(n.params ?? {})) out.add(k);
      if (n.sub) this.paramNames(n.sub, out);
    }
    return out;
  }
  /** Namen die hier als getal mogen: loopvariabelen, parameters, samplerate en blocksize. In een module (of zijn code, free) ook elke
   *  andere naam in `text` die geen node is: een parameter die de module-box geeft. */
  names(text = "", free = false): string[] {
    const loop = this.loopVars(), known = new Set([...this.paramNames(), ...SYSTEM_CONSTS.keys()]);
    let g = this.root;
    for (const u of this.path) { free ||= typeOf(g.node(u)).kind === "sub"; g = g.node(u).sub!; }
    if (free && text) {
      const body = text.replace(/"[^"]*"/g, ""), assigned = new Set([...body.matchAll(ASSIGNED)].map((m) => m[1]));
      for (const [w] of body.matchAll(NAME)) if (!assigned.has(w) && !LOOKUP.has(w.toLowerCase()) && !FREE_NOT.has(w)) known.add(w);
    }
    return [...loop, ...sorted([...known].filter((k) => !loop.includes(k)))];
  }

  /** De pinnen en pulls die achter een GPIO-node te kiezen zijn; bij een pin die een andere box al gebruikt staat welke. */
  pinChoices(text: string, free: Gpio | null): [string, string][] {
    const used = new Map<number, string>(), skip = this.edit?.inner ? null : this.edit?.uid ?? null, here = this.graph;
    const walk = (g: Graph) => {
      for (const [u, n] of g.nodes) {
        const pin = g === here && u === skip ? null : pinNumber(n);
        if (pin !== null) used.set(pin, `${typeOf(n).name}${n.label ? ` ${n.label}` : ""}`);
        if (n.sub && !(g === here && u === skip)) walk(n.sub);
      }
    };
    walk(this.root);
    return pinChoices(text, used, free);
  }

  // ---- ongedaan maken --------------------------------------------------------------------------------------------------------
  /** De patch zonder standen: een schuif verzetten is geen bewerking. */
  private key(d: GraphDict): string {
    const strip = (g: GraphDict): unknown => ({ ...g, nodes: g.nodes.map(({ val: _v, cells, sub, ...n }) => {
      const own = cells?.map(({ val: _w, ...c }) => c);
      return { ...n, ...(own?.some((c) => c.learn) ? { cells: own } : {}), ...(sub ? { sub: strip(sub) } : {}) };
    }) });
    return sortedJson(strip(d));
  }
  protected begin() { this.pre ??= this.root.toDict(); }
  protected end() {
    const { pre, renamed, edits } = this;
    this.pre = null;
    this.renamed = [];
    this.edits = [];
    if (!pre || this.key(pre) === this.key(this.root.toDict())) return;
    this.share(renamed, edits);
    if (pruneAll(this.root)) {
      this.changed();
      this.restructure();
    }
    this.undos.push(pre);
    if (this.undos.length > UNDO_MAX) this.undos.shift();
    this.redos = [];
  }
  /** Een bewerking die als geheel ongedaan te maken is. Gaat er iets mis, dan staat alles weer zoals het was. */
  protected action<T>(f: () => T): T {
    this.begin();
    let out: T;
    try { out = f(); } catch (e) {
      this.rollback();
      throw e;
    }
    this.end();
    return out;
  }
  /** Een bewerking ging halverwege mis: terug naar ervoor. */
  rollback() {
    const { pre } = this;
    this.pre = null;
    this.renamed = [];
    this.edits = [];
    if (pre) this.restore(pre);
    this.edit = this.drag = this.typing = null;
  }

  /** Modules met dezelfde naam zijn een definitie: wat hier veranderde, gaat naar alle andere met die naam. */
  private share(renamed: Uid[][], inside: Uid[][]) {
    const edited = [...inside, ...this.path.map((_, k) => this.path.slice(0, this.path.length - k))];
    if (!edited.length && !renamed.length && ![...this.root.nodes.values()].some((n) => n.sub)) return;
    const before = this.key(this.root.toDict()), said = shareModules(this.root, edited, renamed);
    if (said.length) this.msg = said[said.length - 1];
    if (this.key(this.root.toDict()) === before) return;
    this.changed();
    this.restructure();
  }

  private restore(data: GraphDict) {
    const g = Graph.fromDict(data), { root } = this;
    keepValues(root, g);
    g.nextUid = Math.max(root.nextUid, g.nextUid);
    Object.assign(root, { nodes: g.nodes, links: g.links, outlets: g.outlets, fixedDelays: g.fixedDelays, blockDelays: g.blockDelays, nextUid: g.nextUid });
    while (this.path.length) {                         // de module waar je in zat bestaat misschien niet meer
      try { if (this.graph) break; } catch { /* hij is weg */ }
      this.path.pop();
    }
    this.changed();
    const now = this.graph;
    this.sel = new Set([...this.sel].filter((u) => now.nodes.has(u)));
    this.selLinks = new LinkSet([...this.selLinks].filter((l) => this.hasLink(l)));
    this.letGo();
    this.edit = this.drag = null;
    this.restructure();
  }
  private step(from: GraphDict[], to: GraphDict[], none: string, done: string): boolean {
    const d = from.pop();
    this.msg = d ? done : none;
    if (!d) return false;
    to.push(this.root.toDict());
    this.restore(d);
    return true;
  }
  undo(): boolean { return this.step(this.undos, this.redos, "niets om ongedaan te maken", "ongedaan gemaakt"); }
  redo(): boolean { return this.step(this.redos, this.undos, "niets om opnieuw te doen", "opnieuw gedaan"); }

  /** Het programma verandert: opnieuw compileren en sturen. */
  protected restructure() { this.changes.push({ k: "structure" }); }
  takeChanges(): Change[] {
    const out = this.changes;
    this.changes = [];
    return out;
  }

  // ---- waar alles zit --------------------------------------------------------------------------------------------------------
  private place: Place | null = null;
  private into: Set<Uid> | null = null;                // boxen met een draad op een ingang
  private boxes = new Map<Uid, Box>();
  private wires = new Map<string, { w: Wire; a: Box; b: Box; out: number }>();
  private lines = new WeakMap<Wire, { at: Rect; pts: Point[] }>();

  /** Na een wijziging van de graph: alles opnieuw uitrekenen (zodra het nodig is). */
  protected changed() {
    this.place = this.into = null;
    this.boxes.clear();
    this.version++;
  }
  /** Dezelfde patch die er anders uitziet: op een ander bord heten de pinnen anders, en M toont de MIDI-koppelingen. */
  relayout() { this.changed(); }
  /** Na een wijziging die alleen deze box raakt (plek of maat). */
  protected touched(u: Uid) {
    this.boxes.delete(u);
    this.version++;
  }
  protected put(u: Uid, x: number, y: number) {
    this.graph.node(u).pos = [x, y];
    this.touched(u);
  }

  box(u: Uid): Box {
    let b = this.boxes.get(u);
    if (!b) {
      this.place ??= this.path.reduce(enter, rootPlace(this.root));
      this.into ??= new Set(this.place.g.links.map((l) => l[1]));
      this.boxes.set(u, (b = makeBox(this.place, u, this.into.has(u))));
    }
    return b;
  }
  rect(u: Uid): Rect { return this.box(u).at; }
  uids(): Uid[] { return sorted(this.graph.nodes.keys()); }

  private wire(link: Link): Wire {
    const a = this.box(link[0]), b = this.box(link[1]), out = this.graph.outletOf(link), key = linkKey(link), was = this.wires.get(key);
    if (was && was.a === a && was.b === b && was.out === out) return was.w;
    const w: Wire = { link, from: a.outs[out], to: b.ins.get(link[2])!, flipFrom: a.flip, flipTo: b.flip };
    this.wires.set(key, { w, a, b, out });
    return w;
  }
  scene(): Scene {
    const boxes = this.uids().map((u) => this.box(u)), wires = this.graph.links.map((l) => this.wire(l));
    if (this.wires.size > 2 * wires.length + 100) this.wires = new Map(wires.map((w) => [linkKey(w.link), this.wires.get(linkKey(w.link))!]));
    return { graph: this.graph, boxes, byId: new Map(boxes.map((b) => [b.uid, b])), wires };
  }

  /** De punten van een draad zoals hij getekend wordt, en de rechthoek eromheen. */
  private line(w: Wire): { at: Rect; pts: Point[] } {
    let l = this.lines.get(w);
    if (!l) {
      const c = bend(w), pts = Array.from({ length: WIRE_STEPS + 1 }, (_, k): Point => along(c, k / WIRE_STEPS)), xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
      const x = Math.min(...xs), y = Math.min(...ys);
      this.lines.set(w, (l = { pts, at: [x, y, Math.max(...xs) - x, Math.max(...ys) - y] }));
    }
    return l;
  }
  points(link: Link): Point[] { return this.line(this.wire(link)).pts; }
  /** De draden die in de buurt van rechthoek r komen. */
  protected linesNear(r: Rect): { link: Link; pts: Point[] }[] {
    return this.graph.links.flatMap((link) => {
      const { at, pts } = this.line(this.wire(link));
      return at[0] <= r[0] + r[2] && r[0] <= at[0] + at[2] && at[1] <= r[1] + r[3] && r[1] <= at[1] + at[3] ? [{ link, pts }] : [];
    });
  }
  hasLink(l: Link): boolean { return this.graph.links.some((x) => sameLink(x, l)); }

  /** Waar je een aansluiting pakt: net buiten de box. */
  inletAt(u: Uid, slot: number): Point { return out(this.box(u), this.box(u).ins.get(slot)!, -IO_OUT); }
  outletAt(u: Uid, k: number): Point { return out(this.box(u), this.box(u).outs[k], IO_OUT); }
  /** Afstand van de muis tot een aansluiting, langs de rand van de box. */
  protected pinDist(b: Box, p: Pin, x: number, y: number): number { return Math.abs(b.flip ? y - p.y : x - p.x); }
  /** De aansluiting van b het dichtst bij de muis. */
  protected nearest(b: Box, pins: Iterable<readonly [number, Pin]>, x: number, y: number): [dist: number, k: number] | null {
    let best: [number, number] | null = null;
    for (const [k, p] of pins) { const d = this.pinDist(b, p, x, y); if (!best || d < best[0]) best = [d, k]; }
    return best;
  }

  private pinHit(b: Box, px: number, py: number): Hit | null {
    const [x, y, w, h] = b.at, inner = wraps(b) ? 6 : 0;
    for (const [k, pins, d] of [["outlet", b.outs.entries(), b.flip ? px - (x + w) : py - (y + h)], ["inlet", b.ins, b.flip ? x - px : y - py]] as const) {
      const near = d >= -inner && d <= IO_PAD_Y ? this.nearest(b, pins, px, py) : null;
      if (near && near[0] <= IO_W / 2 + IO_PAD_X) return { k, uid: b.uid, slot: near[1] };
    }
    return null;
  }

  /** Wat er op deze plek ligt. */
  hit(px: number, py: number): Hit | null {
    const uids = this.uids().reverse(), under = uids.filter((u) => inside(this.box(u), px, py));   // nieuwste box ligt bovenop
    for (const uid of under.length ? under : uids) {   // een aansluiting buiten een box: een box die je echt aanwijst gaat voor
      const b = this.box(uid), [x, y, w, h] = b.at, on = under.length > 0;
      if (on) {
        const right = px >= x + w - EDGE, bottom = (!wraps(b) || b.flip) && py >= y + h - EDGE;
        if (right || bottom) return { k: "resize", uid, w: right, h: bottom };
      }
      const pin = this.pinHit(b, px, py);
      if (pin) return pin;
      if (!on) continue;
      const p = this.partAt(uid, px, py), k = p && !p.level ? USABLE[p.widget ?? ""] : undefined, tag = tagRect(b)[0];
      if (p && p !== b && k && working(p, py)) return { k, uid, p };
      const top = tag[1];
      if (!b.level && (b.widget === "knob" || px > x + EDGE) && (b.widget === "num" ? py > top + 2 : b.widget === "knob" ? py > top : (b.widget === "slider" || b.widget === "momentary") && py > top + EDGE && py < top + tag[3]))
        return { k: USABLE[b.widget!], uid, p: b };
      return { k: "box", uid, at: [px, py] };
    }
    const link = this.linesNear([px - HIT, py - HIT, 2 * HIT, 2 * HIT]).find(({ pts }) => pts.some((p, k) => k > 0 && segDist(px, py, pts[k - 1], p) <= HIT))?.link;
    return link ? { k: "link", link } : null;
  }
  /** Het onderdeel van box uid onder de muis (een cel, bediening van een module), de box zelf als hij bediening is, of null. */
  partAt(uid: Uid, x: number, y: number): Part | null {
    const b = this.box(uid);
    return b.items.findLast((p) => inside(p, x, y)) ?? (b.widget ? b : null);
  }
  /** Het onderdeel dat bij h hoort, of null: de box zelf. */
  focusAt(h: Hit): Part | null { return "p" in h ? h.p : h.k === "box" && h.at ? this.partAt(h.uid, ...h.at) : null; }
  /** De nummers in de platte graph van box u en alles wat erin zit. */
  fids(u: Uid): Uid[] {
    this.box(u);
    const { base, env } = this.place!, g = new Graph();
    g.nodes.set(u, this.graph.node(u));
    return [...walkFids(g, base, env)].map(([f]) => f);
  }
  /** Het onderdeel waar ref naar wijst, of null als het er niet meer is. */
  part(ref: Ref | null): Part | null {
    if (!ref || !this.graph.nodes.has(ref.uid)) return null;
    const b = this.box(ref.uid);
    return b.fid === ref.fid ? b : b.items.find((p) => p.fid === ref.fid) ?? null;
  }

  // ---- standen --------------------------------------------------------------------------------------------------------------
  protected setValue(p: Part, v: number, touch = true) {
    if ((p.n.val ?? null) === v) return;
    p.n.val = v;
    if (touch && p.grid) this.touchCell(p);
    this.changes.push({ k: "value", n: p.n, click: false });
  }
  /** Zonder draad op rij en kolom kiest een matrix de cel die je aanraakt; de MCU ziet het aan een nieuw getal. */
  private touchCell(p: Part) { p.grid!.n.touch = (hits++ % 100000) * 128 + p.cell + 1; }

  /** Een klik op een toggle zet hem om; op een trigger geeft hij een puls. */
  protected click(p: Part) {
    if (p.widget === "toggle") this.setValue(p, valueOf(p) ? 0 : 1);
    else if (p.widget === "trigger") {
      p.n.hits = hits++;
      if (p.grid) this.touchCell(p);
      this.changes.push({ k: "value", n: p.n, click: true });
    }
  }
  /** Een momentary is ingedrukt tot letGo(). */
  protected press(uid: Uid, p: Part) {
    this.drag = { k: "press", ref: { uid, fid: p.fid } };
    this.setValue(p, 1);
  }
  protected letGo() {
    const p = this.drag?.k === "press" ? this.part(this.drag.ref) : null;
    if (p?.widget === "momentary") this.setValue(p, 0, false);
  }
  /** Een schuif volgt de muis langs zijn lengte. */
  protected slide(p: Part, px: number, py: number) {
    const [x, y, w, h] = tagRect(p)[0], t = w > h ? (px - x) / w : (y + h - py) / h, [lo, hi] = limitsOf(p)!;
    this.setValue(p, p.stepped ? stateIndex(t * (hi + 1), hi + 1) : valueAt(t, [lo, hi], shapeOf(p, p.spec)));
  }
  /** Begin van het slepen aan een knob of getalbox. */
  protected startTurn(uid: Uid, p: Part, px: number, py: number, fine: boolean) {
    this.drag = { k: "value", ref: { uid, fid: p.fid }, fine, y0: py, v0: this.turned(p), unit: p.widget === "num" ? this.unitAt(p, px) : 0 };
  }
  /** Waar het draaien begint: bij een knob de plek (0..1) op zijn schaal, bij een getalbox de waarde. */
  private turned(p: Part): number { return p.widget === "knob" ? placeOf(valueOf(p), limitsOf(p)!, shapeOf(p, p.spec)) : valueOf(p); }
  /** De stap van het cijfer van een getalbox op x: links groot, rechts klein. */
  unitAt(p: Part, px: number): number {
    const [x, n] = numField(p);
    return numUnit(valueOf(p), Math.floor((px - x) / CHAR_W), n);
  }
  /** Omhoog slepen is meer; met Shift tien keer zo fijn. Wisselen van Shift gaat verder vanaf de stand van nu. */
  protected turn(d: Drag & { k: "value" }, py: number, shift: boolean) {
    const p = this.part(d.ref);
    if (!p) return;
    if (shift !== d.fine) Object.assign(d, { fine: shift, y0: py, v0: this.turned(p) });
    const lims = limitsOf(p), fine = shift ? 0.1 : 1, up = (d.y0 - py) * this.zoom;
    if (!d.unit) return this.setValue(p, valueAt(d.v0 + (up / KNOB_PX) * fine, lims!, shapeOf(p, p.spec)));
    const v = Number((d.v0 + Math.trunc(up / NUM_PX) * d.unit * fine).toFixed(12));
    this.setValue(p, lims ? clamp(v, lims) : v);
  }

  // ---- een getal typen in een getalbox --------------------------------------------------------------------------------------
  /** Een cijfer, '.' of '-' bij een geselecteerde getalbox. False: de toets is niet voor een getalbox. */
  typeNum(ch: string): boolean {
    if (!this.typing) {
      if (this.edit || this.drag || this.sel.size !== 1 || this.selLinks.size) return false;
      const [uid] = this.sel, p = this.focus?.uid === uid ? this.part(this.focus) : this.graph.nodes.has(uid) ? this.box(uid) : null;
      if (p?.widget !== "num" || p.level) return false;
      this.typing = { ref: { uid, fid: p.fid }, text: "" };
    }
    const t = this.typing.text;
    if (!(ch === "-" && t) && !(ch === "." && t.includes(".")) && t.length < 16) this.typing.text = t + ch;
    return true;
  }
  /** Enter (apply): het getal wordt de stand, binnen de grenzen; anders: toch niet. */
  typeDone(apply: boolean) {
    const t = this.typing, p = t && this.part(t.ref);
    this.typing = null;
    if (!apply || !p || this.sel.size !== 1 || !this.sel.has(t.ref.uid)) return;
    const v = Number(t.text || "x"), lims = limitsOf(p);
    if (Number.isFinite(v)) this.setValue(p, lims ? clamp(v, lims) : v);
  }
}
const out = (b: Box, p: Pin, d: number): Point => (b.flip ? [p.x + d, p.y] : [p.x, p.y + d]);
export const byLink = (ls: Iterable<Link>): Link[] => [...ls].sort(cmpSeq);
export const nameArg = (args: Arg[]): string | null => (args.find((a) => typeof a === "string") as string | undefined) ?? null;
