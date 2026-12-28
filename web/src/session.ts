/** De patch op de Daisy: ophalen, de waarden volgen, en elke wijziging meteen sturen. Er wordt niets op de Daisy bewaard: na uitzetten draait
 *  weer wat er bewaard stond. */
import {
  DUMP_CELLS, DUMP_END, decodeCells, decodeDump, decodeError, decodePong, decodeStats, Device, DumpReader, EVT, Graph, GraphError, gridCells, isValueWidget, msgDump, msgPing, push, setAudio, SPEC, stateIndex,
  statesOf, toRaw, typeOf, unpackPatch, walkFids, type Compiled, type GNode, type GraphDict, type Link as Wire, type Pong, type Uid,
} from "./core";
import type { Link } from "./link";

export interface SessionEvents {
  /** De patch die op de Daisy staat (null: geen). Geeft de graph die op het scherm komt en met de Daisy meeloopt, of null als het scherm
   *  iets anders blijft tonen. */
  patch(root: Graph | null, file: string): Graph | null;
  /** Staat er op het scherm iets dat hier bewerkt is? Dan is dat de goede versie, niet wat er op de Daisy staat. */
  edited(): boolean;
  /** Een fout in de patch, of null als hij klopt. */
  problem(e: GraphError | null): void;
  live(on: boolean): void;                             // het scherm en de Daisy lopen (niet) meer gelijk
  values(): void;                                      // waarden of standen veranderd
  status(text: string, bad?: boolean): void;
  stats(text: string, bad: boolean): void;
  /** De cellen waar het scherm nu de waarde van wil weten. */
  looking(): number[];
}
type Settings = Pick<GraphDict, "samplerate" | "blocksize" | "usb_in" | "usb_out">;

const PING_MS = 500, TICK_MS = 100;
const LOOK_MS = 50, LOOK_WAIT = 500, LOOK_CELLS = 1024, LOOK_GAP = 16;   // cellen opvragen: hooguit zo vaak, zo lang wachten op antwoord, zoveel per keer; kleine gaten gaan mee
const now = () => performance.now() / 1000;
const same = (a: Uint8Array, b: Uint8Array) => a.length === b.length && a.every((v, i) => v === b[i]);

export class Session {
  root = new Graph();                                  // de patch op het scherm
  compiled: Compiled | null = null;                    // de laatste keer dat hij klopte
  settings: Settings = {};
  cells = new Float32Array(0);
  moved = new Float64Array(0);                         // wanneer elke cel voor het laatst veranderde (performance.now())
  audio: Settings = {};                                // samplerate en blokgrootte zolang de patch niet op de Daisy staat
  held: Uid | null = null;                             // de bediening die je nu vasthoudt: die loopt niet mee met de Daisy
  flashed = new Map<GNode, number>();                  // knoppen die even oplichten, tot dit tijdstip (ms)
  log = { cells: 0, compiles: 0, sent: 0, retries: 0, readMs: 0 };   // voor de test
  private isLive = false;
  private device = new Device();
  private offline = new Device();                      // om te controleren zonder Daisy
  private sent: Compiled | null = null;                // wat er op de Daisy draait, als wij het gestuurd of gelezen hebben
  private dirty = false;                               // het programma is veranderd en nog niet gestuurd
  private timer = 0;
  private resent = -9;
  private pong: Pong | null = null;
  private dump: DumpReader | null = null;
  private started = 0;
  private odd = 0;                                     // keren op rij dat de Daisy een ander programma meldde
  private changed = new Set<GNode>();                  // boxen (van een matrix: de matrix) met een nieuwe stand die nog weg moet
  private fids = new Map<GNode, Uid[]>();              // hun nummers in de platte graph: een per kopie van een loop
  private host = new Map<GNode, GNode>();              // cel -> zijn matrix
  private synced = false;                              // de Daisy heeft precies wat wij denken: dan volstaat het sturen van de stand
  private busy = false;
  private follow: { cell: number; f: Uid; n: GNode; widget: string; states: number }[] = [];
  private pulses = new Map<GNode, number>();

  constructor(private link: () => Link | null, private on: SessionEvents) {
    setInterval(() => this.tick(), TICK_MS);
  }

