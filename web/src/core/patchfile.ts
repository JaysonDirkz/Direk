/** Het bestandsformaat van Direk (.direk), zie editor/patchfile.py voor de beschrijving: JSON met een box en een draad per regel.
 *  encode/decode vertalen tussen de dict van Graph.toDict() en die van het bestand; dumps/loads maken er tekst van. */
import { exprGraph, TextError } from "./boxtext";
import { INSTANCE_KEYS, subName, type GraphDict, type NodeDict } from "./graph";
import { LOOKUP, MAXCH, type Arg, type Cell } from "./nodespec";
import { cmpSeq, empty, pyJson, pyRepr, sortedJson } from "./py";

export const FORMAT = "direk", VERSION = 7, EXT = ".direk";
/** Instellingen bij de patch; alles na update_hz alleen als het anders is dan gewoon. */
export const SETTINGS = ["update_hz", "samplerate", "blocksize", "usb_in", "usb_out"] as const;
const HAS_SUB = ["sub", "loop", "if", "expr"];         // soorten boxes met inhoud

type Obj = Record<string, unknown>;
interface FileGraph { nodes: Obj[]; wires: (number | string)[][] }

/** Het bestand is geen (geldige) Direk-patch. */
export class PatchFileError extends Error {}

// ---- schrijven ----------------------------------------------------------------------------------------------------------
/** [graph zonder standen en MIDI-learn, pad -> { val, learn, cells }], ook dieper in modules en loops. */
function splitState(g: GraphDict, path = "", state = new Map<string, Obj>()): [GraphDict, Map<string, Obj>] {
  const nodes = g.nodes.map((n) => {
    const p = `${path}${n.uid}`, rest = { ...n }, own: Obj = {};
    for (const k of INSTANCE_KEYS) {
      if ((n[k] ?? null) !== null) own[k] = n[k];
      delete rest[k];
    }
    if (!empty(own)) state.set(p, own);
    if (rest.sub) rest.sub = splitState(rest.sub, `${p}/`, state)[0];
    return rest;
  });
  return [{ ...g, nodes }, state];
}

const bodies = new Map<string, GraphDict | null>();
/** De inhoud van een expressiebox uit zijn tekst, of null als die niet te lezen is. Een naam die geen node is, is een parameter of
 *  loopvariabele; bestaat die niet, dan meldt de compiler dat bij de box. Het resultaat is gedeeld: niet wijzigen. */
function exprBody(text: string): GraphDict | null {
  const have = bodies.get(text), names: string[] = [];
  if (have !== undefined) return have;
  let body: GraphDict | null | undefined;
  while (body === undefined) {
    try { body = exprGraph(text, names).toDict(); } catch (e) {
      if (!(e instanceof TextError)) throw e;
      if (e.unknown === null || names.includes(e.unknown)) body = null;
      else names.push(e.unknown);
    }
  }
  if (bodies.size >= 1024) bodies.clear();
  bodies.set(text, body);
  return body;
}

class Encoder {
  private keys = new Map<string, string>();            // naam van een module -> sleutel van de inhoud
  readonly subs = new Map<string, FileGraph | null>();

  graph(g: GraphDict): FileGraph {
    const outs = new Map(g.outlets.map((o) => [String(o.slice(0, 3)), o[3]]));
    const late = new Map([...g.fixed_delays.map((l) => [String(l), "sample"] as const), ...(g.block_delays ?? []).map((l) => [String(l), "block"] as const)]);
    return { nodes: g.nodes.map((n) => this.node(n)), wires: g.links.map((l) => {
      const word = late.get(String(l));
      return [l[0], outs.get(String(l)) ?? 0, l[1], l[2], ...(word ? [word] : [])];
    }) };
  }

