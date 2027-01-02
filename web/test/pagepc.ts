/** De patch op de computer zelf laten spelen: de echte kern als WebAssembly in de echte pagina, zonder Daisy. Luistert naar wat er uit komt.
 *  node pagepc.mjs Direk.html fakedaisy.js [map voor schermafdrukken]        (gebouwd met --pc) */
import { readFileSync, writeFileSync } from "node:fs";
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

/** audio.in 0 naar buiten; midi.note speelt een toon op kanaal 1, en elke noot gaat naar midi.noteout op kanaal 2. */
const IN = { format: "direk", version: 7, nodes: [{ id: 1, type: "audio.in", args: [0], pos: [40, 40] }, { id: 2, type: "audio.out", args: [0], pos: [40, 200] }], wires: [[1, 0, 2, 0]] };
const MIDI = { format: "direk", version: 7, nodes: [
  { id: 1, type: "midi.note", args: [1], pos: [40, 40] }, { id: 2, type: "midi.noteout", args: [2], pos: [300, 200] }, { id: 3, type: "mtof", pos: [40, 140] }, { id: 4, type: "dsy.osc", args: [null, 0.5], pos: [40, 240] },
  { id: 5, type: "audio.out", args: [0], pos: [40, 340] }],
wires: [[1, 1, 3, 0], [3, 0, 4, 0], [4, 0, 5, 0], [1, 1, 2, 0], [1, 0, 2, 1]] };
/** Nagemaakte MIDI-poorten; midiSent is wat eruit ging. */
const FAKE = `window.midiSent = []; window.midiAsked = []; window.midiPort = { id: "in1", name: "Toetsen", onmidimessage: null };
  navigator.requestMIDIAccess = async (o) => { midiAsked.push(!!o.sysex); return { inputs: new Map([["in1", midiPort]]), outputs: new Map(["a", "b"].map((id) => [id, { id, name: "Uit " + id, send: (d) => midiSent.push(id + ":" + [...d]) }])), onstatechange: null }; };
  window.midiIn = (...d) => midiPort.onmidimessage?.({ data: Uint8Array.from(d) });`;

