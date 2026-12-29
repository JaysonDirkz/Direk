/** Tekst en maten van boxes. */
import { argValue, boxToText, firstStr, isExpr, numbersToPins, pinArgs, portNr, SYSEX_TEXT, type Arg, type GNode, type Spec } from "../core";

export const CHAR_W = 7, TEXT_PAD = 5, WRAP_PAD = 5, BOX_H = 20, LINE_H = 14, MIN_W = 36, NUM_W = 62, NUM_MIN = 28, KNOB_HEAD = 16;
export const FONT_PX = CHAR_W / 0.60205;               // DirekMono (DejaVu Sans Mono): een teken is 0,602 van de lettermaat breed
type Size = [number, number];
/** Standaard- en minimumgrootte van de bediening. */
export const WIDGET_SIZE: Record<string, [Size, Size]> = {
  slider: [[28, 110], [18, 18]], knob: [[52, 70], [36, 50]], toggle: [[24, 24], [16, 16]], trigger: [[24, 24], [16, 16]],
  momentary: [[24, 24], [16, 16]], meter: [[18, 100], [10, 30]],
};
/** Hetzelfde voor een cel van een matrix. */
export const CELL_SIZE: Record<string, [Size, Size]> = {
  slider: [[22, 80], [10, 10]], knob: [[34, 34], [18, 18]], toggle: [[22, 22], [10, 10]], trigger: [[22, 22], [10, 10]],
  momentary: [[22, 22], [10, 10]], num: [[54, 18], [30, 16]],
};
export const CELL_GAP = 3, CELL_PAD = 6, GRID_TITLE_H = 13, GRID_TITLE_PX = 9.5, GRID_TITLE_CHAR_W = 5.7, PANEL_GAP = 6, PANEL_PAD = 6, TAG_H = 17, PORT_H = 11, PORT_MAX = 10;
export const IO_W = 9, IO_GAP = 3;
export const SQUARE = ["toggle", "trigger", "momentary"];

/** Als %g in C en Python: hoogstens p cijfers die tellen, zonder nullen aan het eind. */
export function fmtG(v: number, p = 6): string {
  if (!Number.isFinite(v)) return Number.isNaN(v) ? "nan" : v > 0 ? "inf" : "-inf";
  if (!v) return Object.is(v, -0) ? "-0" : "0";
  const [m, e] = v.toExponential(p - 1).split("e"), x = Number(e), trim = (t: string) => (t.includes(".") ? t.replace(/\.?0+$/, "") : t);
  if (x < -4 || x >= p) return `${trim(m)}e${x < 0 ? "-" : "+"}${String(Math.abs(x)).padStart(2, "0")}`;
  return trim(v.toFixed(p - 1 - x));
}

export const fmtArg = (a: Arg | undefined): string => (isExpr(a) ? a.expr.replaceAll(" ", "") : typeof a === "string" ? a : fmtG(Number(argValue(a ?? 0))));

function boxText(spec: Spec, args: Arg[]): string {
  if (spec.kind === "expr") return numbersToPins(String(args[0] ?? ""));
  if (spec.kind === "comment") return args[0] ? `// ${args[0]}` : "//";
  if (spec.name === "const") return fmtArg(args.length ? args[0] : spec.args[0].default);
  if (spec.kind === "param") return [String(args[0] ?? "?"), ...args.slice(1, 2).map(fmtArg)].join(" ");
  if (spec.kind === "sub") return firstStr({ args }) || "module";
  if (spec.kind === "port") {
    const nr = portNr({ args }), name = firstStr({ args });
    return [spec.name === "inlet" ? "in" : "out", ...(nr === null ? [] : [String(nr)]), ...(name ? [name] : [])].join(" ");
  }
  if (args.some((a) => a === null) || spec === SYSEX_TEXT) return numbersToPins(boxToText(spec, args));
  return numbersToPins([spec.name, ...pinArgs(spec, args).map(fmtArg)].join(" "));
}

/** De naam die je een box zelf gaf, zoals je hem achteraan typt: met aanhalingstekens waar hij anders een getal zou zijn. */
const labelText = (label: string, quoted: boolean): string => (!quoted && /^\p{L}/u.test(label) ? label : `"${label}"`);
/** De tekst van een box, met de parameters van een module (echo time_ms=6) of de eigen naam (audio.in 2 gitaar) erachter. */
export const textOf = (n: GNode, spec: Spec, quoted = false): string =>
  boxText(spec, n.args) + Object.entries(n.params ?? {}).map(([k, v]) => ` ${k}=${fmtArg(v)}`).join("") + (n.label ? ` ${labelText(n.label, quoted)}` : "");