  // ---- ophalen ------------------------------------------------------------------------------------------------------------
  private lastPing = 0;
  opened() {
    this.pong = null;
    this.dump = null;
    this.lastPing = 0;
    this.on.status("verbonden, wacht op antwoord");
    this.tick();
  }
  closed() {
    this.pong = null;
    this.dump = null;
    this.look = null;
    this.follow = [];
    this.setLive(false);
  }
  /** Loopt het scherm gelijk met de Daisy? Zo niet, dan verandert bedienen en bewerken alleen het scherm. */
  get live(): boolean { return this.isLive; }
  get ready(): boolean { return !!this.pong && !this.dump; }
  private setLive(on: boolean) {
    if (!on) this.changed.clear();
    this.isLive = on;
    this.on.live(on);
  }

  private send(f: Uint8Array | null) { if (f) void this.link()?.send([f]); }

  private tick() {
    const l = this.link();
    if (!l?.connected) return;
    if (!this.pong) {
      if (now() - this.lastPing < PING_MS / 1000) return;
      this.lastPing = now();
      this.send(msgPing());
    } else if (this.dump) this.step(this.dump.tick(now()));
    else this.ask();
  }

  // ---- de waarden op de draden in beeld ---------------------------------------------------------------------------------------
  /** De Daisy meldt zelf alleen de cellen van meters en getalboxen. De andere vragen we op, en alleen wat in beeld is: dan kost het de Daisy niets
   *  als er niemand kijkt. Steeds een vraag tegelijk; todo: de stukken [eerste, aantal] die in deze ronde nog moeten. */
  private lookAt = 0;                                  // eerder begint er geen nieuwe ronde
  private look: { asked: number; start: number; todo: [number, number][] } | null = null;
  private ask() {
    const t = performance.now();
    if (this.look ? t - this.look.asked < LOOK_WAIT : t < this.lookAt) return;
    this.look = null;
    if (!this.isLive || document.hidden) return;
    const todo: [number, number][] = [];
    for (const c of [...new Set(this.on.looking())].sort((a, b) => a - b)) {
      const last = todo.at(-1);
      if (last && c - last[0] < LOOK_CELLS && c - (last[0] + last[1]) <= LOOK_GAP) last[1] = c - last[0] + 1;
      else todo.push([c, 1]);
    }
    if (todo.length) this.next((this.look = { asked: t, start: t, todo }));
  }
  private next(l: NonNullable<Session["look"]>) {
    const p = l.todo.shift();
    if (p) {
      l.asked = performance.now();
      return this.send(msgDump(DUMP_CELLS, 4 * p[0], 4 * p[1]));
    }
    this.look = null;
    this.lookAt = l.start + LOOK_MS;
    setTimeout(() => { if (this.pong && !this.dump) this.ask(); }, Math.max(0, this.lookAt - performance.now()) + 1);
  }
  /** Nieuwe waarden, vanaf cel first. True: er is er een veranderd. */
  private store(first: number, vals: ArrayLike<number>): boolean {
    const { cells } = this, at = performance.now(), n = Math.min(vals.length, cells.length - first);
    let any = false;
    for (let i = 0; i < n; i++) {
      if (Object.is(cells[first + i], vals[i])) continue;
      cells[first + i] = vals[i];
      this.moved[first + i] = at;
      any = true;
    }
    return any;
  }
  private take(cells: typeof this.cells) {
    this.cells = cells;
    this.moved = new Float64Array(cells.length).fill(-Infinity);
  }

  /** Alles (opnieuw) van de Daisy ophalen. */
  read() {
    const p = this.pong;
    if (!p) return;
    this.odd = 0;
    this.changed.clear();
    this.started = performance.now();
    this.look = null;
    this.dump = new DumpReader(p.prog_bytes, p.cells, p.meta_bytes);
    this.step(this.dump.start(now()));
  }
  private step(f: Uint8Array | null) {
    const d = this.dump;
    if (d?.failed) {
      this.dump = null;
      this.on.status("uitlezen mislukt: klik op Verbreken en verbind opnieuw", true);
    }
    this.send(f);
  }

