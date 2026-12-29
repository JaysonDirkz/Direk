/** Het tekstveld over een box, met de keuzelijst eronder. Tab maakt de box af (of neemt een keuze over), Enter geeft een nieuwe regel, Esc
 *  laat alles zoals het was; ergens anders klikken neemt de tekst over. */
import { suggestions, type Suggestion } from "./edit/boxes";
import { channelChoices, type Gpio } from "./core";
import type { Canvas } from "./edit/mouse";
import { BOX_H, CHAR_W, FONT_PX, LINE_H, TEXT_PAD } from "./view/text";
import type { Renderer } from "./view/draw";

export class TextField {
  private open: Canvas["edit"] = null;
  private list: Suggestion[] = [];
  private pick = -1;                                   // de keuze met de pijltjes; -1: nog geen

  constructor(private area: HTMLTextAreaElement, private box: HTMLElement, private cv: Canvas, private r: Renderer, private done: (f: () => void) => void, private free: () => Gpio | null) {
    area.addEventListener("input", () => this.typed());
    area.addEventListener("keydown", (e) => this.key(e));
  }
  get text(): string { return this.area.value; }

  /** Houdt het veld gelijk met wat er bewerkt wordt. */
  sync() {
    const { edit } = this.cv, { area } = this;
    if (edit !== this.open) {
      this.open = edit;
      area.hidden = !edit;
      this.suggest([]);
      if (!edit) return area.blur();
      area.value = edit.text;
      area.focus();
      area.select();
    }
    this.place();
  }
  /** Over de box, met de vergroting van nu. */
  place() {
    if (!this.open) return;
    const { r, area, box } = this, { x, y, uid } = this.open, z = Math.max(r.z, 0.8), lines = area.value.split("\n"), [bw, bh] = uid === null ? [0, 0] : this.cv.rect(uid).slice(2);
    const w = Math.max(bw, (Math.max(8, ...lines.map((l) => l.length)) + 1) * CHAR_W + 2 * TEXT_PAD), h = Math.max(Math.min(bh, 60), BOX_H + (lines.length - 1) * LINE_H), left = x * r.z + r.x, top = y * r.z + r.y + r.canvas.offsetTop;
    Object.assign(area.style, { left: `${left}px`, top: `${top}px`, width: `${w * z}px`, height: `${h * z}px`, fontSize: `${FONT_PX * z}px`, lineHeight: `${LINE_H * z}px`, padding: `${((BOX_H - LINE_H) / 2) * z}px ${TEXT_PAD * z}px` });
    Object.assign(box.style, { left: `${left}px`, top: `${top + h * z + 2}px` });
  }

  private typed() {
    const t = this.area.value;
    const pins = [...this.cv.pinChoices(t, this.free()), ...channelChoices(t)].map(([text, doc]): Suggestion => [text, "", doc]);
    this.suggest(t.includes("\n") || this.open?.port ? [] : pins.length ? pins : suggestions(t, [...new Set([...this.cv.patcherNames(), ...(this.cv.files?.names() ?? [])])].sort()));
    this.place();
  }
  private suggest(list: Suggestion[]) {
    this.list = list;
    this.pick = -1;
    this.box.hidden = !list.length;
    this.box.replaceChildren(...list.map(([name, args, doc], k) => {
      const row = document.createElement("div"), b = document.createElement("b"), i = document.createElement("i");
      b.textContent = name;
      i.textContent = doc;
      row.append(b, ` ${args} `, i);
      row.onpointerdown = (e) => { e.preventDefault(); this.accept(k); };
      return row;
    }));
  }
  private accept(k: number) {
    const [name, args] = this.list[k];
    this.area.value = args ? `${name} ` : name;
    this.area.focus();
    if (args) this.typed(); else this.suggest([]);     // na de naam van een GPIO-node: zijn pinnen
    this.place();
  }
  private move(by: number) {
    this.pick = Math.max(0, Math.min(this.list.length - 1, this.pick + by));
    [...this.box.children].forEach((c, k) => c.classList.toggle("nu", k === this.pick));
    this.box.children[this.pick]?.scrollIntoView({ block: "nearest" });
  }
  private key(e: KeyboardEvent) {
    e.stopPropagation();
    const { list } = this, exact = list.length > 0 && this.pick < 0 && list[0][0] === this.area.value.trim();       // de naam staat er al
    if (e.key === "Escape") this.done(() => this.cv.cancelEdit());
    else if (e.key === "Tab" && list.length && !exact) this.accept(Math.max(0, this.pick));
    else if (e.key === "Tab" || (e.key === "Enter" && (e.ctrlKey || this.open?.port))) this.done(() => this.cv.commitEdit(this.area.value));
    else if (list.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) this.move(e.key === "ArrowDown" ? 1 : -1);
    else if (e.key === "Enter" && list.length && this.pick >= 0) this.accept(this.pick);
    else return;
    e.preventDefault();
  }
}
