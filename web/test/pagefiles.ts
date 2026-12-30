/** Bestanden in de webpagina, met een nagemaakte schijf: los bestand, projectmap met modules/ (zoals test/test_subfiles.py), en erin slepen.
 *  node pagefiles.mjs Direk.html fakedaisy.js [map voor schermafdrukken] */
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { Chrome } from "./chrome";

let bad = 0, checks = 0;
function check(what: string, ok: boolean, more: unknown = "") {
  checks++;
  if (!ok && ++bad <= 30) console.log(`FOUT ${what}`, more);
}
/** In de pagina: een schijf in het geheugen, met dezelfde fouten als de browser geeft. */
const DISK = `(() => {
  const gone = () => { throw new DOMException("weg", "NotFoundError"); };
  let clock = 1000;
  class F {
    kind = "file"; text = ""; time = ++clock; writes = 0;
    constructor(name) { this.name = name; }
    async getFile() { return this.gone ? gone() : new File([this.text], this.name, { lastModified: this.time }); }
    async createWritable() { if (this.locked) throw new Error("geen toestemming"); let t = ""; return { write: async (x) => { t += x; }, close: async () => { this.set(t); this.writes++; } }; }
    async isSameEntry(o) { return o === this; }
    set(t) { this.text = t; this.time = ++clock; }
  }
  class D {
    kind = "directory"; all = new Map();
    constructor(name) { this.name = name; }
    async get(C, name, o) { const h = this.all.get(name); if (h) return h; if (!o?.create) gone(); const n = new C(name); this.all.set(name, n); return n; }
    getFileHandle(name, o) { return this.get(F, name, o); }
    getDirectoryHandle(name, o) { return this.get(D, name, o); }
    async *values() { yield* [...this.all.values()]; }
  }
  window.disk = new D("schijf");
  window.pick = null; window.said = []; window.answer = true; window.typed = "";
  window.showDirectoryPicker = window.showSaveFilePicker = async () => pick ?? (() => { throw new DOMException("toch niet", "AbortError"); })();
  window.showOpenFilePicker = async () => [pick];
  window.confirm = (t) => { said.push(t); return answer; };
  window.prompt = (t, v) => { said.push(t); return typed || v; };
  window.at = (path) => path.split("/").reduce((d, k) => d?.all.get(k), disk);
  window.F = F; window.D = D;
})();`;

