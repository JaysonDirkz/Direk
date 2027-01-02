/** Framing en berichten tussen editor en MCU (editor/protocol.py; protocol_version in shared/nodes.json).
 *  Frame op de draad: COBS(cmd | payload | crc8) + 0x00. Alle getallen little-endian, celwaarden float32. */
import raw from "../../../shared/nodes.json";

export interface Input { name: string; default: number; arg: boolean; doc?: string; hidden?: boolean }
export interface StrDef { name: string; optional?: boolean; choices?: string[]; default?: string }
export interface NumDef { name: string; default: number }
export interface Spec {
  id: number; cname: string; name: string; kind: string; aliases: string[]; legacy: string[]; targets: string[];
  inputs: Input[]; outs: { name: string; doc?: string }[]; args: NumDef[]; strs: StrDef[]; nums: NumDef[];
  imm: { name: string; default: number; io: string } | null; state: number; immlen: number; states: boolean; count: "in" | "out" | null;
  doc?: string; out?: string; widget?: string; viewer?: boolean; internal?: boolean; grid?: string; level_in?: boolean; hidden_inputs?: boolean;
  dsp?: { class: string; group: string; size: number }; mc?: { role: string; base: string; param?: "imm" | "buf" | number };
}
interface SpecFile {
  protocol_version: number; sample_rate: number; report_hz: number; baud: number; commands: Record<string, number>; events: Record<string, number>;
  errors: Record<string, number>; limits: Record<string, number>; io: Record<string, number>; nodes: Spec[];
}

/** nodes.json met de standaardwaarden ingevuld. */
function loadSpec(): SpecFile {
  const spec = raw as unknown as SpecFile;
  for (const n of spec.nodes as (Spec & { arg?: NumDef })[]) {
    n.args ??= n.arg ? [n.arg] : [];
    n.aliases ??= []; n.legacy ??= []; n.targets ??= ["mcu"]; n.kind ??= "op"; n.imm ??= null; n.state ??= 0; n.strs ??= []; n.nums ??= [];
    n.immlen ??= 0; n.outs ??= []; n.states ??= false; n.count ??= null;
    for (const i of n.inputs) i.arg ??= false;
  }
  return spec;
}

export const SPEC = loadSpec();
export const CMD = SPEC.commands, EVT = SPEC.events;
const ERR_NAMES = new Map(Object.entries(SPEC.errors).map(([k, v]) => [v, k]));

// ---- framing --------------------------------------------------------------------------------------------------------------
export function crc8(data: Uint8Array): number {
  let c = 0;
  for (const b of data) {
    c ^= b;
    for (let i = 0; i < 8; i++) c = c & 0x80 ? ((c << 1) ^ 7) & 255 : (c << 1) & 255;
  }
  return c;
}

const CRC32 = Uint32Array.from({ length: 256 }, (_, n) => { for (let k = 0; k < 8; k++) n = n & 1 ? (n >>> 1) ^ 0xedb88320 : n >>> 1; return n; });
export function crc32(data: Uint8Array): number {
  let c = ~0;
  for (const b of data) c = CRC32[(c ^ b) & 255] ^ (c >>> 8);
  return ~c >>> 0;
}

export function encodeFrame(cmd: number, payload: ArrayLike<number> = []): Uint8Array {
  const body = new Uint8Array(payload.length + 2);
  body[0] = cmd;
  body.set(payload, 1);
  body[body.length - 1] = crc8(body.subarray(0, -1));
  const out = [0];
  let at = 0, code = 1;
  const block = () => { out[at] = code; at = out.length; code = 1; out.push(0); };
  for (const b of body) {
    if (b === 0) block();
    else {
      out.push(b);
      if (++code === 255) block();
    }
  }
  out[at] = code;
  out.push(0);
  return Uint8Array.from(out);
}

