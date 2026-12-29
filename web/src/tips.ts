/** Uitleg bij wat er onder de muis ligt. */
import { argNames, BOARD, coupling, gridWords, isExpr, pinName, portName, portsOf, shapeOf, silentChannels, SUB_TEXT, subName, type Link, type Spec, type SubState, type Uid } from "./core";
import { learnMode } from "./edit/learnable";
import type { Canvas } from "./edit/mouse";
import type { Hit } from "./edit/state";
import { boxLearned, boxMidiText, partMidiText } from "./midi";
import { usbText } from "./panels";
import { limitsOf, opens, shownValue, valueOf, type Part } from "./view/layout";
import { fmtG, textOf } from "./view/text";

/** Wat de uitleg van de rest van de pagina wil weten. */
export interface About {
  /** De waarde op een draad en het aantal kanalen. */
  wire(l: Link): [number, number] | null;
  output(f: Uid): number | null;
  /** Wat een meter of bediening met een draad laat zien. */
  shown(f: Uid): number | null;
  usb: [number, number];
  /** Kan de verbonden Daisy deze node niet? */
  missing(s: Spec): boolean;
  sync(name: string): SubState | undefined;
}

/** Het eerste stuk van een uitleg; de rest staat in de Hulp. Iets als (0 = traploos) hoort erbij. */
export const short = (doc: string): string => /^.*?(?=; |\. |: met | \((?![^)<]*=))|^.*/.exec(doc)![0];
/** `ramp 0 tot 1`: een naam met zijn bereik of uitleg. */
const named = (name: string, doc: string): string => (doc ? `${name}${/^-?\d/.test(doc) ? " " : ": "}${short(doc)}` : name);

/** Het bereik van een stuk bediening: `volume 0 t/m 1`. */
function rangeText(p: Part): string {
  const lims = ["meter", "trigger", "toggle", "momentary"].includes(p.widget ?? "") && !p.stepped ? null : limitsOf(p), name = p.n.label ?? "";
  return lims ? `${name || (p.stepped ? "stand" : "waarde")} ${p.stepped ? 0 : fmtG(lims[0], 6)} t/m ${fmtG(lims[1], 6)}` : name;
}
/** Bereik en stand van een stuk bediening. */
function valueText(p: Part, about: About): string[] {
  const v = p.level || p.widget === "meter" ? about.shown(p.fid) : p.widget === "trigger" ? null : shownValue(p), [curve, step] = shapeOf(p, p.spec);
  const more = p.stepped ? [] : [...(curve !== 1 ? [`kromme ${fmtG(curve, 6)}`] : []), ...(step ? [`stappen van ${fmtG(step, 6)}`] : [])];
  return [[rangeText(p), ...more].filter(Boolean).join("; "), v === null ? "" : `nu ${fmtG(v, 6)}`].filter(Boolean);
}

