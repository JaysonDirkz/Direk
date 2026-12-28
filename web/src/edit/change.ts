/** Bewerken: boxen in draden zetten, verwijderen, kopieren, subpatches maken en uitklappen, uitlijnen, en de tekst van een box
 *  (editor/canvas_edit.py). */
import {
  canForce, codeSubpatch, contentHash, copyDef, empty, EXPR, exprGraph, Graph, gridWords, LinkMap, LinkSet, LOOKUP, named, newSub, numberPorts, PARAM, portsOf, pyParse, reloadSub, renameName, renumberCells,
  sortBy, sorted, sortedJson, SUB_DIR, subName, subState, substExpr, sumNames, SYSTEM_CONSTS, TextError, typeOf, walkPatchers,
  type Arg, type Expr, type GNode, type Learn, type Link, type Rate, type Spec, type SubFiles, type SubState, type Uid,
} from "../core";
import { tagRect, type Part, type Rect } from "../view/layout";
import { BOX_H, GRID_TITLE_H, textOf, WIDGET_SIZE } from "../view/text";
import { BoxTextError, isIdent, legacyOnly, parseBoxText, words } from "./boxes";
import { fromClipboard, instantiate, snapshot, toClipboard, type Snap } from "./clipboard";
import { freeOffset, GAP, midpoint, overlap, segInRect, type Point } from "./geometry";
import { nameArg, State, type Edit, type Ref } from "./state";

const COPY_KEYS = ["val", "w", "h", "flip", "learn", "cells", "rate", "params"] as const;     // wat er bij een kopie van een box meegaat
export const ALIGN = ["links", "rechts", "boven", "onder", "midden horizontaal", "midden verticaal", "verdeel horizontaal", "verdeel verticaal"] as const;
export type AlignMode = (typeof ALIGN)[number];
const RATE_LABEL = { auto: "automatisch", block: "block-rate", sample: "sample-rate" };
type Params = Record<string, Arg>;
/** Wat er in een box getypt is; sub: de inhoud als het een (andere) subpatch wordt. */
interface Typed { spec: Spec; args: Arg[]; sub: Graph | null; params: Params; named: boolean }

const copyProps = (from: GNode, to: GNode) => {
  for (const k of COPY_KEYS) if ((from[k] ?? null) !== null) (to as unknown as Record<string, unknown>)[k] = structuredClone(from[k]);
  if (from.sub) to.sub = Graph.fromDict(from.sub.toDict());
};
const sameArgs = (a: Arg[], b: Arg[]) => sortedJson(a) === sortedJson(b);
const titleH = (args: Arg[]) => (gridWords({ args })[0] ? GRID_TITLE_H : 0);
const kindOf = (n: GNode | undefined | null) => (n ? typeOf(n).kind : "");
const many = (n: number, one: string, more: string) => `${n} ${n === 1 ? one : more}`;

export class Changes extends State {
  clipboard: Snap | null = null;
  private pastes = 0;

  /** Een ingreep in de draden: daarna klopt de indeling niet meer. */
  protected join(src: Uid, dst: Uid, slot: number, out = 0) { this.graph.connect(src, dst, slot, out); this.changed(); }
  protected cut(l: Link) { this.graph.disconnect(...l); this.changed(); }
  protected exists(uids: Iterable<Uid>): Uid[] { const { nodes } = this.graph; return [...uids].filter((u) => nodes.has(u)); }

  // ---- een box in een draad zetten --------------------------------------------------------------------------------------------
  /** De draad waar elke box over ligt en in gezet zou worden: hoogstens een box per draad, die het dichtst bij het midden wint. */
  insertPreview(uids: Set<Uid>): Map<Uid, Link> {
    const pairs: { d: number; u: Uid; link: Link }[] = [], out = new Map<Uid, Link>(), used = new LinkMap<true>();
    for (const u of uids) {
      const b = this.box(u), [x, y, w, h] = b.at;
      if (!b.ins.size || !b.outs.length) continue;        // (zonder uitgang kan de draad niet verder)
      for (const { link, pts } of this.linesNear(b.at)) {
        if (uids.has(link[0]) || uids.has(link[1]) || !this.crosses(pts, b.at)) continue;
        const [mx, my] = midpoint(pts);
        pairs.push({ d: Math.hypot(mx - (x + w / 2), my - (y + h / 2)), u, link });
      }
    }
    for (const { u, link } of sortBy(pairs, (p) => [p.d, p.u])) {
      if (out.has(u) || used.has(link)) continue;
      out.set(u, link);
      used.set(link, true);
    }
    return out;
  }
  protected crosses(pts: Point[], r: Rect): boolean { return pts.some((p, k) => k > 0 && segInRect(pts[k - 1], p, r)); }

  private insert(u: Uid, link: Link) {
    const linked = new Set(this.graph.links.filter((l) => l[1] === u).map((l) => l[2])), free = [...this.box(u).ins.keys()].find((k) => !linked.has(k)) ?? 0, out = this.graph.outletOf(link);
    this.cut(link);
    this.join(link[0], u, free, out);
    this.join(u, link[1], link[2]);
  }
  protected insertIntoLinks(uids: Set<Uid>): number {
    const todo = this.insertPreview(uids);
    for (const [u, link] of todo) this.insert(u, link);
    if (todo.size) {
      this.msg = `${many(todo.size, "box", "boxen")} in een draad geplaatst`;
      this.restructure();
    }
    return todo.size;
  }

