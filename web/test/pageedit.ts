/** Bewerken in de webpagina, in een echte browser met een nagemaakte Daisy: boxen typen, draden, menu's, klembord, modules, en elke wijziging
 *  live naar de Daisy.   node pageedit.mjs Direk.html fakedaisy.js [map voor schermafdrukken] */
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { Chrome } from "./chrome";

const SLOW = process.env.CI ? 4 : 1;                   // de computers van GitHub zijn traag, en hebben geen videokaart
let bad = 0, checks = 0;
function check(what: string, ok: boolean, more: unknown = "") {
  checks++;
  if (!ok && ++bad <= 30) console.log(`FOUT ${what}`, more);
}
/** In de pagina: loopt de Daisy gelijk met het scherm? Het programma, en elke cel die de pagina beheert. */
const EQUAL = `(() => {
  const s = direk.session, c = s.sent;
  if (!s.live || !c || s.busy || s.dirty || s.changed.size) return "bezig";
  if (fake.plen !== c.program.length || c.program.some((v, i) => v !== fake.prog[i])) return "ander programma";
  for (const [cell, raw] of s.device.layout.shadow) if (fake.cells[cell] !== raw) return "cel " + cell + ": " + fake.cells[cell] + " " + raw;
  return "";
})()`;
/** Zijn de bijgewerkte tegels precies wat je krijgt als alles opnieuw getekend wordt? Geeft het aantal andere pixels. */
const REDRAWN = `(async () => {
  const v = direk.view, wait = () => new Promise((r) => setTimeout(r, 20)), take = () => { v.draw(); return v.canvas.getContext("2d").getImageData(0, 0, v.canvas.width, v.canvas.height).data; };
  const done = async () => { for (let k = 0; k < 200; k++) { v.draw(); if (v.front?.scale === v.z * v.dpr && !v.back && !v.front.asked.size && ![...v.front.tiles.values()].some((t) => t.stale)) return; await wait(); } };
  await done();
  const a = take(), one = v.canvas.toDataURL(), scene = v.scene;
  v.scene = null;
  v.show(scene);
  await done();
  const b = take();
  window.two = [one, v.canvas.toDataURL()];
  let n = 0;
  const box = [1e9, 1e9, 0, 0], w = v.canvas.width;
  for (let i = 0; i < a.length; i += 4) if (Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2]) > 90) { n++; const x = (i / 4) % w, y = Math.floor(i / 4 / w); box[0] = Math.min(box[0], x); box[1] = Math.min(box[1], y); box[2] = Math.max(box[2], x); box[3] = Math.max(box[3], y); }
  return [n, ...box];
})()`;

