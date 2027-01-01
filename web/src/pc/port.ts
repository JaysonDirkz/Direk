/** Deze computer als apparaat: de kern als WebAssembly (targets/pc) achter dezelfde soort poort als een Daisy, zodat de rest van de editor geen verschil
 *  ziet. Moet na een klik beginnen: eerder laat een browser geen geluid toe. */
import { inflate } from "../firmware";
import type { SerialPortLike } from "../link";

const RATE = 48000;                                    // zie board.json; de browser rekent zelf om naar de geluidskaart

export class PcPort implements SerialPortLike {
  readable: ReadableStream<Uint8Array> | null = null;
  writable: WritableStream<Uint8Array> | null = null;
  ctx: AudioContext | null = null;
  node: AudioWorkletNode | null = null;
  constructor(private wasm: string, private script: string) {}

  async open() {
    const ctx = (this.ctx = new AudioContext({ sampleRate: RATE, latencyHint: "interactive" }));
    try {
      const wasm = await inflate(this.wasm);
      // een data-adres: uit een blob laadt Chrome hem niet als de pagina een los bestand is
      await ctx.audioWorklet.addModule(`data:text/javascript,${encodeURIComponent(this.script)}`);
      const node = (this.node = new AudioWorkletNode(ctx, "direk", { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [2], processorOptions: { wasm } }));
      this.readable = new ReadableStream<Uint8Array>({
        start(c) {
          node.port.onmessage = ({ data }: MessageEvent<Uint8Array>) => c.enqueue(data);
          node.onprocessorerror = () => c.error(new Error("de kern is gestopt door een fout"));
        },
      });
      this.writable = new WritableStream<Uint8Array>({ write(b) { node.port.postMessage(b); } });
      node.connect(ctx.destination);
      await ctx.resume();
    } catch (e) {
      await this.close();
      throw e;
    }
  }
  async close() {
    this.node?.disconnect();
    await this.ctx?.close();
    this.readable = this.writable = this.node = this.ctx = null;
  }
}