export function tip(cv: Canvas, h: Hit, about: About): string[] {
  const text = (u: Uid) => { const b = cv.box(u); return textOf(b.n, b.spec).replaceAll("\n", " ").slice(0, 60); };
  if (h.k === "link") {
    const l = h.link, v = about.wire(l), out = cv.graph.outletOf(l), many = cv.box(l[0]).outs.length > 1 ? ` (uitgang ${out + 1})` : "";
    return [...(v ? [`${fmtG(v[0], 6)}${v[1] > 1 ? ` en nog ${v[1] - 1} kanalen` : ""}`] : []), `van ${text(l[0])}${many} naar ${text(l[1])} (ingang ${l[2] + 1})`];
  }
  const b = cv.box(h.uid), { spec, n } = b;
  /** De naam van een aansluiting van een module, en hoe je hem verandert. */
  const port = (kind: "inlet" | "outlet", slot: number): string[] => (opens(n) ? [portName(n.sub!, portsOf(n.sub!, kind)[slot]) || `${kind === "inlet" ? "in" : "uit"} ${slot + 1}`, "dubbelklik: naam geven"] : []);
  if (h.k === "inlet") {
    const i = spec.hidden_inputs ? undefined : spec.inputs[h.slot], src = cv.graph.links.find((l) => l[1] === h.uid && l[2] === h.slot), [head = i ? named(i.name, i.doc ?? "") : `in ${h.slot + 1}`, ...how] = port("inlet", h.slot);
    return [head, src ? `van ${text(src[0])}` : i && !spec.grid ? `zonder draad ${i.arg ? "wat in de box staat, anders " : ""}${fmtG(i.default, 6)}` : "zonder draad", ...how];
  }
  if (h.k === "outlet") {
    const o = spec.outs?.[h.slot], l = cv.graph.links.find((x) => x[0] === h.uid && cv.graph.outletOf(x) === h.slot), v = l ? about.wire(l)?.[0] ?? null : h.slot ? null : about.output(b.fid);
    const [head = o ? named(o.name, o.doc ?? "") : (b.widget && !spec.grid && !b.level && rangeText(b)) || short(spec.out ?? "") || `uit ${h.slot + 1}`, ...how] = port("outlet", h.slot);
    return [head, ...(v !== null ? [`nu ${fmtG(v, 6)}`] : []), ...how];
  }
  const p = cv.focusAt(h) ?? b, inside = p !== b, s = p.spec, args = argNames(s), ins = s.inputs.filter((i) => !i.hidden && !args.includes(i.name)).map((i) => i.name), name = s.grid ? gridWords(p.n)[0] : "", more: string[] = [];
  if (p.n.label && !p.widget) more.push(p.n.label);
  if (name) more.push(`naam: ${name} (voor read en write)`);
  if (!inside && ins.length && !s.hidden_inputs) more.push(`in: ${ins.join(", ")}`);
  if (!inside && s.outs?.length) more.push(`uit: ${s.outs.map((o) => o.name).join(", ")}`);
  if (p.widget) more.push(...valueText(p, about));
  const [nr] = n.args, pin = inside ? null : pinName(n), couple = inside || typeof nr !== "number" ? null : coupling(s, nr);
  if (pin) more.push(`pin ${pin} van ${BOARD.module ?? BOARD.name}, een waarde per blok`);
  if (couple) more.push(couple === "ac" ? "AC-gekoppeld: alleen geluid" : "DC-gekoppeld: ook CV");
  const silent = silentChannels(p.n);
  if (silent.length) more.push(`${BOARD.name} heeft kanaal ${silent.join(", ")} niet: ${s.name.endsWith("in") ? "dat is stil" : "daar komt niets uit"}`);
  if (s.name === "usb.in" || s.name === "usb.out") {
    const [a] = n.args, k = about.usb[s.name === "usb.out" ? 1 : 0];
    more.push(`USB-audio: ${usbText(...about.usb)}${typeof a === "number" && !isExpr(a) && a >= 0 && a < k ? "" : ", dit kanaal doet dan niets"}`);
  }
  const midi = inside || p.widget ? partMidiText(p.n, s) : boxMidiText(cv.graph, h.uid), learned = !!midi && (p.widget ? true : boxLearned(cv.graph, h.uid)), can = learnMode(p) !== null;
  if (midi || can) more.push([...(midi ? [`MIDI: ${midi}${learned && !p.widget ? " (geleerd)" : ""}`] : []), ...(can ? ["L is MIDI-learn"] : []), ...(midi && p.widget ? ["Shift+L koppelt los"] : [])].join("; "));
  if (about.missing(s)) more.push("deze node kan de Daisy niet");
  const sub = spec.kind === "sub" && !inside ? subName(n) : null, state = sub ? about.sync(sub) : undefined;
  if (state && SUB_TEXT[state]) more.push(`niet gelijk aan ${cv.files?.dir}/${sub}.direk: ${SUB_TEXT[state]} (rechtsklikken: opnieuw laden, of opslaan naar bestand)`);
  return [[s.name, ...args].join(" "), short(s.doc ?? ""), ...more].filter(Boolean);
}
