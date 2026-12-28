/** Wat Python en JavaScript net anders doen. De compiler moet dezelfde bytes geven als de Python-versie (editor/), dus deze
 *  verschillen staan bij elkaar op een plek: nummers van boxen, sorteren, getallen als tekst en verzamelingen van draden. */

// ---- nummers van boxen --------------------------------------------------------------------------------------------------
/** Het nummer van een box in de platte graph. In diep geneste subpatches wordt dat te groot voor een gewoon getal (2^53); dan is het een
 *  bigint. Elk nummer heeft precies een vorm, dus het mag als sleutel in een Map. Vergelijken met < werkt ook door elkaar. */
export type Uid = number | bigint;

export function toUid(v: bigint | string): Uid {
  const b = BigInt(v), n = Number(b);
  return Number.isSafeInteger(n) ? n : b;
}

/** (u + plus) * mul + add, exact. */
export function uidCalc(u: Uid, plus: number, mul: number, add: Uid): Uid {
  if (typeof u === "number" && typeof add === "number") {
    const r = (u + plus) * mul + add;
    if (Number.isSafeInteger(r)) return r;
  }
  return toUid((BigInt(u) + BigInt(plus)) * BigInt(mul) + BigInt(add));
}

export const neg = (u: Uid): Uid => (typeof u === "bigint" ? -u : -u);
export const absUid = (u: Uid): Uid => (u < 0 ? neg(u) : u);

// ---- sorteren -----------------------------------------------------------------------------------------------------------
type Prim = number | bigint | string | boolean;

export function cmp(a: Prim, b: Prim): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

/** Rijtjes vergelijken zoals Python tuples vergelijkt. */
export function cmpSeq(a: readonly Prim[], b: readonly Prim[]): number {
  for (let i = 0; i < a.length && i < b.length; i++) {
    const c = cmp(a[i], b[i]);
    if (c) return c;
  }
  return a.length - b.length;
}

export function sortBy<T>(items: Iterable<T>, key: (x: T) => Prim | readonly Prim[]): T[] {
  return [...items].map((x) => ({ x, k: key(x) }))
    .sort((a, b) => (Array.isArray(a.k) ? cmpSeq(a.k, b.k as Prim[]) : cmp(a.k as Prim, b.k as Prim))).map((p) => p.x);
}

export const sorted = <T extends Prim>(items: Iterable<T>): T[] => [...items].sort(cmp);

/** De kleinste of grootste volgens key; bij gelijke stand de eerste (zoals min en max in Python). */
export function minBy<T>(items: Iterable<T>, key: (x: T) => readonly Prim[], sign = 1): T {
  let best: T | undefined, bk: readonly Prim[] | undefined;
  for (const x of items) {
    const k = key(x);
    if (bk === undefined || sign * cmpSeq(k, bk) < 0) [best, bk] = [x, k];
  }
  if (bk === undefined) throw new Error("minBy: leeg");
  return best as T;
}

/** Het volgende uit een rij waar steeds dingen bij komen, kleinste sleutel eerst, bij gelijke stand de kleinste waarde (heapq). */
export class Heap<T extends Prim> {
  private h: { k: Prim; v: T }[] = [];
  get size() { return this.h.length; }
  private less(i: number, j: number) { const a = this.h[i], b = this.h[j]; return a.k < b.k || (a.k === b.k && a.v < b.v); }
  push(k: Prim, v: T) {
    const h = this.h;
    let i = h.push({ k, v }) - 1;
    for (let p; i > 0 && this.less(i, (p = (i - 1) >> 1)); i = p) [h[i], h[p]] = [h[p], h[i]];
  }
  pop(): T {
    const h = this.h, top = h[0], last = h.pop()!;
    if (h.length) {
      h[0] = last;
      for (let i = 0; ;) {
        let m = i;
        for (const c of [2 * i + 1, 2 * i + 2]) if (c < h.length && this.less(c, m)) m = c;
        if (m === i) break;
        [h[i], h[m]] = [h[m], h[i]];
        i = m;
      }
    }
    return top.v;
  }
}

// ---- draden -------------------------------------------------------------------------------------------------------------
/** Een draad: bron, doel, ingang. */
export type Link = readonly [Uid, Uid, number];
export const linkKey = (l: Link): string => `${l[0]},${l[1]},${l[2]}`;
export const sameLink = (a: Link, b: Link): boolean => a[0] === b[0] && a[1] === b[1] && a[2] === b[2];

/** Een Map met draden als sleutel (op inhoud, niet op object). */
export class LinkMap<V> {
  private m = new Map<string, [Link, V]>();
  constructor(from?: Iterable<readonly [Link, V]>) { if (from) for (const [l, v] of from) this.set(l, v); }
  get size() { return this.m.size; }
  has(l: Link) { return this.m.has(linkKey(l)); }
  get(l: Link): V | undefined { return this.m.get(linkKey(l))?.[1]; }
  set(l: Link, v: V) { this.m.set(linkKey(l), [l, v]); }
  delete(l: Link) { return this.m.delete(linkKey(l)); }
  [Symbol.iterator]() { return this.m.values(); }
}