/** Tekst in kleine letters die in `width` past, met een puntje-puntje-puntje als er iets af moet. */
export function fitSmall(text: string, width: number): string {
  const fit = Math.max(1, Math.trunc(width / GRID_TITLE_CHAR_W)), chars = [...text];
  return chars.length <= fit ? text : fit > 1 ? `${chars.slice(0, fit - 1).join("")}\u2026` : chars[0];
}
export const smallWidth = (text: string): number => [...text].length * GRID_TITLE_CHAR_W;

const WRAP_PART = /\s*(?:[^\s,()]+[,()]*|[,()]+)/g;    // een woord, met de komma's en haakjes erachter
/** De tekst met regeleinden waar hij niet in `width` past; een stuk zonder spatie, komma of haakje blijft heel. */
export function wrapText(text: string, width: number): string {
  const cols = Math.floor((width - 2 * WRAP_PAD) / CHAR_W), out: string[] = [];
  for (const line of text.split("\n")) {
    let cur = "";
    for (const part of line.match(WRAP_PART) ?? []) {
      if (cur && [...(cur + part).trimEnd()].length > cols) {
        out.push(cur.trimEnd());
        cur = part.trimStart();
      } else cur += part;
    }
    out.push(cur.trimEnd());
  }
  return out.join("\n");
}

/** Zoveel ruimte hebben n in- of uitgangen naast elkaar minstens nodig. */
export const pinSpace = (n: number): number => n * IO_W + Math.max(0, n - 1) * IO_GAP;
export const boxWidth = (text: string, pins = 0): number => Math.max(MIN_W, Math.max(...text.split("\n").map((t) => [...t].length)) * CHAR_W + 2 * TEXT_PAD, pinSpace(pins));
export const boxHeight = (text: string): number => BOX_H + (text.split("\n").length - 1) * LINE_H;

// ---- getallen in een getalbox ------------------------------------------------------------------------------------------------
const lead = (v: number): number => (v ? Math.floor(Math.log10(Math.abs(v))) : 0);

/** v in hoogstens n tekens: zoveel cijfers achter de punt als er passen (een float32 heeft er ongeveer 7 die tellen); anders als 1.2e6. */
export function numText(v: number, n: number): string {
  if (!Number.isFinite(v)) return fmtG(v).slice(0, n);
  for (let d = Math.max(0, Math.min(10, 6 - lead(v))); d >= 0 && Math.abs(v) < 1e21; d--) {
    const t = d ? v.toFixed(d).replace(/\.?0+$/, "") : v.toFixed(0);
    if (t.length <= n) return t === "-0" ? "0" : t;
  }
  for (let d = 5; d >= 0; d--) {
    const [m, e] = v.toExponential(d).split("e"), t = `${d ? m.replace(/\.?0+$/, "") : m}e${Number(e)}`;
    if (t.length <= n) return t;
  }
  return "#".repeat(n);
}

/** Van een tekst uit numText: eerste cijfer, plek van de punt, einde van de cijfers, exponent. */
function numParts(t: string): [number, number, number, number] {
  const [m, e] = t.split("e");
  return [m[0] === "-" ? 1 : 0, m.includes(".") ? m.indexOf(".") : m.length, m.length, Number(e ?? 0)];
}

/** De stap van het cijfer op plek i: 100 bij het honderdtal, 0,01 bij de tweede plek achter de punt (ook waar een nul niet getekend is). */
export function numUnit(v: number, i: number, n: number): number {
  const t = numText(v, n);
  if (!Number.isFinite(v)) return 1;
  if (t.includes("#")) return 10 ** lead(v);
  const [first, dot, end, e] = numParts(t);
  i = Math.max(first, Math.min(i, e ? end - 1 : n - 1));
  if (i === dot) i--;                                  // op de punt: het cijfer ervoor
  const k = i < dot ? dot - 1 - i : dot - i;
  return 10 ** (e ? k + e : Math.max(k, lead(v) - 6)); // fijner dan 7 cijfers bestaat niet in een float32
}

/** Op welke plek in numText(v, n) het cijfer met stap `unit` staat, of -1. */
export function numDigit(v: number, unit: number, n: number): number {
  const t = numText(v, n);
  if (t.includes("#") || !Number.isFinite(v)) return -1;
  const [first, dot, end, e] = numParts(t), k = Math.round(Math.log10(unit)) - e, i = k >= 0 ? dot - 1 - k : dot - k;
  return first <= i && i < (e ? end : n) ? i : -1;
}
