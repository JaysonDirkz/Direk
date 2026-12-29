/** Boxen in en uit een module (of if) halen, met behoud van alle verbindingen: een draad die over de rand gaat krijgt een aansluiting, en een
 *  aansluiting die alleen voor deze boxen bestond verdwijnt. Zonder scherm: alleen de graph. */
import {
  empty, Graph, portName, portsOf, sortBy, strsOf, subName, substExpr, typeOf, type Arg, type Expr, type GNode, type Link, type Uid,
} from "../core";

type Side = "inlet" | "outlet";
interface Wired { l: Link; out: number; fixed: boolean; block: boolean }
/** Waar de boxen terechtkomen: bij hun plek opgeteld, en de hoogte van nieuwe uitgangen. */
export interface Shift { dx: number; dy: number; low: number }
/** uids: de boxen op hun nieuwe plek. ports: nieuwe aansluitingen in de module. unblocked: zoveel draden verloren hun blokvertraging (die kan niet
 *  over de rand van een module). spare: aansluitingen die nu leeg zijn, maar blijven omdat de module vaker voorkomt. */
export interface Moved { uids: Uid[]; ports: Uid[]; unblocked: number; spare: number }

/** Wat er bij een kopie van een box meegaat (`panel` niet: dat is de plek in de module waar hij uit komt). */
const KEEP = ["val", "w", "h", "flip", "label", "learn", "cells", "rate", "params", "synced"] as const;
export function copyProps(from: GNode, to: GNode) {
  for (const k of KEEP) if ((from[k] ?? null) !== null) (to as unknown as Record<string, unknown>)[k] = structuredClone(from[k]);
  if (from.sub) to.sub = Graph.fromDict(from.sub.toDict());
}

const wiresOf = (g: Graph): Wired[] => g.links.map((l) => ({ l, out: g.outletOf(l), fixed: g.fixedDelays.has(l), block: g.blockDelays.has(l) }));
const delays = (g: Graph, l: Link, { fixed, block }: Pick<Wired, "fixed" | "block">) => { if (fixed) g.fixedDelays.add(l); if (block) g.blockDelays.add(l); };
function join(g: Graph, from: readonly [Uid, number], to: Uid, slot: number, late: Pick<Wired, "fixed" | "block">) {
  g.connect(from[0], to, slot, from[1]);
  delays(g, [from[0], to, slot], late);
}
const kindOf = (g: Graph, u: Uid) => typeOf(g.node(u)).kind;
/** Wat er in de graph op ingang `slot` van box u uitkomt. */
const feed = (g: Graph, u: Uid | undefined, slot: number): readonly [Uid, number] | null => { const l = g.links.find((x) => x[1] === u && x[2] === slot); return l ? [l[0], g.outletOf(l)] : null; };
/** Een aansluiting van een loop die zijn waarde aan de volgende kopie doorgeeft: er is er een met dezelfde naam aan de andere kant. */
function carried(sub: Graph, u: Uid, side: Side): boolean {
  const name = portName(sub, u);
  return !!name && portsOf(sub, side === "inlet" ? "outlet" : "inlet").some((o) => portName(sub, o) === name);
}

