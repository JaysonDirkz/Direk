/** De keuzes van het menu Bewerken en van het menu bij rechtsklikken. */
import { BOARDS, canLabel, typeOf } from "./core";
import type { Canvas } from "./edit/mouse";
import { canUnlearn, learnMode } from "./edit/learnable";
import { closePanels } from "./panels";
import { opens } from "./view/layout";

/** [actie, tekst, toets]; null is een streep. */
export type Choice = [what: string, label: string, key: string] | null;
const ALL: Record<string, [string, string]> = {
  new: ["New box", "N"], undo: ["Undo", "Ctrl+Z"], redo: ["Redo", "Ctrl+Y"], copy: ["Copy", "Ctrl+C"], cut: ["Cut", "Ctrl+X"], paste: ["Paste", "Ctrl+V"], delete: ["Delete", "Delete"],
  all: ["Select all", "Ctrl+A"], rename: ["Edit text", "Enter"], encapsulate: ["Put in a new module", "Ctrl+E"], encapsulate_if: ["Put in an if", "Ctrl+Shift+E"], explode: ["Unpack", ""], move_out: ["Take out of the module", "U"],
  port_name: ["Name", "double-click"], name: ["Name", ""], part_edit: ["Edit this control", "double-click"], panel_auto: ["Place controls automatically again", ""],
  enter: ["Open", "Ctrl+klik"], turn: ["Slider horizontal / vertical", ""], flip: ["Turn inputs and outputs", "T"], block: ["Block delay on / off", "B"],
  "rate:auto": ["Rate: automatic", ""], "rate:block": ["Rate: per block", ""], "rate:sample": ["Rate: per sample", "R cycles"], "align:links": ["Align left", "Alt+←"], "align:rechts": ["Align right", "Alt+→"],
  "align:boven": ["Align top", "Alt+↑"], "align:onder": ["Align bottom", "Alt+↓"], "align:midden horizontaal": ["Centre in a column", "Alt+H"], "align:midden verticaal": ["Centre in a row", "Alt+V"],
  "align:verdeel horizontaal": ["Distribute side by side", "Alt+Shift+H"], "align:verdeel verticaal": ["Distribute top to bottom", "Alt+Shift+V"], fit: ["Zoom to fit", "F"], fix: ["Move overlapping boxes apart", ""],
  learn: ["MIDI learn", "L"], unlearn: ["Remove MIDI learn", "Shift+L"], learn_one: ["MIDI learn, only this part", ""], unlearn_one: ["Remove from this part", ""],
  show_midi: ["Show / hide MIDI bindings", "M"],
  sub_reload: ["Reload from file", ""], sub_tofile: ["Save to file (overwrites)", ""],
  file_new: ["New patch", ""], file_open: ["Open file…", "Ctrl+O"], file_project: ["Open project folder…", ""], file_save: ["Save", "Ctrl+S"], file_as: ["Save as project…", "Ctrl+Shift+S"],
  file_loose: ["Save as single file…", ""],
};
export const choice = (what: string): Choice => [what, ...ALL[what]];