  private node(n: NodeDict): Obj {
    const out: Obj = { id: n.uid, type: n.type };
    if (n.args?.length) out.args = n.args;
    out.pos = n.pos ?? [0, 0];
    for (const k of ["w", "h", "flip", "label", "panel", "val", "learn", "cells", "rate", "params", "synced"] as const) if ((n[k] ?? null) !== null) out[k] = n[k];
    if (!n.sub) return out;
    const kind = LOOKUP.get(n.type.toLowerCase())!.kind, text = n.args?.[0];
    if (kind === "expr" && typeof text === "string") {
      const body = exprBody(text);
      if (body && sortedJson(body) === sortedJson(n.sub)) return out;
    }
    const name = kind === "sub" ? subName(n) : null;
    if (name !== null) {
      const [body, state] = splitState(n.sub), key = sortedJson(body);
      if (!this.keys.has(name)) {
        this.keys.set(name, key);
        this.subs.set(name, null);                     // de plek in de volgorde staat vast voor wat erin zit
        this.subs.set(name, this.graph(body));
      }
      if (this.keys.get(name) === key) {
        if (state.size) out.state = state;
        return out;
      }
    }
    out.sub = this.graph(n.sub);
    return out;
  }
}

/** Een dict van een bestand, zoals encode hem maakt. */
export type FileDict = FileGraph & Obj & { subs?: Map<string, FileGraph | null> };

/** Graph.toDict() (eventueel met de instellingen) -> de dict van het bestand. */
export function encode(data: GraphDict): FileDict {
  const enc = new Encoder(), head: Obj = { format: FORMAT, version: VERSION };
  if (data.board) head.board = data.board;
  for (const k of SETTINGS) if ((data[k] ?? null) !== null) head[k] = data[k];
  const out: FileDict = { ...head, ...enc.graph(data) };
  if (enc.subs.size) out.subs = enc.subs;
  return out;
}

/** De regels van "nodes" en "wires" van een graph, met pad ervoor. */
function graphText(g: FileGraph, pad: string): string {
  const node = (n: Obj) => {
    if (!n.sub) return pyJson(n);
    const { sub, ...rest } = n;
    return `${pyJson(rest).slice(0, -1)}, "sub": {\n${graphText(sub as FileGraph, `${pad}  `)}}}`;
  };
  const rows = (name: string, items: string[]) => `${pad}"${name}": [${items.map((i) => `\n${pad} ${i}`).join(",")}]`;
  return `${rows("nodes", g.nodes.map(node))},\n${rows("wires", g.wires.map((w) => pyJson(w)))}`;
}

/** De dict van een bestand -> zijn tekst. */
export function fileText(f: FileDict): string {
  const head = ["format", "version", "board", ...SETTINGS].filter((k) => f[k] !== undefined).map((k) => `"${k}": ${pyJson(f[k])}`).join(", ");
  const subs = f.subs ? `,\n "subs": {${[...f.subs].map(([k, g]) => `\n  ${pyJson(k)}: {\n${graphText(g!, "   ")}}`).join(",")}}` : "";
  return `{${head},\n${graphText(f, " ")}${subs}}\n`;
}

/** Graph.toDict() (eventueel met de instellingen) -> de tekst van het bestand. */
export const dumps = (data: GraphDict): string => fileText(encode(data));

// ---- lezen --------------------------------------------------------------------------------------------------------------
const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const isStr = (v: unknown): v is string => typeof v === "string";
const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const isId = (v: unknown): v is number => Number.isInteger(v);
const has = (o: Obj, k: string) => Object.hasOwn(o, k);
/** o[k], of dflt als de sleutel er niet is. */
const get = (o: Obj, k: string, dflt: unknown = null): unknown => (has(o, k) ? o[k] : dflt);

function need(ok: unknown, what: string): asserts ok {
  if (!ok) throw new PatchFileError(what);
}

function readArg(a: unknown, where: string): Arg {
  if (a === null || isStr(a)) return a;
  if (isObj(a)) {
    const expr = get(a, "expr");
    need(isStr(expr), `${where}: een argument heeft geen "expr"`);
    return { expr };
  }
  need(isNum(a), `${where}: argument ${pyRepr(a)} is geen getal of tekst`);
  return a;
}