  // ---- verwijderen ----------------------------------------------------------------------------------------------------------------
  /** Haalt `group` uit de keten: draden naar buiten vervallen, en wat de groep voedde loopt door naar wat hij voedde. */
  protected bridgeOut(group: Set<Uid>): number {
    const g = this.graph, links = [...g.links], ins = new Map<Uid, Link>();     // per box de laagste aangesloten ingang (niet van zichzelf)
    for (const l of [...links].sort((a, b) => a[2] - b[2])) if (l[0] !== l[1] && !ins.has(l[1])) ins.set(l[1], l);
    const source = (u: Uid): [Uid, number] | null => {
      const seen = new Set<Uid>();
      for (let out = 0; ;) {
        if (!group.has(u)) return [u, out];
        if (seen.has(u)) return null;
        seen.add(u);
        const l = ins.get(u);
        if (!l) return null;
        out = g.outletOf(l);
        u = l[0];
      }
    };
    const bridges = links.flatMap(([s, d, slot]) => { const from = group.has(s) && !group.has(d) ? source(s) : null; return from ? [[from[0], d, slot, from[1]] as const] : []; });
    for (const l of links) if (group.has(l[0]) !== group.has(l[1])) this.cut(l);
    for (const b of bridges) this.join(...b);
    return bridges.length;
  }

  deleteSelection() {
    this.action(() => {
      if (!this.sel.size && !this.selLinks.size) return;
      for (const l of this.selLinks) this.cut(l);
      this.selLinks = new LinkSet();
      this.bridgeOut(this.sel);                        // de draad loopt door waar de box zat
      for (const u of this.sel) this.graph.removeNode(u);
      this.sel = new Set();
      this.changed();
      this.restructure();
    });
  }

  // ---- eigenschappen --------------------------------------------------------------------------------------------------------------
  /** Blokvertraging op de geselecteerde draden: allemaal aan, of uit als ze al allemaal aan staan. */
  toggleBlockDelay() {
    this.action(() => {
      const g = this.graph, links = [...this.selLinks].filter((l) => this.hasLink(l));
      if (!links.length) { this.msg = "selecteer een draad voor blokvertraging (B)"; return; }
      const on = !links.every((l) => g.blockDelays.has(l)), said = links.filter((l) => g.blockDelays.has(l) !== on).map((l) => g.toggleBlockDelay(l)), bad = said.filter((m) => !/^blokvertraging (aan|uit)/.test(m));
      this.msg = bad.length ? bad[0] : said.length === 1 ? said[0] : `blokvertraging ${on ? "aan" : "uit"} op ${said.length} draden`;
      this.changed();
      if (bad.length < said.length) this.restructure();
    });
  }

  rateOk(u: Uid, rate: Rate | null): boolean {
    const n = this.graph.nodes.get(u);
    return !!n && (rate ? canForce(typeOf(n), rate) : !!n.rate);
  }
  /** Forceert de geselecteerde boxen naar block of sample; null: automatisch, volgt de ingangen. */
  setRate(rate: Rate | null) {
    this.action(() => {
      const uids = this.exists(this.sel), ok = uids.filter((u) => this.rateOk(u, rate)), label = RATE_LABEL[rate ?? "auto"], skip = uids.length - ok.length;
      if (!ok.length) {
        this.msg = uids.length ? `deze box kan niet naar ${label} (MIDI is altijd block-rate; DaisySP en adc/dac altijd sample-rate)` : "selecteer een box om zijn rate te forceren (R)";
        return;
      }
      for (const u of ok) if (rate) this.graph.node(u).rate = rate; else delete this.graph.node(u).rate;
      this.msg = `rate: ${label}${ok.length > 1 ? ` (${ok.length} boxen)` : ""}${skip && rate ? `, ${skip} overgeslagen (kan niet)` : ""}`;
      this.changed();
      this.restructure();
    });
  }
  /** Automatisch, block, sample, automatisch; wat voor geen enkele box kan slaat hij over. */
  cycleRate() {
    const uids = sorted(this.exists(this.sel)), order = [null, "block", "sample"] as const, k = uids.length ? order.indexOf(this.graph.node(uids[0]).rate ?? null) : 0;
    const next = [1, 2, 3].map((s) => order[(k + s) % 3]).find((r) => !r || uids.some((u) => this.rateOk(u, r)));
    this.setRate(next ?? null);
  }

  /** Ingangen links en uitgangen rechts, of weer boven en onder. Is een deel al gedraaid, dan gaat eerst de rest mee. */
  flip() {
    this.action(() => {
      const uids = sorted(this.exists(this.sel)).filter((u) => this.box(u).ins.size || this.box(u).outs.length);
      if (!uids.length) { this.msg = "selecteer een box met in- of uitgangen om ze te draaien (T)"; return; }
      const on = !uids.every((u) => this.box(u).flip);
      for (const u of uids) if (on) this.graph.node(u).flip = true; else delete this.graph.node(u).flip;
      this.changed();
      this.untangle(uids, this.others(uids), 0);       // een gedraaide box is iets hoger: alleen weg als hij iets raakt
    });
  }
  /** Een slider liggend of staand maken. */
  turnSlider() {
    this.action(() => {
      const [u] = this.sel, b = this.box(u), { n } = b, [dw, dh] = WIDGET_SIZE.slider[0], tag = b.at[3] - tagRect(b)[0][3], h = n.h ? n.h - tag : dh;     // (de strook van MIDI-learn hoort niet bij de schuif)
      [n.w, n.h] = [h, (n.w || dw) + tag];
      this.touched(u);
      this.settle([u]);
    });
  }

