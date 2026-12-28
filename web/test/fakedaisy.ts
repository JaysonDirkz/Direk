/** Een nagemaakte Daisy in de browser, als seriele poort: bewaart programma, cellen en meta zoals de firmware en antwoordt op PING en DUMP.
 *  Hij rekent niet: de test zet zelf waarden in de cellen. Met een patch erop om elke soort bediening te proberen. */
import {
  CMD, cobsDecode, crc32, Device, DUMP_CELLS, DUMP_END, DUMP_HEAD, DUMP_META, DUMP_PROG, encodeFrame, EVT, Graph, LIM, packPatch, PATCH_OFF, SPEC, viewOf, type Arg, type GNode, type Pong,
} from "../src/core";

const u16 = (v: number) => [v & 255, (v >> 8) & 255], u32 = (v: number) => [...u16(v & 0xffff), ...u16(v >>> 16)];
const f32 = (v: number) => [...new Uint8Array(Float32Array.of(v).buffer)];

export class FakeDaisy extends EventTarget {
  prog = new Uint8Array(LIM.prog_bytes); plen = 0; watch = 0; ctrl = 0;
  cells = new Float32Array(LIM.cells); meta = new Uint8Array(LIM.meta_bytes);
  commands: number[] = [];                             // alles wat er binnenkwam
  plugged = true; busy = false; lose = 0;              // lose: zoveel volgende DUMP-berichten kwijtraken
  opens = 0;
  touched = 0;                                         // SAVE en META_WRITE
  rate = 48000; block = 48; usb = [0, 0]; ovl = 0; div = 100; flags = 2 | 4 | 8 | 16;      // instellingen
  learning = 0; profiling = 0;                         // de laatste LEARN en PROFILE
  saves = 0; failSave = false;                         // hoe vaak er bewaard is; failSave: het lukt niet
  private kept: Pick<FakeDaisy, "prog" | "plen" | "watch" | "ctrl" | "cells" | "meta" | "rate" | "block" | "usb" | "ovl" | "div"> | null = null;
  wipes = 0;                                           // RESET: alleen als je zelf een andere patch stuurt
  readable: ReadableStream<Uint8Array> | null = null; writable: WritableStream<Uint8Array> | null = null;
  private out: ReadableStreamDefaultController<Uint8Array> | null = null;
  private rest: number[] = [];

  EVT = EVT; CMD = CMD;
  // ---- de poort (Web Serial) -------------------------------------------------------------------------------------------------
  strict = false; allowed = true;                      // strict: zoals Chrome op Windows, een andere USB-indeling is een nieuw apparaat zonder toestemming
  async getPorts() { return this.plugged && this.allowed ? [this] : []; }
  async requestPort() { this.allowed = true; return this; }
  async open() {
    if (this.readable || this.writable) throw new Error("The port is already open.");
    if (this.busy || !this.plugged) throw new Error("Failed to open serial port.");
    this.opens++;
    this.readable = new ReadableStream({ start: (c) => { this.out = c; }, cancel: () => { this.out = null; } });
    this.writable = new WritableStream({ write: (b) => this.input(b) });
  }
  async close() {
    if (this.readable?.locked || this.writable?.locked) throw new TypeError("Cannot cancel a locked stream");     // zo streng is de browser ook
    this.out = this.readable = this.writable = null;
  }
  unplug() {
    this.plugged = false;
    this.out?.error(new Error("The device has been lost."));
    this.out = null;
  }
  plug(event = true) {
    this.plugged = true;
    if (event) this.dispatchEvent(new Event("connect"));
  }

  /** Uit en weer aan: er draait wat er bewaard was. */
  async reboot() {
    this.unplug();
    const k = this.kept;
    if (k) Object.assign(this, structuredClone(k)); else { this.prog.fill(0); this.cells.fill(0); this.meta.fill(0); this.plen = this.watch = this.ctrl = 0; }
    await new Promise((r) => setTimeout(r, 50));
    this.plug();
  }
  private save() {
    if (this.failSave) return this.send(EVT.ERROR, [SPEC.errors.BAD_CMD, ...u16(CMD.SAVE)]);
    const { prog, plen, watch, ctrl, cells, meta, rate, block, usb, ovl, div } = this;
    this.kept = structuredClone({ prog, plen, watch, ctrl, cells, meta, rate, block, usb, ovl, div });
    this.saves++;
    setTimeout(() => this.send(EVT.SAVED, []), 30);
  }

