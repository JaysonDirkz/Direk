/** De vensters over de patch: instellingen van de Daisy, de meldingen en de hulp. */
import type { Pick } from "./pc/port";
import { argNames, BANK, BOARD, BOARDS, IF, LOOKUP_NODE, SPEC, SYSEX_TEXT, type Spec } from "./core";
import { DEFAULTS, type Session, type Settings } from "./session";

const BLOCKS = [8, 16, 24, 32, 48, 64, 96, 128], USB: [number, number][] = [[0, 0], [8, 0], [6, 2], [4, 4], [2, 6], [0, 8]];
const OVERLOAD = ["keep computing, with crackles", "silence"], LOG_MAX = 300;
type Item = Node | string;
export function el<K extends keyof HTMLElementTagNameMap>(tag: K, props: Partial<HTMLElementTagNameMap[K]> = {}, ...kids: Item[]): HTMLElementTagNameMap[K] {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids);
  return e;
}
export const usbText = (i: number, o: number): string => (i + o ? `${i} in, ${o} out` : "off");

/** De USB-indeling met plaats voor deze aantallen kanalen, zo gelijk mogelijk verdeeld; past het niet samen, dan 4 en 4. */
export const usbFor = (i: number, o: number): [number, number] => USB.slice(1).filter(([a, b]) => a >= i && b >= o).sort((x, y) => Math.abs(x[0] - x[1]) - Math.abs(y[0] - y[1]))[0] ?? [4, 4];

/** Er staat een venster of menu tegelijk open. */
export function closePanels() { for (const p of document.querySelectorAll<HTMLElement>(".venster")) p.hidden = true; }

/** Een venster blijft open terwijl je verder werkt (een menu niet): het gaat dicht met Esc, zijn kruisje of nog een klik op de knop `from`, die
 *  zolang ingedrukt blijft. */
export class Panel {
  constructor(protected box: HTMLElement, title: string, from: HTMLElement | null, private onOpen: () => void) {
    box.append(el("div", { className: "titel" }, title, el("button", { className: "dicht", title: "close (Esc)", textContent: "\u00d7", onclick: () => this.close() })));
    if (from) new MutationObserver(() => from.classList.toggle("open", this.open)).observe(box, { attributeFilter: ["hidden"] });
    addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || box.hidden) return;
      e.stopImmediatePropagation();
      this.close();
    }, true);
  }
  get open(): boolean { return !this.box.hidden; }
  close() { this.box.hidden = true; }
  toggle() {
    if (this.open) return this.close();
    closePanels();
    this.box.hidden = false;
    this.onOpen();
  }
}

/** De apparaten van deze computer, als de patch daar speelt (pc/port.ts). */
export interface Computer { can: boolean; on(): boolean; options(what: Pick): [string, string][]; value(what: Pick): string; set(what: Pick, v: string): void }

/** Instellingen: die van de patch (bord, samplerate, blok, USB, hoe vaak waarden komen) en die van de Daisy. */
export class DaisyPanel extends Panel {
  private rows: (() => void)[] = [];

