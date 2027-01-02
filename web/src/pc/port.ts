/** Deze computer als apparaat: de kern als WebAssembly (targets/pc) achter dezelfde soort poort als een Daisy, zodat de rest van de editor geen verschil
 *  ziet. Moet na een klik beginnen: eerder laat een browser geen geluid toe. MIDI en de audio-ingang vragen toestemming, dus die gaan pas aan als de patch ze
 *  gebruikt (use()). */
import { inflate } from "../firmware";
import type { SerialPortLike } from "../link";

/** Wat de audiodraad stuurt (worklet.ts): bytes voor de editor, MIDI naar buiten, het hele geheugen van de kern om op een nieuwe draad
 *  verder te gaan (een andere samplerate, of "move"), een bericht dat te
 *  laat kwam en opnieuw moet, of: dat was het laatste. */
export type FromWorklet = { tx: Uint8Array } | { midi: Uint8Array } | { rate: number; memory: ArrayBuffer } | { again: ToWorklet } | "end";
export type ToWorklet = { rx: Uint8Array } | { midi: Uint8Array } | "move" | "end";
/** Gekozen apparaten: een id van de browser, "" is de standaard (MIDI: alle), "none" geen. */
export interface Picks { audioIn: string; audioOut: string; midiIn: string; midiOut: string }
export type Pick = keyof Picks;
export const PICKS: Picks = { audioIn: "", audioOut: "", midiIn: "", midiOut: "" };
export interface Uses { audio: boolean; midi: boolean; sysex: boolean }
type Sink = AudioContext & { sinkId?: string; setSinkId?(id: string): Promise<void> };
const WATCH_MS = 500, WAIT_MS = 4000;
/** Een geluidskaart die niet antwoordt houdt de browser soms eindeloos op. */
const limit = <T>(p: Promise<T>): Promise<T> => Promise.race([p, new Promise<T>((_, no) => setTimeout(() => no(new Error("no answer")), WAIT_MS))]);

export class PcPort implements SerialPortLike {
  readable: ReadableStream<Uint8Array> | null = null;
  writable: WritableStream<Uint8Array> | null = null;
  ctx: AudioContext | null = null;
  node: AudioWorkletNode | null = null;
  private code: Uint8Array | null = null;
  private held: ToWorklet[] | null = null;             // tijdens het wisselen van samplerate
  private back = 0;                                    // zoveel daarvan kwam er terug
  private out: ReadableStreamDefaultController<Uint8Array> | null = null;
  private mic: MediaStream | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private midi: MIDIAccess | null = null;
  /** Het geluid stopte en was niet te redden: opnieuw verbinden helpt. */
  broken = false;
  private asked = new Set<string>();                   // wat al gevraagd is: een nee blijft een nee tot je opnieuw verbindt

  /** changed: er is iets bijgekomen om uit te kiezen. */
  constructor(private wasm: string, private script: string, private picks: Picks, private say: (text: string, bad?: boolean) => void, private changed: () => void) {}

  async open() {
    try {
      this.code = await inflate(this.wasm);
      this.readable = new ReadableStream<Uint8Array>({ start: (c) => { this.out = c; } });
      this.writable = new WritableStream<Uint8Array>({ write: (rx) => this.send({ rx }) });
      await this.start(48000);
      navigator.mediaDevices?.addEventListener("devicechange", this.plugged);
      this.timer = window.setInterval(() => this.watch(), WATCH_MS);
    } catch (e) {
      await this.close();
      throw e;
    }
  }
  /** De audio op deze samplerate (de browser rekent om naar de geluidskaart); memory: ga verder met deze kern. */
  private async start(rate: number, memory?: ArrayBuffer) {
    const ctx = (this.ctx = new AudioContext({ sampleRate: rate, latencyHint: "interactive" }));
    // een data-adres: uit een blob laadt Chrome hem niet als de pagina een los bestand is
    await ctx.audioWorklet.addModule(`data:text/javascript,${encodeURIComponent(this.script)}`);
    if (this.ctx !== ctx) return;                      // intussen verbroken
    const node = (this.node = new AudioWorkletNode(ctx, "direk", { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [2], processorOptions: { wasm: this.code, memory } }));
    node.port.onmessage = ({ data }: MessageEvent<FromWorklet>) => this.take(data);
    node.onprocessorerror = () => this.out?.error(new Error("the audio engine stopped with an error"));
    node.connect(ctx.destination);
    await this.sink();
    this.plug();
    await limit(ctx.resume()).catch(() => {});         // (lukt het niet, dan ziet watch() dat)
  }