  // ---- MIDI-learn ------------------------------------------------------------------------------------------------------------------------
  /** De boxen `uids` en de bediening erin waarvoor can waar is, in leesvolgorde: rij voor rij, van links naar rechts. */
  reading(uids: Iterable<Uid>, can: (p: Part) => boolean): Ref[] {
    const found = this.exists(uids).flatMap((uid) => { const b = this.box(uid); return [b, ...b.items].filter(can).map((p) => ({ ref: { uid, fid: p.fid }, at: p.at })); });
    const rows: (typeof found)[] = [];
    for (const f of sortBy(found, (x) => [x.at[1], x.at[0]])) {
      const row = rows.at(-1);
      if (row && f.at[1] <= row[0].at[1] + row[0].at[3] / 2) row.push(f);       // begint boven het midden van de eerste van de rij
      else rows.push([f]);
    }
    return rows.flatMap((row) => sortBy(row, (x) => [x.at[0]])).map((x) => x.ref);
  }
  /** Koppelt bediening n (in box uid) aan een MIDI-bericht. */
  setLearn(uid: Uid, n: GNode, learn: Learn) {
    this.action(() => {
      if (sortedJson(n.learn ?? null) === sortedJson(learn)) return;
      n.learn = learn;
      this.changed();
      this.restructure();
      this.settle([uid]);                              // het label maakt hem groter
    });
  }
  /** De argumenten van midi-box uid, met het bericht waar ze vandaan komen. */
  setArgs(uid: Uid, args: Arg[], learn: Learn) {
    this.action(() => {
      const n = this.graph.node(uid);
      n.learn = learn;
      n.args = args;
      this.graph.pruneLinks();
      this.changed();
      this.restructure();
    });
  }
  clearLearn(refs: Ref[]) {
    this.action(() => {
      for (const ref of refs) delete this.part(ref)?.n.learn;
      this.changed();
      this.restructure();
    });
  }

  // ---- kopieren en plakken ----------------------------------------------------------------------------------------------------------
  /** De selectie als tekst voor het klembord, of null als er niets geselecteerd is. */
  copy(): string | null {
    if (!this.sel.size) { this.msg = "niets geselecteerd om te kopieren"; return null; }
    this.clipboard = snapshot(this.graph, sorted(this.sel));
    this.pastes = 0;
    this.msg = `${many(this.sel.size, "box", "boxen")} gekopieerd`;
    return toClipboard(this.clipboard);
  }
  /** Plakt `text` (van het klembord; is dat iets anders, dan wat hier het laatst gekopieerd is). at: waar de linkerbovenhoek komt; zonder
   *  komt elke volgende kopie iets verder naar rechtsonder. */
  paste(text: string | null, at: Point | null): boolean {
    return this.action(() => {
      const cb = (text && fromClipboard(text)) || this.clipboard;
      if (!cb) { this.msg = "klembord is leeg"; return false; }
      if (this.graph.nodes.size + cb.nodes.length > this.maxNodes) { this.msg = `niet geplakt: maximaal ${this.maxNodes} nodes`; return false; }
      const [x, y] = [0, 1].map((k) => Math.min(...cb.nodes.map((n) => n.pos[k])));
      const [dx, dy] = at ? [at[0] - x, at[1] - y] : [20 * ++this.pastes, 20 * this.pastes];
      this.sel = new Set(this.make(cb, dx, dy));
      this.selLinks = new LinkSet();
      this.msg = "";
      this.settle(this.sel);
      this.restructure();
      return true;
    });
  }
  protected make(s: Snap, dx: number, dy: number): Uid[] {
    const out = instantiate(this.graph, s, dx, dy);
    this.changed();
    return out;
  }

