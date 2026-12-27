/** Tekent een graph. Alles wat stilstaat (draden, boxen, tekst) komt uit tegels die een eigen thread tekent (paint.ts); elk beeld komen daar
 *  alleen de standen en waarden overheen. Zo blijven schuiven en zoomen vloeiend, ook met duizenden boxen. */
import { gridIndex, gridShape, lampFid, type Compiled, type GNode, type Uid } from "../core";
import { C } from "./colors";
import { isGrid, limitsOf, numField, shownValue, tagRect, valueOf, type Box, type Part, type Rect, type Scene } from "./layout";
import { drawing, FONT, hits, SMALL, TILE } from "./paint";
import { CHAR_W, FONT_PX, KNOB_HEAD, numDigit, numText, TEXT_PAD } from "./text";
import type { Answer, Ask } from "./tileworker";

const ASKED_MAX = 3;                                   // zoveel tegels tegelijk aangevraagd: na zoomen is er dan weinig voor niets getekend
const VALUE_GAP = 4;                                   // ruimte tussen een box en de waarde ernaast
const BOLT = [[0.6, 0], [0.28, 0.57], [0.48, 0.57], [0.4, 1], [0.72, 0.42], [0.52, 0.42]];

/** Waar het tekenen de waarden vandaan haalt. */
export interface Values {
  compiled: Compiled | null;
  view(f: Uid, extra?: number): number | null;
  output(f: Uid): number | null;
  flashed: Map<GNode, number>;
}
/** Wat je vasthoudt, aanwijst of typt. */
export interface Hand { held: Part | null; hover: { p: Part; unit: number } | null; typing: { p: Part; text: string } | null; focus: Part | null }

type Ctx = CanvasRenderingContext2D;
interface Tile { image: ImageBitmap; used: number }
/** De tegels van een vergroting (scale: apparaatpixels per eenheid). */
interface Layer { nr: number; scale: number; tiles: Map<string, Tile>; asked: Set<string> }

export class Renderer {
  x = 20; y = 20; z = 1;                               // plek van de oorsprong (css-pixels) en vergroting
  private scene: Scene | null = null;
  private room = new Map<Box, number>();               // zoveel tekens passen er rechts van een box voor zijn waarde
  private version = 0;
  private layers = 0;
  private front: Layer | null = null;                  // wat je ziet, uitgerekt als je intussen gezoomd hebt
  private back: Layer | null = null;                   // de volgende vergroting, tot hij klaar is
  private frame = 0;
  private g: Ctx;
  log = { tiles: 0 };

  constructor(readonly canvas: HTMLCanvasElement, private values: Values, private hand: Hand, private worker: Worker, private redraw: () => void) {
    this.g = canvas.getContext("2d", { alpha: false })!;
    worker.onmessage = (e: MessageEvent<Answer>) => this.take(e.data);
  }

  get dpr() { return window.devicePixelRatio || 1; }
  get width() { return this.canvas.clientWidth; }
  get height() { return this.canvas.clientHeight; }

  show(scene: Scene | null) {
    this.scene = scene;
    this.room = new Map((scene?.boxes ?? []).filter((b) => !b.widget && !isGrid(b) && b.look !== "comment" && b.spec.name !== "const").map((b) => [b, this.space(b)]));
    this.version++;
    this.drop(this.front);
    this.drop(this.back);
    this.front = this.back = null;
    if (scene) this.ask({ drawing: drawing(scene, this.values.compiled), version: this.version });
  }

  /** Het aantal tekens (hoogstens 7) tussen een box en wat er rechts naast staat. */
  private space(b: Box): number {
    const x = b.at[0] + b.at[2], y = b.at[1], h = Math.min(b.at[3], b.titleH);
    let free = VALUE_GAP + 7 * CHAR_W;
    for (const { at } of this.scene!.boxes) if (at[0] >= x && at[0] < x + free && at[1] < y + h && at[1] + at[3] > y) free = at[0] - x;
    return Math.floor((free - VALUE_GAP) / CHAR_W);
  }

  fit() {
    if (!this.scene) return;
    const [x, y, w, h] = this.scene.bounds, m = 24;
    this.z = Math.min(1.5, (this.width - 2 * m) / w, (this.height - 2 * m) / h);
    this.x = m - x * this.z;
    this.y = m - y * this.z;
  }
  zoom(factor: number, px: number, py: number) {
    const z = Math.min(4, Math.max(0.05, this.z * factor)), k = z / this.z;
    this.x = px - (px - this.x) * k;
    this.y = py - (py - this.y) * k;
    this.z = z;
  }
  world(px: number, py: number): [number, number] { return [(px - this.x) / this.z, (py - this.y) / this.z]; }

