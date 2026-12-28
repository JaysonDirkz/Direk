/** De webpagina van Direk: een patch bekijken, bedienen en bewerken, op de Daisy of uit een bestand. Alles zit in een HTML-bestand (tools/build_web.py). */
import { dumps, Graph, GraphError, LIM, loads, SETTINGS, typeOf, type GraphDict } from "./core";
import { Canvas } from "./edit/mouse";
import { Hands } from "./hands";
import { Link, type SerialLike } from "./link";
import { contextMenu, editMenu, Menu } from "./menu";
import { countBoxes, Session } from "./session";
import { TextField } from "./textfield";
import { tip } from "./tips";
import { Renderer, type Hand } from "./view/draw";
import { limitsOf, tagRect, valueOf, type Part, type Scene } from "./view/layout";
import { textOf } from "./view/text";

const $ = <T extends HTMLElement = HTMLButtonElement>(id: string) => document.getElementById(id) as T;
interface FileHandle { name: string; getFile(): Promise<File>; createWritable(): Promise<{ write(t: string): Promise<void>; close(): Promise<void> }> }
interface Pickers { showOpenFilePicker?(o: object): Promise<FileHandle[]>; showSaveFilePicker?(o: object): Promise<FileHandle> }
const pickers = window as unknown as Pickers, serial = (navigator as unknown as { serial?: SerialLike }).serial;
const KIND = [{ description: "Direk-patch", accept: { "application/json": [".direk"] } }];

// ---- wat je ziet ------------------------------------------------------------------------------------------------------------
const cv = new Canvas(), hand: Hand = { mouse: null, keys: {}, hover: null, unit: 0, bad: new Set() }, NEW = "patch.direk";
let name = NEW, settings: Partial<GraphDict> = {};
let own = false;                                       // zelf geopend of nieuw gemaakt: gaat alleen met de knop naar de Daisy
let mine = false;                                      // staat op de Daisy door de knop: wat hier staat is de goede versie
let saved: unknown = null;                             // de stand van ongedaan maken toen hij het laatst bewaard was
let views: [number, number, number][] = [];            // hoe je in de patches daarboven keek
let link: Link | null = null;

function status(text: string, bad = false) {
  $("status").textContent = $("status").title = text;
  $("status").className = bad ? "fout" : "";
}
let queued = false;
function redraw() {
  if (queued) return;
  queued = true;
  requestAnimationFrame(() => {
    queued = false;
    view.draw();
    field.place();
    showTip();
  });
}

const session = new Session(() => link, {
  patch(g, file) {
    if (own || (g && (cv.edited || mine))) return null;
    if (!g) return cv.root.nodes.size ? null : cv.root;
    show(g, file, session.settings);
    return g;
  },
  edited: () => cv.edited || mine,
  problem(e) {
    hand.bad = new Set(e ? cv.scene().boxes.filter((b) => b.fid === (e.innerUid ?? e.uid) || (!cv.path.length && b.uid === e.uid)).map((b) => b.uid) : []);
    if (e) status(`${e.message}${session.live ? " (de vorige versie blijft spelen)" : ""}`, true);
    else if (wrong) status(session.live ? "de patch klopt weer en draait op de Daisy" : "de patch klopt weer");
    wrong = !!e;
    if (scene) view.show(scene);                       // de soort draden kan veranderd zijn
    redraw();
  },
  live: buttons, values: redraw, status,
  looking(): number[] {                                          // ook de uitgang onder de muis: die heeft misschien geen draad
    const h = hand.hover, f = h?.k === "outlet" && cv.graph.nodes.has(h.uid) ? cv.box(h.uid).fid : null, c = f === null ? undefined : session.compiled?.outCell.get(f);
    return c === undefined ? view.looking() : [...view.looking(), c];
  },
  stats(text, bad) { $("stats").textContent = text; $("stats").className = bad ? "fout" : ""; },
});
let wrong = false, scene: Scene | null = null;
/** De thread voor de tegels; script en lettertype staan in de pagina zelf. */
const data = (id: string) => $(id).textContent!, bytes = (b64: string) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)).buffer;
const font = new FontFace("DirekMono", bytes(data("font"))), tiles = new Worker(URL.createObjectURL(new Blob([data("tiles")], { type: "text/javascript" })));
tiles.postMessage({ font: bytes(data("font")) });
document.fonts.add(font);
const view = new Renderer($<HTMLCanvasElement>("c"), {
  get compiled() { return session.compiled; }, get live() { return session.live; }, get flashed() { return session.flashed; },
  view: (f, extra) => session.view(f, extra), cells: (g, l) => session.wireCells(g, l), moved: (c) => session.moved[c] ?? -Infinity,
}, cv, hand, tiles, redraw);
const field = new TextField($<HTMLTextAreaElement>("tekst"), $("keuze"), cv, view, run), menu = new Menu($("menu"), choose);