  // ---- subpatches ----------------------------------------------------------------------------------------------------------------------
  /** De selectie wordt een subpatch: elke bron erbuiten een inlet, elke uitgang die naar buiten ging een outlet, van links naar rechts.
   *  De in- en uitgangen van de subpatch waar je in zit blijven staan: anders klopt de box erbuiten niet meer.
   *  cond: een if-box; zijn eerste ingang is de nog losse voorwaarde. */
  encapsulate(cond = false): boolean {
    return this.action(() => {
      const g = this.graph, S = new Set(this.exists(this.sel).filter((u) => kindOf(g.node(u)) !== "port")), uids = sorted(S), sub = new Graph(), now = new Map<Uid, Uid>();
      if (!S.size) { this.msg = "niets geselecteerd om samen te nemen"; return false; }
      type Port = { u: Uid; out: number; ends: [Uid, number][] };
      const ins = new Map<string, Port>(), outs = new Map<string, Port>();
      for (const l of g.links) {
        const m = S.has(l[1]) && !S.has(l[0]) ? ins : S.has(l[0]) && !S.has(l[1]) ? outs : null, out = g.outletOf(l), key = `${l[0]},${out}`;
        if (!m) continue;
        if (!m.has(key)) m.set(key, { u: l[0], out, ends: [] });
        m.get(key)!.ends.push([l[1], l[2]]);
      }
      const rects = uids.map((u) => this.rect(u)), minx = Math.min(...rects.map((r) => r[0])), miny = Math.min(...rects.map((r) => r[1])), maxy = Math.max(...rects.map((r) => r[1] + r[3]));
      for (const u of uids) {
        const n = g.node(u), [x, y] = n.pos!, nu = sub.addNode(typeOf(n).name, [...n.args], [x - minx + 20, y - miny + 50]);
        copyProps(n, sub.node(nu));
        now.set(u, nu);
      }
      for (const l of g.links) {
        if (!S.has(l[0]) || !S.has(l[1])) continue;
        const nl: Link = [now.get(l[0])!, now.get(l[1])!, l[2]];
        sub.connect(...nl, g.outletOf(l));
        if (g.fixedDelays.has(l)) sub.fixedDelays.add(nl);
        if (g.blockDelays.has(l)) sub.blockDelays.add(nl);
      }
      const xOf = (u: Uid) => sub.node(now.get(u)!).pos![0], first = cond ? 1 : 0, left = (p: Port) => Math.min(...p.ends.map(([u]) => xOf(u)));
      const orderIn = sortBy(ins.values(), (p) => [left(p), p.u, p.out]), orderOut = sortBy(outs.values(), (p) => [xOf(p.u), p.u, p.out]);
      let last = -1e9;
      if (cond) {
        last = Math.min(...uids.map(xOf)) - 60;
        sub.addNode("inlet", ["aan", 0], [last, 10]);
      }
      orderIn.forEach((p, k) => {
        const u = sub.addNode("inlet", [k + first], [(last = Math.max(left(p), last + 14)), 10]);
        for (const [d, slot] of p.ends) sub.connect(u, now.get(d)!, slot);
      });
      last = -1e9;
      orderOut.forEach((p, k) => sub.connect(now.get(p.u)!, sub.addNode("outlet", [k], [(last = Math.max(xOf(p.u), last + 14)), maxy - miny + 90]), 0, p.out));
      for (const u of uids) g.removeNode(u);
      const name = this.freeName(), P = cond ? g.addNode("if", [], [minx, miny]) : g.addNode("patcher", [name], [minx, miny]);
      g.node(P).sub = sub;
      orderIn.forEach((p, k) => g.connect(p.u, P, k + first, p.out));
      orderOut.forEach((p, k) => p.ends.forEach(([d, slot]) => g.connect(P, d, slot, k)));
      this.only([P]);
      this.changed();
      this.settle([P]);
      this.within([...this.path, P], () => this.untangle(this.uids(), []));     // in- en uitgangen in de subpatch niet over elkaar
      this.restructure();
      this.msg = cond ? `${many(S.size, "box", "boxen")} in een if gezet: sluit de voorwaarde aan op de eerste ingang (tot dan staat hij uit)`
        : `${many(S.size, "box", "boxen")} samengenomen in '${name}' (Ctrl+klik opent de subpatch, dubbelklik geeft hem een andere naam)`;
      return true;
    });
  }
  private only(uids: Iterable<Uid>) {
    this.sel = new Set(uids);
    for (const l of [...this.selLinks]) this.selLinks.delete(l);
  }
  // ---- subpatches als bestand ------------------------------------------------------------------------------------------------------------
  /** De map subpatchers/ van het project, of null: een los bestand. */
  files: SubFiles | null = null;
  private fileOf(name: string): Graph | null { return this.files?.read(name) ?? null; }
  /** De enige geselecteerde box, als het een subpatch met een naam is. */
  private oneSub(): GNode | null {
    const [u] = this.sel, n = this.sel.size === 1 ? this.graph.nodes.get(u) : undefined;
    return n && kindOf(n) === "sub" && subName(n) ? n : null;
  }
  /** Hoe de geselecteerde subpatch zich verhoudt tot zijn bestand, of null buiten een project. */
  protected fileState(): SubState | null { const n = this.oneSub(); return n && this.files ? subState(n, this.files) : null; }
  /** Alle boxen van deze subpatch krijgen de inhoud uit het bestand (Ctrl+Z zet terug). */
  protected reloadFile(): boolean {
    const n = this.oneSub(), name = n && subName(n)!, file = name ? this.fileOf(name) : null;
    if (!file) { this.msg = `geen bestand voor '${name}' in ${SUB_DIR}`; return false; }
    return this.action(() => {
      reloadSub(this.root, name!, file);
      this.graph.pruneLinks();
      this.changed();
      this.restructure();
      this.settle([...this.sel]);
      this.msg = `'${name}' opnieuw geladen uit ${SUB_DIR}`;
      return true;
    });
  }
  /** De naam van de geselecteerde subpatch: zijn bestand wordt overschreven. */
  get subLabel(): string | null { const n = this.oneSub(); return n && subName(n); }

  /** Bestaat deze subpatch nog? */
  has(path: Uid[]): boolean { return !!path.reduce<Graph | undefined>((g, u) => g?.nodes.get(u)?.sub, this.root); }
  /** Doet f alsof een andere subpatch open is. */
  within<T>(path: Uid[], f: () => T): T {
    const keep = this.path;
    this.path = path;
    this.changed();
    try { return f(); } finally { this.path = keep; this.changed(); }
  }
  private patcherNodes() { return walkPatchers(this.root).map(([, , n]) => n); }
  /** De namen van alle subpatches in de patch. */
  patcherNames(): Set<string> { return new Set(this.patcherNodes().map(subName).filter((x) => x !== null)); }
  private freeName(): string {
    const used = this.patcherNames();
    let k = 1;
    while (used.has(`sub${k}`)) k++;
    return `sub${k}`;
  }

