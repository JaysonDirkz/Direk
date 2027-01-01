/** Doet de aanroepen die tools/record.py van de Python-versie opnam opnieuw in TypeScript, en vergelijkt de uitkomst.
 *  Gebruik: node compare.mjs opname.jsonl.gz ... ; eindigt met 1 als er iets verschilt. */
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import * as D from "../src/core";
import { Layout } from "../src/core/common";
import type { Compiled } from "../src/core/compile";

for (const k of ["ac.in", "ac.out", "dc.in", "dc.out"]) D.LOOKUP.delete(k);       // (die kent alleen de webpagina)

type Any = any; // eslint-disable-line @typescript-eslint/no-explicit-any

// ---- lezen en opschrijven zoals record.py --------------------------------------------------------------------------------
const hex = (b: Uint8Array) => Buffer.from(b).toString("hex");
const bytes = (s: string) => new Uint8Array(Buffer.from(s, "hex"));
const special = (t: string): Any => (t === "nan" ? NaN : t === "inf" ? Infinity : t === "-inf" ? -Infinity : D.toUid(t));

function reader() {
  const defs = new Map<number, Any>();
  const back = (_k: string, v: Any) => (v && typeof v === "object" && !Array.isArray(v) ? ("$r" in v ? defs.get(v.$r) : "$n" in v ? special(v.$n) : v) : v);
  return (line: string): Any => {
    const x = JSON.parse(line, back);
    if (!("def" in x)) return x;
    defs.set(x.def, x.v);
    return null;
  };
}

const link = (l: Any): D.Link => [l[0], l[1], l[2]];
const byKey = <V>(m: Iterable<readonly [Any, V]>) => D.sortBy(m, (e) => (Array.isArray(e[0]) ? e[0] : [e[0]]));
const setOut = (s: Iterable<Any>) => D.sortBy(s, (x) => x);

function graphIn(d: Any): D.Graph {
  const g = new D.Graph();
  for (const [u, n] of d.nodes) g.nodes.set(u, { ...structuredClone(n), ...(n.sub ? { sub: graphIn(n.sub) } : {}) });
  g.links = d.links.map(link);
  g.fixedDelays = new D.LinkSet(d.fixed.map(link));
  g.blockDelays = new D.LinkSet(d.block.map(link));
  g.outlets = new D.LinkMap(d.outlets.map((o: Any) => [link(o), o[3]]));
  g.nextUid = d.next;
  return g;
}
const graphOut = (g: D.Graph): Any => ({
  nodes: [...g.nodes].map(([u, n]) => [u, { ...n, ...(n.sub ? { sub: graphOut(n.sub) } : {}) }]), links: g.links, fixed: setOut(g.fixedDelays), block: setOut(g.blockDelays),
  outlets: byKey(g.outlets).map(([l, o]) => [...l, o]), next: g.nextUid,
});