/** De stand en MIDI-learn van een box. */
function readOwn(n: Obj, where: string): Pick<NodeDict, "val" | "learn" | "cells"> {
  const out: Pick<NodeDict, "val" | "learn" | "cells"> = {}, val = get(n, "val"), lr = get(n, "learn"), cells = get(n, "cells");
  if (val !== null) {
    need(isNum(val), `${where}: "val" is geen getal`);
    out.val = val;
  }
  if (lr !== null) {
    need(isObj(lr) && isStr(get(lr, "kind")) && isId(get(lr, "ch", 0)) && isId(get(lr, "num", 0)), `${where}: "learn" klopt niet`);
    out.learn = { ...lr } as unknown as NodeDict["learn"];
  }
  if (cells !== null) {                                // een matrix (knobs 3 4): hetzelfde per cel
    need(Array.isArray(cells) && cells.length <= MAXCH && cells.every(isObj), `${where}: "cells" klopt niet`);
    out.cells = cells.map((c: Obj) => readOwn({ val: get(c, "val"), learn: get(c, "learn") }, where) as Cell);
  }
  return out;
}

/** Zet stand en MIDI-learn op een box; die per cel van een oude matrix gaan naar de losse bediening in zijn module. */
function setOwn(box: NodeDict, own: ReturnType<typeof readOwn>) {
  const { cells, ...rest } = own;
  if (!box.sub) {
    Object.assign(box, own);
    return;
  }
  cells?.forEach((c, k) => { const b = box.sub!.nodes.find((x) => x.uid === k + 1); if (b) Object.assign(b, c); });
  Object.assign(box, rest);
}

/** Oude patch: een matrix met een bus als uitgang (bus.knob 3 4) is een module met losse bediening geworden, die hetzelfde doet. */
const OLD_GRIDS = new Map<string, { kind: string; w: number; h: number; limits: boolean; hasIn: boolean; hasOut: boolean }>([
  ["bus.slider", { kind: "slider", w: 20, h: 80, limits: true, hasIn: true, hasOut: true }], ["bus.knob", { kind: "knob", w: 36, h: 50, limits: true, hasIn: false, hasOut: true }],
  ["bus.toggle", { kind: "toggle", w: 22, h: 22, limits: false, hasIn: true, hasOut: true }], ["bus.trigger", { kind: "trigger", w: 22, h: 22, limits: false, hasIn: true, hasOut: true }],
  ["bus.num", { kind: "num", w: 56, h: 20, limits: true, hasIn: true, hasOut: true }], ["bus.meter", { kind: "meter", w: 12, h: 80, limits: false, hasIn: true, hasOut: false }]]);

/** De inhoud en de naam van de module voor een oude matrix: de cellen (nummer 1, 2, ...), bus.split en bus.join. */
function oldGrid(n: Obj, where: string): [GraphDict, string] {
  const { kind, w, h, limits, hasIn, hasOut } = OLD_GRIDS.get((n.type as string).toLowerCase())!, gap = 8;
  const args = (get(n, "args", []) as unknown[]).map((a) => readArg(a, where)), size = args.slice(0, 2);
  need(size.every((a) => isNum(a) && a >= 1), `${where}: rijen en kolommen kloppen niet`);
  const nums = (size as number[]).map(Math.trunc), [rows, cols] = nums.length > 1 ? nums : [1, nums[0] ?? 4], count = rows * cols;
  need(count <= MAXCH, `${where}: te veel cellen`);
  const nodes: NodeDict[] = [], links: number[][] = [], below = 90 + rows * (h + 24), [inl, sp, jo, out] = [1, 2, 3, 4].map((k) => count + k);
  for (let k = 0; k < count; k++) {
    nodes.push({ uid: k + 1, type: kind, args: limits ? args.slice(2, 4) : [], pos: [30 + (k % cols) * (w + gap), 90 + Math.floor(k / cols) * (h + 24)],
      ...(kind === "toggle" || kind === "trigger" ? {} : { w, h }) });
  }
  if (hasIn) {
    nodes.push({ uid: inl, type: "inlet", args: [0], pos: [30, 10] }, { uid: sp, type: "bus.split", args: Array(count).fill(1), pos: [30, 45] });
    links.push([inl, sp, 0]);
  }
  if (hasOut) {
    nodes.push({ uid: jo, type: "bus.join", args: [count], pos: [30, below] }, { uid: out, type: "outlet", args: [0], pos: [30, below + 40] });
    for (let k = 0; k < count; k++) links.push([k + 1, jo, k]);
    links.push([jo, out, 0]);
  }
  return [{ version: 2, nodes, links, outlets: [], fixed_delays: [] }, `${kind}s_${rows}x${cols}`];
}

