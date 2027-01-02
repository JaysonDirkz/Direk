/** De webpagina van Direk: een patch bekijken, bedienen en bewerken, op de Daisy of uit een bestand. Alles zit in een HTML-bestand (tools/build_web.py). */
import { BOARD, BOARDS, dumps, firstSubs, Graph, GraphError, LIM, loads, midiBind, setBoard, SETTINGS, sortedJson, SUB_TEXT, subName, subStates, typeOf, type Board, type SubState, type Uid } from "./core";
import { Canvas } from "./edit/mouse";
import type { UsbLike } from "./dfu";
import { Firmware, inflate, type Bundle } from "./firmware";
import { Footer } from "./footer";
import { Hands } from "./hands";
import { Learn } from "./learn";
import { Link, type SerialLike } from "./link";
import { choice, contextMenu, editMenu, exampleMenu, fileMenu, Menu, type Example } from "./menu";
import { DaisyPanel, el, Help, Log, usbFor, usbText } from "./panels";
import { EXT, patchesIn, modulesIn, Project, stem, writeText, type DirHandle, type FileHandle, type Handle } from "./project";
import { targetMenu, type Target } from "./targets";
import { PcPort, PICKS, type Pick, type Picks } from "./pc/port";
import { countBoxes, DEFAULTS, Session, type Settings } from "./session";
import { Setup } from "./setup";
import { TextField } from "./textfield";
import { tip, type About } from "./tips";
import { Renderer, type Hand } from "./view/draw";
import { limitsOf, show as shows, tagRect, valueOf, type Box, type Part, type Scene } from "./view/layout";
import { textOf } from "./view/text";

const $ = <T extends HTMLElement = HTMLButtonElement>(id: string) => document.getElementById(id) as T;
interface Pickers { showOpenFilePicker?(o: object): Promise<FileHandle[]>; showSaveFilePicker?(o: object): Promise<FileHandle>; showDirectoryPicker?(o: object): Promise<DirHandle> }
const pickers = window as unknown as Pickers, serial = (navigator as unknown as { serial?: SerialLike }).serial;
const KIND = [{ description: "Direk-patch", accept: { "application/json": [".direk"] } }];

/** De borden die in de pagina zitten; het laatst gebruikte is het bord om mee te beginnen, de eerste keer de Daisy Seed. */
const boardOf = (id: string | null | undefined): Board | undefined => (id && Object.hasOwn(BOARDS, id) ? BOARDS[id] : undefined);
setBoard(boardOf(remembered("bord")) ?? BOARDS.seed);

// ---- wat je ziet ------------------------------------------------------------------------------------------------------------
const cv = new Canvas(), hand: Hand = { mouse: null, keys: {}, hover: null, unit: 0, bad: new Set() }, NEW = "patch.direk";
let name = NEW;
let own = false;                                       // zelf geopend of nieuw gemaakt: gaat alleen met de knop naar de Daisy
let mine = false;                                      // staat op de Daisy door de knop: wat hier staat is de goede versie
let saved: [mark: unknown, settings: string] = [null, ""];     // de stand van ongedaan maken, en de instellingen met het bord, toen hij het laatst opgeslagen was
let home: string | null = null;                        // In app: het echte bord waar de patch voor is (null: hij is in de app gemaakt)
/** Het bord dat in het bestand komt: spelen in de app maakt van een patch voor een Daisy geen andere patch. */
const patchBoard = () => (BOARD.id === "pc" && home) || BOARD.id;
const project = new Project();
cv.files = project;
let views: [number, number, number][] = [];            // hoe je in de patches daarboven keek
let link: Link | null = null;

let pc: PcPort | null = null;                          // de patch speelt op deze computer (of daar wordt mee verbonden)

