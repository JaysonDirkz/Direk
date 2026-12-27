/** De webpagina van Direk: de patch op de Daisy (of uit een bestand) bekijken en bedienen. Alles zit in een HTML-bestand (tools/build_web.py). */
import { Device, dumps, Graph, loads, setAudio, SETTINGS, type Compiled, type GraphDict, type Uid, typeOf } from "./core";
import { Hands } from "./hands";
import { Link, type SerialLike } from "./link";
import { countBoxes, Session } from "./session";
import { Renderer, type Hand } from "./view/draw";
import { enter, layout, limitsOf, rootPlace, tagRect, valueOf, type Part, type Scene } from "./view/layout";
import { textOf } from "./view/text";

const $ = <T extends HTMLElement = HTMLButtonElement>(id: string) => document.getElementById(id) as T;
interface FileHandle { name: string; getFile(): Promise<File>; createWritable(): Promise<{ write(t: string): Promise<void>; close(): Promise<void> }> }
interface Pickers { showOpenFilePicker?(o: object): Promise<FileHandle[]>; showSaveFilePicker?(o: object): Promise<FileHandle> }
const pickers = window as unknown as Pickers, serial = (navigator as unknown as { serial?: SerialLike }).serial;
const KIND = [{ description: "Direk-patch", accept: { "application/json": [".direk"] } }];

// ---- wat je ziet ------------------------------------------------------------------------------------------------------------
let root: Graph | null = null, name = "", settings: Partial<GraphDict> = {}, fileCompiled: Compiled | null = null, scene: Scene | null = null;
let path: { uid: Uid; from: [number, number, number] }[] = [];       // de geopende subpatches, en hoe je daarboven keek
const hand: Hand = { held: null, hover: null, typing: null, focus: null };
let link: Link | null = null;

function status(text: string, bad = false) {
  $("status").textContent = $("status").title = text;
  $("status").className = bad ? "fout" : "";
}
let queued = false;
function redraw() {
  if (queued) return;
  queued = true;
  requestAnimationFrame(() => { queued = false; view.draw(); });
}

const session = new Session(() => link, {
  patch(g, file) {
    if (!session.detached) show(g, file, session.settings);
  },
  values: redraw, status,
  stats(text, bad) { $("stats").textContent = text; $("stats").className = bad ? "fout" : ""; },
});
/** De thread voor de tegels; script en lettertype staan in de pagina zelf. */
const data = (id: string) => $(id).textContent!, bytes = (b64: string) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)).buffer;
const font = new FontFace("DirekMono", bytes(data("font"))), tiles = new Worker(URL.createObjectURL(new Blob([data("tiles")], { type: "text/javascript" })));
tiles.postMessage({ font: bytes(data("font")) });
document.fonts.add(font);
const view = new Renderer($<HTMLCanvasElement>("c"), {
  get compiled() { return session.detached ? fileCompiled : session.compiled; },
  get flashed() { return session.flashed; },
  view: (f, extra) => session.view(f, extra), output: (f) => session.output(f),
}, hand, tiles, redraw);

/** Een andere patch. Is het dezelfde als net (opnieuw verbonden), dan blijf je kijken waar je was. */
function show(g: Graph | null, file: string, own: Partial<GraphDict>) {
  const again = !!g && !!root && file === name && shape(g) === shape(root);
  root = g;
  name = file;
  settings = own;
  if (!again) path = [];
  $("save").disabled = !g;
  refresh();
  if (!again) view.fit();
  redraw();
}
const shape = (g: Graph): string => [...g.nodes].map(([u, n]) => `${u}:${n.type}${n.sub ? `(${shape(n.sub)})` : ""}`).join();

/** De indeling van wat er open is. */
function refresh() {
  hand.held = hand.hover = hand.typing = hand.focus = null;
  scene = root ? layout(path.reduce((p, x) => enter(p, x.uid), rootPlace(root))) : null;
  view.show(scene);
  const bar = $("path"), steps: HTMLButtonElement[] = [];
  let g = root;
  const step = (text: string, depth: number) => {
    const b = document.createElement("button");
    b.textContent = text;
    b.onclick = () => goBack(depth);
    steps.push(b);
  };
  if (g) step(name, 0);
  path.forEach(({ uid }, k) => {
    const n = g!.node(uid);
    step(textOf(n, typeOf(n)), k + 1);
    g = n.sub!;
  });
  bar.replaceChildren(...steps.flatMap((b, k) => (k ? ["/", b] : [b])));
  redraw();
}
function goBack(depth: number) {
  if (depth >= path.length) return;
  [view.x, view.y, view.z] = path[depth].from;
  path = path.slice(0, depth);
  refresh();
}

new Hands(view, hand, {
  scene: () => scene, redraw,
  set: (n, v, grid, cell) => session.set(n, v, grid, cell),
  click: (n, grid, cell) => session.click(n, grid, cell),
  hold(p: Part | null) {
    hand.held = p;
    session.held = p?.fid ?? null;
  },
  open(b) {
    path.push({ uid: b.uid, from: [view.x, view.y, view.z] });
    refresh();
    view.fit();
  },
  leave: () => goBack(path.length - 1),
});

// ---- verbinden ----------------------------------------------------------------------------------------------------------------
function offline(why: string, known: boolean) {
  $("connect").textContent = "Verbinden";
  $("stats").textContent = "";
  session.closed();
  if (!session.detached) redraw();
  status(`niet verbonden${why ? ` (${why})` : ""}: ${known ? "wacht op de Daisy" : "klik op Verbinden"}`, !!why && why !== "verbroken");
}
if (serial) {
  link = new Link(serial, {
    open() {
      $("connect").textContent = "Verbreken";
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
  session.detached = true;
  setAudio(data.samplerate ?? 48000, data.blocksize ?? 48);
  try { fileCompiled = new Device().compile(g, true); } catch { fileCompiled = null; }      // alleen voor de soort draden
  show(g, file, Object.fromEntries(SETTINGS.filter((k) => data[k] !== undefined).map((k) => [k, data[k]])));
  $("daisy").hidden = !serial;
  status(`${file} geopend: ${countBoxes(g)} boxen (staat niet op de Daisy)`);
}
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
const patchText = () => dumps({ ...root!.toDict(), ...settings });

/** Een knop; annuleren in een keuzevenster is geen fout. */
function button(id: string, f: () => unknown) {
  $(id).onclick = async () => {
    try { await f(); } catch (e) {
      if (!["AbortError", "NotFoundError"].includes((e as Error).name)) status((e as Error).message, true);
    }
  };
}
button("connect", () => (link!.connected ? link!.leave() : link!.choose()));
button("open", async () => {
  const f = pickers.showOpenFilePicker ? await (await pickers.showOpenFilePicker({ types: KIND }))[0].getFile() : await pickFile();
  openText(await f.text(), f.name);
});
button("save", async () => {
  if (!pickers.showSaveFilePicker) return download(patchText());
  const h = await pickers.showSaveFilePicker({ suggestedName: name, types: KIND }), w = await h.createWritable();
  await w.write(patchText());
  await w.close();
  status(`${h.name} opgeslagen`);
});
button("daisy", () => {
  session.detached = false;
  $("daisy").hidden = true;
  show(null, "", {});
  if (link!.connected) session.read();
  else void link!.look();
});
button("fit", () => { view.fit(); redraw(); });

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
Object.assign(window, { direk: { session, view, openText, patchText, partInfo, get link() { return link; }, get scene() { return scene; } } });      // voor de tests
