/** Nodetypes en hun argumenten, zonder Graph (editor/nodespec.py): TYPES en LOOKUP (uit nodes.json, plus de types die alleen in de editor
 *  bestaan, zoals comment, for, lookup en bank), uitdrukkingen in argumenten, in-/uitgangen per box en MIDI-learn. */
import { evalText, ExprName, ExprUnsupported } from "./expr";
import { BOARD, channels, onBoard, type Way } from "./board";
import { SPEC, toRaw, type Spec, type StrDef } from "./protocol";
import { cmpSeq, pyFloat, type Link, type Uid } from "./py";
import type { Analysis, Graph } from "./graph";

export { toRaw };
export type { Spec };

/** Een argument in een box: getal, tekst, null (een lege plek: een pin) of een uitdrukking met parameters en loopvariabelen. */
export type Expr = { expr: string };
export type Arg = number | string | null | Expr;
export type Env = Map<string, number>;
export type Rate = "block" | "sample";
export interface Learn { kind: string; ch?: number; num?: number }
/** Een cel van een matrix: type, args en pos komen van de matrix zelf. */
export interface Cell { type?: number; args?: Arg[]; pos?: [number, number] | null; val?: number | null; learn?: Learn | null }
export interface GNode {
  type: number; args: Arg[]; pos: [number, number] | null;
  val?: number | null; w?: number; h?: number; flip?: boolean; label?: string; panel?: [number, number]; learn?: Learn | null; cells?: Cell[]; params?: Record<string, Arg>; synced?: string; rate?: Rate; sub?: Graph;
  hits?: number; touch?: number;           // bediening in de editor: klikteller van een trigger, laatst aangeraakte cel van een matrix
  cond?: Uid; gate?: boolean; follow?: boolean;   // alleen in de platte graph (zie flatten)
}

/** Een fout in de patch; uid is de box waar hij bij hoort (innerUid: de box in de platte graph, als uid de module-box is). */
export class GraphError extends Error {
  innerUid?: Uid;
  constructor(msg: string, public uid: Uid | null = null) { super(msg); }
}

export const TYPES = new Map<number, Spec>(SPEC.nodes.map((n) => [n.id, n]));
export const LOOKUP = new Map<string, Spec>();
for (const n of SPEC.nodes) if (!n.internal) for (const name of [n.name, ...n.aliases, ...n.legacy]) LOOKUP.set(name.toLowerCase(), n);

export const typeOf = (n: { type: number }): Spec => {
  const t = TYPES.get(n.type);
  if (!t) throw new Error(`onbekend type ${n.type}`);
  return t;
};
/** Een type op naam dat er zeker is. */
export const named = (name: string): Spec => {
  const t = LOOKUP.get(name) ?? SPEC.nodes.find((n) => n.name === name);
  if (!t) throw new Error(`onbekende node '${name}'`);
  return t;
};

// ---- types die alleen in de editor bestaan ----------------------------------------------------------------------------------
function own(id: number, cname: string, name: string, kind: string, names: string[], doc: string, more: Partial<Spec> = {}): Spec {
  const s: Spec = { id, cname, name, kind, aliases: [], legacy: [], targets: ["pc"], inputs: [], outs: [], args: [], strs: [], nums: [], imm: null, state: 0,
    immlen: 0, states: false, count: null, doc, out: "", ...more };
  TYPES.set(id, s);
  for (const n of names) LOOKUP.set(n, s);
  return s;
}

export const COMMENT = own(-1, "COMMENT", "comment", "comment", ["comment", "//"], "commentaar: tekst op het canvas (// tekst); gaat niet naar de MCU",
  { aliases: ["//"], strs: [{ name: "tekst", optional: true }] });
/** loop-box: binnenin staat een kopie; de compiler rolt hem uit. */
export const LOOP = own(-2, "LOOP", "for", "loop", ["for", "loop"],
  "loop-box: for i 0 8 herhaalt de inhoud voor i = 0..7 (de compiler maakt 8 kopieen). Een argument mag i gebruiken "
  + "(dac i+2); een inlet en outlet met dezelfde naam geven hun waarde door aan de volgende kopie (mix = mix + ...)",
  { aliases: ["loop"], strs: [{ name: "var" }], nums: [{ name: "van", default: 0 }, { name: "tot", default: 4 }] });
/** expressiebox: het tekstargument is de expressie, `sub` de nodes erin (zie boxtext.ts). */
export const EXPR = own(-3, "EXPR", "expr", "expr", ["expr"],
  "expressiebox: meerdere nodes op een regel: wrap(adc(0) + 5, change(), ). Een lege plek is een pin", { strs: [{ name: "expressie" }] });
export const PARAM = own(-4, "PARAM", "param", "param", ["param"],
  "parameter: [fb 0.5] of [n 5 * samplerate]; een vaste waarde (bij het compileren) die je overal met de naam "
  + "gebruikt waar een getal mag ([* fb], wrap(, , fb)), ook in modules. Heeft een uitgang, zoals een constante",
  { strs: [{ name: "naam" }], nums: [{ name: "waarde", default: 0 }], out: "de waarde van de parameter" });
export const LOOKUP_MAX = 128, BANK_MAX = 64;   // hoogstens zoveel waarden in een lookup, ingangen in een bank
/** lookup, bank en midi.sysexout: de compiler klapt ze open tot gewone nodes (macroSub in graph.ts). */
export const LOOKUP_NODE = own(-5, "LOOKUP", "lookup", "macro", ["lookup"],
  "vaste tabel: lookup 4 5 8 3 geeft bij idx 0 de 4, bij idx 1 de 5, enz. De waarden mogen ook parameters en "
  + "rekenen zijn (vast bij het compileren); idx wordt naar beneden afgerond, buiten de tabel de eerste of laatste waarde",
  { inputs: [{ name: "idx", default: 0, arg: false, doc: "plek in de tabel (afgerond naar beneden; buiten de tabel de eerste of laatste waarde)" }],
    outs: [{ name: "waarde", doc: "de waarde op plek idx" }, { name: "grootte", doc: "het aantal waarden" }], out: "de waarde op plek idx, en het aantal waarden" });
export const BANK = own(-6, "BANK", "bank", "macro", ["bank"],
  "buffer met een ingang per plek: bank naam 8 maakt buffer naam van 8 plekken en schrijft elke sample ingang k op "
  + "plek k. Lees hem met read naam (of bus.read, dsy.looper, ...); een aparte buffer met dezelfde naam mag niet",
  { strs: [{ name: "naam" }], nums: [{ name: "grootte", default: 8 }], out: "de grootte van de buffer" });
export const SYSEX_MAX = 254;                   // hoogstens zoveel bytes tussen F0 en F7
export const SYSEX_TEXT = own(-8, "SYSEX_TEXT", "midi.sysexout", "macro", ["midi.sysexout"],
  "stuurt sysex F0 ... F7 als een ingang verandert (en bij het laden): midi.sysexout(\"abc\", , 65, ) geeft "
  + "F0 'a' 'b' 'c' <in1> 65 <in2> F7. Tekst (ascii) en getallen staan vast, elke lege plek is een ingang; een "
  + "ingang wordt een byte (afgerond, begrensd op 0..127). Hoogstens 254 bytes");