function status(text: string, bad = false) {
  $("status").textContent = $("status").title = text;
  $("status").className = bad ? "fout" : "";
  log.add(text, bad);
}
const log = new Log($("meldingen"), $("nieuw"));
$("status").onclick = $("nieuw").onclick = () => log.toggle();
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
    if (pc && !g) { own = false; mine = cv.root.nodes.size > 0; return cv.root; }       // die begint leeg: wat op het scherm staat speelt meteen
    if (own || (g && (cv.edited || mine))) return null;
    if (!g) return cv.root.nodes.size ? null : cv.root;
    project.loose();
    show(g, file);
    return g;
  },
  edited: () => cv.edited || mine,
  board(b) {
    const was = patchBoard();
    useBoard(b);
    $("aan").textContent = BOARD.name;
    if (!pc && b.id !== was && (own || cv.edited || mine) && cv.root.nodes.size) status(`${name} is now for ${b.name} (was ${boardOf(was)?.name ?? was}): that board is connected`);
  },
  problem(e) {
    hand.bad = new Set(e ? cv.scene().boxes.filter((b) => b.fid === (e.innerUid ?? e.uid) || (!cv.path.length && b.uid === e.uid)).map((b) => b.uid) : []);
    if (e) status(`${e.message}${session.live ? " (the previous version keeps playing)" : ""}`, true);
    else if (wrong) status(session.live ? "the patch is valid again and runs on the device" : "the patch is valid again");
    wrong = !!e;
    footer.update();
    if (scene) view.show(scene);                       // de soort draden kan veranderd zijn
    redraw();
  },
  live(on) {
    if (on && fresh) markSaved();
    pcUses();
    if (on && pc) status(cv.root.nodes.size ? `${name} plays in the app; you hear every change right away` : "connected: open an example or make a patch, and it plays right away");
    buttons();
  },
  values: redraw, status,
  settings() { panel.update(); usbHint(); footer.update(); crumbs(); },
  activity: (a) => footer.activity(a),
  learned: (kind, ch, num) => learn.learned(kind, ch, num),
  looking(): number[] {                                          // ook de uitgang onder de muis: die heeft misschien geen draad
    const h = hand.hover, f = h?.k === "outlet" && cv.graph.nodes.has(h.uid) ? cv.box(h.uid).fid : null, c = f === null ? undefined : session.compiled?.outCell.get(f);
    return c === undefined ? view.looking() : [...view.looking(), c];
  },
  stats: (s) => footer.stats(s), stored: () => firmware.stored(),
});
const learn = new Learn(cv, session, run, (text, bad) => { status(text, bad); pcUses(); redraw(); }), footer = new Footer($("onder"), session);
/** Wat er over de versie van de pagina zelf te zeggen valt (zie onderaan). */
let pageState = "loose file: the latest is on the website";
/** De firmware in deze pagina: voor de Daisy die eraan zit, en voor een nieuwe. */
const firmware = new Firmware(JSON.parse($("bundle").textContent!) as Bundle, async (f) => { await link?.send(f); }, { changed: () => buttons(), status });
const usb = (navigator as Navigator & { usb?: UsbLike }).usb, setup = usb && firmware.bundle.apps.length ? new Setup($("inrichten"), usb, firmware.bundle, status) : null;
let nearby = false;                                    // er zit een Daisy aan die we kennen (een onbekende laat de browser niet zien)
const daisyOn = () => !!link?.connected && !pc;
const panel = new DaisyPanel($("instellingen"), $("settings"), session, (id) => void attempt(() => pickBoard(boardOf(id) ?? BOARD)), (on) => remember("bewaren", on ? "ja" : "nee"), [
  ["App", "the app looks for a new version by itself when you open it, and when you open this window", () => $("update").hidden ? pageState : "a new version is available", () => $("update")],
  ["Firmware", "the firmware on the Daisy; new firmware comes with a new version of the app", () => daisyOn() ? firmware.about : !serial ? "needs Chrome, Edge or Brave" : nearby ? "device found:" : "no device connected:", () => $("firmware"),
    { parts: [el("button", { textContent: "Connect", id: "verbinddaisy", title: "choose the Daisy; the browser asks this once for every new Daisy", onclick: () => { if (!daisyOn()) void attempt(() => targets[0].connect()); } }), el("span", { textContent: "to see firmware" })], can: () => !!serial && !daisyOn() }],
], { can: !!$("pcwasm").textContent!.trim(), on: () => !!pc, options: (w) => lists[w], value: (w) => picks[w], set(w, v) { picks[w] = v; remember("apparaten", JSON.stringify(picks)); void attempt(() => pc?.picked(w)); } }, setup ? [el("button", { textContent: "Set up a new Daisy", id: "nieuwedaisy", onclick: () => setup.toggle() })] : []);
$("firmware").onclick = () => void updateDaisy();
/** Eerst kijken of deze pagina zelf de nieuwste is, dan bewaren, en dan de Daisy. */
async function updateDaisy() {
  const image = firmware.newer;
  if (!image || firmware.busy) return;
  if (await pageIsOld()) return status("there is a newer Direk: first click Install new app version, and only then Install new firmware");
  if (!confirm(`Firmware ${image.version} on the Daisy, replacing ${firmware.info?.version}? Do not unplug the cable until it is done. Your patch is kept; the sound stops for a moment.`)) return;
  if (session.live && !session.saved && session.autosave) {      // (anders staat hij alleen op het scherm, en gaat hij daarna vandaar terug)
    await session.save();
    for (const end = performance.now() + 15000; !session.saved && performance.now() < end;) await new Promise((r) => setTimeout(r, 50));
    if (!session.saved) return status("firmware not updated: the patch cannot be saved on the Daisy first", true);
  }
  session.quiet = true;
  try { await firmware.install(image); } catch (e) { status((e as Error).message, true); } finally { session.quiet = false; }
}
const missing: About["missing"] = (s) => !!session.can && ["op", "mc", "delay"].includes(s.kind) && !session.can.supported.has(s.id), help = new Help($("hulp"), $("help"), missing);
/** Voorkeuren in de browser; mag dat niet, dan gelden ze tot je de pagina sluit. */
function remembered(key: string): string | null { try { return localStorage.getItem(`direk.${key}`); } catch { return null; } }
function remember(key: string, v: string) { try { localStorage.setItem(`direk.${key}`, v); } catch { /* dan niet */ } }
shows.midi = remembered("midi") === "ja";
let wrong = false, scene: Scene | null = null;
/** De thread voor de tegels; script en lettertype staan in de pagina zelf. */
const data = (id: string) => $(id).textContent!, bytes = (b64: string) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)).buffer;
const font = new FontFace("DirekMono", bytes(data("font"))), tiles = new Worker(URL.createObjectURL(new Blob([data("tiles")], { type: "text/javascript" })));
tiles.postMessage({ font: bytes(data("font")) });
document.fonts.add(font);
const view = new Renderer($<HTMLCanvasElement>("c"), {
  get compiled() { return session.compiled; }, get live() { return session.live; }, get flashed() { return session.flashed; },
  view: (f, extra) => session.view(f, extra), cells: (g, l) => session.wireCells(g, l), moved: (c) => session.moved[c] ?? -Infinity,
  get learning() { return learn.here; }, cost, unsynced: (b) => !!SUB_TEXT[stateOf(b) ?? "ok"],
}, cv, hand, tiles, redraw);
const field = new TextField($<HTMLTextAreaElement>("tekst"), $("keuze"), $("argumenten"), cv, view, run, () => session.gpio), menu = new Menu($("menu"), choose);

