/** De muis: aanklikken, slepen, draden trekken en ergens anders aansluiten (editor/canvas_mouse.py). */
import { cmpSeq, LinkSet, minBy, sameLink, sortBy, sorted, typeOf, type Link, type Uid } from "../core";
import { gridResize, isGrid, minSize, naturalWidth, opens, wraps, type Part, type Rect } from "../view/layout";
import { SQUARE, textOf, WIDGET_SIZE } from "../view/text";
import { Changes } from "./change";
import { snapshot } from "./clipboard";
import { canUnlearn, learnMode } from "./learnable";
import { around, type Point } from "./geometry";
import { byLink, type Drag, type Guide, type Hit, type Loose } from "./state";

const CLICK_SLOP = 4;                                  // een aansluiting aanklikken zonder verder te bewegen: de draad blijft aan de muis hangen
const GRAB = 9;                                        // een geselecteerde draad bij zijn uiteinde pakken
const SNAP = 18;                                       // een losgelaten draad kiest de dichtstbijzijnde aansluiting binnen deze afstand
const SNAP_D = 6, SNAP_PIN = 10;                       // slepen: uitlijnen op andere boxen, en een box recht onder die waar zijn draad vandaan komt
const RESIZE_SNAP = 4;                                 // laat je een box zo dicht bij zijn gewone maat los, dan volgt hij de tekst weer
const NOTHING: Keys = {};

export interface Keys { shift?: boolean; alt?: boolean; ctrl?: boolean; double?: boolean }
const distinct = (vs: number[]): number[] => [...new Set(vs)];
type Move = Drag & { k: "move" };
type LinkDrag = Drag & { k: "link" };
export interface Handle { at: Point; link: Link; end: "inlet" | "outlet" }
/** Het kleinste getal, zonder op het teken te letten. */
const least = (vs: (number | null)[]): number | null => vs.reduce((a, v) => (v !== null && (a === null || Math.abs(v) < Math.abs(a)) ? v : a), null);
/** De kleinste verschuiving waarmee een van vals op een van cands komt. */
const align = (vals: number[], cands: number[]): number | null => {
  let best: number | null = null;
  for (const v of vals) for (const c of cands) if (Math.abs(c - v) <= SNAP_D && (best === null || Math.abs(c - v) < Math.abs(best))) best = c - v;
  return best;
};
const lines = (at: number, size: number) => [at, at + size / 2, at + size];

export class Canvas extends Changes {
  /** Hangt er een draad aan de muis zonder dat de knop ingedrukt is? */
  get hanging(): boolean { return this.drag?.k === "link" && !!this.drag.hang; }

  mouseDown(px: number, py: number, { shift, alt, ctrl, double }: Keys = NOTHING) {
    if (this.edit) return;
    if (this.drag?.k === "link" && this.drag.hang) {   // de tweede klik: hier komt de draad
      const [x, y] = this.drag.start;
      return Math.hypot(px - x, py - y) <= CLICK_SLOP ? this.cancelWire() : this.finishWire([px, py]);
    }
    this.typing = null;
    this.msg = "";
    this.begin();
    const old = this.selLinks, end = this.handleAt(px, py);
    this.selLinks = new LinkSet();
    if (end) {                                         // een geselecteerde draad bij zijn uiteinde: die kant van alle geselecteerde draden komt los
      this.sel = new Set();
      this.drag = this.loosen([end.link, ...byLink(old).filter((l) => !sameLink(l, end.link) && this.hasLink(l) && l[0] !== l[1])], end.end, [px, py]);
      return;
    }
    const h = this.hit(px, py);
    if (!h) {
      if (!shift) this.sel = new Set();
      else this.selLinks = old;
      this.drag = { k: "rubber", start: [px, py], cur: [px, py], base: new Set(this.sel), baseLinks: new LinkSet(this.selLinks) };
      return;
    }
    if (h.k === "link") {
      this.sel = new Set();
      this.selLinks = new LinkSet(shift ? [...old, h.link] : [h.link]);
      this.focus = null;
    } else this.boxDown(h, px, py, !!shift, !!alt, !!ctrl, !!double);
  }