function spans(cells: Iterable<number>) {
  const out: number[][] = [];
  for (const c of D.sorted(cells)) {
    const last = out[out.length - 1];
    if (last?.[1] === c) last[1]++;
    else out.push([c, c + 1]);
  }
  return out;
}
function stateIn(d: Any, cells: number): Layout {
  const s = new Layout(0), map = (rows: Any[], f: (r: Any) => Any) => new Map(rows.map((r) => [r[0], f(r)])) as Any;
  s.cells = cells;
  s.out = map(d.out, (r) => ({ cell: r[1], type: r[2] }));
  s.chs = map(d.chs, (r) => r[1]);
  s.blocks = map(d.blocks, (r) => [r[1], r[2]]);
  s.consts = new Map(d.consts.map(([cell, raw]: Any) => [raw, { cell, raw }]));
  for (const [a, b] of d.free) for (let c = a; c < b; c++) s.free.add(c);
  s.pend = new Set(d.pend);
  s.shadow = map(d.shadow, (r) => r[1]);
  s.bufs = map(d.bufs, (r) => [r[1], r[2]]);
  s.dsp = map(d.dsp, (r) => ({ type: r[1], at: r[2], buf: r[3] }));
  s.binds = map(d.binds, (r) => ({ cell: r[1], key: r[2] }));
  s.bw = new D.LinkMap(d.bw.map((r: Any) => [link(r[0]), { cell: r[1], at: r[2] }]));
  s.holds = map(d.holds, (r) => r[1]);
  s.seenHolds = d.seen.map(([z, copy, cell]: Any) => ({ z, copy, cell }));
  return s;
}
const stateOut = (s: Layout): Any => ({
  out: byKey(s.out).map(([u, o]) => [u, o.cell, o.type]), chs: byKey(s.chs), blocks: byKey(s.blocks).map(([u, b]) => [u, ...b]),
  consts: D.sortBy(s.consts.values(), (c) => c.cell).map((c) => [c.cell, c.raw]), free: spans(s.free), pend: setOut(s.pend), shadow: byKey(s.shadow),
  bufs: byKey(s.bufs).map(([k, r]) => [k, ...r]), dsp: byKey(s.dsp).map(([u, d]) => [u, d.type, d.at, d.buf]), binds: byKey(s.binds).map(([u, b]) => [u, b.cell, b.key]),
  bw: byKey(s.bw).map(([l, v]) => [l, v.cell, v.at]), holds: byKey(s.holds), seen: D.sortBy(s.seenHolds.map((h) => [h.z, h.copy, h.cell]), (x) => x),
});

/** Een Device in de opgenomen toestand. */
function device(d: Any): D.Device {
  const dev = new D.Device() as Any, c = d.conf;
  D.setAudio(d.audio[0], d.audio[1]);
  Object.assign(dev, { outCells: c.out_cells, cells: c.cells, progBytes: c.prog_bytes, metaBytes: c.meta_bytes, supported: c.supported && new Set(c.supported), poolFast: c.pool_fast,
    poolBig: c.pool_big, dspSize: new Map(c.dsp_size), layout: stateIn(d.s, c.cells), needReset: d.reset, sent: d.sent && { prog: bytes(d.sent[0]), watch: d.sent[1], ctrl: d.sent[2] } });
  return dev;
}
const subs = (g: D.Graph): D.Graph[] => [g, ...byKey(g.nodes).flatMap(([, n]) => (n.sub ? subs(n.sub) : []))];

const compiledOut = (c: Compiled, g: D.Graph): Any => ({
  program: hex(c.program), order: c.order, out_cell: byKey(c.outCell), watch_n: c.watchN, delays: setOut(c.delays), writes: c.writes, fresh: setOut(c.fresh), offsets: byKey(c.offsets),
  views: byKey(c.views), chan: byKey(c.chan), ctrl_len: c.ctrlLen, ctrl: setOut(c.ctrl), owner: byKey(c.owner), delay_wires: subs(g).map((x) => setOut(c.delayWires.get(x) ?? [])),
  mcu_sets: setOut(c.mcuSets), wires: subs(g).map((x) => x.links.map((l) => c.wire(x, l))), used: [c.boxesUsed, c.cellsUsed],
});
const pong = (p: Any) => ({ ...p, ...(p.supported ? { supported: [...p.supported], dsp_size: Object.fromEntries(p.dsp_size), gpio: [p.gpio.digital, p.gpio.ain, p.gpio.aout] } : {}) });

// ---- de aanroepen -----------------------------------------------------------------------------------------------------------
const PROTO: Record<string, (...a: Any[]) => Any> = {
  crc8: (b) => D.crc8(bytes(b)), encode_frame: (c, b) => D.encodeFrame(c, bytes(b)), cobs_decode: (b) => D.cobsDecode(bytes(b)), to_raw: D.toRaw, mem_write: D.msgMemWrite,
  prog_write: (o, b) => D.msgProgWrite(o, bytes(b)), prog_commit: D.msgProgCommit, meta_write: (o, b) => D.msgMetaWrite(o, bytes(b)), learn: D.msgLearn, settings: D.msgSettings,
  dump: D.msgDump, overload: D.msgOverload, audio: D.msgAudio, usb_audio: D.msgUsbAudio, profile: D.msgProfile, board: D.msgBoard, save: D.msgSave, reset: D.msgReset, ping: D.msgPing,
  d_cells: (b) => D.decodeCells(bytes(b)), d_error: (b) => D.decodeError(bytes(b)), d_stats: (b) => D.decodeStats(bytes(b)), d_activity: (b) => D.decodeActivity(bytes(b)),
  d_learned: (b) => D.decodeLearned(bytes(b)), d_committed: (b) => D.decodeCommitted(bytes(b)), d_profile: (b) => D.decodeProfile(bytes(b)), d_pong: (b) => pong(D.decodePong(bytes(b))),
};
const env = (rows: Any) => rows && new Map(rows);

