/** De pinnen van het bord (board.ts) achter digital.in/out en analog.in/out: hoe ze heten, en of een patch er niet twee dingen tegelijk mee doet.
 *  In een box staat het pootje zoals je het op het bordje aftelt (analog.out P29, digital.in P8 up); het bestand en de Daisy kennen de nummers van
 *  de chip (1; 7 1). */
import { BOARD, reservedFor } from "./board";
import { TextError } from "./boxtext";
import { GraphError, isExpr, LOOKUP, typeOf, type Arg, type GNode, type Spec } from "./nodespec";
import type { Gpio } from "./protocol";
import type { Uid } from "./py";

const NONE = { legs: [], analog_in: [], analog_out: [] }, pins = () => BOARD.pins ?? NONE;
const pinOf: Record<string, (n: number) => number | undefined> = {
  "digital.in": (n) => n, "digital.out": (n) => n, "analog.in": (n) => pins().analog_in[n], "analog.out": (n) => pins().analog_out[n],
};
const mask: Record<string, keyof Gpio> = { "digital.in": "digital", "digital.out": "digital", "analog.in": "ain", "analog.out": "aout" };

/** 'P22 (D15, A0)' voor een box die een pin gebruikt; null bij een andere box of een uitdrukking. */
export function pinName(n: GNode, nr = immOf(n)): string | null {
  const { name } = typeOf(n), pin = nr === null ? undefined : pinOf[name]?.(nr);
  if (pin === undefined) return null;
  return label(pin);
}

const NODES = String.raw`(?:digital|analog|gpio)\.(?:in|out)`, PIN = String.raw`(?:[DA]|P(?:in\s*)?)?\d+`, WORD = String.raw`[+-]?[\p{L}\d]+`;
const PLAIN = new RegExp(String.raw`^(${NODES})(\s+)(${PIN})(?:(\s+)(${WORD}))?(?=\s|$)`, "iu"), CALL = new RegExp(String.raw`(?<![\p{L}\p{N}_.])(${NODES})(\s*\(\s*)(${PIN})(?:(\s*,\s*)(${WORD}))?(?=\s*[,)])`, "giu");
export const PULLS: Record<string, number> = { up: 1, down: -1, none: 0 };
const isPin = (spec: Spec | undefined): spec is Spec => !!spec && Object.hasOwn(pinOf, spec.name), alias = (pin: number) => { const a = pins().analog_in.indexOf(pin); return a < 0 ? [] : [`A${a}`]; };
/** Het nummer van het pootje op het bordje. */
const leg = (pin: number) => pins().legs[pin] ?? pin, label = (pin: number) => `P${leg(pin)} (${[`D${pin}`, ...alias(pin)].join(", ")})`;
/** Alle nummers van zo'n node met hun pin. */
function pinsOf({ name }: Spec): [nr: number, pin: number][] {
  const digital = name.startsWith("digital"), all = name === "analog.in" ? pins().analog_in : pins().analog_out;
  return digital ? pins().legs.map((_, k) => [k, k]) : all.map((p, k) => [k, p]);
}
/** 'P1 t/m P15 en P22 t/m P37': alle pootjes met een digitale pin. */
function legRanges(): string {
  const runs: [number, number][] = [];
  for (const l of [...pins().legs].sort((a, b) => a - b)) { const r = runs.at(-1); if (r && l === r[1] + 1) r[1] = l; else runs.push([l, l]); }
  return runs.map(([a, b]) => (a === b ? `P${a}` : `P${a} t/m P${b}`)).join(" en ");
}
/** Past f toe op elke pin (en pull) in de tekst van een box of expressie. */
const eachPin = (text: string, f: (spec: Spec, pin: string, pull: string | undefined) => [string, string | undefined]): string => {
  if (text.trimStart().startsWith("//")) return text;
  // in een aanroep alleen met een hoofdletter: digital.in(p2) kan daar een parameter zijn
  const one = (call: boolean) => (m: string, node: string, open: string, pin: string, sep: string | undefined, pull: string | undefined) => {
    const spec = LOOKUP.get(node.toLowerCase());
    if (!isPin(spec) || (call && /^(?!pin)[dap]/.test(pin))) return m;
    const [p, q] = f(spec, pin, pull);
    return node + open + p + (sep === undefined ? "" : sep + q);
  };
  return text.trimStart().replace(PLAIN, one(false)).replace(CALL, one(true));
};
/** De pinnen in getypte tekst (P29, 29, pin 29, D22, A7) worden nummers van de chip: 'analog.out P29' -> 'analog.out 1', 'digital.in p8 down' -> 'digital.in 7 -1'. known: namen die hier
 *  al iets anders zijn. Een pin die dat niet kan geeft een TextError. */
