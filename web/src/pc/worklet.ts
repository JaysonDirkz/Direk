/** De geluidskaart rond de kern (targets/pc, als WebAssembly): draait op de audiodraad van de browser. Berichten heen en terug zijn de bytes van en voor
 *  de editor, precies zoals ze bij een Daisy over USB gaan. */
declare const sampleRate: number, currentFrame: number;
declare class AudioWorkletProcessor { readonly port: MessagePort; constructor(o?: unknown); }
declare function registerProcessor(name: string, c: new (o: { processorOptions: { wasm: Uint8Array } }) => AudioWorkletProcessor): void;

interface Core {
  memory: WebAssembly.Memory; _initialize(): void; pc_init(): void; pc_in(c: number): number; pc_out(c: number): number; pc_rx(): number; pc_tx(): number;
  pc_block_us(): number; pc_feed(n: number): void; pc_loop(ms: number): number; pc_load(us: number): void; pc_run(n: number): void;
}
const RX = 1024, CHANNELS = 2, LOAD_MS = 250;

class Pc extends AudioWorkletProcessor {
  private core: Core;
  private bytes: Uint8Array;
  private ins: Float32Array[];
  private outs: Float32Array[];
  private spent = 0;                                   // ms rekenen sinds `since` (frames)
  private since = 0;
  private load = 0;                                    // us per blok van de patch

  constructor(o: { processorOptions: { wasm: Uint8Array } }) {
    super();
    const c = (this.core = new WebAssembly.Instance(new WebAssembly.Module(o.processorOptions.wasm as BufferSource)).exports as unknown as Core);
    c._initialize();
    c.pc_init();
    this.bytes = new Uint8Array(c.memory.buffer);
    const view = (at: number) => new Float32Array(c.memory.buffer, at, 128), each = (f: (k: number) => number) => Array.from({ length: CHANNELS }, (_, k) => view(f(k)));
    this.ins = each(c.pc_in);
    this.outs = each(c.pc_out);
    this.port.onmessage = ({ data }: MessageEvent<Uint8Array>) => {
      for (let at = 0; at < data.length; at += RX) {
        const part = data.subarray(at, at + RX);
        this.bytes.set(part, c.pc_rx());
        c.pc_feed(part.length);
      }
    };
  }
  process(inputs: Float32Array[][], outputs: Float32Array[][]): boolean {
    const c = this.core, [input] = inputs, [output] = outputs, n = output[0].length, t0 = Date.now();
    for (let k = 0; k < CHANNELS; k++) if (input[k]) this.ins[k].set(input[k]); else this.ins[k].fill(0);
    c.pc_run(n);
    for (let k = 0; k < output.length; k++) output[k].set(this.outs[k]);
    // Er is hier alleen een klok in hele milliseconden. Over veel blokken samen klopt het gemiddelde toch: vaak 0 en soms 1.
    this.spent += Date.now() - t0;
    const ms = ((currentFrame - this.since) * 1000) / sampleRate;
    if (ms >= LOAD_MS) {
      this.load = (this.spent / ms) * c.pc_block_us();
      this.spent = 0;
      this.since = currentFrame;
    }
    c.pc_load(Math.round(this.load));
    const len = c.pc_loop(Math.round((currentFrame * 1000) / sampleRate));
    if (len) {
      const at = c.pc_tx(), out = this.bytes.slice(at, at + len);
      this.port.postMessage(out, [out.buffer]);
    }
    return true;
  }
}
registerProcessor("direk", Pc);
