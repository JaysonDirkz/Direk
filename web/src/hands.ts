/** Muis en toetsenbord: geeft door aan het canvas (edit/), en beweegt zelf door de patch. Links bewerkt en bedient, het wiel zoomt, slepen met
 *  de middelste of rechter knop schuift, rechtsklikken opent het menu. */
import type { AlignMode } from "./edit/change";
import type { Canvas, Keys } from "./edit/mouse";
import { opens } from "./view/layout";
import type { Hand, Renderer } from "./view/draw";

const DOUBLE_MS = 400, SLOP = 5, NUDGE = 10;
const ALIGN_KEYS: Record<string, AlignMode> = { ArrowLeft: "links", ArrowRight: "rechts", ArrowUp: "boven", ArrowDown: "onder", KeyH: "midden horizontaal", KeyV: "midden verticaal" };
const ARROWS: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };

export interface Actions {
  /** Voert een bewerking uit en werkt daarna het scherm en de Daisy bij. */
  run(f: () => unknown): void;
  /** Een keuze uit een menu. */
  choose(what: string): void;
  menu(items: string[], e: MouseEvent): void;
  finish(): void;                                      // het tekstveld sluiten; geldige tekst geldt
  redraw(): void;
  /** Esc: stopt wat er loopt (MIDI-learn). False: er liep niets. */
  stop(): boolean;
}

export class Hands {
  private pan: { x: number; y: number; dx: number; dy: number; right: boolean; moved: boolean } | null = null;
  private last = { t: 0, x: 0, y: 0 };
  private left = false;

  constructor(private r: Renderer, private cv: Canvas, private hand: Hand, private act: Actions) {
    const c = r.canvas;
    c.addEventListener("pointerdown", (e) => this.down(e));
    c.addEventListener("pointermove", (e) => this.move(e));
    c.addEventListener("pointerup", (e) => this.up(e));
    c.addEventListener("pointercancel", () => this.release());
    c.addEventListener("lostpointercapture", (e) => {  // de browser laat hem soms los terwijl de knop nog ingedrukt is
      if (e.buttons && (this.left || this.pan)) c.setPointerCapture(e.pointerId);
      else this.release();
    });
    c.addEventListener("pointerleave", () => { hand.mouse = hand.hover = null; act.redraw(); });
    c.addEventListener("contextmenu", (e) => e.preventDefault());
    c.addEventListener("wheel", (e) => this.wheel(e), { passive: false });
    addEventListener("blur", () => this.release());
    addEventListener("pagehide", () => this.release());
    for (const kind of ["pointerdown", "pointermove", "pointerup"] as const) addEventListener(kind, (e) => { if (e.button >= 0) this.middle = e.button === 1; }, true);
    addEventListener("keydown", () => { this.middle = false; }, true);
    addEventListener("keydown", (e) => this.key(e));
    addEventListener("keyup", (e) => this.shift(e));
  }

  /** De laatst gebruikte knop is de middelste. Op Linux plakt Chrome daarmee, nadat de pagina het loslaten verwerkt heeft; die plak telt niet. */
  middle = false;

  private at(e: MouseEvent): [number, number] { return this.r.world(e.offsetX, e.offsetY); }
  private keys(e: MouseEvent | KeyboardEvent): Keys { return (this.hand.keys = { shift: e.shiftKey, alt: e.altKey, ctrl: e.ctrlKey || e.metaKey }); }

  private down(e: PointerEvent) {
    e.preventDefault();                                // (Chrome gaat bij de middelste knop anders zelf schuiven)
    this.r.canvas.setPointerCapture(e.pointerId);
    this.act.finish();
    if (e.button) {
      if (this.left) return;
      this.pan = { x: e.offsetX, y: e.offsetY, dx: e.offsetX - this.r.x, dy: e.offsetY - this.r.y, right: e.button === 2, moved: false };
      return;
    }
    if (this.pan) return;
    const { last } = this, double = e.timeStamp - last.t < DOUBLE_MS && Math.hypot(e.offsetX - last.x, e.offsetY - last.y) < SLOP;
    this.last = { t: double ? 0 : e.timeStamp, x: e.offsetX, y: e.offsetY };
    this.left = true;
    this.hand.mouse = this.at(e);
    this.act.run(() => {
      this.cv.mouseDown(...this.at(e), { ...this.keys(e), double });
      this.point();
      const d = this.cv.drag;
      if (d?.k === "value") this.hand.unit = d.unit;
    });
  }

  private move(e: PointerEvent) {
    const { pan, hand } = this;
    hand.mouse = this.at(e);
    if (pan) {
      if (Math.hypot(e.offsetX - pan.x, e.offsetY - pan.y) > SLOP) pan.moved = true;
      if (!pan.moved) return;
      this.r.x = e.offsetX - pan.dx;
      this.r.y = e.offsetY - pan.dy;
      return this.act.redraw();
    }
    const keys = this.keys(e);
    this.cv.zoom = this.r.z;
    if (this.left && Math.hypot(e.offsetX - this.last.x, e.offsetY - this.last.y) >= SLOP) this.last.t = 0;       // gesleept: geen halve dubbelklik
    if (this.cv.drag) this.act.run(() => this.cv.mouseMove(...this.at(e), keys));
    else this.point();
  }
  /** Shift indrukken of loslaten telt ook als de muis stilstaat. */
  private shift(e: KeyboardEvent) {
    if (e.key !== "Shift" && e.key !== "Alt") return;
    const keys = this.keys(e), { mouse } = this.hand;
    if (e.key === "Alt" && this.cv.drag) e.preventDefault();           // (anders springt de focus naar het menu van de browser)
    if (this.cv.drag?.k === "move" && mouse) this.act.run(() => this.cv.mouseMove(...mouse, keys));
  }

