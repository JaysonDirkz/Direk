/** De patch op de Daisy: ophalen, de waarden volgen, elke wijziging meteen sturen, en hem daar bewaren als het even stil is. */
import {
  decodeBoard, freePins, msgBoard, parseBoard, CMD, DUMP_CELLS, DUMP_END, decodeActivity, decodeCells, decodeDump, decodeError, decodeLearned, decodePong, decodeProfile, decodeStats, Device, DumpReader, EVT, Graph, GraphError, gridCells, isValueWidget,
  META_CHUNK, metaBytes, msgAudio, msgDump, msgLearn, msgMetaWrite, msgOverload, msgPing, msgProfile, msgSave, msgSettings, msgUsbAudio, push, setAudio, sortBy, sortedJson, SPEC, stateIndex, statesOf, toRaw, typeOf,
  unpackPatch, walkFids, type Board, type Compiled, type GNode, type GraphDict, type Link as Wire, type Pong, type Uid,
} from "./core";
import { BOARD } from "./core/board";
import type { Stored } from "./firmware";
import type { Link } from "./link";

export interface SessionEvents {
  /** De patch die op de Daisy staat (null: geen). Geeft de graph die op het scherm komt en met de Daisy meeloopt, of null als het scherm
   *  iets anders blijft tonen. */
  patch(root: Graph | null, file: string): Graph | null;
  /** Staat er op het scherm iets dat hier bewerkt is? Dan is dat de goede versie, niet wat er op de Daisy staat. */
  edited(): boolean;
  /** Het apparaat vertelt welk bord het is: dat is dan ook het bord van de patch. */
  board(b: Board): void;
  /** Een fout in de patch, of null als hij klopt. */
  problem(e: GraphError | null): void;
  live(on: boolean): void;                             // het scherm en de Daisy lopen (niet) meer gelijk
  values(): void;                                      // waarden of standen veranderd
  status(text: string, bad?: boolean): void;
  /** De patch die er van een vorige protocolversie nog bewaard is: na nieuwe firmware laadt de Daisy die zelf niet meer. */
  stored(): Promise<Stored | null>;
  /** Hoe zwaar de Daisy het heeft (null: niet verbonden). */
  stats(s: Load | null): void;
  /** Peilmeters en MIDI, 20 keer per seconde. */
  activity(a: ReturnType<typeof decodeActivity>): void;
  /** Een MIDI-bericht na learn(): soort, kanaal (vanaf 0) en nummer. */
  learned(kind: number, ch: number, num: number): void;
  /** Instellingen, bewaren of meten veranderd. */
  settings(): void;
  /** De cellen waar het scherm nu de waarde van wil weten. */
  looking(): number[];
}
/** Instellingen bij de patch: ze staan in het bestand, en alleen als ze anders zijn dan gewoon (DEFAULTS). */
export type Settings = Pick<GraphDict, "update_hz" | "samplerate" | "blocksize" | "usb_in" | "usb_out">;
export interface Load { rate: number; block: number; cpu: number; late: number }
export const DEFAULTS = { update_hz: 10, samplerate: 48000, blocksize: 48, usb_in: 0, usb_out: 0 };

const PING_MS = 500, TICK_MS = 100;
const LOOK_MS = 50, LOOK_WAIT = 500, LOOK_CELLS = 1024, LOOK_GAP = 16;   // cellen opvragen: hooguit zo vaak, zo lang wachten op antwoord, zoveel per keer; kleine gaten gaan mee
const SAVE_DELAY = 10, SAVE_WAIT = 15;                 // seconden rust voor we bewaren; zo lang mag de Daisy erover doen
const CELLS_CHUNK = 16;                                // waarden per CELLS-bericht
const now = () => performance.now() / 1000;
const khz = (rate: number) => `${rate / 1000} kHz`;
const same = (a: Uint8Array, b: Uint8Array) => a.length === b.length && a.every((v, i) => v === b[i]);