async function main(page: string, script: string, shots?: string) {
  const b = await Chrome.start(pathToFileURL(resolve(page)).href, FAKE + readFileSync(script, "utf8"), undefined, true, ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--disable-audio-output"]), js = b.js.bind(b), until = (what: string, ms = 15000) => b.until(what, ms);
  const status = () => js<string>("document.getElementById('status').textContent"), seen = (id: string) => js<boolean>(`!document.getElementById("${id}").hidden`);
  const open = (text: string, name: string) => js(`direk.openText(${JSON.stringify(text)}, ${JSON.stringify(name)})`);
  const at = (id: string) => js<[number, number]>(`(() => { const r = document.getElementById("${id}").getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`);
  const click = async (x: number, y: number) => { await b.mouse("Pressed", x, y); await b.mouse("Released", x, y); };      // echt: anders mag er geen geluid
  /** Piek, en toonhoogte (nuldoorgangen), van wat er links uit kwam in de laatste 0,17 s. */
  const hear = async () => {
    await until("!direk.session.busy && direk.pc.node && direk.pc.ctx.sampleRate === (direk.session.settings.samplerate ?? 48000)");
    await js("(() => { const { ctx, node } = direk.pc; if (window.aan === node) return; window.aan = node; window.oor = ctx.createAnalyser(); oor.fftSize = 8192; const s = ctx.createChannelSplitter(2); node.connect(s); s.connect(oor, 0); })()");
    await js("window.begin = direk.pc.ctx.currentTime");   // een geluidskaart heeft soms even nodig
    await until("direk.pc.ctx.currentTime > begin + 0.1 + 8192 / direk.pc.ctx.sampleRate", 10000);
    return js<[number, number]>(`(() => { const a = window.oor, v = new Float32Array(8192); a.getFloatTimeDomainData(v); let up = 0; for (let i = 1; i < v.length; i++) up += v[i - 1] < 0 && v[i] >= 0;
      return [Math.max(...v.map(Math.abs)), (up * direk.pc.ctx.sampleRate) / v.length]; })()`);
  };
  const connect = async () => {
    await click(...(await at("connect")));
    await click(...(await js<[number, number]>(`(() => { const r = document.querySelector('#menu [data-what="target:pc"]').getBoundingClientRect(); return [r.x + 20, r.y + r.height / 2]; })()`)));
    return until("direk.session.live", 10000);
  };
  try {
    await click(...(await at("connect")));
    check("Connect: een lijst van targets", (await js("[...document.querySelectorAll('#menu button')].map((b) => b.textContent + (b.disabled ? ' uit' : '')).join()")) === "DaisyUSB,In appno hardware needed", await js("document.getElementById('menu').textContent"));
    await click(...(await at("connect")));
    await open(JSON.stringify(SINE), "toon.direk");
    check("een klik en hij speelt", await connect(), await status());
    check("de balk zegt het", (await js("document.getElementById('aan').textContent")) === "In app" && !(await seen("connect")), await status());
    check("de samplerate van de patch: 96 kHz", await until("direk.pc.ctx?.sampleRate === 96000 && direk.pc.node"), await js("direk.pc.ctx?.sampleRate"));
    let [peak, hz] = await hear();
    check("een toon van 440 Hz, half volume", Math.abs(peak - 0.25) < 0.01 && Math.abs(hz - 440) < 8, [peak, hz]);

    // ---- live ----
    const knob = await js<[number, number]>("(() => { const v = direk.view, [x, y, w, h] = direk.partInfo(direk.scene.boxes.find((b) => b.uid === 1)).at; return [(x + w / 2) * v.z + v.x, (y + h / 2) * v.z + v.y + 34]; })()");
    await b.mouse("Pressed", ...knob);
    for (let k = 1; k <= 20; k++) await b.mouse("Moved", knob[0], knob[1] + 20 * k);
    await b.mouse("Released", knob[0], knob[1] + 400);
    [peak] = await hear();
    check("knop dicht: stil", peak < 0.001, [peak, await js("direk.cv.root.nodes.get(1).val")]);

    // ---- een andere samplerate terwijl hij speelt: de stand van de knop blijft ----
    await js("direk.session.set({ samplerate: 32000 })");
    check("naar 32 kHz", await until("direk.pc.ctx?.sampleRate === 32000 && direk.pc.node && !direk.session.busy"));
    [peak] = await hear();
    check("de kern ging verder waar hij was", peak < 0.001, peak);

    // ---- een ander bestand speelt meteen, niets om te bewaren ----
    await open(JSON.stringify({ ...SINE, nodes: SINE.nodes.map((n) => (n.id === 2 ? { ...n, args: [880, 0.5] } : n)) }), "hoger.direk");
    check("ander bestand speelt meteen", await until("direk.session.live"), await status());
    [peak, hz] = await hear();
    check("880 Hz", Math.abs(peak - 0.25) < 0.01 && Math.abs(hz - 880) < 12, [peak, hz]);
    check("niets te bewaren op de computer", await js("direk.session.saved && !direk.session.waiting"));

    // ---- verbreken en weer verbinden ----
    await js("window.oudectx = direk.pc.ctx");
    await click(...(await at("leave")));
    check("verbreken: het geluid stopt", await until("oudectx.state === 'closed' && !direk.link.connected && !direk.pc"), await status());
    check("de knop is terug", await seen("connect"));
    check("opnieuw verbinden", await connect(), await status());
    [peak, hz] = await hear();
    check("en hij speelt weer", Math.abs(peak - 0.25) < 0.01 && Math.abs(hz - 880) < 12, [peak, hz]);
    // ---- audio-ingang en MIDI: pas vragen als de patch ze gebruikt ----
    check("nog niets gevraagd", (await js("midiAsked.length")) === 0 && !(await js("!!direk.pc.mic")));
    await open(JSON.stringify(IN), "ingang.direk");
    check("audio.in: de ingang staat aan", await until("direk.pc.mic"), await status());
    let most = 0;                                      // (de nagemaakte microfoon piept elke seconde even)
    for (let k = 0; k < 8 && most < 0.01; k++) most = Math.max(most, (await hear())[0]);
    check("en is te horen", most > 0.01, most);
    await open(JSON.stringify(MIDI), "midi.direk");
    check("midi.note: MIDI staat aan, zonder sysex", (await until("midiPort.onmidimessage")) && (await js("midiAsked.join()")) === "false", await js("midiAsked.join()"));
    await until("direk.session.live && !direk.session.busy");
    await new Promise((r) => setTimeout(r, 300));        // (bij het laden stuurt noteout een keer zijn beginstand)
    await js("midiSent.length = 0, midiIn(0x90, 81, 100)");
    [peak, hz] = await hear();
    check("noot 81 klinkt als 880 Hz", Math.abs(hz - 880) < 15, [peak, hz]);
    check("en gaat naar alle MIDI-uitgangen", (await js("midiSent.join(' ')")) === "a:145,81,127 b:145,81,127", await js("midiSent.join(' ')"));
    await click(...(await at("settings")));
    const row = (label: string) => `[...document.querySelectorAll("#instellingen label")].find((l) => l.textContent.startsWith("${label}"))`;
    check("apparaten te kiezen", await until(`!${row("MIDI out")}.hidden && ${row("MIDI out")}.textContent === "MIDI outallnoneUit aUit b" && ${row("Audio in")}.querySelectorAll("option").length > 2`), await js(`${row("MIDI out")}.textContent + ${row("Audio in")}.textContent`));
    await js(`(() => { const s = ${row("MIDI out")}.querySelector("select"); s.value = "b"; s.onchange(); midiSent.length = 0; midiIn(0x80, 81, 0); midiIn(0x90, 69, 1); })()`);
    [, hz] = await hear();
    check("alleen naar de gekozen uitgang", /^b:\S+ b:\S+$/.test(await js("midiSent.join(' ')")) && Math.abs(hz - 440) < 10, [await js("midiSent.join(' ')"), hz]);
    // ---- het geluid valt stil (een geluidskaart die weg is of blijft hangen) ----
    await until("direk.session.live && !direk.session.busy");
    await js("window.was = direk.pc.ctx, was.suspend()");
    check("gepauzeerd: hij hervat", await until("was.state === 'running' && direk.pc.ctx === was"), await js("was.state"));
    await js("was.resume = async () => {}, was.suspend()");
    check("hervatten helpt niet: verder op een nieuwe audiodraad, met dezelfde kern", (await until("direk.pc.ctx !== was && direk.pc.ctx?.state === 'running' && direk.session.live", 15000)), await status());
    [, hz] = await hear();
    check("en de noot klinkt nog", Math.abs(hz - 440) < 10, hz);
    await js("window.was = direk.pc.ctx, was.resume = async () => {}, direk.pc.node.port.postMessage = () => {}, was.suspend()");
    check("ook de audiodraad zelf hangt: opnieuw verbinden, en de patch speelt", (await until("direk.pc && direk.pc.ctx !== was && direk.pc.ctx?.state === 'running' && direk.session.live && !direk.session.busy", 15000)), await status());
    await js(`(() => { const s = (r, k) => { r.selectedIndex = k % r.options.length; r.onchange(); }, r = ${row("Audio out")}.querySelector("select"); for (let k = 0; k < 9; k++) setTimeout(s, 7 * k, r, k); })()`);
    await new Promise((r) => setTimeout(r, 1000));
    await js("window.toen = direk.pc.ctx.currentTime");
    check("snel van uitgang wisselen: het geluid loopt door", await until("direk.pc.ctx.currentTime > toen + 0.3"), await status());

    // ---- wisselen zonder eerst te verbreken ----
    const menu = async (from: string, what: string) => {
      await click(...(await at(from)));
      await click(...(await js<[number, number]>(`(() => { const r = document.querySelector('#menu [data-what="target:${what}"]').getBoundingClientRect(); return [r.x + 20, r.y + r.height / 2]; })()`)));
    };
    const board = (v: string) => js(`(() => { const s = ${row("Choose target")}.querySelector("select"); s.value = "${v}"; s.onchange(); })()`), shown = () => js<string>("document.getElementById('aan').textContent");
    await js("fake.plugged = true");
    await menu("aan", "daisy");
    check("van de computer naar de Daisy", (await until("direk.link.connected && !direk.pc && direk.session.ready")) && (await until("document.getElementById('aan').textContent === 'DXC Mother'")), [await shown(), await status()]);
    check("de patch op het scherm blijft", (await js("direk.cv.root.nodes.size")) === 5);
    await click(...(await at("aan")));
    check("het menu zegt waar je bent", (await js<string>("document.getElementById('menu').textContent")).startsWith("Daisyconnected"), await js("document.getElementById('menu').textContent"));
    await click(...(await at("aan")));
    await menu("aan", "pc");
    check("en weer terug: de patch speelt meteen", (await until("direk.pc && direk.session.live && !direk.session.busy")) && (await shown()) === "In app", [await shown(), await status()]);
    await js("document.getElementById('settings').click()");
    const rows = () => js<string>("[...document.querySelectorAll('#instellingen label, #instellingen h3, #instellingen > button')].filter((e) => e.offsetParent).map((e) => e.firstChild.textContent).join()");
    check("in de app: niets wat alleen over een bord gaat", (await rows()) === "This patch,Choose target,Sample rate,Block size,Values per second,Cpu per box,In the app,Audio in,Audio out,MIDI in,MIDI out,Versions,App", await rows());
    await board("seed");
    check("een Daisy-bord kiezen: de Daisy die eraan zit neemt het over", await until("direk.link.connected && !direk.pc && direk.session.ready"), await status());
    await until("direk.session.live || direk.session.ready");
    check("met alle instellingen, en In app in de lijst", (await rows()).startsWith("This patch,Choose target,Sample rate,Block size,USB audio") && (await js<string>(`${row("Choose target")}.textContent`)).includes("In app"), await rows());
    const here = await js<string>("localStorage.getItem('direk.bord')"), other = here === "seed" ? "dxc-mother" : "seed";
    await board(other);
    check("een ander bord dan de Daisy: die gaat los, en de patch is voor dat bord", (await until("!direk.link.connected")) && (await until(`localStorage.getItem('direk.bord') === '${other}'`)), await status());
    await new Promise((r) => setTimeout(r, 2500));      // (elke 2 s kijkt hij of er een Daisy is)
    check("en blijft los", !(await js("direk.link.connected")), await status());
    await board("pc");
    check("In app kiezen: hij speelt, zonder Connect", (await until("direk.pc && direk.session.live && !direk.session.busy")) && (await shown()) === "In app", await status());

    // ---- het bord in het bestand ----
    const own = async () => (JSON.parse(await js<string>("direk.patchText()")) as { board: string }).board, star = () => js<boolean>("document.getElementById('path').textContent.endsWith('*')");
    await open(JSON.stringify({ ...SINE, board: "dxc-mother" }), "mother.direk");
    check("een patch voor een Daisy speelt in de app, en houdt zijn bord", (await until("direk.pc && direk.session.live && !direk.session.busy")) && (await own()) === "dxc-mother" && !(await star()), [await own(), await status()]);
    const onBoard = (v: string) => `!direk.pc && direk.patchText().includes('"board": "${v}"')`;      // (de verbinding is net iets eerder weg dan het oude bord)
    await js("fake.plugged = false");
    await board("seed");
    check("een ander bord kiezen verandert hem wel", (await until(onBoard("seed"))) && (await star()), [await own(), await status()]);
    await board("pc");
    check("In app kiezen niet", (await until("direk.pc && direk.session.live && !direk.session.busy")) && (await own()) === "seed", [await own(), await status()]);
    await board("dxc-mother");
    check("terug naar zijn eigen bord: niets om op te slaan", (await until(onBoard("dxc-mother"))) && !(await star()), [await own(), await status()]);
    await board("pc");
    check("nog niets om op te slaan", (await until("direk.pc && direk.session.live && !direk.session.busy")) && !(await star()), await status());
    await js("direk.choose('file_new')");
    check("een nieuwe patch in de app is voor de app", (await until("direk.cv.root.nodes.size === 0")) && (await own()) === "pc", await own());

    // ---- de volgende keer ----
    await js("onbeforeunload = null, direk.cv.edited, window.oud = 1, direk.openText('{\"format\": \"direk\", \"version\": 7, \"nodes\": [], \"wires\": []}', 'leeg.direk')");
    await until("direk.session.live && !direk.session.busy");
    await js("setTimeout(() => location.reload())");
    await until("!window.oud && window.direk");
    await js("fake.plugged = true");
    await new Promise((r) => setTimeout(r, 2500));
    check("opnieuw geopend: wacht op een klik, en pakt de Daisy niet", !(await js("direk.link.connected")), await status());
    await click(700, 500);
    check("de eerste klik is genoeg", await until("direk.pc && direk.session.ready"), await status());
    await open(JSON.stringify({ ...SINE, board: "dxc-mother" }), "toon.direk");
    await until("direk.session.live");
    [peak, hz] = await hear();
    check("en een geopende patch klinkt", Math.abs(peak - 0.25) < 0.01 && Math.abs(hz - 440) < 8, [peak, hz]);
    await click(...(await at("leave")));
    await until("!direk.link.connected");
    await open(JSON.stringify(SINE), "toon.direk");
    await new Promise((r) => setTimeout(r, 2500));
    check("na Disconnect blijft het stil", !(await js("direk.pc || direk.link.connected")), await status());
    if (shots) writeFileSync(`${shots}/pc.png`, await b.shot());
    check("geen fouten in de pagina", b.errors.length === 0, b.errors[0]);
  } finally { await b.stop(); }
}
await main(process.argv[2], process.argv[3], process.argv[4]);
console.log(bad ? `${bad} van ${checks} fout` : `${checks} controles goed`);
process.exit(bad ? 1 : 0);