export const pinsToNumbers = (text: string, known: readonly string[] = []): string => eachPin(text, (spec, pin, pull) => {
  const kind = known.includes(pin) ? "" : pin[0].toUpperCase(), k = Number(/\d+$/.exec(pin)![0]), at = kind === "D" ? k : kind === "A" ? pins().analog_in[k] : kind ? pinsOf(LOOKUP.get("digital.in")!).find(([, p]) => leg(p) === k)?.[1] : null;
  let nr = pin;
  if (at !== null) {
    const found = pinsOf(spec).find(([, p]) => p === at), all = pinsOf(spec).map(([, p]) => label(p));
    if (!found) throw new TextError(`${spec.name} kan niet op ${kind === "D" || kind === "A" ? pin.toUpperCase() : `P${k}`}; wel op ${spec.name.startsWith("digital") ? legRanges() || "geen enkele pin van dit bord" : all.join(", ") || "geen enkele pin van dit bord"}`);
    nr = String(found[0]);
  }
  const p = pull?.toLowerCase();
  return [nr, spec.name === "digital.in" && p && !known.includes(pull!) && Object.hasOwn(PULLS, p) ? String(PULLS[p]) : pull];
});
/** En andersom, om te laten zien. */
export const numbersToPins = (text: string): string => eachPin(text, (spec, pin, pull) => {
  const at = pinsOf(spec).find(([nr]) => String(nr) === pin);
  return [at ? `P${leg(at[1])}` : pin, (spec.name === "digital.in" && Object.keys(PULLS).find((k) => String(PULLS[k]) === pull)) || pull];
});
/** De argumenten van een box met een pin, met wat er niet staat erbij: zo zie je altijd welke pin het is, en welke pull. */
export const pinArgs = (spec: Spec, args: Arg[]): Arg[] =>
  !isPin(spec) || args.includes(null) || isExpr(args[0]) ? args : [args[0] ?? spec.imm!.default ?? 0, ...(spec.name === "digital.in" ? [args[1] ?? spec.nums[0].default ?? 1] : args.slice(1))];

/** De keuzelijst achter de naam: 'analog.out ' geeft zijn pinnen, 'digital.in D7 ' de pulls. used: waar een pin al voor gebruikt wordt; free: wat de
 *  firmware vrijgeeft (null: onbekend). */
export function pinChoices(text: string, used: Map<number, string>, free: Gpio | null): [text: string, doc: string][] {
  const m = /^\s*([^\s(]+)\s+(\S*)(?:(\s+)(\S*))?$/.exec(text.replace(/\bpin\s+(?=\d|$)/i, "pin")), spec = m ? LOOKUP.get(m[1].toLowerCase()) : undefined;
  if (!m || !isPin(spec)) return [];
  const [, node, word, more, pull] = m, w = word.toLowerCase();
  if (more !== undefined) {
    if (spec.name !== "digital.in" || !/^(?:[dap]|pin)?\d+$/.test(w)) return [];
    const doc: Record<string, string> = { up: "pull-up: los is 1, een knop naar massa geeft 0", down: "pull-down: los is 0, een knop naar 3,3 V geeft 1", none: "geen pull: voor een signaal dat zelf hoog en laag wordt" };
    return Object.keys(PULLS).filter((k) => k.startsWith(pull.toLowerCase())).map((k) => [`${node} ${word} ${k}`, doc[k]]);
  }
  const names = (p: number) => [`P${leg(p)}`, `pin${leg(p)}`, String(leg(p)), `D${p}`, ...alias(p)].map((x) => x.toLowerCase());
  const found = pinsOf(spec).filter(([nr, p]) => (!free || (free[mask[spec.name]] >> nr) & 1) && names(p).some((x) => x.startsWith(w)));
  const rank = ([, p]: [number, number]) => (names(p).includes(w) ? 0 : used.has(p) ? 2 : 1);      // wat precies klopt eerst, wat al bezet is als laatste
  return found.sort((a, b) => rank(a) - rank(b) || a[1] - b[1]).map(([, p]) => [`${node} P${leg(p)}`, [`D${p}`, ...alias(p), ...(used.has(p) ? [`al gebruikt door ${used.get(p)}`] : [])].join(", ")]);
}
/** Welke pin een box gebruikt, of null. */
export function pinNumber(n: GNode): number | null { const nr = immOf(n); return nr === null ? null : pinOf[typeOf(n).name]?.(nr) ?? null; }

/** Het nummer in de box (achter de ingangen), of null als het een uitdrukking is. */
function immOf(n: GNode): number | null {
  const spec = typeOf(n), a = n.args[spec.inputs.filter((i) => i.arg).length];
  return a === undefined ? spec.imm?.default ?? null : isExpr(a) || typeof a !== "number" ? null : a;
}

/** De vrije pinnen volgens de beschrijving van het bord, voor als er geen apparaat is dat het zegt (PONG). */
export function freePins(): Gpio {
  const { legs, analog_in, analog_out } = pins(), bits = (all: number[]) => all.reduce((m, pin, nr) => (reservedFor(pin) ? m : m | (1 << nr)), 0);
  return { digital: bits(legs.map((_, k) => k)), ain: bits(analog_in), aout: bits(analog_out) };
}

/** Een pin kan maar een ding tegelijk, en alleen als hij er is en vrij is (free: uit PONG of freePins; null: niet nakijken). imm: het uitgerekende nummer. */
export function checkPins(nodes: Iterable<[Uid, GNode, number]>, free: Gpio | null) {
  const used = new Map<number, { role: string; name: string }>();
  for (const [u, n, imm] of nodes) {
    const spec = typeOf(n);
    if (!isPin(spec)) continue;
    const pin = pinOf[spec.name](imm);
    if (pin === undefined || pins().legs[pin] === undefined) throw new GraphError(`${spec.name} ${imm}: die pin heeft ${BOARD.name} niet`, u);
    const text = `${spec.name} P${leg(pin)}`, pull = spec.name === "digital.in" ? n.args[1] ?? spec.nums[0].default : "", role = `${spec.name} ${pull}`, was = used.get(pin);
    if (free && !((free[mask[spec.name]] >> imm) & 1)) throw new GraphError(`${text}: ${pinName(n, imm)} is niet vrij op ${BOARD.name}: ${reservedFor(pin) ? `gebruikt voor ${reservedFor(pin)}` : "de firmware gebruikt hem zelf"}`, u);
    if (was && was.role !== role) throw new GraphError(`${text}: ${pinName(n, imm)} is al in gebruik door ${was.name}${was.name === text ? " met een andere pull" : ""}`, u);
    used.set(pin, { role, name: text });
  }
}
