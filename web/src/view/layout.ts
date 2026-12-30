/** Waar alles staat: de boxes van een graph met hun aansluitingen, en de bediening die erin zit.
 *  Een module laat de bediening uit zijn inhoud zien, een matrix zijn cellen. */
import {
  argValue, cellFid, constValue, FLAT_BASE, GraphError, gridCell, gridCount, gridPlace, gridShape, gridWords, isExpr, isLevel, isStepped, LEARN_WIDGETS, LOOP_MUL, midiBind,
  nOutletsOf, portName, portsOf, push, statesOf, SYSTEM_CONSTS, typeOf, uidCalc, visibleInputs, widgetLimits, withParams, type Env, type GNode, type Graph, type Link, type Spec, type Uid,
} from "../core";
import { boxLearned } from "../midi";
import * as T from "./text";

export type Rect = [x: number, y: number, w: number, h: number];
type Size = [number, number];

/** Een box of een stuk bediening erin. Alles staat vast zolang de patch niet verandert; alleen de standen (node.val) bewegen. */
export interface Part {
  n: GNode; spec: Spec; fid: Uid;                      // fid: het nummer in de platte graph (in een loop: van de eerste kopie)
  widget: string | null;                               // een toggle met drie of meer standen is een slider
  stepped: boolean;
  level: boolean;                                      // toont de waarde op zijn ingang en is niet te bedienen
  args: GNode["args"];                                 // met uitgerekende grenzen
  tag: string;                                         // MIDI-learn: kanaal en nummer, bijv. CC74 k3
  learned: boolean;
  grid: Part | null; cell: number;                     // de matrix waar deze cel in zit
  title: string;                                       // naam boven een matrix of een stuk bediening
  ends: [lo: string, hi: string] | null;               // zijn grenzen, links en rechts van die naam
  strip: number;                                       // zo hoog is de strook daarmee (bij een matrix: 0, die hoort bij zijn eigen maat)
  at: Rect;
}
export interface Pin { x: number; y: number }
/** Ruimte om de tekst van een module voor de namen van zijn aansluitingen, en hoe groot de box daar minstens voor is. */
interface Room { l: number; t: number; r: number; b: number; w: number; h: number }
export interface Box extends Part {
  uid: Uid; lines: string[]; titleH: number; panel: Size; room: Room; names: { t: string; x: number; y: number }[]; flip: boolean; ins: Map<number, Pin>; outs: Pin[]; items: Part[];
  inner: readonly [x: number, y: number];              // het nulpunt van de bediening in een module
  spots: Map<Uid, Rect>;                               // de bediening in een module: waar elke box uit zijn inhoud staat
  look: "box" | "sub" | "io" | "learned" | "comment";
}
export interface Wire { link: Link; from: Pin; to: Pin; flipFrom: boolean; flipTo: boolean }
export interface Scene { graph: Graph; boxes: Box[]; byId: Map<Uid, Box>; wires: Wire[] }

/** Rechthoeken in vakjes, om snel te vinden wat ergens in de buurt ligt. */
export class Nearby {
  private cells = new Map<number, Rect[]>();
  constructor(rects: Iterable<Rect>) { for (const r of rects) for (const k of this.keys(r)) push(this.cells, k, r); }
  private keys([x, y, w, h]: Rect): number[] {
    const C = 128, out: number[] = [];
    for (let i = Math.floor(x / C); i <= Math.floor((x + w) / C); i++) for (let j = Math.floor(y / C); j <= Math.floor((y + h) / C); j++) out.push(i * 0x100000 + j);
    return out;
  }
  /** Ligt dit punt in een ervan, of er hoogstens r buiten? */
  covers(x: number, y: number, r: number): boolean {
    const some = this.cells.get(Math.floor(x / 128) * 0x100000 + Math.floor(y / 128));
    if (some) for (const o of some) if (x > o[0] - r && x < o[0] + o[2] + r && y > o[1] - r && y < o[1] + o[3] + r) return true;
    return false;
  }
}

