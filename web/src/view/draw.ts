/** Tekent een graph. Alles wat stilstaat (draden, boxen, tekst) komt uit tegels die een eigen thread tekent (paint.ts); elk beeld komen daar
 *  alleen de standen en waarden overheen. Zo blijven schuiven en zoomen vloeiend, ook met duizenden boxen. */
import { gridIndex, gridShape, lampFid, placeOf, shapeOf, silentChannels, type Compiled, type GNode, type Graph, type Link, type Uid } from "../core";
import { around } from "../edit/geometry";
import type { Canvas, Keys } from "../edit/mouse";
import type { Hit, Point } from "../edit/state";
import { C } from "./colors";
import { isGrid, Nearby, limitsOf, numField, shownValue, tagRect, valueOf, type Box, type Part, type Pin, type Rect, type Scene, type Wire } from "./layout";
import { along, bend, type Bend, Drawing, FONT, hits, paintTile, SMALL, TILE } from "./paint";
import { CHAR_W, FONT_PX, numDigit, numText, TEXT_PAD } from "./text";
import type { Answer, Ask } from "./tileworker";

const ASKED_MAX = 3;                                   // zoveel tegels tegelijk aangevraagd: na zoomen is er dan weinig voor niets getekend
const REPAINT_MAX = 400;                               // hoogstens zoveel plekken meteen bijwerken; is het meer, dan maakt de thread de tegels opnieuw
// Een verandering op een draad is een zachte witte gloed die erdoorheen gaat (tijden in ms, maten in eenheden van de patch: hij schaalt mee met de draad).
// GLOW: twee lagen, elk [dikte, dekking in het midden]; naar de randen loopt de dekking weg. Elk stukje is een eigen rechte lijn (van minstens
// PIECE_MIN beeldpunten): een lang pad met alles erin kost de videokaart soms honderden ms, en zolang staat het beeld stil.
const COST_WARN = 10, TRAVEL = 600, EVERY = 200, PIECE = 8, PIECE_MIN = 6, GLOW_MAX = 1000;
const GLOW = [[5, 0.035], [1.8, 0.37]];
const BOLT = [[0.6, 0], [0.28, 0.57], [0.48, 0.57], [0.4, 1], [0.72, 0.42], [0.52, 0.42]];

const SHOWN_MS = 1000;                                 // zo lang blijft een waarde staan nadat hij veranderde
/** Waar het tekenen de waarden vandaan haalt. */
export interface Values {
  compiled: Compiled | null;
  live: boolean;                                       // loopt het scherm gelijk met de Daisy?
  view(f: Uid, extra?: number): number | null;
  /** De cellen van een draad, en wanneer de waarde van een cel voor het laatst veranderde (performance.now()). */
  cells(g: Graph, l: Link): number[];
  moved(cell: number): number;
  flashed: Map<GNode, number>;
  /** Hoeveel procent van een blok deze box kost, als dat gemeten wordt. */
  cost(b: Box): number | null;
  /** Loopt deze module niet gelijk met zijn bestand? */
  unsynced(b: Box): boolean;
  /** Wat op MIDI-learn wacht. */
  readonly learning: { part: Part; text: string } | null;
}
/** Waar de muis is en wat eronder ligt (unit: de stap van het cijfer van een getalbox), en de boxen met een fout. */
export interface Hand { mouse: Point | null; keys: Keys; hover: Hit | null; unit: number; bad: Set<Uid> }

type Ctx = CanvasRenderingContext2D;
/** Een draad die kan bewegen: zijn cellen, de lengte langs de bocht en de punten daarvan. */
interface Flow { c: Bend; box: Rect; cells: number[]; path: { length: number; to: number[]; pts: [number, number][]; near: Nearby | null; open: boolean[] } | null; run: Run }
/** De veranderingen die over een draad lopen: hoe ver elk is, van 0 tot 1 (de oudste eerst), hoeveel er al vertrokken, en tot welke verandering. */
interface Run { glows: number[]; sent: number; seen: number }
/** g: hij is hier bijgewerkt. stale: hij klopt niet meer, maar de nieuwe is nog onderweg. */
interface Tile { image: ImageBitmap | OffscreenCanvas; g: OffscreenCanvasRenderingContext2D | null; used: number; stale: boolean }
/** De tegels van een vergroting (scale: apparaatpixels per eenheid). */
interface Layer { nr: number; scale: number; tiles: Map<string, Tile>; asked: Set<string> }

