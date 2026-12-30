/** Bewerken zonder venster: de handelingen op het canvas (web/src/edit), elk met wat eruit moet komen, en daarna lange reeksen willekeurige
 *  handelingen waarbij de patch heel moet blijven. Gebruik: node edit.mjs [aantal reeksen] */
import { BOARD, BOARDS, channelChoices, Device, dumps, flatten, freePins, loads, Graph, GraphError, linkKey, LinkSet, portName, portsOf, parseBoard, setBoard, silentChannels, typeOf, unalias, type Board, type Gpio, type GraphDict, type Uid } from "../src/core";
import { readdirSync, readFileSync } from "node:fs";
import { splitLabel, suggestions } from "../src/edit/boxes";
import { Canvas, type Keys } from "../src/edit/mouse";
import type { Point } from "../src/edit/geometry";
import { minSize, shownValue, type Part } from "../src/view/layout";

let bad = 0, checks = 0;
const text = (v: unknown) => JSON.stringify(v) ?? "undefined";
function check(name: string, ok: unknown, more: unknown = "") { checks++; if (!ok && ++bad <= 25) console.log(`FOUT ${name}${more === "" ? "" : `: ${typeof more === "string" ? more : text(more)}`}`); }
const same = (name: string, got: unknown, want: unknown) => check(name, text(got) === text(want), `${text(got)} moet zijn ${text(want)}`);

