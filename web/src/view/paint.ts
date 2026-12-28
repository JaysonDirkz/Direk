/** Het stilstaande deel van een patch (draden, boxen, tekst), in tegels. Draait in een eigen thread (tileworker.ts): dan wacht het scherm er
 *  nooit op. De gegevens gaan er een keer per patch heen en bestaan dus alleen uit getallen en tekst. */
import { linkKey, type Compiled, type Uid } from "../core";
import { C } from "./colors";
import { limitsOf, tagRect, type Box, type Part, type Rect, type Scene, type Wire } from "./layout";
import { CHAR_W, FONT_PX, fmtG, GRID_TITLE_PX, LINE_H, TEXT_PAD } from "./text";

export const TILE = 512, SMALL = 3;                    // apparaatpixels; kleinere letters tekenen we niet
export const FONT = `${FONT_PX}px DirekMono, monospace`, SMALL_FONT = `${GRID_TITLE_PX}px DirekMono, monospace`;
type Look = "box" | "sub" | "io" | "learned" | "comment" | "part" | "learnedPart";
type Kind = "plain" | "block" | "sample" | "late";
interface Text { t: string; x: number; y: number }
export type Bend = [number, number, number, number, number, number, number, number];
interface Curve { box: Rect; pieces: Rect[]; c: Bend; kind: Kind }
interface Face { at: Rect; look: Look; pins: Rect[]; lines: Text[]; small: Text[]; dim: Text[] }
/** Wat er aan de tekening verandert: per draad en per box het nieuwe, of null als hij weg is. */
export interface Delta { curves: [string, Curve | null][]; faces: [Uid, Face[] | null][] }

const LOOKS: [Look, string, string][] = [["box", C.box, C.border], ["sub", C.sub, C.border], ["io", C.io, C.borderIo], ["learned", C.learned, C.borderLearned],
  ["part", C.face, C.line], ["learnedPart", C.faceLearned, C.borderLearned]];
const LINES: [Kind, string, number, number[]][] = [["block", C.wireBlock, 1, []], ["plain", C.wire, 1.9, []], ["sample", C.wireDelay, 1.8, [6, 3]], ["late", C.wireDelay, 1.8, [2, 3]]];

export const hits = (r: Rect, x0: number, y0: number, x1: number, y1: number): boolean => r[0] <= x1 && r[1] <= y1 && r[0] + r[2] >= x0 && r[1] + r[3] >= y0;
const spread = (r: Rect, d: number): Rect => [r[0] - d, r[1] - d, r[2] + 2 * d, r[3] + 2 * d];

/** De rechthoeken om de stukken van een draad: een lange draad gaat door weinig tegels, al ligt zijn omhullende over allemaal. */
function pieces(c: Bend): Rect[] {
  const long = Math.abs(c[6] - c[0]) + Math.abs(c[7] - c[1]) + Math.abs(c[3] - c[1]) + Math.abs(c[2] - c[0]), n = Math.min(32, Math.ceil(long / 100));
  if (n <= 1) return [];
  const slack = 2 + long / (n * n);                    // zover kan de bocht naast de rechte lijn tussen twee punten lopen
  return Array.from({ length: n }, (_, i) => {
    const [x0, y0] = along(c, i / n), [x1, y1] = along(c, (i + 1) / n);
    return spread([Math.min(x0, x1), Math.min(y0, y1), Math.abs(x1 - x0), Math.abs(y1 - y0)], slack);
  });
}

/** De bocht van een draad: van de uitgang, twee stuurpunten, naar de ingang. */
export function bend(w: Pick<Wire, "from" | "to" | "flipFrom" | "flipTo">): Bend {
  const { from: a, to: b } = w;
  const reach = (flip: boolean) => Math.max(12, Math.abs(flip ? b.x - a.x : b.y - a.y) / 2), ka = reach(w.flipFrom), kb = reach(w.flipTo);
  return [a.x, a.y, a.x + (w.flipFrom ? ka : 0), a.y + (w.flipFrom ? 0 : ka), b.x - (w.flipTo ? kb : 0), b.y - (w.flipTo ? 0 : kb), b.x, b.y];
}
/** Het punt op deel t (0..1) van een bocht. */
export function along(c: Bend, t: number): [number, number] {
  const u = 1 - t, at = (k: number) => u * u * u * c[k] + 3 * u * u * t * c[k + 2] + 3 * u * t * t * c[k + 4] + t * t * t * c[k + 6];
  return [at(0), at(1)];
}