  private boxDown(h: Exclude<Hit, { k: "link" }>, px: number, py: number, shift: boolean, alt: boolean, ctrl: boolean, double: boolean) {
    const { uid } = h, b = this.box(uid);
    let grab = h.k === "box";                          // de box zelf pakken
    if ("p" in h && h.p !== b) {                       // een cel van een matrix of bediening in een subpatch; met Ctrl of Shift toch de box
      if (!ctrl && !(shift && h.k !== "value")) return this.partDown(h.k, uid, h.p, px, py, shift);
      grab = true;
    }
    this.focus = null;
    if (!grab && "p" in h && (ctrl || (shift && h.k === "press"))) { grab = true; ctrl = false; }     // de bediening zelf verslepen
    if (h.k === "value" && double) grab = true;
    if (grab) return this.moveDown(uid, px, py, shift, alt, ctrl, double);
    if (h.k !== "outlet") this.sel = new Set([uid]);
    const start: Point = [px, py];
    switch (h.k) {
      case "outlet": this.drag = { k: "link", from: { uid, out: h.slot }, start, cur: start }; break;
      case "inlet": {                                  // ook van een ingang naar een uitgang; met Alt pak je de draad die er al zit
        const at = alt ? this.graph.links.find((l) => l[1] === uid && l[2] === h.slot) : undefined;
        this.drag = at ? this.loosen([at], "inlet", start) : { k: "link", to: { uid, slot: h.slot }, start, cur: start };
        break;
      }
      case "resize": {
        const [, , w, w1] = b.at, side = SQUARE.includes(b.widget ?? "") ? Math.max(WIDGET_SIZE[b.widget!][1][0], Math.min(b.n.w || Infinity, b.n.h || Infinity)) : null;
        this.drag = { k: "resize", uid, w: h.w, h: h.h, start, w0: side === null ? w : side === Infinity ? WIDGET_SIZE[b.widget!][0][0] : side, h0: w1 };
        break;
      }
      case "slider": this.drag = { k: "slider", ref: { uid, fid: b.fid } }; this.slide(b, px, py); break;
      case "press": this.press(uid, b); break;
      case "value": this.startTurn(uid, b, px, py, shift);
    }
  }
  private moveDown(uid: Uid, px: number, py: number, shift: boolean, alt: boolean, ctrl: boolean, double: boolean) {
    if (ctrl && !shift && opens(this.graph.node(uid))) return void this.enter(uid);
    if (double) return this.beginEdit(uid);            // bij een subpatch: zijn naam
    let toggle: Uid | null = null;
    if (!this.sel.has(uid)) this.sel = new Set(shift ? [...this.sel, uid] : [uid]);
    else if (shift) toggle = uid;                      // haalt hem pas uit de selectie als je niet gesleept hebt
    this.drag = { k: "move", start: [px, py], toggle, click: shift || alt ? null : uid, orig: this.positions(), alt, guides: [] };
  }
  private positions() { return new Map(sorted(this.sel).map((u) => [u, [...this.graph.node(u).pos!] as Point])); }

  /** Een onderdeel van een box: meteen bedienen; de box wordt de selectie. */
  private partDown(k: "slider" | "value" | "press", uid: Uid, p: Part, px: number, py: number, shift: boolean) {
    this.sel = new Set([uid]);
    this.focus = { uid, fid: p.fid };
    if (k === "press") {
      if (p.widget === "momentary") this.press(uid, p);
      else this.click(p);
    } else if (k === "slider") {
      this.drag = { k, ref: this.focus };
      this.slide(p, px, py);
    } else this.startTurn(uid, p, px, py, shift);
  }

  // ---- draden losmaken en aansluiten ------------------------------------------------------------------------------------------------
  /** Een hangende draad vervalt; was hij losgehaald, dan komt hij terug. */
  cancelWire() { if (this.hanging) this.finishWire(null); }
  private finishWire(at: Point | null) {
    const back = this.drag?.k === "link" && !!this.drag.rewire;
    try { this.drop(at, false); } finally { this.end(); }
    if (back && !this.changes.some((c) => c.k === "structure")) this.restructure();        // er kan intussen iets gestuurd zijn zonder deze draad
  }