/** Haalt aansluiting nr van module P weg: die erachter schuiven op, met hun draden aan de buitenkant. */
function dropPort(g: Graph, P: Uid, side: Side, nr: number) {
  const sub = g.node(P).sub!, ports = portsOf(sub, side), nrOf = (w: Wired) => (side === "inlet" ? w.l[2] : w.out), end = side === "inlet" ? 1 : 0;
  const mine = wiresOf(g).filter((w) => w.l[end] === P && nrOf(w) >= nr);
  for (const w of mine) g.disconnect(...w.l);
  sub.removeNode(ports[nr]);
  ports.filter((_, k) => k !== nr).forEach((u, k) => { sub.node(u).args = [...strsOf(sub.node(u).args), k]; });
  for (const w of sortBy(mine.filter((x) => nrOf(x) > nr), (x) => [nrOf(x)])) join(g, [w.l[0], side === "inlet" ? w.out : w.out - 1], w.l[1], side === "inlet" ? w.l[2] - 1 : w.l[2], w);
}
/** De aansluitingen uit `maybe` waar niets meer aan zit (gone: boxen die straks weg zijn), de laatste eerst. */
function unused(g: Graph, P: Uid, side: Side, maybe: Set<Uid>, gone: Set<Uid> = new Set()): number[] {
  const sub = g.node(P).sub!, kind = kindOf(g, P);
  return portsOf(sub, side).map((u, k) => [u, k] as const).filter(([u, k]) => maybe.has(u) && !(kind === "if" && side === "inlet" && !k) && !(kind === "loop" && carried(sub, u, side))
    && !(side === "inlet" ? sub.links.some((l) => l[0] === u && !gone.has(l[1])) : g.links.some((l) => l[0] === P && g.outletOf(l) === k && !gone.has(l[1])))).map(([, k]) => k).reverse();
}
/** Haalt die weg; geeft hoeveel er moesten blijven (unique: deze module komt een keer voor). */
function tidy(g: Graph, P: Uid, maybe: Record<Side, Set<Uid>>, unique: boolean): number {
  let spare = 0;
  for (const side of ["inlet", "outlet"] as const) for (const k of unused(g, P, side, maybe[side])) if (unique) dropPort(g, P, side, k); else spare++;
  return spare;
}

/** Geeft een aansluiting voor een nieuwe verbinding door de rand van module P: een die `left` (net leeg geraakt) is, met zijn nummer en naam, en anders
 *  een nieuwe achter de andere, liefst recht boven of onder de box die hem gebruikt. low: de hoogte van een nieuwe uitgang. */
const portMaker = (sub: Graph, low: number, made: Uid[], left: (side: Side) => Uid | undefined) => (side: Side, x: number): Uid => {
  const free = left(side);
  if (free !== undefined) return free;
  const have = portsOf(sub, side).map((u) => sub.node(u).pos!), last = Math.max(-1e9, ...have.map((p) => p[0])), y = side === "inlet" ? Math.min(10, ...have.map((p) => p[1])) : Math.max(low, ...have.map((p) => p[1]));
  const u = sub.addNode(side, [have.length], [Math.max(0, x, last + 14), y]);
  made.push(u);
  return u;
};

/** De namen van alle modules in box n, hijzelf erbij. */
function namesIn(n: GNode, out = new Set<string>()): Set<string> {
  const name = typeOf(n).kind === "sub" ? subName(n) : null;
  if (name) out.add(name);
  for (const m of n.sub?.nodes.values() ?? []) namesIn(m, out);
  return out;
}
/** Waarom deze boxen niet in box P kunnen, of null. */
export function whyNotIn(g: Graph, P: Uid, uids: Uid[]): string | null {
  const n = g.node(P), kind = kindOf(g, P), name = subName(n), S = new Set(uids), ins = portsOf(n.sub!, "inlet");
  if (kind === "sub" && name && uids.some((u) => namesIn(g.node(u)).has(name))) return `'${name}' kan niet in zichzelf`;
  for (const l of g.links) {
    if (l[1] !== P || !S.has(l[0])) continue;
    if (kind === "if" && !l[2]) return "deze box maakt de voorwaarde van de if: die blijft erbuiten";
    if (kind === "loop" && carried(n.sub!, ins[l[2]], "inlet")) return "deze box geeft de beginwaarde van de loop: die blijft erbuiten";
  }
  return null;
}

