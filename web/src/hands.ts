/** Bedienen met de muis en het toetsenbord: schuiven, draaien, drukken, een getal typen, en door de patch bewegen. */
import { stateIndex, type GNode } from "./core";
import type { Hand, Renderer } from "./view/draw";
import { limitsOf, numField, opens, tagRect, valueOf, type Box, type Part, type Scene } from "./view/layout";
import { CHAR_W, numUnit } from "./view/text";

const KNOB_PX = 150, NUM_PX = 2;                       // knob: zoveel pixels slepen is het hele bereik; getalbox: een stap van het cijfer

export interface Actions {
  scene(): Scene | null;
  set(n: GNode, v: number, grid: GNode | null, cell: number): void;
  click(n: GNode, grid: GNode | null, cell: number): void;
  hold(p: Part | null): void;
  open(b: Box): void;
  leave(): void;
  redraw(): void;
}
type Drag = { kind: "pan"; dx: number; dy: number } | { kind: "slider" | "press"; p: Part } | { kind: "value"; p: Part; unit: number; y0: number; v0: number; fine: boolean };

export class Hands {
  private drag: Drag | null = null;

  constructor(private r: Renderer, private hand: Hand, private act: Actions) {
    const c = r.canvas;
    c.addEventListener("pointerdown", (e) => this.down(e));
    c.addEventListener("pointermove", (e) => this.move(e));
    c.addEventListener("pointerup", () => this.up());
    c.addEventListener("pointercancel", () => this.up());
    c.addEventListener("lostpointercapture", () => this.up());
    c.addEventListener("dblclick", (e) => this.double(e));
    c.addEventListener("contextmenu", (e) => e.preventDefault());
    c.addEventListener("wheel", (e) => this.wheel(e), { passive: false });
    addEventListener("blur", () => this.up());
    addEventListener("pagehide", () => this.up());
    addEventListener("keydown", (e) => this.key(e));
  }

  /** De bovenste box onder de muis, en de bediening daarin. */
  private at(e: MouseEvent): { box: Box; part: Part | null } | null {
    const [x, y] = this.r.world(e.offsetX, e.offsetY), inside = (p: Part) => x >= p.at[0] && y >= p.at[1] && x <= p.at[0] + p.at[2] && y <= p.at[1] + p.at[3];
    const box = this.act.scene()?.boxes.findLast(inside);
    if (!box) return null;
    const part = box.widget ? box : box.items.findLast((p) => p.widget && inside(p)) ?? null, usable = part && !part.level && part.widget !== "meter";
    if (!usable) return { box, part: null };
    const [, sy, , sh] = tagRect(part)[0];
    return { box, part: part.widget === "num" || y <= sy + sh ? part : null };       // (niet op het label van MIDI-learn)
  }

  private set(p: Part, v: number, touch = true) { this.act.set(p.n, v, touch && p.grid ? p.grid.n : null, p.cell); }

  private down(e: PointerEvent) {
    this.up();
    this.hand.typing = null;
    const hit = e.button === 0 ? this.at(e) : null, p = hit?.part;
    this.r.canvas.setPointerCapture(e.pointerId);
    this.hand.focus = p?.widget === "num" ? p : null;
    if (!p) this.drag = { kind: "pan", dx: e.offsetX - this.r.x, dy: e.offsetY - this.r.y };
    else if (p.widget === "toggle") this.set(p, valueOf(p) ? 0 : 1);
    else if (p.widget === "trigger") this.act.click(p.n, p.grid?.n ?? null, p.cell);
    else {
      this.act.hold(p);
      if (p.widget === "momentary") {
        this.drag = { kind: "press", p };
        this.set(p, 1);
      } else if (p.widget === "slider") {
        this.drag = { kind: "slider", p };
        this.slide(p, e);
      } else this.drag = { kind: "value", p, unit: p.widget === "num" ? this.unitAt(p, e) : 0, y0: e.offsetY, v0: valueOf(p), fine: e.shiftKey };
    }
    this.act.redraw();
  }

  /** De stap van het cijfer van een getalbox onder de muis. */
  private unitAt(p: Part, e: MouseEvent): number {
    const [x, n] = numField(p);
    return numUnit(valueOf(p), Math.floor((this.r.world(e.offsetX, 0)[0] - x) / CHAR_W), n);
  }