  /** Haalt draden aan een kant los en laat ze aan de muis hangen; de eerste is die je pakte. */
  private loosen(links: Link[], end: "inlet" | "outlet", at: Point): LinkDrag {
    const g = this.graph, rewire = links.map((link): Loose => {
      const l = { link, out: g.outletOf(link), fixed: g.fixedDelays.has(link), block: g.blockDelays.has(link) };
      this.cut(link);
      return l;
    }), [{ link, out }] = rewire;
    return { k: "link", ...(end === "inlet" ? { from: { uid: link[0], out } } : { to: { uid: link[1], slot: link[2] } }), start: at, cur: at, rewire };
  }
  /** De handvatten van de geselecteerde draden: daar kun je die kant ergens anders aansluiten. */
  handles(): Handle[] {
    return byLink(this.selLinks).filter((l) => this.hasLink(l) && l[0] !== l[1])
      .flatMap((link): Handle[] => [{ at: this.outletAt(link[0], this.graph.outletOf(link)), link, end: "outlet" }, { at: this.inletAt(link[1], link[2]), link, end: "inlet" }]);
  }
  private handleAt(px: number, py: number): Handle | null {
    const near = this.handles().map((h) => ({ h, d: Math.hypot(px - h.at[0], py - h.at[1]) })).filter((x) => x.d <= GRAB);
    return near.length ? minBy(near, (x) => [x.d, ...x.h.link, x.h.end]).h : null;
  }

  /** De dichtstbijzijnde aansluiting bij de muis: [box, nummer]. */
  snap(end: "inlet" | "outlet", px: number, py: number): [Uid, number] | null {
    let best: { d: number; at: [Uid, number] } | null = null;
    for (const uid of this.graph.nodes.keys()) {
      const b = this.box(uid), [x, y, w, h] = b.at, m = SNAP + 4;
      if (px < x - m || py < y - m || px > x + w + m || py > y + h + m) continue;
      for (const k of end === "inlet" ? b.ins.keys() : b.outs.keys()) {
        const [ax, ay] = end === "inlet" ? this.inletAt(uid, k) : this.outletAt(uid, k), d = Math.hypot(px - ax, py - ay);
        if (d <= SNAP && (!best || d < best.d)) best = { d, at: [uid, k] };
      }
    }
    return best?.at ?? null;
  }
  /** Waar een losgelaten draad op uitkomt: een aansluiting dichtbij, die onder de muis, of de dichtstbijzijnde van de box onder de muis. */
  target(end: "inlet" | "outlet", px: number, py: number): [Uid, number] | null {
    const near = this.snap(end, px, py), h = near ? null : this.hit(px, py);
    if (near || !h || (h.k !== end && h.k !== "box")) return near;
    if (h.k !== "box") return [h.uid, h.slot];
    const b = this.box(h.uid), pin = this.nearest(b, end === "inlet" ? b.ins : b.outs.entries(), px, py);
    if (!pin && end === "inlet") this.msg = `'${textOf(b.n, b.spec)}' heeft geen ingang`;
    return pin && [h.uid, pin[1]];
  }

  /** Laat losgehaalde draden los: aan een uitgang komen ze allemaal, aan ingangen elk aan een eigen, van links naar rechts. Wat niet past
   *  gaat terug. */
  private rewire(d: LinkDrag, at: Point | null) {
    const rw = d.rewire!, g = this.graph, placed = new Map<number, Link>(), to = at && this.target(d.to ? "outlet" : "inlet", ...at);
    if (to && d.to) rw.forEach(({ link }, k) => { this.join(to[0], link[1], link[2], to[1]); placed.set(k, [to[0], link[1], link[2]]); });
    else if (to) {
      const [dst, first] = to, b = this.box(dst), pins = [...b.ins.keys()], after = pins.filter((p) => p >= first), order = sortBy(rw.keys(), (k) => [this.outletAt(rw[k].link[0], rw[k].out)[0], k]);
      order.forEach((k, i) => {
        if (i >= after.length) { this.msg ||= `'${textOf(b.n, b.spec)}' heeft maar ${pins.length} ingang(en): ${rw.length - i} draad/draden terug`; return; }
        this.join(rw[k].link[0], dst, after[i], rw[k].out);
        placed.set(k, [rw[k].link[0], dst, after[i]]);
      });
    }
    rw.forEach(({ link, out, fixed, block }, k) => {
      if (placed.has(k) || g.links.some((l) => l[1] === link[1] && l[2] === link[2])) return;     // aangesloten, of zijn oude ingang is bezet
      this.join(...link, out);
      if (fixed) g.fixedDelays.add(link);
      if (block) g.blockDelays.add(link);
    });
    if (!placed.size) return;
    this.restructure();
    this.selLinks = new LinkSet([...placed.values()].filter((l) => this.hasLink(l)));
  }