/** Zet boxen `uids` van graph g in box P ernaast. */
export function moveIn(g: Graph, P: Uid, uids: Uid[], { dx, dy, low }: Shift, unique: boolean): Moved {
  const sub = g.node(P).sub!, kind = kindOf(g, P), S = new Set(uids), now = new Map<Uid, Uid>(), wires = wiresOf(g), maybe = { inlet: new Set<Uid>(), outlet: new Set<Uid>() }, ports: Uid[] = [];
  let unblocked = 0;
  const late = (w: Wired) => { if (w.block) unblocked++; return { fixed: w.fixed, block: false }; };
  for (const u of uids) {
    const n = g.node(u), [x, y] = n.pos!, nu = sub.addNode(typeOf(n).name, [...n.args], [x + dx, y + dy]);
    copyProps(n, sub.node(nu));
    now.set(u, nu);
  }
  const xOf = (u: Uid) => sub.node(now.get(u)!).pos![0];
  for (const w of wires) if (S.has(w.l[0]) && S.has(w.l[1])) join(sub, [now.get(w.l[0])!, w.out], now.get(w.l[1])!, w.l[2], w);
  // wat aan de module zelf zat is binnen een gewone draad; die aansluitingen raken misschien leeg
  const inside = wires.filter((w) => !S.has(w.l[0]) && S.has(w.l[1])), outside = wires.filter((w) => S.has(w.l[0]) && !S.has(w.l[1])), inner = wiresOf(sub);
  const sources = new Map<string, Wired[]>(), readers = new Map<string, Wired[]>(), add = (m: Map<string, Wired[]>, w: Wired) => { const key = `${w.l[0]},${w.out}`; m.set(key, [...(m.get(key) ?? []), w]); };
  const outs = portsOf(sub, "outlet"), ins = portsOf(sub, "inlet"), carriedIn = (k: number) => kind === "loop" && carried(sub, ins[k], "inlet");
  for (const w of inside) {
    if (w.l[0] !== P) { add(sources, w); continue; }
    const from = feed(sub, outs[w.out], 0);
    maybe.outlet.add(outs[w.out]);
    if (from) join(sub, from, now.get(w.l[1])!, w.l[2], late(w));
  }
  for (const w of outside) {
    if (w.l[1] !== P) { add(readers, w); continue; }
    const p = ins[w.l[2]];
    maybe.inlet.add(p);
    for (const x of inner) if (x.l[0] === p) join(sub, [now.get(w.l[0])!, w.out], x.l[1], x.l[2], { fixed: w.fixed || x.fixed, block: false });
    if (w.block) unblocked++;
  }
  const port = portMaker(sub, low, ports, (side) => { const k = unused(g, P, side, maybe[side], side === "outlet" ? S : undefined).at(-1); return k === undefined ? k : portsOf(sub, side)[k]; });
  // van buiten naar binnen: per bron een ingang, of die waar hij al op zat
  const left = (ws: Wired[]) => Math.min(...ws.map((w) => xOf(w.l[1])));
  for (const ws of sortBy(sources.values(), (x) => [left(x), x[0].l[0], x[0].out])) {
    const { l, out } = ws[0], old = wires.find((w) => w.l[0] === l[0] && w.l[1] === P && w.out === out && !w.fixed && !(kind === "if" && !w.l[2]) && !carriedIn(w.l[2]));
    const p = old ? ins[old.l[2]] : port("inlet", left(ws));
    if (!old) g.connect(l[0], P, portsOf(sub, "inlet").indexOf(p), out);
    for (const w of ws) join(sub, [p, 0], now.get(w.l[1])!, w.l[2], late(w));
  }
  // van binnen naar buiten: per uitgang een aansluiting
  for (const ws of sortBy(readers.values(), (x) => [xOf(x[0].l[0]), x[0].l[0], x[0].out])) {
    const { l, out } = ws[0], p = port("outlet", xOf(l[0])), k = portsOf(sub, "outlet").indexOf(p);
    sub.connect(now.get(l[0])!, p, 0, out);
    for (const w of ws) join(g, [P, k], w.l[1], w.l[2], late(w));
  }
  for (const u of uids) g.removeNode(u);
  return { uids: [...now.values()], ports, unblocked, spare: tidy(g, P, maybe, unique) };
}