/** Wat je van de bediening wilt zien; midi: waar MIDI-learn hem aan koppelde (M). */
export const show = { midi: false };
const LABEL_MAX = 140, LABEL_PAD = 4;                  // een langere naam wordt afgekapt
const PANELS = ["sub", "if", "loop"], AUDIO_IO = ["audio.in", "audio.out", "bus.audio.in", "bus.audio.out", "ac.in", "ac.out", "dc.in", "dc.out", "usb.in", "usb.out", "digital.in", "digital.out", "analog.in", "analog.out"];
/** Een box die je kunt openen. */
export const opens = (n: GNode): boolean => PANELS.includes(typeOf(n).kind) && !!n.sub;
export const isGrid = (p: Part): boolean => !!p.spec.grid;

/** De stand van een bedieningsbox, binnen zijn grenzen. */
export const valueOf = (p: Part): number => constValue({ ...p.n, args: p.args }, p.spec);
export const limitsOf = (p: Part): [number, number] | null => widgetLimits({ args: p.args }, p.spec);
/** De waarde die hij geeft: bij een toggle met standen de waarde van die stand. */
export function shownValue(p: Part): number {
  const v = valueOf(p), states = statesOf({ args: p.args }, p.spec);
  return states.length ? Number(states[v]) : v;
}

function learnTag(n: GNode, spec: Spec): string {
  if (!LEARN_WIDGETS.includes(spec.widget ?? "") || !midiBind(n, spec)) return "";
  const { kind, num = 0, ch = 1 } = n.learn!, k = Math.trunc(num);
  const what: Record<string, string> = { cc: `CC${k}`, nrpn: `NRPN${k}`, note: `N${k}`, bend: "PB", at: "AT", pat: `AT N${k}`, prog: "PC" };
  return `${what[kind]} k${Math.trunc(ch)}`;
}

/** Het werkvlak van een bedieningsbox en de strook met het label van MIDI-learn (bij een getalbox rechts, anders onderin). */
export function tagRect(p: Part): [Rect, Rect | null] {
  const [x, y0, w, h0] = p.at, y = y0 + p.strip, h = h0 - p.strip;
  if (!p.tag || p.grid) return [[x, y, w, h], null];
  if (p.widget === "num") {
    const tw = p.tag.length * T.CHAR_W + 6;
    return [[x, y, w - tw, h], [x + w - tw, y, tw, h]];
  }
  return [[x, y, w, h - T.TAG_H], [x, y + h - T.TAG_H, w, T.TAG_H]];
}
/** Van een getalbox: x van de tekst en het aantal tekens dat past. */
export function numField(p: Part): [number, number] {
  const [x, , w] = tagRect(p)[0], pad = p.grid ? 4 : T.TEXT_PAD;
  return [x + pad, Math.max(1, Math.trunc((w - pad - 1) / T.CHAR_W))];
}

/** Beginpunten waarbij alles naar 0 geschoven is en lege ruimte ertussen hoogstens PANEL_GAP is. */
function squeeze(spans: Size[]): number[] {
  const out: number[] = [], order = spans.map((s, i) => [...s, i]).sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
  let end: number | null = null, shift = 0;
  for (const [a, b, i] of order) {
    if (end === null) shift = end = a;
    else if (a > end + T.PANEL_GAP) shift += a - end - T.PANEL_GAP;
    out[i] = a - shift;
    end = Math.max(end, b);
  }
  return out;
}

/** Waar een box in zit: de graph, het nummer ervan in de platte graph en de namen die daar gelden. */
export interface Place { g: Graph; base: Uid | null; env: Env }
export const rootPlace = (g: Graph): Place => ({ g, base: null, env: withParams(g, SYSTEM_CONSTS) });
const fidOf = (p: Place, u: Uid): Uid => (p.base === null ? u : uidCalc(p.base, 1, FLAT_BASE, u));

/** Binnen box u (een module, if of loop; van een loop de eerste kopie). */
export function enter(p: Place, u: Uid): Place {
  const n = p.g.node(u), f = fidOf(p, u), loop = typeOf(n).kind === "loop", env: Env = new Map(p.env);
  for (const [k, a] of loop ? [[n.args[0], n.args[1]] as const] : Object.entries(n.params ?? {})) {
    try { env.set(String(k), Number(argValue(a ?? null, p.env))); } catch (e) { if (!(e instanceof GraphError)) throw e; }
  }
  return { g: n.sub!, base: loop ? uidCalc(f, 0, LOOP_MUL, 0) : f, env: withParams(n.sub!, env) };
}

