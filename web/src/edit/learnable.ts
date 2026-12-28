/** Wat er met MIDI-learn te koppelen is. */
import { LEARN_WIDGETS, NOTE_WIDGETS } from "../core";
import type { Part } from "../view/layout";

export type Mode = "cc" | "nrpn" | "ch" | "gate" | "value";
const BOXES: Record<string, Mode> = { "midi.cc": "cc", "midi.ccout": "cc", "midi.note": "ch", "midi.bend": "ch", "midi.noteout": "ch", "midi.nrpn": "nrpn", "midi.nrpnout": "nrpn" };
/** Waar een box of onderdeel op wacht: een CC, een NRPN, een kanaal (midi-boxen), een noot (knoppen) of bijna alles (schuif, knob, getal);
 *  null: er valt niets te leren. */
export function learnMode(p: Part): Mode | null {
  if (p.level) return null;                            // met een draad op zijn ingang is hij niet te bedienen
  const w = p.widget ?? "";                            // (een toggle met standen is een schuif)
  if (LEARN_WIDGETS.includes(w)) return NOTE_WIDGETS.includes(w) ? "gate" : "value";
  return BOXES[p.spec.name] ?? null;
}
export const canUnlearn = (p: Part): boolean => !!p.n.learn && LEARN_WIDGETS.includes(p.spec.widget ?? "");
