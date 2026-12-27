/** De plaatsen, aansluitingen, teksten en standen van de webpagina naast die van de Python-editor (test/layout_cases.py). */
import { readFileSync } from "node:fs";
import { Graph, loads, type Uid } from "../src/core";
import { enter, layout, limitsOf, numField, rootPlace, valueOf, type Part } from "../src/view/layout";
import { numDigit, numText, numUnit } from "../src/view/text";

interface Item { fid: string; at: number[]; widget: string | null; level: boolean; tag: string; value: number | null; limits: (number | null)[] | null }
interface Want { uid: number; fid: string; at: number[]; text: string; title: string; ins: number[][]; outs: number[][]; items: Item[] }
const data = JSON.parse(readFileSync(process.argv[2], "utf8")) as {
  patches: { name: string; text: string; places: { path: number[]; boxes: Want[] }[] }[]; nums: [number, number, number, string, number, number][];
};
let bad = 0, checks = 0, wires = 0;
const near = (a: unknown, b: unknown): boolean => (Array.isArray(a) && Array.isArray(b) ? a.length === b.length && a.every((x, i) => near(x, b[i]))
  : typeof a === "number" && typeof b === "number" ? Math.abs(a - b) <= 1e-6 * Math.max(1, Math.abs(b)) : a === b || (a === Infinity && b === null));
function same(where: string, got: unknown, want: unknown) {
  checks++;
  if (!near(got, want) && ++bad <= 20) console.log(`VERSCHIL ${where}: ${JSON.stringify(got)} moet zijn ${JSON.stringify(want)}`);
}
function item(where: string, p: Part, w: Item) {
  same(`${where} plek`, p.at, w.at);
  same(`${where} nummer`, String(p.fid), w.fid);
  same(`${where} soort`, [p.widget, p.level, p.tag], [w.widget, w.level, w.tag]);
  if (w.value !== null) same(`${where} stand`, [valueOf(p), limitsOf(p)], [w.value, w.limits]);
  if (p.widget === "num") numField(p);
}
for (const { name, text, places } of data.patches) {
  const root = Graph.fromDict(loads(text));
  for (const { path, boxes } of places) {
    const scene = layout((path as Uid[]).reduce(enter, rootPlace(root)));
    same(`${name} ${path} aantal`, scene.boxes.length, boxes.length);
    for (const w of boxes) {
      const b = scene.byId.get(w.uid)!, where = `${name} ${[...path, w.uid].join("/")} (${w.text || b.spec.name})`;
      same(`${where} plek`, b.at, w.at);
      same(`${where} nummer`, String(b.fid), w.fid);
      same(`${where} tekst`, [b.lines.join("\n"), b.title], [w.text, w.title]);
      same(`${where} ingangen`, [...b.ins].map(([k, p]) => [k, p.x, p.y]), w.ins);
      same(`${where} uitgangen`, b.outs.map((p) => [p.x, p.y]), w.outs);
      same(`${where} bediening`, b.items.length, w.items.length);
      if (b.items.length === w.items.length) b.items.forEach((p, k) => item(`${where} deel ${k}`, p, w.items[k]));
    }
    for (const x of scene.wires) { wires++; same(`${name} ${path} draad ${x.link}`, !!x.from && !!x.to, true); }
  }
}
for (const [v, n, i, t, unit, digit] of data.nums) {
  same(`getal ${v} in ${n}`, numText(v, n), t);
  same(`stap ${v} in ${n} op ${i}`, numUnit(v, i, n), unit);
  same(`cijfer ${v} in ${n}`, numDigit(v, unit, n), digit);
}
console.log(bad ? `${bad} verschillen` : `${checks} controles gelijk, ${wires} draden`);
process.exit(bad ? 1 : 0);
