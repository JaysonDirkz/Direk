/** Waar een patch op kan spelen: de keuzes onder de knop Connect. Een nieuw soort apparaat (een bord dat over het netwerk praat, een plug-in) is hier een regel
 *  erbij, met een poort zoals link.ts die verwacht. Welk bord het precies is hoort hier niet: dat vertelt het apparaat zelf zodra het verbonden is. */
import type { Choice } from "./menu";

export interface Target {
  id: string; name: string;
  /** Waarmee je verbindt, rechts in het menu. */
  via: string;
  /** Waarom het hier niet kan; "" als het kan. */
  why: string;
  connect(): Promise<void>;
}
/** now: waar de patch nu speelt. */
export const targetMenu = (all: Target[], now: string | null): { items: Choice[]; off: Set<string> } =>
  ({ items: all.map((t) => [`target:${t.id}`, t.name, t.why || (t.id === now ? "connected" : t.via)]), off: new Set(all.filter((t) => t.why).map((t) => `target:${t.id}`)) });