export class Session {
  root = new Graph();                                  // de patch op het scherm
  compiled: Compiled | null = null;                    // de laatste keer dat hij klopte
  settings: Settings = { update_hz: 10 };                           // van de patch op het scherm
  file = "";                                           // de naam waaronder hij op de Daisy bewaard wordt
  overload: number | null = null;                      // wat de audio doet als het te zwaar is; null: weten we nog niet
  cells = new Float32Array(0);
  moved = new Float64Array(0);                         // wanneer elke cel voor het laatst veranderde (performance.now())
  held: Uid | null = null;                             // de bediening die je nu vasthoudt: die loopt niet mee met de Daisy
  flashed = new Map<GNode, number>();                  // knoppen die even oplichten, tot dit tijdstip (ms)
  log = { cells: 0, compiles: 0, sent: 0, retries: 0, readMs: 0 };   // voor de test
  private isLive = false;
  private device = new Device();
  /** Welke pinnen er vrij zijn: volgens de firmware, en zonder apparaat volgens de beschrijving van het bord. */
  get gpio() { return this.pong?.gpio ?? freePins(); }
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
  /** De USB-indeling is net veranderd: de Daisy meldt zich dan met een ander serienummer, en voor de browser is dat een nieuw apparaat. */
  renamed = false;
  quiet = false;                                       // niets vragen of bewaren: er gaat nieuwe firmware over de lijn
  private usb = "0,0";                                 // de indeling waar hij nu op staat
  opened() {
    this.renamed = false;
    this.pong = this.metaSent = this.greet = null;
    this.dump = null;
    this.lastPing = 0;
    this.on.status("verbonden, wacht op antwoord");
    this.tick();
  }
  closed() {
    if (this.pong) [this.was, this.wasLive] = [this.pong, this.isLive];
    this.pong = this.metaSent = null;
    this.dump = null;
    this.look = null;
    this.follow = [];
    if (this.saving) this.owed = true;
    this.saving = 0;
    this.profiling = false;
    this.costs = null;
    this.tail = [];
    this.setLive(false);
    this.on.stats(null);
    this.on.settings();
  }
  private was: Pong | null = null;                     // de Daisy van voor het verbreken, en of het scherm daar toen mee gelijk liep
  private wasLive = false;
  /** Loopt het scherm gelijk met de Daisy? Zo niet, dan verandert bedienen en bewerken alleen het scherm. */
  get live(): boolean { return this.isLive; }
  get ready(): boolean { return !!this.pong && !this.dump; }
  private setLive(on: boolean) {
    if (!on) { this.changed.clear(); this.saveAt = 0; }
    this.isLive = on;
    this.on.live(on);
  }

  private send(...f: (Uint8Array | null)[]) { void this.link()?.send(f.filter((x) => x !== null)); }

