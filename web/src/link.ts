/** De verbinding met de Daisy via Web Serial. Verbindt vanzelf met een poort waar je al eens toestemming voor gaf, ook als die er pas later
 *  bij komt; na Verbreken niet meer. */
import { FrameParser, SPEC } from "./core";

const FILTER = { usbVendorId: 0x0483, usbProductId: 0x5740 }, RETRY_MS = 2000;

/** Wat we van Web Serial gebruiken (staat niet in de types van TypeScript). */
export interface SerialPortLike {
  readable: ReadableStream<Uint8Array> | null; writable: WritableStream<Uint8Array> | null;
  open(o: { baudRate: number; bufferSize: number }): Promise<void>; close(): Promise<void>;
}
export interface SerialLike extends EventTarget {
  getPorts(): Promise<SerialPortLike[]>;
  requestPort(o: { filters: object[] }): Promise<SerialPortLike>;
}

export interface LinkEvents {
  open(): void;
  frame(cmd: number, payload: Uint8Array): void;
  /** Niet (meer) verbonden; known: er is een poort waar we op wachten. */
  closed(why: string, known: boolean): void;
  /** Niet verbonden: is er een poort aangesloten waar al toestemming voor is? */
  near(yes: boolean): void;
}

export class Link {
  private port: SerialPortLike | null = null;
  private writer: WritableStreamDefaultWriter<Uint8Array> | null = null;
  private reader: ReadableStreamDefaultReader<Uint8Array> | null = null;
  private said: string | null = null;
  badFrames = 0;

  /** wanted: vanzelf verbinden met een poort die we kennen; niet meer na Verbreken. */
  constructor(private serial: SerialLike, private on: LinkEvents, private wanted = true) {
    for (const what of ["connect", "disconnect"]) serial.addEventListener(what, () => void this.look());
    setInterval(() => void this.look(), RETRY_MS);     // een poort die bezet was, of waar geen gebeurtenis van kwam
  }
  get connected() { return !!this.writer; }

  /** Een poort die we al kennen openen, als die er is. */
  async look() {
    if (this.port) return;
    const [p] = await this.serial.getPorts();
    this.on.near(!!p);
    if (!this.wanted || this.port) return;
    if (p) await this.open(p);
    else this.tell("", false);
  }

  /** Weer vanzelf verbinden, na Verbreken. */
  async resume() {
    this.wanted = true;
    await this.look();
  }

  /** De gebruiker een poort laten kiezen; before: voordat een andere verbinding daarvoor weg gaat. */
  async choose(before: () => Promise<unknown>) {
    const p = await this.serial.requestPort({ filters: [FILTER] });
    this.wanted = true;
    if (this.port && this.port !== p) {
      await before();
      await this.stop();
    }
    await this.open(p);
  }

  /** Met deze poort verbinden, zonder te kiezen (de computer zelf, zie pc/port.ts). */
  async attach(p: SerialPortLike) {
    this.wanted = true;
    await this.stop();
    await this.open(p);
  }

  /** Verbreken, en zo laten. */
  async leave() {
    this.wanted = false;
    await this.stop();
    void this.look();
  }

  private async stop() {
    await this.reader?.cancel().catch(() => {});
    while (this.port) await new Promise((r) => setTimeout(r, 10));     // run() ruimt op
  }

  private tell(why: string, known: boolean) {
    if (why === this.said) return;                     // niet elke twee seconden hetzelfde
    this.said = why;
    this.on.closed(why, known);
  }

  private async open(p: SerialPortLike) {
    if (this.port) return;
    this.port = p;
    try { await p.open({ baudRate: SPEC.baud, bufferSize: 65536 }); } catch (e) {
      this.port = null;
      return this.tell(`the port does not open (is another program or tab using it?): ${(e as Error).message}`, true);
    }
    void this.run(p);
  }

  private async run(p: SerialPortLike) {
    const parser = new FrameParser();
    let why = "";
    try {
      this.writer = p.writable!.getWriter();
      this.reader = p.readable!.getReader();
      this.said = null;
      this.on.open();
      for (;;) {
        const { value, done } = await this.reader.read();
        if (done) break;
        for (const [cmd, payload] of parser.feed(value)) {
          try { this.on.frame(cmd, payload); } catch (e) { reportError(e); }     // een fout van ons: in de console, de verbinding blijft
        }
        this.badFrames = parser.badFrames;
      }
    } catch (e) { why = (e as Error).message; }
    // De browser sluit een poort pas als wij beide stromen hebben losgelaten; anders blijft hij open en kan niemand er meer bij.
    const { writer, reader } = this;
    this.writer = null;
    this.reader = null;
    await writer?.abort().catch(() => {});             // (bij een poort die weg is, is dit al gebeurd)
    writer?.releaseLock();
    reader?.releaseLock();
    await p.close().catch((e: Error) => { why ||= `the port does not close: ${e.message}`; });
    this.port = null;
    this.tell(why || "disconnected", this.wanted);
  }

  /** Versturen; klaar als de browser alles heeft doorgegeven. */
  async send(frames: Uint8Array[]) {
    if (!this.writer || !frames.length) return;
    const all = new Uint8Array(frames.reduce((s, f) => s + f.length, 0));
    let at = 0;
    for (const f of frames) { all.set(f, at); at += f.length; }
    await this.writer.write(all).catch(() => {});      // (de leeskant merkt dat de verbinding weg is)
  }
}