function resolve(args: GNode["args"], env: Env): GNode["args"] {
  return args.map((a) => {
    if (!isExpr(a)) return a;
    try { return argValue(a, env); } catch (e) { if (e instanceof GraphError) return null; throw e; }
  });
}

function part(n: GNode, fid: Uid, env: Env, level: boolean): Part {
  const spec = typeOf(n), stepped = !spec.grid && isStepped(n, spec), tag = learnTag(n, spec), knob = spec.widget === "knob";
  return { n, spec, fid, stepped, level, tag: show.midi ? tag : "", widget: stepped ? "slider" : spec.widget ?? null, args: resolve(n.args, env), learned: !!tag, grid: null, cell: -1, title: "", ends: null, at: [0, 0, 0, 0],
    strip: (n.label || knob) && spec.widget ? T.GRID_TITLE_H : 0 };
}

/** De grenzen van een schuif of knop in weinig tekens; andere bediening heeft ze niet. */
function endsOf(p: Part): [string, string] | null {
  if (p.stepped || !["slider", "knob"].includes(p.widget ?? "")) return null;
  const [lo, hi] = limitsOf(p)!.map((v) => (Math.abs(v) >= 1000 ? `${T.fmtG(v / 1000, 3)}k` : T.fmtG(v, 3)));
  return [lo, hi];
}
/** Zo breed is een strook met de naam in het midden en de grenzen ernaast. */
const stripWidth = (title: string, ends: [string, string]): number =>
  (title ? T.smallWidth(title) + 2 * Math.max(...ends.map(T.smallWidth)) + 2 * T.GRID_TITLE_CHAR_W : T.smallWidth(ends.join(" "))) + 2 * LABEL_PAD;

/** Grootte van een bedieningsbox, met de strook voor zijn naam en grenzen erboven (die telt niet mee in n.h). Een knop wordt zo breed dat ze
 *  passen; bij een schuif, of als je zelf een breedte koos, gaan de grenzen weg als ze niet naast de naam passen. */
function widgetSize(p: Part): Size {
  const [w, h] = plainSize(p), { label } = p.n;
  if (!p.strip) return [w, h];
  const ends = endsOf(p), need = Math.max(Math.min(LABEL_MAX, T.smallWidth(label ?? "")) + 2 * LABEL_PAD, ends && p.widget === "knob" ? Math.min(LABEL_MAX, stripWidth(label ?? "", ends)) : 0);
  const wide = p.n.w && !T.SQUARE.includes(p.widget!) ? w : Math.max(w, need);
  p.title = label ? T.fitSmall(label, wide - 2 * LABEL_PAD + 0.01) : "";
  p.ends = ends && stripWidth(p.title, ends) <= wide + 0.01 ? ends : null;
  return [wide, h + p.strip];
}
function plainSize(p: Part): Size {
  const { n, tag } = p, w = p.widget!, tw = tag ? tag.length * T.CHAR_W + 6 : 0, th = tag ? T.TAG_H : 0;
  if (w === "num") return [Math.max(T.NUM_MIN + tw, n.w || T.NUM_W + tw), Math.max(T.BOX_H, n.h || 0)];
  const [[dw, dh], [mw, mh]] = T.WIDGET_SIZE[w];
  if (T.SQUARE.includes(w)) {
    const s = n.w || n.h ? Math.max(mw, Math.min(n.w || Infinity, n.h || Infinity)) : dw;
    return [Math.max(mw, tw, s), s + th];
  }
  return [Math.max(mw, tw, n.w || dw), Math.max(mh + th, n.h || dh + th)];
}

/** Grootte van een matrix en de rechthoek van elke cel erin; knoppen en schakelaars blijven vierkant. */
function gridLayout(p: Part): [Size, Rect[]] {
  const { n, spec } = p, kind = spec.states && isStepped(n, spec) ? "slider" : spec.grid!, [rows, cols] = gridShape(n), top = gridWords(n)[0] ? T.GRID_TITLE_H : 0;
  const [[dw, dh], [mw, mh]] = T.CELL_SIZE[kind], one = (total: number | null, k: number, small: number, dflt: number) =>
    (total ? Math.max(small, (total - 2 * T.CELL_PAD - (k - 1) * T.CELL_GAP) / k) : dflt);
  let cw = one(n.w ?? null, cols, mw, dw), ch = one(n.h ? n.h - top : null, rows, mh, dh);
  if (T.SQUARE.includes(kind) || kind === "knob") cw = ch = n.w && n.h ? Math.min(cw, ch) : n.w ? cw : ch;
  const cells = Array.from({ length: rows * cols }, (_, k): Rect => {
    const [r, c] = gridPlace(n, k);
    return [T.CELL_PAD + c * (cw + T.CELL_GAP), top + T.CELL_PAD + r * (ch + T.CELL_GAP), cw, ch];
  });
  return [[2 * T.CELL_PAD + cols * cw + (cols - 1) * T.CELL_GAP, top + 2 * T.CELL_PAD + rows * ch + (rows - 1) * T.CELL_GAP], cells];
}