/** De inhoud van een COBS-frame (zonder de 0 erachter), of null als hij kapot is. */
export function cobsDecode(data: ArrayLike<number>): Uint8Array | null {
  const out: number[] = [];
  for (let r = 0; r < data.length;) {
    const code = data[r++], end = r + code - 1;
    if (code === 0 || end > data.length) return null;
    while (r < end) out.push(data[r++]);
    if (code !== 255 && r < data.length) out.push(0);
  }
  return data.length ? Uint8Array.from(out) : null;
}

const MAX_FRAME = 4096;                    // langer zonder 0-byte is geen frame (ruis): weggooien

/** Voer ruwe bytes in; krijg [cmd, payload] terug. Slechte frames worden geteld. */
export class FrameParser {
  private buf: number[] = [];
  badFrames = 0;
  feed(data: Uint8Array): [number, Uint8Array][] {
    const frames: [number, Uint8Array][] = [];
    for (const b of data) {
      if (b !== 0) {
        if (this.buf.length >= MAX_FRAME) {
          this.buf = [];
          this.badFrames++;
        }
        this.buf.push(b);
        continue;
      }
      if (!this.buf.length) continue;
      const body = cobsDecode(this.buf);
      this.buf = [];
      if (!body || body.length < 2 || crc8(body.subarray(0, -1)) !== body[body.length - 1]) this.badFrames++;
      else frames.push([body[0], body.slice(1, -1)]);
    }
    return frames;
  }
}

// ---- waarden ---------------------------------------------------------------------------------------------------------------
export const MEM_WRITE_MAX = 16;           // cellen per MEM_WRITE-frame
export const PROG_CHUNK = 64;              // bytes per PROG_WRITE-frame
export const META_CHUNK = 64;              // bytes per META_WRITE-frame

/** Gebruikerswaarde -> celwaarde: afgerond op float32 (wat de MCU er ook van maakt). */
export function toRaw(v: number): number {
  if (typeof v !== "number") throw new TypeError("not a number");
  return Math.fround(Number.isNaN(v) ? 3.4e38 : Math.max(-3.4e38, Math.min(3.4e38, v)));
}

/** Bytes achter elkaar zetten: B (u8), H (u16), I (u32) en f (float32), little-endian. */
function pack(fmt: string, ...vals: number[]): Uint8Array {
  const v = new DataView(new ArrayBuffer(4 * vals.length));
  let at = 0;
  vals.forEach((x, i) => {
    const f = fmt[Math.min(i, fmt.length - 1)];
    if (f === "B") v.setUint8(at++, x);
    else if (f === "H") { v.setUint16(at, x, true); at += 2; }
    else { if (f === "I") v.setUint32(at, x, true); else v.setFloat32(at, x, true); at += 4; }
  });
  return new Uint8Array(v.buffer, 0, at);
}

export const viewOf = (b: Uint8Array): DataView => new DataView(b.buffer, b.byteOffset, b.byteLength);
const cat = (a: Uint8Array, b: ArrayLike<number>): Uint8Array => { const r = new Uint8Array(a.length + b.length); r.set(a); r.set(b, a.length); return r; };

// ---- editor -> MCU ---------------------------------------------------------------------------------------------------------
/** keep = false: toestand die alleen op een beginwaarde gezet wordt; de MCU bewaart die cellen niet bij SAVE. */
export const msgMemWrite = (addr: number, vals: number[], keep = true) =>
  encodeFrame(CMD.MEM_WRITE, cat(pack("HB", addr, vals.length | (keep ? 0 : 0x80)), pack("f", ...vals)));