  /** Klapt de geselecteerde subpatch (of if) uit: zijn boxen komen los op zijn plek, met rechtstreekse draden. */
  explode(): boolean {
    return this.action(() => {
      const g = this.graph, [P] = this.sel, n = this.sel.size === 1 ? g.nodes.get(P) : undefined;
      if (!n || !["sub", "if"].includes(kindOf(n))) { this.msg = "selecteer een subpatch om uit te klappen"; return false; }
      const sub = n.sub!, real = sorted(sub.nodes.keys()).filter((u) => kindOf(sub.node(u)) !== "port");
      if (g.nodes.size - 1 + real.length > this.maxNodes) { this.msg = `niet uitgeklapt: maximaal ${this.maxNodes} nodes`; return false; }
      const ins = portsOf(sub, "inlet"), outs = portsOf(sub, "outlet"), feeds = new Map(g.links.filter((l) => l[1] === P).map((l) => [l[2], [l[0], g.outletOf(l)] as const]));
      const reads = g.links.filter((l) => l[0] === P).map((l) => ({ k: g.outletOf(l), to: l[1], slot: l[2] })), [px, py] = n.pos!;
      const at = (k: 0 | 1) => (real.length ? Math.min(...real.map((u) => sub.node(u).pos![k])) : 0), mx = at(0), my = at(1), vals = new Map(Object.entries(n.params ?? {})) as Map<string, number | Expr>, now = new Map<Uid, Uid>();
      for (const u of real) {
        const m = sub.node(u), [x, y] = m.pos!, nu = g.addNode(typeOf(m).name, m.args.map((a) => substExpr(a, vals)), [px + x - mx, py + y - my]), c = g.node(nu);
        copyProps(m, c);
        if (kindOf(m) === "sub" && (vals.size || !empty(m.params))) {       // zijn waarden: geerfd en eigen
          const mine = Object.fromEntries(Object.entries(m.params ?? {}).map(([k, v]) => [k, substExpr(v, vals)]));
          c.params = { ...Object.fromEntries([...vals].filter(([k]) => !(k in mine))), ...mine };
        }
        now.set(u, nu);
      }
      /** De bron buiten de subpatch voor een draad die erin bij uitgang `out` van box s begint. */
      const source = (s: Uid, out: number, seen: Uid[] = []): readonly [Uid, number] | undefined => {
        if (now.has(s)) return [now.get(s)!, out];
        const from = ins.includes(s) && !seen.includes(s) ? feeds.get(ins.indexOf(s)) : undefined;
        return from?.[0] === P ? through(from[1], [...seen, s]) : from;        // een draad van de subpatch naar zichzelf
      };
      /** De bron van uitgang k van de subpatch. */
      const through = (k: number, seen: Uid[] = []) => {
        const l = k < outs.length ? sub.links.find((x) => x[1] === outs[k] && x[2] === 0) : undefined;
        return l && source(l[0], sub.outletOf(l), seen);
      };
      const todo: { from: readonly [Uid, number]; to: Uid; slot: number; inner?: Link }[] = [];
      for (const l of sub.links) {
        const from = now.has(l[1]) ? source(l[0], sub.outletOf(l)) : undefined;
        if (from) todo.push({ from, to: now.get(l[1])!, slot: l[2], inner: now.has(l[0]) ? l : undefined });
      }
      for (const { k, to, slot } of reads) {
        const from = to === P ? undefined : through(k);
        if (from) todo.push({ from, to, slot });
      }
      g.removeNode(P);
      for (const { from, to, slot, inner } of todo) {
        g.connect(from[0], to, slot, from[1]);
        if (inner && sub.fixedDelays.has(inner)) g.fixedDelays.add([from[0], to, slot]);
        if (inner && sub.blockDelays.has(inner)) g.blockDelays.add([from[0], to, slot]);
      }
      this.only(now.values());
      this.changed();
      this.settle(this.sel);
      this.restructure();
      this.msg = `${kindOf(n) === "if" ? "if" : `subpatch '${n.args.filter((a) => typeof a === "string").join(" ")}'`} uitgeklapt: ${many(now.size, "box", "boxen")}`;
      return true;
    });
  }

  // ---- plaatsen --------------------------------------------------------------------------------------------------------------------------
  selectAll() { this.sel = new Set(this.graph.nodes.keys()); this.selLinks = new LinkSet(this.graph.links); }

  protected others(uids: Iterable<Uid>): Uid[] { const mine = new Set(uids); return [...this.graph.nodes.keys()].filter((u) => !mine.has(u)); }
  private moveBy(uids: Iterable<Uid>, [dx, dy]: Point) { for (const u of uids) { const [x, y] = this.graph.node(u).pos!; this.put(u, x + dx, y + dy); } }
  protected overlapping(uids: Uid[]): boolean {
    const rects = this.others(uids).map((u) => this.rect(u));
    return this.exists(uids).some((u) => rects.some((r) => overlap(this.rect(u), r)));
  }

