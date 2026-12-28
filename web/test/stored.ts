/** De bewaarde patch uit een flash die de C++-kern schreef (test/stored_case.py): zoals na nieuwe firmware met een ander protocol.  node stored.mjs flash.json */
import { readFileSync } from "node:fs";
import { CMD, cobsDecode, crc32, EVT, Graph, SPEC, viewOf } from "../src/core";
import { Firmware } from "../src/firmware";

const { flash: hex, patch } = JSON.parse(readFileSync(process.argv[2], "utf8")), raw = Uint8Array.from(Buffer.from(hex, "hex")), flash = new Uint8Array(256 * 1024).fill(255), v = viewOf(flash);
const u32 = (x: number) => [x & 255, (x >> 8) & 255, (x >> 16) & 255, x >>> 24];
const fw: Firmware = new Firmware({ apps: [] }, async (frames) => {
  for (const f of frames) {
    const m = cobsDecode([...f.slice(0, -1)])!, p = m.slice(1, -1);
    if (m[0] !== CMD.UPDATE) throw new Error("ander bericht");
    const at = p[0] ? viewOf(p).getUint32(1, true) : 0;
    fw.frame(EVT.UPDATE, Uint8Array.from(p[0] ? [4, ...u32(at), ...flash.subarray(at, at + p[5])] : [0, ...u32(1), ...u32(8192), ...u32(flash.length), 120]));
  }
}, { changed() {}, status() {} });
const read = async () => { fw.opened(); return fw.stored(); };
const fail = (t: string, more: unknown = "") => { console.log("FOUT", t, more); process.exit(1); };
// Het harnas heeft sectoren van 256 bytes, een Daisy van 4 kB: daar begint het tweede vak dus iets verderop.
const at = [...raw.keys()].filter((k) => k % 256 === 0 && viewOf(raw).getUint32(k, true) === 0x3246474e);
if (at.length !== 2 || at[0]) fail("geen twee vakken", at);
flash.set(raw.subarray(0, at[1]));
flash.set(raw.subarray(at[1]), 61440);
if (await read()) fail("een patch van deze protocolversie is niet kwijt");
// alsof een vorige versie hem schreef: alleen het versienummer in beide beelden anders, met een kloppende CRC
for (const k of [0, 61440]) {
  const n = v.getUint32(k + 8, true);
  if (flash[k + 16] !== 0xb9 || flash[k + 17] !== SPEC.protocol_version) fail("onverwachte kop");
  flash[k + 17]--;
  v.setUint32(k + 12, crc32(flash.subarray(k + 16, k + 16 + n)), true);
}
const got = await read(), text = (g: Graph) => JSON.stringify(g.toDict());
if (!got || got.rec.file !== "kern.direk" || text(Graph.fromDict(got.rec.patch)) !== text(Graph.fromDict(patch))) fail("andere patch", JSON.stringify(got));
if (got!.settings.samplerate !== 32000 || got!.settings.blocksize !== 16) fail("andere instellingen", got!.settings);
console.log("gelijk, uit het nieuwste van twee vakken");