/** Haalt boxen `uids` uit box P van graph g: ze komen los naast hem. De waarden die P aan zijn parameters geeft worden ingevuld. */
export function moveOut(g: Graph, P: Uid, uids: Uid[], { dx, dy, low }: Shift, unique: boolean): Moved {
  const n = g.node(P), sub = n.sub!, S = new Set(uids), now = new Map<Uid, Uid>(), wires = wiresOf(sub), maybe = { inlet: new Set<Uid>(), outlet: new Set<Uid>() }, ports: Uid[] = [];
  const vals = new Map(Object.entries(n.params ?? {})) as Map<string, number | Expr>;
  let unblocked = 0;
  const late = (w: Wired) => { if (w.block) unblocked++; return { fixed: w.fixed, block: false }; };
  for (const u of uids) {
    const m = sub.node(u), [x, y] = m.pos!, nu = g.addNode(typeOf(m).name, m.args.map((a) => substExpr(a, vals)), [Math.max(0, x + dx), Math.max(0, y + dy)]);
    copyProps(m, g.node(nu));
    fillParams(m, g.node(nu), vals);
    now.set(u, nu);
  }
  for (const w of wires) if (S.has(w.l[0]) && S.has(w.l[1])) join(g, [now.get(w.l[0])!, w.out], now.get(w.l[1])!, w.l[2], w);
  const outs = portsOf(sub, "outlet"), ins = portsOf(sub, "inlet"), outer = wiresOf(g), stays: Wired[] = [], reads: Wired[] = [];
  for (const w of wires) {                             // wat aan een aansluiting zat gaat rechtstreeks naar wat daar buiten aan zit
    const [a, b] = w.l;
    if (S.has(a) === S.has(b)) continue;
    const k = S.has(b) ? ins.indexOf(a) : outs.indexOf(b);
    if (k < 0) { (S.has(b) ? stays : reads).push(w); continue; }
    if (S.has(b)) {
      const from = outer.find((x) => x.l[1] === P && x.l[2] === k);
      maybe.inlet.add(a);
      if (from) join(g, [from.l[0], from.out], now.get(b)!, w.l[2], { fixed: w.fixed || from.fixed, block: false });
    } else {
      maybe.outlet.add(b);
      for (const x of outer) if (x.l[0] === P && x.out === k) join(g, [now.get(a)!, w.out], x.l[1], x.l[2], { fixed: w.fixed || x.fixed, block: false });
    }
  }
  const port = portMaker(sub, low, ports, (side) => { const k = unused(g, P, side, maybe[side], side === "inlet" ? S : undefined).at(-1); return k === undefined ? k : portsOf(sub, side)[k]; });
  const given = new Map<string, Uid>();                // per bron een aansluiting
  for (const w of stays) {                            // van een box die blijft
    const [a, b] = w.l, key = `${a},${w.out}`;
    let p = given.get(key) ?? wires.find((x) => x.l[0] === a && x.out === w.out && !x.fixed && outs.includes(x.l[1]))?.l[1];
    if (p === undefined) sub.connect(a, (p = port("outlet", sub.node(a).pos![0])), 0, w.out);
    given.set(key, p);
    join(g, [P, portsOf(sub, "outlet").indexOf(p)], now.get(b)!, w.l[2], late(w));
  }
  given.clear();
  for (const w of reads) {                             // naar een box die blijft
    const [a, b] = w.l, key = `${a},${w.out}`;
    let p = given.get(key);
    if (p === undefined) {
      given.set(key, (p = port("inlet", sub.node(b).pos![0])));
      g.connect(now.get(a)!, P, portsOf(sub, "inlet").indexOf(p), w.out);
    }
    join(sub, [p, 0], b, w.l[2], late(w));
  }
  for (const u of uids) sub.removeNode(u);
  return { uids: [...now.values()], ports, unblocked, spare: tidy(g, P, maybe, unique) };
}

/** Een module die uit een andere komt houdt de waarden die hij daar had: geerfd en eigen. */
export function fillParams(from: GNode, to: GNode, vals: Map<string, number | Expr>) {
  if (typeOf(from).kind !== "sub" || (!vals.size && empty(from.params))) return;
  const mine = Object.fromEntries(Object.entries(from.params ?? {}).map(([k, v]): [string, Arg] => [k, substExpr(v, vals)]));
  to.params = { ...Object.fromEntries([...vals].filter(([k]) => !(k in mine))), ...mine };
}