  // ---- het protocol ------------------------------------------------------------------------------------------------------------
  send(evt: number, p: number[]) { this.out?.enqueue(encodeFrame(evt, p)); }
  private input(bytes: Uint8Array) {
    for (const b of bytes) {
      if (b) { this.rest.push(b); continue; }
      const m = cobsDecode(this.rest);
      this.rest = [];
      if (m) this.command(m[0], m.slice(1, -1));
    }
  }
  command(cmd: number, p: Uint8Array) {
    const v = viewOf(p);
    if (cmd !== CMD.DUMP || p[0] !== DUMP_CELLS) this.commands.push(cmd);     // (waarden vraagt de pagina de hele tijd)
    if ([CMD.SAVE, CMD.META_WRITE].includes(cmd)) this.touched++;
    if (cmd === CMD.RESET) { this.wipes++; this.prog.fill(0); this.cells.fill(0); this.plen = this.watch = this.ctrl = 0; }
    if (cmd === CMD.PING) { this.report(); this.send(EVT.PONG, this.pong()); this.report(); }        // (hij meldt zijn waarden de hele tijd)
    else if (cmd === CMD.MEM_WRITE) for (let i = 0; i < (p[2] & 127); i++) this.cells[v.getUint16(0, true) + i] = v.getFloat32(3 + 4 * i, true);
    else if (cmd === CMD.PROG_WRITE) this.prog.set(p.subarray(2), v.getUint16(0, true));
    else if (cmd === CMD.PROG_COMMIT) [this.plen, this.watch, this.ctrl] = [0, 2, 4].map((i) => v.getUint16(i, true));
    else if (cmd === CMD.META_WRITE) this.meta.set(p.subarray(2), v.getUint16(0, true));
    else if (cmd === CMD.SAVE) this.save();
    else if (cmd === CMD.AUDIO) [this.rate, this.block] = [v.getUint32(0, true), v.getUint16(4, true)];
    else if (cmd === CMD.OVERLOAD) this.ovl = p[0];
    else if (cmd === CMD.SETTINGS) this.div = v.getUint16(2, true);
    else if (cmd === CMD.LEARN) this.learning = p[0];
    else if (cmd === CMD.PROFILE) this.profiling = p[0];
    else if (cmd === CMD.USB_AUDIO && String(this.usb) !== String([...p])) {       // de computer ziet hem even verdwijnen
      this.usb = [...p];
      if (this.strict) this.allowed = false;
      setTimeout(() => { this.unplug(); setTimeout(() => this.plug(), 100); }, 20);
    } else if (cmd === CMD.DUMP) this.dump(p[0], v.getUint16(1, true), v.getUint16(3, true));
  }
  private pong(): number[] {
    const n = Math.max(...SPEC.nodes.map((x) => x.id)) + 1, bits = Array.from({ length: (n + 7) >> 3 }, () => 255);
    return [SPEC.protocol_version, ...u16(this.cells.length), ...u16(LIM.out_cells), n, ...u16(this.prog.length), ...u16(this.meta.length), ...bits, ...u16(this.plen), ...u16(SPEC.report_hz), ...u16(this.div),
      ...u32(this.rate), this.flags, ...u32(LIM.pool_fast_bytes), ...u32(LIM.pool_big_bytes), 0, 0, ...u16(this.block), ...u16(8), ...u16(128), 3, ...u32(32000), ...u32(48000), ...u32(96000)];
  }
  private dump(kind: number, first: number, count: number) {
    const say = (p: number[]) => { if (this.lose > 0) this.lose--; else this.send(EVT.DUMP, p); };
    if (kind === DUMP_HEAD) return say([DUMP_HEAD, ...u16(this.plen), ...u16(this.watch), ...u16(this.ctrl), this.ovl, ...u16(this.meta.length), ...u32(this.rate), ...u16(this.block), ...this.usb]);
    const all = { [DUMP_PROG]: this.prog, [DUMP_CELLS]: new Uint8Array(this.cells.buffer), [DUMP_META]: this.meta }[kind]!, part = all.slice(first, first + count);
    for (let o = 0; o < count; o += 64) say([kind, ...u16(first + o), ...part.subarray(o, o + 64)]);
    say([DUMP_END, kind, ...u16(first), ...u16(count), ...u32(crc32(part))]);
  }
  /** Een CELLS-bericht met wat er nu in de gemelde cellen staat. */
  report() {
    for (let a = 0; a < this.watch; a += 16) {
      const some = [...this.cells.subarray(a, Math.min(a + 16, this.watch))];
      this.send(EVT.CELLS, [...u16(a), some.length, ...some.flatMap(f32)]);
    }
  }
  stats(late = 0, len = this.plen) { this.send(EVT.STATS, [SPEC.protocol_version, ...u16(late), ...u16(120), ...u16(len), ...u16(this.block), ...u32(this.rate)]); }

