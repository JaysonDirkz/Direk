/** Gedeeld door device.ts, compile.ts en adopt.ts: de celindeling (Layout) en de codering van instructies (editor/devcommon.py). */
import { LIM } from "./nodespec";
import { LinkMap, type Uid } from "./py";
import type { Spec } from "./protocol";

/** Een plek in de pool: begin en grootte in woorden. */
export type Region = readonly [at: number, words: number];
/** De sleutel van een midi.bind: vijf waarden (float32), dan de doelcel (en bij een matrix de cel die onthoudt welke cel het was). */
export type BindKey = number[];

/** Welke cellen en welk stuk van de pool waarvoor in gebruik zijn. */
export class Layout {
  out = new Map<Uid, { cell: number; type: number }>();              // eerste uitgangscel van een box, en zijn type
  chs = new Map<Uid, number[]>();                                    // alle uitgangscellen (kanalen) van de box
  blocks = new Map<Uid, readonly [base: number, n: number]>();       // toestandscellen
  consts = new Map<number, { cell: number; raw: number }>();         // gedeelde constante -> zijn cel (raw apart: een Map maakt van -0 een 0)
  free = new Set<number>();                                          // boxen nemen de laagste cel, toestand en constanten de hoogste
  pend = new Set<number>();                                          // net vrijgekomen: pas bij de volgende compilatie weer te gebruiken
  shadow = new Map<number, number>();                                // cel -> waarde, voor cellen die de editor zelf beheert
  bufs = new Map<string, Region>();                                  // buffers; blijven staan zolang hun grootte gelijk is
  dsp = new Map<Uid, { type: number; at: number; buf: Region | null }>();   // DaisySP-objecten
  binds = new Map<Uid, { cell: number; key: BindKey }>();            // MIDI-learn: de cel van midi.bind en wat erin staat
  bw = new LinkMap<{ cell: number; at: number }>();                  // draad met blokvertraging -> cel van zb.rd en de ring in de pool
  holds = new Map<Uid, number>();                                    // een z in een if -> cel van de kopie voor lezers buiten de if
  seenHolds: { z: Uid; copy: Uid; cell: number }[] = [];             // na adopt, voor recall

  constructor(public cells: number) { for (let c = 0; c < cells; c++) this.free.add(c); }

  clone(): Layout {
    const s = new Layout(0);
    return Object.assign(s, {
      cells: this.cells, out: new Map(this.out), chs: new Map([...this.chs].map(([u, c]) => [u, [...c]])), blocks: new Map(this.blocks), consts: new Map(this.consts),
      free: new Set(this.free), pend: new Set(this.pend), shadow: new Map(this.shadow), bufs: new Map(this.bufs), dsp: new Map(this.dsp), binds: new Map(this.binds),
      bw: new LinkMap(this.bw), holds: new Map(this.holds), seenHolds: this.seenHolds,
    });
  }
}

/** Een celadres in een instructie: a = een cel, c = een gedeelde constante (de waarde), t = een tijdelijke buffer (eerst met de sleutel van
 *  zijn maker en de cel die hij draagt, later het adres). */
export type Ref = { t: "a" | "c"; v: number } | { t: "t"; v: number; key?: string };
export const A = (v: number): Ref => ({ t: "a", v });
export const C = (v: number): Ref => ({ t: "c", v });
export type Byte = number | Ref;

export const OB = 0x7f, OB_NONE = 0x7f, OB_ISLAND = 0x80;             // ob-byte na dst: bit 7 = per sample (eiland), bit 0..6 = tijdelijke uitgangsbuffer
export const TMP_ADDR = 0xff00;                                      // een ingang vanaf hier is een tijdelijke buffer
export const NTMP = LIM.tmp_bufs;

/** Lengte van een instructie in bytes: celadressen zijn u16, de rest een byte. */
export const encLen = (b: Byte[]): number => b.reduce<number>((n, x) => n + (typeof x === "number" ? 1 : 2), 0);
export const be3 = (v: number): number[] => [(v >> 16) & 255, (v >> 8) & 255, v & 255];

/** Woorden die een instructie van dit type in het voorbereide programma van de MCU kost (Engine::decode). */
export const prepWords = (s: Spec): number => 3 + s.inputs.length + (s.imm || s.immlen || s.cname === "NOISE" ? 2 : s.state ? 1 : 0);
/** Hoeveel woorden de MCU daarvoor heeft (kDecWords in Engine.h). */
export const prepCap = (progBytes: number): number => Math.floor(progBytes / 16) * 11;

export const sizeTxt = (b: number): string => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : b >= 1024 ? `${(b / 1024).toFixed(1)} kB` : `${b} B`);