  constructor(box: HTMLElement, from: HTMLElement, private session: Session, pickBoard: (id: string) => void, onAutosave: (on: boolean) => void, versions: [label: string, title: string, text: () => string, install: () => HTMLElement, connect?: { parts: HTMLElement[]; can: () => boolean }][], computer: Computer, more: Node[] = []) {
    super(box, "Device", from, () => this.update());
    const now = () => ({ ...DEFAULTS, ...session.settings }), head = (t: string) => box.append(el("h3", { textContent: t }));
    const sorted = (all: number[]) => [...new Set(all)].sort((a, b) => a - b);
    head("This patch");
    this.select("Choose target", "what this patch is for: it determines the audio channels and pins. In app plays at once; choosing another board than the connected one disconnects it",
      () => Object.values({ ...BOARDS, [BOARD.id]: BOARD }).filter((b) => b.id !== "pc" || b === BOARD || computer.can).map((b) => [b.id, b.name]), () => BOARD.id, pickBoard);
    this.select("Sample rate", "the audio stops for a moment; a higher sample rate costs proportionally more cpu", () => {
      const r = session.can?.rates ?? BOARD.audio.rates; // (wat er al staat blijft te zien, ook als dit bord het niet kan)
      return sorted([...r, now().samplerate]).map((v) => [String(v), `${v / 1000} kHz`]);
    }, () => String(now().samplerate), (v) => session.set({ samplerate: Number(v) }));
    this.select("Block size", "a short block gives less latency, but costs more cpu", () => {
      const [lo, hi] = session.can?.blocks ?? BOARD.audio.blocks;
      return sorted([...(session.can && !session.can.rates.length ? [] : BLOCKS.filter((b) => b >= lo && b <= hi)), now().blocksize]).map((v) => [String(v), `${v} samples`]);
    }, () => String(now().blocksize), (v) => session.set({ blocksize: Number(v) }));
    const usb = this.select("USB audio", "the Daisy as an audio interface for the computer; it disconnects for a moment when you change this", () => {
      const s = now(), some = (session.can ? session.can.flags & 16 : BOARD.features.includes("usb_audio")) ? USB : [[0, 0]];
      const all = some.some(([i, o]) => i === s.usb_in && o === s.usb_out) ? some : [...some, [s.usb_in, s.usb_out]];
      return all.map(([i, o]) => [`${i} ${o}`, usbText(i, o)]);
    }, () => `${now().usb_in} ${now().usb_out}`, (v) => { const [usb_in, usb_out] = v.split(" ").map(Number); session.set({ usb_in, usb_out }); });
    const hz = el("input", { type: "number", min: "1", max: "100", step: "1" });
    hz.onchange = () => session.set({ update_hz: Math.max(1, Math.min(100, Math.round(Number(hz.value) || DEFAULTS.update_hz))) });
    this.row("Values per second", "how often the device sends the values of meters and number boxes", hz, () => { if (document.activeElement !== hz) hz.value = String(now().update_hz); });
    this.check("Cpu per box", "how many percent of a block each box costs, shown above the box; measured by sampling, so it varies a little", () => session.profiling, (on) => session.setProfile(on));
    const device = box.childElementCount;
    head("On the device");
    this.select("When it is too heavy", "what the audio does when a block takes longer to compute than it lasts", () => [...(session.overload === null ? [["", "?"] as [string, string]] : []), ...OVERLOAD.map((t, k): [string, string] => [String(k), t])],
      () => String(session.overload ?? ""), (v) => { if (v) session.setOverload(Number(v)); });
    this.check("Save automatically", "saves the patch on the device when nothing changes for 10 seconds", () => session.autosave, (on) => { session.autosave = on; onAutosave(on); });
    const save = el("button", { textContent: "Save now", id: "bewaar", onclick: () => void session.save() });
    this.rows.push(() => { save.disabled = !session.live || !session.keeps || session.isSaving; });
    box.append(save);
    const own = box.childElementCount, only = [usb, ...([...box.children].slice(device) as HTMLElement[])];      // zegt alleen iets van een echt bord
    head("In the app");
    for (const [what, label, title] of [["audioIn", "Audio in", "the sound for audio.in; the browser asks for permission when a patch uses it"], ["audioOut", "Audio out", "where audio.out goes"],
      ["midiIn", "MIDI in", "the browser asks for permission when a patch uses MIDI"], ["midiOut", "MIDI out", "where the MIDI of the patch goes"]] as [Pick, string, string][]) {
      this.select(label, title, () => {                // een gekozen apparaat dat er nu niet is blijft gekozen
        const all = computer.options(what), v = computer.value(what);
        return all.some(([id]) => id === v) ? all : [...all, [v, v ? "not connected" : "default"]];
      }, () => computer.value(what), (v) => computer.set(what, v));
    }
    const pcRows = [...box.children].slice(own) as HTMLElement[];
    this.rows.push(() => { for (const r of pcRows) r.hidden = !computer.on(); for (const r of only) r.hidden = computer.on(); });
    head("Versions");
    for (const [label, title, text, install, connect] of versions) {            // is er een nieuwere, dan staat hier dezelfde knop als in de balk
      const said = el("span"), bar = install(), b = el("button", { textContent: bar.textContent!, title: bar.title, onclick: () => bar.click() }), both = el("span", { className: "versie" });
      both.append(said, ...(connect?.parts ?? []), b);
      const line = this.row(label, title, both, () => { said.textContent = text(); b.hidden = bar.hidden; for (const x of connect?.parts ?? []) x.hidden = !connect!.can(); });
      if (label === "Firmware") only.push(line);
    }
    box.append(...more);
    only.push(...(more as HTMLElement[]));
  }
  private row(label: string, title: string, input: HTMLElement, update: () => void): HTMLElement {
    const line = el("label", { title }, label, input);
    this.box.append(line);
    this.rows.push(update);
    return line;
  }
  private select(label: string, title: string, options: () => [string, string][], value: () => string, set: (v: string) => void): HTMLElement {
    const s = el("select");
    let shown = "";
    s.onchange = () => { set(s.value); this.update(); };
    return this.row(label, title, s, () => {
      const all = options(), key = JSON.stringify(all);
      if (key !== shown) s.replaceChildren(...all.map(([v, text]) => el("option", { value: v, textContent: text })));
      shown = key;
      s.value = value();
    });
  }
  private check(label: string, title: string, value: () => boolean, set: (on: boolean) => void) {
    const c = el("input", { type: "checkbox" });
    c.onchange = () => { set(c.checked); this.update(); };
    this.row(label, title, c, () => { c.checked = value(); });
  }
  update() { if (this.open) for (const f of this.rows) f(); }
}

