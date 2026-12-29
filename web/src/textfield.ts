/** Het tekstveld over een box, met de keuzelijst eronder. Tab maakt de box af (of neemt een keuze over), Enter geeft een nieuwe regel, Esc
 *  laat alles zoals het was; ergens anders klikken neemt de tekst over. */
import { suggestions, type Suggestion } from "./edit/boxes";
import { argDocs, channelChoices, LOOKUP, type Gpio } from "./core";
import { short } from "./tips";
import type { Canvas } from "./edit/mouse";
import { BOX_H, CHAR_W, fmtArg, FONT_PX, LINE_H, TEXT_PAD } from "./view/text";
import type { Renderer } from "./view/draw";

export class TextField {
  private open: Canvas["edit"] = null;
  private list: Suggestion[] = [];
  private pick = -1;                                   // de keuze met de pijltjes; -1: nog geen

  constructor(private area: HTMLTextAreaElement, private box: HTMLElement, private help: HTMLElement, private cv: Canvas, private r: Renderer, private done: (f: () => void) => void, private free: () => Gpio | null) {
    area.addEventListener("input", () => this.typed());
    area.addEventListener("keydown", (e) => this.key(e));
    document.addEventListener("selectionchange", () => { if (this.open) this.explain(); });
  }
  get text(): string { return this.area.value; }

  /** Houdt het veld gelijk met wat er bewerkt wordt. */
  sync() {
    const { edit } = this.cv, { area } = this;
    if (edit !== this.open) {
      this.open = edit;
      area.hidden = !edit;
      this.suggest([]);
      if (!edit) { this.help.hidden = true; return area.blur(); }
      area.value = edit.text;
      area.focus();
      area.select();
      this.explain();
    }
    this.place();
  }
  /** Over de box, met de vergroting van nu. */
  place() {
    if (!this.open) return;
    const { r, area, box, help } = this, { x, y, uid, at } = this.open, z = Math.max(r.z, 0.8), lines = area.value.split("\n"), [bw, bh] = at ? at.slice(2) : uid === null ? [0, 0] : this.cv.rect(uid).slice(2);
    const w = Math.max(bw, (Math.max(8, ...lines.map((l) => l.length)) + 1) * CHAR_W + 2 * TEXT_PAD), h = Math.max(Math.min(bh, 60), BOX_H + (lines.length - 1) * LINE_H), left = x * r.z + r.x, top = y * r.z + r.y + r.canvas.offsetTop;
    Object.assign(area.style, { left: `${left}px`, top: `${top}px`, width: `${w * z}px`, height: `${h * z}px`, fontSize: `${FONT_PX * z}px`, lineHeight: `${LINE_H * z}px`, padding: `${((BOX_H - LINE_H) / 2) * z}px ${TEXT_PAD * z}px` });
    for (const under of [box, help]) Object.assign(under.style, { left: `${Math.max(0, Math.min(left, innerWidth - under.offsetWidth - 6))}px`, top: `${top + h * z + 2}px` });
  }

  /** Onder het veld: de argumenten van de box, met uitleg bij dat waar de cursor staat. De keuzelijst gaat voor. */
  private explain() {
    const { help, area, open } = this, [, name = ""] = /^\s*([^\s(]+)/.exec(area.value) ?? [], spec = open && !open.port && !open.name ? LOOKUP.get(name.toLowerCase()) : undefined;
    help.hidden = !spec || this.list.length > 0;
    if (help.hidden) return;
    const args = argDocs(spec!), from = area.value.indexOf(name) + name.length, typed = area.value.slice(from, area.selectionStart), all = area.selectionStart !== area.selectionEnd;
    const nr = all || !typed ? -1 : typed.trimStart().startsWith("(") ? typed.split(",").length - 1 : typed.trimStart().split(/\s+/).length - 1, now = args[nr];
    const part = (tag: string, text: string) => { const e = document.createElement(tag); e.textContent = text; return e; };
    help.replaceChildren(part("b", name), ...args.flatMap((a, k) => [" ", part(k === nr ? "u" : "span", a.name + (a.value === undefined || a.value === null ? "" : `=${fmtArg(a.value)}`))]),
      `\n${now?.doc ? `${now.name}: ${now.doc}` : short(spec!.doc ?? "")}`);
    this.place();
  }

  private typed() {
    const t = this.area.value;
    const pins = [...this.cv.pinChoices(t, this.free()), ...channelChoices(t)].map(([text, doc]): Suggestion => [text, "", doc]);
    this.suggest(t.includes("\n") || this.open?.port || this.open?.name ? [] : pins.length ? pins : suggestions(t, [...new Set([...this.cv.patcherNames(), ...(this.cv.files?.names() ?? [])])].sort()));
    this.place();
  }
  private suggest(list: Suggestion[]) {
    this.list = list;
    this.pick = -1;
    this.box.hidden = !list.length;
    this.box.replaceChildren(...list.map(([name, args, doc], k) => {
      const row = document.createElement("div"), b = document.createElement("b"), i = document.createElement("i");
      b.textContent = name;
      i.textContent = short(doc);
      row.append(b, ` ${args} `, i);
      row.onpointerdown = (e) => { e.preventDefault(); this.accept(k); };
      return row;
    }));
    this.explain();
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
    else if (e.key === "Tab" || (e.key === "Enter" && (e.ctrlKey || this.open?.port || this.open?.name))) this.done(() => this.cv.commitEdit(this.area.value));
    else if (list.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) this.move(e.key === "ArrowDown" ? 1 : -1);
    else if (e.key === "Enter" && list.length && this.pick >= 0) this.accept(this.pick);
    else return;
    e.preventDefault();
  }
}
