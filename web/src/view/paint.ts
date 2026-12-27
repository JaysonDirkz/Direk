/** Het stilstaande deel van een patch (draden, boxen, tekst), in tegels. Draait in een eigen thread (tileworker.ts): dan wacht het scherm er
 *  nooit op. De gegevens gaan er een keer per patch heen en bestaan dus alleen uit getallen en tekst. */
import type { Compiled } from "../core";
import { C } from "./colors";
import { limitsOf, tagRect, type Part, type Rect, type Scene, type Wire } from "./layout";
import { CELL_PAD, CHAR_W, FONT_PX, fmtG, GRID_TITLE_PX, LINE_H, TEXT_PAD } from "./text";

export const TILE = 512, SMALL = 3;                    // apparaatpixels; kleinere letters tekenen we niet
export const FONT = `${FONT_PX}px DirekMono, monospace`, SMALL_FONT = `${GRID_TITLE_PX}px DirekMono, monospace`;
type Look = "box" | "sub" | "io" | "learned" | "comment" | "part" | "learnedPart";
type Kind = "plain" | "block" | "sample" | "late";
interface Text { t: string; x: number; y: number }
interface Curve { box: Rect; pieces: Rect[]; c: [number, number, number, number, number, number, number, number]; kind: Kind }
interface Face { at: Rect; look: Look; pins: Rect[]; lines: Text[]; small: Text[]; dim: Text[] }
export interface Drawing { curves: Curve[]; faces: Face[] }

const LOOKS: [Look, string, string][] = [["box", C.box, C.border], ["sub", C.sub, C.border], ["io", C.io, C.borderIo], ["learned", C.learned, C.borderLearned],
  ["part", C.face, C.line], ["learnedPart", C.faceLearned, C.borderLearned]];
const LINES: [Kind, string, number, number[]][] = [["plain", C.wire, 1.3, []], ["block", C.wireBlock, 1.1, []], ["sample", C.wireDelay, 1.8, [6, 3]], ["late", C.wireDelay, 1.8, [2, 3]]];

export const hits = (r: Rect, x0: number, y0: number, x1: number, y1: number): boolean => r[0] <= x1 && r[1] <= y1 && r[0] + r[2] >= x0 && r[1] + r[3] >= y0;
const spread = (r: Rect, d: number): Rect => [r[0] - d, r[1] - d, r[2] + 2 * d, r[3] + 2 * d];

/** De rechthoeken om de stukken van een draad: een lange draad gaat door weinig tegels, al ligt zijn omhullende over allemaal. */
function pieces(c: Curve["c"]): Rect[] {
  const at = (t: number, k: number) => { const u = 1 - t; return u * u * u * c[k] + 3 * u * u * t * c[k + 2] + 3 * u * t * t * c[k + 4] + t * t * t * c[k + 6]; };
  const long = Math.abs(c[6] - c[0]) + Math.abs(c[7] - c[1]) + Math.abs(c[3] - c[1]) + Math.abs(c[2] - c[0]), n = Math.min(32, Math.ceil(long / 100));
  if (n <= 1) return [];
  const slack = 2 + long / (n * n);                    // zover kan de bocht naast de rechte lijn tussen twee punten lopen
  return Array.from({ length: n }, (_, i) => {
    const x0 = at(i / n, 0), y0 = at(i / n, 1), x1 = at((i + 1) / n, 0), y1 = at((i + 1) / n, 1);
    return spread([Math.min(x0, x1), Math.min(y0, y1), Math.abs(x1 - x0), Math.abs(y1 - y0)], slack);
  });
}

function curve(w: Wire, scene: Scene, c: Compiled | null): Curve {
  const { from: a, to: b, link } = w, g = scene.graph, src = scene.byId.get(link[0])!;
  const reach = (flip: boolean) => Math.max(12, Math.abs(flip ? b.x - a.x : b.y - a.y) / 2), ka = reach(w.flipFrom), kb = reach(w.flipTo);
  const p: Curve["c"] = [a.x, a.y, a.x + (w.flipFrom ? ka : 0), a.y + (w.flipFrom ? 0 : ka), b.x - (w.flipTo ? kb : 0), b.y - (w.flipTo ? 0 : kb), b.x, b.y];
  const xs = [p[0], p[2], p[4], p[6]], ys = [p[1], p[3], p[5], p[7]], x0 = Math.min(...xs), y0 = Math.min(...ys);
  const kind = g.blockDelays.has(link) ? "late" : c?.delayWires.get(g)?.has(link) ? "sample" : c?.ctrl.has(src.fid) ? "block" : "plain";
  return { c: p, box: spread([x0, y0, Math.max(...xs) - x0, Math.max(...ys) - y0], 2), pieces: pieces(p), kind };
}

function face(p: Part, look: Look): Face {
  const [x, y] = p.at, [[ix, iy, iw, ih], strip] = tagRect(p), f: Face = { at: p.at, look, pins: [], lines: [], small: [], dim: [] };
  if (strip) f.lines.push({ t: p.tag, x: strip[0] + (strip[2] - p.tag.length * CHAR_W) / 2, y: strip[1] + strip[3] / 2 + 0.5 });
  if (p.title) f.small.push({ t: p.title, x: x + CELL_PAD, y: y + 8 });
  if (p.widget === "knob" && !p.grid) {                // zijn grenzen, links en rechts onderin
    const [lo, hi] = limitsOf(p)!.map((v) => fmtG(v, 3));
    f.dim.push({ t: lo, x: ix + 3, y: iy + ih - 6 }, { t: hi, x: ix + iw - 3 - hi.length * GRID_TITLE_PX * 0.602, y: iy + ih - 6 });
  }
  return f;
}

/** Alles wat er van een scene getekend moet worden. */
export function drawing(scene: Scene, c: Compiled | null): Drawing {
  const faces = scene.boxes.flatMap((b) => {
    const f = face(b, b.look), text = b.lines.map((t, k) => ({ t, x: b.at[0] + TEXT_PAD, y: b.at[1] + (b.titleH - (b.lines.length - 1) * LINE_H) / 2 + k * LINE_H + 0.5 }));
    f.lines.push(...text);
    if (b.look !== "comment") f.pins = [...b.ins.values(), ...b.outs].map((p): Rect => (b.flip ? [p.x - 1.5, p.y - 3, 3, 6] : [p.x - 3, p.y - 1.5, 6, 3]));
    return [f, ...b.items.map((p) => face(p, p.learned ? "learnedPart" : "part"))];
  });
  return { curves: scene.wires.map((w) => curve(w, scene, c)), faces };
}

/** Tegel (i, j) bij s apparaatpixels per eenheid. In lagen (vlakken, randen, aansluitingen, tekst) en niet box voor box: van kleur wisselen
 *  is wat het langst duurt. */
export function paintTile(g: OffscreenCanvasRenderingContext2D, d: Drawing, s: number, i: number, j: number) {
  const x0 = (i * TILE) / s, y0 = (j * TILE) / s, x1 = x0 + TILE / s, y1 = y0 + TILE / s;
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.fillStyle = C.bg;
  g.fillRect(0, 0, TILE, TILE);
  g.setTransform(s, 0, 0, s, -i * TILE, -j * TILE);
  const curves = d.curves.filter((c) => hits(c.box, x0, y0, x1, y1) && (!c.pieces.length || c.pieces.some((p) => hits(p, x0, y0, x1, y1))));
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
  const faces = d.faces.filter((f) => hits(spread(f.at, 4), x0, y0, x1, y1));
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