  /** De muis boven iets: de aanwijzer, en in een getalbox het cijfer dat je zou pakken. */
  private point() {
    const { hand, cv } = this, { mouse } = hand, h = mouse && !cv.edit ? cv.hit(...mouse) : null, num = h?.k === "value" && h.p.widget === "num" ? h.p : null, ctrl = !!hand.keys.ctrl;
    hand.hover = h;
    hand.unit = num ? cv.unitAt(num, mouse![0]) : 0;
    const box = h?.k === "box" ? cv.box(h.uid) : null, resize = h?.k === "resize" ? (h.w && h.h ? "nwse-resize" : h.w ? "ew-resize" : "ns-resize") : "";
    this.r.canvas.style.cursor = resize || (h?.k === "value" ? "ns-resize" : h?.k === "slider" || h?.k === "press" ? "pointer" : h?.k === "inlet" || h?.k === "outlet" ? "crosshair" : box && ctrl && opens(box.n) ? (cv.spotAt(box.uid, ...mouse!) === null ? "zoom-in" : "move") : box ? "move" : "");
    this.act.redraw();
  }

  private up(e: PointerEvent) {
    const { pan } = this;
    if (pan) {
      this.pan = null;
      if (!pan.right || pan.moved) return;
      if (this.cv.hanging) return this.act.run(() => this.cv.cancelWire());
      return this.act.run(() => this.act.menu(this.cv.menuAt(...this.at(e)), e));
    }
    if (!this.left || e.button) return;
    this.left = false;
    this.act.run(() => {
      this.cv.mouseUp(...this.at(e), this.keys(e).shift);
      this.point();
    });
  }
  /** De muis is weg zonder dat we het loslaten zagen. */
  private release() {
    this.pan = null;
    if (!this.left) return;
    this.left = false;
    const { mouse } = this.hand;
    if (this.cv.drag) this.act.run(() => this.cv.mouseUp(...(mouse ?? [0, 0])));
  }

  private wheel(e: WheelEvent) {
    e.preventDefault();
    if (this.pan) return;
    this.r.zoom(Math.exp((-e.deltaY * (e.deltaMode === 1 ? 30 : 1)) / 600), e.offsetX, e.offsetY);
    this.act.redraw();
  }

  private key(e: KeyboardEvent) {
    this.shift(e);
    const { target } = e;
    if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return;
    const f = this.action(e);
    if (!f) return;
    e.preventDefault();
    this.act.run(f);
  }
  /** Wat een toets doet, of null. Ctrl+C, X en V komen als gebeurtenis van het klembord. */
  private action(e: KeyboardEvent): (() => unknown) | null {
    const { cv, act } = this, { key, code, shiftKey: shift, altKey: alt } = e, ctrl = e.ctrlKey || e.metaKey, choose = (what: string) => () => act.choose(what);
    if (cv.hanging) return key === "Escape" ? () => cv.cancelWire() : null;
    if (cv.typing) {
      if (key === "Escape") return () => cv.typeDone(false);
      if (key === "Enter") return () => cv.typeDone(true);
      if (key === "Backspace") return () => { cv.typing!.text = cv.typing!.text.slice(0, -1); };
    }
    if (!ctrl && !alt && !shift && /^[0-9.-]$/.test(key) && cv.typeNum(key)) return () => {};
    if (cv.typing || cv.drag) return null;
    if (ctrl) return alt ? null : { KeyZ: choose(shift ? "redo" : "undo"), KeyY: choose("redo"), KeyE: choose(shift ? "encapsulate_if" : "encapsulate"), KeyA: choose("all"), KeyS: choose(shift ? "file_as" : "file_save"), KeyO: choose("file_open") }[code] ?? null;
    if (alt) {
      const mode = ALIGN_KEYS[code];
      if (!mode || (shift && !mode.startsWith("midden"))) return null;
      return choose(`align:${shift ? mode.replace("midden", "verdeel") : mode}`);
    }
    if (ARROWS[key] && cv.sel.size) return () => cv.nudge(ARROWS[key][0] * (shift ? NUDGE : 1), ARROWS[key][1] * (shift ? NUDGE : 1));
    if (shift) return code === "KeyL" ? choose("unlearn") : null;
    switch (key.length === 1 ? key.toLowerCase() : key) {
      case "n": return choose("new");
      case "Enter": case "F2": return choose("rename");
      case "Delete": return choose("delete");
      case "Backspace": return cv.sel.size || cv.selLinks.size ? null : () => cv.leave();
      case "t": return choose("flip");
      case "r": return choose("cycle");
      case "b": return choose("block");
      case "u": return choose("move_out");
      case "f": return choose("fit");
      case "l": return choose("learn");
      case "m": return choose("show_midi");
      case "F1": return choose("help");
      case "Escape": return this.act.stop() ? () => {} : () => {                    // eerst de selectie opheffen, dan een module terug
        if (!cv.sel.size && !cv.selLinks.size) return cv.leave();
        cv.sel = new Set();
        for (const l of [...cv.selLinks]) cv.selLinks.delete(l);
        return true;
      };
      default: return null;
    }
  }
}
