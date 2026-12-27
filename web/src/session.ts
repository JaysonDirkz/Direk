/** De patch op de Daisy: ophalen, de waarden volgen, en elke stand die je verandert meteen sturen. Er wordt niets op de Daisy bewaard. */
import {
  decodeCells, decodeDump, decodeError, decodePong, decodeStats, Device, DumpReader, EVT, Graph, GraphError, gridCells, isValueWidget, msgPing, push, setAudio, SPEC, stateIndex,
  statesOf, toRaw, typeOf, unpackPatch, walkFids, type Compiled, type GNode, type GraphDict, type Pong, type Uid,
} from "./core";
import type { Link } from "./link";

export interface SessionEvents {
  /** Een andere patch om te laten zien (null: er staat geen patch op de Daisy). */
  patch(root: Graph | null, file: string): void;
  values(): void;                                      // waarden of standen veranderd
  status(text: string, bad?: boolean): void;
  stats(text: string, bad: boolean): void;
}
type Settings = Pick<GraphDict, "samplerate" | "blocksize" | "usb_in" | "usb_out">;

const PING_MS = 500, TICK_MS = 100;
const now = () => performance.now() / 1000;
const same = (a: Uint8Array, b: Uint8Array) => a.length === b.length && a.every((v, i) => v === b[i]);

