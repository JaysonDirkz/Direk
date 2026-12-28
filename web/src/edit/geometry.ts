/** Meetkunde van het canvas: lijnstukken, overlap en de dichtstbijzijnde vrije plek (editor/canvas_base.py). */
import type { Rect } from "../view/layout";

export type Point = readonly [x: number, y: number];
export const GAP = 8;                                  // ruimte tussen twee boxen die je neerzet: ze overlappen nooit
const FREE_RADII = [200, 800, 3200, 12800];            // zoeken naar een vrije plek: steeds verder weg

export function segDist(px: number, py: number, [x1, y1]: Point, [x2, y2]: Point): number {
  const dx = x2 - x1, dy = y2 - y1, l2 = dx * dx + dy * dy, t = l2 ? Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / l2)) : 0;
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}

/** Raakt het lijnstuk de rechthoek? (Liang-Barsky) */
export function segInRect([x1, y1]: Point, [x2, y2]: Point, [x, y, w, h]: Rect): boolean {
  const dx = x2 - x1, dy = y2 - y1;
  let t0 = 0, t1 = 1;
  for (const [p, q] of [[-dx, x1 - x], [dx, x + w - x1], [-dy, y1 - y], [dy, y + h - y1]]) {
    if (p === 0) {
      if (q < 0) return false;
      continue;
    }
    if (p < 0) t0 = Math.max(t0, q / p);
    else t1 = Math.min(t1, q / p);
    if (t0 > t1) return false;
  }
  return true;
}

/** Het punt halverwege de lengte van een lijn. */
export function midpoint(pts: Point[]): Point {
  const len = pts.slice(1).map((q, k) => Math.hypot(q[0] - pts[k][0], q[1] - pts[k][1]));
  let rest = len.reduce((a, b) => a + b, 0) / 2;
  for (const [k, n] of len.entries()) {
    const p = pts[k], q = pts[k + 1];
    if (rest <= n && n) return [p[0] + ((q[0] - p[0]) * rest) / n, p[1] + ((q[1] - p[1]) * rest) / n];
    rest -= n;
  }
  return pts[0];
}

/** Liggen de rechthoeken dichter dan `gap` bij elkaar? Precies `gap` is ver genoeg, ook met een afrondingsfout. */
export function overlap(a: Rect, b: Rect, gap = GAP): boolean {
  gap -= 1e-6;
  return a[0] < b[0] + b[2] + gap && b[0] < a[0] + a[2] + gap && a[1] < b[1] + b[3] + gap && b[1] < a[1] + a[3] + gap;
}

export function around(rects: Rect[]): Rect {
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const [x, y, w, h] of rects) [x0, y0, x1, y1] = [Math.min(x0, x), Math.min(y0, y), Math.max(x1, x + w), Math.max(y1, y + h)];
  return [x0, y0, x1 - x0, y1 - y0];
}

/** De kleinste verschuiving waarmee de groep `rects` niets van `others` raakt en niet links of boven 0 komt; null als er geen is. De
 *  dichtstbijzijnde vrije plek ligt altijd tegen randen van andere boxen aan: alleen die plekken worden geprobeerd, dichtbij eerst. */
export function freeOffset(rects: Rect[], others: Rect[]): [number, number] | null {
  if (!rects.length) return [0, 0];
  const C = 64, [gx, gy, gw, gh] = around(rects), cells = (x0: number, y0: number, x1: number, y1: number) => {
    const out: string[] = [];
    for (let i = Math.floor(x0 / C); i <= Math.floor(x1 / C); i++) for (let j = Math.floor(y0 / C); j <= Math.floor(y1 / C); j++) out.push(`${i},${j}`);
    return out;
  };
  for (const R of FREE_RADII) {
    const near = others.filter((o) => overlap([gx - R, gy - R, gw + 2 * R, gh + 2 * R], o)), grid = new Map<string, Rect[]>();
    for (const o of near) for (const c of cells(o[0], o[1], o[0] + o[2], o[1] + o[3])) grid.has(c) ? grid.get(c)!.push(o) : grid.set(c, [o]);
    const free = (dx: number, dy: number) => {
      const cand = new Set(cells(gx + dx - GAP, gy + dy - GAP, gx + gw + dx + GAP, gy + gh + dy + GAP).flatMap((c) => grid.get(c) ?? []));
      return ![...cand].some((o) => rects.some((r) => overlap([r[0] + dx, r[1] + dy, r[2], r[3]], o)));
    };
    const steps = (at: number, size: number, k: 0 | 1) => [...new Set([0, 0 - at, ...near.flatMap((o) => [o[k] + o[k + 2] + GAP - at, o[k] - GAP - size - at])])]
      .filter((v) => v >= -R && v <= R && at + v >= 0).sort((a, b) => a * a - b * b || a - b);
    const xs = steps(gx, gw, 0), ys = steps(gy, gh, 1);
    // Alle paren (dx, dy), kleinste afstand eerst, zonder ze eerst allemaal te maken: per dx een rij die vanzelf oploopt
    if (!ys.length) continue;
    const heap = xs.map((dx) => ({ dx, k: 0, d: dx * dx + ys[0] * ys[0] })), less = (a: typeof heap[0], b: typeof heap[0]) => (a.d - b.d || ys[a.k] - ys[b.k] || a.dx - b.dx) < 0;
    const sink = (i: number) => {
      for (;;) {
        let m = i;
        for (const c of [2 * i + 1, 2 * i + 2]) if (c < heap.length && less(heap[c], heap[m])) m = c;
        if (m === i) return;
        [heap[i], heap[m]] = [heap[m], heap[i]];
        i = m;
      }
    };
    for (let i = heap.length >> 1; i >= 0; i--) sink(i);
    while (heap.length) {
      const top = heap[0], dy = ys[top.k];
      if (free(top.dx, dy)) return [top.dx, dy];
      if (++top.k < ys.length) top.d = top.dx * top.dx + ys[top.k] * ys[top.k];
      else {
        const last = heap.pop()!;
        if (heap.length) heap[0] = last;
      }
      if (heap.length) sink(0);
    }
  }
  return null;
}