  /** Een schuif volgt de muis langs zijn lengte. */
  private slide(p: Part, e: MouseEvent) {
    const [x, y, w, h] = tagRect(p)[0], [mx, my] = this.r.world(e.offsetX, e.offsetY), t = w > h ? (mx - x) / w : (y + h - my) / h, [lo, hi] = limitsOf(p)!;
    this.set(p, p.stepped ? stateIndex(t * (hi + 1), hi + 1) : lo + (hi - lo) * Math.max(0, Math.min(1, t)));
  }

  /** Omhoog slepen is meer; met Shift tien keer zo fijn. Wisselen van Shift gaat verder vanaf de stand van nu. */
  private turn(d: Drag & { kind: "value" }, e: MouseEvent) {
    if (e.shiftKey !== d.fine) Object.assign(d, { fine: e.shiftKey, y0: e.offsetY, v0: valueOf(d.p) });
    const lims = limitsOf(d.p), fine = d.fine ? 0.1 : 1, up = d.y0 - e.offsetY;
    let v = d.unit ? Number((d.v0 + Math.trunc(up / NUM_PX) * d.unit * fine).toFixed(12)) : d.v0 + (up * (lims![1] - lims![0])) / KNOB_PX * fine;
    if (lims) v = clamp(v, lims);
    this.set(d.p, v);
  }

  private move(e: PointerEvent) {
    const d = this.drag;
    if (!d) return this.point(e);
    if (d.kind === "pan") {
      this.r.x = e.offsetX - d.dx;
      this.r.y = e.offsetY - d.dy;
    } else if (d.kind === "slider") this.slide(d.p, e);
    else if (d.kind === "value") this.turn(d, e);
    this.act.redraw();
  }

  /** De muis boven iets: de aanwijzer, en in een getalbox het cijfer dat je zou pakken. */
  private point(e: MouseEvent) {
    const hit = this.at(e), p = hit?.part, was = this.hand.hover;
    this.r.canvas.style.cursor = p ? (p.widget === "knob" || p.widget === "num" ? "ns-resize" : "pointer") : hit && opens(hit.box.n) ? "zoom-in" : "";
    this.hand.hover = p?.widget === "num" ? { p, unit: this.unitAt(p, e) } : null;
    if (was?.p !== this.hand.hover?.p || was?.unit !== this.hand.hover?.unit) this.act.redraw();
  }

  private up() {
    const d = this.drag;
    this.drag = null;
    if (d?.kind === "press") this.set(d.p, 0, false);  // (in een matrix blijft gekozen wat er gekozen is)
    if (d && d.kind !== "pan") this.act.hold(null);
    if (d) this.act.redraw();
  }

  private double(e: MouseEvent) {
    const hit = this.at(e);
    if (hit && !hit.part && opens(hit.box.n)) this.act.open(hit.box);
  }

  private wheel(e: WheelEvent) {
    e.preventDefault();
    if (this.drag?.kind === "pan") return;
    this.r.zoom(Math.exp((-e.deltaY * (e.deltaMode === 1 ? 30 : 1)) / 600), e.offsetX, e.offsetY);
    this.act.redraw();
  }

  /** Een getal typen in de getalbox waar je op klikte: Enter neemt het over, Esc niet. Esc zonder typen gaat een subpatch terug. */
  private key(e: KeyboardEvent) {
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    const h = this.hand, t = h.typing;
    if (/^[0-9.-]$/.test(e.key) && (t || h.focus)) {
      const text = t?.text ?? "";
      if (!(e.key === "-" && text) && !(e.key === "." && text.includes(".")) && text.length < 16) h.typing = { p: h.focus!, text: text + e.key };
    } else if (t && e.key === "Backspace") t.text = t.text.slice(0, -1);
    else if (t && e.key === "Enter") {
      const v = Number(t.text || "x"), lims = limitsOf(t.p);
      h.typing = null;
      if (Number.isFinite(v)) this.set(t.p, lims ? clamp(v, lims) : v);
    } else if (e.key === "Escape") {
      h.typing = null;
      if (!t) this.act.leave();
    } else return;
    e.preventDefault();
    this.act.redraw();
  }
}
const clamp = (v: number, [a, b]: [number, number]) => Math.max(Math.min(a, b), Math.min(Math.max(a, b), v));