/** De cellen van matrix p, op hun plek in de box. */
function gridParts(p: Part, env: Env): [Size, Part[]] {
  const [size, rects] = gridLayout(p), name = gridWords(p.n)[0];
  const cells = Array.from({ length: gridCount(p.n) }, (_, k): Part => ({ ...part(gridCell(p.n, k), cellFid(p.fid, k), env, false), grid: p, cell: k, strip: 0, at: rects[k] }));
  if (name) {
    p.title = T.fitSmall(name, size[0] - 2 * T.CELL_PAD + 2);
    const ends = endsOf(cells[0]);
    p.ends = ends && stripWidth(p.title, ends) <= size[0] ? ends : null;
  }
  return [size, cells];
}

const moved = (p: Part, dx: number, dy: number) => { p.at = [p.at[0] + dx, p.at[1] + dy, p.at[2], p.at[3]]; };

/** De bediening in een module, ook die van modules daar weer in: op hun plek ten opzichte van elkaar en zonder lege ruimte. Is er van buiten iets
 *  versleept (node.panel), dan staat alles waar het neergezet is, en komt wat er later bij kwam eronder. */
function panel(at: Place): { size: Size; items: Part[]; spots: Map<Uid, Rect> } | null {
  const found: { u: Uid; n: GNode; pos: Size; size: Size; items: Part[] }[] = [];
  for (const [u, n] of [...at.g.nodes].sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
    const spec = typeOf(n), pos: Size = n.pos ?? [0, 0];
    if (spec.widget || spec.grid) {
      const p = part(n, fidOf(at, u), at.env, isLevel(at.g, u));
      const [size, cells] = spec.grid ? gridParts(p, at.env) : [widgetSize(p), []];
      p.at = [0, 0, ...size];
      found.push({ u, n, pos, size, items: [p, ...cells] });
    } else if (opens(n)) {
      const inner = panel(enter(at, u));
      if (inner) found.push({ u, n, pos, size: inner.size, items: inner.items });
    }
  }
  if (!found.length) return null;
  const spots = new Map<Uid, Rect>(), fixed = found.filter((f) => f.n.panel), loose = found.filter((f) => !f.n.panel);
  for (const f of fixed) spots.set(f.u, [...f.n.panel!, ...f.size]);
  const below = fixed.length ? Math.max(...fixed.map((f) => f.n.panel![1] + f.size[1])) + T.PANEL_GAP : 0;
  const xs = squeeze(loose.map((f) => [f.pos[0], f.pos[0] + f.size[0]])), ys = squeeze(loose.map((f) => [f.pos[1], f.pos[1] + f.size[1]]));
  loose.forEach((f, i) => spots.set(f.u, [xs[i], below + ys[i], ...f.size]));
  for (const f of found) { const [x, y] = spots.get(f.u)!; for (const p of f.items) moved(p, x, y); }
  const all = [...spots.values()];
  return { size: [Math.max(...all.map((r) => r[0] + r[2])), Math.max(...all.map((r) => r[1] + r[3]))], items: found.flatMap((f) => f.items), spots };
}