export const msgProgWrite = (off: number, data: Uint8Array) => encodeFrame(CMD.PROG_WRITE, cat(pack("H", off), data));
/** ctrlLen: de eerste bytes van het programma die maar een keer per blok draaien (het blokdeel). */
export const msgProgCommit = (len: number, watch: number, ctrlLen = 0) => encodeFrame(CMD.PROG_COMMIT, pack("H", len, watch, ctrlLen));
export const msgSave = () => encodeFrame(CMD.SAVE);
export const msgMetaWrite = (off: number, data: Uint8Array) => encodeFrame(CMD.META_WRITE, cat(pack("H", off), data));
/** nrpn: wacht alleen op een NRPN. any: ook aftertouch, program change en NRPN; een noot pas bij het loslaten. */
export const msgLearn = (on: boolean, nrpn = false, any = false) => encodeFrame(CMD.LEARN, [on ? (any ? 3 : nrpn ? 2 : 1) : 0]);
/** cellsDiv: milliseconden tussen twee CELLS-berichten. */
export const msgSettings = (cellsDiv: number) => encodeFrame(CMD.SETTINGS, pack("H", SPEC.report_hz, cellsDiv));
export const msgDump = (kind: number, first = 0, count = 0) => encodeFrame(CMD.DUMP, pack("BH", kind, first, count));
export const msgReset = () => encodeFrame(CMD.RESET);
export const msgPing = () => encodeFrame(CMD.PING);
/** De beschrijving van het bord vanaf deze byte (PONG-vlag bit 5); het antwoord is een stuk ervan, zie decodeBoard. */
export const msgBoard = (at: number) => encodeFrame(CMD.BOARD, [at & 255, at >> 8]);
/** Wat de audio doet als de patch te zwaar is: 0 rafelig, 1 stilte. */
export const msgOverload = (mode: number) => encodeFrame(CMD.OVERLOAD, [mode & 255]);
export const msgAudio = (rate: number, block: number) => encodeFrame(CMD.AUDIO, pack("IH", rate, block));
export const msgUsbAudio = (nIn: number, nOut: number) => encodeFrame(CMD.USB_AUDIO, [nIn, nOut]);
export const msgProfile = (on: boolean) => encodeFrame(CMD.PROFILE, [on ? 1 : 0]);

// ---- MCU -> editor ---------------------------------------------------------------------------------------------------------
const u16s = (v: DataView, at: number, n: number) => Array.from({ length: n }, (_, i) => v.getUint16(at + 2 * i, true));
const u32s = (v: DataView, at: number, n: number) => Array.from({ length: n }, (_, i) => v.getUint32(at + 4 * i, true));

export function decodeCells(p: Uint8Array): [number, number[]] {
  const v = viewOf(p);
  return [v.getUint16(0, true), Array.from({ length: p[2] }, (_, i) => v.getFloat32(3 + 4 * i, true))];
}

export function decodeError(p: Uint8Array): [string, number] {
  return [ERR_NAMES.get(p[0]) ?? `CODE_${p[0]}`, p.length >= 3 ? p[1] | (p[2] << 8) : p[1]];
}

export function decodeStats(p: Uint8Array) {
  const v = viewOf(p), [overruns, max_load_us, prog_len, blocksize] = u16s(v, 1, 4);
  return { version: p[0], overruns, max_load_us, prog_len, blocksize, sample_rate: v.getUint32(9, true) };
}

/** Pieken (0..255) van de in- en uitgangen (hun aantal staat vooraan), het aantal MIDI-berichten, en het laatst ontvangen en verzonden bericht met een volgnummer. */
export function decodeActivity(p: Uint8Array) {
  const nin = p[0], at = 2 + nin + p[1], [midi_in, midi_out, a, b, c, last_seq, d, e, f, last_out_seq] = p.subarray(at);
  if (p.length < at + 10) throw new Error("ACTIVITY too short");
  return { in: [...p.slice(2, 2 + nin)], out: [...p.slice(2 + nin, at)], midi_in, midi_out, last: [a, b, c], last_seq, last_out: [d, e, f], last_out_seq };
}

/** De vrije pinnen: per nummer van digital.in/out, analog.in en analog.out een bit. */
export interface Gpio { digital: number; ain: number; aout: number }
export interface Pong {
  version: number; block: number; blocks: [number, number]; rates: number[]; cells: number; out_cells: number; prog_bytes: number; meta_bytes: number;
  ntypes: number; supported: Set<number>; prog_len: number; report_hz: number; cells_div: number; sample_rate: number; flags: number;
  pool_fast: number; pool_big: number; dsp_size: Map<number, number>; gpio: Gpio;
}

