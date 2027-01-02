/** De webpagina en de Daisy: bewaren, instellingen, opnieuw verbinden, de balk onderin, rekentijd per box, MIDI-learn, meldingen en hulp.
 *  node pagedaisy.mjs Direk.html fakedaisy.js [map voor schermafdrukken] */
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { Chrome } from "./chrome";

let bad = 0, checks = 0;
function check(what: string, ok: boolean, more: unknown = "") {
  checks++;
  if (!ok && ++bad <= 30) console.log(`FOUT ${what}`, more);
}
const PATCH = { format: "direk", version: 6, nodes: [
  { id: 1, type: "knob", pos: [40, 40] }, { id: 2, type: "*", args: [0.5], pos: [40, 200] }, { id: 3, type: "dac", args: [0], pos: [40, 300] }, { id: 4, type: "knobs", args: [1, 2], pos: [240, 40] },
  { id: 5, type: "midi.cc", args: [1, 7], pos: [500, 40] }, { id: 6, type: "meter", pos: [500, 140] }, { id: 7, type: "toggle", pos: [700, 40] }, { id: 8, type: "patcher", args: ["mix"], pos: [700, 200] }],
  wires: [[1, 0, 2, 0], [2, 0, 3, 0], [5, 0, 6, 0]], subs: { mix: { nodes: [{ id: 1, type: "slider", pos: [20, 20] }, { id: 2, type: "num", pos: [120, 24] }], wires: [] } } };