  // ---- blijft het geluid lopen? -------------------------------------------------------------------------------------------------
  private timer = 0;
  private time = -1;                                   // zo ver was de klok van het geluid
  private still = 0;                                   // zoveel keer stond hij stil
  private tries = 0;
  private avoid: string | null = null;                 // deze uitgang geeft geen klok: de standaard, tot er weer een gekozen wordt
  /** Een geluidskaart (bluetooth) mag er 6 s over doen om te beginnen.
   *  Na het wisselen of losraken van een geluidskaart kan de browser het geluid gepauzeerd laten, en dan antwoordt de kern ook niet meer. Eerst
   *  hervatten, daarna verder op een nieuwe audiodraad. */
  private watch() {
    const { ctx, node } = this;
    if (!ctx || !node || this.held || this.sinking || navigator.userActivation?.hasBeenActive === false) { this.still = 0; return; }
    if (ctx.currentTime !== this.time) {
      this.time = ctx.currentTime;
      if (!this.still && this.tries) this.tries = 0;
      this.still = 0;
      return;
    }
    if (++this.still < (ctx.currentTime ? 8 : 12)) return void (this.still > 1 && ctx.resume().catch(() => {}));
    this.still = 0;
    if (++this.tries === 1) this.say("the audio stopped: starting it again");
    else if (this.picks.audioOut && this.avoid !== this.picks.audioOut) {
      this.avoid = this.picks.audioOut;
      this.say("the chosen audio output does not run: using the default", true);
    }
    node.port.postMessage("move" satisfies ToWorklet);
    setTimeout(() => {                                 // de draad zelf antwoordt ook niet
      if (this.node !== node || this.held) return;
      this.broken = true;
      this.out?.error(new Error("the audio stopped"));
    }, 2 * WATCH_MS);
  }
  /** Er is een apparaat bijgekomen of weg. */
  private plugged = () => {
    this.changed();
    void this.sink();
    if (this.mic?.getTracks().some((t) => t.readyState === "ended")) void this.openMic().catch(() => {});
  };
  private next: { rate: number; memory: ArrayBuffer } | null = null;
  private take(m: FromWorklet) {
    if (!this.ctx) return;                             // net verbroken
    if (m === "end") {
      const { rate, memory } = this.next!, old = this.ctx;
      this.next = null;
      this.node?.disconnect();
      this.node = null;
      void old?.close();
      void this.start(rate, memory).then(() => {
        const held = this.held ?? [];
        this.held = null;
        for (const h of held) this.send(h);
      }, (e: Error) => this.out?.error(e));
    } else if ("tx" in m) this.out?.enqueue(m.tx);
    else if ("midi" in m) this.midiOut(m.midi);
    else if ("again" in m) this.held?.splice(this.back++, 0, m.again);      // (voor wat hier intussen bij kwam)
    else {                                             // wat onderweg was komt eerst terug (again), dan "end"
      this.next = m;
      this.held = [];
      this.back = 0;
      this.node?.port.postMessage("end" satisfies ToWorklet);
    }
  }
  private send(m: ToWorklet) {
    if (this.held) this.held.push(m);
    else this.node?.port.postMessage(m);
  }
  async close() {
    const { ctx } = this;
    navigator.mediaDevices?.removeEventListener("devicechange", this.plugged);
    clearInterval(this.timer);
    this.node?.disconnect();
    for (const t of this.mic?.getTracks() ?? []) t.stop();
    for (const i of this.midi?.inputs.values() ?? []) i.onmidimessage = null;
    if (this.midi) this.midi.onstatechange = null;
    this.readable = this.writable = this.node = this.ctx = this.mic = this.source = this.midi = null;
    await ctx?.close().catch(() => {});
  }