  // ---- tegels --------------------------------------------------------------------------------------------------------------
  private ask(m: Ask) { this.worker.postMessage(m); }
  private drop(l: Layer | null) { for (const t of l?.tiles.values() ?? []) t.image.close(); }

  private take({ version, layer, i, j, image }: Answer) {
    const l = version === this.version ? [this.front, this.back].find((x) => x?.nr === layer) : null, key = `${i},${j}`;
    if (!l) return image.close();                      // van een patch of vergroting die alweer weg is
    l.asked.delete(key);
    l.tiles.set(key, { image, used: this.frame });
    this.log.tiles++;
    this.redraw();
  }

  /** De tegels van laag l die in beeld zijn, met een rand van `more` tegels eromheen. */
  private range(l: Layer, s: number, ox: number, oy: number, more: number): [number, number][] {
    const size = (TILE * s) / l.scale, out: [number, number][] = [];
    for (let j = Math.floor(-oy / size) - more; j <= Math.floor((this.canvas.height - 1 - oy) / size) + more; j++) {
      for (let i = Math.floor(-ox / size) - more; i <= Math.floor((this.canvas.width - 1 - ox) / size) + more; i++) out.push([i, j]);
    }
    return out;
  }

  /** Vraagt de tegels die ontbreken; true als alles wat in beeld is er is. */
  private want(l: Layer, s: number, ox: number, oy: number): boolean {
    const missing = (more: number) => this.range(l, s, ox, oy, more).filter(([i, j]) => !l.tiles.has(`${i},${j}`)), seen = missing(0);
    for (const [i, j] of seen.length ? seen : l === this.front ? missing(1) : []) {       // een rand vooruit, voor het schuiven
      if (l.asked.size >= ASKED_MAX) break;
      if (l.asked.has(`${i},${j}`)) continue;
      l.asked.add(`${i},${j}`);
      this.ask({ version: this.version, layer: l.nr, s: l.scale, i, j });
    }
    return !seen.length;
  }

  private paintLayer(l: Layer, s: number, ox: number, oy: number) {
    const size = (TILE * s) / l.scale;
    for (const [i, j] of this.range(l, s, ox, oy, 0)) {
      const t = l.tiles.get(`${i},${j}`);
      if (!t) continue;
      t.used = this.frame;
      if (l.scale === s) this.g.drawImage(t.image, ox + i * TILE, oy + j * TILE);
      else this.g.drawImage(t.image, ox + i * size, oy + j * size, size + 0.5, size + 0.5);
    }
    const max = 2 * this.range(l, s, ox, oy, 1).length;    // de langst niet gebruikte gaan weg
    if (l.tiles.size <= max) return;
    for (const [k, t] of [...l.tiles].sort((a, b) => a[1].used - b[1].used).slice(0, l.tiles.size - max)) {
      t.image.close();
      l.tiles.delete(k);
    }
  }

  // ---- een beeld -----------------------------------------------------------------------------------------------------------
  draw() {
    const { g, dpr, canvas } = this, W = canvas.width, H = canvas.height, s = this.z * dpr, ox = Math.round(this.x * dpr), oy = Math.round(this.y * dpr);
    this.frame++;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.fillStyle = C.bg;
    if (!this.scene) return g.fillRect(0, 0, W, H);
    if (this.front?.scale !== s) {                     // een laag die af is laten we zien, ook als je alweer verder gezoomd hebt
      if (this.back && Math.abs(Math.log2(s / this.back.scale)) > 1) { this.drop(this.back); this.back = null; }
      this.back ??= { nr: ++this.layers, scale: s, tiles: new Map(), asked: new Set() };
    } else if (this.back) { this.drop(this.back); this.back = null; }
    if (this.back && this.want(this.back, s, ox, oy)) {
      this.drop(this.front);
      [this.front, this.back] = [this.back, null];
      if (this.front.scale !== s) this.redraw();
    } else if (!this.back) this.want(this.front!, s, ox, oy);
    if (!this.front) return;                           // een nieuwe patch: het vorige beeld blijft staan tot alles er is
    g.fillRect(0, 0, W, H);
    this.paintLayer(this.front, s, ox, oy);
    g.setTransform(s, 0, 0, s, ox, oy);
    this.drawLive(g, s, -ox / s, -oy / s, (W - ox) / s, (H - oy) / s);
  }

