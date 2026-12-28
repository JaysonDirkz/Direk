/** MIDI leesbaar: berichten, en waar een box aan gekoppeld is (editor/ui_style.py en canvas.py). Kanalen tellen vanaf 1, zoals op apparaten. */
import { argSlots, isExpr, LEARN_WIDGETS, midiBind, NOTE_WIDGETS, typeOf, type GNode, type Graph, type Spec, type Uid } from "./core";

const KINDS: Record<number, string> = { 0x80: "noot uit", 0x90: "noot aan", 0xc0: "program", 0xd0: "kanaaldruk" }, SYS: Record<number, string> = { 0xf2: "song position", 0xfa: "start", 0xfb: "continue", 0xfc: "stop" };
const hex = (...b: number[]) => `[${b.map((x) => x.toString(16).toUpperCase().padStart(2, "0")).join(" ")}]`;

/** Een MIDI-bericht, bijvoorbeeld 'CC 74 = 127, kanaal 1  [B0 4A 7F]'. */
export function midiText([st, d1, d2]: number[]): string {
  if (st === 0xf0) return `sysex  ${hex(st, d1, d2).slice(0, -1)} ...]`;
  if (SYS[st]) return SYS[st] + (st === 0xf2 ? ` ${(d2 << 7) | d1}  ${hex(st, d1, d2)}` : `  ${hex(st)}`);
  const kind = (st & 0xf0) === 0x90 && !d2 ? 0x80 : st & 0xf0, bend = ((d2 << 7) | d1) - 8192;
  const what = kind === 0x90 ? `${KINDS[kind]} ${d1} aanslag ${d2}` : KINDS[kind] ? `${KINDS[kind]} ${d1}` : kind === 0xa0 ? `aftertouch noot ${d1} = ${d2}` : kind === 0xb0 ? `CC ${d1} = ${d2}`
    : kind === 0xe0 ? `pitch bend ${bend < 0 ? "" : "+"}${bend}` : "?";
  return `${what}, kanaal ${(st & 15) + 1}  ${hex(st, d1, d2)}`;
}

const BOXES: Record<string, "cc" | "note" | "bend" | "nrpn" | "raw"> = { "midi.cc": "cc", "midi.ccout": "cc", "midi.note": "note", "midi.noteout": "note", "midi.bend": "bend", "midi.in": "raw", "midi.nrpn": "nrpn",
  "midi.nrpnout": "nrpn" };
/** Aan welk bericht een midi-box luistert of wat hij stuurt; ch en num null: dat komt over een draad. */
export function midiBox(g: Graph, u: Uid): { kind: (typeof BOXES)[string]; ch: number | null; num: number | null } | null {
  const n = g.node(u), spec = typeOf(n), kind = BOXES[spec.name];
  if (!kind) return null;
  const input = (name: string): number | null => {
    const slot = spec.inputs.findIndex((i) => i.name === name);
    if (g.links.some((l) => l[1] === u && l[2] === slot)) return null;
    const k = argSlots(spec).indexOf(slot), a = k < 0 ? undefined : n.args.filter((x) => typeof x !== "string")[k];
    return a === undefined ? spec.inputs[slot].default : isExpr(a) || a === null ? null : Math.trunc(Number(a));
  };
  return kind === "raw" ? { kind, ch: null, num: null } : { kind, ch: input("ch"), num: kind === "cc" || kind === "nrpn" ? input(kind === "cc" ? "cc" : "num") : null };
}
/** Is deze midi-box met MIDI-learn ingevuld, en daarna niet meer veranderd? */
export function boxLearned(g: Graph, u: Uid): boolean {
  const lr = g.node(u).learn, m = lr && midiBox(g, u);
  return !!m && m.ch !== null && m.ch === lr.ch && (m.num === null || m.num === lr.num);
}
/** De koppeling van een midi-box, bijvoorbeeld 'CC 74, kanaal 1'. */
export function boxMidiText(g: Graph, u: Uid): string {
  const m = midiBox(g, u);
  if (!m) return "";
  if (m.kind === "raw") return "alle MIDI (ruw)";
  const num = m.num ?? "via draad", what = { cc: `CC ${num}`, nrpn: `NRPN ${num}`, note: "noten", bend: "pitch bend" }[m.kind];
  return `${what}, kanaal ${m.ch ?? "via draad"}`;
}
/** De koppeling van een bedieningsbox, of "". */
export function partMidiText(n: GNode, spec: Spec): string {
  if (!LEARN_WIDGETS.includes(spec.widget ?? "") || !midiBind(n, spec)) return "";
  const { kind, num = 0, ch = 1 } = n.learn!, k = Math.trunc(num), note = NOTE_WIDGETS.includes(spec.widget!) ? "noot" : "velocity noot";
  const what: Record<string, string> = { cc: `CC ${k}`, nrpn: `NRPN ${k}`, note: `${note} ${k}`, bend: "pitch bend", at: "aftertouch", pat: `aftertouch noot ${k}`, prog: "program change" };
  return `${what[kind]}, kanaal ${Math.trunc(ch)}`;
}