  // ---- MIDI en de audio-ingang --------------------------------------------------------------------------------------------------
  /** Zet aan wat de patch gebruikt en nog niet aan stond. */
  use(u: Uses) {
    const ask = (what: string, f: () => Promise<void>, no: string) => {
      if (!this.ctx || this.asked.has(what)) return;
      this.asked.add(what);
      void f().then(this.changed, (e: Error) => { if (this.ctx) this.say(`${no}: ${e.message}`, true); });
    };
    if (u.audio) ask("audio", () => this.openMic(), "no sound from the audio input");
    if (u.sysex) ask("sysex", () => this.openMidi(true), "no MIDI with sysex");
    else if (u.midi && !this.asked.has("sysex")) ask("midi", () => this.openMidi(false), "no MIDI");
  }
  private micTurn = 0;
  private async openMic() {
    const id = this.picks.audioIn, turn = ++this.micTurn;
    for (const t of this.mic?.getTracks() ?? []) t.stop();
    this.mic = null;
    if (id !== "none") {
      if (!navigator.mediaDevices) throw new Error("this browser does not allow it here");
      const raw = { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: { ideal: 2 } };      // geluid zoals het is, geen telefoongesprek
      const mic = await navigator.mediaDevices.getUserMedia({ audio: { ...raw, ...(id ? { deviceId: { ideal: id } } : {}) } });
      if (!this.ctx || turn !== this.micTurn) return mic.getTracks().forEach((t) => t.stop());
      this.mic = mic;
    }
    this.plug();
  }
  private plug() {
    this.source?.disconnect();
    this.source = this.mic && this.ctx && this.node ? this.ctx.createMediaStreamSource(this.mic) : null;
    this.source?.connect(this.node!);
  }
  private sinking: Promise<void> | null = null;
  /** De gekozen uitgang. Een tegelijk: wisselen terwijl de vorige wissel nog loopt laat Chrome voorgoed gepauzeerd. */
  private sink(): Promise<void> {
    const all = async () => {
      let ctx: Sink | null = null, id = "";
      const want = () => (this.picks.audioOut === this.avoid ? "" : this.picks.audioOut);
      while (this.ctx && (ctx !== this.ctx || id !== want())) {
        ctx = this.ctx as Sink;
        id = want();
        if (ctx.setSinkId && (ctx.sinkId ?? "") !== id) await limit(ctx.setSinkId(id)).catch(() => { if (ctx === this.ctx && id === want()) this.say("the chosen audio output cannot be used now", true); });
      }
    };
    return (this.sinking ??= all().finally(() => { this.sinking = null; }));
  }
  private async openMidi(sysex: boolean) {
    if (!navigator.requestMIDIAccess) throw new Error("this browser has no MIDI");
    const midi = await navigator.requestMIDIAccess({ sysex });
    if (!this.ctx) return;
    for (const i of this.midi?.inputs.values() ?? []) i.onmidimessage = null;
    this.midi = midi;
    midi.onstatechange = () => { this.listen(); this.changed(); };
    this.listen();
  }
  private listen() {
    const pick = this.picks.midiIn;
    for (const i of this.midi?.inputs.values() ?? []) i.onmidimessage = !pick || i.id === pick ? (e) => { if (e.data) this.send({ midi: new Uint8Array(e.data) }); } : null;
  }
  /** Hele berichten achter elkaar. */
  private midiOut(all: Uint8Array) {
    const pick = this.picks.midiOut, outs = [...(this.midi?.outputs.values() ?? [])].filter((o) => !pick || o.id === pick);
    for (let at = 0; at < all.length;) {
      const st = all[at], kind = st & 0xf0, end = st === 0xf0 ? all.indexOf(0xf7, at) + 1 || all.length : at + (kind === 0xc0 || kind === 0xd0 ? 2 : 3), m = all.slice(at, end);
      for (const o of outs) try { o.send(m); } catch { /* net losgehaald, of sysex mag niet */ }
      at = end;
    }
  }

  /** De keuzes voor een van de vier; zonder toestemming geeft de browser geen namen. */
  async list(what: Pick): Promise<[string, string][]> {
    if (what === "midiIn" || what === "midiOut") {
      const all = [...((what === "midiIn" ? this.midi?.inputs : this.midi?.outputs)?.values() ?? [])] as MIDIPort[];
      return [["", "all"], ["none", "none"], ...all.map((p): [string, string] => [p.id, p.name || "?"])];
    }
    const kind = what === "audioIn" ? "audioinput" : "audiooutput", found = (await navigator.mediaDevices?.enumerateDevices().catch(() => [])) ?? [];
    return [["", "default"], ...(what === "audioIn" ? [["none", "none"] as [string, string]] : []), ...found.filter((d) => d.kind === kind && d.label && !["default", "communications"].includes(d.deviceId)).map((d): [string, string] => [d.deviceId, d.label])];
  }
  /** Een andere keuze (staat al in picks). */
  async picked(what: Pick) {
    if (what === "audioOut") {
      this.avoid = null;
      this.tries = 0;
      await this.sink();
    }
    else if (what === "midiIn") this.listen();
    else if (what === "audioIn" && this.asked.has("audio")) await this.openMic();
  }
}
