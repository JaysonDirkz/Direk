/** Firmware bijwerken uit de webpagina, de patch die daarbij bewaard blijft, en een nieuwe Daisy inrichten via USB-DFU.
 *  node pageupdate.mjs Direk.html fakedaisy.js [map voor schermafdrukken]        (met build/proef.bin en build/proefboot.bin in de pagina) */
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { Chrome } from "./chrome";

let bad = 0, checks = 0;
function check(what: string, ok: unknown, more: unknown = "") {
  checks++;
  if (!ok) { bad++; console.log(`FOUT ${what}`, more); }
}
const PATCH = { format: "direk", version: 6, samplerate: 96000, blocksize: 32, nodes: [{ id: 1, type: "knob", pos: [40, 40] }, { id: 2, type: "patcher", args: ["mix"], pos: [40, 200] }, { id: 3, type: "dac", args: [0], pos: [40, 300] }],
  wires: [[1, 0, 3, 0]], subs: { mix: { nodes: [{ id: 1, type: "slider", pos: [20, 20] }], wires: [] } } };

const START = "window.gezegd = []; new MutationObserver(() => gezegd.push(document.getElementById('status').textContent)).observe(document.getElementById('status'), { childList: true }); window.asked = []; window.confirm = (t) => { asked.push(t); return window.yes; }; window.yes = true; 0";

