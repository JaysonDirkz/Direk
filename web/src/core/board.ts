/** Het bord waar de patch voor is: audiokanalen, pinnen en namen. De borden uit deze repository zitten in de pagina (shared/boards.json, uit de
 *  board.json van elk bord); een aangesloten apparaat stuurt zijn eigen beschrijving (BOARD), en die gaat dan voor. Zonder apparaat kies je het bord
 *  in het venster Daisy, of kiest het patchbestand het (main.ts). Er is er altijd een: de patch en het apparaat hebben nooit een ander bord. */
import raw from "../../../shared/boards.json";

export interface Channels { count: number; coupling: "ac" | "dc"; label: string }
export interface Board {
  id: string; name: string; module?: string;
  /** legs: het pootje van elke digitale pin; analog_in en analog_out: de digitale pin van elke analoge. */
  pins?: { legs: number[]; analog_in: number[]; analog_out: number[] };
  audio: { in: Channels[]; out: Channels[]; rates: number[]; blocks: number[] };
  reserved: Record<string, number[]>; features: string[];
}
export type Way = "in" | "out";
export const BOARDS = raw as unknown as Record<string, Board>;

/** Het bord van nu. Alleen setBoard zet hem; tot dan het bord waar de Python-compiler mee rekent. */
export let BOARD: Board = BOARDS["dxc-mother"];
const changed: (() => void)[] = [];
export function setBoard(b: Board) { BOARD = b; for (const f of changed) f(); }
/** Meteen en bij elk ander bord. */
export function onBoard(f: () => void) { changed.push(f); f(); }

/** De beschrijving die een apparaat stuurt, nagekeken: hij kan van een bord zijn dat we niet kennen. Klopt hij niet, dan een Error. */
export function parseBoard(text: string): Board {
  const b = JSON.parse(text) as Board, ints = (v: unknown, max: number) => Array.isArray(v) && v.every((x) => Number.isInteger(x) && x >= 0 && x <= max), str = (v: unknown) => typeof v === "string" && v !== "";
  const groups = (v: unknown) => Array.isArray(v) && v.every((g: Channels) => Number.isInteger(g.count) && g.count > 0 && (g.coupling === "ac" || g.coupling === "dc") && str(g.label)), p = b.pins;
  const good = str(b.id) && str(b.name) && groups(b.audio?.in) && groups(b.audio.out) && ints(b.audio.rates, 1e6) && ints(b.audio.blocks, 1e6)
    && (!p || (ints(p.legs, 999) && ints(p.analog_in, p.legs.length - 1) && ints(p.analog_out, p.legs.length - 1)))
    && typeof b.reserved === "object" && b.reserved !== null && Object.values(b.reserved).every((v) => ints(v, 999)) && Array.isArray(b.features);
  if (!good) throw new Error("de beschrijving van het bord klopt niet");
  return b;
}

export interface Channel { nr: number; coupling: "ac" | "dc"; label: string }
/** De audiokanalen op volgorde: nummer (van audio.in/out), koppeling en naam ('Mother 1'). */
export const channels = (way: Way): Channel[] =>
  BOARD.audio[way].flatMap(({ count, coupling, label }) => Array.from({ length: count }, (_, k) => ({ coupling, label: `${label} ${k + 1}` }))).map((c, nr) => ({ nr, ...c }));
/** Waar het bord deze digitale pin zelf voor gebruikt. */
export const reservedFor = (pin: number): string | undefined => Object.keys(BOARD.reserved).find((k) => BOARD.reserved[k].includes(pin));