/** De namen van de aansluitingen van een module, in kleine letters naast de pinnen, en de ruimte die ze nodig hebben. */
function portRoom(n: GNode, flip: boolean): { room: Room; ins: string[]; outs: string[] } {
  const names = (kind: "inlet" | "outlet") => (opens(n) ? portsOf(n.sub!, kind).map((u) => T.fitSmall(portName(n.sub!, u) ?? "", T.PORT_MAX * T.GRID_TITLE_CHAR_W + 0.01)) : []);
  const ins = names("inlet"), outs = names("outlet"), some = (l: string[]) => l.some(Boolean), wide = (l: string[]) => Math.max(0, ...l.map(T.smallWidth));
  if (flip) {
    const high = Math.max(0, ...[ins, outs].filter(some).map((l) => (l.length - 1) * T.PORT_H + T.IO_W));
    return { room: { l: some(ins) ? wide(ins) + 3 : 0, r: some(outs) ? wide(outs) + 3 : 0, t: 0, b: 0, w: 0, h: high }, ins, outs };
  }
  const half = T.IO_W / 2, need = Math.max(0, ...[ins, outs].filter(some).map((l) => {      // de eerste begint links, de laatste eindigt rechts, de rest staat in het midden
    if (l.length === 1) return T.smallWidth(l[0]) + 2 * NAME_PAD;
    const side = (k: number, left: boolean) => { const w = T.smallWidth(l[k]); return k === 0 ? (left ? half : w - half + NAME_PAD) : k === l.length - 1 ? (left ? w - half + NAME_PAD : half) : w / 2; };
    return T.IO_W + (l.length - 1) * Math.max(...l.slice(1).map((_, k) => side(k, false) + side(k + 1, true) + 5));
  }));
  return { room: { l: 0, r: 0, t: some(ins) ? T.PORT_H : 0, b: some(outs) ? T.PORT_H : 0, w: need, h: 0 }, ins, outs };
}
const NAME_PAD = 3;

export function makeBox(at: Place, uid: Uid, wired: boolean): Box {
  const n = at.g.node(uid), p = part(n, fidOf(at, uid), at.env, wired && isLevel(at.g, uid)), { spec } = p, [x, y] = n.pos ?? [0, 0], flip = !!n.flip;
  const inputs = visibleInputs(n, spec), nOut = nOutletsOf(n, spec), side = Math.max(inputs.length, nOut);
  let size: Size, items: Part[] = [], lines: string[] = [], titleH = 0, inset: Size = [0, 0], spots = new Map<Uid, Rect>(), origin: readonly [number, number] = [x, y];
  const { room, ins: inNames, outs: outNames } = portRoom(n, flip);
  if (spec.grid) {
    [size, items] = gridParts(p, at.env);
    items.forEach((q) => moved(q, x, y));
  } else if (p.widget) size = widgetSize(p);
  else {
    const full = T.textOf(n, spec), text = n.w ? T.wrapText(full, n.w - room.l - room.r) : full, inner = opens(n) ? panel(enter(at, uid)) : null;
    if (inner) inset = [inner.size[0] + 2 * T.TEXT_PAD, inner.size[1] + T.PANEL_PAD];
    const [pw, ph] = inset;
    lines = text.split("\n");
    titleH = T.boxHeight(text);
    const h = room.t + titleH + ph + room.b, aside = room.l + room.r;
    size = [Math.max(n.w ?? 0, T.boxWidth(text, flip ? 0 : side) + aside, pw + aside, room.w), flip ? Math.max(h, T.pinSpace(side), room.h, n.h ?? 0) : h];
    if (inner) {
      items = inner.items;
      const [dx, dy] = (origin = [x + room.l + T.TEXT_PAD, y + room.t + titleH]);
      for (const q of items) moved(q, dx, dy);
      for (const [u, r] of inner.spots) spots.set(u, [r[0] + dx, r[1] + dy, r[2], r[3]]);
    } else titleH = size[1] - room.t - room.b;
  }
  const [w, h] = size, spot = (k: number, m: number, len: number) => T.IO_W / 2 + (m > 1 ? ((len - T.IO_W) * k) / (m - 1) : 0);
  const pin = (k: number, m: number, out: boolean): Pin => (flip ? { x: out ? x + w : x, y: y + spot(k, m, h) } : { x: x + spot(k, m, w), y: out ? y + h : y });
  const look = spec.kind === "comment" ? "comment" : p.learned || boxLearned(at.g, uid) ? "learned" : AUDIO_IO.includes(spec.name) || spec.name.startsWith("midi.") ? "io" : opens(n) ? "sub" : "box";
  const ins = new Map(inputs.map((s, k) => [s, pin(k, inputs.length, false)])), outs = Array.from({ length: nOut }, (_, k) => pin(k, nOut, true));
  const label = (t: string, k: number, m: number, p: Pin, out: boolean) => {
    const wide = T.smallWidth(t);
    if (flip) return { t, x: out ? x + w - NAME_PAD - wide : x + NAME_PAD, y: p.y };
    return { t, x: k === 0 ? x + NAME_PAD : k === m - 1 ? x + w - NAME_PAD - wide : p.x - wide / 2, y: out ? y + h - T.PORT_H / 2 - 0.5 : y + T.PORT_H / 2 + 1.5 };
  };
  const names = [...inNames.map((t, k) => label(t, k, inNames.length, ins.get(k)!, false)), ...outNames.map((t, k) => label(t, k, outNames.length, outs[k], true))].filter((l) => l.t);
  return { ...p, uid, at: [x, y, w, h], lines, titleH, panel: inset, room, names, flip, items, look, ins, outs, inner: origin, spots };
}

