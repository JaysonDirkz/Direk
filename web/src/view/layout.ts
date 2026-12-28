/** Waar alles staat: de boxes van een graph met hun aansluitingen, en de bediening die erin zit (editor/canvas.py en canvas_panel.py).
 *  Een subpatch laat de bediening uit zijn inhoud zien, een matrix zijn cellen. */
import {
  argValue, cellFid, constValue, FLAT_BASE, GraphError, gridCell, gridCount, gridPlace, gridShape, gridWords, isExpr, isLevel, isStepped, LEARN_WIDGETS, LOOP_MUL, midiBind,
  nOutletsOf, push, statesOf, SYSTEM_CONSTS, typeOf, uidCalc, visibleInputs, widgetLimits, withParams, type Env, type GNode, type Graph, type Link, type Spec, type Uid,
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
  title: string;                                       // naam boven een matrix
  at: Rect;
}
export interface Pin { x: number; y: number }
export interface Box extends Part {
  uid: Uid; lines: string[]; titleH: number; panel: Size; flip: boolean; ins: Map<number, Pin>; outs: Pin[]; items: Part[];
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

const PANELS = ["sub", "if", "loop"], AUDIO_IO = ["adc", "dac", "bus.adc", "bus.dac", "usb.in", "usb.out"];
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
  const [x, y, w, h] = p.at;
  if (!p.tag || p.grid) return [p.at, null];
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

/** Binnen box u (een subpatch, if of loop; van een loop de eerste kopie). */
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
  const spec = typeOf(n), stepped = !spec.grid && isStepped(n, spec), tag = learnTag(n, spec);
  return { n, spec, fid, stepped, level, tag, widget: stepped ? "slider" : spec.widget ?? null, args: resolve(n.args, env), learned: !!tag, grid: null, cell: -1, title: "", at: [0, 0, 0, 0] };
}

/** Grootte van een bedieningsbox. */
function widgetSize(p: Part): Size {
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
  const [size, rects] = gridLayout(p), name = gridWords(p.n)[0] ?? "", fit = Math.max(1, Math.trunc((size[0] - 2 * T.CELL_PAD + 2) / T.GRID_TITLE_CHAR_W));
  p.title = name.length <= fit ? name : fit > 1 ? `${name.slice(0, fit - 1)}\u2026` : name.slice(0, 1);
  const cells = Array.from({ length: gridCount(p.n) }, (_, k): Part => ({ ...part(gridCell(p.n, k), cellFid(p.fid, k), env, false), grid: p, cell: k, at: rects[k] }));
  return [size, cells];
}

const moved = (p: Part, dx: number, dy: number) => { p.at = [p.at[0] + dx, p.at[1] + dy, p.at[2], p.at[3]]; };

/** De bediening in een subpatch, ook die van subpatches daar weer in: op hun plek ten opzichte van elkaar en zonder lege ruimte. */
function panel(at: Place): [Size, Part[]] | null {
  const found: { pos: Size; size: Size; items: Part[] }[] = [];
  for (const [u, n] of [...at.g.nodes].sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
    const spec = typeOf(n), pos: Size = n.pos ?? [0, 0];
    if (spec.widget || spec.grid) {
      const p = part(n, fidOf(at, u), at.env, isLevel(at.g, u));
      const [size, cells] = spec.grid ? gridParts(p, at.env) : [widgetSize(p), []];
      p.at = [0, 0, ...size];
      found.push({ pos, size, items: [p, ...cells] });
    } else if (opens(n)) {
      const inner = panel(enter(at, u));
      if (inner) found.push({ pos, size: inner[0], items: inner[1] });
    }
  }
  if (!found.length) return null;
  const xs = squeeze(found.map((f) => [f.pos[0], f.pos[0] + f.size[0]])), ys = squeeze(found.map((f) => [f.pos[1], f.pos[1] + f.size[1]]));
  found.forEach((f, i) => f.items.forEach((p) => moved(p, xs[i], ys[i])));
  return [[Math.max(...found.map((f, i) => xs[i] + f.size[0])), Math.max(...found.map((f, i) => ys[i] + f.size[1]))], found.flatMap((f) => f.items)];
}

export function makeBox(at: Place, uid: Uid, wired: boolean): Box {
  const n = at.g.node(uid), p = part(n, fidOf(at, uid), at.env, wired && isLevel(at.g, uid)), { spec } = p, [x, y] = n.pos ?? [0, 0], flip = !!n.flip;
  const inputs = visibleInputs(n, spec), nOut = nOutletsOf(n, spec), side = Math.max(inputs.length, nOut);
  let size: Size, items: Part[] = [], lines: string[] = [], titleH = 0, room: Size = [0, 0];
  if (spec.grid) {
    [size, items] = gridParts(p, at.env);
    items.forEach((q) => moved(q, x, y));
  } else if (p.widget) size = widgetSize(p);
  else {
    const full = T.textOf(n, spec), text = n.w ? T.wrapText(full, n.w) : full, inner = opens(n) ? panel(enter(at, uid)) : null;
    if (inner) room = [inner[0][0] + 2 * T.TEXT_PAD, inner[0][1] + T.PANEL_PAD];
    const [pw, ph] = room;
    lines = text.split("\n");
    titleH = T.boxHeight(text);
    const h = titleH + ph;
    size = [Math.max(n.w ?? 0, T.boxWidth(text, flip ? 0 : side), pw), flip ? Math.max(h, T.pinSpace(side), n.h ?? 0) : h];
    if (inner) (items = inner[1]).forEach((q) => moved(q, x + T.TEXT_PAD, y + titleH));
    else titleH = size[1];
  }
  const [w, h] = size, spot = (k: number, m: number, len: number) => T.IO_W / 2 + (m > 1 ? ((len - T.IO_W) * k) / (m - 1) : 0);
  const pin = (k: number, m: number, out: boolean): Pin => (flip ? { x: out ? x + w : x, y: y + spot(k, m, h) } : { x: x + spot(k, m, w), y: out ? y + h : y });
  const look = spec.kind === "comment" ? "comment" : p.learned || boxLearned(at.g, uid) ? "learned" : AUDIO_IO.includes(spec.name) || spec.name.startsWith("midi.") ? "io" : opens(n) ? "sub" : "box";
  return { ...p, uid, at: [x, y, w, h], lines, titleH, panel: room, flip, items, look, ins: new Map(inputs.map((s, k) => [s, pin(k, inputs.length, false)])),
    outs: Array.from({ length: nOut }, (_, k) => pin(k, nOut, true)) };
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
export const naturalWidth = (b: Box): number => Math.max(textWidth(b, T.textOf(b.n, b.spec)), b.panel[0]);
/** Zo klein mag hij worden (een matrix: zie gridResize). */
export function minSize(b: Box): Size {
  const tw = b.tag ? b.tag.length * T.CHAR_W + 6 : 0;
  if (b.widget === "num") return [T.NUM_MIN + tw, T.BOX_H];
  if (b.widget) { const [w, h] = T.WIDGET_SIZE[b.widget][1]; return [Math.max(w, tw), h + (b.tag ? T.TAG_H : 0)]; }
  if (isGrid(b)) return [0, 0];
  const h = T.boxHeight(b.lines.join("\n")) + b.panel[1];
  return [Math.max(textWidth(b, T.wrapText(T.textOf(b.n, b.spec), 0)), b.panel[0]), b.flip ? Math.max(h, T.pinSpace(Math.max(b.ins.size, b.outs.length))) : h];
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
