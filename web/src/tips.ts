/** Uitleg bij wat er onder de muis ligt (editor/ed_help.py). */
import { argNames, type Link, type Uid } from "./core";
import type { Canvas } from "./edit/mouse";
import type { Hit } from "./edit/state";
import { fmtG, textOf } from "./view/text";

export function tip(cv: Canvas, h: Hit, value: (l: Link) => [number, number] | null, output: (f: Uid) => number | null): string[] {
  const text = (u: Uid) => { const b = cv.box(u); return textOf(b.n, b.spec); };
  if (h.k === "link") {
    const l = h.link, v = value(l), out = cv.graph.outletOf(l), many = cv.box(l[0]).outs.length > 1 ? ` (uitgang ${out + 1})` : "";
    return [...(v ? [`${fmtG(v[0], 6)}${v[1] > 1 ? ` en nog ${v[1] - 1} kanalen` : ""}`] : []), `van ${text(l[0])}${many} naar ${text(l[1])} (ingang ${l[2] + 1})`];
  }
  const b = cv.box(h.uid), { spec } = b, part = "p" in h ? h.p : null;
  if (h.k === "inlet") {
    const i = spec.hidden_inputs ? undefined : spec.inputs[h.slot], src = cv.graph.links.find((l) => l[1] === h.uid && l[2] === h.slot), head = i ? `ingang ${h.slot + 1}: ${i.name}${i.doc ? ` - ${i.doc}` : ""}` : `ingang ${h.slot + 1}`;
    return [head, src ? `komt van ${text(src[0])}` : i && !spec.grid ? `niet verbonden: ${i.arg ? "waarde uit de box, of " : ""}${fmtG(i.default, 6)}` : "niet verbonden"];
  }
  if (h.k === "outlet") {
    const o = spec.outs?.[h.slot], l = cv.graph.links.find((x) => x[0] === h.uid && cv.graph.outletOf(x) === h.slot), v = l ? value(l)?.[0] ?? null : h.slot ? null : output(b.fid);
    return [`uitgang${b.outs.length > 1 ? ` ${h.slot + 1}` : ""}${o ? `: ${o.name} - ${o.doc}` : ""}`, ...(v !== null ? [`nu ${fmtG(v, 6)}`] : [])];
  }
  const s = part?.spec ?? spec;
  return [[s.name, ...argNames(s)].join(" "), s.doc ?? ""].filter(Boolean);
}