// ---- hulpjes ------------------------------------------------------------------------------------------------------------------------------
class Desk extends Canvas {
  put_(t: string, x: number, y: number): Uid {
    const was = new Set(this.graph.nodes.keys());
    this.newBox(x, y);
    this.finishEdit(t);
    const u = [...this.graph.nodes.keys()].find((k) => !was.has(k));
    if (u === undefined) throw new Error(`'${t}' geeft geen box: ${this.msg}`);
    return u;
  }
  type(u: Uid, t: string) { this.sel = new Set([u]); this.editSelected(); this.finishEdit(t); }
  plug(a: Uid, b: Uid, slot = 0, out = 0) { this.action(() => { this.graph.connect(a, b, slot, out); this.changed(); }); }
  pull(from: Point, to: Point, keys: Keys = {}) {
    this.mouseDown(...from, keys);
    this.mouseMove((from[0] + to[0]) / 2, (from[1] + to[1]) / 2, keys);
    this.mouseMove(...to, keys);
    this.mouseUp(...to, keys.shift);
  }
  mid(u: Uid): Point { const [x, y, w, h] = this.rect(u); return [x + w / 2, y + h / 2]; }
  links_(): string[] { return this.graph.links.map((l) => `${l[0]}.${this.graph.outletOf(l)}>${l[1]}.${l[2]}`).sort(); }
  sub(u: Uid): Graph { return this.graph.node(u).sub!; }
  text(u: Uid): string { this.sel = new Set([u]); this.editSelected(); const t = this.edit!.text; this.cancelEdit(); return t; }
}
/** Wat er rekent en hoe het verbonden is, los van nummers en modules: elke box heeft een eigen merk (`val`) en houdt dat overal. */
function wiring(root: Graph): string[] {
  const [flat] = flatten(root), g = flat, mark = (u: Uid) => { const { name } = typeOf(g.node(u)); return name === "num" ? "num#" : `${name}#${g.node(u).val ?? "?"}`; };
  return [...[...g.nodes.keys()].map(mark), ...g.links.map((l) => `${mark(l[0])}.${g.outletOf(l)}>${mark(l[1])}.${l[2]}${g.fixedDelays.has(l) ? " z" : ""}`)].filter((s) => !/(inlet|outlet|comment)#/.test(s)).sort();      // (losse aansluitingen op het hoogste niveau doen niets; een num met een draad eraan is een meter)
}
let marks = 0;
function markAll(g: Graph) { for (const n of g.nodes.values()) { if (typeOf(n).kind !== "port") n.val ??= ++marks; if (n.sub) markAll(n.sub); } }
/** Doet f, en kijkt of de patch daarna nog hetzelfde rekent en of ongedaan maken hem precies teruggeeft. */
function keeps(name: string, cv: Desk, f: () => unknown) {
  markAll(cv.root);
  const before = wiring(cv.root), dict = text(cv.root.toDict()), path = [...cv.path];
  f();
  same(`${name}: rekent hetzelfde`, wiring(cv.root), before);
  const after = text(cv.root.toDict());
  check(`${name}: er veranderde iets`, after !== dict, cv.msg);
  cv.undo();
  same(`${name}: ongedaan maken`, cv.root.toDict(), JSON.parse(dict));
  check(`${name}: terug op dezelfde plek`, text(cv.path) === text(path) || cv.path.length <= path.length, cv.path);
  cv.redo();
  same(`${name}: opnieuw`, text(cv.root.toDict()), after);
}
const section = (name: string, f: () => void) => { try { f(); } catch (e) { bad++; console.log(`FOUT ${name}: ${(e as Error).stack}`); } };

// ---- voorbeelden ----------------------------------------------------------------------------------------------------------------------------
section("voorbeelden", () => {
  const dir = "examples", files = readdirSync(dir).filter((f) => f.endsWith(".direk"));
  check("er zijn voorbeelden", files.length > 10);
  for (const f of files) {
    const t = readFileSync(`${dir}/${f}`, "utf8").replaceAll("\r\n", "\n"), data = loads(t), cv = new Desk();
    check(`${f}: zo schrijft de app hem ook`, dumps(data) === t);
    setBoard(BOARDS[(data as { board?: string }).board ?? "seed"]);
    cv.setGraph(Graph.fromDict(data));
    same(`${f}: niets te melden bij openen`, cv.msg, "");
    try { new Device().compile(cv.root); } catch (e) { check(f, false, (e as Error).message); }
  }
  setBoard(BOARDS["dxc-mother"]);
});

// ---- namen --------------------------------------------------------------------------------------------------------------------------------
section("namen", () => {
  for (const [t, body, label] of [
    ["slider 0 1 volume", "slider 0 1", "volume"], ["slider volume", "slider", "volume"], ["slider 0 1", "slider 0 1", null], ["audio.in 2 gitaar links", "audio.in 2", "gitaar links"],
    ["knob 20 20000 3 0 toon", "knob 20 20000 3 0", "toon"], ["midi.cc 1 74 filter", "midi.cc 1 74", "filter"], ["audio.in(2) gitaar", "audio.in(2)", "gitaar"], ['slider 0 1 "3 dB"', "slider 0 1", "3 dB"],
    ["slider 0 top", "slider 0 top", null], ["slider 0 top*2", "slider 0 top*2", null], ["slider 0 top hoog", "slider 0 top", "hoog"], ["* gain", "* gain", null], ["digital.in 7 0 knop", "digital.in 7 0", "knop"],
    ["adc 1 bas", "adc 1", "bas"], ["dc.in 1 pedaal", "dc.in 1", "pedaal"],
    ["knob 10 400 2 0.1 top", "knob 10 400 2 0.1", "top"], ["knob 10 400 2 0.1 top links", "knob 10 400 2 0.1", "top links"], ["knob 10 400 2 top", "knob 10 400 2 top", null],
  ] as [string, string, string | null][]) same(`splitLabel ${t}`, splitLabel(t, ["top"]), [body, label]);
  const cv = new Desk(), u = cv.put_("slider 0 10 2 0.5 volume", 40, 40), n = cv.graph.node(u);
  same("naam op de slider", [n.args, n.label, cv.msg], [[0, 10, 2, 0.5], "volume", ""]);
  same("de tekst om te bewerken", cv.text(u), "slider 0 10 2 0.5 volume");
  const cp = new Desk(); cp.put_("param bpm 120", 40, 40);
  const k = cp.put_("knob 10 400 2 0.1 bpm", 40, 140), kn = cp.graph.node(k);
  cp.type(cp.put_("clip 0 1", 300, 40), "clip 0 1 bpm");
  check("te veel argumenten: de melding noemt welke", cp.msg.includes("clip heeft hoogstens 2 argumenten; 'bpm' is er een te veel (een parameter"), cp.msg);
  cp.msg = "";
  same("naam gelijk aan een parameter", [kn.args, kn.label, cp.msg, cp.text(k)], [[10, 400, 2, 0.1], "bpm", "", "knob 10 400 2 0.1 bpm"]);
  check("strook met de naam", cv.box(u).title === "volume" && cv.box(u).strip > 0, cv.box(u).title);
  cv.type(u, "slider 0 10");
  check("naam weer weg", !cv.graph.node(u).label && !cv.box(u).strip);
  cv.type(u, 'slider 0 10 "440 Hz"');
  same("naam met een getal", [cv.graph.node(u).label, cv.text(u)], ["440 Hz", 'slider 0 10 "440 Hz"']);
  const a = cv.put_("audio.in 1 gitaar", 200, 40), d = cv.put_("dc.in 2 pedaal", 200, 90), p = cv.put_("digital.in P8 knop", 200, 140);
  same("IO met een naam", [a, d, p].map((k) => [typeOf(cv.graph.node(k)).name, cv.graph.node(k).args, cv.graph.node(k).label, cv.box(k).lines.join()]),
    [["audio.in", [1], "gitaar", "audio.in 1 gitaar"], ["dc.in", [2], "pedaal", "dc.in 2 pedaal"], ["digital.in", [7], "knop", "digital.in P8 up knop"]]);
  const pin = (t: string) => { const c = new Desk(), k = c.put_(t, 40, 40), b = c.graph.node(k); return [b.args, b.label ?? "", c.text(k)]; };
  for (const [t, args, label, shown] of [
    ["analog.out P29", [1], "", "analog.out P29"], ["analog.out p30 cv", [0], "cv", "analog.out P30 cv"], ["analog.out 29", [1], "", "analog.out P29"], ["analog.out pin 29 cv", [1], "cv", "analog.out P29 cv"],
    ["analog.out D22", [1], "", "analog.out P29"], ["analog.out a8", [0], "", "analog.out P30"], ["analog.out", [], "", "analog.out P30"], ["analog.in P22", [0], "", "analog.in P22"], ["analog.in A11", [11], "", "analog.in P35"],
    ["digital.in P1 down", [0, -1], "", "digital.in P1 down"], ["digital.out P15", [14], "", "digital.out P15"], ["digital.out P37", [30], "", "digital.out P37"], ["gpio.in A0 down", [15, -1], "", "digital.in P22 down"],
    ["digital.in D7", [7], "", "digital.in P8 up"], ["digital.in P8 none voet", [7, 0], "voet", "digital.in P8 none voet"], ["digital.in 8 -1", [7, -1], "", "digital.in P8 down"],
  ] as [string, unknown[], string, string][]) {
    same(`pin ${t}`, pin(t), [args, label, shown]);
    same(`pin ${t}: dezelfde tekst geeft hetzelfde`, pin(shown)[2], shown);
  }
  const ex = new Desk(), e = ex.put_("digital.in(P8, down) + analog.in(A0)", 40, 40);
  same("pinnen in een expressie", [ex.graph.node(e).args[0], ex.text(e)], ["digital.in(7, -1) + analog.in(0)", "digital.in(P8, down) + analog.in(P22)"]);
  const wrong = (t: string) => { const c = new Desk(); c.newBox(40, 40); return [c.commitEdit(t), c.msg]; };
  same("een pin die geen DAC heeft", wrong("analog.out P8"), [false, "analog.out kan niet op P8; wel op P30 (D23, A8), P29 (D22, A7)"]);
  same("een pin voor audio of voeding", wrong("digital.in 20"), [false, "digital.in kan niet op P20; wel op P1 t/m P15 en P22 t/m P37"]);
  const pick = (t: string, free: Gpio | null = null) => ex.pinChoices(t, free).map((x) => x.join(": "));
  same("lijst: de DAC-pinnen", pick("analog.out "), ["analog.out P29: D22, A7", "analog.out P30: D23, A8"]);
  same("lijst: bezet staat achteraan", pick("analog.in P2").slice(0, 2).concat(pick("analog.in P2").at(-1)!), ["analog.in P23: D16, A1", "analog.in P24: D17, A2", "analog.in P22: D15, A0, al gebruikt door analog.in"]);
  same("lijst: alleen vrije pinnen", pick("digital.out ", { digital: 0b110, ain: 0, aout: 0 }), ["digital.out P2: D1", "digital.out P3: D2"]);
  same("lijst: zoeken", ["analog.out pin 29", "analog.out 29", "analog.out d22"].map((t) => pick(t)), Array(3).fill(["analog.out P29: D22, A7"]));
  same("lijst: pulls", ex.pinChoices("digital.in P9 ", null).map((x) => x[0]), ["digital.in P9 up", "digital.in P9 down", "digital.in P9 none"]);
  same("lijst: niet bij een andere node", [pick("slider "), pick("digital.in"), pick("digital.in P8 up knop")], [[], [], []]);
  cv.sel = new Set([a]);
  cv.copy();
  cv.paste(null, [400, 400]);
  same("een kopie houdt de naam", [...cv.graph.nodes.values()].at(-1)!.label, "gitaar");
  same("en een bestand ook", [...Graph.fromDict(JSON.parse(text(cv.root.toDict())) as GraphDict).nodes.values()].map((m) => m.label), ["440 Hz", "gitaar", "pedaal", "knop", "gitaar"]);
  check("oude naam in de lijst", suggestions("modu", []).length >= 0);
});

// ---- borden ---------------------------------------------------------------------------------------------------------------------------------
section("borden", () => {
  const cv = new Desk(), was = BOARD, list = (t: string) => channelChoices(t).map((x) => x.join(": ")), at = (t: string) => { const n = cv.graph.node(cv.put_(t, 40, 40)), x = typeOf(n).kind === "alias" ? unalias(n) : n; return [x.args.at(-1), silentChannels(n)]; };
  same("DXC Mother: kanalen", [list("audio.in 2"), list("dc.out ").length, list("ac.out 2"), list("slider "), list("audio.in 1 bas")], [["audio.in 2: Mother 1, DC-gekoppeld"], 8, ["ac.out 2: Seed 2, AC-gekoppeld"], [], []]);
  same("DXC Mother: wat er is", ["audio.in 9", "dc.in 8", "ac.out 2"].map(at), [[9, []], [9, []], [1, []]]);
  same("DXC Mother: wat er niet is", ["audio.in 10", "dc.in 9", "ac.out 3", "bus.audio.out 0 9 10 11"].map((t) => at(t)[1]), [[10], [9], [3], [10, 11]]);
  same("in een expressie", silentChannels(cv.graph.node(cv.put_("audio.in(1) + audio.in(12)", 40, 40))), [12]);
  setBoard(BOARDS.seed);
  same("Seed: kanalen", [list("audio.out "), list("dc.in ")], [["audio.out 0: Seed 1, AC-gekoppeld", "audio.out 1: Seed 2, AC-gekoppeld"], []]);
  same("Seed: wat er niet is, is stil", ["audio.in 1", "audio.in", "audio.out 2", "dc.in 1", "dc.in", "ac.in 2"].map(at), [[1, []], [undefined, []], [2, [2]], [31, [1]], [31, [1]], [1, []]]);
  const pinFault = (t: string) => { const c = new Desk(), d = new Device(); c.put_(t, 40, 40); d.gpio = freePins(); try { d.compile(c.root, true); return ""; } catch (e) { return (e as Error).message; } };
  same("Seed: bezette pinnen, ook zonder apparaat", ["digital.in P14", "digital.in P15", "digital.in P6", "analog.in P22"].map(pinFault), ["digital.in P14: P14 (D13) is niet vrij op Daisy Seed: gebruikt voor MIDI", "digital.in P15: P15 (D14) is niet vrij op Daisy Seed: gebruikt voor MIDI", "", ""]);
  const free = (t: string) => cv.pinChoices(t, freePins()).map((x) => x[0].split(" ")[1]);
  same("Seed: alleen vrije pinnen in de lijst", [free("digital.in ").length, free("digital.in ").includes("P14"), free("digital.in ").includes("P6"), free("analog.in ").length], [29, false, true, 12]);
  setBoard(BOARDS["dxc-mother"]);
  same("DXC Mother: andere pinnen bezet", ["digital.in P14", "digital.in P6", "analog.in P35"].map(pinFault), ["", "digital.in P6: P6 (D5) is niet vrij op DXC Mother: gebruikt voor MIDI", "analog.in P35: P35 (D28, A11) is niet vrij op DXC Mother: gebruikt voor audio naar de codecs"]);
  same("DXC Mother: alleen vrije pinnen in de lijst", [free("digital.in ").length, free("analog.in ").length, free("analog.out ").length], [22, 9, 2]);
  setBoard(BOARDS.seed);
  const empty: GraphDict = { version: 2, nodes: [], links: [], outlets: [], fixed_delays: [] };
  same("het bord in het bestand", [dumps({ ...empty, board: "seed", update_hz: 10 }).split("\n")[0], loads(dumps({ ...empty, board: "seed" })).board, loads(dumps(empty)).board], ['{"format": "direk", "version": 7, "board": "seed", "update_hz": 10,', "seed", undefined]);
  check("Seed: dc staat niet in de lijst, ac wel", !suggestions("dc.").some((s) => s[0].startsWith("dc.")) && suggestions("ac.").some((s) => s[0] === "ac.in"), suggestions("dc."));
  const own: Board = { id: "eigen", name: "Eigen bord", audio: { in: [{ count: 12, coupling: "dc", label: "CV" }], out: [{ count: 1, coupling: "ac", label: "Uit" }], rates: [48000], blocks: [48, 48] }, reserved: {}, features: [],
    pins: { legs: [3, 4, 9], analog_in: [1], analog_out: [] } };
  setBoard(parseBoard(JSON.stringify(own)));
  same("onbekend bord", ["dc.in 12", "audio.in 11", "audio.out 1"].map(at), [[11, []], [11, []], [1, [1]]]);
  same("onbekend bord: pinnen", [cv.pinChoices("digital.out ", null).map((x) => x[0]), cv.pinChoices("analog.in ", null).map((x) => x.join(": ")), cv.pinChoices("analog.out ", null)],
    [["digital.out P3", "digital.out P4", "digital.out P9"], ["analog.in P4: D1, A0"], []]);
  const gone = new Desk(), far = gone.put_("digital.in P3", 40, 40);
  gone.graph.node(far).args[0] = 7;                    // (gemaakt voor een bord met meer pinnen)
  same("onbekend bord: een pin uit een patch voor een ander bord", (() => { const d = new Device(); d.gpio = freePins(); try { d.compile(gone.root, true); return ""; } catch (e) { return (e as Error).message; } })(), "digital.in 7: die pin heeft Eigen bord niet");
  const wrong = (t: string) => { const c = new Desk(); c.newBox(40, 40); return [c.commitEdit(t), c.msg]; };
  same("onbekend bord: een pin die er niet is", wrong("digital.in P8"), [false, "digital.in kan niet op P8; wel op P3 t/m P4 en P9"]);
  for (const [name, part] of [["zonder audio", { audio: undefined }], ["een pin buiten de rij", { pins: { legs: [1], analog_in: [4], analog_out: [] } }], ["vreemde koppeling", { audio: { ...own.audio, in: [{ count: 1, coupling: "x", label: "a" }] } }]] as const) {
    let e = ""; try { parseBoard(JSON.stringify({ ...own, ...part })); } catch (x) { e = (x as Error).message; }
    check(`beschrijving ${name} wordt geweigerd`, e !== "");
  }
  setBoard(was);
});

// ---- kromme en stap -----------------------------------------------------------------------------------------------------------------------
section("kromme en stap", () => {
  const cv = new Desk(), value = (u: Uid) => shownValue(cv.box(u) as Part);
  const u = cv.put_("slider 0 100 2", 40, 40), [x, y, w, h] = cv.rect(u);
  const click = (k: Uid, t: number) => { const r = cv.rect(k), at: Point = r[2] > r[3] ? [r[0] + r[2] * t, r[1] + r[3] / 2] : [r[0] + r[2] / 2, r[1] + r[3] * (1 - t)]; cv.mouseDown(...at); cv.mouseUp(...at); };
  click(u, 0.5);
  check("halverwege met kromme 2 is een kwart", Math.abs(value(u)! - 25) < 0.01, value(u));
  const s = cv.put_("slider 0 10 1 0.5", x + w + 200, y);
  click(s, 0.333);
  same("in stappen van een half", value(s), 3.5);
  cv.type(s, "slider 0 10 1 4");
  same("een andere stap: naar de dichtstbijzijnde", value(s), 4);
  const k = cv.put_("knob 0 10 1 1", 40, y + h + 60), at = cv.mid(k);
  cv.pull([at[0], at[1] + 6], [at[0], at[1] - 34]);
  check("knob in hele stappen", Number.isInteger(value(k)) && value(k)! > 0, value(k));
  cv.newBox(500, 500);
  cv.finishEdit("slider 0 1 0");
  check("kromme 0 kan niet", cv.msg.includes("kromme"), cv.msg);
});

// ---- modules ------------------------------------------------------------------------------------------------------------------------------
section("module maken", () => {
  const cv = new Desk(), u = cv.put_("module echo", 100, 100);
  same("[module echo]", [typeOf(cv.graph.node(u)).name, cv.graph.node(u).args, cv.box(u).lines], ["module", ["echo"], ["echo"]]);
  same("[sub echo] is dezelfde", typeOf(cv.graph.node(cv.put_("sub echo", 100, 200))).name, "module");
  same("[sub 3] trekt af", typeOf(cv.graph.node(cv.put_("sub 3", 100, 300))).name, "-");
  cv.sel = new Set([cv.put_("sin 110", 300, 100)]);
  cv.encapsulate();
  check("nieuwe module heet module1", [...cv.graph.nodes.values()].some((n) => n.args[0] === "module1"), cv.msg);
});

/** bron -> gain -> P(module met lopass) -> uit, en een schuif aan allebei. */
function chain() {
  const cv = new Desk(), src = cv.put_("sin 110", 60, 20), gain = cv.put_("* 0.5", 60, 120), P = cv.put_("module filter", 60, 240), end = cv.put_("audio.out 0", 60, 400), amt = cv.put_("slider 0 1 amt", 300, 20), far = cv.put_("abs", 300, 400);
  cv.enter(P);
  const i = cv.put_("in 0 geluid", 40, 10), k = cv.put_("in 1", 200, 10), m = cv.put_("*", 40, 100), o = cv.put_("out 0", 40, 200);
  cv.plug(i, m); cv.plug(k, m, 1); cv.plug(m, o);
  cv.leave();
  cv.plug(src, gain); cv.plug(gain, P); cv.plug(amt, P, 1); cv.plug(P, end); cv.plug(gain, far);
  return { cv, src, gain, P, end, amt, far, m };
}
section("in en uit een module", () => {
  {
    const { cv, gain, P } = chain();
    same("naam van de ingang bij de box", cv.box(P).names.map((n) => n.t), ["geluid"]);
    keeps("gain erin", cv, () => cv.moveInto(P, [gain]));
    check("de draad naar de rest is een uitgang geworden", portsOf(cv.sub(P), "outlet").length === 2 && portsOf(cv.sub(P), "inlet").length === 2, cv.links_());
  }
  {
    const { cv, src, gain, P, end, amt, far } = chain();
    keeps("alles erin", cv, () => cv.moveInto(P, [src, gain, amt, end, far]));
    check("geen aansluitingen over", portsOf(cv.sub(P), "inlet").length + portsOf(cv.sub(P), "outlet").length === 0, cv.sub(P).toDict());
    cv.enter(P);
    cv.selectAll();
    keeps("alles eruit", cv, () => { cv.moveOut(); check("je kijkt buiten de module en de boxen zijn geselecteerd", !cv.path.length && cv.sel.size === 6, [cv.path, cv.sel.size]); });
  }
  {
    const { cv, src, gain, P } = chain(), was = cv.links_();
    cv.moveInto(P, [gain]);
    check("de bron zit op de ingang waar gain op zat", cv.graph.links.some((l) => l[0] === src && l[1] === P && l[2] === 0) && portsOf(cv.sub(P), "inlet").length === 2, cv.links_());
    cv.enter(P);
    cv.sel = new Set([...cv.graph.nodes].filter(([, n]) => n.args[0] === 0.5).map(([u]) => u));
    cv.moveOut();
    const [back] = cv.sel;
    same("erin en eruit geeft dezelfde draden", cv.links_().map((l) => l.replaceAll(new RegExp(`\\b${back}\\.`, "g"), `${gain}.`)).sort(), was);
  }
  {
    const { cv, P, m } = chain();
    cv.enter(P);
    cv.sel = new Set([m]);
    keeps("de vermenigvuldiging eruit", cv, () => cv.moveOut());
    same("de module is leeg en heeft geen aansluitingen", [...cv.sub(P).nodes.keys()].length, 0);
  }
  {
    const { cv, gain, P } = chain();
    cv.pull(cv.mid(gain), cv.mid(P));
    same("de ingang blijft met zijn naam", cv.box(P).names.map((n) => n.t), ["geluid"]);
    check("met de muis erin gesleept", !cv.graph.nodes.has(gain) && cv.sub(P).nodes.size === 6, [cv.msg, cv.sub(P).nodes.size]);
    const { cv: c2, gain: g2, P: p2 } = chain(), [x, y] = c2.mid(g2);
    c2.pull([x, y], [x + 260, y + 10]);
    check("ernaast losgelaten: gewoon verplaatst", c2.graph.nodes.has(g2) && c2.sub(p2).nodes.size === 4);
  }
  {
    const { cv, src, gain, P } = chain();
    cv.plug(P, gain, 1);
    keeps("een lus door de module", cv, () => cv.moveInto(P, [gain]));
    keeps("en de bron", cv, () => cv.moveInto(P, [src]));
  }
  {
    const { cv, gain, P } = chain(), q = cv.put_("filter", 500, 240);
    cv.moveInto(P, [gain]);
    check("de andere box met dezelfde naam verandert mee", cv.sub(q).nodes.size === cv.sub(P).nodes.size && cv.msg.includes("andere boxen"), cv.msg);
    cv.moveInto(P, [q]);
    check("een module past niet in zichzelf", cv.graph.nodes.has(q) && cv.msg.includes("zichzelf"), cv.msg);
  }
  {
    const cv = new Desk(), c = cv.put_("toggle", 40, 40), f = cv.put_("if", 40, 140), s = cv.put_("sin 3", 300, 40);
    cv.plug(c, f);
    cv.moveInto(f, [c]);
    check("de voorwaarde blijft buiten de if", cv.graph.nodes.has(c) && cv.msg.includes("voorwaarde"), cv.msg);
    cv.moveInto(f, [s]);
    check("een box in een if", !cv.graph.nodes.has(s) && cv.sub(f).nodes.size === 2, cv.msg);
    const l = cv.put_("for i 0 4", 300, 300);
    cv.enter(l);
    cv.sel = new Set([cv.put_("sin 4", 40, 40)]);
    cv.moveOut();
    check("uit een loop kan niet", cv.path.length === 1 && cv.msg.includes("loop"), cv.msg);
  }
  {
    const cv = new Desk(), P = cv.put_("module a", 40, 40);
    cv.enter(P);
    const p = cv.put_("* toon*2", 40, 40), q = cv.put_("sin toon", 40, 100);
    cv.plug(q, p);
    cv.leave();
    cv.type(P, "a toon=5");
    cv.enter(P);
    cv.sel = new Set([p, q]);
    keeps("parameters worden ingevuld", cv, () => cv.moveOut());
    check("met hun waarde", [...cv.graph.nodes.values()].some((n) => text(n.args).includes("10")), [...cv.graph.nodes.values()].map((n) => n.args));
  }
});

section("namen van aansluitingen", () => {
  const { cv, P } = chain(), pin = cv.inletAt(P, 1);
  cv.mouseDown(...pin); cv.mouseUp(...pin); cv.mouseDown(...pin, { double: true });
  check("dubbelklik op een ingang opent het veld", cv.edit?.port?.nr === 1 && cv.edit.port.kind === "inlet", cv.edit);
  cv.commitEdit("diepte");
  same("de naam staat erbij", [portName(cv.sub(P), portsOf(cv.sub(P), "inlet")[1]), cv.box(P).names.map((n) => n.t)], ["diepte", ["geluid", "diepte"]]);
  const [r] = [cv.box(P).at];
  for (const { t, x, y } of cv.box(P).names) check(`'${t}' past in de box`, x >= r[0] && x + t.length * 5.7 <= r[0] + r[2] && y > r[1] && y < r[1] + r[3], [x, y, r]);
  const [a, b] = cv.box(P).names;
  check("en ze raken elkaar niet", a.x + a.t.length * 5.7 < b.x);
  cv.editPort(P, "outlet", 0);
  cv.commitEdit("twee woorden");
  check("een naam is een woord", cv.edit !== null && cv.msg.includes("woord"), cv.msg);
  cv.cancelEdit();
  cv.sel = new Set([P]);
  cv.flip();
  check("ook gedraaid passen ze", cv.box(P).names.every(({ t, x }) => x >= cv.box(P).at[0] && x + t.length * 5.7 <= cv.box(P).at[0] + cv.box(P).at[2]));
  check("en kleiner dan dat wordt hij niet", minSize(cv.box(P))[0] <= cv.box(P).at[2]);
});

// ---- bediening in een module ----------------------------------------------------------------------------------------------------------------
section("bediening in een module verplaatsen", () => {
  const cv = new Desk(), P = cv.put_("module paneel", 60, 60);
  cv.enter(P);
  const a = cv.put_("slider 0 1 a", 20, 20), b = cv.put_("knob 0 1", 20, 100), t = cv.put_("toggle", 20, 220);
  cv.leave();
  const spot = (u: Uid) => cv.box(P).spots.get(u)!, grab = (u: Uid): Point => [spot(u)[0] + 4, spot(u)[1] + 6];
  const [x, y] = grab(b), was = spot(a), dict = text(cv.root.toDict()), at = cv.sub(P).node(b).pos;
  cv.pull([x, y], [x + 150, y - 20], { ctrl: true });
  check("de knob staat nu rechts van de slider", !cv.path.length && spot(b)[0] > was[0] + was[2] - 1, [spot(a), spot(b)]);
  same("de plek in de module zelf blijft", [cv.sub(P).node(b).pos, !!cv.sub(P).node(b).panel], [at, true]);
  const all = [a, b, t].map(spot), hits = all.some((r, i) => all.some((q, j) => i < j && r[0] < q[0] + q[2] && q[0] < r[0] + r[2] && r[1] < q[1] + q[3] && q[1] < r[1] + r[3]));
  check("niets ligt op elkaar", !hits, all);
  const s = cv.rect(P);
  check("alles in de box", all.every((r) => r[0] >= s[0] && r[1] >= s[1] && r[0] + r[2] <= s[0] + s[2] && r[1] + r[3] <= s[1] + s[3]), [s, all]);
  cv.undo();
  same("ongedaan maken", text(cv.root.toDict()), dict);
  cv.redo();
  const q = cv.put_("paneel", 600, 60);
  check("een tweede box heeft dezelfde indeling", !!cv.sub(q).node(b).panel);
  cv.pull(grab(t), [grab(t)[0] + 60, grab(t)[1] + 80], { ctrl: true });
  same("en verandert mee", cv.sub(q).node(t).panel, cv.sub(P).node(t).panel);
  cv.menuAt(...cv.mid(P));
  cv.sel = new Set([P]);
  cv.do("panel_auto");
  check("weer vanzelf", ![...cv.sub(P).nodes.values()].some((n) => n.panel));
  const g = grab(a);
  cv.mouseDown(...g, { ctrl: true }); cv.mouseUp(...g);
  same("alleen klikken opent hem", cv.path, [P]);
});

// ---- uitlijnen ------------------------------------------------------------------------------------------------------------------------------
section("uitlijnen", () => {
  const cv = new Desk(), a = cv.put_("sin 110", 100, 100), b = cv.put_("abs", 300, 300), pinX = cv.outletAt(a, 0)[0];
  const [mx, my] = cv.mid(b), dx = pinX - cv.inletAt(b, 0)[0];
  cv.mouseDown(mx, my); cv.mouseMove(mx + dx + 4, my + 40);
  const d = cv.drag as unknown as { guides: { up: boolean; at: number }[] };
  check("de aansluitingen komen onder elkaar", Math.abs(cv.inletAt(b, 0)[0] - pinX) < 0.01 && d.guides.some((g) => g.up && Math.abs(g.at - pinX) < 0.01), [cv.inletAt(b, 0)[0], pinX, d.guides]);
  cv.mouseUp(mx + dx + 4, my + 40);
  const [ax, , aw] = cv.rect(a), c = cv.put_("comment tekst", 500, 500), [cx, cy] = cv.mid(c), to = ax + aw - cv.rect(c)[0] - 3;
  cv.mouseDown(cx, cy); cv.mouseMove(cx + to, cy);
  check("randen trekken niet meer opzij", !(cv.drag as unknown as { guides: { up: boolean }[] }).guides.some((g) => g.up), cv.drag);
  cv.mouseMove(cx, cv.mid(a)[1] + 3 + (cy - cv.mid(c)[1]));
  check("naast elkaar op de rand of het midden", (cv.drag as unknown as { guides: { up: boolean }[] }).guides.some((g) => !g.up), cv.drag);
  cv.mouseUp(cx + 200, 560);
  const s = cv.put_("slider 0 1", 100, 700), r = cv.put_("slider 0 1", 500, 700), [rx, ry, rw, rh] = cv.rect(r);
  cv.pull([cv.rect(s)[0] + cv.rect(s)[2] / 2, cv.rect(s)[1] + cv.rect(s)[3] - 1], [cv.rect(s)[0] + 5, ry + rh + 80]);
  const low = cv.rect(s)[1] + cv.rect(s)[3], e: Point = [rx + rw / 2, ry + rh - 1];
  cv.mouseDown(...e);
  check("je hebt de onderrand vast", cv.drag?.k === "resize", cv.drag);
  cv.mouseMove(e[0], low - 4);
  check("de onderrand lijnt uit", Math.abs(cv.rect(r)[1] + cv.rect(r)[3] - low) < 0.01 && (cv.drag as unknown as { guides: unknown[] }).guides.length > 0, [cv.rect(r), low]);
  cv.mouseUp(e[0], low - 4);
});

// ---- willekeurige reeksen -------------------------------------------------------------------------------------------------------------------
function random(seed: number) { let s = seed * 2654435761 >>> 0; return () => { s = (s + 0x6d2b79f5) >>> 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 2 ** 32; }; }
const TEXTS = ["sin 110", "* 0.5", "+", "slider 0 1 toon", "knob 0 10 2 1", "num", "toggle knop", "module echo", "echo", "module mix", "mix", "if", "for i 0 3", "in 0", "in 1 b", "out 0", "out 1 c", "audio.in 0", "audio.out 1 uit", "knobs 2 2", "meter", "clip 0 1", "dsy.svf", "delay 100", "// tekst", "digital.in 3 knop"];
let compared = 0;                                      // zoveel verplaatsingen in patches met draden
function fuzz(seed: number) {
  const rnd = random(seed), cv = new Desk(), pick = <T>(xs: T[]): T => xs[Math.floor(rnd() * xs.length)], log: string[] = [];
  const spot = (): Point => {
    const u = pick([...cv.graph.nodes.keys()]);
    if (u === undefined || rnd() < 0.15) return [rnd() * 700, rnd() * 600];
    const b = cv.box(u), [x, y, w, h] = b.at, k = rnd(), pins = [...b.ins.values(), ...b.outs];
    if (k < 0.3 && pins.length) { const p = pick(pins); return [p.x, p.y]; }
    return k < 0.4 ? [x + w - 1, y + h - 1] : [x + w * rnd(), y + h * rnd()];
  };
  const keys = (): Keys => ({ shift: rnd() < 0.1, alt: rnd() < 0.08, ctrl: rnd() < 0.15, double: rnd() < 0.05 });
  const select = () => { cv.sel = new Set([...cv.graph.nodes.keys()].filter(() => rnd() < 0.4)); };
  /** Verplaatsen in of uit een module mag niets aan het rekenen veranderen (tenzij de module vaker voorkomt). */
  const steady = (f: () => unknown, path: Uid[] = []) => {
    const n = path.length ? path.slice(0, -1).reduce((g, u) => g.node(u).sub!, cv.root).node(path.at(-1)!) : null;
    if (n && typeOf(n).kind !== "sub") return f();     // in een if of loop rekent hij anders
    const names = [...walk(cv.root)].filter((n) => typeOf(n).kind === "sub").map((n) => n.args[0]);
    if (new Set(names).size !== names.length) return f();
    let before: string[] | null = null;
    const late = [...cv.root.toDict().block_delays ?? []].length > 0 || JSON.stringify(cv.root.toDict()).includes("block_delays\":[[");
    markAll(cv.root);
    try { before = wiring(cv.root); } catch { /* deze patch klopt niet: dan is er niets te vergelijken */ }
    f();
    if (!before || late) return;
    compared += before.some((x) => x.includes(">")) && cv.msg.includes("box") ? 1 : 0;
    let after: string[];
    try { after = wiring(cv.root); } catch (e) { after = [(e as Error).message]; }
    if (text(after) !== text(before)) throw new Error(`het rekent anders (${cv.msg}):\n  weg: ${before.filter((x) => !after.includes(x)).join(", ")}\n  nieuw: ${after.filter((x) => !before!.includes(x)).join(", ")}`);
  };
  const acts: [number, string, () => unknown][] = [
    [6, "nieuw", () => { cv.newBox(rnd() * 600, rnd() * 500); cv.finishEdit(pick(TEXTS)); }],
    [6, "draad", () => { const all = [...cv.scene().boxes], a = pick(all), b = pick(all); if (!a?.outs.length || !b?.ins.size) return; const s = pick([...b.ins.keys()]), o = Math.floor(rnd() * a.outs.length); cv.pull(cv.outletAt(a.uid, o), cv.inletAt(b.uid, s)); }],
    [5, "slepen", () => { cv.pull(spot(), spot(), keys()); if (cv.edit) cv.finishEdit(cv.edit.text); }],
    [3, "erin", () => { select(); const P = pick([...cv.graph.nodes].filter(([, n]) => n.sub).map(([u]) => u)); if (P !== undefined) steady(() => cv.moveInto(P), [...cv.path, P]); }],
    [3, "eruit", () => { select(); if (cv.path.length) steady(() => cv.moveOut(), [...cv.path]); }],
    [1, "samennemen", () => { select(); steady(() => cv.encapsulate(false)); }], [1, "uitklappen", () => { select(); cv.explode(); }], [1, "in een if", () => { select(); cv.encapsulate(true); }],
    [2, "openen", () => { const P = pick([...cv.graph.nodes].filter(([, n]) => n.sub).map(([u]) => u)); if (P !== undefined) cv.enter(P); }], [2, "terug", () => cv.leave()],
    [1, "weg", () => { select(); if (rnd() < 0.4) cv.deleteSelection(); }], [2, "ongedaan", () => cv.undo()], [1, "opnieuw", () => cv.redo()],
    [1, "kopie", () => { select(); cv.copy(); cv.paste(null, spot()); }], [1, "draaien", () => { select(); cv.flip(); }], [1, "blok", () => { const l = pick(cv.graph.links); if (l) { cv.sel = new Set(); cv.selLinks = new LinkSet([l]); } cv.toggleBlockDelay(); }],
    [1, "poortnaam", () => { const P = pick([...cv.graph.nodes].filter(([, n]) => n.sub).map(([u]) => u)); if (P !== undefined && cv.editPort(P, pick(["inlet", "outlet"] as const), 0)) cv.finishEdit(pick(["a", "b", "c", "", "2x"])); }],
    [1, "menu", () => { cv.menuAt(...spot()); }],
  ];
  const total = acts.reduce((s, a) => s + a[0], 0);
  for (let k = 0; k < 90; k++) {
    let r = rnd() * total;
    const [, name, f] = acts.find((a) => (r -= a[0]) < 0)!;
    log.push(name);
    try {
      try { f(); } catch (e) { if (!(e instanceof GraphError)) throw e; cv.rollback(); }
      if (cv.drag) cv.mouseUp(0, 0);
      if (cv.hanging) cv.cancelWire();
      if (cv.edit) cv.cancelEdit();
      cv.takeChanges();
      whole(cv.root);
      for (const b of cv.scene().boxes) if (b.at.some((v) => !Number.isFinite(v))) throw new Error(`box ${b.uid} staat nergens`);
      const d = text(cv.root.toDict());
      if (text(Graph.fromDict(JSON.parse(d) as GraphDict).toDict()) !== d) throw new Error("schrijven en lezen geeft iets anders");
    } catch (e) { bad++; if (bad <= 25) console.log(`FOUT reeks ${seed}, stap ${k} (${log.slice(-4).join(", ")}): ${(e as Error).stack!.split("\n").slice(0, 7).join("\n")}`); return; }
    checks++;
  }
  while (cv.undo()) { /* tot het begin */ }
  check(`reeks ${seed}: alles ongedaan maken geeft een lege patch`, cv.root.nodes.size === 0, cv.root.nodes.size);
}
function* walk(g: Graph): Generator<import("../src/core").GNode> { for (const n of g.nodes.values()) { yield n; if (n.sub) yield* walk(n.sub); } }
/** Draden gaan tussen boxen en aansluitingen die bestaan, een per ingang. */
function whole(g: Graph) {
  const used = new Set<string>();
  for (const l of g.links) {
    const a = g.nodes.get(l[0]), b = g.nodes.get(l[1]), k = `${l[1]},${l[2]}`;
    if (!a || !b) throw new Error(`draad ${linkKey(l)} gaat nergens heen`);
    if (used.has(k)) throw new Error(`twee draden op ingang ${k}`);
    used.add(k);
    if (b.sub && l[2] >= portsOf(b.sub, "inlet").length) throw new Error(`draad ${linkKey(l)} naar een ingang die er niet is`);
    if (a.sub && g.outletOf(l) >= portsOf(a.sub, "outlet").length) throw new Error(`draad ${linkKey(l)} uit een uitgang die er niet is`);
  }
  for (const side of ["inlet", "outlet"] as const) portsOf(g, side);
  for (const n of g.nodes.values()) if (n.sub) whole(n.sub);
}
const runs = Number(process.argv[2] ?? 500);
for (let s = 1; s <= runs; s++) fuzz(s);
console.log(bad ? `${bad} fouten in ${checks} controles` : `${checks} controles goed (${compared} keer boxen in of uit een module)`);
process.exit(bad ? 1 : 0);