  // ---- slepen --------------------------------------------------------------------------------------------------------------------------
  mouseMove(px: number, py: number, { shift = false, alt = false }: Keys = NOTHING) {
    const d = this.drag;
    if (!d) return;
    switch (d.k) {
      case "link":
        if (Math.hypot(px - d.start[0], py - d.start[1]) > CLICK_SLOP) d.moved = true;
        d.cur = [px, py];
        break;
      case "resize": this.resize(d, px - d.start[0], py - d.start[1]); break;
      case "slider": { const p = this.part(d.ref); if (p) this.slide(p, px, py); break; }
      case "value": this.turn(d, py, shift); break;
      case "move": this.moveTo(d, px, py, shift, alt); break;
      case "rubber": this.rubber(d, px, py, alt);
    }
  }

  private rubber(d: Drag & { k: "rubber" }, px: number, py: number, alt: boolean) {
    d.cur = [px, py];
    const [x0, x1] = [d.start[0], px].sort((a, b) => a - b), [y0, y1] = [d.start[1], py].sort((a, b) => a - b), r: Rect = [x0, y0, x1 - x0, y1 - y0];
    this.sel = new Set(d.base);
    this.selLinks = new LinkSet(d.baseLinks);
    if (!alt) for (const u of this.graph.nodes.keys()) { const [x, y, w, h] = this.rect(u); if (x <= x1 && x + w >= x0 && y <= y1 && y + h >= y0) this.sel.add(u); }
    if (alt || !this.sel.size) for (const { link, pts } of this.linesNear(r)) if (this.crosses(pts, r)) this.selLinks.add(link);     // geen box geraakt, of met Alt: de draden
  }

  private resize(d: Drag & { k: "resize" }, dx: number, dy: number) {
    const b = this.box(d.uid), { n } = b, { w, h } = n, square = SQUARE.includes(b.widget ?? "");
    d.touching ??= this.overlapping([d.uid]);          // raakte hij al iets? dan niet tegenhouden
    if (isGrid(b)) gridResize(b, d.w ? d.w0 + dx : null, d.h ? d.h0 + dy : null);
    else if (square) {                                 // blijft vierkant: de grootste verplaatsing telt
      const by = !d.w ? dy : !d.h ? dx : Math.abs(dy) > Math.abs(dx) ? dy : dx;
      n.w = n.h = Math.max(WIDGET_SIZE[b.widget!][1][0], d.w0 + by);
    } else {
      if (d.w) {
        n.w = Math.max(minSize(b)[0], d.w0 + dx);
        if (wraps(b) && Math.abs(n.w - naturalWidth(b)) <= RESIZE_SNAP) delete n.w;           // weer zijn gewone breedte: volgt de tekst
        this.touched(d.uid);
      }
      if (d.h) {
        const min = minSize(this.box(d.uid))[1];       // (een smallere tekstbox heeft meer regels)
        n.h = Math.max(min, d.h0 + dy);
        if (wraps(b) && n.h - min <= RESIZE_SNAP) delete n.h;
      }
    }
    this.touched(d.uid);
    if (!d.touching && this.overlapping([d.uid])) {    // stopt tegen een andere box
      Object.assign(n, { w, h });
      this.touched(d.uid);
    }
    for (const k of ["w", "h"] as const) if (n[k] === undefined) delete n[k];
  }

