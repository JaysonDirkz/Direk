/** De graph uit de MCU ophalen, in stukken die elk gecontroleerd worden (editor/dumpread.py). Het Windows-stuurprogramma gooit soms iets weg
 *  als er te veel ongelezen klaarstaat; daarom vragen we steeds een stuk dat ruim onder die grens blijft, en opnieuw als er iets mist. */
import { crc32, DUMP_CELLS, DUMP_END, DUMP_HEAD, DUMP_META, DUMP_PROG, msgDump, viewOf, type DumpMsg } from "./protocol";

const CHUNK = 4096, WAIT = 0.5, TRIES = 8;  // bytes per stuk; seconden zonder nieuw bericht; zo vaak vragen we hetzelfde stuk
type Part = [number, number, number];      // soort, eerste, aantal

/** start() geeft het eerste frame; geef elk DUMP-bericht aan feed() en roep tick() regelmatig aan: beide geven het frame dat nu gestuurd moet
 *  worden, of null. Klaar als `done`, mislukt als `failed`. */
export class DumpReader {
  private buf: Uint8Array[];
  plen = 0; watch = 0; ctrl = 0; ovl = 0; rate = 0; block = 0; usb: [number, number] = [0, 0];
  done = false; failed = false; retries = 0;
  private todo: Part[] = [];
  private cur: Part = [DUMP_HEAD, 0, 0];
  private have = new Set<number>();
  private tries = 0;
  private deadline = 0;

  constructor(progBytes: number, cells: number, metaBytes: number) {
    this.buf = [new Uint8Array(0), new Uint8Array(progBytes), new Uint8Array(4 * cells), new Uint8Array(metaBytes)];
  }
  get prog() { return this.buf[DUMP_PROG].slice(0, this.plen); }
  get meta() { return this.buf[DUMP_META].slice(); }
  get cells(): number[] { const b = this.buf[DUMP_CELLS], v = viewOf(b); return Array.from({ length: b.length / 4 }, (_, i) => v.getFloat32(4 * i, true)); }

  start(now: number) { return this.ask(now); }

  private ask(now: number): Uint8Array | null {
    if (this.tries >= TRIES) { this.failed = true; return null; }
    this.tries++;
    this.have = new Set();
    this.deadline = now + WAIT;
    return msgDump(...this.cur);
  }
  private again(now: number) { this.retries++; return this.ask(now); }
  private next(now: number) {
    const p = this.todo.shift();
    if (!p) { this.done = true; return null; }
    this.cur = p;
    this.tries = 0;
    return this.ask(now);
  }

  tick(now: number) { return this.done || this.failed || now < this.deadline ? null : this.again(now); }

  feed(m: DumpMsg, now: number): Uint8Array | null {
    if (this.done || this.failed) return null;
    const [cur, first, count] = this.cur;
    if (m.kind === DUMP_HEAD) {
      if (cur !== DUMP_HEAD) return null;                    // een dubbele kop, van een herhaalde vraag
      let metaLen: number, ui: number, uo: number;
      [this.plen, this.watch, this.ctrl, this.ovl, metaLen, this.rate, this.block, ui, uo] = m.head;
      this.usb = [ui, uo];
      for (const [k, n] of [[DUMP_PROG, this.plen], [DUMP_CELLS, this.buf[DUMP_CELLS].length], [DUMP_META, metaLen]]) {
        if (n > this.buf[k].length) { this.failed = true; return null; }   // past niet bij wat de MCU in PONG meldde
        for (let o = 0; o < n; o += CHUNK) this.todo.push([k, o, Math.min(CHUNK, n - o)]);
      }
      return this.next(now);
    }
    if (m.kind === DUMP_END) {
      if (m.part.some((v, i) => v !== this.cur[i])) return null;           // van een eerdere vraag
      const whole = this.have.size === count && crc32(this.buf[cur].subarray(first, first + count)) === m.crc;
      return whole ? this.next(now) : this.again(now);
    }
    if (m.kind === cur && first <= m.at && m.at + m.bytes.length <= first + count) {
      this.buf[cur].set(m.bytes, m.at);
      for (let i = 0; i < m.bytes.length; i++) this.have.add(m.at + i);
      this.deadline = now + WAIT;                            // er komt nog iets: een drukke MCU mag er langer over doen
    }
    return null;
  }
}