async function main(page: string, script: string, shots?: string) {
  const b = await Chrome.start(pathToFileURL(resolve(page)).href, readFileSync(script, "utf8")), js = b.js.bind(b), until = b.until.bind(b);
  const status = () => js<string>("document.getElementById('status').textContent"), click = (id: string) => js(`document.getElementById("${id}").click()`), seen = (id: string) => `!document.getElementById("${id}").hidden`;
  const said = (t: string) => `gezegd.some((x) => x.includes(${JSON.stringify(t)}))`, shot = async (name: string) => { if (shots) writeFileSync(`${shots}/${name}.png`, await b.shot()); };
  const same = () => js<boolean>("(async () => { const a = fake.updated, d = Uint8Array.from(atob(direk.firmware.bundle.apps[0].data), (c) => c.charCodeAt(0)), w = new Uint8Array(await new Response(new Blob([d]).stream().pipeThrough(new DecompressionStream('deflate'))).arrayBuffer()); return !!a && a.length === w.length && a.every((x, i) => x === w[i]); })()");
  try {
    await js(START);
    check("de pagina kent zijn firmware", (await js("direk.firmware.bundle.apps.map((a) => a.board + a.version + ' ' + a.size).join()")) === "proefbord2 71057,dxc-mother3 596");

    // ---- een Daisy die de browser nog niet kent: verbinden vanuit het venster ----
    const row = `[...document.querySelectorAll("#instellingen .versie")][1]`, near = "document.getElementById('connect').classList.contains('klaar')";
    await js("ready.then(() => { fake.allowed = false; fake.plug(); })");
    await click("settings");
    check("onbekende Daisy: niet verbonden, met een knop", (await js(`${row}.firstChild.textContent`)) === "no device connected:" && (await js(seen("verbinddaisy"))), await js(`${row}.textContent`));
    await shot("niet-verbonden");
    await click("verbinddaisy");
    check("de knop verbindt", (await until("direk.link.connected && direk.firmware.info")) && !(await js(seen("verbinddaisy"))) && (await js<string>(`${row}.firstChild.textContent`)).startsWith("version 1"), await js(`${row}.textContent`));
    await until("direk.session.ready");
    await click("leave");
    await until("!direk.link.connected");
    check("na Disconnect: hij zit er nog aan", (await until(near)) && (await until(`${row}.firstChild.textContent === "device found:"`)) && (await js(seen("verbinddaisy"))), await js(`${row}.textContent`));
    await click("verbinddaisy");
    await until("direk.link.connected && direk.session.ready");
    await js("fake.unplug()");
    await until("!direk.link.connected");
    check("kabel eruit: geen Daisy", await until(`${row}.firstChild.textContent === "no device connected:"`), await js(`${row}.textContent`));
    await click("settings");

    // ---- bijwerken met een patch die net veranderd is ----
    await js(`ready.then(() => { fake.prog.fill(0); fake.meta.fill(0); fake.plen = 0; direk.openText(${JSON.stringify(JSON.stringify(PATCH))}, "proef.direk"); fake.plug(); })`);
    await until("direk.session.ready");
    await click("send");
    await until("direk.session.live && !direk.session.busy");
    check("nieuwere firmware: knop", await until(seen("firmware")), await js("JSON.stringify(direk.firmware.info)"));
    const fw = `[...document.querySelectorAll("#instellingen .versie")][1]`;
    await click("settings");
    check("ook in het venster Daisy", (await js<string>(`${fw}.textContent`)).startsWith("version 1, version 2 is available") && !(await js(`${fw}.lastChild.hidden`)), await js(`${fw}.textContent`));
    await shot("firmware-knop");
    await click("settings");
    await js("document.getElementById('update').hidden = false; direk.firmware.on.changed()");
    check("eerst de pagina bijwerken", !(await js(seen("firmware"))));
    await js("document.getElementById('update').hidden = true; direk.firmware.on.changed(); yes = false");
    await click("firmware");
    check("hij vraagt het eerst", (await until("asked.length === 1")) && (await js<string>("asked[0]")).includes("Firmware 2") && !(await js("direk.firmware.busy || fake.updated")), await js("asked.join()"));
    await js("yes = true; (() => { const n = direk.cv.root.node(1); n.val = 0.25; direk.session.value(n); })(); fake.loseData = 3");
    const before = await js<string>("direk.patchText()");
    await click("firmware");
    check("met voortgang", await until(said("firmware 2: sending ")), await status());
    check("intussen geen knop", !(await js(seen("firmware"))));
    check("klaar en opnieuw begonnen", (await until("fake.version === 2 && direk.session.live", 15000)) && (await until(said("firmware 2 is on the Daisy"))), await js("gezegd.slice(-8)"));
    check("het beeld kwam goed aan, ook met verloren berichten", (await same()) && (await js("fake.loseData === 0")));
    check("de proefpatch heeft een module", before.includes('"mix"') && before.includes("slider"));
    check("de patch was eerst bewaard", (await js<number>("fake.saves")) === 1);
    check("en loopt weer", (await js("direk.patchText()")) === before && (await js("direk.cv.root.node(1).val")) === 0.25, await js("direk.patchText()"));
    check("geen knop meer", !(await js(seen("firmware"))));
    await click("settings");
    check("en het venster zegt dat het de nieuwste is", (await js<string>(`${fw}.firstChild.textContent`)) === "version 2, the latest" && (await js(`${fw}.lastChild.hidden`)), await js(`${fw}.textContent`));
    await shot("alles-nieuw");
    await click("settings");

    // ---- een andere protocolversie: de Daisy laadt zijn patch niet meer, de pagina haalt hem uit de flash ----
    await js("direk.session.saved || direk.session.save()");
    await until("direk.session.saved && !direk.session.isSaving");
    await js("fake.unplug()");
    await until("!direk.link.connected");
    // de browser opnieuw geopend, met een Daisy waar deze patch op staat, bewaard door firmware met protocol 7
    const flash = await js<string>(`(() => { const at = (fake.seq & 1) * 61440, v = new DataView(fake.flash.buffer), n = v.getUint32(at + 8, true), all = fake.flash.slice(0, 131072);
      all[at + 17] = 7;
      let c = ~0; for (const x of all.subarray(at + 16, at + 16 + n)) { c ^= x; for (let k = 0; k < 8; k++) c = c & 1 ? (c >>> 1) ^ 0xedb88320 : c >>> 1; }
      new DataView(all.buffer).setUint32(at + 12, ~c >>> 0, true);
      return Array.from(all, (x) => String.fromCharCode(x)).join(""); })()`);
    await js("direk.openText('{\"format\":\"direk\",\"version\":6,\"nodes\":[],\"wires\":[]}', 'leeg.direk')");       // (anders vraagt hij of je weg wilt)
    await js("window.vorige = true");
    await b.cmd("Page.reload");
    await until("!window.vorige && window.direk && window.fake");
    await js(START);
    await js(`ready.then(() => { fake.prog.fill(0); fake.meta.fill(0); fake.plen = 0; fake.proto = 7; const s = ${JSON.stringify(flash)}; for (let k = 0; k < s.length; k++) fake.flash[k] = s.charCodeAt(k); })`);
    await js("fake.plug()");
    check("ander protocol: uitleg en de knop", (await until(said("speaks protocol 7"))) && (await until(seen("firmware"))), await status());
    await click("firmware");
    check("bijwerken kan ook dan", await until("fake.version === 2 && direk.session.ready", 15000), await js("gezegd.slice(-8)"));
    check("dezelfde patch als voor de update", (await until(said("was saved by the previous firmware"))) && (await until("direk.session.live && !direk.session.busy")) && (await js("direk.patchText()")) === before, [before, await js("direk.patchText()"), await js("gezegd.slice(-8)")]);
    const old = await js<string>("(async () => { const o = await direk.firmware.stored(); return JSON.stringify([o.rec.file, o.settings, o.rec.patch.nodes.length]); })()");
    check("met naam en instellingen", old === '["proef.direk",{"samplerate":96000,"blocksize":32,"usb_in":0,"usb_out":0},3]', old);

    // ---- wat er mis kan gaan ----
    const back = async (more: string) => { await js("fake.unplug()"); await until("!direk.link.connected"); await js(`${more}; gezegd.length = 0; fake.plug()`); await until("direk.session.ready"); };
    await back("fake.version = 1; fake.badFlash = 1; fake.updated = null; fake.boots = 0");
    await until(seen("firmware"));
    await click("firmware");
    check("een keer een flash-fout: hij probeert het zelf nog eens", (await until("fake.boots && fake.version === 2 && direk.session.ready", 15000)) && (await same()), await js("gezegd.slice(-4)"));
    await back("fake.version = 1; fake.badFlash = 9");
    await until(seen("firmware"));
    await click("firmware");
    check("blijft het fout gaan: uitleg", (await until(said("the flash cannot be written properly"), 10000)) && (await js("fake.version")) === 1 && (await until(seen("firmware"))), await js("JSON.stringify([gezegd, asked.length, fake.version, direk.firmware.info, direk.firmware.busy, direk.session.live, direk.session.busy, direk.session.saved, direk.session.isSaving])"));
    await back("fake.badFlash = 0; fake.stuckAt = 30000");
    await until(seen("firmware"));
    await click("firmware");
    check("kabel eruit tijdens het sturen: er is niets veranderd", (await until(said("The Daisy keeps running the old one"), 10000)) && !(await js("direk.firmware.busy")), await js("gezegd.slice(-4)"));
    await js("fake.plug()");
    check("en daarna kan het weer", (await until("direk.session.ready")) && (await until(seen("firmware"))));
    await back("fake.board = 'anders'");
    await until("direk.firmware.info");
    check("firmware voor een ander bord: geen knop", !(await js(seen("firmware"))));
    await back("fake.canUpdate = false; fake.board = 'proefbord'");
    await until("direk.firmware.refused");
    check("firmware van voor de updates: geen knop en geen foutmelding", !(await js(seen("firmware"))) && !(await js(said("error from the device"))), await js("gezegd"));

    // ---- een nieuwe Daisy ----
    await click("settings");
    await click("nieuwedaisy");
    check("het venster voor een nieuwe Daisy", await js(seen("inrichten")));
    const which = "document.querySelector('#inrichten select')";
    check("met het bord van de patch gekozen", (await js(`${which}.selectedOptions[0].textContent`)) === "DXC Mother, firmware 3", await js(`${which}.selectedOptions[0].textContent`));
    await js(`${which}.value = "0"`);
    await shot("inrichten");
    const text = "document.getElementById('inrichten').textContent", inside = async (what: string, at: string, src: string) => js<boolean>(`(async () => { const w = new Uint8Array(await new Response(new Blob([Uint8Array.from(atob(direk.firmware.bundle.${src}), (c) => c.charCodeAt(0))]).stream().pipeThrough(new DecompressionStream('deflate'))).arrayBuffer()); return w.length > 1000 && dfu.started === ${at} && !dfu.opened && dfu.bytes(${at}, w.length).every((x, i) => x === w[i]); })()`);
    await click("zoekdfu");
    check("niets gekozen: er gebeurt niets", !(await js(`${text}.includes('failed') || document.getElementById('zoekdfu').disabled`)));
    await js("dfu = new FakeDfu(true); 0");
    await click("zoekdfu");
    check("eerst de bootloader", (await until(`${text}.includes('The bootloader is installed')`, 10000)) && (await inside("boot", "0x08000000", "bootloader")), await js(text));
    await js("dfu = new FakeDfu(false); 0");
    await click("zoekdfu");
    check("dan de firmware", (await until(`${text}.includes('Done: the firmware is installed')`, 15000)) && (await inside("app", "0x90040000", "apps[0].data")), await js(text));
    check("de bewaarde patches blijven staan", await js("![...dfu.mem.keys()].some((a) => a < 0x90040000)"));
    await js("dfu = new FakeDfu(false); dfu.failAt = 0x90040000 + 5000; 0");
    await click("zoekdfu");
    check("een schrijffout wordt gemeld", await until(`${text}.includes('writing failed')`, 10000), await js(text));
    check("geen fouten in de pagina", !b.errors.length, b.errors);
  } finally { await b.stop(); }
}
main(process.argv[2], process.argv[3], process.argv[4]).then(() => { console.log(bad ? `${bad} van ${checks} controles mislukt` : `${checks} controles goed`); process.exit(bad ? 1 : 0); }, (e) => { console.log("FOUT", e.stack); process.exit(1); });