/** Alles van de graph op plek `at`. Oplopende nummers: een nieuwere box ligt bovenop. */
export function layout(at: Place): Scene {
  const { g } = at, into = new Set(g.links.map((l) => l[1]));
  const boxes = [...g.nodes.keys()].sort((a, b) => (a < b ? -1 : 1)).map((u) => makeBox(at, u, into.has(u))), byId = new Map(boxes.map((b) => [b.uid, b]));
  const wires = g.links.map((link): Wire => {
    const a = byId.get(link[0])!, b = byId.get(link[1])!;
    return { link, from: a.outs[g.outletOf(link)], to: b.ins.get(link[2])!, flipFrom: a.flip, flipTo: b.flip };
  });
  return { graph: g, boxes, byId, wires };
}

// ---- schalen ---------------------------------------------------------------------------------------------------------------
/** Heeft deze box tekst die over meer regels mag lopen? */
export const wraps = (b: Box): boolean => !b.widget && !isGrid(b);
const textWidth = (b: Box, text: string): number => T.boxWidth(text, b.flip ? 0 : Math.max(b.ins.size, b.outs.length));
/** De breedte van een tekstbox zonder schalen. */
export const naturalWidth = (b: Box): number => Math.max(Math.max(textWidth(b, T.textOf(b.n, b.spec)), b.panel[0]) + b.room.l + b.room.r, b.room.w);
/** Zo klein mag hij worden, zonder de strook met zijn naam (een matrix: zie gridResize). */
export function minSize(b: Box): Size {
  const tw = b.tag ? b.tag.length * T.CHAR_W + 6 : 0;
  if (b.widget === "num") return [T.NUM_MIN + tw, T.BOX_H];
  if (b.widget) { const [w, h] = T.WIDGET_SIZE[b.widget][1]; return [Math.max(w, tw), h + (b.tag ? T.TAG_H : 0)]; }
  if (isGrid(b)) return [0, 0];
  const { room } = b, h = T.boxHeight(b.lines.join("\n")) + b.panel[1] + room.t + room.b;
  return [Math.max(Math.max(textWidth(b, T.wrapText(T.textOf(b.n, b.spec), 0)), b.panel[0]) + room.l + room.r, room.w), b.flip ? Math.max(h, room.h, T.pinSpace(Math.max(b.ins.size, b.outs.length))) : h];
}
/** De maat van een matrix zetten; null: die kant verandert niet (bij vierkante cellen volgt hij). */
export function gridResize(b: Box, w: number | null, h: number | null) {
  const { n, spec } = b, kind = spec.states && isStepped(n, spec) ? "slider" : spec.grid!, [rows, cols] = gridShape(n), [mw, mh] = T.CELL_SIZE[kind][1], top = gridWords(n)[0] ? T.GRID_TITLE_H : 0;
  const total = (k: number, c: number) => 2 * T.CELL_PAD + k * c + (k - 1) * T.CELL_GAP, cell = (t: number, k: number) => (t - 2 * T.CELL_PAD - (k - 1) * T.CELL_GAP) / k;
  if (h !== null) h -= top;
  if (T.SQUARE.includes(kind) || kind === "knob") {
    const s = Math.max(mw, ...(w === null ? [] : [cell(w, cols)]), ...(h === null ? [] : [cell(h, rows)]));
    [n.w, n.h] = [total(cols, s), top + total(rows, s)];
    return;
  }
  if (w !== null) n.w = Math.max(total(cols, mw), w);
  if (h !== null) n.h = top + Math.max(total(rows, mh), h);
}