  private moveTo(d: Move, px: number, py: number, shift: boolean, alt: boolean) {
    let dx = px - d.start[0], dy = py - d.start[1];
    if (shift) d.shift = true;                         // telt ook als je hem bij het loslaten net niet meer vasthoudt
    if ((alt || d.alt) && (dx || dy) && !d.copied && !d.detached && !this.copyDragged(d)) return;
    if (dx || dy) {
      d.moved = true;
      [dx, dy, d.guides] = this.snapMove(d.orig, dx, dy);
    }
    for (const [u, [x, y]] of d.orig) if (this.graph.nodes.has(u)) this.put(u, Math.max(0, x + dx), Math.max(0, y + dy));
    if (d.shift && d.moved && !d.detached) {           // Shift: de boxen laten meteen los, de draad loopt door
      d.detached = true;
      d.bridged = this.bridgeOut(new Set(d.orig.keys()));
      this.restructure();
    }
  }
  /** Alt: de originelen gaan terug en een kopie hangt aan de muis. False: het past niet, het slepen stopt. */
  private copyDragged(d: Move): boolean {
    const uids = this.exists(d.orig.keys());
    d.copied = true;
    for (const u of uids) this.put(u, ...d.orig.get(u)!);
    if (this.graph.nodes.size + uids.length > this.maxNodes) {
      this.msg = `niet gekopieerd: maximaal ${this.maxNodes} nodes`;
      this.drag = null;
      return false;
    }
    if (uids.length) this.sel = new Set(this.make(snapshot(this.graph, uids), 0, 0));
    d.orig = this.positions();
    d.click = d.toggle = null;
    this.restructure();
    return true;
  }

  private still: { orig: Map<Uid, Point>; count: string; rects: Rect[]; pins: Point[]; xs: number[]; ys: number[]; pinXs: number[] } | null = null;
  /** Schuift een gesleepte groep zo dat hij uitlijnt: eerst een draad naar een andere box recht, anders randen, middens en aansluitingen. */
  private snapMove(orig: Map<Uid, Point>, dx: number, dy: number): [number, number, Guide[]] {
    const g = this.graph, count = `${g.nodes.size},${g.links.length}`, mine = this.exists(orig.keys());
    if (this.still?.orig !== orig || this.still.count !== count) {        // de rest staat stil zolang je sleept
      const rest = this.others(orig.keys()).map((u) => this.box(u));
      const rects = rest.map((b) => b.at), pins = rest.filter((b) => !b.flip).flatMap((b) => [...b.ins.values(), ...b.outs].map((p): Point => [p.x, p.y]));
      this.still = { orig, count, rects, pins, xs: distinct(rects.flatMap((r) => lines(r[0], r[2]))), ys: distinct(rects.flatMap((r) => lines(r[1], r[3]))), pinXs: distinct(pins.map((p) => p[0])) };
    }
    const { rects, pins, xs, ys, pinXs } = this.still;
    if (!mine.length || !rects.length) return [dx, dy, []];
    const now = (u: Uid): Point => { const [x, y] = this.rect(u), o = orig.get(u)!; return [o[0] + dx - x, o[1] + dy - y]; };     // zo ver ligt u straks van waar hij nu getekend is
    const across: number[] = [], rows: number[] = [];
    for (const l of g.links) {
      const a = orig.has(l[0]), b = orig.has(l[1]);
      if (a === b) continue;
      const s = this.box(l[0]), t = this.box(l[1]), from = s.outs[g.outletOf(l)], to = t.ins.get(l[2]), m = now(a ? l[0] : l[1]), sign = a ? 1 : -1;
      if (!to || s.flip !== t.flip) continue;
      if (s.flip) rows.push(sign * (to.y - from.y) - m[1]);
      else across.push(sign * (to.x - from.x) - m[0]);
    }
    const near = (ds: number[]) => least(ds.filter((v) => Math.abs(v) <= SNAP_PIN)), [x, y, w, h] = around(mine.map((u): Rect => { const [, , bw, bh] = this.rect(u), o = orig.get(u)!; return [o[0], o[1], bw, bh]; }));
    const mypins = mine.map((u) => this.box(u)).filter((b) => !b.flip).flatMap((b) => { const m = now(b.uid); return [...b.ins.values(), ...b.outs].map((p): Point => [p.x + m[0], p.y + m[1]]); });
    const sx = near(across) ?? least([align(lines(x + dx, w), xs), align(distinct(mypins.map((p) => p[0])), pinXs)]);
    const sy = near(rows) ?? align(lines(y + dy, h), ys);
    const X = x + dx + (sx ?? 0), Y = y + dy + (sy ?? 0), guides: Guide[] = [];
    const guide = (up: boolean) => {
      const k = up ? 0 : 1, o = up ? 1 : 0, [at, size, lo, len] = up ? [X, w, Y, h] : [Y, h, X, w];
      for (const v of lines(at, size)) {
        const on = rects.filter((r) => lines(r[k], r[k + 2]).some((c) => Math.abs(c - v) < 0.5));
        if (on.length) guides.push({ up, at: v, from: Math.min(lo, ...on.map((r) => r[o])), to: Math.max(lo + len, ...on.map((r) => r[o] + r[o + 2])) });
      }
    };
    if (sx !== null) guide(true);
    if (sy !== null) guide(false);
    const mineXs = distinct(mypins.map((p) => p[0])), level = sx === null ? [] : pins.filter((q) => mineXs.some((v) => Math.abs(q[0] - (v + sx)) < 0.5));
    if (sx !== null) for (const p of mypins) for (const q of level) if (Math.abs(q[0] - (p[0] + sx)) < 0.5) { const py = p[1] + (sy ?? 0); guides.push({ up: true, at: q[0], from: Math.min(q[1], py), to: Math.max(q[1], py) }); }
    return [dx + (sx ?? 0), dy + (sy ?? 0), guides];
  }