  /** Zet de groep als geheel op de dichtstbijzijnde vrije plek, en haalt daarna boxen erin die elkaar raken uit elkaar. */
  protected settle(uids: Iterable<Uid>) {
    const mine = this.exists(uids), rest = this.others(mine);
    if (!mine.length) return;
    const off = freeOffset(mine.map((u) => this.rect(u)), rest.map((u) => this.rect(u)));
    if (off && (off[0] || off[1])) this.moveBy(mine, off);
    if (mine.length > 1) this.untangle(mine, rest);
  }
  /** Zet de boxen een voor een (van boven naar onder, van links naar rechts) op een vrije plek; alleen wie dichter dan `gap` bij een
   *  ander ligt gaat weg. Geeft hoeveel er verschoven zijn. */
  protected untangle(uids: Iterable<Uid>, fixed: Uid[], gap = GAP): number {
    const placed = fixed.map((u) => this.rect(u)), pos = (u: Uid) => this.graph.node(u).pos!;
    let moved = 0;
    for (const u of sortBy(uids, (x) => [pos(x)[1], pos(x)[0], x])) {
      const r = this.rect(u), off = placed.some((o) => overlap(r, o, gap)) ? freeOffset([r], placed) : null;
      if (off) {
        this.moveBy([u], off);
        if (off[0] || off[1]) moved++;
      }
      placed.push(this.rect(u));
    }
    return moved;
  }
  /** Haalt overlappende boxen uit elkaar, in de hele patch. */
  override fixOverlaps(): number {
    return this.action(() => {
      let n = 0;
      const todo: Uid[][] = [[]];
      while (todo.length) {
        const path = todo.pop()!;
        this.within(path, () => {
          n += this.untangle(this.uids(), [], 0);
          for (const u of this.uids()) if (this.graph.node(u).sub) todo.push([...path, u]);
        });
      }
      if (n) this.msg = `${many(n, "overlappende box", "overlappende boxen")} uit elkaar gezet (Ctrl+Z zet ze terug)`;
      return n;
    });
  }

  /** De selectie een stukje schuiven; niet als hij dan een andere box zou raken (tenzij hij die al raakte). */
  nudge(dx: number, dy: number) {
    this.action(() => {
      const was = this.exists(this.sel).map((u) => ({ u, r: this.rect(u) })), rest = this.others(this.sel).map((u) => this.rect(u));
      for (const { u, r } of was) this.put(u, Math.max(0, r[0] + dx), Math.max(0, r[1] + dy));
      if (was.some(({ u, r }) => rest.some((o) => overlap(this.rect(u), o) && !overlap(r, o)))) for (const { u, r } of was) this.put(u, r[0], r[1]);
    });
  }

  /** Uitlijnen (vanaf twee boxen) of gelijk verdelen (vanaf drie). */
  align(mode: AlignMode): boolean {
    return this.action(() => {
      const us = this.exists(this.sel), dist = mode.startsWith("verdeel"), need = dist ? 3 : 2, k = ["links", "rechts", "midden horizontaal", "verdeel horizontaal"].includes(mode) ? 0 : 1;
      if (us.length < need) { this.msg = `selecteer minstens ${need} boxen om te ${dist ? "verdelen" : "uitlijnen"}`; return false; }
      const all = us.map((u) => ({ u, at: this.rect(u)[k], size: this.rect(u)[k + 2] })), lo = Math.min(...all.map((b) => b.at)), hi = Math.max(...all.map((b) => b.at + b.size));
      const set = (u: Uid, v: number) => { const p: [number, number] = [...this.graph.node(u).pos!]; p[k] = v; this.put(u, Math.max(0, p[0]), Math.max(0, p[1])); };
      if (dist) {
        const order = sortBy(all, (b) => [b.at, b.u]), end = order[order.length - 1], gap = (end.at + end.size - lo - all.reduce((t, b) => t + b.size, 0)) / (all.length - 1);
        let at = lo;
        for (const b of order) { set(b.u, at); at += b.size + gap; }
      } else for (const b of all) set(b.u, mode === "links" || mode === "boven" ? lo : mode === "rechts" || mode === "onder" ? hi - b.size : (lo + hi) / 2 - b.size / 2);
      this.untangle(us, this.others(us));
      return true;
    });
  }

  // ---- de tekst van een box ------------------------------------------------------------------------------------------------------------
  /** Begint een nieuwe box; is er een draad geselecteerd, dan midden op die draad. */
  newBox(x: number, y: number): boolean {
    if (this.graph.nodes.size >= this.maxNodes) { this.msg = `maximaal ${this.maxNodes} nodes`; return false; }
    const one = this.selLink, link = one && this.hasLink(one) ? one : null;
    if (link) { const [mx, my] = midpoint(this.points(link)); [x, y] = [mx - 10, my - BOX_H / 2]; }
    this.only([]);
    this.msg = "";
    this.edit = { uid: null, x: Math.max(0, x), y: Math.max(0, y), text: "", insert: link };
    return true;
  }
  /** De tekst van de enige geselecteerde box bewerken. */
  editSelected(): boolean {
    const [u] = this.sel;
    if (this.edit || this.drag || this.sel.size !== 1 || !this.graph.nodes.has(u)) return false;
    this.beginEdit(u);
    return true;
  }
  protected beginEdit(u: Uid) {
    const n = this.graph.node(u), [x, y] = n.pos!;
    this.sel = new Set([u]);
    this.msg = "";
    this.edit = { uid: u, x, y, text: textOf(n, typeOf(n)), insert: null };
  }
  cancelEdit() { this.edit = null; }
  /** Een klik ernaast: geldige tekst geldt, andere vervalt. */
  finishEdit(text: string) { if (this.edit && !this.commitEdit(text)) this.cancelEdit(); }