  private async finish(d: DumpReader) {
    const p = this.pong!, rate = d.rate || p.sample_rate, block = d.block || p.block, { prog, cells, meta } = d;
    const daisy: Settings = { ...(rate !== 48000 ? { samplerate: rate } : {}), ...(block !== 48 ? { blocksize: block } : {}), ...(d.usb[0] ? { usb_in: d.usb[0] } : {}),
      ...(d.usb[1] ? { usb_out: d.usb[1] } : {}) };
    const rec = await unpackPatch(meta);
    if (this.dump !== d) return;                       // intussen verbroken of opnieuw begonnen
    this.dump = null;
    this.take(Float32Array.from(cells));
    this.settings = daisy;
    this.log.retries += d.retries;
    this.log.readMs = Math.round(performance.now() - this.started);
    this.pulses.clear();
    if (this.sent && this.on.edited() && same(this.sent.program, prog)) {      // hier bewerkt en de Daisy draait nog wat wij stuurden: gewoon verder
      const { shadow } = this.device.layout;
      for (const cell of shadow.keys()) shadow.set(cell, toRaw(cells[cell]));
      this.setLive(true);
      this.edited(0);
      return this.on.status("weer verbonden: verder met deze patch");
    }
    setAudio(rate, block);
    this.device = new Device();
    this.device.configure(p);
    this.sent = null;
    let g: Graph, how = "", file = "", c: Compiled;
    try {
      g = this.device.adopt(d.plen, d.watch, prog, cells, meta, d.ctrl);
      if (rec) {
        try {
          g = this.device.recall(rec, prog, cells);
          file = rec.file ?? "";
        } catch (e) { how = ` (zonder subpatches: ${(e as Error).message})`; }
      }
      if (g.hasIf) throw new GraphError(`er staat een if-box in, en de complete patch staat niet (goed) op de Daisy${how}`);
      c = this.device.compile(g, true);
    } catch (e) { return this.on.status(`de patch op de Daisy is niet te laden: ${(e as Error).message}`, true); }
    const root = this.on.patch(g, file || "patch.direk");
    if (!root) return this.on.status("verbonden: op de Daisy staat een andere patch dan op het scherm");
    if (root !== g) c = this.device.compile(root, true);
    this.root = root;
    this.compiled = this.sent = c;
    this.dirty = false;
    this.synced = same(c.program, prog) && !c.writes.length;
    if (!this.synced) how += " (het programma op de Daisy wijkt af: bij de eerste bediening wordt het bijgewerkt)";
    this.on.problem(null);
    this.setLive(true);
    this.index();
    this.on.status(`${file || "patch"} van de Daisy gelezen: ${countBoxes(root)} boxen${how}`);
  }

  frame(cmd: number, p: Uint8Array) {
    if (cmd === EVT.PONG) {
      if (this.pong) return;                           // van een herhaalde ping
      const m = decodePong(p);
      if (!("cells" in m)) return this.on.status(`de firmware spreekt protocol ${m.version}, deze pagina ${SPEC.protocol_version}: zet nieuwe firmware op de Daisy`, true);
      this.pong = m;
      if (m.prog_len) return this.read();
      this.settings = { ...(m.sample_rate !== 48000 ? { samplerate: m.sample_rate } : {}), ...(m.block !== 48 ? { blocksize: m.block } : {}) };
      const root = this.on.patch(null, "");
      this.on.status("verbonden, maar er staat geen patch op de Daisy");
      if (root) this.start(root);
    } else if (cmd === EVT.CELLS) {
      if (this.dump || !this.isLive) return;           // (hij begint al te melden voor de patch gelezen is)
      const [first, vals] = decodeCells(p);
      this.log.cells++;
      const any = this.store(first, vals), turned = !this.changed.size && this.followMcu();
      if (any || turned) this.on.values();
    } else if (cmd === EVT.DUMP && this.dump) {
      const d = this.dump, f = d.feed(decodeDump(p), now());
      this.step(f);
      if (d.done) void this.finish(d);
    } else if (cmd === EVT.DUMP && this.look) {        // het antwoord op ask()
      const m = decodeDump(p);
      if (m.kind === DUMP_CELLS && this.store(m.at / 4, new Float32Array(m.bytes.slice().buffer))) this.on.values();
      if (m.kind === DUMP_END) this.next(this.look);
    } else if (cmd === EVT.STATS && this.pong && !this.dump) this.stats(decodeStats(p));
    else if (cmd === EVT.ERROR && this.isLive) {
      const [name, at] = decodeError(p), uid = this.compiled?.offsets.get(at), box = name.startsWith("BAD_") && uid !== undefined ? ` bij box ${uid}` : "";
      this.on.status(`fout van de Daisy: ${name} (${at})${box}; de patch wordt opnieuw ${this.on.edited() ? "gestuurd" : "gelezen"}`, true);
      if (!this.dump) this.recover();
    }
  }
  /** De Daisy draait iets anders dan wij denken: opnieuw lezen, of (hier bewerkt) opnieuw sturen, hoogstens een keer per seconde. */
  private recover() {
    this.odd = 0;
    if (!this.on.edited()) return this.read();
    if (now() - this.resent < 1) return;
    this.resent = now();
    this.device.reset();
    this.edited(0);
  }