  // ---- standen en waarden -------------------------------------------------------------------------------------------------------
  private drawLive(g: Ctx, s: number, x0: number, y0: number, x1: number, y1: number) {
    const letters = FONT_PX * s >= SMALL, seen = this.scene!.boxes.filter((b) => b.at[0] <= x1 && b.at[1] <= y1 && b.at[0] + b.at[2] + 90 >= x0 && b.at[1] + b.at[3] >= y0);
    g.font = FONT;
    g.textBaseline = "middle";
    for (const b of seen) {
      if (b.widget) this.drawWidget(g, b, letters);
      for (const p of b.items) if (p.widget && hits(p.at, x0, y0, x1, y1)) this.drawWidget(g, p, letters);
      for (const p of isGrid(b) ? [b] : b.items) if (isGrid(p)) this.drawChosen(g, p, b);
    }
    if (letters) {
      g.fillStyle = C.live;
      for (const b of seen) {
        const n = this.room.get(b) ?? 0, v = n > 0 ? this.values.output(b.fid) : null, t = v === null ? "" : numText(v, n);
        if (t && !t.includes("#")) g.fillText(t, b.at[0] + b.at[2] + VALUE_GAP, b.at[1] + Math.min(b.at[3], b.titleH) / 2 + 0.5);
      }
    }
    const { held, focus } = this.hand;
    if (focus) {
      g.strokeStyle = C.select;
      g.lineWidth = 1.5;
      g.strokeRect(...focus.at);
    }
    if (held && (held.widget === "slider" || held.grid && held.widget === "knob")) this.drawBubble(g, held);
  }