  private tick() {
    const l = this.link();
    if (!l?.connected || this.quiet) return;
    if (!this.pong) {
      if (now() - this.lastPing < PING_MS / 1000) return;
      this.lastPing = now();
      this.send(msgPing());
    } else if (this.dump) this.step(this.dump.tick(now()));
    else {
      this.ask();
      if (this.saving && now() - this.saving > SAVE_WAIT) {
        this.saving = 0;
        this.failed = true;
        this.on.status("de Daisy meldde niet dat de patch bewaard is", true);
        this.touched();
      }
      if (this.saveAt && now() >= this.saveAt) void this.save();
    }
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
    const hz = Math.max(1, Math.min(100, Math.round(p.report_hz / (Math.max(1, p.cells_div) * chunks(d.watch))))), daisy = own({ update_hz: hz, samplerate: rate, blocksize: block, usb_in: d.usb[0], usb_out: d.usb[1] });
    const rec = await unpackPatch(meta);
    if (this.dump !== d) return;                       // intussen verbroken of opnieuw begonnen
    this.dump = null;
    this.take(Float32Array.from(cells));
    this.metaSent = meta;
    this.overload = d.ovl;
    this.usb = String(d.usb);
    this.log.retries += d.retries;
    this.log.readMs = Math.round(performance.now() - this.started);
    this.pulses.clear();
    const ours = !!this.sent && same(this.sent.program, prog), back = this.wasLive && !!this.was && alike(this.was, p);
    this.wasLive = false;
    if (this.on.edited() && ours) {                    // hier bewerkt en de Daisy draait nog wat wij stuurden: gewoon verder
      const { shadow } = this.device.layout;
      for (const cell of shadow.keys()) shadow.set(cell, toRaw(cells[cell]));
      this.setLive(true);
      if (sortedJson(daisy) !== sortedJson(this.settings)) this.send(...this.modes());
      this.edited(0);
      if (this.owed) this.touched();
      return this.on.status("weer verbonden: verder met deze patch");
    }
    if (this.on.edited() && back && this.start()) return this.on.status("weer verbonden: de Daisy draaide iets anders, deze patch is opnieuw gestuurd");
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
        } catch (e) { how = ` (zonder modules: ${(e as Error).message})`; }
      }
      if (g.hasIf) throw new GraphError(`er staat een if-box in, en de complete patch staat niet (goed) op de Daisy${how}`);
      c = this.device.compile(g, true);
    } catch (e) {
      this.useAudio();
      this.check();
      return this.on.status(`de patch op de Daisy is niet te laden: ${(e as Error).message}`, true);
    }
    const root = this.on.patch(g, file || "patch.direk");
    if (!root) {
      this.useAudio();
      this.check();
      return this.on.status("verbonden: op de Daisy staat een andere patch dan op het scherm");
    }
    this.settings = daisy;
    this.file = file;
    this.broken = false;
    if (root !== g) c = this.device.compile(root, true);
    this.root = root;
    this.compiled = this.sent = c;
    this.divSent = this.div();
    this.dirty = false;
    this.synced = same(c.program, prog) && !c.writes.length;
    if (!this.synced) how += " (het programma op de Daisy wijkt af: bij de eerste bediening wordt het bijgewerkt)";
    this.on.problem(null);
    this.setLive(true);
    this.index();
    if (this.owed && ours) this.touched();             // (een instelling van net voor het opnieuw verbinden)
    else this.stored();
    this.on.status(`${file || "patch"} van de Daisy gelezen: ${countBoxes(root)} boxen${how}`);
  }

  /** De beschrijving van het bord komt in stukken, na PONG en voor al het andere. Blijft er een weg, dan vraagt de volgende ping alles opnieuw. */
  private greet: { pong: Pong; got: number[] } | null = null;
  private board(p: Uint8Array) {
    const w = this.greet;
    if (!w) return;
    const { at, total, bytes } = decodeBoard(p);
    if (at !== w.got.length) return;
    w.got.push(...bytes);
    if (w.got.length < total) return this.send(msgBoard(w.got.length));
    this.greet = null;
    try { this.on.board(parseBoard(new TextDecoder().decode(Uint8Array.from(w.got)))); } catch (e) { this.on.status(`het bord is niet te herkennen: ${(e as Error).message}`, true); }
    this.hello(w.pong);
  }
  private hello(m: Pong) {
    this.pong = m;
    this.on.settings();
    if (m.flags & 2) this.send(msgProfile(false));     // van een vorige keer
    if (m.prog_len) return this.read();
    void this.empty(m);
  }

  frame(cmd: number, p: Uint8Array) {
    if (cmd === EVT.PONG) {
      if (this.pong) return;                           // van een herhaalde ping
      const m = decodePong(p);
      if (!("cells" in m)) return this.on.status(`de firmware spreekt protocol ${m.version}, deze pagina ${SPEC.protocol_version}: ${m.version > SPEC.protocol_version ? "ververs de pagina of haal een nieuwere Direk" : "zet nieuwe firmware op de Daisy"}`, true);
      if (!(m.flags & 32)) return this.hello(m);       // firmware zonder beschrijving: het bord blijft wat het was
      this.greet = { pong: m, got: [] };
      this.send(msgBoard(0));
    } else if (cmd === EVT.BOARD) this.board(p);
    else if (cmd === EVT.CELLS) {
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
    else if (cmd === EVT.ACTIVITY) this.on.activity(decodeActivity(p));
    else if (cmd === EVT.LEARNED) this.on.learned(...decodeLearned(p));
    else if (cmd === EVT.PROFILE) this.profile(decodeProfile(p));
    else if (cmd === EVT.SAVED) {
      if (!this.saving) return;
      this.saving = 0;
      if (this.saveAt || !this.saved) return this.on.settings();             // (intussen alweer iets veranderd)
      if (this.failed) this.on.status("bewaard op de Daisy");
      this.failed = false;
      this.stored();
    } else if (cmd === EVT.ERROR && this.isLive) {
      const [name, at] = decodeError(p);
      if (name === "BAD_CMD" && at === CMD.SAVE) {
        this.owed = this.failed = true;
        this.saving = 0;
        this.on.settings();
        return this.on.status("de Daisy kon de patch niet bewaren", true);
      }
      if (name === "BAD_CMD" && at === CMD.PROFILE) return this.stopProfile("deze firmware kan de rekentijd per box niet meten");
      const uid = this.compiled?.offsets.get(at), box = name.startsWith("BAD_") && uid !== undefined ? ` bij box ${uid}` : "";
      this.on.status(`fout van de Daisy: ${name} (${at})${box}; de patch wordt opnieuw ${this.on.edited() ? "gestuurd" : "gelezen"}`, true);
      if (!this.dump) this.recover();
    }
  }
  /** Er draait niets op de Daisy: de patch van het scherm als die er net nog liep, anders wat er van voor een firmware-update bewaard is. */
  private async empty(m: Pong) {
    const back = this.wasLive && !!this.was && alike(this.was, m);
    this.wasLive = false;
    if (back) {
      this.on.status("weer verbonden: de Daisy was leeg, deze patch is opnieuw gestuurd");
      return void this.start(this.root);
    }
    const old = await this.on.stored().catch(() => null);
    if (this.pong !== m || this.isLive) return;          // intussen verbroken, of er is al een patch gestuurd
    let g: Graph | null = null;
    try { if (old) g = Graph.fromDict(old.rec.patch); } catch { /* niet te lezen: dan begint hij leeg */ }
    const file = old?.rec.file || "patch.direk", root = this.on.patch(g, g ? file : "");
    if (root && g) [this.settings, this.file] = [own({ ...DEFAULTS, ...old!.settings }), file];
    this.on.status(!g ? "verbonden, maar er staat geen patch op de Daisy" : root ? `${file} was bewaard door de vorige firmware en is teruggezet` : "verbonden: op de Daisy staat een andere patch dan op het scherm");
    if (root) this.start(root);
  }
  /** De Daisy draait iets anders dan wij denken: opnieuw lezen, of (hier bewerkt) opnieuw sturen, hoogstens een keer per seconde. */
  private recover() {
    this.odd = 0;
    if (!this.on.edited()) return this.read();
    if (now() - this.resent < 1) return;
    this.resent = now();
    this.metaSent = null;
    this.device.reset();
    this.send(...this.modes());
    this.edited(0);
  }

  private stats(s: ReturnType<typeof decodeStats>) {
    const cpu = s.blocksize ? Math.round((100 * s.max_load_us * s.sample_rate) / (s.blocksize * 1e6)) : 0;
    this.on.stats({ rate: s.sample_rate, block: s.blocksize, cpu, late: s.overruns });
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
    if (any) this.touched(false);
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
    this.touched();
    void this.flush();
  }

  // ---- bewerken ------------------------------------------------------------------------------------------------------------
  /** Een andere patch op het scherm, los van de Daisy. */
  open(root: Graph, settings: Settings) {
    this.root = root;
    this.settings = own({ ...DEFAULTS, ...settings });
    this.compiled = null;
    this.owed = false;
    if (this.isLive) this.setLive(false);
    this.on.settings();
    this.edited(0);
  }
  /** Een ander bord: klopt de patch op het scherm daar? (Loopt hij op de Daisy, dan rekent de pagina al met dat bord.) */
  check() { if (!this.isLive) this.edited(0); }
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
    const device = new Device(), modes = this.modes();
    device.configure(this.pong);
    this.useAudio();
    try { if (root.nodes.size) device.compile(root, true); } catch (e) {
      if (!(e instanceof GraphError)) throw e;
      this.on.problem(e);
      return false;
    }
    this.root = root;
    this.device = device;
    this.sent = this.metaSent = null;
    this.divSent = 0;
    this.take(new Float32Array(this.pong.cells));
    this.synced = true;
    this.setLive(true);
    this.send(...modes);
    this.touched();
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
        const div = this.div();
        if (this.isLive && this.sent && div !== this.divSent) frames = [...frames, msgSettings((this.divSent = div))];
        this.log.sent += frames.length;
        await this.link()?.send([...frames, ...this.tail.splice(0)]);
      }
    } catch (e) {
      this.on.status(`niet gestuurd: ${(e as Error).message}`, true);
      reportError(e);
    } finally { this.busy = false; }
  }
  /** Compileert de patch; geeft wat er naar de Daisy moet. Klopt hij niet, dan blijft daar draaien wat er draaide. */
  private compile(): Uint8Array[] {
    const live = this.isLive;
    this.useAudio();
    this.offline.gpio = this.gpio;
    try { this.compiled = live ? this.device.compile(this.root) : this.offline.compile(this.root, true); } catch (e) {
      if (!(e instanceof GraphError)) throw e;
      this.broken = true;
      if (live) this.index();
      this.on.problem(e);
      return [];
    }
    this.log.compiles++;
    this.broken = false;
    this.costs = null;                                 // andere instructies: de oude meting klopt niet meer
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

  // ---- instellingen ------------------------------------------------------------------------------------------------------------
  private divSent = 0;                                 // waar de Daisy nu op staat (0: onbekend)
  /** ms tussen twee CELLS-berichten: elk brengt CELLS_CHUNK waarden, en ze komen allemaal update_hz keer per seconde langs. */
  private div(): number { return Math.max(1, Math.min(65535, Math.round(SPEC.report_hz / ((this.settings.update_hz ?? DEFAULTS.update_hz) * chunks(this.sent?.watchN ?? 0))))); }
  private tail: Uint8Array[] = [];                     // gaat na het programma: bij een andere USB-indeling is de Daisy meteen even weg
  private useAudio() { const { samplerate, blocksize } = { ...DEFAULTS, ...this.settings }; setAudio(samplerate, blocksize); }
  /** Wat het apparaat kan, of null zonder verbinding. */
  get can(): Pick<Pong, "rates" | "blocks" | "flags" | "supported"> | null { return this.pong; }
  /** Een andere instelling voor de patch; loopt hij op de Daisy, dan gaat het er meteen heen. */
  set(more: Settings) {
    this.settings = own({ ...DEFAULTS, ...this.settings, ...more });
    if (this.isLive) this.send(...this.modes(Object.keys(more)));
    this.touched();
    this.edited(0);
    this.on.settings();
  }
  setOverload(mode: number) {
    this.overload = mode;
    if (this.pong) this.send(msgOverload(mode));
    this.touched();
    this.on.settings();
  }
  /** De instellingen van deze patch, voor een Daisy die hem krijgt. Kan die iets niet, dan wordt het wat er het dichtst bij ligt. */
  private modes(which: string[] = ["samplerate", "usb_in"]): Uint8Array[] {
    const p = this.pong!, s = { ...DEFAULTS, ...this.settings }, out: Uint8Array[] = [], usb = s.usb_in + s.usb_out > 0;
    if (p.flags & 4 && this.overload !== null) out.push(msgOverload(this.overload));
    if (which.some((k) => k === "samplerate" || k === "blocksize")) {
      const rate = !p.rates.length ? p.sample_rate : p.rates.includes(s.samplerate) ? s.samplerate : sortBy(p.rates, (r) => [Math.abs(r - s.samplerate)])[0];
      const block = p.rates.length ? Math.max(p.blocks[0], Math.min(p.blocks[1], s.blocksize)) : p.block;
      if (rate !== s.samplerate || block !== s.blocksize) {
        this.on.status(`dit apparaat kan ${khz(s.samplerate)} met blokken van ${s.blocksize} niet: het wordt ${khz(rate)}, ${block}`, true);
        this.settings = own({ ...s, samplerate: rate, blocksize: block });
      }
      if (p.rates.length) out.push(msgAudio(rate, block));
    }
    if (which.some((k) => k.startsWith("usb"))) {
      if (p.flags & 16) {
        const now = String([s.usb_in, s.usb_out]);
        this.renamed = now !== this.usb;
        this.usb = now;
        this.tail = [msgUsbAudio(s.usb_in, s.usb_out)];
      }
      else if (usb) this.on.status("dit apparaat heeft geen USB-audio: usb.in en usb.out werken hier niet", true);
    }
    return out;
  }
  learn(on: boolean, nrpn = false, any = false) { this.send(msgLearn(on, nrpn, any)); }

  // ---- bewaren op de Daisy ---------------------------------------------------------------------------------------------------------
  /** Vanzelf: na de laatste wijziging SAVE_DELAY seconden rust. Anders alleen met de knop. */
  private auto = true;
  private saveAt = 0;                                  // dan bewaren; 0: niets gepland
  private saving = 0;                                  // sinds wanneer de Daisy bezig is
  private owed = false;                                // er is hier iets veranderd dat nog niet bewaard is
  private metaSent: Uint8Array | null = null;          // wat er in het meta-geheugen van de Daisy staat; null: onbekend
  private broken = false;                              // de patch op het scherm heeft een fout
  private saidLost = "";
  private failed = false;                              // de vorige keer bewaren lukte niet
  get autosave(): boolean { return this.auto; }
  set autosave(on: boolean) {
    this.auto = on;
    this.saveAt = 0;
    if (this.owed) this.touched();
    this.on.settings();
  }
  /** Kan dit apparaat een patch bewaren? De computer zelf niet: daar is het bestand voor. */
  get keeps(): boolean { return !this.pong || BOARD.features.includes("save"); }
  get saved(): boolean { return !this.owed; }
  get isSaving(): boolean { return this.saving > 0; }
  private stored() {
    this.owed = false;
    this.saveAt = 0;
    this.on.settings();
  }
  /** Er is iets veranderd dat bewaard moet worden. hand: door de gebruiker; anders zette de Daisy zelf een stand (MIDI). Dat laatste stelt het
   *  bewaren van een echte wijziging niet uit, en een patch die steeds zijn eigen knoppen bedient wordt daar niet steeds om bewaard. */
  touched(hand = true) {
    if (!this.isLive || !this.keeps || (!hand && this.owed)) return;
    if (this.auto) this.saveAt = now() + SAVE_DELAY;
    if (!hand || this.owed) return;
    this.owed = true;
    this.on.settings();
  }
  /** Bewaart nu. False: dat kan niet. */
  async save(): Promise<boolean> {
    if (!this.isLive || !this.compiled || !this.root.nodes.size) return this.refuse("er is niets om te bewaren: deze patch staat niet op de Daisy");
    if (this.broken) return this.refuse("niet bewaard op de Daisy: de patch heeft een fout");
    if (this.busy || this.dump || this.dirty || this.changed.size || this.saving) { this.saveAt = now() + 0.3; return true; }      // eerst sturen
    this.busy = true;
    this.saveAt = 0;
    this.saving = now();
    this.owed = false;
    try {
      const { meta, lost } = await metaBytes(this.root, this.compiled, this.device, this.file), old = this.metaSent, out: Uint8Array[] = [];
      for (let o = 0; o < meta.length; o += META_CHUNK) {                   // alleen de stukken die veranderd zijn
        const part = meta.subarray(o, o + META_CHUNK);
        if (!old || !same(part, old.subarray(o, o + META_CHUNK))) out.push(msgMetaWrite(o, part));
      }
      if (!this.isLive) return false;
      this.metaSent = meta;
      this.on.settings();
      await this.link()?.send([...out, msgSave()]);
      if (lost && lost !== this.saidLost) this.on.status(lost, true);
      this.saidLost = lost;
    } finally {
      this.busy = false;
      if (this.changed.size || this.dirty) void this.flush();
    }
    return true;
  }
  /** Is er iets veranderd dat vanzelf bewaard gaat worden? */
  get waiting(): boolean { return this.isLive && !!this.link()?.connected && !this.broken && this.root.nodes.size > 0 && (this.isSaving || (this.auto && this.owed)); }
  /** Bewaart wat nog moest, voor je verbreekt. */
  async saveFirst() {
    const end = now() + SAVE_WAIT;
    while (this.waiting && now() < end) {
      if (!this.isSaving) await this.save();
      await new Promise((r) => setTimeout(r, 50));
    }
  }
  private refuse(why: string): false {
    this.saveAt = 0;
    this.on.status(why, true);
    return false;
  }

  // ---- rekentijd per box ----------------------------------------------------------------------------------------------------------
  profiling = false;
  costs: Map<Uid, number> | null = null;               // % van een blok, per box in de platte graph
  private hits: number[] | null = null;
  setProfile(on: boolean) {
    if (on && !this.pong) return this.stopProfile("rekentijd per box: verbind eerst met de Daisy");
    if (on && !(this.pong!.flags & 2)) return this.stopProfile("deze firmware kan de rekentijd per box niet meten");
    this.profiling = on;
    this.costs = this.hits = null;
    if (this.pong) this.send(msgProfile(on));
    this.on.settings();
    this.on.values();
  }
  private stopProfile(why: string) {
    this.profiling = false;
    this.costs = null;
    this.on.settings();
    this.on.status(why, true);
  }
  /** Een stuk van een meting: steekproeven per instructie, in de volgorde van het programma. */
  private profile(d: ReturnType<typeof decodeProfile>) {
    if (!this.profiling) return;
    if (!d.first) this.hits = [];
    if (this.hits?.length !== d.first) { this.hits = null; return; }         // een stuk gemist: wacht op de volgende meting
    this.hits.push(...d.hits);
    if (this.hits.length < d.ninstr) return;
    const all = this.hits, c = this.sent, costs = new Map<Uid, number>();
    this.hits = null;
    if (!c || this.dirty || d.ninstr !== c.offsets.size || !d.total) return; // een ander programma dan we nu hebben
    sortBy(c.offsets, (o) => [o[0]]).forEach(([, uid], k) => costs.set(uid, (costs.get(uid) ?? 0) + (100 * all[k]) / d.total));
    this.costs = costs;
    this.on.values();
  }

  /** Hoe vol de Daisy zit: [in gebruik, hoeveel er is] voor boxen, bytes programma, cellen en bytes geheugen. */
  room(): Record<"boxen" | "programma" | "cellen" | "geheugen", [number, number]> | null {
    const c = this.compiled, d = this.isLive ? this.device : this.offline;
    return c && { boxen: [c.boxesUsed, d.outCells], programma: [c.program.length, d.progBytes], cellen: [c.cellsUsed, d.cells], geheugen: d.memUsage() };
  }
}
/** Alleen wat anders is dan gewoon; de vernieuwsnelheid staat er altijd bij, zoals in een bestand van de Python-editor. */
const own = (s: Required<Settings>): Settings => Object.fromEntries(Object.entries(s).filter(([k, v]) => k === "update_hz" || v !== DEFAULTS[k as keyof Settings])) as Settings;
const chunks = (watch: number) => Math.max(1, Math.ceil(watch / CELLS_CHUNK));
/** Dezelfde firmware met dezelfde grenzen? */
const alike = (a: Pong, b: Pong) => (["cells", "out_cells", "prog_bytes", "meta_bytes", "pool_fast", "pool_big"] as const).every((k) => a[k] === b[k]) && String([a.rates, a.blocks, [...a.supported], [...a.dsp_size]]) === String([b.rates, b.blocks, [...b.supported], [...b.dsp_size]]);

export const countBoxes = (g: Graph): number => [...g.nodes.values()].reduce((s, n) => s + 1 + (n.sub ? countBoxes(n.sub) : 0), 0);