  /** Neemt de getypte tekst over. False: hij klopt niet (zie msg) en de box blijft open. */
  commitEdit(text: string): boolean {
    const ed = this.edit;
    text = text.trim();
    if (!ed || !text) { this.edit = null; return true; }
    let t: Typed;
    try { t = this.read(text, ed); } catch (e) {
      if (!(e instanceof BoxTextError) && !(e instanceof TextError)) throw e;
      this.msg = e instanceof TextError ? e.text : e.message;
      return false;
    }
    return this.action(() => this.apply(ed, t));
  }

  private read(text: string, ed: Edit): Typed {
    const sub = this.subText(text, ed);
    if (sub) return sub;
    const [spec, args] = parseBoxText(text, this.names(text));
    return { spec, args, sub: spec.kind === "expr" ? exprGraph(args[0] as string, this.names(args[0] as string)) : null, params: {}, named: false };
  }

  private apply(ed: Edit, t: Typed): boolean {
    const { spec, args, params } = t, g = this.graph, before = ed.uid === null ? undefined : g.nodes.get(ed.uid), kind = kindOf(before);
    const wasParam = kind === "param" ? (before!.args[0] as string) : null, wasParams = { ...before?.params }, wasSub = kind === "sub" ? subName(before!) : null;
    this.msg = "";
    const uid = ed.uid === null ? this.addBox(ed, t) : (this.changeBox(ed.uid, t), ed.uid), n = g.node(uid);
    this.edit = null;
    if (spec.kind === "sub" && sortedJson(n.params ?? {}) !== sortedJson(params)) {
      if (empty(params)) delete n.params; else n.params = params;
      this.restructure();
    }
    if (wasParam !== null && spec.kind === "param" && args[0] !== wasParam) {      // een parameter hernoemd: waar hij gebruikt wordt ook
      const keep = new Set(this.patcherNodes().filter((m) => Object.hasOwn(m.params ?? {}, wasParam)).map((m) => subName(m) ?? "")), k = renameName(g, wasParam, args[0] as string, keep);
      if (k) {
        this.msg = `'${wasParam}' heet nu '${args[0]}' (ook op ${many(k, "plek", "plekken")} waar hij gebruikt wordt)`;
        this.restructure();
      }
    }
    if (spec.kind === "sub" && before && !empty(wasParams)) this.renameValue(n, wasParams, params);
    if (spec.kind === "sub" && (ed.uid === null || wasSub !== args[0] || (t.named && t.sub))) {     // nieuw, hernoemd of andere inhoud: deelt met de andere van die naam
      const other = this.patcherNodes().find((m) => m !== n && subName(m) === subName(n));
      if (other?.synced) n.synced = other.synced;
      else {
        const file = this.fileOf(subName(n)!), hash = file && contentHash(file);
        if (hash && hash === contentHash(n.sub!)) n.synced = hash; else delete n.synced;
      }
    }
    if (spec.kind === "port") numberPorts(g, false);   // [in] zonder nummer: het eerste vrije
    this.changed();
    this.settle([uid]);
    return true;
  }

  private addBox(ed: Edit, { spec, args, sub }: Typed): Uid {
    const uid = this.graph.addNode(spec.name, args, [ed.x, ed.y]), n = this.graph.node(uid);
    if (sub && spec.kind === "sub") copyDef(sub, n);
    else if (sub) n.sub = sub;
    this.changed();
    this.sel = new Set([uid]);
    if (ed.insert && this.hasLink(ed.insert)) {
      const b = this.box(uid);
      if (b.ins.size && b.outs.length) this.insert(uid, ed.insert);
      else this.msg = `'${spec.name}' heeft geen ${b.ins.size ? "uitgang" : "ingang"}: niet in de draad geplaatst`;
    }
    this.restructure();
    return uid;
  }

  private changeBox(uid: Uid, { spec, args, sub }: Typed) {
    const g = this.graph, n = g.node(uid), old = typeOf(n), box = ["sub", "loop", "if"].includes(spec.kind), changed = old !== spec || !sameArgs(n.args, args);
    if (spec.grid && old.grid) {
      if (n.cells?.length) n.cells = renumberCells(n.cells, n, { args });         // row of col: elke cel blijft op zijn plek staan
      if (n.h) n.h += titleH(args) - titleH(n.args);   // een naam erbij of weg: de cellen houden hun maat
    }
    if (n.sub && spec.kind === "sub" && subName(n) !== nameArg(args)) this.renamed.push([...this.path, uid]);
    if (box && (!n.sub || old === EXPR)) n.sub = newSub(spec);
    n.type = spec.id;
    n.args = args;
    if (sub && spec.kind === "sub") copyDef(sub, n);
    else if (sub) n.sub = sub;
    else if (old === EXPR) { if (!box) delete n.sub; }
    else if (old !== spec) {
      if (!spec.grid) delete n.cells;                  // (van de ene matrix naar de andere: MIDI-learn per cel blijft)
      if (spec.kind !== "sub") {                       // (een subpatch die een if of loop wordt houdt zijn inhoud)
        delete n.params;
        delete n.synced;
        if (!box) delete n.sub;
      }
    } else if (!changed) return;
    if (sub || (old !== spec && old !== EXPR)) delete n.val;
    if (!changed && spec.kind !== "sub") return;
    g.pruneLinks();                                    // draden naar aansluitingen die er niet meer zijn vervallen
    this.changed();
    this.restructure();
  }