export class Renderer {
  x = 20; y = 20; z = 1;                               // plek van de oorsprong (css-pixels) en vergroting
  private scene: Scene | null = null;
  private drawing = new Drawing();
  private flows: Flow[] | null = null;                 // de draden van deze patch, en waar de boxen liggen: de gloed loopt eronderdoor
  private boxes: Nearby | null = null;
  private flowOf = new WeakMap<Wire, Flow>();
  private runs = new WeakMap<Link, Run>();             // blijft bij een draad, ook als er intussen iets anders aan de patch verandert
  private flowed = 0;                                  // tot wanneer de gloed gelopen heeft
  private flowsFor: Compiled | null = null;
  private empty = true;                                // er is nog nooit iets getekend
  private version = 0;
  private first = 0;                                   // de eerste versie van deze patch
  private big = 0;                                     // de laatste wijziging die niet meteen bijgewerkt is
  private recent: { version: number; dirty: Rect[] }[] = [];       // wijzigingen die een tegel die nog onderweg is kan missen
  private layers = 0;
  private front: Layer | null = null;                  // wat je ziet, uitgerekt als je intussen gezoomd hebt
  private back: Layer | null = null;                   // de volgende vergroting, tot hij klaar is
  private frame = 0;
  private g: Ctx;
  log = { tiles: 0 };

  constructor(readonly canvas: HTMLCanvasElement, private values: Values, private cv: Canvas, private hand: Hand, private worker: Worker, private redraw: () => void) {
    this.g = canvas.getContext("2d", { alpha: false })!;
    worker.onmessage = (e: MessageEvent<Answer>) => this.take(e.data);
  }

  get dpr() { return window.devicePixelRatio || 1; }
  get width() { return this.canvas.clientWidth; }
  get height() { return this.canvas.clientHeight; }

  /** Wat er nu te zien is. Een andere patch begint opnieuw; anders komt alleen op het scherm wat er veranderde. */
  show(scene: Scene) {
    const fresh = scene.graph !== this.scene?.graph;
    this.scene = scene;
    this.flows = this.boxes = null;
    this.version++;
    if (fresh) {
      this.drawing = new Drawing();
      this.first = this.version;
      this.recent = [];
      this.drop(this.front);
      this.drop(this.back);
      this.front = this.back = null;
    }
    const { delta, dirty } = this.drawing.update(scene, this.values.compiled);
    if (!fresh && !dirty.length) return;
    this.ask({ delta, fresh, version: this.version });
    if (fresh) return;
    const now = dirty.length <= REPAINT_MAX;
    if (now) this.recent.push({ version: this.version, dirty });
    else this.big = this.version;
    for (const l of [this.front, this.back]) if (l) this.touch(l, dirty, now);
  }
  /** De tegels van laag l waar iets veranderde: wat in beeld is meteen bijwerken, de rest opnieuw vragen zodra hij nodig is. */
  private touch(l: Layer, dirty: Rect[], now: boolean) {
    for (const [key, t] of l.tiles) {
      const [i, j] = key.split(",").map(Number), mine = this.inTile(dirty, l, i, j);
      if (!mine.length) continue;
      if (t.used < this.frame - 1) { close(t); l.tiles.delete(key); } else if (now) this.repaint(t, l, i, j, mine);
      else t.stale = true;
    }
  }
  private inTile(dirty: Rect[], l: Layer, i: number, j: number): Rect[] {
    const d = TILE / l.scale, e = 2 / l.scale;
    return dirty.filter((r) => hits(r, i * d - e, j * d - e, (i + 1) * d + e, (j + 1) * d + e));
  }
  private repaint(t: Tile, l: Layer, i: number, j: number, dirty: Rect[]) {
    if (!t.g) {
      const c = new OffscreenCanvas(TILE, TILE);
      t.g = c.getContext("2d", { alpha: false })!;
      t.g.drawImage(t.image, 0, 0);
      (t.image as ImageBitmap).close();
      t.image = c;
    }
    paintTile(t.g, this.drawing, l.scale, i, j, dirty);
  }

