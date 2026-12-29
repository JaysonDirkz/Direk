/** Een nagemaakte Daisy in de browser, als seriele poort: bewaart programma, cellen en meta zoals de firmware en antwoordt op PING en DUMP.
 *  Hij rekent niet: de test zet zelf waarden in de cellen. Met een patch erop om elke soort bediening te proberen. */
import {
  BOARDS, CMD, cobsDecode, crc32, crc8, Device, DUMP_CELLS, DUMP_END, DUMP_HEAD, DUMP_META, DUMP_PROG, encodeFrame, EVT, Graph, LIM, packPatch, PATCH_OFF, SPEC, viewOf, type Arg, type GNode, type Pong,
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
  rate = 48000; block = 48; usb = [0, 0]; ovl = 0; div = 100; flags = 2 | 4 | 8 | 16 | 32;      // instellingen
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
    this.boots++;
    this.plug();
  }
  // ---- firmware-update (core/Update.h) ----
  describes: unknown = BOARDS["dxc-mother"]; loseBoard = 0;      // wat hij over zijn bord vertelt; zoveel stukken daarvan kwijtraken
  version = 1; board = "proefbord"; proto = SPEC.protocol_version;
  canUpdate = true;                                    // false: firmware van voor de updates
  flash = new Uint8Array(256 * 1024).fill(255);        // de vakken met bewaarde patches
  loseData = 0; badFlash = 0; stuckAt = -1;            // zoveel DATA-berichten kwijtraken; zo vaak een flash-fout; hier trekt iemand de kabel eruit
  updated: Uint8Array | null = null;
  boots = 0;                                           // zo vaak herstart: 50 ms na een geslaagde update pas
  private image = new Uint8Array(0); private have = 0; private crc = 0; private seq = 0;
  /** Het opslagbeeld in de flash zetten, zoals FlashStore: twee vakken om en om. */
  private store() {
    let n = this.meta.length;
    while (n && !this.meta[n - 1]) n--;
    const b = [0xb9, this.proto, 0, ...u16(this.plen), ...u16(this.watch), ...u16(this.div), ...u16(this.ctrl), this.ovl, ...u16(n), ...u16(0), ...u32(this.rate), ...u16(this.block), ...this.usb,
      ...this.prog.subarray(0, this.plen), ...new Uint8Array(512), ...this.meta.subarray(0, n)];
    const body = Uint8Array.from([...b, crc8(Uint8Array.from(b))]);
    this.seq++;
    this.flash.set([...u32(0x3246474e), ...u32(this.seq), ...u32(body.length), ...u32(crc32(body)), ...body], (this.seq & 1) * 61440);
  }
  private async update(p: Uint8Array) {
    if (!this.canUpdate) return this.send(EVT.ERROR, [SPEC.errors.BAD_CMD, ...u16(CMD.UPDATE)]);
    const v = viewOf(p), say = (...b: number[]) => this.send(EVT.UPDATE, b), wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
    if (p[0] === 0) say(0, ...u32(this.version), ...u32(480 * 1024), ...u32(this.flash.length), ...new TextEncoder().encode(this.board));
    else if (p[0] === 1) { this.image = new Uint8Array(v.getUint32(1, true)); this.crc = v.getUint32(5, true); this.have = 0; say(1, 0); }
    else if (p[0] === 2) {
      const at = v.getUint32(1, true);
      if (this.loseData > 0 && at) { this.loseData--; return; }
      if (at === this.have) { this.image.set(p.subarray(5), at); this.have += p.length - 5; }
      if (this.stuckAt >= 0 && this.have > this.stuckAt) { this.stuckAt = -1; return this.unplug(); }
      say(2, ...u32(this.have));
    } else if (p[0] === 3) {
      const s = this.have !== this.image.length ? 4 : crc32(this.image) !== this.crc ? 2 : 0;
      say(3, s);
      if (s) return;
      for (let k = 1; k <= 10; k++) { await wait(5); say(5, ...u32(k), ...u32(10)); if (k === 5 && this.badFlash > 0) { this.badFlash--; return say(6, 5); } }
      say(6, 0);
      this.updated = this.image;
      this.version = new DataView(this.image.buffer).getUint32(1036, true);
      if (this.proto !== SPEC.protocol_version) { this.proto = SPEC.protocol_version; this.kept = null; }        // een ander opslagbeeld laadt hij niet
      await wait(50);
      await this.reboot();
    } else if (p[0] === 4) { const at = v.getUint32(1, true); say(4, ...u32(at), ...this.flash.subarray(at, at + p[5])); }
  }

  private save() {
    if (this.failSave) return this.send(EVT.ERROR, [SPEC.errors.BAD_CMD, ...u16(CMD.SAVE)]);
    const { prog, plen, watch, ctrl, cells, meta, rate, block, usb, ovl, div } = this;
    this.kept = structuredClone({ prog, plen, watch, ctrl, cells, meta, rate, block, usb, ovl, div });
    this.saves++;
    this.store();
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
    if (cmd === CMD.UPDATE) return void this.update(p);
    if (cmd !== CMD.DUMP || p[0] !== DUMP_CELLS) this.commands.push(cmd);     // (waarden vraagt de pagina de hele tijd)
    if ([CMD.SAVE, CMD.META_WRITE].includes(cmd)) this.touched++;
    if (cmd === CMD.RESET) { this.wipes++; this.prog.fill(0); this.cells.fill(0); this.plen = this.watch = this.ctrl = 0; }
    if (cmd === CMD.PING) { this.report(); this.send(EVT.PONG, this.pong()); this.report(); }        // (hij meldt zijn waarden de hele tijd)
    else if (cmd === CMD.BOARD) {
      const all = new TextEncoder().encode(JSON.stringify(this.describes)), at = v.getUint16(0, true);
      if (this.loseBoard > 0) this.loseBoard--; else this.send(EVT.BOARD, [...u16(at), ...u16(all.length), ...all.subarray(at, at + 128)]);
    } else if (cmd === CMD.MEM_WRITE) for (let i = 0; i < (p[2] & 127); i++) this.cells[v.getUint16(0, true) + i] = v.getFloat32(3 + 4 * i, true);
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
    return [this.proto, ...u16(this.cells.length), ...u16(LIM.out_cells), n, ...u16(this.prog.length), ...u16(this.meta.length), ...bits, ...u16(this.plen), ...u16(SPEC.report_hz), ...u16(this.div),
      ...u32(this.rate), this.flags, ...u32(LIM.pool_fast_bytes), ...u32(LIM.pool_big_bytes), 0, 0, ...u16(this.block), ...u16(8), ...u16(128), 3, ...u32(32000), ...u32(48000), ...u32(96000), ...u32(0x7FFFFFFF), ...u16(0xFFF), 3];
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

/** Een Daisy in DFU, zoals het opstartprogramma in de chip (rom) of de Daisy-bootloader: streng in de volgorde, en gewiste flash is een voorwaarde. */
export class FakeDfu {
  vendorId = 0x0483; productId = 0xdf11; mem = new Map<number, number>(); started = -1; opened = false; failAt = -1;
  private state = 2; private at = 0; private stat = 0; private todo: (() => void) | null = null;
  configuration;
  constructor(readonly rom: boolean) {
    const name = rom ? "@Internal Flash   /0x08000000/1*128Kg" : "@Flash /0x90000000/64*4Kg/0x90040000/60*64Kg/0x90400000/60*64Kg";
    this.configuration = { interfaces: [{ interfaceNumber: 0, alternates: [{ alternateSetting: 0, interfaceClass: 0xfe, interfaceName: name }, { alternateSetting: 1, interfaceClass: 0xfe, interfaceName: "@Option Bytes   /0x5200201C/01*88 e" }] }] };
  }
  async open() { this.opened = true; } async close() { this.opened = false; } async selectConfiguration() {} async claimInterface() {} async selectAlternateInterface(_: number, a: number) { if (a) throw new Error("verkeerd geheugen"); }
  async controlTransferIn(s: { requestType: string; request: number }) {
    if (s.requestType === "standard") return { status: "ok", data: new DataView(Uint8Array.from([9, 2, 27, 0, 1, 1, 0, 128, 50, 9, 4, 0, 0, 0, 0xfe, 1, 2, 0, 9, 0x21, 11, 255, 0, 0, 4, 0x1a, 1]).buffer) };
    if (s.request !== 3) throw new Error("onbekend verzoek");
    if (this.todo) { this.todo(); this.todo = null; this.state = this.stat ? 10 : 4; } else if (this.state === 4) this.state = 5;
    return { status: "ok", data: new DataView(Uint8Array.from([this.stat, 1, 0, 0, this.state, 0]).buffer) };
  }
  async controlTransferOut(s: { request: number; value: number }, data?: Uint8Array) {
    const ok = { status: "ok" };
    if (s.request === 4 || s.request === 6) { this.state = 2; this.stat = 0; return ok; }
    if (s.request !== 1 || ![2, 5].includes(this.state) || this.todo) { this.stat = 14; this.state = 10; return { status: "stall" }; }
    if (!data) { this.started = this.at; return ok; }
    const b = data.slice(), addr = b.length === 5 ? new DataView(b.buffer).getUint32(1, true) : 0;
    this.todo = () => {
      if (s.value === 0 && b[0] === 0x41) { const size = this.rom ? 131072 : 65536; for (let k = 0; k < size; k++) this.mem.set(addr + k, 255); }
      else if (s.value === 0 && b[0] === 0x21) this.at = addr;
      else if (s.value === 2) b.forEach((x, k) => { if (this.mem.get(this.at + k) !== 255 || this.at + k === this.failAt) this.stat = 3; else this.mem.set(this.at + k, x); });
      else this.stat = 15;
    };
    return ok;
  }
  bytes(at: number, n: number) { return Array.from({ length: n }, (_, k) => this.mem.get(at + k)); }
}

const cc = (num: number) => ({ kind: "cc", ch: 1, num }), note = (num: number) => ({ kind: "note", ch: 2, num });
type Row = [string, Arg[], Partial<GNode>?];
const CONTROLS: Row[] = [
  ["slider", []], ["slider", [-1, 1], { w: 120, h: 24 }], ["slider", [10, 0], { learn: cc(7) }], ["knob", []], ["knob", [20, 20000], { val: 100, learn: { kind: "nrpn", ch: 3, num: 300 } }],
  ["toggle", []], ["toggle", [0, 5, 7]], ["toggle", [1, 2, 4, 8], { w: 130, h: 26 }], ["toggle", [], { learn: note(60) }], ["trigger", []], ["momentary", [], { w: 40 }], ["num", []],
  ["num", [0, 10], { w: 90, learn: cc(9) }], ["knobs", ["rij", 2, 3]], ["sliders", [4]], ["sliders", ["col", 2, 2, -5, 5], { w: 150, h: 90 }], ["toggles", [2, 4]], ["toggles", [1, 3, 0, 1, 2]],
  ["triggers", [2, 2]], ["momentaries", [3]], ["nums", [2, 2, 0, 9]], ["knobs", [2], { cells: [{ learn: cc(20) }, {}] }],
];

/** Elke soort bediening: los, in een module, in een module daarin, in een if en in een loop; met meters en getalboxen aan een draad. */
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

declare global { interface Window { fake: FakeDaisy; FakeDfu: typeof FakeDfu; dfu: FakeDfu | null; ready: Promise<void> } }
if (typeof window !== "undefined") {
  window.fake = new FakeDaisy();
  window.fake.plugged = false;                         // de test steekt hem erin
  Object.defineProperty(navigator, "serial", { value: window.fake });
  window.FakeDfu = FakeDfu;
  window.dfu = null;                                   // het DFU-apparaat dat je in de lijst kiest
  Object.defineProperty(navigator, "usb", { value: Object.assign(new EventTarget(), { getDevices: async () => [], requestDevice: async () => { if (!window.dfu) throw new Error("niets gekozen"); return window.dfu; } }) });
  window.ready = window.fake.load(controlPatch());
}
