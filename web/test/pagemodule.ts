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
    check("geen fouten in de pagina", !b.errors.length, b.errors);
    console.log(bad ? `${bad} van ${checks} controles mislukt` : `${checks} controles goed`);
  } finally { await b.stop(); }
  return bad ? 1 : 0;
}
main(process.argv[2], process.argv[3]).then((c) => process.exit(c), (e) => { console.log("FOUT", e.stack); process.exit(1); });
