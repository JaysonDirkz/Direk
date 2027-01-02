/** De webpagina in een echte browser met een nagemaakte Daisy (fakedaisy.ts): elke bediening met de muis, modules, meelopen met de MCU,
 *  opnieuw verbinden, en de snelheid met een grote patch.   node page.mjs Direk.html fakedaisy.js */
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
const near = (a: number, b: number) => Math.abs(a - b) <= 1e-4 * Math.max(1, Math.abs(b));

/** Wat de pagina over een bediening weet. cell: het adres van zijn stand op de MCU. */
interface P { id: string; w: string; stepped: boolean; level: boolean; at: number[]; lims: [number, number] | null; val: number; cell: number; mcu: number }
/** In de pagina: alle bediening die nu te zien is, met de plek op het scherm. */
const PARTS = `(() => {
  const { scene, view: v, session: s } = direk, W = { slider: 1, knob: 1, num: 1, toggle: 1, trigger: 1, momentary: 1, meter: 1 };
  return scene.boxes.flatMap((b) => [b, ...b.items].filter((p) => W[p.widget]).map((p) => {
    const t = direk.partInfo(p), base = s.compiled.outCell.get(p.grid ? p.grid.fid : p.fid), cell = base === undefined ? -1 : base + (p.grid ? 4 + p.cell : p.stepped ? 1 : 0);
    return { id: b.uid + ":" + p.fid, w: p.widget, stepped: p.stepped, level: p.level, at: [t.at[0] * v.z + v.x, t.at[1] * v.z + v.y + 34, t.at[2] * v.z, t.at[3] * v.z], lims: t.limits, val: t.value, cell, mcu: fake.cells[cell] };
  }));
})()`;