async function main(page: string, script: string, shots?: string) {
  const b = await Chrome.start(pathToFileURL(resolve(page)).href, readFileSync(script, "utf8")), js = b.js.bind(b), until = b.until.bind(b), status = () => js<string>("document.getElementById('status').textContent");
  const shot = async (name: string) => { if (shots) writeFileSync(`${shots}/${name}.png`, await b.shot()); };
  const click = (id: string) => js(`document.getElementById("${id}").click()`), key = async (k: string, modifiers = 0, code = /^[a-z]$/i.test(k) ? `Key${k.toUpperCase()}` : k) => { for (const type of ["keyDown", "keyUp"]) await b.cmd("Input.dispatchKeyEvent", { type, key: k, code, modifiers }); };
  const foot = () => js<string>("document.getElementById('onder').textContent"), stored = () => js<string>("document.getElementById('onder').lastChild.textContent"), idle = () => until("!direk.session.busy && !direk.session.dirty");
  /** Een keuze in het venster Daisy, op de tekst van zijn label. */
  const connect = () => js(`(() => { const e = (id) => document.getElementById(id), open = !e("instellingen").hidden; e("connect").click(); document.querySelector('#menu [data-what="target:daisy"]').click(); if (open) e("settings").click(); })()`);      // (het menu sluit het venster)
  const set = (label: string, v: string | boolean) => js(`(() => { const i = [...document.querySelectorAll("#instellingen label")].find((l) => l.textContent.startsWith(${JSON.stringify(label)})).lastChild; ${typeof v === "boolean" ? `i.checked = ${v}` : `i.value = ${JSON.stringify(v)}`}; i.dispatchEvent(new Event("change")); })()`);
  const get = (label: string) => js<string>(`[...document.querySelectorAll("#instellingen label")].find((l) => l.textContent.startsWith(${JSON.stringify(label)})).lastChild.value`);
  const turn = (v: number) => js(`(() => { const n = direk.cv.root.node(1); n.val = ${v}; direk.session.value(n); })()`), soon = () => js("direk.session.saveAt = 0.001");
  const live = (n: number) => until(`fake.opens === ${n} && direk.session.live && !direk.session.busy`);
  try {
    // ---- instellingen zonder Daisy ----
    const bars = () => js<string>("[...document.querySelectorAll('#onder canvas')].map((c) => c.width / 7).join()"), star = () => js<boolean>("document.getElementById('path').textContent.endsWith('*')");
    const field = (label: string) => `[...document.querySelectorAll("#instellingen label")].find((l) => l.textContent.startsWith("${label}")).lastChild`, options = (label: string) => js<string>(`[...${field(label)}.options].map((o) => o.value).join()`);
    await click("settings");
    check("de eerste keer: een Daisy Seed", (await get("Choose target")) === "seed" && (await options("Choose target")) === "dxc-mother,seed,pc" && (await bars()) === "2,2", [await get("Choose target"), await bars()]);
    check("Seed: wat hij kan, uit zijn beschrijving", (await options("Sample rate")) === "16000,32000,48000,96000" && (await options("Block size")).startsWith("8,") && (await options("Block size")).endsWith(",128") && (await options("USB audio")).includes("4 4"), [await options("Sample rate"), await options("Block size"), await options("USB audio")]);
    await shot("bord-seed");
    await set("Choose target", "dxc-mother");
    check("een ander bord kiezen", (await bars()) === "10,10" && (await options("Sample rate")) === "16000,32000,48000,96000" && (await js<string>("direk.patchText()")).startsWith('{"format": "direk", "version": 7, "board": "dxc-mother", '), await js("direk.patchText()"));
    check("in een lege patch is dat niets om op te slaan", !(await star()));

    // ---- het bord in het bestand, zonder Daisy ----
    const file = (board: string | undefined, nodes: object[]) => js(`direk.openText(${JSON.stringify(JSON.stringify({ format: "direk", version: 7, board, nodes, wires: [] }))}, "bord.direk")`);
    const pin = { id: 1, type: "digital.in", args: [13, 1], pos: [40, 40] }, far = { id: 2, type: "audio.in", args: [4], pos: [40, 140] }, faults = () => js<string>("[...direk.view.hand.bad].join()");
    await file("seed", [pin, far]);
    check("openen kiest het bord van de patch", (await get("Choose target")) === "seed" && (await bars()) === "2,2" && !(await star()), [await get("Choose target"), await status()]);
    check("bezette pin: een fout bij de box, met de reden", (await until("document.getElementById('status').textContent.includes('not free on Daisy Seed: used for MIDI')")) && (await faults()) === "1", [await status(), await faults()]);
    await shot("bord-fout");
    await set("Choose target", "dxc-mother");
    check("op een ander bord is die pin vrij", (await until("document.getElementById('status').textContent === 'the patch is valid again'")) && (await faults()) === "" && (await star()), await status());
    await set("Choose target", "seed");
    check("terug naar het bord van het bestand: niets om op te slaan", !(await star()));
    check("er verdwijnt niets", (await js<string>("direk.patchText()")).includes('"audio.in", "args": [4]') && (await js<number>("direk.cv.root.nodes.size")) === 2);
    await file("bestaat-niet", [far]);
    check("een bord dat Direk niet kent: het gekozen bord blijft", (await get("Choose target")) === "seed" && (await status()).includes('the board "bestaat-niet"'), await status());
    await file(undefined, [far]);
    check("een patch zonder bord ook", (await get("Choose target")) === "seed" && !(await star()), await status());
    await js("direk.choose('file_new')");
    check("nieuwe patch: hetzelfde bord", (await until("direk.cv.root.nodes.size === 0")) && (await get("Choose target")) === "seed");
    await set("Choose target", "dxc-mother");
    check("het laatst gebruikte bord wordt onthouden", (await js("localStorage.getItem('direk.bord')")) === "dxc-mother");
    await set("Sample rate", "96000");
    await set("USB audio", "4 4");
    check("instellingen zonder Daisy komen in de patch", /"samplerate": 96000, "usb_in": 4, "usb_out": 4/.test(await js("direk.patchText()")), (await js<string>("direk.patchText()")).slice(0, 200));
    await set("Sample rate", "48000");
    await set("USB audio", "0 0");
    check("gewone instellingen staan niet in het bestand", !/samplerate|usb/.test(await js("direk.patchText()")));
    await click("settings");

    // ---- naar de Daisy, en vanzelf bewaren ----
    await js(`ready.then(() => { fake.prog.fill(0); fake.meta.fill(0); fake.plen = 0; direk.openText(${JSON.stringify(JSON.stringify(PATCH))}, "proef.direk"); fake.plug(); })`);
    check("verbonden", await until("direk.session.ready"), await status());
    await click("send");
    check("live", await live(1), await status());
    check("nog niet bewaard", (await stored()) === "not saved yet" && (await js<number>("fake.saves")) === 0, await foot());
    check("over ongeveer 10 seconden", await js("(() => { const s = direk.session.saveAt - performance.now() / 1000; return s > 8 && s <= 10; })()"));
    await soon();
    check("bewaard", (await until("fake.saves === 1")) && (await until("document.getElementById('onder').lastChild.textContent === 'saved'")), await foot());
    const before = await js<string>("direk.patchText()");
    await js("fake.commands.length = 0");
    await turn(0.25);
    check("een knop draaien is iets om te bewaren", (await stored()) === "not saved yet");
    await idle();
    await soon();
    await until("fake.saves === 2");
    const meta = await js<number>("fake.commands.filter((c) => c === fake.CMD.META_WRITE).length");
    check("alleen veranderde stukken van de beschrijving", meta < 40, await js("fake.commands.join()"));
    await until("direk.session.saved && !direk.session.isSaving");

    // ---- uit en weer aan: de bewaarde patch komt terug, met module, naam en stand ----
    await js("fake.reboot()");
    check("na uitzetten weer verbonden", await live(2), await status());
    check("met dezelfde patch", (await js<string>("direk.patchText()")).replace(/, "val": 0.25/, "") === before, await js("direk.patchText()"));
    check("module, naam en stand", (await js<string>("direk.cv.root.node(8).args[0] + direk.cv.root.node(1).val + document.getElementById('path').textContent")) === "mix0.25proef.direk", await js("document.getElementById('path').textContent"));
    check("niets veranderd: niets te bewaren", (await stored()) === "saved" && (await js<number>("direk.session.saveAt")) === 0);

    // ---- de Daisy zet zelf een stand ----
    await js("direk.session.touched(false)");
    check("een stand van de Daisy zelf: wel straks bewaren, geen melding", (await stored()) === "saved" && (await js<number>("direk.session.saveAt")) > 0);
    await js("direk.session.touched(); window.was = direk.session.saveAt");
    await new Promise((r) => setTimeout(r, 30));
    await js("direk.session.touched(false)");
    check("en stelt een echte wijziging niet uit", await js("was === direk.session.saveAt"));

    // ---- mislukt, uitgezet, met de knop, en bij verbreken ----
    await js("fake.failSave = true");
    await soon();
    check("mislukt bewaren wordt gemeld", await until("document.getElementById('status').textContent.includes('could not save')"), await status());
    check("en blijft staan als niet bewaard", (await stored()) === "not saved yet");
    await js("fake.failSave = false");
    await click("settings");
    await set("Save automatically", false);
    await turn(0.5);
    check("uitgezet: er is niets gepland", (await js<number>("direk.session.saveAt")) === 0 && (await stored()) === "not saved yet");
    await idle();
    await js("window.count = fake.saves");
    await click("bewaar");
    check("met de knop", (await until("fake.saves === count + 1")) && (await until("direk.session.saved && !direk.session.isSaving")));
    await set("Save automatically", true);
    await shot("daisy-venster");
    await turn(0.75);
    await click("leave");
    check("verbreken bewaart eerst", (await until("!direk.link.connected")) && (await js("fake.saves === count + 2")), await js("fake.saves"));
    await connect();
    check("weer verbonden", await live(3), await status());

    // ---- instellingen op de Daisy ----
    await set("Sample rate", "96000");
    await set("Block size", "16");
    await set("When it is too heavy", "1");
    await until("fake.block === 16 && fake.ovl === 1");
    check("samplerate, blok en overbelasting", (await js<string>("[fake.rate, fake.block, fake.ovl].join()")) === "96000,16,1", await js("[fake.rate, fake.block, fake.ovl].join()"));
    await js("window.div = fake.div");
    await set("Values per second", "50");
    check("waarden per seconde", await until("fake.div !== div && fake.div <= 20"), await js("[div, fake.div]"));
    await idle();
    await set("USB audio", "2 6");
    check("andere USB-indeling: de Daisy is even weg en komt terug", await live(4), await status());
    check("met dezelfde instellingen", (await get("USB audio")) === "2 6" && (await get("Sample rate")) === "96000" && (await get("When it is too heavy")) === "1" && (await get("Values per second")) === "50", [await get("USB audio"), await get("Sample rate"), await get("Values per second")]);
    check("nog te bewaren", (await stored()) === "not saved yet");
    await soon();
    await until("direk.session.saved && !direk.session.isSaving");
    await js("fake.strict = true");
    await set("USB audio", "4 4");
    check("nieuw apparaat voor de browser: de pagina legt uit wat je moet doen", await until("document.getElementById('status').textContent.includes('new device to the browser')"), await status());
    await connect();
    check("na Verbinden verder met dezelfde patch", (await live(5)) && (await get("USB audio")) === "4 4", await status());
    await js("fake.strict = false");
    await js("fake.unplug()");
    check("kabel eruit: hij wacht, en zegt dat ook na een paar seconden nog", (await until("document.getElementById('status').textContent.includes('does not come back by itself')")), await status());
    await js("fake.plug()");
    check("kabel er weer in: vanzelf verbonden", await live(6), await status());
    await set("Sample rate", "48000");
    await js("window.gezegd = []; new MutationObserver(() => gezegd.push(document.getElementById('status').textContent)).observe(document.getElementById('status'), { childList: true }); 0");
    await js(`direk.openText(${JSON.stringify(JSON.stringify({ ...PATCH, samplerate: 16000 }))}, "traag.direk")`);
    await click("send");
    check("een samplerate die de Daisy niet kan: de dichtstbijzijnde, met melding", (await until("fake.rate === 32000 && gezegd.some((t) => t.includes('32 kHz'))")), await js("gezegd"));      // (daarna volgt meteen iets over de USB-indeling)
    await click("settings");

    // ---- kabel eruit terwijl je bewerkt, en intussen iets anders op de Daisy ----
    check("deze patch heeft geen USB-audio: de Daisy is weer even weg", (await live(7)) && (await js("fake.usb.join()")) === "0,0", await status());
    await js("direk.session.set({ update_hz: 20 })");
    await idle();
    await js("fake.unplug()");
    await until("!direk.session.live");
    await js("fake.prog.fill(0); fake.plen = 0; fake.plug()");
    check("een lege Daisy krijgt de patch weer", (await until("fake.plen > 0 && direk.session.live")) && (await status()).startsWith("connected again"), await status());

    // ---- een ander bord, ook een dat de app niet kent ----
    const opens = await js<number>("fake.opens");
    check("DXC Mother: tien meters", (await bars()) === "10,10", await bars());
    await js("window.dxc = fake.describes; fake.describes = { ...dxc, id: 'eigen', name: 'Eigen \u00e9\u00e9n', audio: { ...dxc.audio, in: [{ count: 3, coupling: 'dc', label: 'CV' }], out: [{ count: 1, coupling: 'ac', label: 'Uit' }] } }; fake.loseBoard = 1; fake.unplug(); fake.plug()");
    check("een onbekend bord vertelt zelf wat het is, ook als er een stuk wegraakt", (await live(opens + 1)) && (await bars()) === "3,1", [await bars(), await status()]);
    await js("fake.flags &= ~32; fake.describes = dxc; fake.unplug(); fake.plug()");
    check("firmware zonder beschrijving werkt ook", await live(opens + 2), await status());
    await js("fake.flags |= 32; fake.unplug(); fake.plug()");
    check("weer de DXC Mother", (await live(opens + 3)) && (await bars()) === "10,10", [await bars(), await status()]);
    await click("settings");
    check("aangesloten: het venster toont het bord van de Daisy", (await get("Choose target")) === "dxc-mother");
    await js("window.keep = direk.patchText()");
    await file("seed", [pin, far]);
    check("een patch van een ander bord: het apparaat bepaalt het", (await status()).includes("it was for Daisy Seed, now for DXC Mother") && (await get("Choose target")) === "dxc-mother" && !(await star()) && (await js<string>("direk.patchText()")).includes('"board": "dxc-mother"'), await status());
    await js("fake.unplug()");
    check("losgekoppeld: hetzelfde bord", (await until("!direk.link.connected")) && (await get("Choose target")) === "dxc-mother");
    await set("Choose target", "seed");
    await js("window.gezegd = []; fake.plug()");
    check("weer aangesloten: de patch gaat mee naar dat bord, met melding", (await until("gezegd.some((t) => t.includes('is now for DXC Mother (was Daisy Seed)'))")) && (await until("direk.session.ready")) && (await bars()) === "10,10", await js("gezegd"));
    check("en klopt daar", await until("direk.view.hand.bad.size === 0"), await status());
    await js("direk.openText(keep, 'traag.direk')");
    await click("send");
    check("en verder met de vorige patch", await until("direk.session.live && !direk.session.busy"), await status());
    await click("settings");

    // ---- de balk onderin ----
    await idle();
    await js("fake.stats(3); const a = Array(32).fill(0); a[0] = a[1] = 10; a[2] = 255; a[13] = 128; a[22] = 1; a.splice(24, 4, 0x90, 60, 100, 1); a.splice(28, 4, 0xb0, 7, 1, 1); fake.send(fake.EVT.ACTIVITY, a); fake.send(fake.EVT.ACTIVITY, a.with(27, 2))");
    check("lampje en laatste bericht", (await until("document.getElementById('onder').textContent.includes('note on 60 velocity 100, channel 1')")) && !(await foot()).includes("CC 7"), await foot());
    check("cpu en te laat", /32 kHz, block 48, cpu \d+%, 3 late/.test(await foot()), await foot());
    check("ruimte", /memory \S+ kB of \S+ MB/.test(await foot()) && /about \d{3,} boxes left/.test(await foot()), await foot());
    await shot("balk");
    check("meters komen tot rust", await until("!direk.footer.running", 5000));

    // ---- rekentijd per box ----
    await js("direk.session.setProfile(true)");
    const n = await js<number>("direk.session.sent.offsets.size");
    const piece = (first: number, hits: number[]) => js(`(() => { const u = (v, n) => Array.from({ length: n }, (_, k) => (v >>> (8 * k)) & 255); fake.send(fake.EVT.PROFILE, [...u(${first}, 2), ${hits.length}, ...u(${n}, 2), ...u(1000, 4), ...u(0, 4), ...${JSON.stringify(hits)}.flatMap((h) => u(h, 4))]); })()`);
    check("meten staat aan", await until("fake.profiling === 1"));
    await piece(0, Array(Math.min(3, n)).fill(20));
    await piece(3, Array(n - 3).fill(20));
    check("elke box zijn deel", (await until("direk.session.costs")) && Math.abs((await js<number>("[...direk.session.costs.values()].reduce((a, b) => a + b)")) - 2 * n) < 1e-6);
    await shot("rekentijd");
    await js("direk.session.setProfile(false)");
    check("en weer uit", await until("fake.profiling === 0 && !direk.session.costs"));

    // ---- MIDI-learn ----
    const learned = (...m: number[]) => js(`fake.send(fake.EVT.LEARNED, [${m}])`), learnAt = async (u: number) => js(`JSON.stringify(direk.cv.root.node(${u}).learn ?? null)`);
    await js("direk.cv.sel = new Set([1, 4, 5, 7]); direk.view.fit()");
    await key("l");
    check("learn: de eerste in leesvolgorde", (await status()).includes("(1 of 5)") && (await until("fake.learning === 3")), await status());
    await shot("learn");
    await learned(0, 0, 74);
    check("knob krijgt CC 74", (await until("direk.cv.root.node(1).learn")) && (await learnAt(1)) === '{"kind":"cc","ch":1,"num":74}', await learnAt(1));
    await learned(0, 0, 74);
    await learned(0, 1, 20);
    await learned(1, 1, 61);
    check("cellen van een matrix, en dezelfde regelaar telt niet twee keer", await until("direk.cv.root.node(4).cells[1].learn?.kind === 'note'") && (await js("direk.cv.root.node(4).cells[0].learn.num")) === 20, await js("JSON.stringify(direk.cv.root.node(4).cells)"));
    await learned(1, 2, 50);
    check("een midi.cc wil geen noot", (await until("document.getElementById('status').textContent.includes('not a controller')")) && (await until("fake.learning === 1")), await status());
    await learned(0, 4, 33);
    check("midi.cc: kanaal en nummer ingevuld", (await until("direk.cv.root.node(5).learn")) && (await js("direk.cv.root.node(5).args.join()")) === "5,33");
    await learned(1, 0, 36);
    check("toggle: een noot; klaar", (await until("direk.cv.root.node(7).learn?.num === 36")) && (await until("!direk.learn.on")) && (await status()).includes("done (5)"), await status());
    check("de Daisy speelt het geleerde", (await idle()) && (await until("fake.plen === direk.session.sent.program.length")));
    await js("direk.cv.sel = new Set([1])");
    await key("L", 8, "KeyL");
    check("Shift+L koppelt los", (await learnAt(1)) === "null");
    await key("z", 2);
    check("Ctrl+Z zet terug", (await learnAt(1)) !== "null");
    await js("direk.cv.sel = new Set([8])");
    await key("l");
    check("bediening in een module", (await status()).includes("(1 of 2)"), await status());
    await js("direk.run(() => direk.cv.enter(8))");
    await learned(2, 3, 0);
    check("ook als je hem intussen opent", (await until("direk.cv.graph.node(1).learn?.kind === 'bend'")), await status());
    await key("Escape");
    check("Esc stopt", (await js<boolean>("!direk.learn.on")) && (await until("fake.learning === 0")) && (await js<number>("direk.cv.path.length")) === 1);
    await js("direk.run(() => direk.cv.leave())");

    // ---- meldingen en hulp ----
    await js("direk.session.setProfile(false); fake.flags = 0; direk.session.pong.flags = 0; direk.session.setProfile(true)");
    check("zonder klok geen meting", (await status()).includes("cannot measure cpu per box"));
    check("telt nieuwe fouten", Number(await js("document.getElementById('nieuw').textContent")) > 0);
    await click("status");
    check("lijst met meldingen", (await js<number>("document.querySelectorAll('#meldingen .lijst div').length")) > 5 && (await js("document.getElementById('nieuw').hidden")));
    await key("Escape");
    check("Esc sluit het venster", await js("document.getElementById('meldingen').hidden"));
    await key("F1");
    await b.cmd("Input.insertText", { text: "adsr" });
    check("hulp zoekt nodes", (await js<string>("document.querySelector('#hulp .lijst div').textContent")).toLowerCase().includes("adsr"));
    await shot("hulp");
    await key("Escape");
    check("geen fouten in de pagina", !b.errors.length, b.errors);
    // ---- rommel op de lijn (zoals test/test_link.py) ----
    const good = await js<number>("direk.link.badFrames"), lines = await js<number>("direk.session.log.cells");
    await js(`(() => { fake.out.enqueue(new Uint8Array(5000).fill(0x55)); fake.out.enqueue(new Uint8Array([0])); for (let k = 0; k < 30; k++) fake.send(fake.EVT.STATS, []); fake.report(); })()`);
    check("een bericht dat niet te ontcijferen is wordt gemeld, een keer", (await until("document.getElementById('status').textContent.startsWith('internal error')")) && (await js<number>("(document.getElementById('status').click(), [...document.querySelectorAll('#meldingen .lijst div')]).filter((d) => d.textContent.includes('internal error')).length")) === 1, await status());
    check("ruis wordt geteld, en de verbinding leest door", (await until(`direk.link.badFrames > ${good} && direk.session.log.cells > ${lines}`)) && (await js<boolean>("direk.link.connected && direk.session.live")));
    console.log(bad ? `${bad} van ${checks} controles mislukt` : `${checks} controles goed`);
  } finally { await b.stop(); }
  return bad ? 1 : 0;
}
main(process.argv[2], process.argv[3], process.argv[4]).then((c) => process.exit(c), (e) => { console.log("FOUT", e.stack); process.exit(1); });
