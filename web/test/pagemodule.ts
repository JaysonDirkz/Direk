/** Modules in de webpagina, met echte muis en toetsen: openen en Terug, een aansluiting een naam geven, een box erin slepen en er met U weer uit,
 *  bediening van buiten verzetten met Ctrl+slepen, en dat er een menu tegelijk open staat.   node pagemodule.mjs Direk.html fakedaisy.js */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { Chrome } from "./chrome";

let bad = 0, checks = 0;
function check(what: string, ok: boolean, more: unknown = "") {
  checks++;
  if (!ok && ++bad) console.log(`FOUT ${what}`, more);
}
const CTRL = { modifiers: 2 };

async function main(page: string, script: string) {
  const b = await Chrome.start(pathToFileURL(resolve(page)).href, readFileSync(script, "utf8")), js = b.js.bind(b);
  type XY = [number, number];
  const seen = (id: string) => js<boolean>(`!!document.getElementById("${id}") && !document.getElementById("${id}").hidden`);
  const at = (x: number, y: number) => js<XY>(`[${x} * direk.view.z + direk.view.x, ${y} * direk.view.z + direk.view.y + 34]`);
  const rect = (uid: number) => js<number[]>(`direk.cv.rect(${uid})`);
  const drag = async (from: XY, to: XY, more = {}) => {
    await b.mouse("Pressed", ...from, more);
    for (const f of [0.3, 0.7, 1]) await b.mouse("Moved", from[0] + (to[0] - from[0]) * f, from[1] + (to[1] - from[1]) * f, { buttons: 1, ...more });
    await b.mouse("Released", ...to, more);
  };
  const tap = async (p: XY, more = {}) => { await b.mouse("Pressed", ...p, more); await b.mouse("Released", ...p, more); };
  const key = async (name: string) => {
    for (const t of ["keyDown", "keyUp"]) await b.cmd("Input.dispatchKeyEvent", { type: t, key: name, code: /^[a-z]$/i.test(name) ? `Key${name.toUpperCase()}` : name, windowsVirtualKeyCode: name.length === 1 ? name.toUpperCase().charCodeAt(0) : { Enter: 13, Escape: 27, Tab: 9 }[name] });
  };
  /** Een box zonder venster gemaakt (dat test pageedit.ts); geeft zijn nummer. */
  const make = (text: string, x: number, y: number) => js<number>(`(() => { direk.run(() => { direk.cv.newBox(${x}, ${y}); direk.cv.finishEdit(${JSON.stringify(text)}); }); return Math.max(...direk.cv.graph.nodes.keys()); })()`);
  const link = (from: number, to: number, k = 0) => js(`direk.run(() => { const cv = direk.cv; cv.mouseDown(...cv.outletAt(${from}, 0)); cv.mouseMove(-50, -50); cv.mouseUp(...cv.inletAt(${to}, ${k})); })`);
  const inner = (uid: number) => js<string[]>(`[...direk.cv.graph.nodes.get(${uid}).sub.nodes.values()].map((n) => (n.type === 56 ? "noise" : "iets"))`);
  try {
    // ---- een module met een schuif, van buiten ----
    const noise = await make("noise", 100, 60), mod = await make("doos in(0) * 2", 100, 260), out = await make("audio.out 0", 100, 520);
    await link(noise, mod);
    await link(mod, out);
    check("een module met draden", (await js<number>("direk.cv.graph.links.length")) === 2);
    await js(`direk.run(() => direk.cv.enter(${mod}))`);
    await make("slider 0 1 volume", 300, 60);
    await make("slider 0 1 toon", 400, 60);
    check("Terug staat er in een module", await seen("terug"));
    await js('document.getElementById("terug").click()');
    check("en gaat eruit", (await js<number>("direk.cv.path.length")) === 0 && !(await seen("terug")));

    // ---- een aansluiting een naam geven ----
    const pin = await at(...(await js<XY>(`direk.cv.inletAt(${mod}, 0)`)));
    await tap(pin);
    await tap(pin, { clickCount: 2 });
    check("dubbelklik op een ingang: tekstveld", await seen("tekst"));
    await b.cmd("Input.insertText", { text: "geluid" });
    await key("Enter");
    check("de ingang heet zo", (await js<string>(`[...direk.cv.graph.nodes.get(${mod}).sub.nodes.values()].map((n) => n.args.join(" ")).join()`)).includes("geluid"));

    // ---- bediening van buiten verzetten ----
    const parts = () => js<number[][]>(`[...direk.cv.box(${mod}).spots.values()]`), p0 = await parts();
    const spot = async (p: number[], dx = 0, dy = 0) => at(p[0] + p[2] / 2 + dx, p[1] + p[3] / 2 + dy);
    const places = () => js<string>(`JSON.stringify([...direk.cv.graph.nodes.get(${mod}).sub.nodes.values()].map((n) => n.pos ?? [n.x, n.y]))`), inside = await places();
    await drag(await spot(p0[1]), await spot(p0[1], 0, 90), CTRL);
    const p1 = await parts();
    check("Ctrl+slepen verzet een schuif in de box", p0.length === 2 && JSON.stringify(p0) !== JSON.stringify(p1), [p0, p1]);
    check("en niet in de module zelf", (await places()) === inside);

    // ---- een box erin slepen, en er met U weer uit ----
    const n0 = await rect(noise), m = await rect(mod);
    await drag(await at(n0[0] + 5, n0[1] + 5), await at(m[0] + 8, m[1] + 8));
    check("erin gesleept", !(await js<boolean>(`direk.cv.graph.nodes.has(${noise})`)) && (await inner(mod)).includes("noise"), await inner(mod));
    check("compileert nog", !(await js<number>("direk.view.hand.bad.size")));
    await js(`direk.run(() => { direk.cv.enter(${mod}); direk.cv.sel = new Set([[...direk.cv.graph.nodes].find(([, n]) => n.type === 56)[0]]); })`);
    await key("u");
    const back = await js<string>(`(() => { while (direk.cv.path.length) direk.run(() => direk.cv.leave()); const g = direk.cv.graph, u = [...g.nodes].find(([, n]) => n.type === 56)?.[0]; return u === undefined ? "weg" : String(g.links.some((l) => l[0] === u)); })()`);
    check("U: eruit, met zijn draad", back === "true" && !(await inner(mod)).includes("noise"), back);

    // ---- bediening van buiten aanpassen en een naam geven ----
    const field = (t: string) => js(`(() => { const a = document.getElementById("tekst"); a.value = ${JSON.stringify(t)}; a.setSelectionRange(a.value.length, a.value.length); a.dispatchEvent(new Event("input")); })()`), text = () => js<string>("document.getElementById('tekst').value");
    const widgets = (u: number) => js<string>(`[...direk.cv.graph.nodes.get(${u}).sub.nodes.values()].filter((n) => n.label).map((n) => n.args.slice(0, 2).join(" ") + " " + n.label).join()`), help = () => js<string>("(() => { const h = document.getElementById('argumenten'); return h.hidden ? '' : h.textContent; })()");
    const twin = await js<number>(`(() => { const cv = direk.cv; cv.sel = new Set([${mod}]); direk.run(() => cv.paste(cv.copy(), null)); return Math.max(...cv.graph.nodes.keys()); })()`);
    const on = async (k: number) => at(...(await js<XY>(`(() => { const [x, y, w, h] = direk.cv.box(${mod}).items[${k}].at; return [x + w / 2, y + 5]; })()`)));
    const steps = await js<number>("direk.cv.steps[0]"), was = await widgets(mod), first = (await js<string>(`direk.cv.box(${mod}).items[0].n.label`)), p = await on(0);
    await tap(p);
    await tap(p, { clickCount: 2 });
    check("dubbelklik op een schuif in een module: zijn tekst", (await text()) === `slider 0 1 ${first}`, await text());
    check("met uitleg, ook zonder typen", (await help()).startsWith("slider min=0 max=1"), await help());
    await field("slider 0 ");
    check("en na een spatie: het argument van nu", (await help()).includes("max: bovenkant") && (await js("document.querySelector('#argumenten u').textContent")) === "max=1", await help());
    await field("slider 0 5 sterkte");
    await b.cmd("Input.dispatchKeyEvent", { type: "keyDown", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
    check("de schuif in de module is veranderd", (await widgets(mod)).includes("0 5 sterkte") && !(await widgets(mod)).includes(first), [was, await widgets(mod)]);
    check("in elke module met die naam, in een stap", twin !== mod && (await widgets(twin)) === (await widgets(mod)) && (await js<number>("direk.cv.steps[0]")) === steps + 1 && (await js<number>("direk.cv.path.length")) === 0, [mod, twin, await widgets(twin)]);
    await js(`direk.run(() => { const cv = direk.cv, [x, y] = [cv.box(${mod}).items[0].at[0] + 9, cv.box(${mod}).items[0].at[1] + 5]; window.keuzes = cv.menuAt(x, y); cv.do("name"); })`);
    check("Naam geven: alleen de naam", (await js<string>("keuzes.join()")).includes("part_edit,name") && (await text()) === "sterkte", [await js("keuzes.join()"), await text()]);
    await field("kracht");
    await key("Enter");
    check("de nieuwe naam", (await widgets(mod)).includes("0 5 kracht"), await widgets(mod));
    await js("direk.run(() => { direk.cv.undo(); direk.cv.undo(); })");
    check("en terug", (await widgets(mod)) === was && (await widgets(twin)) === was, await widgets(mod));

    // ---- USB-audio staat uit ----
    check("zonder usb-box geen melding", !(await seen("usbuit")));
    await make("usb.in 3", 500, 500);
    check("een usb-box terwijl het uit staat: een knop", await seen("usbuit"));
    await js("document.getElementById('usbuit').click()");
    check("een klik zet het aan, met genoeg kanalen", !(await seen("usbuit")) && (await js<number>("direk.session.settings.usb_in")) > 3);

    // ---- een menu tegelijk ----
    const press = async (id: string) => tap(await js<XY>(`(() => { const r = document.getElementById("${id}").getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`));
    for (const [first, then] of [["settings", "file"], ["settings", "edit"], ["file", "settings"]]) {
      await press(first);
      await press(then);
      const open = [await seen("instellingen"), await seen("menu")];
      check(`${first} en dan ${then}: een open`, open[0] === (then === "settings") && open[1] !== open[0], open);
      await press(then);
      check(`${then} nog eens: dicht`, !(await seen("instellingen")) && !(await seen("menu")));
    }
    await press("settings");
    check("de knop blijft ingedrukt", await js<boolean>("document.getElementById('settings').classList.contains('open')"));
    await js("document.querySelector('#instellingen .dicht').click()");
    check("het kruisje sluit het venster", !(await seen("instellingen")) && (await b.until("!document.getElementById('settings').classList.contains('open')")));
    check("geen fouten in de pagina", !b.errors.length, b.errors);
    console.log(bad ? `${bad} van ${checks} controles mislukt` : `${checks} controles goed`);
  } finally { await b.stop(); }
  return bad ? 1 : 0;
}
main(process.argv[2], process.argv[3]).then((c) => process.exit(c), (e) => { console.log("FOUT", e.stack); process.exit(1); });