async function main(page: string, script: string, shots?: string) {
  const b = await Chrome.start(pathToFileURL(resolve(page)).href, readFileSync(script, "utf8")), js = b.js.bind(b), status = () => js<string>("document.getElementById('status').textContent");
  const shot = async (name: string) => { if (shots) writeFileSync(`${shots}/${name}.png`, await b.shot()); };
  const quiet = () => js("new Promise((r) => setTimeout(r, 15))"), synced = async (what: string) => check(`${what}: de Daisy loopt gelijk`, await b.until(`${EQUAL} === ""`, 3000), [await js(EQUAL), await status()]);
  const boxes = () => js<string[]>("direk.scene.boxes.map((b) => b.widget ?? b.lines[0])"), wires = () => js<number>("direk.cv.graph.links.length"), click = (id: string) => js(`document.getElementById("${id}").click()`);
  const seen = (id: string) => js<boolean>(`!document.getElementById("${id}").hidden`);
  let diff: number[] = [];
  type XY = [number, number];
  /** Een plek in de patch op het scherm. */
  const at = (x: number, y: number) => js<XY>(`[${x} * direk.view.z + direk.view.x, ${y} * direk.view.z + direk.view.y + 34]`);
  const pin = async (side: "inletAt" | "outletAt", uid: number, k = 0): Promise<XY> => { const p = await js<XY>(`direk.cv.${side}(${uid}, ${k})`); return at(...p); };
  const box = async (uid: number, dx = 3, dy = 3): Promise<XY> => { const r = await js<number[]>(`direk.cv.rect(${uid})`); return at(r[0] + dx, r[1] + dy); };
  const drag = async (from: XY, to: XY, more = {}) => { await b.mouse("Pressed", ...from, more); await b.mouse("Moved", (from[0] + to[0]) / 2, (from[1] + to[1]) / 2, { buttons: 1, ...more }); await b.mouse("Moved", ...to, { buttons: 1, ...more }); await b.mouse("Released", ...to, more); };
  const tap = async (p: XY, more = {}) => { await b.mouse("Pressed", ...p, more); await b.mouse("Released", ...p, more); };
  const type = (text: string) => b.cmd("Input.insertText", { text });
  const key = async (name: string, modifiers = 0, code = /^[a-z]$/i.test(name) ? `Key${name.toUpperCase()}` : name) => { for (const t of ["keyDown", "keyUp"]) await b.cmd("Input.dispatchKeyEvent", { type: t, key: name, code, modifiers }); };
  /** N, tekst, Tab: een nieuwe box; geeft zijn nummer. */
  const make = async (text: string, x: number, y: number) => {
    await b.mouse("Moved", ...(await at(x, y)));
    await key("n");
    await type(text);
    await key("Tab");
    if (await seen("tekst")) await key("Tab");         // (de eerste nam een keuze uit de lijst over)
    return js<number>("Math.max(...direk.cv.graph.nodes.keys())");
  };
  try {
    await js("direk.session.autosave = false");        // (bewaren: pagedaisy.ts)
    // ---- zonder Daisy een patch bouwen ----
    check("leeg begin", (await boxes()).length === 0 && !(await seen("send")));
    const slider = await make("slider 0 10", 100, 80);
    check("een box getypt", (await boxes()).join() === "slider", await boxes());
    await b.mouse("Moved", ...(await at(100, 260)));
    await key("n");
    await type("osc");
    check("de keuzelijst", (await js<number>("document.getElementById('keuze').children.length")) > 0 && (await seen("keuze")));
    await shot("bew-lijst");
    await key("Escape");
    check("Esc: geen box", (await boxes()).length === 1 && !(await seen("tekst")));
    const mul = await make("* 0.5", 100, 260), dac = await make("dac 0", 100, 360);
    await drag(await pin("outletAt", slider), await pin("inletAt", mul));
    check("draad slepen", (await wires()) === 1, [slider, mul, dac, await boxes(), await js("[direk.cv.drag, document.activeElement.id, direk.view.x, direk.view.y, direk.view.z, String(direk.cv.graph.links), direk.cv.msg, document.hasFocus(), innerWidth, innerHeight]")]);
    await tap(await pin("outletAt", mul));             // klik, beweeg, klik
    await b.mouse("Moved", 300, 300);
    await quiet();
    await shot("bew-draad");
    await tap(await pin("inletAt", dac));
    check("draad met twee klikken", (await wires()) === 2);
    await js("direk.choose('undo')");
    const [from, to] = [await pin("outletAt", mul), await pin("inletAt", dac)];
    await js("direk.view.canvas.addEventListener('pointerdown', (e) => { window.pid = e.pointerId; })");
    await b.mouse("Pressed", ...from);
    await js("direk.view.canvas.releasePointerCapture(pid)");           // dat doet de browser soms ook uit zichzelf
    await b.mouse("Moved", to[0], to[1] - 20);
    await b.mouse("Moved", ...to);
    await b.mouse("Released", ...to);
    check("de browser laat de muis los onder het slepen", (await wires()) === 2, await wires());
    const built = (await js<string>("direk.patchText()")).replace('"board": "seed"', '"board": "dxc-mother"');     // (de Daisy is een DXC Mother: straks de patch dus ook)
    check("ook zonder Daisy gecontroleerd", await b.until("direk.session.compiled?.program.length > 0"), await status());

    // ---- naar de Daisy ----
    await js("ready.then(() => fake.plug())");
    check("de Daisy heeft een andere patch: het scherm blijft", await b.until("direk.session.ready && !direk.session.live && document.getElementById('status').textContent.includes('not the one on the screen')"), await status());
    check("knoppen", (await seen("send")) && (await seen("daisy")) && (await js("direk.patchText()")) === built);
    check("er is nog niets gestuurd", (await js<number>("fake.wipes")) === 0);
    await click("send");
    await synced("naar de Daisy");
    check("een keer gewist, knoppen weg", (await js<number>("fake.wipes")) === 1 && !(await seen("send")) && !(await seen("daisy")));
    const report = async () => { await js("fake.report()"); await quiet(); };
    await report();
    await shot("bew-live");

    await js("fake.unplug()");
    await b.until("!direk.session.live");
    await js("fake.plug()");
    check("kabel eruit en erin: verder met dezelfde patch", (await b.until("direk.session.live")) && (await status()).includes("continuing with this patch"), await status());
    check("ook de tekening is dezelfde", (await js("direk.patchText()")) === built);

    // ---- live bewerken ----
    const add = await make("+ 1", 260, 260);
    await synced("een box erbij");
    await b.mouse("Pressed", ...(await box(add, 14, 10)), { modifiers: 8 });        // met Shift in de draad slepen
    const mid = await js<XY>(`(() => { const p = direk.cv.points([${mul}, ${dac}, 0])[12], r = direk.cv.rect(${add}); return [p[0] - r[2] / 2 + 14, p[1] - r[3] / 2 + 10]; })()`);
    for (const k of [0.5, 0.9, 1]) { const f = await js<XY>(`(() => { const r = direk.cv.rect(${add}); return [r[0] + 14, r[1] + 10]; })()`), to = await at(f[0] + (mid[0] - f[0]) * k, f[1] + (mid[1] - f[1]) * k); await b.mouse("Moved", ...to, { buttons: 1, modifiers: 8 }); }
    await quiet();
    await shot("bew-invoegen");
    await b.mouse("Released", ...(await at(...mid)), { modifiers: 8 });
    check("Shift+slepen zet hem in de draad", (await wires()) === 3, await status());
    await synced("in de draad gezet");
    await key("z", 2);
    check("Ctrl+Z", (await wires()) === 2);
    await synced("ongedaan");
    await key("y", 2);
    check("Ctrl+Y", (await wires()) === 3);
    await synced("opnieuw");
    const s = await js<number[]>(`direk.cv.rect(${slider})`), [sx, sy] = await at(s[0] + s[2] / 2, s[1] + s[3] * 0.4);
    await tap([sx, sy]);
    await synced("de schuif bediend");
    check("schuif", Math.abs((await js<number>(`direk.cv.graph.node(${slider}).val`)) - 6) < 0.3, await js(`direk.cv.graph.node(${slider}).val`));
    check("bedienen is geen bewerking", await js("direk.cv.steps[1] === 0"));

    // ---- een fout: de vorige versie blijft spelen ----
    const len = await js<number>("fake.plen"), wrong = await make("peek bestaatniet", 400, 80);
    check("een fout in de patch", await b.until(`direk.view.hand.bad.has(${wrong})`), await status());
    check("de vorige blijft spelen", (await js<number>("fake.plen")) === len && (await status()).includes("keeps playing"), await status());
    await shot("bew-fout");
    await key("Delete");
    check("weer goed", await b.until("!direk.view.hand.bad.size"));
    await synced("na de fout");
    const gone = await make("phasor", 400, 80), over = await box(gone, 14, 10);
    await b.mouse("Moved", ...over, { buttons: 0 });
    await quiet();
    await key("Delete");
    await b.until(`!direk.cv.graph.nodes.has(${gone})`);
    await quiet();
    check("een box weghalen waar de muis op staat", !b.errors.length && !(await status()).includes("internal error"), [await status(), b.errors]);
    await synced("na het weghalen");

    // ---- tekst wijzigen, menu, klembord ----
    await tap(await box(add, 14, 10));
    await key("Enter");
    check("de tekst van de box", (await js("document.getElementById('tekst').value")) === "+ 1");
    await type("+ 3");
    await tap(await at(600, 500));                     // ernaast klikken neemt hem over
    check("tekst gewijzigd", (await boxes()).includes("+ 3"), await boxes());
    await synced("tekst");
    const right = { button: "right", buttons: 2 };
    await b.mouse("Pressed", ...(await box(mul, 14, 10)), right);
    await b.mouse("Released", ...(await box(mul, 14, 10)), { ...right, buttons: 0 });
    const items = await js<string[]>("[...document.querySelectorAll('#menu button')].map((b) => b.dataset.what)");
    check("rechtsklikmenu", ["encapsulate", "delete", "flip", "copy"].every((x) => items.includes(x)), items);
    await shot("bew-menu");
    await js("document.querySelector('#menu [data-what=flip]').click()");
    check("gedraaid", (await js(`direk.cv.graph.node(${mul}).flip`)) === true && !(await seen("menu")));
    await click("edit");
    await shot("bew-bewerken");
    await click("edit");
    check("menu Bewerken open en dicht", !(await seen("menu")));
    const clip = (kind: string) => js(`(() => { window.board ??= new DataTransfer(); dispatchEvent(new ClipboardEvent("${kind}", { clipboardData: board, cancelable: true })); return board.getData("text/plain"); })()`);
    await key("a", 2);
    const n = (await boxes()).length, text = await clip("copy");
    check("kopieren", String(text).includes("nodegui"), text);
    await b.mouse("Moved", ...(await at(420, 60)));
    await clip("paste");
    check("plakken", (await boxes()).length === 2 * n && (await wires()) === 6, await boxes());
    await synced("geplakt");
    await clip("cut");
    check("knippen", (await boxes()).length === n);
    await synced("geknipt");

    const pick = async (what: string) => { await click("edit"); await js(`document.querySelector('#menu [data-what=${what}]').click()`); };
    await key("a", 2);
    await pick("copy");
    await pick("paste");
    check("kopieren en plakken met het menu", (await boxes()).length === 2 * n, await boxes());
    await pick("cut");
    check("knippen met het menu", (await boxes()).length === n, await boxes());
    await key("Escape");
    await synced("menu");

    // ---- module, openen, terug ----
    await drag(await at(-10, 240), await at(250, 340), {});
    check("selectiekader", (await js<number>("direk.cv.sel.size")) >= 1, await js("[...direk.cv.sel]"));
    await key("e", 2);
    await synced("module");
    const sub = await js<number>("[...direk.cv.sel][0]");
    await tap(await box(sub, 14, 10), { modifiers: 2 });
    check("Ctrl+klik opent hem", (await js<number>("direk.cv.path.length")) === 1);
    await make("sin", 300, 200);
    await synced("in de module");
    await key("Escape");
    await key("Escape");
    check("terug", (await js<number>("direk.cv.path.length")) === 0);
    await tap(await box(sub, 14, 10), { modifiers: 2 });
    await click("fit");
    await js("[...document.querySelectorAll('#path button')][0].click()");
    check("terug met de kruimels", (await js<number>("direk.cv.path.length")) === 0);

    const num = await make("num", 320, 420), noise = await make("noise", 320, 330);
    await drag(await pin("outletAt", noise), await pin("inletAt", num));
    await synced("een getalbox");
    await js("fake.cells.fill(0.25, 0, 64)");
    await js("fake.report()");
    check("de waarde in de getalbox en op een draad", await b.until(`direk.session.view(${num}) === 0.25 && direk.cv.graph.links.some((l) => direk.session.wire(direk.cv.root, l)?.[0] === 0.25)`));
    // ---- waarden: alleen onder de muis, en een gloed op een draad waarvan de waarde verandert ----
    const live = () => js<number>(`(() => { const v = direk.view, a = direk.cv.outletAt(${noise}, 0), z = direk.cv.inletAt(${num}, 0), s = v.z * v.dpr, x = Math.min(a[0], z[0]) - 40, y = a[1] + 3;
      v.draw(); const d = v.g.getImageData((x * v.z + v.x) * v.dpr, (y * v.z + v.y) * v.dpr, (Math.abs(a[0] - z[0]) + 80) * s, (z[1] - a[1] - 6) * s).data;
      let n = 0; for (let i = 0; i < d.length; i += 4) if (Math.min(d[i], d[i + 1], d[i + 2]) > 150) n++; return n; })()`);
    const wait = (ms: number) => js(`new Promise((r) => setTimeout(r, ${ms}))`);
    await b.mouse("Moved", 5, 700);
    const flow = "direk.view.flowing().find((f) => f.cells[0] === direk.session.wireCells(direk.cv.root, direk.cv.graph.links.at(-1))[0]).run";
    await wait(1000);                                 // de gloed van de vorige waarde is dan weg
    check("een gloed als de waarde verandert", (await js("fake.cells.fill(0.5, 0, 64)"), await b.until("direk.session.cells[0] === 0.5")) && (await b.until(`(direk.view.draw(), ${flow}.glows[0] > 0.3)`)) && (await live()) > 4);
    await shot("bew-waarde");
    check("een verandering is een keer gloeien", (await js<number>(`${flow}.glows.length`)) === 1, await js(`JSON.stringify(${flow})`));
    await wait(1500);
    const sent = await js<number>(`${flow}.sent`);
    await js("(async () => { for (let k = 0; k < 40; k++) { fake.cells.fill(k / 100, 0, 64); await new Promise((r) => setTimeout(r, 25)); } })()");
    const many = (await js<number>(`${flow}.sent`)) - sent;
    check("snel achter elkaar: hoogstens vijf per seconde", many >= 3 && many <= 7, many);
    const lengths = await js<number[]>(`(async () => { const v = direk.view, s = v.values, moved = s.moved, at = performance.now(); s.moved = () => at; const fs = v.flowing().filter((f) => f.cells.length); fs.forEach((f) => { f.run.glows = []; f.run.seen = -1; });
      const t = new Map(); while (performance.now() - at < 1500 && t.size < fs.length) { v.draw(); for (const f of fs) if (!f.run.glows.length && !t.has(f)) t.set(f, performance.now() - at); await new Promise((r) => requestAnimationFrame(r)); } s.moved = moved; return fs.map((f) => t.get(f) ?? 0); })()`);
    check("elke draad: ongeveer 0,6 seconde", lengths.length > 1 && lengths.every((t) => t > 550 && t < 800), lengths);
    await js("fake.cells.fill(0.5, 0, 64)");
    await wait(1500);
    check("geen gloed en geen getal als hij gelijk blijft", (await live()) === 0, await live());
    check("en dan staat het tekenen stil", await js<boolean>("new Promise((r) => { const n = direk.view.frame; setTimeout(() => r(direk.view.frame === n), 200); })"));
    const [ox, oy] = await pin("outletAt", noise), [ix, iy] = await pin("inletAt", num);
    await b.mouse("Moved", (ox + ix) / 2, (oy + iy) / 2);
    check("de waarde onder de muis", await b.until("!document.getElementById('uitleg').hidden && document.getElementById('uitleg').textContent.startsWith('0.5\\n')"), await js("document.getElementById('uitleg').textContent"));
    await b.mouse("Moved", 5, 700);
    check("weg zonder muis", await b.until("document.getElementById('uitleg').hidden"));
    // ---- naam met grenzen, en de MIDI-koppeling (M) ----
    await js(`(() => {
      
      const cv = direk.cv, put = (t, x, y) => { direk.run(() => cv.newBox(x, y)); direk.run(() => cv.finishEdit(t)); return Math.max(...cv.graph.nodes.keys()); };
      window.demo = [put("knob 1 8 max", 40, 1000), put("knob 10 400 2 0.1 bpm", 140, 1000), put("knob 0 1", 260, 1000), put("slider 0 1 volume", 340, 1000), put("knobs steps 2 2 0 20000", 440, 1000), put("sliders vol 1 1 0 1", 600, 1000), put("toggle aan", 680, 1000)];
      direk.run(() => { cv.graph.node(demo[0]).learn = { kind: "nrpn", num: 5, ch: 1 }; cv.graph.node(demo[3]).learn = { kind: "cc", num: 74, ch: 2 }; cv.relayout(); });
      direk.run(() => cv.newBox(780, 1000)); direk.run(() => cv.finishEdit("module paneel"));
    })()`);
    const boxOf = (k: number) => js<{ title: string; ends: string[] | null; tag: string; learned: boolean; at: number[] }>(`(() => { const { title, ends, tag, learned, at } = direk.cv.box(demo[${k}]); return { title, ends, tag, learned, at }; })()`);
    const looks = await Promise.all([0, 1, 2, 3, 4, 5, 6].map(boxOf));
    check("naam in het midden, grenzen ernaast", JSON.stringify(looks.map((l) => [l.title, l.ends])) === JSON.stringify([["max", ["1", "8"]], ["bpm", ["10", "400"]], ["", ["0", "1"]], ["volume", null], ["steps", ["0", "20k"]], ["vol", null], ["aan", null]]), looks);
    check("MIDI-koppeling standaard verborgen, de kleur blijft", !looks[0].tag && looks[0].learned && !looks[3].tag && looks[3].learned, looks);
    check("de cellen van een matrix hebben geen strook", await js("direk.cv.box(demo[4]).items.every((p) => p.strip === 0)"));
    await js("direk.view.x = 20 - 40 * (direk.view.z = 1.6); direk.view.y = 60 - 1000 * 1.6; 0");
    await js(REDRAWN);
    await shot("bew-namen");
    const turned = () => js<boolean>("(() => { const v = direk.view, p = direk.cv.box(demo[1]); v.draw(); const now = v.stood.get(p.n); return !!now && performance.now() - now.at < 900; })()");
    check("een stilstaande knop toont zijn waarde niet", !(await turned()));
    await js("direk.cv.graph.node(demo[1]).val = 120; 0");   // zoals bij een waarde die via MIDI binnenkomt
    check("verandert hij, dan staat de waarde ernaast", await turned());
    await shot("bew-waarde");
    await new Promise((r) => setTimeout(r, 1100));
    check("en daarna weer weg", !(await turned()));
    await key("m");
    const tagged = await boxOf(0);
    check("M toont hem", tagged.tag === "NRPN5 k1" && tagged.at[3] === looks[0].at[3] + 17 && (await status()).includes("visible"), [tagged, await status()]);
    check("ook dan kloppen de tegels", (diff = await js<number[]>(REDRAWN))[0] < 40, diff);
    await shot("bew-namen-midi");
    await key("m");
    check("nog eens M: weg, en onthouden", !(await boxOf(0)).tag && (await js("localStorage.getItem('direk.midi')")) === "nee");
    await js("(() => { const cv = direk.cv; direk.run(() => { cv.sel = new Set([...cv.graph.nodes].filter(([, n]) => n.pos[1] >= 900).map(([u]) => u)); cv.deleteSelection(); }); })()");
    // ---- laag rechtsklikken: ons menu schuift onder de muis, het menu van de browser blijft weg ----
    const low = await js<number>("direk.view.canvas.getBoundingClientRect().bottom - 12");
    await js("window.menus = []; addEventListener('contextmenu', (e) => menus.push([e.target.closest('#menu') ? 'menu' : e.target.tagName, e.defaultPrevented])); 0");
    await b.mouse("Pressed", 700, low, right);
    await b.mouse("Released", 700, low, { ...right, buttons: 0 });
    const menus = await js<[string, boolean][]>("menus");
    check("laag rechtsklikken: alleen ons eigen menu", (await seen("menu")) && menus.length === 1 && menus[0][1], menus);
    await b.mouse("Pressed", 700, low, right);          // en op ons menu zelf rechtsklikken
    await b.mouse("Released", 700, low, { ...right, buttons: 0 });
    check("rechtsklikken op ons menu: geen menu van de browser", (await js<[string, boolean][]>("menus")).every((m) => m[1]), await js("menus"));
    await js("document.getElementById('menu').hidden = true; 0");
    // ---- schuiven en zoomen ----
    const view = () => js<XY & number[]>("[direk.view.x, direk.view.y, direk.view.z]"), v0 = await view(); await js("window.pasted = []; addEventListener('paste', (e) => pasted.push(e.isTrusted ? 'browser' : 'test'), true); 0");
    const steps = await js<number>("direk.cv.steps[0]");
    for (const button of ["middle", "right"]) {
      const buttons = button === "right" ? 2 : 4;
      await b.mouse("Pressed", 700, 500, { button, buttons });
      await b.mouse("Moved", 760, 530, { button, buttons });
      await b.mouse("Released", 760, 530, { button, buttons: 0 });
      if (button === "middle") await clip("paste");    // (op Linux doet Chrome dat zelf)
    }
    const v1 = await view();
    check("schuiven met de middelste en rechter knop", Math.abs(v1[0] - v0[0] - 120) < 1 && Math.abs(v1[1] - v0[1] - 60) < 1 && !(await seen("menu")), [v0, v1]);
    await b.cmd("Input.dispatchMouseEvent", { type: "mouseWheel", x: 700, y: 500, deltaX: 0, deltaY: -300 });
    check("wiel zoomt", await b.until(`direk.view.z > ${v1[2] * 1.2}`));
    check("dat is geen bewerking", (await js<number>("direk.cv.steps[0]")) === steps, [steps, await js("direk.cv.steps[0]"), await status(), await js("pasted.join()")]);
    check("bijgewerkte tegels zijn gelijk aan opnieuw tekenen", (diff = await js<number[]>(REDRAWN))[0] < 40, diff);

    if (shots && diff[0] >= 40) for (const k of [0, 1]) writeFileSync(`${shots}/bew-tegel${k}.png`, Buffer.from((await js<string>(`two[${k}]`)).split(",")[1], "base64"));
    // ---- kabel eruit, verder bewerken, kabel erin ----
    await js("fake.unplug()");
    await b.until("!direk.session.live");
    await make("noise", 500, 60);
    await js("fake.plug()");
    check("verder na de kabel", await b.until("direk.session.live"), await status());
    await synced("na de kabel");
    check("niet opnieuw gewist", (await js<number>("fake.wipes")) === 1);
    await js("fake.wipes = 0; fake.prog.fill(0); fake.plen = 3; for (let k = 0; k < 2; k++) fake.stats(0, 3)");
    check("een ander programma op de Daisy: deze patch gaat er weer op", await b.until("fake.wipes === 1"), await status());
    await synced("opnieuw gestuurd");
    check("niets bewaard op de Daisy", (await js<number>("fake.touched")) === 0);

    // ---- willekeurig bewerken: na elke stap loopt de Daisy gelijk ----
    const odd = await js<string>(`(async () => {
      const cv = direk.cv, texts = ["+ 1", "* 0.5", "slider", "knob 0 5", "sliders 3", "toggle", "sin", "adc 0", "dac 1", "delta", "clip 0 1", "sin(adc(0)*2)", "delay 20", "trigger", "sub a", "a", "for i 0 3", "nums 2 2"];
      let seed = 7;
      const rnd = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return Math.floor((seed / 2147483648) * n); }, wait = () => new Promise((r) => setTimeout(r, 1));
      for (let k = 0; k < 250; k++) {
        const ids = [...cv.graph.nodes.keys()], u = ids[rnd(ids.length)], w = ids[rnd(ids.length)], what = ids.length < 6 ? 0 : rnd(12);
        direk.run(() => {
          if (what < 3) { cv.newBox(rnd(900), rnd(600)); return cv.finishEdit(texts[rnd(texts.length)]); }
          if (what < 7 && cv.box(u).outs.length && cv.box(w).ins.size) { const s = [...cv.box(w).ins.keys()]; cv.mouseDown(...cv.outletAt(u, 0)); cv.mouseMove(-50, -50); return cv.mouseUp(...cv.inletAt(w, s[rnd(s.length)])); }
          if (what === 7) { cv.sel = new Set([u]); return cv.deleteSelection(); }
          if (what === 8) return cv.undo();
          if (what === 9) return cv.redo();
          if (what === 10) { cv.sel = new Set([u, w]); return cv.encapsulate(); }
          if (cv.path.length ? rnd(2) : false) return cv.leave();
          const subs = ids.filter((x) => cv.graph.nodes.get(x).sub); return subs.length ? cv.enter(subs[0]) : cv.setRate("block");
        });
        for (let t = 0; t < 60 && ${EQUAL} === "bezig"; t++) await wait();
        const e = ${EQUAL};
        if (e && !direk.view.hand.bad.size) return k + ": " + e;
      }
      return "";
    })()`);
    check("250 willekeurige bewerkingen", odd === "", odd);
    await js("direk.view.flowing().forEach((f) => { f.run.glows = []; f.run.seen = Infinity; })");      // (de gloed staat niet in de tegels)
    check("ook dan kloppen de tegels", (diff = await js<number[]>(REDRAWN))[0] < 40, diff);
    await shot("bew-willekeurig");

    // ---- 2048 boxen: slepen blijft vloeiend ----
    const nodes: object[] = [], lines: number[][] = [];
    for (let i = 0; i < 2048; i++) nodes.push({ id: i + 1, type: i % 8 ? "*" : "knob", pos: [(i % 64) * 90, (i >> 6) * 120] });
    for (let slot = 0; slot < 2; slot++) for (let i = 1; i < 2048 && lines.length < 3000; i++) if (i % 8) lines.push([1 + ((i * 37 + slot * 11) % 2048), 0, i + 1, slot]);
    await js(`direk.openText(${JSON.stringify(JSON.stringify({ format: "direk", version: 6, nodes, wires: lines }))}, "groot.direk")`);
    for (const [name, sel, most] of [["een box", "[1000]", 100], ["100 boxen", "Array.from({ length: 100 }, (_, k) => 901 + k)", 150]] as const) {
      const ms = await js<number>(`new Promise((ok) => { const { cv, view } = direk, r = cv.rect(1000), js = []; let n = 0; const [ax, ay] = Array.from({ length: 400 }, (_, k) => [r[0] + (k % 20) * r[2] / 20, r[1] + Math.floor(k / 20) * r[3] / 20]).find(([x, y]) => cv.hit(x, y)?.k === "box"); cv.sel = new Set(${sel}); view.z = 1; view.x = 300 - r[0]; view.y = 300 - r[1]; view.draw();
        cv.mouseDown(ax, ay); const f = () => { const a = performance.now(); direk.run(() => cv.mouseMove(ax + n, ay + n)); view.draw(); js.push(performance.now() - a); ++n < 60 ? requestAnimationFrame(f) : (direk.run(() => cv.mouseUp(ax + 60, ay + 60)), ok(js.sort((a, b) => a - b)[50])); }; setTimeout(f, 400); })`);
      check(`${name} slepen tussen 2048: ${ms.toFixed(1)} ms per beeld`, ms < most * SLOW);
      check(`${name}: verplaatst`, (await js<number>("direk.cv.steps[0] && direk.cv.sel.size")) === (sel === "[1000]" ? 1 : 100), await js("[direk.cv.steps, direk.cv.sel.size, direk.cv.msg]"));
      if (shots) console.log(`${name} slepen: ${ms.toFixed(1)} ms`);
    }
    await shot("bew-groot");
    check("geen fouten in de pagina", !b.errors.length, b.errors);
    console.log(bad ? `${bad} van ${checks} controles mislukt` : `${checks} controles goed`);
  } finally { await b.stop(); }
  return bad ? 1 : 0;
}
main(process.argv[2], process.argv[3], process.argv[4]).then((c) => process.exit(c), (e) => { console.log("FOUT", e.stack); process.exit(1); });
