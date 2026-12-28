/** Dezelfde handelingen als in de Python-editor (test/edit_cases.py): de patch, selectie en melding moeten steeds gelijk zijn. */
import { readFileSync } from "node:fs";
import { GraphError, type GraphDict } from "../src/core";
import { BoxTextError, legacyOnly, parseBoxText, suggestions } from "../src/edit/boxes";
import type { AlignMode } from "../src/edit/change";
import { Canvas, type Keys } from "../src/edit/mouse";

interface State { path: number[]; sel: number[]; links: number[][]; msg: string; drag: string | null; hang: boolean; structure: boolean; edit: unknown[] | null; typing: string | null; guides: boolean; steps: number[] }
interface Step { do: [string, ...unknown[]]; got: unknown; state: State; graph?: GraphDict }
const data = JSON.parse(readFileSync(process.argv[2], "utf8")) as { runs: Step[][]; texts: [string, string[], unknown][]; lists: [string, string[], unknown, boolean][] };
let bad = 0, checks = 0;
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
/** Waar twee waarden verschillen, of null. */
function differ(a: unknown, b: unknown, at = ""): string | null {
  if (typeof a === "number" && typeof b === "number") return Math.abs(a - b) <= 1e-6 * Math.max(1, Math.abs(b)) ? null : `${at}: ${a} moet zijn ${b}`;
  if (Array.isArray(a) && Array.isArray(b)) {
    if (a.length === b.length) { for (let i = 0; i < a.length; i++) { const d = differ(a[i], b[i], `${at}[${i}]`); if (d) return d; } return null; }
  } else if (isObj(a) && isObj(b)) {
    for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) { const d = differ(a[k] ?? null, b[k] ?? null, `${at}.${k}`); if (d) return d; }
    return null;
  } else if (a === b) return null;
  return `${at}: ${JSON.stringify(a)?.slice(0, 300)} moet zijn ${JSON.stringify(b)?.slice(0, 300)}`;
}
function same(where: string, got: unknown, want: unknown): boolean {
  checks++;
  const d = differ(got, want);
  if (d && ++bad <= 15) console.log(`VERSCHIL ${where}: ${d}`);
  return !d;
}
/** Meervouden schrijft de pagina netjes uit. */
const plain = (s: string) => s.replace(/\b(box|plek|draad|argument)(\((en|ken|es)\)|es|en|ken)/g, "$1").replace(/draad\/draden/g, "draad").replace("overlappende ", "").replace(/het subpatch/g, "de subpatch").replace("geeft het een", "geeft hem een");
const sorted = (ls: Iterable<readonly number[]>) => [...ls].map((l) => [...l]).sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);

data.runs.forEach((log, r) => {
  const cv = new Canvas();
  let graph: GraphDict | undefined, json = "";
  for (const [k, s] of log.entries()) {
    const [what, ...a] = s.do, [x, y, z] = a as [number, number, Keys & boolean];
    const all: Record<string, () => unknown> = {
      down: () => cv.mouseDown(x, y, z), move: () => cv.mouseMove(x, y, z), up: () => cv.mouseUp(x, y, z), cancel: () => cv.cancelWire(), delete: () => cv.deleteSelection(), undo: () => cv.undo(), redo: () => cv.redo(),
      flip: () => cv.flip(), cycle: () => cv.cycleRate(), block: () => cv.toggleBlockDelay(), encapsulate: () => cv.encapsulate(a[0] as boolean), explode: () => cv.explode(), align: () => cv.align(a[0] as AlignMode),
      nudge: () => cv.nudge(x, y), copy: () => { json = cv.copy() ?? json; }, paste: () => cv.paste(null, a[0] as [number, number] | null), json: () => cv.paste(json, a[0] as [number, number]), all: () => cv.selectAll(),
      leave: () => cv.leave(), new: () => cv.newBox(x, y), edit: () => cv.editSelected(), text: () => cv.finishEdit(a[0] as string), num: () => cv.typeNum(a[0] as string), numdone: () => cv.typeDone(a[0] as boolean),
      menu: () => cv.menuAt(x, y).filter((w) => !/learn/.test(w)), do: () => cv.do(a[0] as string), fix: () => cv.fixOverlaps(), max: () => { cv.maxNodes = x; }, learn: () => { cv.graph.node(x).learn = { kind: "cc", ch: 2, num: 7 }; (cv as unknown as { touched(u: number): void }).touched(x); },
      insert: () => [...cv.insertPreview(cv.sel)].map(([u, l]) => [u, [...l]]).sort((p, q) => (p[0] as number) - (q[0] as number)),
      hit: () => { const h = cv.hit(x, y); return h && (h.k === "link" ? ["link", [...h.link], 0] : [h.k, h.uid, h.k === "resize" ? (h.w ? "w" : "") + (h.h ? "h" : "") : "p" in h ? String(h.p.fid) : "slot" in h ? h.slot : 0]); },
    };
    let got: unknown;
    try { got = all[what](); } catch (e) {
      if (!(e instanceof GraphError)) { console.log(`FOUT reeks ${r} stap ${k} ${JSON.stringify(s.do)}: ${(e as Error).stack}`); bad++; break; }
      cv.rollback();
      got = ["fout", e.message];
    }
    graph = s.graph ?? graph;
    const d = cv.drag, ed = cv.edit, depth = cv as unknown as { undos: unknown[]; redos: unknown[] }, where = `reeks ${r} stap ${k} ${JSON.stringify(s.do)}`;
    const now: State = { path: cv.path as number[], sel: ([...cv.sel] as number[]).sort((p, q) => p - q), links: sorted(cv.selLinks as Iterable<number[]>), msg: plain(cv.msg), drag: d && d.k, hang: cv.hanging,
      structure: cv.takeChanges().some((c) => c.k === "structure"), edit: ed && [ed.uid, ed.x, ed.y, ed.text, ed.insert], typing: cv.typing?.text ?? null, guides: d?.k === "move" && d.guides.length > 0, steps: [depth.undos.length, depth.redos.length] };
    const ok = [same(`${where} patch`, cv.root.toDict(), graph), same(`${where} toestand`, now, { ...s.state, msg: plain(s.state.msg) }), s.got === null && got !== null && !["menu", "hit", "insert"].includes(what) || same(`${where} antwoord`, got, s.got)];
    if (ok.includes(false)) break;                     // de rest van de reeks bouwt hierop voort
  }
});
for (const [t, loop, want] of data.texts) {
  let got: unknown;
  try { const [spec, args] = parseBoxText(t, loop); got = [spec.name, args]; } catch (e) {
    if (!(e instanceof BoxTextError)) throw e;
    got = e.message;
  }
  same(`tekst ${JSON.stringify(t)} (${loop})`, got, want);
}
for (const [t, subs, want, legacy] of data.lists) { same(`lijst ${t} (${subs})`, suggestions(t, subs), want); same(`oude naam ${t}`, legacyOnly(t), legacy); }
console.log(bad ? `${bad} verschillen` : `${checks} controles gelijk`);
process.exit(bad ? 1 : 0);