class Decoder {
  private open: string[] = [];                         // de modules waar we in zitten (een module in zichzelf kan niet)
  constructor(private subs: Obj) {}

  graph(g: unknown, where: string): GraphDict {
    need(isObj(g) && Array.isArray(get(g, "nodes")) && Array.isArray(get(g, "wires")), `${where}: "nodes" of "wires" ontbreekt`);
    const nodes = (g.nodes as unknown[]).map((n) => this.node(n, where)), ids = new Set(nodes.map((n) => n.uid));
    need(ids.size === nodes.length, `${where}: twee boxes hebben hetzelfde id`);
    const links: number[][] = [], outlets: number[][] = [], delays: Record<string, number[][]> = { sample: [], block: [] };
    for (const w of g.wires as unknown[]) {
      need(Array.isArray(w) && (w.length === 4 || w.length === 5) && w.slice(0, 4).every((v) => isId(v) && v >= 0)
        && (w.length === 4 || (isStr(w[4]) && has(delays, w[4]))), `${where}: draad ${pyRepr(w)} klopt niet`);
      const [s, o, d, slot] = w as number[];
      need(ids.has(s) && ids.has(d), `${where}: draad ${pyRepr(w)} gaat naar een box die er niet is`);
      links.push([s, d, slot]);
      if (o) outlets.push([s, d, slot, o]);
      if (w.length === 5) delays[w[4] as string].push([s, d, slot]);
    }
    const out: GraphDict = { version: 2, nodes, links, outlets: outlets.sort(cmpSeq), fixed_delays: delays.sample.sort(cmpSeq) };
    if (delays.block.length) out.block_delays = delays.block.sort(cmpSeq);
    return out;
  }

  private node(n: unknown, at: string): NodeDict {
    need(isObj(n) && isId(get(n, "id")) && (n.id as number) > 0 && isStr(get(n, "type")), `${at}: een box zonder "id" of "type"`);
    const type = n.type as string, where = `${at}, box ${n.id} (${type})`;
    if (OLD_GRIDS.has(type.toLowerCase())) {
      const [sub, name] = oldGrid(n, where), box = Object.fromEntries(Object.entries(n).filter(([k]) => !["args", "w", "h", "cells", "val", "learn"].includes(k)));
      const out: NodeDict = { ...this.node({ ...box, type: "lookup", args: [] }, where), type: "module", args: [name], sub };
      setOwn(out, readOwn(n, where));
      return out;
    }
    const spec = LOOKUP.get(type.toLowerCase()), args = get(n, "args", []), pos = get(n, "pos", [0, 0]);
    need(spec && !spec.internal, `${where}: deze node bestaat niet`);
    need(Array.isArray(args), `${where}: "args" is geen lijst`);
    need(Array.isArray(pos) && pos.length === 2 && pos.every(isNum), `${where}: "pos" klopt niet`);
    const out: NodeDict = { uid: n.id as number, type, args: args.map((a) => readArg(a, where)), pos: [...pos] };
    for (const k of ["w", "h"] as const) {
      const v = get(n, k);
      if (v === null) continue;
      need(isNum(v) && v > 0, `${where}: "${k}" klopt niet`);
      out[k] = v;
    }
    const flip = get(n, "flip"), rate = get(n, "rate"), params = get(n, "params"), synced = get(n, "synced");
    if (flip !== null) {
      need(typeof flip === "boolean", `${where}: "flip" is true of false`);
      out.flip = flip;
    }
    if (get(n, "label") !== null) {
      need(isStr(n.label), `${where}: "label" is geen tekst`);
      out.label = n.label;
    }
    if (get(n, "panel") !== null) {
      need(Array.isArray(n.panel) && n.panel.length === 2 && n.panel.every(isNum), `${where}: "panel" klopt niet`);
      out.panel = [...n.panel];
    }
    Object.assign(out, readOwn(n, where));
    if (rate !== null) {
      need(rate === "block" || rate === "sample", `${where}: "rate" is block of sample`);
      out.rate = rate;
    }
    if (!empty(params)) {
      need(isObj(params), `${where}: "params" klopt niet`);
      out.params = Object.fromEntries(Object.entries(params).map(([k, v]) => [k, readArg(v, where)]));
    }
    if (synced !== null) {
      need(isStr(synced), `${where}: "synced" klopt niet`);
      out.synced = synced;
    }
    if (has(n, "sub") || HAS_SUB.includes(spec.kind)) {
      need(HAS_SUB.includes(spec.kind), `${where}: deze box heeft geen inhoud`);
      out.sub = this.body(n, spec.kind, args, where);
    }
    return out;
  }