  private stats(s: ReturnType<typeof decodeStats>) {
    const cpu = s.blocksize ? Math.round((100 * s.max_load_us * s.sample_rate) / (s.blocksize * 1e6)) : 0;
    this.on.stats(`${s.sample_rate / 1000} kHz, blok ${s.blocksize}, cpu ${cpu}%${s.overruns ? `, ${s.overruns} te laat` : ""}`, cpu >= 90 || s.overruns > 0);
    // Een ander programma dan we denken: een ander programma veranderde hem, of de Daisy begon opnieuw. De eerste keer kan nog van voor onze wijziging zijn.
    if (!this.isLive || !this.sent || this.changed.size || this.dirty || this.busy) return;
    this.odd = s.prog_len === this.sent.program.length || s.prog_len === this.sentLen ? 0 : this.odd + 1;
    if (this.odd >= 2) this.recover();
  }

  // ---- standen die de MCU zelf zet (MIDI-learn, een flank op een toggle) ----------------------------------------------------------
  private sentLen = -1;
  private index() {
    const c = this.compiled!;
    this.follow = [];
    this.fids.clear();
    this.host.clear();
    for (const [f, n] of walkFids(this.root)) {
      if (typeOf(n).widget || typeOf(n).grid) push(this.fids, n, f);
      if (typeOf(n).grid) for (const c of gridCells(n)) this.host.set(c, n);
      const cell = c.views.get(f), spec = typeOf(n);
      if (cell !== undefined && c.mcuSets.has(f)) this.follow.push({ cell, f, n, widget: spec.widget ?? "", states: statesOf(n, spec).length });
    }
  }
  private followMcu(): boolean {
    let any = false;
    for (const { cell, f, n, widget, states } of this.follow) {
      if (f === this.held) continue;
      let v = this.cells[cell];
      if (!isValueWidget(widget)) {                    // triggers: een teller
        const was = this.pulses.get(n);
        if (was !== undefined && was !== v) this.flash(n);
        this.pulses.set(n, v);
        continue;
      }
      if (states) v = stateIndex(v, states);
      if (n.val === v) continue;
      n.val = v;
      this.device.layout.shadow.set(cell, toRaw(v));
      any = true;
    }
    return any;
  }

  /** De waarde die box f van de Daisy terugkreeg, of null. */
  view(f: Uid, extra = 0): number | null {
    const c = this.isLive ? this.compiled?.views.get(f) : undefined;
    return c === undefined ? null : this.cells[c + extra];
  }
  wire(g: Graph, l: Wire): [number, number] | null {
    const c = this.isLive ? this.compiled : null, cells = c?.wire(g, l) ?? [], first = cells[0] ?? null;
    return first === null ? null : [this.cells[first], cells.length];
  }
  /** De cellen van een draad, een per kanaal. */
  wireCells(g: Graph, l: Wire): number[] {
    const c = this.isLive ? this.compiled : null;
    return (c?.wire(g, l) ?? []).filter((x): x is number => x !== null);
  }
  /** Wat er uit een gewone box komt. */
  output(f: Uid): number | null {
    const c = this.isLive ? this.compiled?.outCell.get(f) : undefined;
    return c === undefined ? null : this.cells[c];
  }