  // ---- loslaten -----------------------------------------------------------------------------------------------------------------------------
  mouseUp(px: number, py: number, shift = false) {
    const d = this.drag;
    if (d?.k === "link" && !d.moved && Math.hypot(px - d.start[0], py - d.start[1]) <= CLICK_SLOP) { d.hang = true; return; }     // geklikt: de draad blijft hangen tot de volgende klik
    try { this.drop([px, py], shift); } finally { this.end(); }
  }

  /** Klaar met slepen; at null: nergens. */
  private drop(at: Point | null, shift: boolean) {
    const d = this.drag;
    if (d?.k === "press") this.letGo();
    this.drag = null;
    if (d?.k === "link") {
      if (d.rewire) this.rewire(d, at);
      else if (at) this.connectAt(d, at);
    } else if (d?.k === "slider" && at) { const p = this.part(d.ref); if (p) this.slide(p, ...at); }
    else if (d?.k === "move") this.dropBoxes(d, shift);
  }
  private connectAt(d: LinkDrag, at: Point) {
    const to = this.target(d.from ? "inlet" : "outlet", ...at);
    if (!to) return;
    const [src, out] = d.from ? [d.from.uid, d.from.out] : to, [dst, slot] = d.to ? [d.to.uid, d.to.slot] : to, link: Link = [src, dst, slot];
    if (this.hasLink(link) && this.graph.outletOf(link) === out) return;
    this.join(src, dst, slot, out);                    // lussen en een draad naar zichzelf zijn feedback en mogen
    this.restructure();
  }
  private dropBoxes(d: Move, shift: boolean) {
    const uids = new Set(d.orig.keys());
    if (!d.moved) {
      const p = d.click !== null && this.graph.nodes.has(d.click) ? this.box(d.click) : null;
      if (p?.widget === "toggle" || p?.widget === "trigger") this.click(p);     // klikken zonder slepen bedient hem
      else if (d.toggle !== null) { this.sel = new Set(this.sel); if (!this.sel.delete(d.toggle)) this.sel.add(d.toggle); }
      return;
    }
    if (shift || d.shift) {
      let n = d.bridged ?? 0;
      if (!d.detached) {                               // Shift pas bij het loslaten: nu alsnog uit de draad halen
        const before = [...this.graph.links];
        n = this.bridgeOut(uids);
        if (before.length !== this.graph.links.length || before.some((l, k) => cmpSeq(l, this.graph.links[k]))) this.restructure();
      }
      if (!this.insertIntoLinks(uids) && n) this.msg = `${n} draad/draden doorverbonden`;
    }
    this.settle(uids);                                 // niet op een andere box
  }

