/** De pinnen van de Daisy Seed achter digital.in/out en analog.in/out: hoe ze heten, en of een patch er niet twee dingen tegelijk mee doet.
 *  In een box staan de namen van de pinout (analog.out D23, digital.in D7 up); het bestand en de Daisy kennen de nummers (0; 7 1). */
import { TextError } from "./boxtext";
import { GraphError, isExpr, LOOKUP, typeOf, type Arg, type GNode, type Spec } from "./nodespec";
import { SPEC, type Gpio } from "./protocol";
import type { Uid } from "./py";

const pinOf: Record<string, (n: number) => number | undefined> = {
  "digital.in": (n) => n, "digital.out": (n) => n, "analog.in": (n) => SPEC.analog_pins[n], "analog.out": (n) => SPEC.dac_pins[n],
};
const mask: Record<string, keyof Gpio> = { "digital.in": "digital", "digital.out": "digital", "analog.in": "ain", "analog.out": "aout" };

/** 'D15 (A0)' voor een box die een pin gebruikt; null bij een andere box of een uitdrukking. */
export function pinName(n: GNode, nr = immOf(n)): string | null {
  const { name } = typeOf(n), pin = nr === null ? undefined : pinOf[name]?.(nr);
  if (pin === undefined) return null;
  return label(pin);
}

const NODES = String.raw`(?:digital|analog|gpio)\.(?:in|out)`, PIN = String.raw`[DA]?\d+`, WORD = String.raw`[+-]?[\p{L}\d]+`;
const PLAIN = new RegExp(String.raw`^(${NODES})(\s+)(${PIN})(?:(\s+)(${WORD}))?(?=\s|$)`, "iu"), CALL = new RegExp(String.raw`(?<![\p{L}\p{N}_.])(${NODES})(\s*\(\s*)(${PIN})(?:(\s*,\s*)(${WORD}))?(?=\s*[,)])`, "giu");
export const PULLS: Record<string, number> = { up: 1, down: -1, none: 0 };
const isPin = (spec: Spec | undefined): spec is Spec => !!spec && Object.hasOwn(pinOf, spec.name), label = (pin: number) => { const a = SPEC.analog_pins.indexOf(pin); return `D${pin}${a < 0 ? "" : ` (A${a})`}`; };
/** Alle nummers van zo'n node met hun pin. */
function pinsOf({ name }: Spec): [nr: number, pin: number][] {
  const digital = name.startsWith("digital"), all = name === "analog.in" ? SPEC.analog_pins : SPEC.dac_pins;
  return digital ? Array.from({ length: SPEC.io.gpio }, (_, k) => [k, k]) : all.map((p, k) => [k, p]);
}
/** Past f toe op elke pin (en pull) in de tekst van een box of expressie. */
const eachPin = (text: string, f: (spec: Spec, pin: string, pull: string | undefined) => [string, string | undefined]): string => {
  if (text.trimStart().startsWith("//")) return text;
  const one = (m: string, node: string, open: string, pin: string, sep: string | undefined, pull: string | undefined) => {
    const spec = LOOKUP.get(node.toLowerCase());
    if (!isPin(spec)) return m;
    const [p, q] = f(spec, pin, pull);
    return node + open + p + (sep === undefined ? "" : sep + q);
  };
  return text.trimStart().replace(PLAIN, one).replace(CALL, one);
};
/** De namen in getypte tekst worden nummers: 'analog.out D23' -> 'analog.out 0', 'digital.in d7 down' -> 'digital.in 7 -1'. known: namen die hier
 *  al iets anders zijn. Een pin die dat niet kan geeft een TextError. */
export const pinsToNumbers = (text: string, known: readonly string[] = []): string => eachPin(text, (spec, pin, pull) => {
  const kind = known.includes(pin) ? "" : pin[0].toUpperCase(), k = Number(pin.slice(1)), at = kind === "D" ? k : kind === "A" ? SPEC.analog_pins[k] : null;
  let nr = pin;
  if (at !== null) {
    const found = pinsOf(spec).find(([, p]) => p === at), all = pinsOf(spec).map(([, p]) => label(p));
    if (!found) throw new TextError(`${spec.name} kan niet op ${pin.toUpperCase()}; wel op ${spec.name.startsWith("digital") ? `D0 t/m D${all.length - 1}` : all.join(", ")}`);
    nr = String(found[0]);
  }
  const p = pull?.toLowerCase();
  return [nr, spec.name === "digital.in" && p && !known.includes(pull!) && Object.hasOwn(PULLS, p) ? String(PULLS[p]) : pull];
});
/** En andersom, om te laten zien. */
export const numbersToPins = (text: string): string => eachPin(text, (spec, pin, pull) => {
  const at = pinsOf(spec).find(([nr]) => String(nr) === pin);
  return [at ? `D${at[1]}` : pin, (spec.name === "digital.in" && Object.keys(PULLS).find((k) => String(PULLS[k]) === pull)) || pull];
});
/** De argumenten van een box met een pin, met wat er niet staat erbij: zo zie je altijd welke pin het is, en welke pull. */
export const pinArgs = (spec: Spec, args: Arg[]): Arg[] =>
  !isPin(spec) || args.includes(null) || isExpr(args[0]) ? args : [args[0] ?? spec.imm!.default ?? 0, ...(spec.name === "digital.in" ? [args[1] ?? spec.nums[0].default ?? 1] : args.slice(1))];