async function main(page: string, script: string, shots?: string) {
  const b = await Chrome.start(pathToFileURL(resolve(page)).href, readFileSync(script, "utf8") + DISK), js = b.js.bind(b), until = b.until.bind(b), status = () => js<string>("document.getElementById('status').textContent");
  const shot = async (name: string) => { if (shots) writeFileSync(`${shots}/${name}.png`, await b.shot()); };
  const key = async (k: string, modifiers = 0) => { for (const type of ["keyDown", "keyUp"]) await b.cmd("Input.dispatchKeyEvent", { type, key: k, code: `Key${k.toUpperCase()}`, modifiers }); };
  const said = (text: string) => until(`document.getElementById('status').textContent.includes(${JSON.stringify(text)})`);
  /** Een keuze uit het menu Bestand. */
  const file = async (what: string) => { await js(`document.getElementById("file").click()`); await js(`document.querySelector('#menu [data-what="${what}"]').click()`); };
  /** Een box typen; geeft zijn nummer, of 0 met de melding in cv.msg. */
  const make = (text: string, x: number, y: number) => js<number>(`(() => { const cv = direk.cv; let ok; direk.run(() => { cv.newBox(${x}, ${y}); ok = cv.commitEdit(${JSON.stringify(text)}); }); if (!ok) { const m = cv.msg; direk.run(() => cv.cancelEdit()); cv.msg = m; return 0; } return Math.max(...cv.graph.nodes.keys()); })()`);
  const msg = () => js<string>("direk.cv.msg"), inside = async (uid: number, text: string) => { await js(`direk.run(() => direk.cv.enter(${uid}))`); await make(text, 300, 300); await js("direk.run(() => direk.cv.leave())"); };
  const state = (name: string, want: string) => until(`direk.states.get("${name}") === "${want}"`), echo = () => js<string>("at('A/modules/echo.direk').text"), count = (uid: number) => js<number>(`direk.cv.graph.node(${uid}).sub.nodes.size`);
  try {
    // ---- voorbeelden ----
    const list = () => js<string[]>("[...document.querySelectorAll('#menu button')].map((b) => b.firstChild.textContent)");
    await js("document.getElementById('examples').click()");
    const names = await list();
    check("menu Voorbeelden", names.length > 10 && names[0] === "Eerste geluid", names);
    await js("document.querySelector('#menu button').click()");
    check("een voorbeeld openen", (await said("Eerste geluid.direk geopend")) && (await js<number>("direk.cv.root.nodes.size")) > 5, await status());
    await make("noise", 900, 60);
    await js("said = []; answer = false; document.getElementById('examples').click()");
    await js("document.querySelectorAll('#menu button')[1].click()");
    check("vraagt het als er iets niet opgeslagen is", (await js<number>("said.length")) === 1 && (await status()).includes("Eerste geluid") && (await js<string>("document.getElementById('path').textContent")).startsWith("Eerste geluid"), await status());
    await js("answer = true; document.getElementById('examples').click()");
    await js("[...document.querySelectorAll('#menu button')].find((b) => b.textContent.startsWith('Mixer')).click()");
    check("een voorbeeld voor een bord kiest dat bord", await until("direk.patchText().includes('\"board\": \"dxc-mother\"')"));
    await js("document.getElementById('file').click()");
    await js("document.querySelector('#menu [data-what=file_new]').click()");
    await js("said = []");

    // ---- een los bestand ----
    const s = await make("slider 0 10", 60, 60);
    check("nog niet opgeslagen", (await js<string>("document.getElementById('path').textContent")).endsWith("*"));
    await js("pick = new F('los.direk')");
    await key("s", 2);
    check("Ctrl+S zonder bestand: kiezen en schrijven", (await said("los.direk opgeslagen")) && (await js<string>("pick.text")).includes('"slider"'), await status());
    check("opgeslagen", (await js<string>("document.getElementById('path').textContent")) === "los.direk");
    check("met de vernieuwsnelheid, zoals de Python-editor", (await js<string>("pick.text")).includes('"update_hz": 10'));
    await make("dac 0", 60, 300);
    await key("s", 2);
    check("nog eens Ctrl+S: hetzelfde bestand", await until("pick.writes === 2"));
    await js("direk.session.set({ blocksize: 16 })");
    check("een andere instelling is ook niet opgeslagen", (await js<string>("document.getElementById('path').textContent")).endsWith("*"));
    await js("answer = false; window.keep = direk.cv.root");
    await file("file_new");
    check("nieuw: eerst een vraag", (await js<string>("said.at(-1)")).includes("niet opgeslagen") && (await js("direk.cv.root === keep")), s);
    await js("answer = true; pick.locked = true");
    await key("s", 2);
    check("niet mogen schrijven wordt gemeld", await said("geen toestemming"), await status());
    await js("pick = null");
    await file("file_loose");
    check("annuleren is geen fout", (await status()).includes("geen toestemming"));

    // ---- een nieuw project ----
    await file("file_new");
    const ea = await make("echo wrap(in(0), , 100) * 0.5", 60, 60);
    await js("pick = disk; typed = 'A'");
    await file("file_as");
    check("nieuw project: map, patch en modules", (await said("opgeslagen met modules")) && (await js("!!at('A/A.direk') && !!at('A/modules/echo.direk')")), await status());
    check("module gelijk aan zijn bestand", await state("echo", "ok"));
    check("in het bestand geen standen of synced", !(await echo()).includes("synced") && (await js<string>("at('A/A.direk').text")).includes("synced"));
    await js("pick = at('A'); typed = 'A'; answer = false; direk.project.file = null");
    await file("file_as");
    check("bestaat al: eerst een vraag", (await until("said.at(-1).includes('bestaat al')")) && (await js<number>("at('A/A.direk').writes")) === 1);

    // ---- een tweede patch in hetzelfde project ----
    await js("answer = true");
    await file("file_new");
    await make("num", 60, 60);
    await js("pick = at('A'); typed = 'B'");
    await file("file_as");
    check("in een bestaand project", (await said("B.direk opgeslagen")) && (await js("!!at('A/B.direk') && !at('A/B')")), await status());
    await js("direk.run(() => direk.cv.newBox(300, 60))");
    await b.cmd("Input.insertText", { text: "ec" });
    check("suggesties uit modules", (await js<string>("document.getElementById('keuze').textContent")).includes("echo"));
    await js("direk.run(() => direk.cv.cancelEdit())");
    const eb = await make("echo", 300, 60);
    check("[echo] uit het bestand", eb > 0 && (await count(eb)) > 3 && (await state("echo", "ok")), await msg());
    await inside(eb, "+ 1");
    check("hier veranderd: lokaal", await state("echo", "lokaal"), await js("direk.states.get('echo')"));
    await key("s", 2);
    check("opslaan schrijft het bestand", (await state("echo", "ok")) && (await until("at('A/modules/echo.direk').writes === 2")));

    // ---- terug naar A: het bestand is nieuwer ----
    await js("pick = at('A')");
    await file("file_project");
    check("meer patches in de map: kiezen", await until("!document.getElementById('menu').hidden") && (await js<string>("document.getElementById('menu').textContent")) === "A.direkB.direk", await js("document.getElementById('menu').textContent"));
    await js("document.querySelector('#menu [data-what=\"file_pick:A.direk\"]').click()");
    check("A open, met de melding dat echo nieuwer is", (await said("echo (het bestand is nieuwer)")) && (await state("echo", "nieuwer")), await status());
    const before = await echo();
    const asked = () => js<number>("said.filter((t) => t.includes('Allemaal overschrijven')).length");
    await make("num", 400, 200);
    await js("said = []; answer = false");
    await key("s", 2);
    check("een nieuwer bestand: vraag, en bij nee niet overschreven", (await said("A.direk opgeslagen")) && (await echo()) === before && (await status()).includes("niet gelijk") && (await asked()) === 1, [await status(), await js("said")]);
    await key("s", 2);
    await new Promise((r) => setTimeout(r, 300));
    check("na nee niet elke keer opnieuw vragen", (await asked()) === 1 && (await echo()) === before);
    await shot("project-nieuwer");
    await js(`direk.cv.sel = new Set([${ea}]); window.menu = direk.cv.menuAt(...direk.cv.rect(${ea}).slice(0, 2).map((v) => v + 3))`);
    check("rechtsklikken: opnieuw laden en opslaan naar bestand", (await js<string>("menu.join()")).includes("sub_reload,sub_tofile"), await js("menu.join()"));
    await inside(ea, "* 3");
    check("ook hier veranderd: beide", await state("echo", "beide"));
    const mine = await count(ea);
    await js(`direk.cv.sel = new Set([${ea}]); direk.choose("sub_reload")`);
    check("opnieuw geladen", (await state("echo", "ok")) && (await msg()).includes("opnieuw geladen"), await msg());
    await key("z", 2);
    check("Ctrl+Z: weer de eigen versie", (await state("echo", "beide")) && (await count(ea)) === mine);
    await js(`direk.cv.sel = new Set([${ea}]); direk.choose("sub_tofile")`);
    check("opslaan naar bestand", (await state("echo", "ok")) && (await until("at('A/modules/echo.direk').writes === 3")), await status());
    await js(`(() => { const f = at("A/modules/echo.direk"); f.set(f.text.replace('"args": [100]', '"args": [50]').replace("100", "50")); })()`);
    check("een ander programma verandert het bestand: vanzelf nieuwer", await state("echo", "nieuwer"), await echo());
    await js("said = []; answer = true");
    await key("s", 2);
    check("ja: overschreven", (await state("echo", "ok")) && (await until("at('A/modules/echo.direk').writes === 4")) && (await asked()) === 1, [await status(), await js("said"), await js("at('A/modules/echo.direk').writes")]);
    await inside(ea, "* 7");
    await key("s", 2);
    check("daarna vanzelf, zonder vraag", (await state("echo", "ok")) && (await until("at('A/modules/echo.direk').writes === 5")) && (await asked()) === 1);
    await key("z", 2);
    check("Ctrl+Z na opslaan: gewoon hier veranderd", await state("echo", "lokaal"), await js("direk.states.get('echo')"));
    await key("s", 2);
    check("en dat gaat ook vanzelf", (await state("echo", "ok")) && (await until("at('A/modules/echo.direk').writes === 6")) && (await asked()) === 1);

    await js(`(() => { const f = at("A/modules/echo.direk"); f.set(f.text.replace("100", "60")); })()`);
    check("weer van buiten veranderd", await state("echo", "nieuwer"), await echo());
    await js("pick = at('A'); typed = 'A'");
    await file("file_as");
    check("opslaan als project: modules meteen overschreven, zonder die vraag", (await state("echo", "ok")) && (await until("at('A/modules/echo.direk').writes === 7")) && (await asked()) === 1, [await status(), await js("said"), await js("at('A/modules/echo.direk').writes")]);

    // ---- namen die al een bestand zijn ----
    await file("file_project");
    await until("!document.getElementById('menu').hidden");
    await js("document.querySelector('#menu [data-what=\"file_pick:A.direk\"]').click()");
    await said("A.direk geopend");
    await js("(() => { const cv = direk.cv; cv.sel = new Set(cv.graph.nodes.keys()); direk.run(() => cv.deleteSelection()); })()");
    check("[echo code] als echo al een bestand is: melding", !(await make("echo wrap(in(0), , 5)", 60, 60)) && (await msg()).includes("bestand"), await msg());
    check("[echo 1 + 2] (een parameter): melding", !(await make("echo 1 + 2", 60, 60)) && (await msg()).includes("module"), await msg());
    await js("(async () => { const f = await at('A/modules').getFileHandle('metro.direk', { create: true }); f.set(at('A/modules/echo.direk').text); })()");
    await until("direk.project.names().includes('metro')");
    const m = await make("metro", 60, 60);
    check("[metro] met een bestand metro: de module, niet de oude nodenaam", (await js(`!!direk.cv.graph.node(${m}).sub`)), await msg());

    // ---- erin slepen ----
    const drop = (what: string) => js(`(() => { const h = ${what}, e = new Event("drop", { cancelable: true }); e.dataTransfer = { items: [{ kind: "file", getAsFile: () => h.kind === "file" ? new File([h.text], h.name) : null, getAsFileSystemHandle: async () => h }] }; dispatchEvent(e); })()`);
    await drop("at('A/B.direk')");
    check("een bestand erin slepen", await said("B.direk geopend"), await status());
    check("dat is een los bestand", await js("!direk.project.active && direk.project.file === at('A/B.direk')"));
    await drop("at('A')");
    check("een projectmap erin slepen", await until("!document.getElementById('menu').hidden"));
    await js("document.querySelector('#menu [data-what=\"file_pick:B.direk\"]').click()");
    check("is het project", (await until("direk.project.active")) && (await until("document.getElementById('menu').hidden && direk.cv.root.nodes.size === 2 && !direk.session.dirty")));
    await new Promise((r) => setTimeout(r, 100));
    await drop("new F('plaatje.png')");
    check("iets anders: melding", await said("geen .direk-bestand"));
    await js("window.kapot = new F('kapot.direk'); kapot.set('{'); window.keep = direk.cv.root");
    await drop("kapot");
    check("een kapot bestand: melding, en de patch blijft", (await said("geen Direk-patch")) && (await js("direk.cv.root === keep && direk.project.active")), await status());
    check("geen fouten in de pagina", !b.errors.length, b.errors);
    console.log(bad ? `${bad} van ${checks} controles mislukt` : `${checks} controles goed`);
  } finally { await b.stop(); }
  return bad ? 1 : 0;
}
main(process.argv[2], process.argv[3], process.argv[4]).then((c) => process.exit(c), (e) => { console.log("FOUT", e.stack); process.exit(1); });