  /** Een waarde van een subpatch-box kreeg een andere naam: ook in de subpatch en bij zijn andere boxen. */
  private renameValue(n: GNode, old: Params, now: Params) {
    const gone = Object.keys(old).filter((k) => !(k in now)), came = Object.keys(now).filter((k) => !(k in old)), name = subName(n);
    if (gone.length !== 1 || came.length !== 1) return;
    const [a] = gone, [b] = came;
    for (const m of this.patcherNodes()) {
      if (subName(m) !== name) continue;
      if (![...m.sub!.nodes.values()].some((x) => kindOf(x) === "param" && x.args[0] === a)) renameName(m.sub!, a, b);
      if (m === n) continue;
      m.params = m.params && a in m.params ? Object.fromEntries(Object.entries(m.params).map(([k, v]) => [k === a ? b : k, v])) : { ...m.params, [b]: { expr: a } };     // (die gebruikte hem van buiten: blijft zo)
    }
    this.msg = `'${a}' heet nu '${b}' in subpatch ${name}`;
    this.restructure();
  }

  /** [naam], [naam code], [naam waarde] en [naam x=1]: een subpatch of een parameter; null als het een gewone box is. */
  private subText(text: string, ed: Edit): Typed | null {
    const word = words(text)[0], rest = text.slice(word.length).trim(), low = word.toLowerCase(), subs = new Map<string, GNode>();
    for (const m of this.patcherNodes()) { const k = subName(m); if (k !== null && !subs.has(k)) subs.set(k, m); }
    const oldName = isIdent(word) && legacyOnly(word) && (subs.has(word) || !!this.fileOf(word));           // metro is een oude nodenaam, maar er is een subpatch metro: die wint
    if (!oldName && (!isIdent(word) || LOOKUP.has(low) || ["sub", "in", "out", "for", "loop"].includes(low) || /^=(?!=)/.test(rest))) return null;
    const node = ed.uid === null ? undefined : this.graph.nodes.get(ed.uid), isSub = kindOf(node) === "sub", same = isSub && subName(node!) === word, have = subs.get(word);
    const sub = (args: Arg[], body: Graph | null, params: Params = {}): Typed => ({ spec: named("patcher"), args, sub: body, params, named: true });
    const pairs = paramPairs(rest), value = paramValue(rest);
    if (pairs) {                                       // [echo time_ms=6 fb=0.5]
      if (!have && !isSub) throw new BoxTextError(`'${word}' bestaat niet: maak eerst de subpatch (sub ${word}, of ${word} met code)`);
      return sub([word], same || !have ? null : have.sub!, pairs);
    }
    if (value !== null) {                              // [fb 0.5]
      if (have || this.fileOf(word)) throw new BoxTextError(`'${word}' is al een subpatch: kies een andere naam voor de parameter`);
      const is = (n: GNode | undefined) => kindOf(n) === "param" && n!.args[0] === word;
      if (!is(node) && [...this.graph.nodes.values()].some(is)) throw new BoxTextError(`parameter '${word}' bestaat hier al`);
      return { spec: PARAM, args: [word, value], sub: null, params: {}, named: true };
    }
    if (!rest) {
      if (same) return sub([...node!.args], null);     // niets veranderd
      if (have) return sub([word], have.sub!);         // nog een box van die subpatch
      const file = isSub ? null : this.fileOf(word);
      if (file) return sub([word], file);              // een subpatch die als bestand in het project staat
      if (isSub) return sub([word], null);             // hernoemen
      try { parseBoxText(text, this.names(text)); } catch (e) {
        if (e instanceof BoxTextError) throw new BoxTextError(`${e.message}; een nieuwe subpatch: sub ${word}`);
        throw e;
      }
      return null;
    }
    if (have) throw new BoxTextError(`'${word}' bestaat al: typ ${word} voor nog een box van deze subpatch, of kies een andere naam`);
    if (this.fileOf(word)) throw new BoxTextError(`'${word}' bestaat al als bestand in ${SUB_DIR}: typ ${word} om hem te gebruiken, of kies een andere naam`);
    return sub([word], codeSubpatch(rest, this.names(rest, true)));
  }
}

/** De waarde van [naam waarde]: een getal, of rekenen met namen die geen node zijn; anders null. */
function paramValue(rest: string): number | Expr | null {
  const t = rest.trim().replace(/(?<=\d),(?=\d)/g, ".");
  if (!t || t.includes("\n")) return null;
  const names = sumNames(t);
  if (!names || names.some((n) => !SYSTEM_CONSTS.has(n) && LOOKUP.has(n.toLowerCase()))) return null;
  return pyParse(t) ?? { expr: t.replaceAll(" ", "") };
}
/** De waarden in 'time_ms=6 fb=0.5', of null als het iets anders is. */
function paramPairs(rest: string): Params | null {
  const parts = rest.split(/([A-Za-z_][\p{L}\p{N}_]*)\s*=(?!=)/u), out: Params = {};
  if (parts.length < 3 || parts[0].trim()) return null;
  for (let k = 1; k < parts.length; k += 2) {
    const v = paramValue(parts[k + 1]);
    if (v === null || Object.hasOwn(out, parts[k])) return null;
    out[parts[k]] = v;
  }
  return out;
}