/** Rekentijd per box, uitgerekend zolang de meting en de tekening dezelfde zijn. */
let costFor: [unknown, number, Map<Uid, number | null>] = [null, -1, new Map()];
function cost(b: Box): number | null {
  const all = session.costs;
  if (!all) return null;
  if (costFor[0] !== all || costFor[1] !== cv.version) costFor = [all, cv.version, new Map()];
  let v = costFor[2].get(b.uid);
  if (v === undefined) {
    const some = cv.fids(b.uid).flatMap((f) => all.get(f) ?? []);
    costFor[2].set(b.uid, (v = some.length ? some.reduce((x, y) => x + y) : null));
  }
  return v;
}

// ---- hoe de modules zich verhouden tot hun bestanden ----
let states = new Map<string, SubState>(), statesFor = "", statesTimer = 0;
const stateOf = (b: Box) => (b.spec.kind === "sub" ? states.get(subName(b.n) ?? "") : undefined);
function compare() {
  const key = `${cv.version} ${project.version}`;
  if (key === statesFor) return;
  statesFor = key;
  states = project.active ? subStates(cv.root, project) : new Map();
  redraw();
}
function compareSoon() {
  if (project.active || states.size) { clearTimeout(statesTimer); statesTimer = window.setTimeout(compare, 200); }
}
let polling = false;
setInterval(async () => {                              // ook een ander programma kan een bestand veranderen
  if (!project.active || document.hidden || polling) return;
  polling = true;
  try { await project.poll(); } catch (e) { status(`${project.dir} cannot be read: ${(e as Error).message}`, true); project.loose(project.file); }
  polling = false;
  if (!cv.drag) compare();
}, 1000);
/** Achter een melding: welke modules niet gelijk lopen met hun bestand. */
const syncNote = (all: Map<string, SubState>): string => {
  const off = [...all].filter(([, s]) => SUB_TEXT[s]).sort();
  return off.length ? `; not in sync: ${off.map(([k, s]) => `${k} (${SUB_TEXT[s]})`).join(", ")}: right-click the box` : "";
};

/** Een andere patch op het scherm. Is het dezelfde als net (opnieuw verbonden), dan blijf je kijken waar je was. */
function show(g: Graph, file: string) {
  const again = file === name && shape(g) === shape(cv.root), path = again ? [...cv.path] : [], at = [view.x, view.y, view.z];
  learn.stop();
  cv.setGraph(g);
  cv.maxNodes = LIM.out_cells;
  name = file;
  fresh = true;
  mine = wrong = false;                                // (een fout was van de vorige patch)
  if (!again) views = [];
  for (const u of path) cv.enter(u);
  shown.path = String(path);
  refresh(true);
  if (again) [view.x, view.y, view.z] = at;
  else view.fit();
}
const shape = (g: Graph): string => [...g.nodes].map(([u, n]) => `${u}:${n.type}${n.sub ? `(${shape(n.sub)})` : ""}`).join();
let fresh = false;                                     // net van de Daisy gelezen: zijn instellingen komen nog
const stand = (): [unknown, string] => [cv.mark, sortedJson({ ...DEFAULTS, ...session.settings, board: patchBoard() })];
function markSaved() { saved = stand(); fresh = false; }
const unsaved = () => stand().some((v, k) => v !== saved[k]);

/** Een ander bord voor de patch op het scherm. picked: zelf gekozen, en dat is een wijziging om op te slaan; een apparaat dat zijn bord noemt niet. */
function useBoard(b: Board, picked = false) {
  if (boardOf(b.id)) remember("bord", b.id);
  if (JSON.stringify(b) === JSON.stringify(BOARD)) return;
  const clean = !unsaved();
  if (b.id === "pc" && BOARD.id !== "pc") home = cv.root.nodes.size ? BOARD.id : null;
  setBoard(b);
  if (clean && !(picked && cv.root.nodes.size)) saved = stand();
  cv.relayout();
  session.check();
  panel.update();
  refresh();
}