  private drawWidget(g: Ctx, p: Part, letters: boolean) {
    const [at] = tagRect(p), [x, y, w, h] = at, v = p.level || p.widget === "meter" ? this.values.view(p.fid) : null;
    switch (p.widget) {
      case "slider": return p.stepped ? this.drawSteps(g, p, at) : this.drawSlider(g, p, at, v);
      case "knob": return this.drawKnob(g, p, at, v, letters);
      case "num": return letters ? this.drawNum(g, p, at, v) : undefined;
      case "toggle": case "momentary": case "trigger": {
        const m = Math.min(w, h), d = Math.max(2, m / 6), lit = p.widget === "trigger" ? this.values.flashed.has(p.n) || (this.values.view(lampFid(p.fid)) ?? 0) > 0.5 : !!valueOf(p);
        if (p.widget === "trigger") {
          const e = m * 0.7, bx = x + (w - e) / 2, by = y + (h - e) / 2;
          g.fillStyle = lit ? C.on : C.dim;
          g.beginPath();
          BOLT.forEach(([a, b], k) => (k ? g.lineTo(bx + a * e, by + b * e) : g.moveTo(bx + a * e, by + b * e)));
          g.closePath();
          return g.fill();
        }
        g.fillStyle = lit ? C.on : C.off;
        if (p.widget === "toggle") return g.fillRect(x + (w - m) / 2 + d, y + (h - m) / 2 + d, m - 2 * d, m - 2 * d);
        g.beginPath();
        g.arc(x + w / 2, y + h / 2, m / 2 - d, 0, 2 * Math.PI);
        return g.fill();
      }
      case "meter": {
        if (v === null || v <= 1e-6) return;
        const t = Math.max(0, Math.min(1, (20 * Math.log10(v) + 60) / 60));
        g.fillStyle = v >= 1 ? C.error : C.live;
        g.fillRect(x + 2, y + h - 2 - (h - 4) * t, w - 4, (h - 4) * t);
      }
    }
  }
  /** Waar tussen zijn grenzen (0..1) een waarde staat; v: wat er binnenkomt, bij een draad op de ingang. */
  private place(p: Part, v: number | null): number {
    const [lo, hi] = limitsOf(p)!, x = p.level ? v : valueOf(p);
    return x === null || hi === lo ? 0 : Math.max(0, Math.min(1, (x - lo) / (hi - lo)));
  }
  private drawSlider(g: Ctx, p: Part, [x, y, w, h]: Rect, v: number | null) {
    const t = this.place(p, v);
    g.fillStyle = p.level ? C.live : C.on;
    if (w > h) g.fillRect(x + 1.5, y + 1.5, (w - 3) * t, h - 3);
    else g.fillRect(x + 1.5, y + 1.5 + (h - 3) * (1 - t), w - 3, (h - 3) * t);
  }
  private drawSteps(g: Ctx, p: Part, [x, y, w, h]: Rect) {
    const n = limitsOf(p)![1] + 1, k = valueOf(p), wide = w > h, len = (wide ? w : h) / n;
    g.fillStyle = C.on;
    if (wide) g.fillRect(x + len * k + 1, y + 1, len - 2, h - 2);
    else g.fillRect(x + 1, y + h - len * (k + 1) + 1, w - 2, len - 2);
    if (len < 4) return;
    g.strokeStyle = C.line;
    g.lineWidth = 1;
    g.beginPath();
    for (let i = 1; i < n; i++) if (wide) { g.moveTo(x + len * i, y); g.lineTo(x + len * i, y + h); } else { g.moveTo(x, y + len * i); g.lineTo(x + w, y + len * i); }
    g.stroke();
  }
  private drawKnob(g: Ctx, p: Part, [x, y, w, h]: Rect, v: number | null, letters: boolean) {
    const head = p.grid ? 0 : KNOB_HEAD, cx = x + w / 2, cy = p.grid ? y + h / 2 + 1 : y + head + (h - head) / 2 - 3, r = p.grid ? Math.min(w, h) / 2 - 4 : Math.max(6, Math.min(w, h - head) / 2 - 8);
    const t = this.place(p, v), a0 = 0.75 * Math.PI, a = a0 + 1.5 * Math.PI * t;
    g.lineWidth = Math.max(2, r / 5);
    g.strokeStyle = C.track;
    g.beginPath(); g.arc(cx, cy, r, a0, a0 + 1.5 * Math.PI); g.stroke();
    g.strokeStyle = p.level ? C.live : C.on;
    if (t > 0) { g.beginPath(); g.arc(cx, cy, r, a0, a); g.stroke(); }
    g.strokeStyle = C.text;
    g.lineWidth = Math.max(1.3, r / 9);
    g.beginPath(); g.moveTo(cx, cy); g.lineTo(cx + (r - 2) * Math.cos(a), cy + (r - 2) * Math.sin(a)); g.stroke();
    if (p.grid || !letters) return;
    const shown = p.level ? v : valueOf(p);
    g.fillStyle = p.level ? C.live : C.text;
    g.fillText(shown === null ? "-" : numText(shown, Math.floor((w - 2 * TEXT_PAD + 2) / CHAR_W)), x + TEXT_PAD, y + 9);
  }
  private drawNum(g: Ctx, p: Part, [, y, , h]: Rect, v: number | null) {
    const [tx, n] = numField(p), { typing, held, hover } = this.hand, mine = typing?.p === p, shown = p.level ? v : valueOf(p);
    const unit = mine || p.level ? 0 : hover?.p === p && (!held || held === p) ? hover.unit : 0, i = unit ? numDigit(shown!, unit, n) : -1;
    g.fillStyle = mine ? C.select : p.level ? C.live : C.text;
    g.fillText(mine ? `${typing!.text}_`.slice(-n) : shown === null ? "-" : numText(shown, n), tx, y + h / 2 + 0.5);
    if (i >= 0) {                                      // een streep onder het cijfer dat verandert als je hier sleept
      g.fillStyle = C.select;
      g.fillRect(tx + i * CHAR_W, y + h - 3, CHAR_W - 1, 1.2);
    }
  }
  /** Een rand om de cel die rij en kolom van een matrix kiezen. */
  private drawChosen(g: Ctx, grid: Part, host: Box) {
    const row = this.values.view(grid.fid), col = this.values.view(grid.fid, 1);
    if (row === null || col === null) return;
    const [rows, cols] = gridShape(grid.n), k = gridIndex(grid.n, Math.max(0, Math.min(rows - 1, Math.trunc(row))), Math.max(0, Math.min(cols - 1, Math.trunc(col))));
    const p = host.items.find((q) => q.grid?.fid === grid.fid && q.cell === k);
    if (!p) return;
    g.strokeStyle = C.live;
    g.lineWidth = 1.5;
    g.strokeRect(...p.at);
  }
  /** De waarde naast de bediening die je vasthoudt. */
  private drawBubble(g: Ctx, p: Part) {
    const t = numText(shownValue(p), 9), x = p.at[0] + p.at[2] + 6, y = p.at[1];
    g.fillStyle = C.bubble;
    g.fillRect(x, y, t.length * CHAR_W + 8, 18);
    g.strokeStyle = C.border;
    g.lineWidth = 1;
    g.strokeRect(x, y, t.length * CHAR_W + 8, 18);
    g.fillStyle = C.text;
    g.fillText(t, x + 4, y + 9.5);
  }
}