/** Een andere patch op het scherm. Is het dezelfde als net (opnieuw verbonden), dan blijf je kijken waar je was. */
function show(g: Graph, file: string, more: Partial<GraphDict>) {
  const again = file === name && shape(g) === shape(cv.root), path = again ? [...cv.path] : [], at = [view.x, view.y, view.z];
  cv.setGraph(g);
  cv.maxNodes = LIM.out_cells;
  name = file;
  settings = more;
  saved = null;
  mine = false;
  if (!again) views = [];
  for (const u of path) cv.enter(u);
  shown.path = String(path);
  refresh(true);
  if (again) [view.x, view.y, view.z] = at;
  else view.fit();
}
const shape = (g: Graph): string => [...g.nodes].map(([u, n]) => `${u}:${n.type}${n.sub ? `(${shape(n.sub)})` : ""}`).join();
const unsaved = () => saved !== cv.mark;

function buttons() {
  $("daisy").hidden = $("send").hidden = session.live || !link?.connected;
}

/** De kruimels en de tekening bijwerken na een wijziging. */
const shown = { path: "", version: -1, crumbs: "", msg: "" };
function refresh(all = false) {
  const path = String(cv.path);
  if (path !== shown.path) {                           // een subpatch in of uit
    const deeper = cv.path.length > (shown.path ? shown.path.split(",").length : 0);
    if (deeper) views.push([view.x, view.y, view.z]);
    scene = cv.scene();
    view.show(scene);
    if (deeper) view.fit();
    else {
      while (views.length > cv.path.length + 1) views.pop();
      const at = views.pop();
      if (at) [view.x, view.y, view.z] = at;
      else view.fit();
    }
    shown.path = path;
  } else if (all || cv.version !== shown.version) view.show((scene = cv.scene()));
  shown.version = cv.version;
  crumbs();
  redraw();
}
function crumbs() {
  let g = cv.root;
  const texts = [`${name}${unsaved() ? " *" : ""}`, ...cv.path.map((uid) => { const n = g.node(uid); g = n.sub!; return textOf(n, typeOf(n)); })], key = texts.join("\n");
  if (key === shown.crumbs) return;
  shown.crumbs = key;
  $("path").replaceChildren(...texts.flatMap((t, k) => {
    const b = document.createElement("button");
    b.textContent = t;
    b.onclick = () => run(() => { while (cv.path.length > k) cv.leave(); });
    return k ? ["/", b] : [b];
  }));
}

/** Voert een bewerking uit en laat de gevolgen zien: op het scherm en op de Daisy. Gaat er iets mis, dan blijft de patch zoals hij was. */
function run(f: () => unknown) {
  let error: Error | null = null;
  shown.msg = cv.msg;
  try { f(); } catch (e) {
    cv.rollback();
    error = e as Error;
    if (!(e instanceof GraphError)) reportError(e);
  }
  let structure = false;
  for (const c of cv.takeChanges()) {
    if (c.k === "value") session.value(c.n, c.click);
    else structure = true;
  }
  if (structure) {
    session.root = cv.root;                            // (ongedaan maken geeft een nieuwe)
    session.edited();
  }
  const d = cv.drag, held = d && "ref" in d ? cv.part(d.ref) : null;
  session.held = held?.fid ?? null;
  refresh();
  field.sync();
  if (error) status(error.message, true);
  else if (cv.msg && cv.msg !== shown.msg) status(cv.msg);
}