function buttons() {
  $("daisy").hidden = $("send").hidden = session.live || !link?.connected;
  $("firmware").hidden = !firmware.newer || firmware.busy || !$("update").hidden;      // eerst de pagina, dan de Daisy
  panel.update();
  usbHint();
}
/** De apparaten van deze computer, gekozen in het venster Device. */
const picks: Picks = { ...PICKS, ...(JSON.parse(remembered("apparaten") ?? "{}") as Partial<Picks>) };
const lists: Record<Pick, [string, string][]> = { audioIn: [], audioOut: [], midiIn: [], midiOut: [] };
async function devices() {
  for (const w of Object.keys(lists) as Pick[]) lists[w] = (await pc?.list(w)) ?? [];
  panel.update();
}
/** Wat de patch op deze computer nodig heeft: dat vraagt toestemming, dus niet eerder. learn: MIDI-learn wacht op een bericht. */
function pcUses() {
  if (!pc) return;
  const u = { audio: false, midi: learn.on, sysex: false }, walk = (g: Graph) => {
    for (const n of g.nodes.values()) {
      const spec = typeOf(n);
      if (spec.name === "audio.in") u.audio = true;
      if (spec.name.startsWith("midi.") || (spec.widget && midiBind(n, spec))) u.midi = true;
      if (spec.name.startsWith("midi.sysex")) u.sysex = true;
      if (n.sub) walk(n.sub);
    }
  };
  walk(cv.root);
  pc.use(u);
}
/** Staat er USB-audio in de patch terwijl die uit staat, dan is dat te zien, en met een klik aan te zetten. */
let usbNeeds: [number, number] = [0, 0];
function usbHint() {
  const need: [number, number] = [0, 0], walk = (g: Graph) => {
    for (const n of g.nodes.values()) {
      const k = ["usb.in", "usb.out"].indexOf(typeOf(n).name), [nr] = n.args;
      if (k >= 0) need[k] = Math.max(need[k], typeof nr === "number" ? nr + 1 : 1);
      if (n.sub) walk(n.sub);
    }
  };
  walk(cv.root);
  const { usb_in = 0, usb_out = 0 } = session.settings, can = session.can ? !!(session.can.flags & 16) : BOARD.features.includes("usb_audio");
  usbNeeds = need;
  $("usbuit").hidden = !can || need[0] + need[1] === 0 || usb_in + usb_out > 0;
}
$("usbuit").onclick = () => {
  const [usb_in, usb_out] = usbFor(...usbNeeds);
  session.set({ usb_in, usb_out });
  status(`USB audio is on (${usbText(usb_in, usb_out)}): choose the audio device Direk on the computer`);
};

