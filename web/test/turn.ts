/** Device.turn (alleen een stand sturen) tegen compile + frames: dezelfde bytes, voor elke bediening en ook in loops. */
import { readFileSync } from "node:fs";
import { Device, Graph, gridCells, isLevel, loads, typeOf, walkFids, type GNode, type Uid } from "../src/core";
import { controlPatch } from "./fakedaisy";

const hex = (fs: Uint8Array[]) => fs.map((f) => Buffer.from(f).toString("hex")).join(" ");
let bad = 0, checks = 0, sent = 0;
for (const make of [controlPatch, ...process.argv.slice(2).map((f) => () => Graph.fromDict(loads(readFileSync(f, "utf8"))))]) {
  const [a, b] = [make(), make()], [da, db] = [new Device(), new Device()], c = da.compile(a);
  da.frames(c);
  db.frames(db.compile(b));
  const twins = new Map<GNode, { twin: GNode; fids: Uid[] }>(), other = [...walkFids(b)];
  [...walkFids(a)].forEach(([f, n], k) => { const spec = typeOf(n); if (!c.flat.nodes.has(f)) return; if (spec.widget && spec.widget !== "meter" || spec.grid) (twins.get(n) ?? twins.set(n, { twin: other[k][1], fids: [] }).get(n)!).fids.push(f); });
  const all = [...twins], some = all.filter(([n]) => ![...a.nodes].some(([u, m]) => m === n && isLevel(a, u)));
  for (let k = 0; k < 400; k++) {
    const [n, { twin, fids }] = some[Math.floor(Math.random() * some.length)], v = [0, 1, 2, Math.random(), 100 * Math.random() - 50][k % 5];
    const set = (m: GNode) => {
      const spec = typeOf(m);
      if (spec.grid) { const cells = gridCells(m), i = k % cells.length; if (k % 7) cells[i].val = v; m.touch = 128 * (k + 1) + i + 1; } else if (spec.widget === "trigger") m.hits = k + 1; else m.val = v;
    };
    set(n);
    set(twin);
    const quick = hex(da.turn(c, fids.map((f) => [f, n] as const))), full = hex(db.frames(db.compile(b)));
    checks++;
    if (quick) sent++;
    if (quick !== full && ++bad <= 10) console.log("VERSCHIL", typeOf(n).name, n.args, quick, "moet zijn", full);
  }
  if (hex(da.frames(da.compile(a)))) { bad++; console.log("VERSCHIL na afloop is er nog iets te sturen"); }
}
console.log(bad ? `${bad} verschillen` : `${checks} standen, ${sent} met berichten: gelijk aan compileren`);
process.exit(bad ? 1 : 0);