  private body(n: Obj, kind: string, args: unknown[], where: string): GraphDict {
    if (has(n, "sub")) return this.graph(n.sub, where);   // de inhoud staat in de box zelf
    if (kind === "expr") {
      const body = isStr(args[0]) ? exprBody(args[0]) : null;
      need(body, `${where}: de expressie is niet te lezen`);
      return structuredClone(body);
    }
    const name = args.find(isStr);
    need(kind === "sub" && name !== undefined && has(this.subs, name), `${where}: de inhoud ontbreekt`);
    need(!this.open.includes(name), `module ${name} bevat zichzelf`);
    this.open.push(name);
    const body = this.graph(this.subs[name], `module ${name}`);
    this.open.pop();
    const state = get(n, "state", {});
    need(isObj(state), `${where}: "state" klopt niet`);
    for (const [path, own] of Object.entries(state)) {
      let g: GraphDict | null | undefined = body, box: NodeDict | undefined;
      for (const i of path.split("/")) {               // een pad naar een box die er niet meer is telt niet
        box = g?.nodes.find((b) => String(b.uid) === i);
        g = box?.sub;
      }
      if (!box) continue;
      need(isObj(own), `${where}: "state" klopt niet`);
      setOwn(box, readOwn(own, where));
    }
    return body;
  }
}

/** Lezen met een nette melding als de patch te diep genest is (de stack is dan vol). */
function nested<T>(f: () => T): T {
  try { return f(); } catch (e) {
    if (e instanceof RangeError) throw new PatchFileError("de patch is te diep genest");
    throw e;
  }
}

/** De dict van een bestand -> een dict zoals Graph.fromDict hem leest (met de instellingen die erin staan). */
export function decode(f: unknown): GraphDict {
  need(isObj(f) && get(f, "format") === FORMAT && isId(get(f, "version")), "geen Direk-patch");
  const version = f.version as number, subs = get(f, "subs", {});
  need(version <= VERSION, `gemaakt met een nieuwere Direk (bestandsversie ${version}, deze editor kent ${VERSION})`);
  need(version !== 5, "een patch van voor de MIDI-kanalen 1 t/m 16: zet hem om met tools/convert_patches.py");
  need(version === VERSION || version === 6, `onbekende bestandsversie ${version}`);
  need(isObj(subs), "\"subs\" klopt niet");
  const out = nested(() => new Decoder(subs).graph(f, "de patch"));
  const board = get(f, "board");
  if (isStr(board) && board) out.board = board;
  for (const k of SETTINGS) { const v = get(f, k); if (isNum(v)) out[k] = v; }
  return out;
}

/** Lijkt de tekst op een .direk-bestand? (Of hij klopt, zegt loads.) */
export const isPatchText = (text: string): boolean => text.trimStart().startsWith("{") && text.slice(0, 200).includes(`"format": "${FORMAT}"`);

/** De tekst van een bestand -> een dict zoals Graph.fromDict hem leest. Gooit PatchFileError. */
export function loads(text: string): GraphDict {
  need(!text.trimStart().startsWith("#N canvas"), "een oude .pd-patch: zet hem om met tools/convert_patches.py");
  let f: unknown;
  try { f = nested(() => JSON.parse(text)); } catch (e) {
    throw e instanceof PatchFileError ? e : new PatchFileError(`geen Direk-patch (${(e as Error).message})`);
  }
  need(!(isObj(f) && !has(f, "format") && has(f, "nodes")), "een oude .json-patch: zet hem om met tools/convert_patches.py");
  return decode(f);
}