/** Een lijst met strepen tussen de groepen (uitlijnen, rate). */
export function contextMenu(items: string[]): Choice[] {
  if (!items.length) return ["new", "paste", "all", "fit"].map(choice);
  const group = (w: string) => (/^(align|rate):/.exec(w)?.[1] ?? (w === "turn" || w === "flip" ? "draai" : /learn/.test(w) ? "learn" : "")), list = items.flatMap((w) => (w === "delete" && !items.includes("block") ? ["copy", w] : [w]));
  return list.flatMap((w, k) => (k && group(w) !== group(list[k - 1]) ? [null, choice(w)] : [choice(w)]));
}
/** Het menu Bewerken: wat nu niet kan is grijs. */
export function editMenu(cv: Canvas): { items: Choice[]; off: Set<string> } {
  const { sel } = cv, [u] = sel, n = sel.size === 1 ? cv.graph.nodes.get(u) : undefined, off = new Set<string>(), no = (when: boolean, ...what: string[]) => { if (when) for (const w of what) off.add(w); };
  no(!cv.steps[0], "undo");
  no(!cv.steps[1], "redo");
  no(!sel.size, "copy", "cut", "encapsulate", "encapsulate_if", "flip");
  no(!sel.size && !cv.selLinks.size, "delete");
  no(!cv.selLinks.size, "block");
  no(!cv.path.length || !sel.size, "move_out");
  no(!n, "rename");
  no(!n || !canLabel(typeOf(n)), "name");
  no(!n || !opens(n), "enter");
  no(!cv.reading(sel, (p) => learnMode(p) !== null).length, "learn");
  no(!cv.reading(sel, canUnlearn).length, "unlearn");
  const bar = null, groups = [["new", "undo", "redo"], ["copy", "cut", "paste", "delete", "all"], ["rename", "name", "enter", "encapsulate", "encapsulate_if", "move_out"], ["flip", "block"], ["learn", "unlearn", "show_midi"], ["fit", "fix"]];
  return { items: groups.flatMap((g, k) => [...(k ? [bar] : []), ...g.map(choice)]), off };
}

/** Het menu Bestand; folders: kan de browser mappen openen? */
export function fileMenu(folders: boolean): { items: Choice[]; off: Set<string> } {
  const groups = [["file_new"], ["file_open", "file_project"], ["file_save", "file_as", "file_loose"]];
  return { items: groups.flatMap((g, k) => [...(k ? [null] : []), ...g.map(choice)]), off: new Set(folders ? [] : ["file_project", "file_as"]) };
}

/** Een patch die in de pagina zit (examples/); board: alleen voor dat bord. */
export interface Example { name: string; board: string | null; data: string }
/** De voorbeelden, met een streep tussen die voor elk bord en die voor een bepaald bord. Zit er een ander bord aan (device), dan zijn die er niet te openen. */
export function exampleMenu(all: Example[], device: string | null): { items: Choice[]; off: Set<string> } {
  const items = all.flatMap((e, k): Choice[] => [...(k && e.board !== all[k - 1].board ? [null] : []), [`voorbeeld:${k}`, e.name, e.board ? BOARDS[e.board]?.name ?? e.board : ""]]);
  return { items, off: new Set(all.flatMap((e, k) => (e.board && device && e.board !== device ? [`voorbeeld:${k}`] : []))) };
}

/** Een open menu op het scherm. */
export class Menu {
  private from: HTMLElement | null = null;
  constructor(private box: HTMLElement, private act: (what: string) => void) {
    addEventListener("pointerdown", (e) => { if (!box.contains(e.target as Node) && e.target !== this.from) this.close(); }, true);
    box.addEventListener("contextmenu", (e) => e.preventDefault());       // onderaan schuift het menu omhoog onder de muis, en dan is de rechtsklik voor het menu
  }
  get open(): boolean { return !this.box.hidden; }
  close() { this.box.hidden = true; this.from = null; }
  show(items: Choice[], x: number, y: number, off = new Set<string>(), from: HTMLElement | null = null) {
    const { box } = this;
    if (from) closePanels();                           // (een knop in de balk; bij rechtsklikken mag de hulp open blijven)
    this.from = from;
    box.replaceChildren(...items.map((c) => {
      if (!c) return document.createElement("hr");
      const b = document.createElement("button"), k = document.createElement("kbd");
      b.textContent = c[1];
      k.textContent = c[2];
      b.append(k);
      b.dataset.what = c[0];
      b.disabled = off.has(c[0]);
      b.onclick = () => { this.close(); this.act(c[0]); };
      return b;
    }));
    box.hidden = false;
    box.style.left = `${Math.max(0, Math.min(x, innerWidth - box.offsetWidth - 4))}px`;
    box.style.top = `${Math.max(0, Math.min(y, innerHeight - box.offsetHeight - 4))}px`;
  }
}