/** Een keuze uit een menu of een sneltoets. */
function choose(what: string) {
  run(() => {
    const [x, y] = hand.mouse ?? view.world(view.width / 2, view.height / 2);
    if (what === "fit") return view.fit();
    if (what === "new") return cv.newBox(x, y);
    if (what === "fix") return cv.fixOverlaps() || (cv.msg = "er overlappen geen boxen");
    if (what === "copy" || what === "cut") {
      const text = cv.copy();
      if (text) void navigator.clipboard?.writeText(text).catch(() => {});       // (zonder klembord blijft plakken in deze pagina werken)
      if (text && what === "cut") cv.deleteSelection();
      return;
    }
    if (what === "paste") return cv.paste(null, menuAt);
    return cv.do(what);
  });
}
let menuAt: [number, number] | null = null;            // waar het menu geopend is: daar komt wat je plakt
new Hands(view, cv, hand, {
  run, choose, redraw,
  menu(items, e) {
    menuAt = items.length ? null : view.world(e.offsetX, e.offsetY);
    menu.show(contextMenu(items), e.clientX, e.clientY);
  },
  finish() {
    menu.close();
    if (cv.edit) run(() => cv.finishEdit(field.text));
  },
});
$("edit").onclick = () => {
  if (menu.open) return menu.close();
  const { items, off } = editMenu(cv), r = $("edit").getBoundingClientRect();
  menuAt = null;
  if (cv.edit) run(() => cv.finishEdit(field.text));
  menu.show(items, r.left, r.bottom + 4, off, $("edit"));
};
/** Het klembord van de computer: ook tussen twee vensters of editors. */
const typing = (e: Event) => e.target instanceof HTMLTextAreaElement;
for (const kind of ["copy", "cut"] as const) {
  addEventListener(kind, (e) => {
    if (typing(e)) return;
    e.preventDefault();
    run(() => {
      const text = cv.copy();
      if (text) e.clipboardData?.setData("text/plain", text);
      if (text && kind === "cut") cv.deleteSelection();
    });
  });
}
addEventListener("paste", (e) => {
  if (typing(e)) return;
  e.preventDefault();
  run(() => cv.paste(e.clipboardData?.getData("text/plain") ?? null, hand.mouse));
});

/** De uitleg verschijnt als de muis even stilstaat. */
let tipFor = "", tipTimer = 0, tipOn = false;
function showTip() {
  const h = cv.drag || cv.edit || menu.open ? null : hand.hover, key = h ? `${h.k}${"link" in h ? h.link : h.uid}${"slot" in h ? h.slot : "p" in h ? h.p.fid : ""}` : "";
  if (key !== tipFor) {
    tipFor = key;
    tipOn = false;
    clearTimeout(tipTimer);
    if (key) tipTimer = window.setTimeout(() => { tipOn = true; redraw(); }, h!.k === "link" ? 0 : 700);
  }
  const box = $("uitleg"), gone = h && (h.k === "link" ? !cv.hasLink(h.link) : !cv.graph.nodes.has(h.uid));
  box.hidden = !tipOn || !h || !!gone || !hand.mouse;
  if (box.hidden) return;
  const text = tip(cv, h!, (l) => session.wire(cv.graph, l), (f) => session.output(f)).join("\n"), [x, y] = hand.mouse!;
  if (box.textContent !== text) box.textContent = text;
  box.style.left = `${Math.min(x * view.z + view.x + 14, innerWidth - box.offsetWidth - 6)}px`;
  box.style.top = `${Math.min(y * view.z + view.y + view.canvas.offsetTop + 18, innerHeight - box.offsetHeight - 6)}px`;
}

// ---- verbinden ----------------------------------------------------------------------------------------------------------------
function offline(why: string, known: boolean) {
  $("connect").textContent = "Verbinden";
  $("stats").textContent = "";
  session.closed();
  buttons();
  redraw();
  status(`niet verbonden${why ? ` (${why})` : ""}: ${known ? "wacht op de Daisy" : "klik op Verbinden"}`, !!why && why !== "verbroken");
}
if (serial) {
  link = new Link(serial, {
    open() {
      $("connect").textContent = "Verbreken";
      buttons();
      session.opened();
    },
    frame: (cmd, p) => session.frame(cmd, p), closed: offline,
  });
  void link.look();
} else {
  $("connect").disabled = true;
  status("Deze browser kan niet met de Daisy praten: gebruik Chrome, Edge of Brave", true);
}