/** De keuzelijst achter de naam: 'analog.out ' geeft zijn pinnen, 'digital.in D7 ' de pulls. used: waar een pin al voor gebruikt wordt; free: wat de
 *  firmware vrijgeeft (null: onbekend). */
export function pinChoices(text: string, used: Map<number, string>, free: Gpio | null): [text: string, doc: string][] {
  const m = /^\s*([^\s(]+)\s+(\S*)(?:(\s+)(\S*))?$/.exec(text), spec = m ? LOOKUP.get(m[1].toLowerCase()) : undefined;
  if (!m || !isPin(spec)) return [];
  const [, node, word, more, pull] = m, w = word.toLowerCase();
  if (more !== undefined) {
    if (spec.name !== "digital.in" || !/^[da]?\d+$/.test(w)) return [];
    const doc: Record<string, string> = { up: "pull-up: los is 1, een knop naar massa geeft 0", down: "pull-down: los is 0, een knop naar 3,3 V geeft 1", none: "geen pull: voor een signaal dat zelf hoog en laag wordt" };
    return Object.keys(PULLS).filter((k) => k.startsWith(pull.toLowerCase())).map((k) => [`${node} ${word} ${k}`, doc[k]]);
  }
  const found = pinsOf(spec).filter(([nr, p]) => (!free || (free[mask[spec.name]] >> nr) & 1) && label(p).toLowerCase().replace(/[()]/g, "").split(" ").some((x) => x.startsWith(w)));
  const exact = (p: number) => (label(p).toLowerCase().replace(/[()]/g, "").split(" ").includes(w) ? 0 : used.has(p) ? 2 : 1);
  return found.sort((a, b) => exact(a[1]) - exact(b[1]) || a[1] - b[1]).map(([, p]) => {
    const a = SPEC.analog_pins.indexOf(p), what = [...(a < 0 ? [] : [`A${a}`]), ...(used.has(p) ? [`al gebruikt door ${used.get(p)}`] : [])];
    return [`${node} D${p}`, what.join(", ")];
  });
}
/** Welke pin een box gebruikt, of null. */
export function pinNumber(n: GNode): number | null { const nr = immOf(n); return nr === null ? null : pinOf[typeOf(n).name]?.(nr) ?? null; }

/** Het nummer in de box (achter de ingangen), of null als het een uitdrukking is. */
function immOf(n: GNode): number | null {
  const spec = typeOf(n), a = n.args[spec.inputs.filter((i) => i.arg).length];
  return a === undefined ? spec.imm?.default ?? null : isExpr(a) || typeof a !== "number" ? null : a;
}

/** Een pin kan maar een ding tegelijk, en alleen als de firmware hem vrijgeeft (free: uit PONG; null: onbekend). imm: het uitgerekende nummer. */
export function checkPins(nodes: Iterable<[Uid, GNode, number]>, free: Gpio | null) {
  const used = new Map<number, { role: string; name: string }>();
  for (const [u, n, imm] of nodes) {
    const spec = typeOf(n), pin = pinOf[spec.name]?.(imm);
    if (pin === undefined) continue;
    const text = `${spec.name} D${pin}`, pull = spec.name === "digital.in" ? n.args[1] ?? spec.nums[0].default : "", role = `${spec.name} ${pull}`, was = used.get(pin);
    if (free && !((free[mask[spec.name]] >> imm) & 1)) throw new GraphError(`${text}: pin ${pinName(n, imm)} is niet vrij op deze Daisy (de firmware gebruikt hem zelf)`, u);
    if (was && was.role !== role) throw new GraphError(`${text}: pin ${pinName(n, imm)} is al in gebruik door ${was.name}${was.name === text ? " met een andere pull" : ""}`, u);
    used.set(pin, { role, name: text });
  }
}