  // ---- het menu bij rechtsklikken ------------------------------------------------------------------------------------------------------------
  /** Kiest wat er onder de muis ligt en geeft de keuzes; [] op een lege plek. */
  menuAt(px: number, py: number): string[] {
    const h = this.hit(px, py);
    if (!h) return [];
    if (h.k === "link") {
      this.sel = new Set();
      this.selLinks = new LinkSet([h.link]);
      return ["block", "delete"];
    }
    const p = h.k === "outlet" || h.k === "inlet" ? null : this.partAt(h.uid, px, py);
    this.focus = p && { uid: h.uid, fid: p.fid };   // het onderdeel onder de muis: daar gaan de keuzes voor een deel over
    if (!this.sel.has(h.uid)) { this.sel = new Set([h.uid]); this.selLinks = new LinkSet(); }
    const uids = this.exists(this.sel), kind = typeOf(this.graph.node(h.uid)).kind, cur = new Set(uids.map((u) => this.graph.node(u).rate ?? null)), more: string[] = [];
    if (uids.length === 1 && this.box(h.uid).widget === "slider") more.push("turn");
    const one = this.focus && uids.length === 1 && this.focus.uid === h.uid ? this.part(this.focus) : null, cell = one && one !== this.box(h.uid) && learnMode(one) ? one : null;
    if (this.reading(uids, (p) => learnMode(p) !== null).length) more.push("learn");
    if (this.reading(uids, canUnlearn).length) more.push("unlearn");
    if (cell) more.push("learn_one", ...(cell.n.learn ? ["unlearn_one"] : []));
    if (uids.some((u) => this.box(u).ins.size || this.box(u).outs.length)) more.push("flip");
    if (cur.size > 1 || !cur.has(null)) more.push("rate:auto");
    for (const r of ["block", "sample"] as const) if (uids.some((u) => this.rateOk(u, r))) more.push(`rate:${r}`);
    if (uids.length > 1) return ["encapsulate", "encapsulate_if", "delete", ...ALIGN_MENU(uids.length), ...more];
    if (kind === "sub") return ["explode", "enter", "encapsulate_if", "rename", ...(["lokaal", "nieuwer", "beide"].includes(this.fileState() ?? "") ? ["sub_reload", "sub_tofile"] : []), "delete", ...more];
    if (kind === "loop") return ["enter", "rename", "delete", ...more];
    if (kind === "if") return ["enter", "explode", "rename", "delete", ...more];
    return ["encapsulate", "encapsulate_if", "rename", "delete", ...more];
  }
  do(what: string) {
    const [head, arg] = what.split(":");
    const all: Record<string, () => unknown> = {
      encapsulate: () => this.encapsulate(), encapsulate_if: () => this.encapsulate(true), delete: () => this.deleteSelection(), explode: () => this.explode(), flip: () => this.flip(),
      turn: () => this.turnSlider(), align: () => this.align(arg as Parameters<Changes["align"]>[0]), rate: () => this.setRate(arg === "auto" ? null : (arg as "block" | "sample")),
      enter: () => this.enter([...this.sel][0]), rename: () => this.editSelected(), block: () => this.toggleBlockDelay(), undo: () => this.undo(), redo: () => this.redo(), all: () => this.selectAll(),
      cycle: () => this.cycleRate(), sub_reload: () => this.reloadFile(),
    };
    return all[head]();
  }
}
const ALIGN_MENU = (n: number): string[] => ["links", "rechts", "boven", "onder", "midden horizontaal", "midden verticaal", ...(n > 2 ? ["verdeel horizontaal", "verdeel verticaal"] : [])].map((m) => `align:${m}`);