/** Alleen de versie is zeker: een andere versie geeft alleen { version }. */
export function decodePong(p: Uint8Array): Pong | { version: number } {
  const version = p[0], v = viewOf(p);
  if (version !== SPEC.protocol_version) return { version };
  const [cells, out_cells] = u16s(v, 1, 2), ntypes = p[5], [prog_bytes, meta_bytes] = u16s(v, 6, 2);
  const supported = new Set<number>();
  for (let i = 0; i < ntypes; i++) if ((p[10 + (i >> 3)] >> (i & 7)) & 1) supported.add(i);
  let at = 10 + ((ntypes + 7) >> 3);
  const [prog_len, report_hz, cells_div] = u16s(v, at, 3), sample_rate = v.getUint32(at + 6, true), flags = p[at + 10];
  at += 11;
  const [pool_fast, pool_big] = u32s(v, at, 2), first = p[at + 8], n = p[at + 9];
  const dsp_size = new Map(u16s(v, at + 10, n).map((s, k) => [first + k, 8 * s] as const).filter(([, s]) => s));
  at += 10 + 2 * n;
  const [block, lo, hi] = u16s(v, at, 3), rates = u32s(v, at + 7, p[at + 6]);
  at += 7 + 4 * rates.length;
  const gpio = { digital: v.getUint32(at, true), ain: v.getUint16(at + 4, true), aout: p[at + 6] };
  return { version, block, blocks: [lo, hi], rates, cells, out_cells, prog_bytes, meta_bytes, ntypes, supported, prog_len, report_hz, cells_div,
    sample_rate, flags, pool_fast, pool_big, dsp_size, gpio };
}

/** Steekproeven per instructie vanaf `first`, uit een venster van `total`; `rest` viel in process() buiten de instructies. */
export function decodeProfile(p: Uint8Array) {
  const v = viewOf(p);
  return { first: v.getUint16(0, true), ninstr: v.getUint16(3, true), total: v.getUint32(5, true), rest: v.getUint32(9, true), hits: u32s(v, 13, p[2]) };
}

/** [soort, kanaal, nummer]: 0 controller, 1 noot, 2 pitch bend, 3 NRPN, 4 kanaal-aftertouch, 5 polyfone aftertouch, 6 program change. */
export const decodeLearned = (p: Uint8Array): [number, number, number] => [p[0], p[1], p[0] === 3 && p.length >= 4 ? (p[2] << 7) | p[3] : p[2]];

/** Een stuk van de beschrijving van het bord: vanaf welke byte, en hoe lang alles is. */
export const decodeBoard = (p: Uint8Array) => { const [at, total] = u16s(viewOf(p), 0, 2); return { at, total, bytes: p.slice(4) }; };

/** Lengte van het programma dat nu draait. */
export const decodeCommitted = (p: Uint8Array): number => (p.length ? viewOf(p).getUint16(0, true) : 0);

export const DUMP_HEAD = 0, DUMP_PROG = 1, DUMP_CELLS = 2, DUMP_META = 3, DUMP_END = 4;
export type DumpMsg = { kind: 0; head: number[] } | { kind: 1 | 2 | 3; at: number; bytes: Uint8Array } | { kind: 4; part: [number, number, number]; crc: number };

/** head: programmalengte, watch, blokdeel, overbelasting, metalengte, samplerate, blok, usb in, usb uit. */
export function decodeDump(p: Uint8Array): DumpMsg {
  const v = viewOf(p), kind = p[0];
  if (kind === DUMP_HEAD) return { kind, head: [...u16s(v, 1, 3), p[7], v.getUint16(8, true), v.getUint32(10, true), v.getUint16(14, true), p[16], p[17]] };
  if (kind === DUMP_PROG || kind === DUMP_CELLS || kind === DUMP_META) return { kind, at: v.getUint16(1, true), bytes: p.slice(3) };
  if (kind === DUMP_END) return { kind, part: [p[1], v.getUint16(2, true), v.getUint16(4, true)], crc: v.getUint32(6, true) };
  throw new Error(`unknown dump kind ${kind}`);
}