/** if-box: een module die alleen rekent als zijn eerste ingang niet 0 is. */
export const IF = own(-9, "IF", "if", "if", ["if"],
  "if-box: de inhoud rekent alleen als de eerste ingang niet 0 is, anders kost hij geen cpu. Beslist een keer per tick "
  + "(de voorwaarde is block-rate). Staat hij uit, dan houden de uitgangen hun laatste waarde (ook audio) en blijft de "
  + "toestand erin bevroren; een dac erin zwijgt dan",
  { strs: [{ name: "naam", optional: true }], out: "de uitgangen van de inhoud ([out 0], [out 1], ...)" });

/** De audiokanalen naar hun koppeling, geteld vanaf 1: ac.in 1 is het eerste AC-gekoppelde kanaal van dit bord. */
const COUPLED: [number, string, "audio.in" | "audio.out"][] = [[-10, "ac.in", "audio.in"], [-11, "ac.out", "audio.out"], [-12, "dc.in", "audio.in"], [-13, "dc.out", "audio.out"]];
const HOW = { ac: "AC-gekoppeld (geen gelijkspanning, dus geen CV)", dc: "DC-gekoppeld (ook voor CV)" };
const wayOf = (name: string): Way => (name.endsWith("in") ? "in" : "out");
const ALIAS = new Map(COUPLED.map(([id, name, base]) => {
  const b = LOOKUP.get(base)!;
  const spec = own(id, name.toUpperCase().replace(".", "_"), name, "alias", [name], "", { inputs: b.inputs, outs: b.outs, out: b.out, nums: [{ name: "n", default: 1 }] });
  return [id, { spec, base: b, kind: name.slice(0, 2) as "ac" | "dc", nrs: [] as number[] }];
}));
onBoard(() => {
  for (const a of ALIAS.values()) {
    const way = wayOf(a.base.name), dir = way === "in" ? "audio-ingang" : "audio-uitgang", n = (a.nrs = channels(way).filter((c) => c.coupling === a.kind).map((c) => c.nr)).length, short = a.kind.toUpperCase();
    a.spec.doc = !n ? `${BOARD.name} heeft geen ${short}-gekoppelde ${dir}en`
      : `${dir} ${short}-gekoppeld ${n > 1 ? `1..${n}` : "1"}: hetzelfde als ${a.base.name} ${a.nrs.join(", ")}. ${HOW[a.kind]}${way === "out" ? "; geeft v door" : ""}`;
  }
});
/** Het nummer van een audiokanaal dat er niet is: geen bord heeft er zoveel, en de firmware maakt het stil. */
const NO_CHANNEL = SPEC.io.adc - 1;
/** ac.in 2 -> audio.in 1, dc.out 1 -> audio.out 2 (op een DXC Mother): zo kennen de compiler en de Daisy hem. */
export function unalias({ type, args }: Pick<GNode, "type" | "args">): Pick<GNode, "type" | "args"> {
  const a = ALIAS.get(type)!, slots = argSlots(a.spec).length, nr = args[slots] ?? a.spec.nums[0].default;
  return { type: a.base.id, args: [...Array.from({ length: slots }, (_, k) => args[k] ?? null), isNum(nr) ? a.nrs[nr - 1] ?? NO_CHANNEL : nr] };
}
/** Een node als ac.in die er op dit bord niet is. */
export const notHere = (spec: Spec): boolean => ALIAS.get(spec.id)?.nrs.length === 0;
/** De koppeling van een audiokanaal: "ac" of "dc"; null bij een andere box of een kanaal dat er niet is. */
export const coupling = (spec: Spec, nr: number): "ac" | "dc" | null => (/^(bus\.)?audio\./.test(spec.name) ? channels(wayOf(spec.name))[nr]?.coupling ?? null : null);
/** De audiokanalen die deze box noemt en die dit bord niet heeft: die zijn stil. Kanalen uit een uitdrukking zijn hier nog niet bekend. */
export function silentChannels(n: Pick<GNode, "type" | "args" | "sub">): number[] {
  if (n.sub && typeOf(n).kind === "expr") return [...n.sub.nodes.values()].flatMap(silentChannels);
  const spec = typeOf(n), al = ALIAS.get(spec.id), bus = spec.name.startsWith("bus.audio.");
  if (!al && !bus && spec.name !== "audio.in" && spec.name !== "audio.out") return [];
  const slots = bus ? 0 : argSlots(spec).length, count = al ? al.nrs.length : channels(wayOf(spec.name)).length;
  return n.args.slice(slots, bus ? undefined : slots + 1).concat(!bus && n.args.length <= slots ? al ? 1 : 0 : []).filter((v): v is number => isNum(v) && (al ? v > count : v >= count));
}
/** De keuzelijst achter audio.in, audio.out, ac.in, ... : de kanalen van dit bord. */
export function channelChoices(text: string): [text: string, doc: string][] {
  const m = /^\s*([^\s(]+)\s+(\d*)$/.exec(text), spec = m ? LOOKUP.get(m[1].toLowerCase()) : undefined, al = spec && ALIAS.get(spec.id);
  if (!m || !spec || (!al && spec.name !== "audio.in" && spec.name !== "audio.out")) return [];
  return channels(wayOf(spec.name)).filter((c) => !al || c.coupling === al.kind)
    .map((c, k): [string, string] => [String(al ? k + 1 : c.nr), `${c.label}, ${c.coupling.toUpperCase()}-gekoppeld`]).filter(([nr]) => nr.startsWith(m[2])).map(([nr, doc]) => [`${m[1]} ${nr}`, doc]);
}

// ---- types van de compiler ----------------------------------------------------------------------------------------------------
export const IF_SKIP = named("if.skip"), IF_HOLD = named("if.hold");       // slaat de inhoud over; houdt dan de laatste waarde vast
export const IDLE_SKIP = named("idle.skip");                              // slaat bediening en MIDI over zolang er niets binnenkomt
export const BIND = named("midi.bind"), BINDC = named("midi.bindc");      // MIDI-learn op een bedieningsbox, op een cel van een matrix
export const GRID_READ = named("grid.read"), GRID_WRITE = named("grid.write");   // read en write op een matrix
export const TMP_GET = named("tmp.get"), TMP_PUT = named("tmp.put");      // tijdelijke buffer -> cel in een eiland, en terug
export const ZS = named("z.blk");                                         // z buiten een lus (met toestand)
export const DELAY_RD = SPEC.nodes.find((n) => n.name === "dsy.delay.rd")!, DELAY_WR = named("delay.wr");   // delay in een lus: lezen, schrijven
export const DELAY_ID = named("dsy.delay").id;
export const ZB_RD = named("zb.rd"), ZB_WR = named("zb.wr");              // draad met blokvertraging: lezen, schrijven
export const ZB_WORDS = 2 + SPEC.limits.block_max;                        // pool-woorden per blokdraad
export const ZB_IDS = 1e9;                                                // nummers van de delen van blokdraden in de compiler (negatief)
export const IF_FREE = new Set(["buffer", "samplerate", "blocksize"]);    // vaste waarden: die staan er ook als de if nog nooit aan is geweest
export const LIM = SPEC.limits, IO = SPEC.io;
export const NBUF = LIM.buffers, BUF_MAX = (1 << 24) - 1;                 // aantal buffers; grootste buffer (24 bit in de instructie)
export const FAST_OBJ = 4096;                                             // objecten tot zo groot (bytes) gaan liefst in het snelle deel
export const MAXCH = 64;                                                  // kanalen van een multikanaals draad
export const MAX_LOOP = 256, LOOP_MUL = 1000;                             // kopieen per loop-box; hun nummering in de platte graph

/** Namen die in een parameter of argument altijd bestaan. */
export const SYSTEM_CONSTS: Env = new Map([["samplerate", 48000], ["blocksize", 48]]);
export const AUDIO_DEFAULT: [number, number] = [48000, 48];
export function setAudio(rate: number, block: number) {
  SYSTEM_CONSTS.set("samplerate", rate).set("blocksize", block);
}

/** Een draad naar in/feedback van een delay bepaalt de volgorde niet: de delay leest eerst en schrijft later. */
export const DELAY_LATE = [0, 2];
export const delayLate = (g: Graph, l: Link): boolean => g.node(l[1]).type === DELAY_ID && DELAY_LATE.includes(l[2]);

// ---- uitdrukkingen --------------------------------------------------------------------------------------------------------------
export const isExpr = (a: unknown): a is Expr => typeof a === "object" && a !== null && "expr" in a;
const isStr = (a: unknown): a is string => typeof a === "string";
const isNum = (a: unknown): a is number => typeof a === "number";

/** env null: onbekende namen tellen als 0 (om te controleren zonder loop eromheen). */
export function evalExpr(text: string, env: Env | null = null): number {
  try {
    return evalText(text, (id) => {
      if (!env) return 0;
      const v = env.get(id);
      if (v === undefined) throw new ExprName(id);
      return v;
    });
  } catch (e) {
    if (e instanceof ExprName) throw new GraphError(`'${e.id}' heeft hier geen waarde (geen parameter of loopvariabele met die naam)`);
    if (e instanceof ExprUnsupported) throw new GraphError(`'${text}': alleen getallen, parameters, loopvariabelen, + - * / % en haakjes`);
    throw new GraphError(`'${text}' is geen geldige uitdrukking`);
  }
}

const NAME_IN_EXPR = /(?<![\p{L}\p{N}_.])[A-Za-z_][\p{L}\p{N}_]*(?![\p{L}\p{N}_(])/gu;
/** Argument a met de namen uit `values` ingevuld; blijft er geen naam over, dan een getal. */
export function substExpr(a: Arg, values: Map<string, number | Expr>): Arg {
  if (!isExpr(a) || !values.size) return a;
  const t = a.expr.replace(NAME_IN_EXPR, (m) => {
    const v = values.get(m);
    return v === undefined ? m : isExpr(v) ? `(${v.expr})` : pyFloat(v);
  });
  try { return evalExpr(t, new Map()); } catch (e) {
    if (e instanceof GraphError) return { expr: t };
    throw e;
  }
}

export const argValue = (a: Arg, env: Env | null = null): number | string | null => (isExpr(a) ? evalExpr(a.expr, env) : a);
/** Een argument dat een getal moet zijn. */
export function numArg(a: Arg | undefined, env: Env | null = null): number {
  if (a === undefined) throw new RangeError("argument ontbreekt");
  const v = argValue(a, env);
  if (!isNum(v)) throw new TypeError("geen getal");
  return v;
}

export const strsOf = (args: Arg[]): string[] => args.filter(isStr);
export const numsOf = (args: Arg[]): (number | null | Expr)[] => args.filter((a): a is number | null | Expr => !isStr(a));
/** Het eerste tekstargument (naam van een module, inlet, buffer), of null. */
export const firstStr = (n: { args: Arg[] }): string | null => n.args.find(isStr) ?? null;
export const portName = (g: Graph, u: Uid): string | null => firstStr(g.node(u));

/** Leidende tekstargumenten (buffernaam, modus) en de getallen erachter (een uitdrukking telt als 0). */
export function splitArgs(args: Arg[]): [string[], (number | null)[]] {
  const v = args.map((a) => argValue(a));
  let k = 0;
  while (k < v.length && isStr(v[k])) k++;
  return [v.slice(0, k) as string[], v.slice(k) as (number | null)[]];
}
/** Het eerste tekstargument vooraan (een buffernaam). */
export const bufName = (n: { args: Arg[] }): string => splitArgs(n.args)[0][0];

// ---- matrices ---------------------------------------------------------------------------------------------------------------------
export const GRID_OUT = 4;                      // uitgangscellen voor de cellen van de matrix: rij, kolom, waarde, index
export const GRID_IN = 4;                       // ingangen: rij, kolom, waarde, index
const GRID_ORDER = ["row", "col"];              // de nummering van de cellen: rij voor rij (standaard) of kolom voor kolom
type HasArgs = { args: Arg[] };

/** Naam (of null) en nummering van een matrix: de woorden vooraan, knobs steps col 4 2. */
export function gridWords(n: HasArgs): [string | null, string] {
  const strs = strsOf(n.args);
  const order = strs.length && GRID_ORDER.includes(strs[strs.length - 1]) ? strs.pop()! : "row";
  return [strs[0] ?? null, order];
}

export function gridShape(n: HasArgs): [number, number] {
  const v = numsOf(n.args).slice(0, 2).filter(isNum).map(Math.trunc);
  const [r, c] = v.length > 1 ? v : v.length ? [1, v[0]] : [1, 4], rows = Math.max(1, Math.min(MAXCH, r));
  return [rows, Math.max(1, Math.min(Math.floor(MAXCH / rows), c))];
}
export const gridCount = (n: HasArgs): number => { const [r, c] = gridShape(n); return r * c; };

/** (rij, kolom) van cel k. */
export function gridPlace(n: HasArgs, k: number): [number, number] {
  const [rows, cols] = gridShape(n);
  return gridWords(n)[1] === "row" ? [Math.floor(k / cols), k % cols] : [k % rows, Math.floor(k / rows)];
}
export function gridIndex(n: HasArgs, row: number, col: number): number {
  const [rows, cols] = gridShape(n);
  return gridWords(n)[1] === "row" ? row * cols + col : col * rows + row;
}

/** De cellen van matrix `old` in de nummering van `now`: elke cel houdt zijn stand op dezelfde plek. */
export function renumberCells(cells: Cell[], old: HasArgs, now: HasArgs): Cell[] {
  if (!cells.length || gridWords(old)[1] === gridWords(now)[1] || cmpSeq(gridShape(old), gridShape(now))) return cells;
  return Array.from({ length: gridCount(now) }, (_, k) => cells[gridIndex(old, ...gridPlace(now, k))] ?? {});
}

/** De cellen van een matrix als gewone nodes, bijgewerkt naar het type, aantal en bereik van nu. */
export function gridCells(n: GNode): GNode[] {
  const count = gridCount(n), cells = (n.cells ??= []);
  cells.length = Math.min(cells.length, count);
  while (cells.length < count) cells.push({});
  const type = named(typeOf(n).grid!).id, args = numsOf(n.args).slice(2);
  for (const c of cells) { c.type = type; c.args = args; c.pos = n.pos; }
  return cells as GNode[];
}

/** Cel k, zonder de andere bij te werken. */
export function gridCell(n: GNode, k: number): GNode {
  if (n.cells?.length !== gridCount(n)) return gridCells(n)[k];
  const c = n.cells[k];
  c.type = named(typeOf(n).grid!).id; c.args = numsOf(n.args).slice(2); c.pos = n.pos;
  return c as GNode;
}

/** De stand om te bewaren, of null: een ingedrukte momentary is weer los als je hem laadt. */
export const keptVal = (n: GNode, spec: Spec): number | null => (spec.widget === "momentary" ? null : n.val ?? null);

/** Stand en MIDI-learn van de cellen van een matrix, om op te slaan ([] bij een andere box). */
export function cellsDict(n: GNode): Cell[] {
  if (!typeOf(n).grid) return [];
  return gridCells(n).map((c) => {
    const val = keptVal(c, typeOf(c)), out: Cell = {};
    if (val !== null) out.val = val;
    if (c.learn) out.learn = { ...c.learn };
    return out;
  });
}

// ---- standen van een toggle ---------------------------------------------------------------------------------------------------------
export const STATES_MAX = 64;
export const STATE_OUT = 1;                     // de cel met de stand, achter de uitgang

/** De waarden van de standen van een toggle of een matrix van toggles; [] is gewoon 0 en 1. */
export const statesOf = (n: HasArgs, spec: Spec): Arg[] => (!spec.states ? [] : spec.grid ? numsOf(n.args).slice(2) : n.args);
/** Drie of meer standen: een schuifregelaar in plaats van een drukknop. */
export const isStepped = (n: HasArgs, spec: Spec): boolean => statesOf(n, spec).length > 2;
export const stateIndex = (v: number, n: number): number => (v >= n ? n - 1 : v >= 1 ? Math.trunc(v) : 0);

export function statesError(spec: Spec, states: Arg[]): string | null {
  const name = spec.name, size = spec.grid ? "2 2 " : "";
  if (states.some((a) => a === null || isStr(a))) return `${name}: de standen zijn getallen, bijv. ${name} ${size}0 5 7`;
  if (states.length === 1) return `${name}: geef minstens twee standen, bijv. ${name} ${size}0 5`;
  return states.length > STATES_MAX ? `${name}: hoogstens ${STATES_MAX} standen` : null;
}

// ---- bediening ------------------------------------------------------------------------------------------------------------------------
export const VALUE_WIDGETS = ["slider", "knob", "toggle", "num", "momentary"];   // bedieningsboxen met een stand (val) in hun eigen cel
export const isValueWidget = (w: string | undefined): boolean => !!w && VALUE_WIDGETS.includes(w);
export const LEARN_WIDGETS = ["slider", "knob", "num", "toggle", "trigger", "momentary"];
export const NOTE_WIDGETS = ["toggle", "trigger", "momentary"];                   // knoppen: die leren een noot
/** De soort uit `learn` -> bron van midi.bind. */
export const BIND_SRC: Record<string, number> = { cc: 0, bend: 1, nrpn: 2, note: 4, at: 5, pat: 6, prog: 7 };
export const NO_NUM = ["bend", "at", "prog"];                                     // berichten zonder nummer
export const NO_LIMIT = 3e38;                                                     // bovengrens van een matrix met alleen een ondergrens
export const learnKinds = (widget: string): string[] => (NOTE_WIDGETS.includes(widget) ? ["note"] : Object.keys(BIND_SRC));

export function sliderLimits(n: HasArgs, spec: Spec): [number, number] {
  return [(n.args[0] ?? spec.inputs[0].default) as number, (n.args[1] ?? spec.inputs[1].default) as number];
}

/** Kromme en stapgrootte van een slider of knob: [1, 0] is recht en traploos. */
export function shapeOf(n: HasArgs, spec: Spec): [number, number] {
  if (spec.widget !== "slider" && spec.widget !== "knob") return [1, 0];
  const v = numsOf(n.args), at = (k: number, dflt: number) => (isNum(v[k]) ? (v[k] as number) : dflt);
  return [at(2, 1), at(3, 0)];
}
/** De waarde bij een plek t (0..1) op een slider of knob, zoals midi.bind op de MCU: eerst de kromme, dan hele stappen vanaf lo. */
export function valueAt(t: number, [lo, hi]: [number, number], [curve, step]: [number, number]): number {
  const v = lo + Math.min(1, Math.max(0, t)) ** curve * (hi - lo);
  if (step <= 0) return v;
  const most = Math.floor(Math.abs(hi - lo) / step + 1e-6), k = Math.floor(Math.abs(v - lo) / step + 0.5);
  return pyFix(lo + (hi < lo ? -step : step) * Math.min(k, most));
}
const pyFix = (v: number): number => Number(v.toPrecision(12));    // 0.1 * 3 is 0.3
/** Andersom: de plek (0..1) van een waarde. */
export const placeOf = (v: number, [lo, hi]: [number, number], [curve]: [number, number]): number =>
  (hi === lo ? 0 : Math.min(1, Math.max(0, (v - lo) / (hi - lo))) ** (1 / curve));

/** Zet de stand van een slider of knob (of van de cellen van een matrix) op een hele stap, als de stapgrootte een getal is. */
export function snapValue(n: GNode, spec: Spec) {
  for (const c of spec.grid ? gridCells(n) : [n]) {
    const s = typeOf(c), shape = shapeOf(c, s), lims = shape[1] > 0 && !c.args.slice(0, 2).some(isExpr) ? widgetLimits(c, s) : null;
    if (lims && (c.val ?? null) !== null) c.val = valueAt(placeOf(c.val!, lims, shape), lims, shape);
  }
}

function shapeError(name: string, curve: Arg | undefined, step: Arg | undefined): string | null {
  if (isNum(curve) && curve <= 0) return `${name}: de kromme is groter dan 0 (1 = recht, 3 = fijner aan de onderkant)`;
  return isNum(step) && step < 0 ? `${name}: de stapgrootte is 0 (traploos) of meer` : null;
}

/** (min, max) van een bedieningsbox, of null zonder grenzen. */
export function widgetLimits(n: HasArgs, spec: Spec): [number, number] | null {
  if (spec.widget === "toggle" && isStepped(n, spec)) return [0, n.args.length - 1];
  if (spec.widget === "slider" || spec.widget === "knob") return sliderLimits(n, spec);
  if (spec.widget !== "num" || (n.args[0] ?? null) === null) return null;
  return [n.args[0] as number, (n.args[1] ?? Infinity) as number];
}

export function gridLimits(n: HasArgs, spec: Spec): [number, number] {
  const l = widgetLimits({ args: numsOf(n.args).slice(2, 4) }, named(spec.grid!));
  return l ? [l[0], Math.min(NO_LIMIT, l[1])] : [0, 0];
}

/** Waarde van een const-box (het argument) of een bedieningsbox (de stand, binnen zijn grenzen). */
export function constValue(n: GNode, spec: Spec): number {
  const w = spec.widget;
  if (w === "toggle") return n.args.length ? stateIndex(n.val ?? 0, n.args.length) : n.val ? 1 : 0;
  if (w === "momentary") return n.val ? 1 : 0;
  if (isValueWidget(w)) {
    const lims = widgetLimits(n, spec), v = n.val ?? null;
    if (!lims) return v ?? 0;
    return v === null ? lims[0] : Math.max(Math.min(...lims), Math.min(Math.max(...lims), v));
  }
  return (n.args.length ? n.args[0] : spec.args[0].default) as number;
}

/** (kanaal, nummer, modus, lo, hi, kromme, stapgrootte) van midi.bind, of null. modus = bron + 8 x actie (0 schalen naar lo..hi, 1 de volgende van hi standen,
 *  2 trigger-teller, 3 ruwe waarde). */
export function midiBind(n: GNode, spec: Spec): number[] | null {
  const w = spec.widget, lr = n.learn;
  if (!w || !LEARN_WIDGETS.includes(w) || !lr) return null;
  const kind = lr.kind, stepped = w === "toggle" && isStepped(n, spec);
  if (!stepped && !learnKinds(w).includes(kind)) return null;
  const ch = Math.min(Math.max(Math.trunc(lr.ch ?? 1), 1), 16), num = NO_NUM.includes(kind) ? 0 : Math.trunc(lr.num ?? 0);
  if (stepped && kind !== "note") return [ch, num, BIND_SRC[kind], 0, n.args.length, 1, 0];
  if (w === "toggle") return [ch, num, 3 + 8, 0, stepped ? n.args.length : 2, 1, 0];
  if (w === "trigger") return [ch, num, 3 + 16, 0, 1, 1, 0];
  if (w === "momentary") return [ch, num, 3 + 24, 0, 1, 1, 0];                    // 1 zolang de noot ingedrukt is
  const lims = widgetLimits(n, spec);
  return !lims || lims[1] === Infinity ? [ch, num, BIND_SRC[kind] + 24, 0, 1, 1, 0] : [ch, num, BIND_SRC[kind], ...lims, ...shapeOf(n, spec)];
}

// ---- block-rate (blokdeel): een tweede samplerate, een tick per blok -----------------------------------------------------------------------
// Een box met alleen block-rate ingangen draait in het blokdeel (eerst, een keer per tick). Zie DESIGN.md, Block-rate.
const CTRL_SOURCES = new Set(["slider", "knob", "samplerate", "blocksize", "midi.cc", "midi.note", "midi.keys", "midi.bend", "midi.nrpn"]);
/** Boxen met toestand die op hun ingangen reageren. */
const CTRL_EVENT = new Set(["toggle", "trigger", "momentary", "counter", "acc", "sah", "latch", "delta", "change", "posdelta", "negdelta", "z",
  "midi.ccout", "midi.noteout", "midi.nrpnout"]);
const GRID_NAMES = new Set(SPEC.nodes.filter((n) => n.grid).map((n) => n.name));
/** Altijd in het blokdeel, ook met een audio-ingang (die levert dan zijn laatste sample). */
const MIDI_BLOCK = new Set(["midi.in", "midi.clock", "midi.cc", "midi.note", "midi.keys", "midi.bend", "midi.nrpn", "midi.ccout", "midi.noteout", "midi.nrpnout",
  "midi.sysexoutbuf", "digital.in", "digital.out", "analog.in", "analog.out"]);
const NO_BLOCK = new Set(["audio.in", "audio.out", "usb.in", "usb.out", "delay.wr", "zb.rd", "zb.wr", "z.blk", "tmp.get", "tmp.put", "meter"]);
const CTRL_PURE = new Set(["+", "-", "*", "/", "%", "neg", "abs", "==", "!=", "<", ">", "<=", ">=", "&&", "||", "!", "&", "|", "^", "~", "<<", ">>", "?", "min", "max",
  "clip", "wrap", "fold", "scale", "sin", "mtof", "s2ms", "ms2s", "ms2hz", "hz2ms", "s2hz", "hz2s", "num", "buffer", "gate", "selector"]);
/** Wat alleen verandert door MIDI of de editor (idle.skip). */
export const IDLE_OK = new Set([...CTRL_SOURCES, ...CTRL_PURE, "toggle", "trigger", "momentary", ...GRID_NAMES]);

export const isDsp = (s: Spec): boolean => !!s.dsp;
export const hasSub = (s: Spec): boolean => ["sub", "loop", "expr", "if"].includes(s.kind);

/** Mag deze box met de hand naar deze rate geforceerd worden? */
export function canForce(spec: Spec, rate: Rate): boolean {
  if (spec.kind === "alias") return rate === "sample";
  if (hasSub(spec) || (spec.kind === "macro" && !spec.name.startsWith("midi."))) return true;   // geeft zijn rate door aan alles erin
  if (spec.internal || ["const", "comment", "port", "param", "virtual", "macro"].includes(spec.kind) || MIDI_BLOCK.has(spec.name) || GRID_NAMES.has(spec.name)) return false;
  return rate === "sample" || (!isDsp(spec) && !NO_BLOCK.has(spec.name));
}

export const mcRole = (s: Spec): string | null => s.mc?.role ?? null;             // "chan", "combine" of "split"
export const baseName = (s: Spec): string => (mcRole(s) === "chan" ? s.mc!.base : s.name);

/** De boxen die block-rate zijn: een bron, of een box waarvan alle ingangen uit het blokdeel komen (via een gewone, niet vertraagde draad).
 *  read, write en midi.sysexoutbuf alleen op een buffer die uitsluitend vanuit het blokdeel beschreven wordt. */
export function controlRate(g: Graph, an: Analysis, nodes: Map<Uid, GNode>, specOf: Map<Uid, Spec>): Set<Uid> {
  const pos = new Map(an.order.map((u, k) => [u, k])), ins = new Map<Uid, Link[]>();
  for (const l of g.links) push(ins, l[1], l);
  const buf = (u: Uid) => bufName(nodes.get(u)!), spec = (u: Uid) => specOf.get(u)!;
  const names = new Map(an.order.map((u) => [u, baseName(spec(u))]));
  const writes = new Map<string, Uid[]>(), sizes = new Map<string, number>(), dspbufs = new Set<string>();
  let safe = new Set<string>();
  for (const u of an.order) {
    const name = names.get(u)!;
    if (name === "write") push(writes, buf(u), u);
    if (name === "write" || name === "read" || name === "midi.sysexoutbuf") safe.add(buf(u));
    if (isDsp(spec(u)) && spec(u).strs.length) dspbufs.add(buf(u));
    if (name === "buffer") {
      const n = splitArgs(nodes.get(u)!.args)[1][0];
      if (isNum(n)) sizes.set(buf(u), n);
      else sizes.delete(buf(u));
    }
  }
  for (const b of dspbufs) safe.delete(b);
  // Een write op een vaste plek mag ook in het blokdeel als andere writes in die buffer per sample draaien, zolang elke write in die
  // buffer een eigen vaste plek heeft. Een DaisySP-object op de buffer kan overal schrijven: dan niet.
  const constIndex = (u: Uid): number | null => {
    const l = ins.get(u)?.find((x) => x[2] === 0);
    if (!l) return 0;
    const a = spec(l[0]).kind === "const" ? nodes.get(l[0])!.args[0] : null;
    return isNum(a) ? Math.floor(a) : null;
  };
  const fixed = new Set<Uid>();
  for (const [b, ws] of writes) {
    const idx = ws.map(constIndex), n = sizes.get(b);
    if (dspbufs.has(b) || n === undefined || idx.some((i) => i === null || i < 0 || i >= n)) continue;
    ws.forEach((w, k) => { if (idx.filter((i) => i === idx[k]).length === 1) fixed.add(w); });
  }
  const always = new Set<Uid>(), sample = new Set<Uid>();
  for (const u of an.order) {
    const rate = nodes.get(u)!.rate, name = names.get(u)!, forced = (rate === "block" || rate === "sample") && canForce(spec(u), rate);
    if (MIDI_BLOCK.has(name) || GRID_NAMES.has(name) || (forced && rate === "block")) always.add(u);
    if (forced && rate === "sample") sample.add(u);
  }
  for (;;) {
    const ctrl = new Set(always);
    for (const u of an.order) {
      if (ctrl.has(u) || sample.has(u)) continue;
      const ok = (ins.get(u) ?? []).every((l) => (spec(l[0]).kind === "const" || (ctrl.has(l[0]) && pos.get(l[0])! < pos.get(u)! && !an.broken.has(l)))
        && !g.blockDelays.has(l));
      if (!ok) continue;
      const name = names.get(u)!, bufop = name === "read" || name === "write" || name === "midi.sysexoutbuf";
      if (CTRL_SOURCES.has(name) || CTRL_PURE.has(name) || CTRL_EVENT.has(name) || (bufop && safe.has(buf(u))) || fixed.has(u)) ctrl.add(u);
    }
    const still = new Set([...safe].filter((b) => (writes.get(b) ?? []).every((w) => ctrl.has(w))));
    if (still.size === safe.size) return ctrl;
    safe = still;
  }
}

export function push<K, V>(m: Map<K, V[]>, k: K, v: V) {
  const a = m.get(k);
  if (a) a.push(v);
  else m.set(k, [v]);
}

/** Boxen waarvan de waarde in hun eigen cel staat en door de editor geschreven wordt; niet een num met een draad (follow). */
export const holdsValue = (n: GNode, spec: Spec): boolean => spec.kind === "const" || (isValueWidget(spec.widget) && !n.follow);

// ---- argumenten controleren --------------------------------------------------------------------------------------------------------------
const notInt = (v: unknown): boolean => !isNum(v) || v !== Math.trunc(v);

export function strsError(spec: Spec, strs: string[]): string | null {
  const defs = spec.strs, name = spec.name;
  if (spec.grid) {
    return strs.length > 2 || (strs.length === 2 && (GRID_ORDER.includes(strs[0]) || !GRID_ORDER.includes(strs[1])))
      ? `${name}: vooraan een naam en/of row of col, bijv. ${name} steps col 4 2` : null;
  }
  if (!defs.length) return strs.length ? `${name} heeft geen tekstargumenten` : null;
  if (strs.length > defs.length) return `${name}: te veel woorden (verwacht ${defs.map((d) => d.name).join(" ")})`;
  if (!strs.length) return defs[0].optional ? null : `${name}: geef een ${defs[0].name}`;
  const bad = strs.findIndex((v, i) => defs[i].choices && !defs[i].choices!.includes(v));
  return bad < 0 ? null : `${name}: ${defs[bad].name} moet ${defs[bad].choices!.join(", ")} zijn`;
}

export function bufMode(spec: Spec, strs: string[]): number {
  const d: StrDef = spec.strs[1], k = d.choices!.indexOf(strs.length > 1 ? strs[1] : d.default!);
  if (k < 0) throw new Error("onbekende modus");
  return k;
}

/** Argumenten per kanaal van een 'chan'-box; zonder argumenten een kanaal met 0. */
export function mcChannels(n: HasArgs, spec: Spec): number[] {
  const nums = splitArgs(n.args)[1] as number[];
  if (spec.mc!.param === "buf") return Array(Math.trunc(nums.length ? nums[0] : spec.nums[0].default)).fill(0);
  return nums.length ? nums : [0];
}

function channelError(spec: Spec, args: Arg[]): string | null {
  const slots = spec.name.startsWith("midi.") ? argSlots(spec) : [];
  if (!slots.length || spec.inputs[slots[0]].name !== "ch") return null;
  const v = numsOf(args)[0] ?? null;
  return v === null || isExpr(v) || (v === Math.trunc(v) && v >= 1 && v <= 16) ? null : `${spec.name}: kanaal 1 t/m 16`;
}

/** Melding als de argumenten van lookup, bank of midi.sysexout niet kloppen. partial: de box wordt nog getypt. */
export function macroError(spec: Spec, args: Arg[], partial = false): string | null {
  const strs = strsOf(args), nums = numsOf(args);
  if (spec === LOOKUP_NODE) {
    if (strs.length) return "lookup: alleen getallen (of parameters), bijv. lookup 4 5 8 3";
    if (!nums.length && !partial) return "lookup: geef de waarden, bijv. lookup 4 5 8 3";
    if (nums.length > LOOKUP_MAX) return `lookup: hoogstens ${LOOKUP_MAX} waarden`;
    return nums.includes(null) ? "lookup: geen lege plekken in de waarden" : null;
  }
  if (spec === SYSEX_TEXT) {
    if (!args.length) return "midi.sysexout: geef tekst, bytes en/of lege plekken (ingangen), bijv. midi.sysexout(\"abc\", )";
    const bad = strs.find((s) => [...s].some((c) => c.codePointAt(0)! > 127));
    if (bad !== undefined) return `midi.sysexout: alleen ascii-tekens (0..127) in "${bad}"`;
    if (nums.some((a) => a !== null && !isExpr(a) && (notInt(a) || a < 0 || a > 127))) return "midi.sysexout: een vaste byte is een heel getal 0 t/m 127";
    return strs.reduce((s, x) => s + x.length, 0) + nums.length > SYSEX_MAX ? `midi.sysexout: hoogstens ${SYSEX_MAX} bytes` : null;
  }
  if (spec === BANK) {
    if (args.length && !isStr(args[0])) return "bank: eerst de naam, bijv. bank seq 8";
    const err = strs.length || !partial ? strsError(spec, strs) : null;
    if (err) return err;
    if (nums.length > 1) return "bank: naam en grootte, bijv. bank seq 8";
    if (nums.length && (notInt(nums[0]) || (nums[0] as number) < 1 || (nums[0] as number) > BANK_MAX)) return `bank: grootte 1 t/m ${BANK_MAX} (een heel getal)`;
  }
  return null;
}

export function bankSize(n: HasArgs): number {
  const v = numsOf(n.args)[0];
  return Math.max(1, Math.min(BANK_MAX, Math.trunc(isNum(v) ? v : BANK.nums[0].default)));
}

// ---- in- en uitgangen van een module ------------------------------------------------------------------------------------------------------
/** Het nummer van een inlet/outlet, of null (nog niet genummerd). */
export function portNr(n: HasArgs): number | null {
  const v = n.args.find(isNum);
  return v === undefined ? null : Math.trunc(v);
}

/** De inlet- of outlet-boxen van een module op nummer; zonder nummer komen ze erachter, van links naar rechts. */
export function portsOf(sub: Graph, kind: "inlet" | "outlet"): Uid[] {
  const items = [...sub.nodes].filter(([, n]) => typeOf(n).name === kind)
    .map(([u, n]) => { const k = portNr(n); return { u, k: [k === null, k ?? 0, n.pos ? n.pos[0] : 0, u] as const }; });
  return items.sort((a, b) => cmpSeq(a.k, b.k)).map((x) => x.u);
}

/** Geeft inlets/outlets zonder nummer er een: na de genummerde, van links naar rechts. */
export function numberPorts(g: Graph, deep = true) {
  for (const kind of ["inlet", "outlet"] as const) {
    const uids = portsOf(g, kind), used = new Set(uids.map((u) => portNr(g.node(u))));
    let k = 0;
    for (const u of uids) {
      const n = g.node(u);
      if (portNr(n) !== null) continue;
      while (used.has(k)) k++;
      n.args = [...strsOf(n.args), k];
      used.add(k);
    }
  }
  if (deep) for (const n of g.nodes.values()) if (n.sub) numberPorts(n.sub);
}

/** Een melding als de nummers van de inlets/outlets niet 0, 1, 2, ... zijn, of null. */
export function portProblem(sub: Graph): string | null {
  for (const [kind, word] of [["inlet", "in"], ["outlet", "out"]] as const) {
    const nrs = portsOf(sub, kind).map((u) => portNr(sub.node(u))).filter((k): k is number => k !== null);
    const dup = nrs.find((k) => nrs.indexOf(k) !== nrs.lastIndexOf(k));
    if (dup !== undefined) return `twee keer [${word} ${dup}]`;
    const gap = nrs.findIndex((_, k) => !nrs.includes(k));
    if (gap >= 0) return `[${word} ${gap}] ontbreekt`;
  }
  return null;
}

export function gridError(spec: Spec, all: Arg[]): string | null {
  const name = spec.name, args = numsOf(all);
  if (args.slice(0, 2).some((a) => notInt(a) || (a as number) < 1)) return `${name}: rijen en kolommen zijn hele getallen vanaf 1`;
  if (spec.states) {
    const err = statesError(spec, args.slice(2));
    if (err) return err;
  } else if (args.length > spec.nums.length) return `${name}: hoogstens ${spec.nums.length} getallen: ${spec.nums.map((d) => d.name).join(", ")}`;
  const err = spec.nums.length > 4 ? shapeError(name, args[4], args[5]) : null;
  if (err) return err;
  return args.length && (args.slice(0, 2) as number[]).reduce((a, b) => a * b, 1) > MAXCH ? `${name}: hoogstens ${MAXCH} cellen` : null;
}

export const countMax = (s: Spec): number => (s.count === "in" ? s.inputs.length - 1 : s.outs.length);

/** Melding als het aantal in- of uitgangen van een selector of gate niet kan (of de maat van een matrix), of null. */
export function countError(spec: Spec, args: Arg[]): string | null {
  if (spec.grid) return gridError(spec, args);
  if (spec.states) return statesError(spec, args);
  if (spec.widget === "slider" || spec.widget === "knob") return shapeError(spec.name, args[2], args[3]);
  const al = ALIAS.get(spec.id), nr = al && args[argSlots(spec).length];
  if (al && isNum(nr) && (notInt(nr) || nr < 1 || nr > NO_CHANNEL)) return `${spec.name}: kies ${al.nrs.length ? `1 t/m ${al.nrs.length}` : "een kanaal vanaf 1"}`;
  if (spec.name === "digital.in" && args.length > 1 && ![-1, 0, 1].includes(args[1] as number) && !isExpr(args[1])) return "digital.in: pull is 1 (pull-up), -1 (pull-down) of 0 (geen)";
  if (spec.count && args.length && (notInt(args[0]) || (args[0] as number) < 1 || (args[0] as number) > countMax(spec)))
    return `${spec.name}: kies 1 t/m ${countMax(spec)} ${spec.count === "in" ? "ingangen" : "uitgangen"}`;
  return null;
}

const boxCount = (n: HasArgs, spec: Spec): number => (n.args.length && countError(spec, n.args) === null ? Math.trunc(n.args[0] as number) : spec.nums[0].default);

export function nInputsOf(n: GNode, spec: Spec): number {
  if (spec.hidden_inputs) return spec.level_in ? 1 : 0;              // grenzen zijn alleen argumenten; een slider heeft wel een signaalingang
  if (hasSub(spec)) return portsOf(n.sub!, "inlet").length;
  if (mcRole(spec) === "combine") return Math.trunc(n.args.length ? numArg(n.args[0]) : spec.args[0].default);
  if (spec === BANK) return bankSize(n);
  if (spec === SYSEX_TEXT) return n.args.filter((a) => a === null).length;
  if (spec.states) return spec.inputs.length - (isStepped(n, spec) ? 0 : 1);   // de keuze van de stand alleen bij drie of meer
  if (spec.grid) return GRID_IN;
  if (spec.count === "in") return 1 + boxCount(n, spec);              // selector: de keuze en n signalen
  return spec.inputs.length;
}

/** Een slider of getalbox met een draad op zijn ingang: hij toont die waarde en is niet te bedienen. */
export const isLevel = (g: Graph, u: Uid): boolean => !!typeOf(g.node(u)).level_in && g.links.some((l) => l[1] === u);

/** De ingangen met een getal in de box: die hebben geen pin. */
export function filledInputs(n: GNode, spec: Spec): Set<number> {
  if (hasSub(spec) || spec.kind === "comment" || spec.kind === "port" || mcRole(spec) || spec.hidden_inputs) return new Set();
  const nums = numsOf(n.args);
  return new Set(argSlots(spec).filter((_, k) => k < nums.length && nums[k] !== null));
}
export function visibleInputs(n: GNode, spec: Spec): number[] {
  const filled = filledInputs(n, spec);
  return Array.from({ length: nInputsOf(n, spec) }, (_, i) => i).filter((i) => !filled.has(i));
}

/** Een draad op ingang `slot`: een getal in de box voor die ingang wordt een lege plek (de draad wint). */
export function clearArg(n: GNode, slot: number) {
  const spec = typeOf(n);
  if (!filledInputs(n, spec).has(slot)) return;
  const k = argSlots(spec).indexOf(slot);
  n.args[n.args.map((a, i) => (isStr(a) ? -1 : i)).filter((i) => i >= 0)[k]] = null;
  if (!spec.imm && !spec.nums.length) while (n.args.length && n.args[n.args.length - 1] === null) n.args.pop();
}

export function dropWiredArgs(g: Graph) {
  for (const l of g.links) clearArg(g.node(l[1]), l[2]);
  for (const n of g.nodes.values()) if (n.sub) dropWiredArgs(n.sub);
}

export function nOutletsOf(n: GNode, spec: Spec): number {
  if (spec.viewer || spec.name === "outlet" || spec.kind === "comment") return 0;
  if (hasSub(spec)) return portsOf(n.sub!, "outlet").length;
  if (mcRole(spec) === "split") return n.args.length + 1;             // een uitgang per groep plus een voor de rest
  if (spec.count === "out") return boxCount(n, spec);
  return spec.outs.length || 1;
}

/** Uitgangen van een gewone node, achter elkaar in dst, dst+1, ... */
export const nOuts = (s: Spec): number => Math.max(1, s.outs.length);

/** Aantal uitgangscellen van een box: zijn uitgangen, bij een matrix de cellen erachter, bij een toggle met standen de stand en de waarden. */
export function boxCells(n: GNode, spec: Spec): number {
  const k = statesOf(n, spec).length;
  return spec.grid ? GRID_OUT + gridCount(n) + k : nOuts(spec) + (k ? STATE_OUT + k : 0);
}

export function mcArgsError(spec: Spec, all: Arg[], partial = false): string | null {
  const role = mcRole(spec), name = spec.name;
  if (!role) return channelError(spec, all);
  const [strs, args] = splitArgs(all) as [string[], number[]], mc = spec.mc!;
  if (spec.strs.length && (strs.length || !partial)) {
    const err = strsError(spec, strs);
    if (err) return err;
  }
  if ((args as Arg[]).includes(null)) return `${name}: vul elk argument in`;   // een leeg argument is de waarde van de ingang, en die heeft een kanaal niet
  if (mc.param === "buf") return args.length > spec.nums.length || args.some((v) => notInt(v) || v < 1 || v > MAXCH) ? `${name}: kies 1 t/m ${MAXCH} kanalen` : null;
  if (args.some(notInt) && (role !== "chan" || mc.param === "imm")) return `${name}: alleen hele getallen`;
  if (role === "combine") return args.length > 1 || (args.length && (args[0] < 1 || args[0] > MAXCH)) ? `${name}: kies 1 t/m ${MAXCH} ingangen` : null;
  if (role === "split") return args.length > MAXCH || args.some((v) => v < 0) ? `${name}: maximaal ${MAXCH} groepen van 0 of meer kanalen` : null;
  if (args.length > MAXCH) return `${name}: maximaal ${MAXCH} kanalen`;
  if (mc.param === "imm") {
    const lim = IO[named(mc.base).imm!.io];
    if (args.some((v) => v < 0 || v >= lim)) return `${name}: nummers 0 t/m ${lim - 1}`;
  }
  return null;
}

const IO_NAMES = /^(ac|dc|audio|usb|bus\.audio|midi|digital|analog)\./;
/** Kan deze box een eigen naam krijgen, achter zijn argumenten? Bediening (een matrix heeft vooraan een naam) en alles wat naar buiten gaat. */
export const canLabel = (s: Spec): boolean => !s.internal && !s.grid && !s.strs.length && s !== SYSEX_TEXT && (!!s.widget || IO_NAMES.test(s.name));

/** De ingangen die een argument in de box kunnen krijgen, in volgorde. */
export const argSlots = (s: Spec): number[] => s.inputs.flatMap((inp, i) => (inp.arg ? [i] : []));

export function maxArgs(s: Spec): number {
  if (s === LOOKUP_NODE) return LOOKUP_MAX;
  if (s === SYSEX_TEXT) return SYSEX_MAX;
  const role = mcRole(s);
  if (role === "combine") return 1;
  if (role) return s.mc!.param !== "buf" ? MAXCH : s.strs.length + s.nums.length;
  if (s.kind === "const") return s.args.length;
  return argSlots(s).length + (s.imm ? 1 : 0) + s.strs.length + s.nums.length + (s.states ? STATES_MAX : 0);
}

/** Bij elk argument (zoals argNames) de standaardwaarde en de uitleg, voor zover die er is. */
export function argDocs(s: Spec): { name: string; value?: Arg; doc: string }[] {
  const some = [...s.strs, ...argSlots(s).map((i) => s.inputs[i]), ...(s.imm ? [s.imm] : []), ...s.nums, ...(s.args ?? [])] as { name: string; default?: Arg; doc?: string }[];
  const out = argNames(s).map((name) => { const a = some.find((x) => x.name === name); return { name, value: a?.default, doc: a?.doc ?? "" }; });
  return canLabel(s) ? [...out, { name: "naam", value: undefined, doc: "eigen naam, mag weg" }] : out;
}
export function argNames(s: Spec): string[] {
  if (s === LOOKUP_NODE) return ["w0", "w1", "..."];
  if (s === SYSEX_TEXT) return ["\"tekst\"", "byte", "(leeg: ingang)", "..."];
  const role = mcRole(s), names = (a: { name: string }[]) => a.map((x) => x.name);
  if (role === "combine") return [s.args[0].name];
  if (role && s.mc!.param !== "buf") return ["n1", "n2", "..."];
  if (s.kind === "const") return names(s.args);
  if (role) return [...names(s.strs), ...names(s.nums)];
  return [...names(s.strs), ...argSlots(s).map((i) => s.inputs[i].name), ...(s.imm ? [s.imm.name] : []), ...names(s.nums),
    ...(s.states ? ["stand0", "stand1", "..."] : [])];
}
