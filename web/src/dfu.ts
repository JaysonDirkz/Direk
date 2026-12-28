/** Firmware via USB-DFU (WebUSB), voor een Daisy die nog niets kan: eerst de bootloader via het opstartprogramma in de chip (BOOT + RESET), dan
 *  de app via die bootloader. DfuSe, zoals dfu-util: elk stuk krijgt zijn adres (commando 0x21) en gaat als blok 2. */

interface Transfer { status?: string; data?: DataView }
interface Setup { requestType: "class" | "standard"; recipient: "interface" | "device"; request: number; value: number; index: number }
export interface UsbDeviceLike {
  configuration: { interfaces: { interfaceNumber: number; alternates: { alternateSetting: number; interfaceClass: number; interfaceName?: string }[] }[] } | null;
  open(): Promise<void>; close(): Promise<void>; selectConfiguration(n: number): Promise<void>; claimInterface(n: number): Promise<void>; selectAlternateInterface(n: number, alt: number): Promise<void>;
  controlTransferOut(s: Setup, data?: BufferSource): Promise<Transfer>; controlTransferIn(s: Setup, length: number): Promise<Transfer>;
}
export interface UsbLike extends EventTarget { getDevices(): Promise<UsbDeviceLike[]>; requestDevice(o: { filters: object[] }): Promise<UsbDeviceLike> }
export const DFU = { vendorId: 0x0483, productId: 0xdf11 };

const DNLOAD = 1, GETSTATUS = 3, CLRSTATUS = 4, ABORT = 6;
const IDLE = 2, BUSY = 4, DNLOAD_IDLE = 5, ERROR = 10;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export interface Sector { at: number; size: number }
/** "@Naam /0x90000000/64*4Kg,.../0x90040000/60*64Kg": alle sectoren die te wissen zijn. */
export function sectors(name: string): Sector[] {
  const out: Sector[] = [], parts = name.split("/").slice(1).map((s) => s.trim());
  for (let k = 0; k + 1 < parts.length; k += 2) {
    let at = Number(parts[k]);
    for (const m of parts[k + 1].matchAll(/(\d+)\s*\*\s*(\d+)\s*([ KM])?B?([a-g])/g)) {
      const size = Number(m[2]) * ({ K: 1024, M: 1048576 }[m[3]] ?? 1);
      for (let i = 0; i < Number(m[1]); i++, at += size) if ((m[4].charCodeAt(0) - 96) & 2) out.push({ at, size });
    }
  }
  return out;
}

export class Dfu {
  private constructor(private d: UsbDeviceLike, private itf: number, private piece: number, readonly sectors: Sector[]) {}
  static async open(d: UsbDeviceLike): Promise<Dfu> {
    await d.open();
    try {
      if (!d.configuration) await d.selectConfiguration(1);
      for (const i of d.configuration!.interfaces) for (const a of i.alternates) {
        const list = a.interfaceClass === 0xfe ? sectors(a.interfaceName ?? "") : [];
        if (!list.some((s) => s.at === 0x08000000 || s.at === 0x90000000 || s.at === 0x90040000)) continue;
        await d.claimInterface(i.interfaceNumber);
        await d.selectAlternateInterface(i.interfaceNumber, a.alternateSetting);
        const { data } = await d.controlTransferIn({ requestType: "standard", recipient: "device", request: 6, value: 0x0200, index: 0 }, 1024);
        let piece = 1024;                              // de DFU-beschrijving (soort 0x21) zegt hoe groot een stuk mag zijn
        for (let k = 0; data && k + 1 < data.byteLength && data.getUint8(k); k += data.getUint8(k)) if (data.getUint8(k + 1) === 0x21) piece = data.getUint16(k + 5, true);
        const dfu = new Dfu(d, i.interfaceNumber, Math.min(piece, 4096), list);
        await dfu.idle();
        return dfu;
      }
      throw new Error("dit apparaat heeft geen flash om te beschrijven");
    } catch (e) {
      await d.close().catch(() => {});
      throw e;
    }
  }
  /** Het opstartprogramma in de chip (true) of de Daisy-bootloader (false). */
  get rom() { return this.sectors.some((s) => s.at === 0x08000000); }

  private out(request: number, value = 0, data?: Uint8Array) { return this.d.controlTransferOut({ requestType: "class", recipient: "interface", request, value, index: this.itf }, data as BufferSource | undefined); }
  private async status() {
    const { data } = await this.d.controlTransferIn({ requestType: "class", recipient: "interface", request: GETSTATUS, value: 0, index: this.itf }, 6);
    if (!data || data.byteLength < 6) throw new Error("geen antwoord op GETSTATUS");
    return { status: data.getUint8(0), wait: data.getUint8(1) | (data.getUint8(2) << 8) | (data.getUint8(3) << 16), state: data.getUint8(4) };
  }
  private async idle() {
    for (let k = 0; k < 4; k++) {
      const { state } = await this.status();
      if (state === IDLE) return;
      await this.out(state === ERROR ? CLRSTATUS : ABORT);
    }
    throw new Error("de bootloader is niet klaar om te ontvangen");
  }
  private async download(block: number, data: Uint8Array) {
    const r = await this.out(DNLOAD, block, data);
    if (r.status && r.status !== "ok") throw new Error("de bootloader weigert de gegevens");
    let s = await this.status();
    for (const end = performance.now() + 30000; s.state === BUSY && performance.now() < end;) { await sleep(s.wait); s = await this.status(); }
    if (s.state !== DNLOAD_IDLE || s.status) throw new Error(`schrijven mislukt (status ${s.status}, toestand ${s.state})`);
  }
  private command(code: number, at: number) { return this.download(0, Uint8Array.of(code, at & 255, (at >> 8) & 255, (at >> 16) & 255, at >>> 24)); }

  /** Wissen en schrijven vanaf adres `at`, en het programma starten. */
  async write(at: number, body: Uint8Array, progress: (done: number) => void) {
    const end = at + body.length, todo = this.sectors.filter((s) => s.at < end && s.at + s.size > at);
    if (!todo.length || todo[0].at !== at || todo.at(-1)!.at + todo.at(-1)!.size < end) throw new Error("dit past niet in de flash van dit apparaat");
    const steps = todo.length + Math.ceil(body.length / this.piece);
    let n = 0;
    for (const s of todo) { await this.command(0x41, s.at); progress(++n / steps); }
    for (let o = 0; o < body.length; o += this.piece) {
      await this.command(0x21, at + o);
      await this.download(2, body.subarray(o, o + this.piece));
      progress(++n / steps);
    }
    await this.command(0x21, at);
    await this.out(DNLOAD, 0);                         // leeg: klaar, starten. Het apparaat is dan weg, dus de rest mag mislukken
    await this.status().catch(() => {});
    await this.d.close().catch(() => {});
  }
  close() { return this.d.close().catch(() => {}); }
}
