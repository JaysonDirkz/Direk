/** De patch op de computer zelf laten spelen: de echte kern als WebAssembly in de echte pagina, zonder Daisy. Luistert naar wat er uit komt.
 *  node pagepc.mjs Direk.html [map voor schermafdrukken]        (gebouwd met --pc) */
import { writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { Chrome } from "./chrome";

let bad = 0, checks = 0;
function check(what: string, ok: unknown, more: unknown = "") {
  checks++;
  if (!ok) { bad++; console.log(`FOUT ${what}`, more); }
}
const SINE = { format: "direk", version: 7, samplerate: 96000, blocksize: 32, nodes: [
  { id: 1, type: "knob", args: [0, 1], pos: [40, 40], val: 0.5 }, { id: 2, type: "dsy.osc", args: [440, 0.5], pos: [200, 40] }, { id: 3, type: "*", pos: [200, 200] }, { id: 4, type: "audio.out", args: [0], pos: [200, 300] }],
wires: [[2, 0, 3, 0], [1, 0, 3, 1], [3, 0, 4, 0]] };

async function main(page: string, shots?: string) {
  const b = await Chrome.start(pathToFileURL(resolve(page)).href), js = b.js.bind(b), until = b.until.bind(b);
  const status = () => js<string>("document.getElementById('status').textContent"), seen = (id: string) => js<boolean>(`!document.getElementById("${id}").hidden`);
  const open = (text: string, name: string) => js(`direk.openText(${JSON.stringify(text)}, ${JSON.stringify(name)})`);
  const at = (id: string) => js<[number, number]>(`(() => { const r = document.getElementById("${id}").getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`);
  const click = async (x: number, y: number) => { await b.mouse("Pressed", x, y); await b.mouse("Released", x, y); };      // echt: anders mag er geen geluid
  /** Piek, en toonhoogte (nuldoorgangen), van wat er links uit kwam in de laatste 0,17 s. */
  const hear = async () => {
    await new Promise((r) => setTimeout(r, 400));
    return js<[number, number]>(`(() => { const a = window.oor, v = new Float32Array(8192); a.getFloatTimeDomainData(v); let up = 0; for (let i = 1; i < v.length; i++) up += v[i - 1] < 0 && v[i] >= 0;
      return [Math.max(...v.map(Math.abs)), (up * 48000) / v.length]; })()`);
  };
  const connect = async () => {
    await click(...(await at("pc")));
    const ok = await until("direk.session.live", 10000);
    await js("(() => { const { ctx, node } = direk.pc; window.oor = ctx.createAnalyser(); oor.fftSize = 8192; const s = ctx.createChannelSplitter(2); node.connect(s); s.connect(oor, 0); })()");
    return ok;
  };
  try {
    check("knop Deze computer", await seen("pc"));
    await open(JSON.stringify(SINE), "toon.direk");
    check("een klik en hij speelt", await connect(), await status());
    check("de balk zegt het", (await js("document.getElementById('aan').textContent")) === "Speelt op deze computer" && !(await seen("pc")) && !(await seen("connect")), await status());
    check("48 kHz, wat de patch ook zegt", await js("direk.session.can.rates.join() === '48000' && direk.pc.ctx.sampleRate === 48000"));
    let [peak, hz] = await hear();
    check("een toon van 440 Hz, half volume", Math.abs(peak - 0.25) < 0.01 && Math.abs(hz - 440) < 8, [peak, hz]);

    // ---- live ----
    const knob = await js<[number, number]>("(() => { const v = direk.view, [x, y, w, h] = direk.partInfo(direk.scene.boxes.find((b) => b.uid === 1)).at; return [(x + w / 2) * v.z + v.x, (y + h / 2) * v.z + v.y + 34]; })()");
    await b.mouse("Pressed", ...knob);
    for (let k = 1; k <= 20; k++) await b.mouse("Moved", knob[0], knob[1] + 20 * k);
    await b.mouse("Released", knob[0], knob[1] + 400);
    [peak] = await hear();
    check("knop dicht: stil", peak < 0.001, [peak, await js("direk.cv.root.nodes.get(1).val")]);

    // ---- een ander bestand speelt meteen, niets om te bewaren ----
    await open(JSON.stringify({ ...SINE, nodes: SINE.nodes.map((n) => (n.id === 2 ? { ...n, args: [880, 0.5] } : n)) }), "hoger.direk");
    check("ander bestand speelt meteen", await until("direk.session.live"), await status());
    [peak, hz] = await hear();
    check("880 Hz", Math.abs(peak - 0.25) < 0.01 && Math.abs(hz - 880) < 12, [peak, hz]);
    check("niets te bewaren op de computer", await js("direk.session.saved && !direk.session.waiting"));
    if (shots) writeFileSync(`${shots}/pc.png`, await b.shot());

    // ---- verbreken en weer verbinden ----
    await js("window.oudectx = direk.pc.ctx");
    await click(...(await at("leave")));
    check("verbreken: het geluid stopt", await until("oudectx.state === 'closed' && !direk.link.connected && !direk.pc"), await status());
    check("de knop is terug", await seen("pc"));
    check("opnieuw verbinden", await connect(), await status());
    [peak, hz] = await hear();
    check("en hij speelt weer", Math.abs(peak - 0.25) < 0.01 && Math.abs(hz - 880) < 12, [peak, hz]);
    check("geen fouten in de pagina", b.errors.length === 0, b.errors[0]);
  } finally { await b.stop(); }
}
await main(process.argv[2], process.argv[3]);
console.log(bad ? `${bad} van ${checks} fout` : `${checks} controles goed`);
process.exit(bad ? 1 : 0);
