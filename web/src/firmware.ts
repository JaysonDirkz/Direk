/** Nieuwe firmware op de Daisy zetten over de gewone verbinding (core/Update.h), en na een nieuwe protocolversie de bewaarde patch uit de flash halen.
 *  De firmware zit in deze pagina (tools/build_web.py --firmware). Deze berichten staan los van de protocolversie en veranderen niet. */
import { CMD, crc32, encodeFrame, EVT, LIM, SPEC, unpackPatch, viewOf, type PatchRecord } from "./core";
import type { Settings } from "./session";

const INFO = 0, BEGIN = 1, DATA = 2, COMMIT = 3, READ = 4, PROGRESS = 5, DONE = 6;
const PIECE = 192, AHEAD = 3072, READ_MAX = 128, SECTOR = 4096;     // AHEAD: zoveel mag er onderweg zijn; de Daisy heeft een ring van 4 kB
const WHY = ["", "te groot voor deze Daisy", "onderweg beschadigd", "voor een ander bord", "niet compleet aangekomen", "de flash laat zich niet goed beschrijven"];

export interface Image { board: string; version: number; size: number; data: string }
/** Wat er in de pagina zit: firmware per bord, en de bootloader voor een nieuwe Daisy. */
export interface Bundle { apps: Image[]; bootloader?: string }
export interface Info { version: number; room: number; patches: number; board: string }
export interface Stored { rec: PatchRecord; settings: Settings }

export const inflate = async (b64: string): Promise<Uint8Array> =>
  new Uint8Array(await new Response(new Blob([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))]).stream().pipeThrough(new DecompressionStream("deflate"))).arrayBuffer());
const u32 = (...vals: number[]) => new Uint8Array(Uint32Array.from(vals).buffer);

export class Firmware {
  info: Info | null = null;                            // van de Daisy die er nu aan zit; null: (nog) onbekend, of hij kan het niet
  busy = false;
  private inbox: Uint8Array[] = [];
  private wake: (() => void) | null = null;
  private round = 0;                                   // telt verbindingen: een antwoord van een vorige telt niet
  private refused = false;
  private asked: Promise<void> = Promise.resolve();
  private expect = 0;                                  // deze versie is er net op gezet

  constructor(readonly bundle: Bundle, private send: (frames: Uint8Array[]) => Promise<void>, private on: { changed(): void; status(text: string, bad?: boolean): void }) {}

  opened() {
    this.closed();
    this.asked = this.ask();
  }
  closed() {
    this.round++;
    this.info = null;
    this.refused = false;
    this.inbox = [];
    this.wake?.();
    this.on.changed();
  }
  /** Een bericht van de Daisy; true als het hiervoor was. */
  frame(cmd: number, p: Uint8Array): boolean {
    if (cmd === EVT.UPDATE) this.inbox.push(p);
    else if (cmd === EVT.ERROR && p[0] === SPEC.errors.BAD_CMD && p[1] === CMD.UPDATE) { this.refused = true; this.on.changed(); }
    else return false;
    this.wake?.();
    return true;
  }
  /** Wat er over de firmware van deze Daisy te zeggen valt. */
  get about(): string {
    const i = this.info, ours = i && this.bundle.apps.find((a) => a.board === i.board);
    if (!i) return this.refused ? "te oud om vanuit de app bij te werken" : "nog geen Daisy verbonden";
    if (!ours) return `versie ${i.version}; de app heeft geen firmware voor ${i.board}`;
    return `versie ${i.version}, ${ours.version > i.version ? `versie ${ours.version} is er` : ours.version < i.version ? `nieuwer dan in de app (${ours.version})` : "de nieuwste"}`;
  }
  /** De firmware uit de pagina, als die nieuwer is dan wat er op deze Daisy staat. */
  get newer(): Image | null {
    const i = this.info;
    return (i && this.bundle.apps.find((a) => a.board === i.board && a.version > i.version)) ?? null;
  }

  private message(kind: number, ...parts: Uint8Array[]) {
    return encodeFrame(CMD.UPDATE, [kind, ...parts.flatMap((p) => [...p])]);
  }
  /** Het eerste bericht van een van deze soorten; null als het niet kwam (ook: verbroken of geweigerd). */
  private async reply(kinds: number[], ms: number): Promise<Uint8Array | null> {
    const round = this.round, end = performance.now() + ms;
    for (;;) {
      if (round !== this.round || this.refused) return null;
      const k = this.inbox.findIndex((p) => kinds.includes(p[0]));
      if (k >= 0) return this.inbox.splice(k, 1)[0];
      const left = end - performance.now();
      if (left <= 0) return null;
      await new Promise<void>((ok) => { const t = setTimeout(ok, left); this.wake = () => { clearTimeout(t); ok(); }; });
      this.wake = null;
    }
  }
  private async request(kind: number, parts: Uint8Array[], answers = [kind], ms = 1000, times = 3): Promise<Uint8Array | null> {
    const round = this.round;
    for (let k = 0; k < times && round === this.round && !this.refused; k++) {
      this.inbox = [];
      await this.send([this.message(kind, ...parts)]);
      const p = await this.reply(answers, ms);
      if (p) return p;
    }
    return null;
  }