export class Session {
  root: Graph | null = null;                           // de patch van de Daisy
  compiled: Compiled | null = null;
  settings: Settings = {};
  cells = new Float32Array(0);
  known = 0;                                           // zoveel cellen meldde de Daisy al
  detached = false;                                    // je kijkt naar een bestand: bedienen verandert alleen het scherm
  held: Uid | null = null;                             // de bediening die je nu vasthoudt: die loopt niet mee met de Daisy
  flashed = new Map<GNode, number>();                  // knoppen die even oplichten, tot dit tijdstip (ms)
  log = { cells: 0, compiles: 0, sent: 0, retries: 0, readMs: 0 };   // voor de test
  private device = new Device();
  private pong: Pong | null = null;
  private dump: DumpReader | null = null;
  private started = 0;
  private odd = 0;                                     // keren op rij dat de Daisy een ander programma meldde
  private changed = new Set<GNode>();                  // boxen (van een matrix: de matrix) met een nieuwe stand die nog weg moet
  private fids = new Map<GNode, Uid[]>();              // hun nummers in de platte graph: een per kopie van een loop
  private host = new Map<GNode, GNode>();              // cel -> zijn matrix
  private synced = false;                              // de Daisy heeft precies wat wij denken: dan volstaat het sturen van de stand
  private busy = false;
  private hits = 1 + Math.floor(Math.random() * 1e6);  // kliktellers: een willekeurig begin, dan is een eerste klik altijd een nieuwe stand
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
    this.root = this.compiled = null;
    this.known = 0;
    this.follow = [];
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
  }

  /** Alles (opnieuw) van de Daisy ophalen. */
  read() {
    const p = this.pong!;
    this.odd = 0;
    this.changed.clear();
    this.started = performance.now();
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
    setAudio(rate, block);
    this.device = new Device();
    this.device.configure(p);
    let g: Graph, how = "", file = "";
    const rec = await unpackPatch(meta);
    if (this.dump !== d) return;                       // intussen verbroken of opnieuw begonnen
    this.dump = null;
    try {
      g = this.device.adopt(d.plen, d.watch, prog, cells, meta, d.ctrl);
      if (rec) {
        try {
          g = this.device.recall(rec, prog, cells);
          file = rec.file ?? "";
        } catch (e) { how = ` (zonder subpatches: ${(e as Error).message})`; }
      }
      if (g.hasIf) throw new GraphError(`er staat een if-box in, en de complete patch staat niet (goed) op de Daisy${how}`);
      this.compiled = this.device.compile(g, true);
    } catch (e) {
      this.root = this.compiled = null;
      this.on.patch(null, "");
      return this.on.status(`de patch op de Daisy is niet te laden: ${(e as Error).message}`, true);
    }
    this.synced = same(this.compiled.program, prog) && !this.compiled.writes.length;
    if (!this.synced) how += " (het programma op de Daisy wijkt af: bij de eerste bediening wordt het bijgewerkt)";
    this.root = g;
    this.cells = Float32Array.from(cells);
    this.known = d.watch;
    this.settings = { ...(rate !== 48000 ? { samplerate: rate } : {}), ...(block !== 48 ? { blocksize: block } : {}), ...(d.usb[0] ? { usb_in: d.usb[0] } : {}),
      ...(d.usb[1] ? { usb_out: d.usb[1] } : {}) };
    this.pulses.clear();
    this.index();
    this.log.retries += d.retries;
    this.log.readMs = Math.round(performance.now() - this.started);
    this.on.patch(g, file || "patch.direk");
    this.on.status(`${file || "patch"} van de Daisy gelezen: ${countBoxes(g)} boxen${how}`);
  }

  frame(cmd: number, p: Uint8Array) {
    if (cmd === EVT.PONG) {
      if (this.pong) return;                           // van een herhaalde ping
      const m = decodePong(p);
      if (!("cells" in m)) return this.on.status(`de firmware spreekt protocol ${m.version}, deze pagina ${SPEC.protocol_version}: zet nieuwe firmware op de Daisy`, true);
      this.pong = m;
      if (m.prog_len) return this.read();
      this.on.patch(null, "");
      this.on.status("verbonden, maar er staat geen patch op de Daisy");
    } else if (cmd === EVT.CELLS) {
      if (this.dump || !this.root) return;             // (hij begint al te melden voor de patch gelezen is)
      const [first, vals] = decodeCells(p);
      this.log.cells++;
      if (first < this.cells.length) this.cells.set(vals.slice(0, this.cells.length - first), first);
      if (!this.changed.size) this.followMcu();
      this.on.values();
    } else if (cmd === EVT.DUMP && this.dump) {
      const d = this.dump, f = d.feed(decodeDump(p), now());
      this.step(f);
      if (d.done) void this.finish(d);
    } else if (cmd === EVT.STATS && this.pong && !this.dump) this.stats(decodeStats(p));
    else if (cmd === EVT.ERROR && this.root) {
      const [name, at] = decodeError(p), uid = this.compiled?.offsets.get(at), box = name.startsWith("BAD_") && uid !== undefined ? ` bij box ${uid}` : "";
      this.on.status(`fout van de Daisy: ${name} (${at})${box}; de patch wordt opnieuw gelezen`, true);
      if (!this.dump) this.read();
    }
  }

  private stats(s: ReturnType<typeof decodeStats>) {
    const cpu = s.blocksize ? Math.round((100 * s.max_load_us * s.sample_rate) / (s.blocksize * 1e6)) : 0;
    this.on.stats(`${s.sample_rate / 1000} kHz, blok ${s.blocksize}, cpu ${cpu}%${s.overruns ? `, ${s.overruns} te laat` : ""}`, cpu >= 90 || s.overruns > 0);
    // Een ander programma dan we denken: een ander programma veranderde hem, of de Daisy begon opnieuw. De eerste keer kan nog van voor onze wijziging zijn.
    if (!this.compiled || this.changed.size || this.busy) return;
    this.odd = s.prog_len === this.compiled.program.length || s.prog_len === this.sentLen ? 0 : this.odd + 1;
    if (this.odd >= 2) this.read();
  }

  // ---- standen die de MCU zelf zet (MIDI-learn, een flank op een toggle) ----------------------------------------------------------
  private sentLen = -1;
  private index() {
    const c = this.compiled!;
    this.follow = [];
    this.fids.clear();
    this.host.clear();
    for (const [f, n] of walkFids(this.root!)) {
      if (typeOf(n).widget || typeOf(n).grid) push(this.fids, n, f);
      if (typeOf(n).grid) for (const c of gridCells(n)) this.host.set(c, n);
      const cell = c.views.get(f), spec = typeOf(n);
      if (cell !== undefined && c.mcuSets.has(f)) this.follow.push({ cell, f, n, widget: spec.widget ?? "", states: statesOf(n, spec).length });
    }
  }
  private followMcu() {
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
    }
  }

  /** De waarde die box f van de Daisy terugkreeg, of null. */
  view(f: Uid, extra = 0): number | null {
    const c = this.detached ? undefined : this.compiled?.views.get(f);
    return c === undefined ? null : this.cells[c + extra];
  }
  /** Wat er uit een gewone box komt, als de Daisy die cel meldt. */
  output(f: Uid): number | null {
    const c = this.detached ? undefined : this.compiled?.outCell.get(f);
    return c === undefined || c >= Math.min(this.known, this.compiled!.watchN) ? null : this.cells[c];
  }

  // ---- bedienen ------------------------------------------------------------------------------------------------------------
  private flash(n: GNode) {
    this.flashed.set(n, performance.now() + 150);
    setTimeout(() => { this.flashed.delete(n); this.on.values(); }, 160);
  }
  /** Een stand; grid en cell als het een cel van een matrix is. */
  set(n: GNode, v: number, grid: GNode | null = null, cell = 0) {
    if (n.val === v) return;
    n.val = v;
    if (grid) this.touch(grid, cell);
    this.push(n);
  }
  click(n: GNode, grid: GNode | null = null, cell = 0) {
    n.hits = this.hits++;
    if (grid) this.touch(grid, cell);
    this.flash(n);
    this.push(n);
  }
  /** Zonder draad op rij en kolom kiest een matrix de cel die je aanraakt; de MCU ziet het aan een nieuw getal. */
  private touch(grid: GNode, cell: number) { grid.touch = (this.hits++ % 100000) * 128 + cell + 1; }

  private push(n: GNode) {
    this.on.values();
    if (!this.root || this.detached) return;
    this.changed.add(this.host.get(n) ?? n);
    void this.flush();
  }
  /** Stuurt de verschillen. Gaat het bedienen sneller dan het versturen, dan telt steeds alleen de laatste stand. */
  private async flush() {
    if (this.busy) return;
    this.busy = true;
    await null;                                        // wat in dezelfde muisbeweging nog verandert gaat mee
    try {
      while (this.changed.size && this.root && !this.dump) {
        const nodes = [...this.changed];
        this.changed.clear();
        const frames = this.synced ? this.device.turn(this.compiled!, nodes.flatMap((n) => (this.fids.get(n) ?? []).map((f) => [f, n] as const))) : this.compile();
        this.log.sent += frames.length;
        await this.link()?.send(frames);
      }
    } catch (e) { this.on.status(`niet gestuurd: ${(e as Error).message}`, true); } finally { this.busy = false; }
  }
  /** De Daisy draait niet precies onze patch: alles gelijk trekken. */
  private compile(): Uint8Array[] {
    this.sentLen = this.compiled!.program.length;
    this.compiled = this.device.compile(this.root!);
    this.index();
    this.known = Math.max(this.known, this.compiled.watchN);
    this.synced = true;
    this.log.compiles++;
    return this.device.frames(this.compiled);
  }
}

export const countBoxes = (g: Graph): number => [...g.nodes.values()].reduce((s, n) => s + 1 + (n.sub ? countBoxes(n.sub) : 0), 0);