/** De laatste meldingen, de nieuwste bovenaan. */
export class Log extends Panel {
  private all: { time: Date; text: string; bad: boolean }[] = [];
  private list = el("div", { className: "lijst" });
  private unseen = 0;
  constructor(box: HTMLElement, private count: HTMLElement) {
    super(box, "Messages", null, () => { this.unseen = 0; this.show(); });
    box.append(el("button", { textContent: "Clear", onclick: () => { this.all = []; this.unseen = 0; this.show(); } }), this.list);
  }
  add(text: string, bad: boolean) {
    if (text === this.all.at(-1)?.text) return;
    this.all.push({ time: new Date(), text, bad });
    if (this.all.length > LOG_MAX) this.all.shift();
    if (bad && !this.open) this.unseen++;
    this.show();
  }
  private show() {
    this.count.textContent = this.unseen ? String(this.unseen) : "";
    this.count.hidden = !this.unseen;
    if (this.open) this.list.replaceChildren(...this.all.map((m) => el("div", { className: m.bad ? "fout" : "" }, `${m.time.toLocaleTimeString("en-GB")}  ${m.text}`)).reverse());
  }
}

const KEYS: [string, string][] = [
  ["N", "new box at the mouse; with a wire selected it goes in the middle of that wire"],
  ["double-click, Enter, F2", "edit the text of a box, e.g. clip 0 1. Tab completes it, Enter gives a new line, Esc leaves it as it was"],
  ["make a wire", "drag from an output to an input (or the other way round), or click, move and click. Alt+drag on an input picks up the wire that is there"],
  ["drag a wire end", "a selected wire has handles; with more wires selected, that end of all of them moves along"],
  ["drag on an empty spot", "selects the boxes the frame touches, or the wires if it only touches wires; Alt: always the wires, Shift: add"],
  ["Shift+drag a box", "the box lets go of its wires and the wire continues; dropping it on a wire puts it in"],
  ["Alt+drag a box", "drag a copy"],
  ["Ctrl+C, X, V", "copy, cut and paste, also to another editor"],
  ["Ctrl+Z, Ctrl+Y", "undo and redo"],
  ["Ctrl+A, Delete", "select all; delete the selection"],
  ["Ctrl+E", "put the selection in a new module. Ctrl+click opens it; the Back button, Esc without a selection or Backspace goes back"],
  ["drag a box onto a module", "puts it inside; all wires stay connected. Also works with an if or loop"],
  ["U", "takes the selection out of the module you are in, also with all wires"],
  ["double-click a connection of a module", "names that input or output"],
  ["name at the end", "slider 0 1 volume, audio.in 2 guitar, midi.cc 1 74 filter: controls, inputs and outputs can have their own name. Or right-click: Name"],
  ["slider and knob", "after the range a curve and a step size: knob 20 20000 3 is finer at the low end, slider 0 10 1 0.5 moves in steps of 0.5"],
  ["Ctrl+Shift+E", "put the selection in an if: it only runs while its first input is not 0"],
  ["arrows", "move the selection; with Shift 10 steps"],
  ["Alt+arrows, Alt+H, Alt+V", "align; with Shift+Alt+H or V distribute evenly"],
  ["T", "inputs on the left and outputs on the right, or top and bottom again"],
  ["R", "force the rate: automatic, per block (b), per sample (s)"],
  ["B", "block delay on a wire: a loop through it runs per block, much faster than per sample"],
  ["knob, num", "drag up for more, Shift is finer. On a number, the digit under the mouse sets the step; you can also type it, Enter sets it"],
  ["slider, toggle, trigger, momentary", "click or drag to operate; at the left edge (or with Ctrl) you drag the box"],
  ["controls in a module", "are also in the box of the module and work there. Dragging with Ctrl moves one in that box; double-click edits its text (name, range), for every module with that name"],
  ["drag the edge of a box", "wider, narrower or taller; aligns with other boxes"],
  ["L", "MIDI learn for the selection, one by one: what blinks is waiting for a message. L again or Esc stops; Shift+L removes it"],
  ["M", "show on the controls which MIDI message they are bound to (CC74 k1), or not; the purple colour stays"],
  ["wheel, middle or right button", "zoom; move the patch"],
  ["F", "zoom to fit"],
  ["Ctrl+S, Ctrl+Shift+S, Ctrl+O", "save, save as project, open. You can also drag a file or project folder onto the page"],
  ["F1", "this help"],
];
/** Uitleg van de bediening, en alle nodes met een zoekveld. */
export class Help extends Panel {
  private find = el("input", { placeholder: "search for a node or word", oninput: () => this.fill() });
  private list = el("div");
  constructor(box: HTMLElement, from: HTMLElement, private off: (s: Spec) => boolean) {
    super(box, "Help", from, () => { this.fill(); this.find.focus(); });
    box.append(el("h3", { textContent: "Nodes" }), this.find, el("div", { className: "lijst" }, this.list, el("h3", { textContent: "Controls" }), ...KEYS.map(([k, v]) => el("div", {}, el("b", { textContent: k }), ` ${v}`))));
  }
  private fill() {
    const q = this.find.value.trim().toLowerCase(), specs = [...SPEC.nodes.filter((s) => !s.internal), IF, LOOKUP_NODE, BANK, SYSEX_TEXT];
    this.list.replaceChildren(...specs.filter((s) => !q || [s.name, ...(s.aliases ?? []), s.doc ?? ""].join(" ").toLowerCase().includes(q))
      .map((s) => el("div", { className: this.off(s) ? "uit" : "" }, el("b", { textContent: [s.name, ...argNames(s)].join(" ") }), ` ${s.doc ?? ""}${this.off(s) ? " [not on this device]" : ""}`)));
  }
}