  // ---- bedienen ------------------------------------------------------------------------------------------------------------
  private flash(n: GNode) {
    this.flashed.set(n, performance.now() + 150);
    setTimeout(() => { this.flashed.delete(n); this.on.values(); }, 160);
  }
  /** De stand van n veranderde (click: een klik op een trigger). */
  value(n: GNode, click = false) {
    if (click) this.flash(n);
    this.on.values();
    if (!this.isLive) return;
    this.changed.add(this.host.get(n) ?? n);
    void this.flush();
  }

  // ---- bewerken ------------------------------------------------------------------------------------------------------------
  /** Een andere patch op het scherm, los van de Daisy. */
  open(root: Graph, audio: Settings) {
    this.root = root;
    this.audio = audio;
    this.compiled = null;
    if (this.isLive) this.setLive(false);
    this.edited(0);
  }
  /** De patch is veranderd: controleren, en sturen als hij op de Daisy staat. Een paar wijzigingen vlak na elkaar gaan samen. */
  edited(ms = 40) {
    this.dirty = true;
    clearTimeout(this.timer);
    if (ms) this.timer = window.setTimeout(() => void this.flush(), ms);
    else void this.flush();
  }
  /** Zet de patch op de Daisy, in plaats van wat er draait; daarna gaat elke wijziging er meteen heen. False: hij klopt niet. */
  start(root = this.root): boolean {
    if (!this.pong) return false;
    const device = new Device();
    device.configure(this.pong);
    setAudio(this.settings.samplerate ?? 48000, this.settings.blocksize ?? 48);
    try { if (root.nodes.size) device.compile(root, true); } catch (e) {
      if (!(e instanceof GraphError)) throw e;
      this.on.problem(e);
      return false;
    }
    this.root = root;
    this.device = device;
    this.sent = null;
    this.take(new Float32Array(this.pong.cells));
    this.synced = true;
    this.setLive(true);
    if (root.nodes.size) this.edited(0);
    return true;
  }

  /** Stuurt de verschillen. Gaat het bewerken sneller dan het versturen, dan telt steeds alleen de laatste stand. */
  private async flush() {
    if (this.busy) return;
    this.busy = true;
    await null;                                        // wat in dezelfde muisbeweging nog verandert gaat mee
    try {
      while ((this.changed.size || this.dirty) && !this.dump) {
        const nodes = [...this.changed];
        this.changed.clear();
        let frames: Uint8Array[] = [];
        if (this.dirty || !this.synced) {
          this.dirty = false;
          frames = this.compile();
        } else if (this.sent) frames = this.device.turn(this.sent, nodes.flatMap((n) => (this.fids.get(n) ?? []).map((f) => [f, n] as const)));
        this.log.sent += frames.length;
        await this.link()?.send(frames);
      }
    } catch (e) {
      this.on.status(`niet gestuurd: ${(e as Error).message}`, true);
      reportError(e);
    } finally { this.busy = false; }
  }
  /** Compileert de patch; geeft wat er naar de Daisy moet. Klopt hij niet, dan blijft daar draaien wat er draaide. */
  private compile(): Uint8Array[] {
    const { samplerate = 48000, blocksize = 48 } = this.isLive ? this.settings : this.audio, live = this.isLive;
    setAudio(samplerate, blocksize);
    try { this.compiled = live ? this.device.compile(this.root) : this.offline.compile(this.root, true); } catch (e) {
      if (!(e instanceof GraphError)) throw e;
      if (live) this.index();
      this.on.problem(e);
      return [];
    }
    this.log.compiles++;
    if (live) {
      this.sentLen = this.sent?.program.length ?? -1;
      this.odd = 0;
      this.sent = this.compiled;
      this.index();
      this.synced = true;
    }
    this.on.problem(null);
    return live ? this.device.frames(this.compiled) : [];
  }
}

export const countBoxes = (g: Graph): number => [...g.nodes.values()].reduce((s, n) => s + 1 + (n.sub ? countBoxes(n.sub) : 0), 0);