  private async ask() {
    const p = await this.request(INFO, [], [INFO], 1000, 5);
    if (!p) return;
    const v = viewOf(p);
    this.info = { version: v.getUint32(1, true), room: v.getUint32(5, true), patches: v.getUint32(9, true), board: new TextDecoder().decode(p.subarray(13)) };
    if (this.expect) {
      const ok = this.info.version === this.expect;
      this.on.status(ok ? `firmware ${this.expect} staat op de Daisy` : `de Daisy draait nog firmware ${this.info.version}`, !ok);
      this.expect = 0;
    }
    this.on.changed();
  }

  /** Zet `image` op de Daisy; klaar als hij opnieuw begint. Gooit een Error met een uitleg als het niet lukt. */
  async install(image: Image) {
    this.busy = true;
    this.on.changed();
    let writing = false;
    try {
      const all = await inflate(image.data), size = all.length, say = (what: string, done: number) => this.on.status(`firmware ${image.version} ${what}: ${Math.floor(100 * done)}%`);
      const check = (p: Uint8Array | null) => { if (!p) throw new Error("de Daisy antwoordt niet"); if (p[1]) throw new Error(WHY[p[1]] ?? `fout ${p[1]}`); };
      check(await this.request(BEGIN, [u32(size, crc32(all))]));
      for (let have = 0, sent = 0, quiet = 0; have < size;) {
        const frames: Uint8Array[] = [];
        for (; sent < size && sent - have < AHEAD; sent += PIECE) frames.push(this.message(DATA, u32(sent), all.subarray(sent, sent + PIECE)));
        await this.send(frames);
        const p = await this.reply([DATA], 1000), at = p ? viewOf(p).getUint32(1, true) : 0;
        if (at > have) { have = at; quiet = 0; say("sturen", have / size); }
        else if (!p) {                                 // er ging iets verloren: verder vanaf wat hij heeft
          if (++quiet > 5) throw new Error("de Daisy antwoordt niet meer");
          sent = have;
        }
      }
      for (let k = 0; ; k++) {
        const p = await this.request(COMMIT, [], [COMMIT, PROGRESS, DONE], 5000, 1);
        if (!p || p[0] === COMMIT) check(p);
        writing = true;
        let q: Uint8Array | null;
        while ((q = await this.reply([PROGRESS, DONE], 10000)) && q[0] === PROGRESS) { const v = viewOf(q); say("in de flash zetten (haal de kabel er niet uit)", v.getUint32(1, true) / v.getUint32(5, true)); }
        if (!q) throw new Error("de Daisy meldt niet dat hij klaar is");
        if (!q[1]) break;
        if (k === 2) check(q);
      }
      this.expect = image.version;
      this.on.status(`firmware ${image.version} staat erop: de Daisy begint opnieuw. Komt hij niet vanzelf terug, klik dan op Verbinden`);
    } catch (e) {
      const why = (e as Error).message;
      throw new Error(writing ? `firmware bijwerken is afgebroken: ${why}. Laat de Daisy aan staan en probeer het nog eens; lukt dat niet, gebruik dan Daisy > Nieuwe Daisy inrichten`
        : `firmware niet bijgewerkt: ${why}. De Daisy draait gewoon door op de oude`);
    } finally {
      this.busy = false;
      this.on.changed();
    }
  }

  // ---- de bewaarde patch van een vorige firmware -----------------------------------------------------------------------------------
  private async read(at: number, n: number): Promise<Uint8Array | null> {
    const out = new Uint8Array(n);
    for (let o = 0; o < n; o += READ_MAX) {
      const len = Math.min(READ_MAX, n - o), p = await this.request(READ, [u32(at + o), Uint8Array.of(len)]);
      if (!p || viewOf(p).getUint32(1, true) !== at + o || p.length !== 5 + len) return null;
      out.set(p.subarray(5), o);
    }
    return out;
  }
  /** De laatst bewaarde patch, als die van een andere protocolversie is: die laadt de firmware zelf niet meer. */
  async stored(): Promise<Stored | null> {
    await this.asked;
    const slots: { at: number; seq: number; len: number; crc: number }[] = [];
    for (let at = 0; at < (this.info?.patches ?? 0); at += SECTOR) {                // een vak begint op een sector: NGF2, volgnummer, lengte, CRC32
      const h = await this.read(at, 16), v = h && viewOf(h);
      if (!v) return null;
      if (v.getUint32(0, true) === 0x3246474e && v.getUint32(8, true) < 128 * 1024) slots.push({ at, seq: v.getUint32(4, true), len: v.getUint32(8, true), crc: v.getUint32(12, true) });
    }
    for (const s of slots.sort((a, b) => b.seq - a.seq)) {
      const b = await this.read(s.at + 16, s.len);
      if (!b || crc32(b) !== s.crc) continue;
      if (b[0] !== 0xb9 || b[1] === SPEC.protocol_version) return null;             // (van deze versie: dan is er niets kwijt)
      const v = viewOf(b), u16 = (o: number) => v.getUint16(o, true), meta = new Uint8Array(LIM.meta_bytes), n = u16(12);
      if (n > meta.length) return null;
      meta.set(b.subarray(b.length - 1 - n, b.length - 1));                          // achteraan, voor de crc8
      const rec = await unpackPatch(meta);
      return rec && { rec, settings: { samplerate: v.getUint32(16, true), blocksize: u16(20), usb_in: b[22], usb_out: b[23] } };
    }
    return null;
  }
}
