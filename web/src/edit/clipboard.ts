/** Een selectie als JSON op het klembord, ook te plakken in een andere editor. */
import { cellsDict, empty, Graph, isExpr, isPatchText, keptVal, loads, LOOKUP, typeOf, type Arg, type GraphDict, type NodeDict, type Uid } from "../core";

export type SnapNode = Omit<NodeDict, "uid">;
/** links: [van, naar, ingang, uitgang], met de plek in `nodes` als nummer. */
export interface Snap { nodes: SnapNode[]; links: [number, number, number, number][] }

/** Boxen met de draden ertussen; draden naar buiten vallen af. */
export function snapshot(g: Graph, uids: Uid[]): Snap {
  const idx = new Map(uids.map((u, i) => [u, i]));
  return {
    nodes: uids.map((u) => {
      const n = g.node(u), spec = typeOf(n), val = keptVal(n, spec), cells = cellsDict(n), [x, y] = n.pos!;
      return { type: spec.name, args: [...n.args], pos: [x, y], ...(val === null ? {} : { val }), ...(n.w ? { w: n.w } : {}), ...(n.h ? { h: n.h } : {}), ...(n.flip ? { flip: true } : {}), ...(n.label ? { label: n.label } : {}),
        ...(n.sub ? { sub: n.sub.toDict() } : {}), ...(n.learn ? { learn: { ...n.learn } } : {}), ...(n.rate ? { rate: n.rate } : {}), ...(empty(n.params) ? {} : { params: { ...n.params } }),
        ...(cells.some((c) => !empty(c)) ? { cells } : {}) };
    }),
    links: g.links.flatMap((l) => (idx.has(l[0]) && idx.has(l[1]) ? [[idx.get(l[0])!, idx.get(l[1])!, l[2], g.outletOf(l)] as [number, number, number, number]] : [])),
  };
}

/** Maakt nieuwe boxen van een selectie, verschoven maar nooit onder 0. */
export function instantiate(g: Graph, snap: Snap, dx: number, dy: number): Uid[] {
  dx = Math.max(dx, -Math.min(...snap.nodes.map((n) => n.pos[0])));
  dy = Math.max(dy, -Math.min(...snap.nodes.map((n) => n.pos[1])));
  const made = snap.nodes.map((d) => {
    const u = g.addNode(d.type, structuredClone(d.args), [d.pos[0] + dx, d.pos[1] + dy]), n = g.node(u);
    for (const k of ["val", "w", "h", "flip", "label", "learn", "rate", "params", "cells"] as const) if ((d[k] ?? null) !== null) (n as unknown as Record<string, unknown>)[k] = structuredClone(d[k]);
    if (d.sub) n.sub = Graph.fromDict(d.sub);
    return u;
  });
  for (const [i, j, slot, out] of snap.links) g.connect(made[i], made[j], slot, out);
  return made;
}

export const toClipboard = (s: Snap): string => JSON.stringify({ nodegui: 1, ...s });

const num = (v: unknown): number => {
  if (typeof v !== "number" || !Number.isFinite(v)) throw new Error("not a number");
  return v;
};
const arg = (a: unknown): Arg => (a === null || typeof a === "string" || (isExpr(a) && typeof a.expr === "string") ? (a as Arg) : num(a));

/** Leest wat er op het klembord staat: een selectie of een hele patch; null als het iets anders is. */
export function fromClipboard(text: string): Snap | null {
  try {
    if (isPatchText(text)) {
      const g = Graph.fromDict(loads(text));
      return g.nodes.size ? snapshot(g, [...g.nodes.keys()].sort((a, b) => (a < b ? -1 : 1))) : null;
    }
    const d = JSON.parse(text) as { nodegui?: number; nodes: SnapNode[]; links: number[][] };
    if (d?.nodegui !== 1 || !d.nodes.length) return null;
    const nodes = d.nodes.map((n, i): SnapNode => {
      if (!LOOKUP.has(n.type.toLowerCase())) throw new Error(`unknown node ${n.type}`);
      const clean: SnapNode = { ...n, args: (n.args ?? []).map(arg), pos: [num(n.pos[0]), num(n.pos[1])] };
      const one = Graph.fromDict({ version: 2, nodes: [{ ...clean, uid: i + 1 }], links: [], outlets: [], fixed_delays: [] } satisfies GraphDict);     // controleert de rest
      return snapshot(one, [i + 1]).nodes[0];
    });
    const links = d.links.filter(([a, b]) => a >= 0 && a < nodes.length && b >= 0 && b < nodes.length).map(([a, b, c, o]): Snap["links"][0] => [a, b, c, o]), snap = { nodes, links };
    instantiate(new Graph(), snap, 0, 0);              // draden naar aansluitingen die er niet zijn: dan is het geen geldige selectie
    return snap;
  } catch { return null; }
}