// ---- bestanden ----------------------------------------------------------------------------------------------------------------
function openText(text: string, file: string) {
  const data = loads(text), g = Graph.fromDict(data);
  own = true;
  show(g, file, Object.fromEntries(SETTINGS.filter((k) => data[k] !== undefined).map((k) => [k, data[k]])));
  status(`${file} geopend: ${countBoxes(g)} boxen (staat niet op de Daisy)${cv.msg ? `; ${cv.msg}` : ""}`);
  session.open(g, settings);
  run(() => {});
}
/** Mag wat er op het scherm staat weg? */
const mayLose = () => !unsaved() || confirm(`${name} is niet opgeslagen. Toch verdergaan?`);
/** Zonder keuzevenster voor bestanden (Firefox, Safari): een gewone knop en een download. */
function pickFile(): Promise<File> {
  return new Promise((ok) => {
    const i = Object.assign(document.createElement("input"), { type: "file", accept: ".direk" });
    i.onchange = () => i.files?.[0] && ok(i.files[0]);
    i.click();
  });
}
function download(text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  Object.assign(document.createElement("a"), { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
const patchText = () => dumps({ ...cv.root.toDict(), ...settings });

/** Een knop; annuleren in een keuzevenster is geen fout. */
function button(id: string, f: () => unknown) {
  $(id).onclick = async () => {
    try { await f(); } catch (e) {
      if (!["AbortError", "NotFoundError"].includes((e as Error).name)) status((e as Error).message, true);
    }
  };
}
button("connect", () => (link!.connected ? link!.leave() : link!.choose()));
button("new", () => {
  if (!mayLose()) return;
  own = true;
  show(new Graph(), NEW, {});
  session.open(cv.root, {});
  status("nieuwe patch: N of rechtsklikken maakt een box");
  run(() => {});
});
button("open", async () => {
  if (!mayLose()) return;
  const f = pickers.showOpenFilePicker ? await (await pickers.showOpenFilePicker({ types: KIND }))[0].getFile() : await pickFile();
  openText(await f.text(), f.name);
});
button("save", async () => {
  const done = () => { saved = cv.mark; refresh(); };
  if (!pickers.showSaveFilePicker) { download(patchText()); return done(); }
  const h = await pickers.showSaveFilePicker({ suggestedName: name, types: KIND }), w = await h.createWritable();
  await w.write(patchText());
  await w.close();
  ({ name } = h);
  done();
  status(`${h.name} opgeslagen`);
});
button("send", () => {
  if (!session.ready) return status("de Daisy is nog niet klaar", true);
  if (!session.start(cv.root)) return;
  own = false;
  mine = true;
  const want = settings.samplerate ?? 48000, block = settings.blocksize ?? 48, now = session.settings, differs = want !== (now.samplerate ?? 48000) || block !== (now.blocksize ?? 48);
  status(`${name} draait op de Daisy; wat je verandert gaat er meteen heen${differs ? `. De Daisy blijft op ${(now.samplerate ?? 48000) / 1000} kHz en blok ${now.blocksize ?? 48} (de patch vraagt ${want / 1000} kHz, blok ${block})` : ""}`, differs);
});
button("daisy", () => {
  if (!mayLose()) return;
  own = false;
  show(new Graph(), NEW, {});
  session.open(cv.root, {});
  session.read();
});
button("fit", () => { view.fit(); redraw(); });
addEventListener("beforeunload", (e) => { if (unsaved()) e.preventDefault(); });

function size() {
  const c = view.canvas;
  c.width = Math.round(c.clientWidth * view.dpr);
  c.height = Math.round(c.clientHeight * view.dpr);
  redraw();
}
addEventListener("resize", size);
size();
void font.load().then(redraw);

const partInfo = (p: Part) => {
  const plain = p.widget === "meter" || p.widget === "trigger";
  return { at: tagRect(p)[0], limits: plain ? null : limitsOf(p), value: plain ? 0 : valueOf(p) };
};
session.root = cv.root;
run(() => {});
Object.assign(window, { direk: { session, view, cv, run, choose, openText, patchText, partInfo, get link() { return link; }, get scene() { return scene; } } });      // voor de tests