/** Een draad die een keer per blok verandert is dun en grijs, een draad met een waarde per sample dikker en lichter; dat bepaalt de uitgang waar hij
 *  uit komt. Zonder compilatie (nog niets verbonden of een fout) weten we het niet: dan zijn ze allemaal gewoon. */
function kindOf({ link }: Wire, { graph: g }: Scene, c: Compiled | null): Kind {
  return g.blockDelays.has(link) ? "late" : c?.delayWires.get(g)?.has(link) ? "sample" : c?.blockWires.get(g)?.has(link) ? "block" : "plain";
}
function curve(w: Wire, kind: Kind): Curve {
  const p = bend(w);
  const xs = [p[0], p[2], p[4], p[6]], ys = [p[1], p[3], p[5], p[7]], x0 = Math.min(...xs), y0 = Math.min(...ys);
  return { c: p, box: spread([x0, y0, Math.max(...xs) - x0, Math.max(...ys) - y0], 2), pieces: pieces(p), kind };
}

function face(p: Part, look: Look): Face {
  const [x, y] = p.at, [[ix, iy, iw, ih], strip] = tagRect(p), f: Face = { at: p.at, look, pins: [], lines: [], small: [], dim: [] };
  if (strip) f.lines.push({ t: p.tag, x: strip[0] + (strip[2] - p.tag.length * CHAR_W) / 2, y: strip[1] + strip[3] / 2 + 0.5 });
  if (p.title) f.small.push({ t: p.title, x: x + (p.strip ? 4 : 6), y: y + 8 });
  if (p.widget === "knob" && !p.grid) {                // zijn grenzen, links en rechts onderin
    const [lo, hi] = limitsOf(p)!.map((v) => (Math.abs(v) >= 1000 ? `${fmtG(v / 1000, 3)}k` : fmtG(v, 3)));
    f.dim.push({ t: lo, x: ix + 3, y: iy + ih - 6 }, { t: hi, x: ix + iw - 3 - hi.length * GRID_TITLE_PX * 0.602, y: iy + ih - 6 });
  }
  return f;
}

function faces(b: Box): Face[] {
  const f = face(b, b.look), text = b.lines.map((t, k) => ({ t, x: b.at[0] + b.room.l + TEXT_PAD, y: b.at[1] + b.room.t + (b.titleH - (b.lines.length - 1) * LINE_H) / 2 + k * LINE_H + 0.5 }));
  f.lines.push(...text);
  f.dim.push(...b.names);
  if (b.look !== "comment") f.pins = [...b.ins.values(), ...b.outs].map((p): Rect => (b.flip ? [p.x - 1.5, p.y - 3, 3, 6] : [p.x - 3, p.y - 1.5, 6, 3]));
  return [f, ...b.items.map((p) => face(p, p.learned ? "learnedPart" : "part"))];
}

/** De tekening van een patch. De pagina en de thread met de tegels hebben er elk een; de pagina stuurt wat er verandert. */
export class Drawing {
  curves = new Map<string, Curve>();
  faces = new Map<Uid, Face[]>();
  private from = new Map<string | Uid, Wire | Box>();  // waar een stuk van gemaakt is: hetzelfde ding is niet veranderd

  apply(d: Delta) {
    for (const [k, c] of d.curves) if (c) this.curves.set(k, c); else this.curves.delete(k);
    for (const [k, f] of d.faces) if (f) this.faces.set(k, f); else this.faces.delete(k);
  }
  /** Maakt hem gelijk aan de scene; geeft wat er veranderde en de plekken die daardoor anders zijn. */
  update(scene: Scene, c: Compiled | null): { delta: Delta; dirty: Rect[] } {
    const delta: Delta = { curves: [], faces: [] }, dirty: Rect[] = [], now = new Map<string | Uid, Wire | Box>();
    const where = (x: Curve) => (x.pieces.length ? x.pieces : [x.box]);
    for (const w of scene.wires) {
      const k = linkKey(w.link), was = this.curves.get(k), kind = kindOf(w, scene, c);
      now.set(k, w);
      if (was?.kind === kind && this.from.get(k) === w) continue;
      const next = curve(w, kind);
      if (was?.kind === kind && was.c.every((v, i) => v === next.c[i])) continue;
      delta.curves.push([k, next]);
      dirty.push(...(was ? where(was) : []), ...where(next));
    }
    for (const b of scene.boxes) {
      const was = this.faces.get(b.uid);
      now.set(b.uid, b);
      if (was && this.from.get(b.uid) === b) continue;
      const next = faces(b);
      if (was && JSON.stringify(was) === JSON.stringify(next)) continue;
      delta.faces.push([b.uid, next]);
      dirty.push(...[was, next].flatMap((f) => (f ? [spread(f[0].at, 4)] : [])));
    }
    for (const [k, x] of this.curves) if (!now.has(k)) { delta.curves.push([k, null]); dirty.push(...where(x)); }
    for (const [k, f] of this.faces) if (!now.has(k)) { delta.faces.push([k, null]); dirty.push(spread(f[0].at, 4)); }
    this.from = now;
    this.apply(delta);
    return { delta, dirty };
  }
}