const OPS: Record<string, (r: Any) => Any> = {
  compile(r) {
    const dev = device(r.dev), g = graphIn(r.g), c = dev.compile(g, r.dry);
    return { c: compiledOut(c, g), s: stateOut(dev.layout) };
  },
  frames: (r) => device(r.dev).frames({ ...r.c, program: bytes(r.c.program), watchN: r.c.watch_n, ctrlLen: r.c.ctrl_len } as Any),
  adopt(r) {
    const dev = device(r.dev) as Any, g = dev.adopt(r.plen, r.watch, bytes(r.prog), r.cells, bytes(r.meta), r.ctrl) as D.Graph;
    return { g: graphOut(g), has_if: g.hasIf, s: stateOut(dev.layout), sent: [dev.sent.prog, dev.sent.watch, dev.sent.ctrl] };
  },
  recall(r) {
    const dev = device(r.dev);
    try { return { g: graphOut(dev.recall(structuredClone(r.rec), bytes(r.prog), r.cells)), s: stateOut(dev.layout) }; } catch (e) {
      (e as Any).post = { g: null, s: stateOut(dev.layout) };
      throw e;
    }
  },
  mc_table: (r) => D.buildMcTable(graphIn(r.g), { chan: new Map(r.chan) } as Any, r.cap),
  pack: (r) => D.packText(graphIn(r.g), { chan: new Map(r.chan) } as Any, new Map(r.bufs), r.extra),
  unpack: (r) => D.unpackPatch(bytes(r.meta)),
  share(r) { const g = graphIn(r.g); return { msgs: D.shareModules(g, r.edited, r.renamed), g: graphOut(g) }; },
  rename(r) { const g = graphIn(r.g); return { n: D.renameName(g, r.old, r.new, new Set(r.keep)), g: graphOut(g) }; },
  def_key(r) { D.defKey(graphIn(r.g)); return null; },
  box_from(r) { const [spec, args] = D.boxFromText(r.t, r.lv); return [spec.id, args]; },
  box_to: (r) => D.boxToText(D.TYPES.get(r.id)!, r.args),
  expr_graph: (r) => graphOut(D.exprGraph(r.t, r.lv)),
  code: (r) => graphOut(D.codeModule(r.t, r.lv)),
  hash: (r) => D.contentHash(graphIn(r.g)),
  dumps: (r) => D.dumps(r.d),
  loads: (r) => D.loads(r.t),
  eval: (r) => D.evalExpr(r.t, env(r.env)),
  subst: (r) => D.substExpr({ expr: r.t }, env(r.vals)),
  proto: (r) => PROTO[r.name](...r.args),
  parser(r) {
    const p = new D.FrameParser(), out = p.feed(bytes(r.data));
    return p.badFrames === r.bad ? out : `${p.badFrames} slechte frames`;
  },
  dumpread(r) {
    const d = new D.DumpReader(r.size[0], r.size[1], r.size[2]);
    d.start(0);
    r.steps.forEach(([now, msg, want]: Any, i: number) => {
      const got = msg === null ? d.tick(now) : d.feed(D.decodeDump(bytes(msg)), now);
      if ((got && hex(got)) !== want) throw new Error(`stap ${i}: ${got && hex(got)} in plaats van ${want}`);
    });
    return [d.done, d.failed, d.retries, d.plen, d.prog, d.meta, d.usb, d.rate, d.block, d.watch, d.ctrl, d.ovl];
  },
};