  fit() {
    if (!this.scene?.boxes.length) { [this.x, this.y, this.z] = [20, 20, 1]; return; }
    const [x, y, w, h] = around(this.scene.boxes.map((b) => b.at)), m = 24;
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
  private drop(l: Layer | null) { for (const t of l?.tiles.values() ?? []) close(t); }

  private take({ version, layer, i, j, image }: Answer) {
    const l = version >= this.first ? [this.front, this.back].find((x) => x?.nr === layer) : null, key = `${i},${j}`;
    if (!l) return image.close();                      // van een patch of vergroting die alweer weg is
    l.asked.delete(key);
    const t: Tile = { image, g: null, used: this.frame, stale: version < this.big }, was = l.tiles.get(key);
    if (was) close(was);
    l.tiles.set(key, t);
    const missed = this.inTile(this.recent.flatMap((r) => (r.version > version ? r.dirty : [])), l, i, j);      // veranderd terwijl hij onderweg was
    if (missed.length) this.repaint(t, l, i, j, missed);
    if (!this.front?.asked.size && !this.back?.asked.size) this.recent = [];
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
    const missing = (more: number) => this.range(l, s, ox, oy, more).filter(([i, j]) => l.tiles.get(`${i},${j}`)?.stale !== false), seen = missing(0);
    for (const [i, j] of seen.length ? seen : l === this.front ? missing(1) : []) {       // een rand vooruit, voor het schuiven
      if (l.asked.size >= ASKED_MAX) break;
      if (l.asked.has(`${i},${j}`)) continue;
      l.asked.add(`${i},${j}`);
      this.ask({ layer: l.nr, s: l.scale, i, j });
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
      close(t);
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
    if (!this.front) return this.empty ? g.fillRect(0, 0, W, H) : undefined;       // een nieuwe patch: het vorige beeld blijft staan tot alles er is
    this.empty = false;
    g.fillRect(0, 0, W, H);
    this.paintLayer(this.front, s, ox, oy);
    g.setTransform(s, 0, 0, s, ox, oy);
    this.drawLive(g, s, -ox / s, -oy / s, (W - ox) / s, (H - oy) / s);
  }

  // ---- standen en waarden -------------------------------------------------------------------------------------------------------
  private drawLive(g: Ctx, s: number, x0: number, y0: number, x1: number, y1: number) {
    const letters = FONT_PX * s >= SMALL, seen = this.scene!.boxes.filter((b) => b.at[0] <= x1 && b.at[1] <= y1 && b.at[0] + b.at[2] >= x0 && b.at[1] + b.at[3] >= y0);
    const { cv } = this, d = cv.drag;
    this.held = d && "ref" in d ? cv.part(d.ref) : null;
    this.typing = cv.part(cv.typing?.ref ?? null);
    this.hover = this.hand.hover?.k === "value" && !d ? this.hand.hover.p : null;
    g.font = FONT;
    g.textBaseline = "middle";
    this.drawWires(g);
    this.drawFlow(g, s, x0, y0, x1, y1);
    for (const b of seen) {
      if (b.widget) this.drawWidget(g, b, letters);
      for (const p of b.items) if (p.widget && hits(p.at, x0, y0, x1, y1)) this.drawWidget(g, p, letters);
      for (const p of isGrid(b) ? [b] : b.items) if (isGrid(p)) this.drawChosen(g, p, b);
    }
    this.drawMarks(g, seen, letters, y0);
    this.drawEdit(g, seen);
    if (letters) for (const b of seen) for (const p of [b, ...b.items]) if (hits(p.at, x0, y0, x1, y1) && this.turned(p)) this.drawBubble(g, p);
  }

  // ---- bewerken ----------------------------------------------------------------------------------------------------------------
  private held: Part | null = null;                    // de bediening die je vasthoudt, waar je in typt en die je aanwijst
  private typing: Part | null = null;
  private hover: Part | null = null;
  private stood = new WeakMap<GNode, { v: number; at: number }>();     // de stand van een schuif of knop, en wanneer die veranderde

  /** Heb je deze schuif of knop vast, of is hij net verdraaid (met de muis of via MIDI)? Dan staat zijn waarde er even naast. */
  private turned(p: Part): boolean {
    if (p.level || !["slider", "knob"].includes(p.widget ?? "")) return false;
    const v = valueOf(p), was = this.stood.get(p.n), now = performance.now();
    if (was?.v !== v) this.stood.set(p.n, { v, at: was ? now : -SHOWN_MS });
    if (p === this.held) return true;
    if (!was || (was.v === v && now - was.at > SHOWN_MS)) return false;
    this.redraw();                                     // (tot hij weer weg is)
    return true;
  }

  private line(g: Ctx, w: Pick<Wire, "from" | "to" | "flipFrom" | "flipTo">) {
    const c = bend(w);
    g.beginPath();
    g.moveTo(c[0], c[1]);
    g.bezierCurveTo(c[2], c[3], c[4], c[5], c[6], c[7]);
    g.stroke();
  }
  /** Geselecteerde draden, en de draden waar een box in komt als je hem nu loslaat. */
  private drawWires(g: Ctx) {
    const { cv } = this, d = cv.drag, shift = d?.k === "move" && !!d.moved && (!!d.shift || !!this.hand.keys.shift), into = shift ? [...cv.insertPreview(new Set(d.orig.keys())).values()] : [];
    if (!cv.selLinks.size && !into.length) return;
    const same = (ls: Iterable<Link>) => { const s = new Set([...ls].map(String)); return this.scene!.wires.filter((w) => s.has(String(w.link))); };
    g.lineWidth = 2.2;
    g.strokeStyle = C.select;
    for (const w of same(cv.selLinks)) this.line(g, w);
    g.strokeStyle = C.live;
    for (const w of same(into)) this.line(g, w);
  }
  /** Boven een box: zijn rekentijd, of waar MIDI-learn op wacht; en een teken bij een module die van zijn bestand verschilt. */
  private drawMarks(g: Ctx, seen: Box[], letters: boolean, y0: number) {
    const { values } = this, { learning } = values;
    for (const b of seen) {
      const [x, y, w] = b.at, cost = letters ? values.cost(b) : null;
      if (values.unsynced(b)) {
        g.fillStyle = C.wireDelay;
        g.beginPath();
        g.moveTo(x + w - 11, y);
        g.lineTo(x + w, y);
        g.lineTo(x + w, y + 11);
        g.fill();
      }
      if (cost === null || learning) continue;
      g.fillStyle = cost >= COST_WARN ? C.error : C.dim;
      g.fillText(cost < 9.95 ? `${cost.toFixed(1)}%` : `${Math.round(cost)}%`, x, y - 8);
    }
    if (!learning) return;
    const { part, text } = learning, [x, y, w, h] = part.at, box = seen.find((b) => b.fid === part.fid || b.items.includes(part)), top = (box ?? part).at;
    g.globalAlpha = 0.6 + 0.4 * Math.sin(performance.now() / 160);
    g.strokeStyle = C.borderLearned;
    g.lineWidth = 3;
    g.strokeRect(x - 2, y - 2, w + 4, h + 4);
    g.globalAlpha = 1;
    g.fillStyle = C.bubble;
    const at = Math.max(top[1] - 21, y0 + 2);          // (altijd in beeld)
    g.fillRect(top[0], at, text.length * CHAR_W + 8, 18);
    g.fillStyle = C.text;
    g.fillText(text, top[0] + 4, at + 9.5);
    this.redraw();                                     // (het knippert)
  }
  private drawEdit(g: Ctx, seen: Box[]) {
    const { cv, hand } = this, d = cv.drag, frame = (r: Rect, color: string, out = 1) => { g.strokeStyle = color; g.strokeRect(r[0] - out, r[1] - out, r[2] + 2 * out, r[3] + 2 * out); };
    const dot = ([x, y]: Point, color: string, r = 4) => { g.fillStyle = color; g.beginPath(); g.arc(x, y, r, 0, 2 * Math.PI); g.fill(); };
    g.lineWidth = 1.5;
    for (const b of seen) if (cv.sel.has(b.uid)) frame(b.at, C.select);
    g.setLineDash([4, 3]);
    for (const b of seen) if (silentChannels(b.n).length) frame(b.at, C.wireDelay, 3);                 // een audiokanaal dat dit bord niet heeft
    g.setLineDash([]);
    for (const b of seen) if (hand.bad.has(b.uid)) frame(b.at, C.error, 3);
    const focus = cv.focus && cv.sel.has(cv.focus.uid) ? cv.part(cv.focus) : null;
    if (focus?.widget === "num") frame(focus.at, C.select, 0);
    if (!d) {
      for (const h of cv.handles()) dot(h.at, C.select);
      const h = hand.hover;
      if (h?.k === "inlet" && cv.graph.nodes.has(h.uid)) dot(cv.inletAt(h.uid, h.slot), C.pin);
      if (h?.k === "outlet" && cv.graph.nodes.has(h.uid)) dot(cv.outletAt(h.uid, h.slot), C.pin);
    } else if (d.k === "rubber") {
      const [[x0, y0], [x1, y1]] = [d.start, d.cur];
      g.fillStyle = `${C.select}22`;
      g.fillRect(x0, y0, x1 - x0, y1 - y0);
      g.lineWidth = 1;
      g.strokeStyle = C.select;
      g.strokeRect(x0, y0, x1 - x0, y1 - y0);
    } else if ("guides" in d) {
      const over = d.k === "move" ? d.into ?? null : null;
      if (over !== null && cv.graph.nodes.has(over)) frame(cv.rect(over), C.live, 3);        // hier gaat hij in als je loslaat
      if (d.k === "part") { const r = cv.box(d.uid).spots.get(d.child); if (r) frame(r, C.select, 0); }
      g.strokeStyle = C.guide;
      g.lineWidth = 0.6;
      g.setLineDash([2, 3]);
      g.beginPath();
      for (const { up, at, from, to } of d.guides) if (up) { g.moveTo(at, from); g.lineTo(at, to); } else { g.moveTo(from, at); g.lineTo(to, at); }
      g.stroke();
      g.setLineDash([]);
    } else if (d.k === "link") {                       // de draad (of draden) aan de muis, naar de aansluiting die hij zou kiezen
      const to = cv.snap(d.from ? "inlet" : "outlet", ...d.cur), box = to && cv.box(to[0]), at = to && (d.from ? cv.inletAt(...to) : cv.outletAt(...to)), end: Pin = at ? { x: at[0], y: at[1] } : { x: d.cur[0], y: d.cur[1] };
      const free = !!box?.flip, fixed = d.rewire?.map((r) => (d.from ? { uid: r.link[0], k: r.out } : { uid: r.link[1], k: r.link[2] })) ?? [d.from ? { uid: d.from.uid, k: d.from.out } : { uid: d.to!.uid, k: d.to!.slot }];
      g.strokeStyle = C.select;
      g.lineWidth = 1.8;
      for (const { uid, k } of fixed) {
        const b = cv.box(uid), pin = d.from ? b.outs[k] : b.ins.get(k);
        if (pin) this.line(g, d.from ? { from: pin, to: end, flipFrom: b.flip, flipTo: box ? free : b.flip } : { from: end, to: pin, flipFrom: box ? free : b.flip, flipTo: b.flip });
      }
      if (at) dot(at, C.live, 5);
    }
  }

  private flowing(): Flow[] {
    const { compiled } = this.values;
    if (!this.scene || !compiled || !this.values.live) return [];
    if (this.flowsFor !== compiled) { this.flows = null; this.flowOf = new WeakMap(); }
    this.flowsFor = compiled;
    const { graph, wires } = this.scene, make = (w: Wire) => { const c = bend(w), cells = this.values.cells(graph, w.link), f: Flow = { c, box: around4(c), cells, path: null, run: this.runs.get(w.link) ?? { glows: [], sent: 0, seen: Math.max(...cells.map((x) => this.values.moved(x))) } }; this.runs.set(w.link, f.run); this.flowOf.set(w, f); return f; };
    return (this.flows ??= wires.map((w) => this.flowOf.get(w) ?? make(w)));
  }
  /** De cellen van de draden in beeld. */
  looking(): number[] {
    const [x0, y0] = this.world(0, 0), [x1, y1] = this.world(this.width, this.height);
    return this.flowing().flatMap((f) => (hits(f.box, x0, y0, x1, y1) ? f.cells : []));
  }
  /** Elke verandering van de waarde op een draad is een gloed, die een keer van uitgang naar ingang loopt, in TRAVEL ms, hoe lang de draad ook is.
   *  Er vertrekt er hoogstens elke EVERY ms een: wat er intussen nog verandert, wordt samen de volgende. */
  private drawFlow(g: Ctx, s: number, x0: number, y0: number, x1: number, y1: number) {
    const now = performance.now(), step = (now - this.flowed) / TRAVEL, busy: Flow[] = [];
    let count = 0;
    this.flowed = now;
    for (const f of this.flowing()) {
      const { run } = f, { glows } = run;
      let at = -Infinity;
      for (const cell of f.cells) at = Math.max(at, this.values.moved(cell));
      if (!hits(f.box, x0, y0, x1, y1)) { run.seen = at; glows.length = 0; continue; }
      for (let i = 0; i < glows.length; i++) glows[i] += step;
      while (glows[0] >= 1) glows.shift();
      if (at > run.seen && (!glows.length || glows.at(-1)! >= EVERY / TRAVEL)) {       // (de laatste is de jongste)
        run.seen = at;
        glows.push(0);
        run.sent++;
      }
      if (glows.length) busy.push(f);
      count += glows.length;
    }
    if (!count) return;
    let some = 1;
    while (count / some > GLOW_MAX) some *= 2;         // alleen elke tweede, vierde, ...
    const near = (this.boxes ??= new Nearby(this.scene!.boxes.map((b) => b.at))), stride = Math.max(1, Math.round(PIECE_MIN / (PIECE * s)));
    g.save();
    g.strokeStyle = C.glow;
    g.lineCap = "butt";
    for (const f of busy) {
      const { glows, sent } = f.run;
      glows.forEach((part, i) => {
        if ((sent - glows.length + i) % some) return;
        const path = (f.path ??= measure(f.c)), half = Math.min(90, 7 + path.length * 0.09), mid = part * (path.length + 2 * half) - half;       // hij komt uit de box en verdwijnt in de volgende
        if (path.near !== near) {
          path.near = near;
          path.open = path.pts.map(([x, y], j) => j > 0 && !near.covers((x + path.pts[j - 1][0]) / 2, (y + path.pts[j - 1][1]) / 2, 0));
        }
        shine(g, path, mid, half, stride);
      });
    }
    g.restore();
    this.redraw();
  }

  private drawWidget(g: Ctx, p: Part, letters: boolean) {
    const [at] = tagRect(p), [x, y, w, h] = at, v = p.level || p.widget === "meter" ? this.values.view(p.fid) : null;
    switch (p.widget) {
      case "slider": return p.stepped ? this.drawSteps(g, p, at) : this.drawSlider(g, p, at, v);
      case "knob": return this.drawKnob(g, p, at, v);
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
    return x === null ? 0 : placeOf(x, [lo, hi], shapeOf(p, p.spec));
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
  private drawKnob(g: Ctx, p: Part, [x, y, w, h]: Rect, v: number | null) {
    const cx = x + w / 2, cy = y + h / 2 + (p.grid ? 1 : 2), r = p.grid ? Math.min(w, h) / 2 - 4 : Math.max(6, Math.min(w - 10, h) / 2 - 3);
    const t = this.place(p, v), a0 = 0.75 * Math.PI, a = a0 + 1.5 * Math.PI * t;
    g.lineWidth = Math.max(2, r / 5);
    g.strokeStyle = C.track;
    g.beginPath(); g.arc(cx, cy, r, a0, a0 + 1.5 * Math.PI); g.stroke();
    g.strokeStyle = p.level ? C.live : C.on;
    if (t > 0) { g.beginPath(); g.arc(cx, cy, r, a0, a); g.stroke(); }
    g.strokeStyle = C.text;
    g.lineWidth = Math.max(1.3, r / 9);
    g.beginPath(); g.moveTo(cx, cy); g.lineTo(cx + (r - 2) * Math.cos(a), cy + (r - 2) * Math.sin(a)); g.stroke();
  }
  private drawNum(g: Ctx, p: Part, [, y, , h]: Rect, v: number | null) {
    const [tx, n] = numField(p), { typing, held, hover } = this, mine = typing === p, shown = p.level ? v : valueOf(p);
    const unit = mine || p.level ? 0 : (held ?? hover) === p ? this.hand.unit : 0, i = unit ? numDigit(shown!, unit, n) : -1;
    g.fillStyle = mine ? C.select : p.level ? C.live : C.text;
    g.fillText(mine ? `${this.cv.typing!.text}_`.slice(-n) : shown === null ? "-" : numText(shown, n), tx, y + h / 2 + 0.5);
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
  /** De waarde naast de bediening die je vasthoudt of die net veranderde. */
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
const close = (t: Tile) => { if (!t.g) (t.image as ImageBitmap).close(); };
/** De rechthoek om een bocht. */
const around4 = (c: Bend): Rect => { const xs = [c[0], c[2], c[4], c[6]], ys = [c[1], c[3], c[5], c[7]], x = Math.min(...xs), y = Math.min(...ys); return [x, y, Math.max(...xs) - x, Math.max(...ys) - y]; };
function measure(c: Bend): NonNullable<Flow["path"]> {
  const n = Math.max(6, Math.min(200, Math.ceil((Math.abs(c[6] - c[0]) + Math.abs(c[7] - c[1])) / PIECE))), pts = Array.from({ length: n + 1 }, (_, i) => along(c, i / n)), to = [0];
  for (let i = 1; i <= n; i++) to.push(to[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
  return { length: to[n], to, pts, near: null, open: [] };
}
/** De gloed van een draad: om `mid` heen, `half` naar beide kanten (langs de draad gemeten), in stappen van `stride` stukjes; waar een box over de
 *  draad ligt niet. */
function shine(g: Ctx, { to, pts, open, length }: NonNullable<Flow["path"]>, mid: number, half: number, stride: number) {
  if (mid + half <= 0 || mid - half >= length) return;
  let lo = 1, hi = to.length - 1;
  while (lo < hi) { const m = (lo + hi) >> 1; if (to[m] <= mid - half) lo = m + 1; else hi = m; }        // het eerste stukje dat in de gloed ligt
  for (const [width, alpha] of GLOW) {
    g.lineWidth = width;
    for (let i = lo - 1 - ((lo - 1) % stride); i < to.length - 1 && to[i] < mid + half; i += stride) {
      const j = Math.min(i + stride, to.length - 1), part = 1 - Math.abs((to[i] + to[j]) / 2 - mid) / half;
      if (part <= 0 || !open[i + 1] || !open[j]) continue;
      g.globalAlpha = alpha * Math.min(1, part / 0.75);
      g.beginPath();
      g.moveTo(...pts[i]);
      g.lineTo(...pts[j]);
      g.stroke();
    }
  }
}