/** Tegel (i, j) bij s apparaatpixels per eenheid. In lagen (vlakken, randen, aansluitingen, tekst) en niet box voor box: van kleur wisselen
 *  is wat het langst duurt. only: teken alleen deze plekken opnieuw. */
export function paintTile(g: OffscreenCanvasRenderingContext2D, d: Drawing, s: number, i: number, j: number, only: Rect[] | null = null) {
  g.save();
  paint(g, d, s, i, j, only);
  g.restore();
}
function paint(g: OffscreenCanvasRenderingContext2D, d: Drawing, s: number, i: number, j: number, only: Rect[] | null) {
  const x0 = (i * TILE) / s, y0 = (j * TILE) / s, x1 = x0 + TILE / s, y1 = y0 + TILE / s;
  g.setTransform(1, 0, 0, 1, 0, 0);
  if (only) {                                          // op hele pixels, anders blijven er randjes staan
    g.beginPath();
    only = only.map(([x, y, w, h]): Rect => {
      const a = Math.floor(x * s) - 1, b = Math.floor(y * s) - 1, c = Math.ceil((x + w) * s) + 1, e = Math.ceil((y + h) * s) + 1;
      g.rect(a - i * TILE, b - j * TILE, c - a, e - b);
      return [a / s, b / s, (c - a) / s, (e - b) / s];
    });
    g.clip();
  }
  const near = (r: Rect) => hits(r, x0, y0, x1, y1) && (!only || only.some((o) => hits(r, o[0], o[1], o[0] + o[2], o[1] + o[3])));
  g.fillStyle = C.bg;
  g.fillRect(0, 0, TILE, TILE);
  g.setTransform(s, 0, 0, s, -i * TILE, -j * TILE);
  const curves = [...d.curves.values()].filter((c) => near(c.box) && (!c.pieces.length || c.pieces.some(near)));
  for (const [kind, color, width, dash] of LINES) {
    g.strokeStyle = color;
    g.lineWidth = width;
    g.setLineDash(dash);
    for (const { kind: k, c } of curves) {             // elk apart: een lang pad met alles erin duurt twee keer zo lang
      if (k !== kind) continue;
      g.beginPath();
      g.moveTo(c[0], c[1]);
      g.bezierCurveTo(c[2], c[3], c[4], c[5], c[6], c[7]);
      g.stroke();
    }
  }
  g.setLineDash([]);
  g.lineWidth = 1;
  const faces: Face[] = [];
  for (const all of d.faces.values()) if (near(spread(all[0].at, 4))) for (const f of all) if (near(spread(f.at, 4))) faces.push(f);
  for (const [look, fill, line] of LOOKS) {
    g.fillStyle = fill;
    for (const f of faces) if (f.look === look) g.fillRect(...f.at);
    g.strokeStyle = line;
    for (const f of faces) if (f.look === look) g.strokeRect(...f.at);
  }
  g.fillStyle = C.pin;
  for (const f of faces) for (const p of f.pins) g.fillRect(...p);
  if (FONT_PX * s < SMALL) return;
  const write = (ts: Text[]) => { for (const { t, x, y } of ts) g.fillText(t, x, y); };
  g.textBaseline = "middle";
  g.font = FONT;
  g.fillStyle = C.dim;
  for (const f of faces) if (f.look === "comment") write(f.lines);
  g.fillStyle = C.text;
  for (const f of faces) if (f.look !== "comment") write(f.lines);
  g.font = SMALL_FONT;
  for (const f of faces) write(f.small);
  g.fillStyle = C.dim;
  for (const f of faces) write(f.dim);
}