  /** Zet patch g erop, zoals de editor doet. */
  async load(g: Graph) {
    const dev = new Device();
    dev.configure({ out_cells: LIM.out_cells, cells: LIM.cells, prog_bytes: LIM.prog_bytes, meta_bytes: LIM.meta_bytes, supported: new Set(SPEC.nodes.map((n) => n.id)) } as unknown as Pong);
    const c = dev.compile(g);
    for (const f of dev.frames(c)) { const m = cobsDecode(f.slice(0, -1))!; this.command(m[0], m.slice(1, -1)); }
    this.meta.fill(0);
    for (const [u, cell] of c.outCell) { const n = g.nodes.get(u); if (n) this.meta.set((n.pos ?? [0, 0]).map((v) => Math.max(1, Math.min(255, Math.round(v / 16)))), 2 * cell); }
    this.meta.set(await packPatch(g, c, dev.layout.bufs, { file: "bediening.direk" }), PATCH_OFF);
    this.commands = [];
    this.touched = this.wipes = 0;
  }
}

const cc = (num: number) => ({ kind: "cc", ch: 1, num }), note = (num: number) => ({ kind: "note", ch: 2, num });
type Row = [string, Arg[], Partial<GNode>?];
const CONTROLS: Row[] = [
  ["slider", []], ["slider", [-1, 1], { w: 120, h: 24 }], ["slider", [10, 0], { learn: cc(7) }], ["knob", []], ["knob", [20, 20000], { val: 100, learn: { kind: "nrpn", ch: 3, num: 300 } }],
  ["toggle", []], ["toggle", [0, 5, 7]], ["toggle", [1, 2, 4, 8], { w: 130, h: 26 }], ["toggle", [], { learn: note(60) }], ["trigger", []], ["momentary", [], { w: 40 }], ["num", []],
  ["num", [0, 10], { w: 90, learn: cc(9) }], ["knobs", ["rij", 2, 3]], ["sliders", [4]], ["sliders", ["col", 2, 2, -5, 5], { w: 150, h: 90 }], ["toggles", [2, 4]], ["toggles", [1, 3, 0, 1, 2]],
  ["triggers", [2, 2]], ["momentaries", [3]], ["nums", [2, 2, 0, 9]], ["knobs", [2], { cells: [{ learn: cc(20) }, {}] }],
];

/** Elke soort bediening: los, in een subpatch, in een subpatch daarin, in een if en in een loop; met meters en getalboxen aan een draad. */
export function controlPatch(): Graph {
  const fill = (g: Graph, rows: Row[]) => rows.forEach(([name, args, more], k) => Object.assign(g.node(g.addNode(name, args, [20 + (k % 6) * 170, 20 + Math.floor(k / 6) * 170])), structuredClone(more ?? {})));
  const g = new Graph();
  fill(g, CONTROLS);
  const plain = CONTROLS.map(([a, b, c]): Row => [a, b.filter((x) => x !== "rij"), c]);
  ([["patcher", ["mix"], plain], ["if", ["poort"], plain.slice(0, 13)], ["loop", ["i", 0, 2], plain.slice(3, 12)]] as const).forEach(([type, args, rows], k) => {
    const sub = g.node(g.addNode(type, [...args], [20 + k * 1100, 760])).sub!;
    fill(sub, [...rows]);
    if (k === 0) fill(sub.node(sub.addNode("patcher", ["diep"], [20, 760])).sub!, plain.slice(0, 14));
  });
  const src = g.addNode("knob", [0, 1], [1100, 20]);
  for (const [k, name] of ["meter", "num", "slider", "knob"].entries()) g.connect(src, g.addNode(name, [], [1200 + 90 * k, 200]), 0);
  g.connect(g.addNode("*", [2], [1100, 330]), g.addNode("+", [1], [1100, 380]), 0);

  return g;
}

declare global { interface Window { fake: FakeDaisy; ready: Promise<void> } }
if (typeof window !== "undefined") {
  window.fake = new FakeDaisy();
  window.fake.plugged = false;                         // de test steekt hem erin
  Object.defineProperty(navigator, "serial", { value: window.fake });
  window.ready = window.fake.load(controlPatch());
}