// ---- vergelijken --------------------------------------------------------------------------------------------------------------
/** De eerste plek waar a (Python) en b (TypeScript) verschillen, of null. Een sleutel die er niet is telt als null. */
function diff(a: Any, b: Any, at = ""): string | null {
  if (b instanceof Uint8Array) b = hex(b);
  a ??= null;
  b ??= null;
  if (a === b || (a !== a && b !== b)) return null;
  const show = (x: Any) => String(typeof x === "string" ? JSON.stringify(x) : D.pyRepr(x)).slice(0, 300);
  if (a === null || b === null || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b)) return `${at}: python ${show(a)}, typescript ${show(b)}`;
  if (Array.isArray(a) && a.length !== b.length) return `${at}: python ${a.length} lang ${show(a)}, typescript ${b.length} ${show(b)}`;
  for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) {
    const d = diff(a[k], b[k], `${at}.${k}`);
    if (d) return d;
  }
  return null;
}

/** De soort fout die bij het werk hoort, anders crashte de Python-versie (dat is ook een fout). */
const KNOWN: Record<string, Any> = { GraphError: D.GraphError, TextError: D.TextError, PatchFileError: D.PatchFileError };
const VAGUE = ["the saved patch is unreadable", "not a Direk patch ("];     // daarachter staat de melding van Python zelf

function sameError(want: Any, e: Any, t: string): string | null {
  const type = KNOWN[want.type];
  if (!type) return `python crasht: ${want.type} "${want.msg}"`;
  if (!(e instanceof type)) return `python ${want.type} "${want.msg}", typescript ${e.stack ?? e}`;
  if (/NaN|Infinity/.test(t) && e.message.startsWith(VAGUE[1])) return null;           // JSON van JavaScript kent die getallen niet
  want.msg = want.msg.replace(/\bsubpatches\b/g, "modules").replace(/\bsubpatch\b/g, "module");      // (zo heten ze in de webversie)
  const vague = VAGUE.some((v) => want.msg.startsWith(v) && e.message.startsWith(v));
  return diff({ msg: vague ? null : want.msg, uid: want.uid, inner: want.inner, line: want.line, unknown: want.unknown },
    { msg: vague ? null : e.message, uid: e.uid, inner: e.innerUid, line: want.type === "TextError" ? e.line : null, unknown: e.unknown }, "fout");
}

const SHOW = Number(process.env.SHOW ?? 3), only = process.env.ONLY;
let total = 0, bad = 0;
const perOp = new Map<string, [number, number]>();
for (const path of process.argv.slice(2)) {
  const read = reader();
  let nr = 0;
  for (const line of gunzipSync(readFileSync(path)).toString("utf8").split("\n")) {
    nr++;
    const r = line && read(line);
    if (!r || (only && r.op !== only)) continue;
    const seen = perOp.get(r.op) ?? [0, 0];
    let problem: string | null;
    try {
      const got = await OPS[r.op](r);
      problem = r.err ? `python geeft een fout (${r.err.type}: ${r.err.msg}), typescript niet` : diff(r.out, got);
    } catch (e) {
      problem = r.err ? sameError(r.err, e, String(r.t)) ?? (r.post ? diff(r.post, (e as Any).post) : null) : `typescript geeft een fout: ${(e as Error).stack}`;
    }
    total++;
    seen[0]++;
    if (problem) {
      bad++;
      if (seen[1]++ < SHOW) console.log(`FAIL ${path}:${nr} ${r.op} ${r.t !== undefined ? JSON.stringify(r.t).slice(0, 300) : ""}\n     ${problem.slice(0, 900)}`);
    }
    perOp.set(r.op, seen);
  }
}
console.log([...perOp].map(([op, [n, f]]) => `${op} ${n}${f ? ` (${f} anders)` : ""}`).join(", "));
console.log(bad ? `${bad} van ${total} aanroepen verschillen` : `${total} aanroepen, nul verschillen`);
process.exitCode = bad ? 1 : 0;