async function main(page: string, script: string, shots?: string) {
  const b = await Chrome.start(pathToFileURL(resolve(page)).href, readFileSync(script, "utf8")), status = () => b.js<string>("document.getElementById('status').textContent");
  const shot = async (name: string) => { if (shots) writeFileSync(`${shots}/${name}.png`, await b.shot()); };
  const loaded = (n: number) => b.until(`fake.opens === ${n} && document.getElementById('status').textContent.includes('read from')`), parts = () => b.js<P[]>(PARTS);
  const quiet = async () => { for (let k = 0; k < 2; k++) await b.js("new Promise((r) => setTimeout(r, 12))"); };       // versturen is klaar
  try {
    await b.js("direk.session.autosave = false");      // (bewaren: pagedaisy.ts)
    // ---- verbinden ----
    check("zonder poort", (await status()).includes("click Connect"), await status());
    await b.js("ready.then(() => { fake.lose = 3; fake.plug(); })");      // met drie verloren berichten
    check("verbindt vanzelf bij connect en leest de patch", await loaded(1), await status());
    check("vraagt opnieuw wat ontbrak", (await b.js<number>("direk.session.log.retries")) > 0);
    await b.js("fake.report()");
    check("tekent de patch", await b.until("direk.view.front"));
    await quiet();
    await shot("bediening");

    // ---- elke bediening, ook in de geopende modules ----
    let used = 0;
    const kinds = new Set<string>(), everything = async (where: string) => {
      for (const { id } of await parts()) {
        const get = async () => (await parts()).find((p) => p.id === id)!, p = await get(), [x, y, w, h] = p.at, cx = x + w / 2, cy = y + h / 2, name = `${where} ${p.w}${p.stepped ? " met standen" : ""} ${id}`;
        await b.js("fake.commands.length = 0");
        if (p.level || p.w === "meter") {              // toont alleen: slepen schuift de patch en verandert niets
          await b.mouse("Pressed", cx, cy);
          await b.mouse("Released", cx, cy);
          await quiet();
          check(`${name} is niet te bedienen`, (await b.js<number>("fake.commands.length")) === 0);
          continue;
        }
        used++;
        kinds.add(p.w + (p.stepped ? "+" : ""));
        let want = NaN;
        const press = () => b.mouse("Pressed", cx, cy), release = (rx = cx, ry = cy) => b.mouse("Released", rx, ry);
        if (p.w === "slider") {
          const wide = w > h, [sx, sy] = wide ? [x + w * 0.2, cy] : [cx, y + h * 0.8], [ex, ey] = wide ? [x + w * 0.7, cy] : [cx, y + h * 0.3];
          await b.mouse("Pressed", sx, sy);
          await b.mouse("Moved", ex, ey);
          await release(ex, ey);
          const [lo, hi] = p.lims!;
          want = p.stepped ? Math.floor(0.7 * (hi + 1)) : lo + 0.7 * (hi - lo);
        } else if (p.w === "knob") {
          const up = p.val - p.lims![0] > (p.lims![1] - p.lims![0]) / 2 ? -1 : 1;
          await press();
          await b.mouse("Moved", cx, cy - 30 * up);
          await release(cx, cy - 30 * up);
          want = p.val + up * 0.2 * (p.lims![1] - p.lims![0]);
        } else if (p.w === "num") {
          const dy = p.lims && p.val >= p.lims[1] ? 20 : -20;
          await press();
          await b.mouse("Moved", cx, cy + dy);
          await release(cx, cy + dy);
          await quiet();
          const dragged = (await get()).val;
          check(`${name} slepen`, dragged !== p.val, [p.val, dragged]);
          await press();
          await release();
          for (const k of ["9", "9", "Backspace", ".", "5", "Enter"]) await b.key(k);
          want = p.lims ? Math.min(9.5, p.lims[1]) : 9.5;
        } else if (p.w === "toggle") {
          await press();
          await release();
          want = p.val ? 0 : 1;
        } else if (p.w === "trigger") {
          await press();
          await release();
        } else {
          await press();
          await quiet();
          const down = await get();
          check(`${name} ingedrukt`, down.val === 1 && down.mcu === 1, down);
          await release();
          want = 0;
        }
        await quiet();
        const now = await get(), commands = await b.js<string>("JSON.stringify(fake.commands)");
        check(`${name} verstuurd`, commands !== "[]");
        if (p.w === "trigger") continue;
        const got = p.stepped || now.w !== "slider" ? now.val === want || near(now.val, want) : Math.abs(now.val - want) <= 0.03 * Math.abs(p.lims![1] - p.lims![0]);   // (een schuif: op een pixel na)
        check(`${name} stand`, got, [now.val, want]);
        check(`${name} op de MCU`, now.cell >= 0 && near(now.mcu, now.val), [now.mcu, now.val]);
      }
    };
    await everything("hoofdpatch");
    const open = async (text: string) => {
      const spot = await b.js<number[]>(`(() => { const v = direk.view, b = direk.scene.boxes.find((b) => b.lines[0] === ${JSON.stringify(text)}); return [(b.at[0] + 12) * v.z + v.x, (b.at[1] + 8) * v.z + v.y + 34]; })()`);
      for (const t of ["Pressed", "Released"] as const) await b.mouse(t, spot[0], spot[1], { modifiers: 2 });
      await quiet();
    };
    const crumbs = () => b.js<string>("document.getElementById('path').textContent");
    for (const [name, ...inner] of [["mix", "diep"], ["poort"], ["i"]]) {
      const all = [name, ...inner];
      for (const [k, n] of all.entries()) {
        const text = await b.js<string>(`direk.scene.boxes.map((b) => b.lines[0]).find((t) => t?.split(" ").includes(${JSON.stringify(n)}))`);
        await open(text);
        check(`${n} geopend`, (await crumbs()).endsWith(text), await crumbs());
        if (k === all.length - 1 || n === "mix") await everything(all.slice(0, k + 1).join("/"));
        await shot(`in-${n}`);
      }
      for (const _ of all) { await b.key("Escape"); await b.key("Escape"); }        // (de eerste heft de selectie op)
      check(`${name}: Esc gaat terug`, (await crumbs()) === "bediening.direk", await crumbs());
    }
    check("alle soorten bediening geweest", kinds.size === 7, [...kinds]);

    // ---- niets bewaard, en de MCU houdt precies wat de pagina laat zien ----
    const values = async () => (await b.js<string>("direk.patchText()")).replace(/("val": )([-\d.e+]+)/g, (_, k, v) => k + Math.fround(Number(v))),      // (de MCU rekent met float32)
      before = await values();
    await b.js("fake.unplug()");
    check("meldt dat de verbinding weg is", await b.until("document.getElementById('connect').textContent === 'Connect'"), await status());
    await b.js("fake.plug(false)");                    // zonder gebeurtenis: hij zoekt zelf
    check("verbindt zelf opnieuw", await loaded(2), await status());
    const after = await values(), diff = before.split("\n").map((l, k) => [l, after.split("\n")[k]]).filter(([x, y]) => x !== y);
    check("dezelfde standen na opnieuw lezen", before === after, diff.slice(0, 5));

    // ---- de MCU zet zelf standen (MIDI-learn) ----
    const learned = await b.js<number>("direk.session.compiled.views.get(3)");
    await b.js(`fake.cells[${learned}] = 2.5; fake.commands.length = 0; fake.report()`);
    await quiet();
    const slider = (await parts()).find((p) => p.id === "3:3")!, knob = (await parts()).find((p) => p.id === "4:4")!, [kx, ky] = [knob.at[0] + knob.at[2] / 2, knob.at[1] + knob.at[3] / 2];
    check("een stand van MIDI loopt mee", slider.val === 2.5, slider);
    await b.mouse("Pressed", kx, ky);
    await b.mouse("Moved", kx, ky - 10);
    await b.mouse("Released", kx, ky - 10);
    await quiet();
    check("en wordt niet teruggestuurd", (await b.js<number>(`fake.cells[${learned}]`)) === 2.5 && (await b.js<number>("fake.commands.length")) === 1, await b.js("fake.commands.length"));
    check("nooit iets bewaard of gewist", (await b.js<number>("fake.touched")) === 0);

    // ---- verbreken, bezet, een ander programma op de MCU ----
    const click = (id: string) => b.js(`document.getElementById("${id}").click()`);
    const connect = () => b.js(`document.getElementById("connect").click(), document.querySelector('#menu [data-what="target:daisy"]').click()`);
    const look = () => b.js<string>("['connect', 'aan', 'leave'].filter((i) => !document.getElementById(i).hidden).join() + (document.getElementById('connect').classList.contains('klaar') ? ' klaar' : '')");
    check("verbonden: Verbreken is een eigen knop", (await look()).startsWith("aan,leave"), await look());
    await click("leave");
    check("verbreken", await b.until("!direk.link.connected"));
    await new Promise((r) => setTimeout(r, 2300));
    check("blijft na Verbreken los", (await b.js<number>("fake.opens")) === 2);
    check("de Daisy zit er nog: Verbinden licht op", (await look()) === "connect klaar", await look());
    await b.js("fake.busy = true");
    await connect();
    check("zegt dat de poort bezet is", await b.until("document.getElementById('status').textContent.includes('using it')"), await status());
    await b.js("fake.busy = false");
    check("en verbindt zodra hij vrij is", await loaded(3), await status());
    await b.js("for (let k = 0; k < 2; k++) fake.stats(0, 3)");
    check("leest opnieuw als het programma op de MCU anders is", await b.until("direk.session.dump !== null || fake.commands.length > 5"), await status());

    for (let k = 0; k < 3; k++) {
      await click("leave");
      check("nog eens verbreken", await b.until("!direk.link.connected && !document.getElementById('connect').hidden"), await status());
      await connect();
      check("en weer verbinden", await loaded(4 + k), await status());
    }

    // ---- een bestand: alleen op het scherm ----
    const text = await values();
    await b.until("direk.session.dump === null");
    await b.js(`fake.commands.length = 0; direk.openText(${JSON.stringify(text)}, "los.direk")`);
    check("een bestand komt er net zo weer uit", (await values()) === text);
    const t = await b.js<{ x: number; y: number }>("(() => { const v = direk.view, p = direk.scene.boxes.find((b) => b.widget === 'toggle'); return { x: (p.at[0] + 10) * v.z + v.x, y: (p.at[1] + 10) * v.z + v.y + 34 }; })()");
    await b.mouse("Pressed", t.x, t.y);
    await b.mouse("Released", t.x, t.y);
    await quiet();
    check("bedienen van een bestand verandert het scherm, niet de Daisy", (await values()) !== text && (await b.js<number>("fake.commands.length")) === 0);

    // ---- 2048 boxen en 3000 draden ----
    const nodes: object[] = [], wires: number[][] = [];
    for (let i = 0; i < 2048; i++) nodes.push({ id: i + 1, type: i % 8 ? "*" : ["knob", "slider", "toggle", "num"][(i >> 3) % 4], pos: [(i % 64) * 90, (i >> 6) * 120] });
    for (let slot = 0; slot < 2; slot++) for (let i = 1; i < 2048 && wires.length < 3000; i++) if (i % 8) wires.push([1 + ((i * 37 + slot * 11) % 2048), 0, i + 1, slot]);
    await b.js(`direk.openText(${JSON.stringify(JSON.stringify({ format: "direk", version: 6, nodes, wires }))}, "groot.direk")`);
    check("3000 draden", (await b.js<number>("direk.scene.wires.length")) === 3000);
    for (const [name, step] of [["schuiven", "v.x += Math.sin(n / 9) * 4"], ["zoomen", "v.zoom(Math.exp(Math.sin(n / 40) / 30), 600, 400)"], ["dichtbij schuiven", "n || (v.z = 1); v.x -= 30; v.y -= 12"]]) {
      const ms = await b.js<number>(`new Promise((ok) => { const v = direk.view, js = []; let n = 0; const f = () => { ${step}; const a = performance.now(); v.draw(); js.push(performance.now() - a); ++n < 60 ? requestAnimationFrame(f) : ok(js.sort((a, b) => a - b)[54]); }; requestAnimationFrame(f); })`);
      check(`groot ${name}: ${ms.toFixed(1)} ms per beeld`, ms < 8 * SLOW);  // (een beeld is 16,7 ms; beelden per seconde tellen kan niet betrouwbaar als alle tests tegelijk draaien)
    }
    // alle draden veranderen de hele tijd: zoveel gloed als er mogen
    const ms = await b.js<number>(`new Promise((ok) => { const v = direk.view, s = v.values, old = Object.getOwnPropertyDescriptors(s), js = []; let n = 0; v.fit();
      Object.defineProperties(s, { live: { value: true, configurable: true }, compiled: { value: { outCell: new Map() }, configurable: true }, cells: { value: () => [0], configurable: true }, moved: { value: () => performance.now(), configurable: true } });
      const flow = v.drawFlow; v.drawFlow = (...a) => { const t = performance.now(); flow.apply(v, a); js.push(performance.now() - t); };      // (alleen de gloed: in de rest wacht de browser soms op het scherm)
      const f = () => { v.draw(); if (++n < 120) return requestAnimationFrame(f); delete v.drawFlow; window.gloed = v.flowing().reduce((t, x) => t + x.run.glows.length, 0); Object.defineProperties(s, old); v.flows = null; ok(js.slice(60).sort((a, b) => a - b)[54]); }; requestAnimationFrame(f); })`);
    check(`3000 draden met gloed: ${ms.toFixed(1)} ms per beeld`, ms < 8 * SLOW && (await b.js<number>("gloed")) >= 3000, await b.js("gloed"));
    console.log(`3000 draden met ${await b.js("gloed")} gloed: ${ms.toFixed(1)} ms per beeld`);
    await b.until("[...direk.view.front.tiles].length > 5");
    await shot("groot");
    check("geen fouten in de pagina", !b.errors.length, b.errors);
    check("geen verzoeken naar buiten", b.requests.every((u) => /^(file|blob|data):/.test(u)), b.requests);
    console.log(bad ? `${bad} van ${checks} controles mislukt` : `${checks} controles goed, ${used} keer bediening`);
  } finally { await b.stop(); }
  return bad ? 1 : 0;
}
main(process.argv[2], process.argv[3], process.argv[4]).then((c) => process.exit(c), (e) => { console.log("FOUT", e.stack); process.exit(1); });