/** Een Set van draden (op inhoud). */
export class LinkSet {
  private m = new Map<string, Link>();
  constructor(from?: Iterable<Link>) { if (from) for (const l of from) this.add(l); }
  get size() { return this.m.size; }
  has(l: Link) { return this.m.has(linkKey(l)); }
  add(l: Link) { this.m.set(linkKey(l), l); }
  delete(l: Link) { return this.m.delete(linkKey(l)); }
  [Symbol.iterator]() { return this.m.values(); }
}

// ---- getallen -----------------------------------------------------------------------------------------------------------
/** repr() van een float: 5.0, 0.5, 1e-05, 1e+16. */
export function pyFloat(v: number): string {
  if (!Number.isFinite(v)) return Number.isNaN(v) ? "nan" : v < 0 ? "-inf" : "inf";
  if (v === 0) return Object.is(v, -0) ? "-0.0" : "0.0";
  const [m, e] = v.toExponential().split("e"), exp = Number(e);
  if (exp < -4 || exp >= 16) return `${m}e${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
  const s = Math.abs(v) < 1e-6 ? v.toFixed(20) : String(v);
  return s.includes(".") ? s : s + ".0";
}

const FLOAT = /^[+-]?(?:\d+(?:_\d+)*(?:\.(?:\d+(?:_\d+)*)?)?|\.\d+(?:_\d+)*)(?:[eE][+-]?\d+(?:_\d+)*)?$/;
/** float(tekst): ook inf en nan; null als het geen getal is. */
export function pyParse(text: string): number | null {
  const t = text.trim(), word = /^([+-]?)(?:(inf|infinity)|nan)$/i.exec(t);
  if (word) return word[2] ? (word[1] === "-" ? -Infinity : Infinity) : NaN;
  return FLOAT.test(t) ? Number(t.replaceAll("_", "")) : null;
}

/** round(): een half gaat naar het even getal. */
export function pyRound(v: number): number {
  const f = Math.floor(v), d = v - f;
  return d < 0.5 ? f : d > 0.5 ? f + 1 : f % 2 === 0 ? f : f + 1;
}

/** Is x leeg zoals Python dat ziet (0, "", [], {}, None)? */
export function empty(x: unknown): boolean {
  if (!x) return true;
  return typeof x === "object" && (Array.isArray(x) ? x.length === 0 : x instanceof Map ? x.size === 0 : Object.keys(x).length === 0);
}

const jsonNum = (v: number): string => (Number.isInteger(v) && Math.abs(v) < 1e15 ? String(v + 0) : pyFloat(v));

/** json.dumps(ensure_ascii=False), met hele getallen zonder .0. Een Map houdt zijn volgorde, ook met sleutels als "12". */
export function pyJson(x: unknown, comma = ", ", colon = ": "): string {
  if (typeof x === "number") return jsonNum(x);
  if (Array.isArray(x)) return "[" + x.map((v) => pyJson(v, comma, colon)).join(comma) + "]";
  if (x && typeof x === "object") {
    const items = x instanceof Map ? [...x] : Object.entries(x).filter(([, v]) => v !== undefined);
    return "{" + items.map(([k, v]) => JSON.stringify(k) + colon + pyJson(v, comma, colon)).join(comma) + "}";
  }
  return JSON.stringify(x ?? null);
}

/** JSON met gesorteerde sleutels: gelijk = dezelfde inhoud. */
export function sortedJson(x: unknown): string {
  if (Array.isArray(x)) return "[" + x.map(sortedJson).join(",") + "]";
  if (x && typeof x === "object") {
    const items = (x instanceof Map ? [...x] : Object.entries(x)).filter(([, v]) => v !== undefined) as [string, unknown][];
    return "{" + items.sort((a, b) => cmp(a[0], b[0])).map(([k, v]) => JSON.stringify(k) + ":" + sortedJson(v)).join(",") + "}";
  }
  return JSON.stringify(x === 0 ? 0 : x ?? null);
}

/** repr() van iets uit een JSON-bestand, voor meldingen. */
export function pyRepr(x: unknown): string {
  if (x === null || x === undefined) return "None";
  if (typeof x === "boolean") return x ? "True" : "False";
  if (typeof x === "string") return x.includes("'") && !x.includes('"') ? `"${x}"` : `'${x.replace(/\\/g, "\\\\").replace(/'/g, "\\'").replace(/\n/g, "\\n")}'`;
  if (typeof x === "number") return jsonNum(x);
  if (Array.isArray(x)) return "[" + x.map(pyRepr).join(", ") + "]";
  return "{" + Object.entries(x as object).map(([k, v]) => `${pyRepr(k)}: ${pyRepr(v)}`).join(", ") + "}";
}

/** Een sleutel die er moet zijn (zoals d[k] in Python): anders een fout. */
export function must<T>(v: T | undefined | null, what = "ontbreekt"): T {
  if (v === undefined || v === null) throw new Error(what);
  return v;
}