/** De kruimels en de tekening bijwerken na een wijziging. */
const shown = { path: "", version: -1, crumbs: "", msg: "" };
function refresh(all = false) {
  const path = String(cv.path);
  if (path !== shown.path) {                           // een module in of uit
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
  if (shown.version !== cv.version) { compareSoon(); usbHint(); pcUses(); }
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
  if (!cv.path.length) return;
  const back = document.createElement("button");       // uit de module, een stap terug
  back.id = "terug";
  back.textContent = "← Back";
  back.title = "out of this module (Esc or Backspace)";
  back.onclick = () => run(() => cv.leave());
  $("path").prepend(back);
}

/** Voert een bewerking uit en laat de gevolgen zien: op het scherm en op de Daisy. Gaat er iets mis, dan blijft de patch zoals hij was. */
function run(f: () => unknown) {
  let error: Error | null = null;
  const { mark } = cv;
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
  if (cv.mark !== mark) {                              // (ook een box verschuiven hoort bij wat er bewaard wordt)
    session.touched();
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
  if (what.startsWith("file_")) return void attempt(() => files(what));
  if (what.startsWith("target:")) return void attempt(() => targets.find((t) => t.id === what.slice(7))!.connect());
  if (what.startsWith("voorbeeld:")) return void attempt(() => openExample(examples[Number(what.slice(10))]));
  if (what === "help") return help.toggle();
  if (what === "sub_tofile") return void attempt(subToFile);
  if (what === "learn_one" || what === "unlearn_one") return what === "learn_one" ? learn.start(cv.focus) : run(() => learn.clear(cv.focus));
  run(() => {
    if (what === "learn") return learn.start();
    if (what === "unlearn") return learn.clear();
    const [x, y] = hand.mouse ?? view.world(view.width / 2, view.height / 2);
    if (what === "fit") return view.fit();
    if (what === "show_midi") {
      shows.midi = !shows.midi;
      remember("midi", shows.midi ? "ja" : "nee");
      cv.msg = `MIDI binding on the controls: ${shows.midi ? "visible" : "hidden"} (M)`;
      return cv.relayout();
    }
    if (what === "new") return cv.newBox(x, y);
    if (what === "fix") return cv.fixOverlaps() || (cv.msg = "no boxes overlap");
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
const hands = new Hands(view, cv, hand, {
  run, choose, redraw,
  stop() { const { on } = learn; learn.stop("MIDI learn stopped"); return on; },
  menu(items, e) {
    menuAt = items.length ? null : view.world(e.offsetX, e.offsetY);
    menu.show(contextMenu(items), e.clientX, e.clientY);
  },
  finish() {
    menu.close();
    if (cv.edit) run(() => cv.finishEdit(field.text));
  },
});
$("settings").onclick = () => { panel.toggle(); if (panel.open) void pageIsOld(); };
$("help").onclick = () => help.toggle();
$("file").onclick = () => {
  if (menu.open) return menu.close();
  const r = $("file").getBoundingClientRect(), { items, off } = fileMenu(!!pickers.showDirectoryPicker);
  if (cv.edit) run(() => cv.finishEdit(field.text));
  menu.show(items, r.left, r.bottom + 4, off, $("file"));
};
const examples = JSON.parse($("voorbeelden").textContent!) as Example[];
$("examples").onclick = () => {
  if (menu.open) return menu.close();
  const r = $("examples").getBoundingClientRect(), { items, off } = exampleMenu(examples, session.can ? BOARD.id : null);
  if (cv.edit) run(() => cv.finishEdit(field.text));
  menu.show(items, r.left, r.bottom + 4, off, $("examples"));
};
/** Een voorbeeld is een kopie zonder bestand, en gaat pas naar de Daisy als je dat zegt. */
async function openExample(e: Example) {
  if (!mayLose()) return;
  const text = new TextDecoder().decode(await inflate(e.data));
  project.loose();
  openText(text, e.name + EXT);
}
$("edit").onclick = () => {
  if (menu.open) return menu.close();
  const { items, off } = editMenu(cv), r = $("edit").getBoundingClientRect();
  menuAt = null;
  if (cv.edit) run(() => cv.finishEdit(field.text));
  menu.show(items, r.left, r.bottom + 4, off, $("edit"));
};
/** Het klembord van de computer: ook tussen twee vensters of editors. */
const typing = (e: Event) => e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLInputElement || (!!getSelection()?.toString() && !!document.querySelector(".venster:not([hidden])"));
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
  if (hands.middle) return;
  run(() => cv.paste(e.clipboardData?.getData("text/plain") ?? null, hand.mouse));
});

/** De uitleg verschijnt als de muis even stilstaat. */
const about: About = {
  wire: (l) => session.wire(cv.graph, l), output: (f) => session.output(f), shown: (f) => session.view(f), missing, sync: (k) => states.get(k),
  get usb(): [number, number] { return [session.settings.usb_in ?? 0, session.settings.usb_out ?? 0]; },
};
let tipFor = "", tipTimer = 0, tipOn = false;
function showTip() {
  const at = hand.hover, there = at && (at.k === "link" ? cv.hasLink(at.link) : cv.graph.nodes.has(at.uid));      // (net verwijderd: de muis staat er nog)
  const h = !there || cv.drag || cv.edit || menu.open ? null : at, key = h ? `${h.k}${"link" in h ? h.link : h.uid}${"slot" in h ? h.slot : cv.focusAt(h)?.fid ?? ""}` : "";
  if (key !== tipFor) {
    tipFor = key;
    tipOn = false;
    clearTimeout(tipTimer);
    if (key) tipTimer = window.setTimeout(() => { tipOn = true; redraw(); }, h!.k === "link" ? 0 : 700);
  }
  const box = $("uitleg");
  box.hidden = !tipOn || !h || !hand.mouse;
  if (box.hidden) return;
  const text = tip(cv, h!, about).join("\n"), [x, y] = hand.mouse!;
  if (box.textContent !== text) box.textContent = text;
  box.style.left = `${Math.min(x * view.z + view.x + 14, innerWidth - box.offsetWidth - 6)}px`;
  box.style.top = `${Math.min(y * view.z + view.y + view.canvas.offsetTop + 18, innerHeight - box.offsetHeight - 6)}px`;
}

// ---- verbinden ----------------------------------------------------------------------------------------------------------------
/** Verbreken staat ergens anders dan Verbinden, zodat je er niet per ongeluk op klikt. */
function online(on: boolean) {
  $("connect").hidden = on;
  $("aan").hidden = $("leave").hidden = !on;
  $("aan").textContent = pc ? BOARDS.pc.name : "Connected";        // (een Daisy vertelt zo welk bord hij is)
}
const wasm = $("pcwasm").textContent!.trim();
/** Kan en moet deze computer spelen? */
const playsHere = () => !!wasm && BOARD.id === "pc";
let stopped = false;                                   // de gebruiker koos voor Verbreken
let waiting = false;                                   // we waren verbonden en de gebruiker koos niet voor Verbreken
function offline(why: string, known: boolean) {
  if (pc?.broken && !stopped) setTimeout(() => void attempt(async () => { if (!link!.connected) await targets.find((t) => t.id === "pc")!.connect(); }), 300);
  pc = null;
  online(false);
  learn.stop();
  firmware.closed();
  session.closed();
  buttons();
  redraw();
  if (known && session.renamed) return status("the device disconnects for a moment to switch the USB layout");
  if (waiting && !known && session.renamed) return status("with this USB layout the Daisy is a new device to the browser: click Connect and choose it", true);
  const what = known ? "waiting for the Daisy" : waiting ? "waiting for the Daisy; if it does not come back by itself, click Connect" : "click Connect";
  status(`not connected${why ? ` (${why})` : ""}: ${what}`, !!why && why !== "disconnected");
}
const none: SerialLike = Object.assign(new EventTarget(), { getPorts: () => Promise.resolve([]), requestPort: () => Promise.reject(new Error("this browser cannot talk to the Daisy")) });
if (serial || wasm) {
  const here = playsHere();                            // dan wacht hij niet op een Daisy
  link = new Link(serial ?? none, {
    open() {
      waiting = true;
      online(true);
      buttons();
      firmware.opened();
      session.opened();
    },
    frame: (cmd, p) => { if (!firmware.frame(cmd, p)) session.frame(cmd, p); }, closed: offline,
    near: (yes) => { if (yes !== nearby) { nearby = yes; panel.update(); } $("connect").classList.toggle("klaar", yes); $("connect").title = yes ? "a Daisy is plugged in" : "play this patch on a device, or in the app"; },
  }, !here);
  status(here ? "ready: what you open or make plays in the app" : "looking for serial ports…");                   // de eerste keer na het openen van de browser duurt dat een paar seconden
  void link.look();
  online(false);
}
if (!serial) {
  $("connect").disabled = !wasm;
  status(`This browser cannot talk to a Daisy: use Chrome, Edge or Brave${wasm ? ". Playing in the app does work" : ""}`, true);
}

// ---- bestanden ----------------------------------------------------------------------------------------------------------------
function openText(text: string, file: string) {
  const data = loads(text), g = Graph.fromDict(data), settings: Settings = Object.fromEntries(SETTINGS.filter((k) => data[k] !== undefined).map((k) => [k, data[k]]));
  const want = data.board, known = boardOf(want);
  let note = "";
  home = want ?? null;
  if (want && want !== BOARD.id && !playsHere()) {     // een aangesloten apparaat bepaalt het bord, en koos je In app dan blijft dat; anders het bestand
    if (known && !session.can) { setBoard(known); remember("bord", known.id); }
    else note = known ? `; it was for ${known.name}, now for ${BOARD.name}: that board is connected` : `; it was for the board "${want}", which Direk does not know: now for ${BOARD.name}`;
  }
  own = true;
  show(g, file);
  states = project.active ? subStates(cv.root, project) : new Map();
  status(`${file} opened: ${countBoxes(g)} boxes (not on the device)${note}${cv.msg ? `; ${cv.msg}` : ""}${syncNote(states)}`);
  session.open(g, settings);
  markSaved();
  run(() => {});
  if (pc && session.ready) $("send").click();          // (er staat daar niets dat weg kan raken)
  else void attempt(playHere);
}
/** Een patch uit een projectmap. */
async function openProject(dir: DirHandle, file: FileHandle) {
  const text = await (await file.getFile()).text();
  loads(text);                                         // (klopt hij niet, dan blijft alles zoals het was)
  await project.open(dir, file);
  openText(text, file.name);
}
/** Mag wat er op het scherm staat weg? */
const mayLose = () => !unsaved() || confirm(`${name} is not saved. Continue anyway?`);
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
const patchText = () => dumps({ ...cv.root.toDict(), board: patchBoard(), ...session.settings });

let folder: { dir: DirHandle; files: FileHandle[] } | null = null;       // een map met meer patches: de keuze staat open
async function openFolder(dir: DirHandle) {
  const files = await patchesIn(dir), same = files.find((f) => stem(f.name) === dir.name);
  if (!files.length) return status(`the folder ${dir.name} has no ${EXT} file`, true);
  if (files.length === 1) return openProject(dir, files[0]);
  folder = { dir, files };
  const r = $("file").getBoundingClientRect();
  menu.show([...(same ? [same] : []), ...files.filter((f) => f !== same)].map((f) => [`file_pick:${f.name}`, f.name, ""]), r.left, r.bottom + 4);
}
async function openHandle(h: FileHandle) {
  const text = await (await h.getFile()).text();
  loads(text);
  project.loose(h);
  openText(text, h.name);
}
const askModules = (left: Map<string, SubState>) => confirm(`In the folder ${project.dir} these modules are different from this patch:\n${[...left].map(([k, s]) => `- ${k}: ${SUB_TEXT[s]}`).join("\n")}\n\n`
  + "Overwrite them all with the version from this patch? After that, saving does it by itself, until a file is changed outside this patch.\nCancel: the patch is saved, these files stay as they are.");
/** Schrijft de patch, en in een project ook de modules die nieuw of hier veranderd zijn. all: ook de andere, zonder te vragen. */
async function writePatch(h: FileHandle, all = false) {
  const left = await project.saveSubs(cv.root, all ? () => true : askModules);
  await writeText(h, patchText());
  project.file = h;
  ({ name } = h);
  session.file = name;
  markSaved();
  statesFor = "";
  compare();
  refresh();
  status(`${name} saved${project.active ? ` with ${project.dir}` : ""}${syncNote(left)}`, left.size > 0);
}
async function saveLoose() {
  if (!pickers.showSaveFilePicker) { download(patchText()); markSaved(); return refresh(); }
  const h = await pickers.showSaveFilePicker({ suggestedName: name, types: KIND });
  project.loose();
  await writePatch(h);
}
/** In een map met modules/ komt de patch erin; anders maken we er een map met zijn naam in. */
async function saveProject() {
  if (!pickers.showDirectoryPicker) return saveLoose();
  let dir = await pickers.showDirectoryPicker({ mode: "readwrite" });
  const inside = !!(await modulesIn(dir)), there = async (f: Promise<unknown>) => f.then(() => true, (e: Error) => { if (e.name === "NotFoundError") return false; throw e; });
  const typed = prompt(inside ? `Name of the patch in project ${dir.name} (modules with the same name are overwritten there):` : `Name of the patch (a folder with that name is made in ${dir.name}):`, stem(name))?.trim();
  if (!typed) return;
  const clean = stem(typed).replace(/[<>:"/\\|?*]/g, "_"), file = clean + EXT;
  if (!inside) dir = await dir.getDirectoryHandle(clean, { create: true });
  if ((await there(dir.getFileHandle(file))) && !(await project.file?.isSameEntry?.(await dir.getFileHandle(file))) && !confirm(`${file} already exists in ${dir.name}. Overwrite?`)) return;
  const h = await dir.getFileHandle(file, { create: true });
  await project.open(dir, h, true);
  await writePatch(h, true);                           // (een map kiezen om in op te slaan is al een ja)
}
async function subToFile() {
  const sub = cv.subLabel;
  if (!sub || !firstSubs(cv.root).has(sub)) return;
  await project.saveOne(cv.root, sub);
  compare();
  status(`'${sub}' saved in ${project.dir} (the file is overwritten)`);
}
async function files(what: string) {
  if (cv.edit) run(() => cv.finishEdit(field.text));
  if (what === "file_save") return project.file ? writePatch(project.file) : saveLoose();
  if (what === "file_as") return saveProject();
  if (what === "file_loose") return saveLoose();
  if (what.startsWith("file_pick:")) {
    const f = folder?.files.find((h) => h.name === what.slice(10));
    return f && openProject(folder!.dir, f);
  }
  if (!mayLose()) return;
  if (what === "file_new") {
    own = true;
    home = null;
    project.loose();
    show(new Graph(), NEW);
    session.open(cv.root, {});
    markSaved();
    status("new patch: N or right-click makes a box");
    return run(() => {});
  }
  if (what === "file_project" && pickers.showDirectoryPicker) return openFolder(await pickers.showDirectoryPicker({ mode: "readwrite" }));
  if (pickers.showOpenFilePicker) return openHandle((await pickers.showOpenFilePicker({ types: KIND }))[0]);
  const f = await pickFile(), text = await f.text();
  loads(text);
  project.loose();
  openText(text, f.name);
}
/** Een bestand of projectmap uit de Verkenner op de pagina. */
addEventListener("dragover", (e) => e.preventDefault());
addEventListener("drop", (e) => {
  e.preventDefault();
  const item = [...(e.dataTransfer?.items ?? [])].find((i) => i.kind === "file") as (DataTransferItem & { getAsFileSystemHandle?(): Promise<Handle | null> }) | undefined;
  if (!item) return;
  const file = item.getAsFile(), handle = item.getAsFileSystemHandle?.();       // (straks mag dat niet meer)
  void attempt(async () => {
    const h = await handle;
    if (h?.kind === "directory") return mayLose() && openFolder(h);
    if (!file?.name.toLowerCase().endsWith(EXT)) return status(`that is not a ${EXT} file`, true);
    if (!mayLose()) return;
    if (h) return openHandle(h);
    const text = await file.text();
    loads(text);
    project.loose();
    openText(text, file.name);
  });
});

// Een fout van ons: melden en doorwerken (dezelfde fout achter elkaar staat een keer in de lijst).
addEventListener("error", (e) => status(`internal error: ${e.message}`, true));
addEventListener("unhandledrejection", (e) => status(`internal error: ${(e.reason as Error)?.message ?? e.reason}`, true));

/** Annuleren in een keuzevenster is geen fout. */
async function attempt(f: () => unknown) {
  try { await f(); } catch (e) { if ((e as Error).name !== "AbortError") status((e as Error).message, true); }
}
const button = (id: string, f: () => unknown) => { $(id).onclick = () => void attempt(f); };
const targets: Target[] = [
  { id: "daisy", name: "Daisy", via: "USB", why: serial ? "" : "needs Chrome, Edge or Brave", connect: () => link!.choose(() => session.saveFirst()).catch((e: Error) => { if (e.name !== "NotFoundError") throw e; }) },      // (niets gekozen)
  { id: "pc", name: BOARDS.pc.name, via: "no hardware needed", why: wasm ? "" : "not in this build", async connect() {
    if (pc) return;
    await leave();
    stopped = false;
    pc = new PcPort(wasm, $("pcworklet").textContent!, picks, status, () => void devices());
    void devices();
    await link!.attach(pc);
    if (!link!.connected) pc = null;
  } },
];
/** De lijst is er ook als je verbonden bent: dan wissel je. */
for (const id of ["connect", "aan"]) $(id).onclick = () => {
  if (menu.open) return menu.close();
  const r = $(id).getBoundingClientRect(), { items, off } = targetMenu(targets, pc ? "pc" : link?.connected ? "daisy" : null);
  menu.show(items, r.left, r.bottom + 4, off, $(id));
};
/** Verbreken; wat nog niet op de Daisy bewaard is gaat eerst. */
async function leave() {
  if (!link?.connected) return;
  await session.saveFirst();
  waiting = false;
  await link.leave();
}
/** Is de patch voor deze computer, dan speelt hij daar zonder verbinden; na Disconnect niet meer. */
const playHere = async () => { if (playsHere() && !stopped && !link!.connected) await targets.find((t) => t.id === "pc")!.connect(); };
for (const what of ["pointerup", "keydown"]) addEventListener(what, () => void attempt(playHere), { once: true });      // (eerder laat de browser geen geluid toe)
/** Choose target in het venster Device. Zit er iets anders aan, dan gaat dat los. */
async function pickBoard(b: Board) {
  const was = pc ? "pc" : link?.connected ? BOARD.name : null;
  await leave();
  useBoard(b, true);
  stopped = false;
  if (playsHere()) return playHere();
  if (was === "pc") await link?.resume();              // misschien zit er een Daisy aan
  else if (was) status(`${was} disconnected: ${name} is now for ${b.name}`);
}
button("leave", () => { stopped = true; return leave(); });
button("send", () => {
  if (!session.ready) return status("the device is not ready yet", true);
  const said = $("status").textContent;
  if (!session.start(cv.root)) return;
  own = false;
  mine = true;
  session.file = name;
  if ($("status").textContent === said) status(`${name} runs on the device; every change goes there right away`);
});
button("daisy", () => {
  if (!mayLose()) return;
  own = false;
  project.loose();
  show(new Graph(), NEW);
  session.open(cv.root, {});
  session.read();
});
button("fit", () => { view.fit(); redraw(); });
addEventListener("beforeunload", (e) => {              // de vraag van de browser geeft ook de tijd om de patch op de Daisy te bewaren
  if (firmware.busy || setup?.busy) return e.preventDefault();
  const waits = session.waiting;
  if (waits) void session.save();
  if (waits || unsaved()) e.preventDefault();
});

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
/** Staat er op de website een nieuwere versie van deze pagina? */
let pageIsOld = async () => false;
// Op een website (tools/build_web.py --site): een kopie die ook zonder internet opent, en zichzelf bijwerkt.
if (document.querySelector("link[rel=manifest]") && "serviceWorker" in navigator) {
  const sw = navigator.serviceWorker, old = sw.controller;
  sw.addEventListener("controllerchange", () => { if (old) $("update").hidden = false; buttons(); });      // (een knop: een melding is zo overschreven)
  $("update").onclick = () => location.reload();
  const ready = sw.register("sw.js").catch(() => null);  // (zonder: dan alleen met internet)
  const say = (t: string) => { pageState = t; panel.update(); };
  say("looking for a new version...");
  pageIsOld = async () => {
    const reg = await ready, found = await Promise.race([reg?.update().then(() => true, () => false), new Promise<boolean>((r) => setTimeout(() => r(false), 5000))]);
    for (const end = performance.now() + 15000; (reg?.installing || reg?.waiting) && $("update").hidden && performance.now() < end;) await new Promise((r) => setTimeout(r, 50));
    say(found ? "the latest" : "not checked: the website cannot be reached");
    return !$("update").hidden;
  };
  if (old) void pageIsOld(); else say("the latest");   // (een eerste bezoek komt net van de website; de kopie wordt nu gemaakt)
  // De browser meldt zelf of installeren kan (niet als de app er al is); zijn vraag mag maar een keer gesteld worden.
  addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    $("install").hidden = false;
    $("install").onclick = () => { $("install").hidden = true; void (e as Event & { prompt(): Promise<unknown> }).prompt(); };
  });
  addEventListener("appinstalled", () => { $("install").hidden = true; status("Direk is installed as an app"); });
} else {                                               // een los bestand kan niet geïnstalleerd worden, de website wel
  const site = document.querySelector<HTMLMetaElement>("meta[name=website]")!.content;
  $("install").hidden = !site;
  $("install").onclick = () => { open(site, "_blank", "noopener"); };
}
session.root = cv.root;
session.autosave = remembered("bewaren") !== "nee";
markSaved();
run(() => {});
Object.assign(window, { direk: { session, view, cv, run, choose, openText, patchText, partInfo, project, learn, footer, firmware, get states() { return states; }, get link() { return link; }, get pc() { return pc; }, get scene() { return scene; } } });      // voor de tests
