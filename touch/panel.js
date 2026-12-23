// Het Direk-touchscreen: tekenen, aanraken en MIDI. Zonder afhankelijkheden; dit is ook het voorbeeld voor de firmware van de ESP32.
//   const p = new Panel(canvas, sendBytes);  p.load(layout);  p.receive([bytes]);  p.sync();
// sendBytes(bytes) krijgt hooguit wat over een MIDI-kabel past (3125 bytes per seconde).
"use strict";

const RATE = 3.125;            // bytes per ms over een MIDI-kabel
const HOLD_MS = 150;           // zo lang na het loslaten telt een terugmelding nog niet (die kan van een oudere stand zijn)
const NOTE_MS = 40;            // een noot duurt minstens zo lang: de Daisy kijkt een keer per blok en mist een kortere
const CONFIRM_MS = 500;        // zo lang wachten we op de bevestiging van een toggle
const TWICE_MS = 6;            // tijd tussen de twee berichten van een waarde die de Daisy al kent (zie put)
const COL = {bg: "#14171c", tab: "#1d2229", tabOn: "#2c3540", box: "#232a33", edge: "#3b4654", fill: "#3fa7ff", dim: "#2d6ea3",
  level: "#46c28e", hot: "#ffb84d", text: "#e8edf2", soft: "#93a1b0"};
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

class Panel {
  constructor(canvas, send) {
    this.cv = canvas; this.g = canvas.getContext("2d"); this.sendBytes = send;
    this.lay = null; this.page = 0; this.touches = new Map(); this.rx = new Map();
    this.queue = []; this.values = new Map(); this.credit = 24; this.last = performance.now(); this.timers = [];
    this.nrpn = {}; this.status = 0; this.data = []; this.dirty = true; this.heard = false; this.syncAt = 0; this.sent = 0;
    canvas.style.touchAction = "none";
    canvas.addEventListener("pointerdown", e => { this.capture(e); this.down(e.pointerId, ...this.at(e)); });
    canvas.addEventListener("pointermove", e => { if (this.touches.has(e.pointerId)) this.move(e.pointerId, ...this.at(e)); });
    for (const n of ["pointerup", "pointercancel"]) canvas.addEventListener(n, e => this.up(e.pointerId));
    this.timer = setInterval(() => this.pump(), 4);
    const frame = () => { if (this.dirty) { this.dirty = false; this.draw(); } requestAnimationFrame(frame); };
    requestAnimationFrame(frame);
  }
  capture(e) { try { this.cv.setPointerCapture(e.pointerId); } catch (_) { /* de vinger is al weg */ } }
  at(e) {
    const r = this.cv.getBoundingClientRect(), l = this.lay || {w: 800, h: 480};
    return [(e.clientX - r.left) * l.w / r.width, (e.clientY - r.top) * l.h / r.height];
  }

  // ---- layout ----
  load(lay) {
    for (const id of [...this.touches.keys()]) this.up(id);
    this.lay = lay; this.page = Math.min(this.page, lay.pages.length - 1); this.rx.clear(); this.values.clear();
    const d = window.devicePixelRatio || 1;
    this.cv.width = lay.w * d; this.cv.height = lay.h * d; this.g.setTransform(d, 0, 0, d, 0, 0);
    for (const p of lay.pages) for (const it of p.items) {
      it.held = 0; it.until = 0; it.sentVal = null;
      if (it.rx !== undefined) { if (!this.rx.has(it.rx)) this.rx.set(it.rx, []); this.rx.get(it.rx).push(it); }
    }
    this.dirty = true; this.sync();
  }

  // ---- MIDI naar de Daisy ----
  // Alles gaat door een wachtrij op de snelheid van een MIDI-kabel. Van een waarde die nog wacht telt alleen de nieuwste.
  pump() {
    const now = performance.now();
    this.credit = Math.min(24, this.credit + (now - this.last) * RATE); this.last = now;
    const due = this.timers.filter(t => t.at <= now);
    this.timers = this.timers.filter(t => t.at > now);       // eerst eruit: run() mag nieuwe timers zetten
    for (const t of due) t.run();
    while (this.queue.length || this.values.size) {
      let bytes;
      if (this.queue.length) bytes = this.queue[0];
      else bytes = this.values.values().next().value;
      if (this.credit < Math.min(bytes.length, 24)) break;
      if (this.queue.length) this.queue.shift(); else this.values.delete(this.values.keys().next().value);
      this.credit -= bytes.length; this.sent += bytes.length; this.sendBytes(bytes);
    }
    // de Daisy start misschien later dan het scherm: opnieuw vragen tot er iets terugkomt
    if (this.lay && !this.heard && this.rx.size && now > this.syncAt + 2500) this.sync();
  }
  later(ms, run) { this.timers.push({at: performance.now() + ms, run}); }
  cc(ch, num, v) { this.queue.push([0xB0 | ch - 1, num, v]); }

  // Alles opvragen. CC sync op 127: elke terugmelding gaat naar 7 bit (die herkennen we en slaan we over), daarna op 0: weer 14 bit.
  // Beide keren stuurt de Daisy dus alles. Van een matrix komt zo alleen de gekozen cel; de rest vragen we een voor een op.
  sync() {
    const l = this.lay;
    if (!l) return;
    this.timers = this.timers.filter(t => !t.sync);
    const later = (ms, run) => this.timers.push({at: performance.now() + ms, run, sync: true});
    const all = 60 + 5 * this.rx.size, grids = Math.max(1, Math.ceil(this.rx.size / Math.max(1, l.cells)));
    this.syncAt = performance.now() + 2 * all + l.cells * (4 + 5 * grids);
    this.cc(l.ch, l.sync, 127);
    later(all, () => this.cc(l.ch, l.sync, 0));
    if (l.cells) {
      later(2 * all, () => this.cc(l.ch, l.scan, 127));
      for (let k = 0; k < l.cells; k++) later(2 * all + 10 + k * (4 + 5 * grids), () => this.cc(l.ch, l.scan, k));
    }
  }

  // Stuurt de stand van een onderdeel (0..1).
  put(it, x) {
    if (!it.tx) return;
    const [kind, ch, num, raw] = it.tx, c = ch - 1;
    const full = kind === "nrpn" || kind === "bend" ? 16383 : 127;
    const v = clamp(Math.round(raw ? it.v : x * full), 0, full);
    const make = w => kind === "nrpn" ? [0xB0 | c, 99, num >> 7, 0xB0 | c, 98, num & 127, 0xB0 | c, 6, w >> 7, 0xB0 | c, 38, w & 127]
      : kind === "cc" ? [0xB0 | c, num, w] : kind === "bend" ? [0xE0 | c, w & 127, w >> 7] : kind === "at" ? [0xD0 | c, w]
      : kind === "pat" ? [0xA0 | c, num, w] : kind === "prog" ? [0xC0 | c, w] : [0x90 | c, num, Math.max(1, w), 0x80 | c, num, 0];
    // De Daisy reageert alleen op een waarde die anders is dan de vorige die hij langs deze weg kreeg. Kan het dezelfde zijn (of weten we
    // het niet), dan gaat er eerst een stap ernaast heen.
    if (it.sentVal === null || it.sentVal === v && it.moved) {
      this.queue.push(make(v ^ 1)); it.sentVal = v; it.moved = false; it.again = v;
      this.later(TWICE_MS + 4, () => { if (it.again !== null) { this.values.set(it, make(it.again)); it.again = null; } });
      return;
    }
    if (it.sentVal === v) return;
    it.sentVal = v;
    if (it.again !== null && it.again !== undefined) { it.again = v; return; }
    this.values.set(it, make(v));
  }
  note(it, on) {
    const [, ch, num] = it.tx;
    if (on) {
      this.queue.push([0x90 | ch - 1, num, 100]); it.onAt = performance.now();
      if (it.rx !== undefined) {                             // een noot is "omzetten", geen stand: kwam hij niet aan, dan alles opvragen
        const mark = it.expect = {};
        this.later(CONFIRM_MS, () => { if (it.expect === mark) { it.expect = null; this.sync(); } });
      }
      return;
    }
    const ms = Math.max(0, NOTE_MS - (performance.now() - it.onAt));
    this.later(ms, () => this.queue.push([0x80 | ch - 1, num, 0]));
  }

  // ---- MIDI van de Daisy ----
  receive(bytes) {
    for (const b of bytes) {
      if (b >= 0xF8) continue;
      if (b & 0x80) { this.status = b < 0xF0 ? b : 0; this.data = []; continue; }
      if (!this.status) continue;
      this.data.push(b);
      const k = this.status & 0xF0;
      if (this.data.length < (k === 0xC0 || k === 0xD0 ? 1 : 2)) continue;
      const [a, v] = this.data; this.data = [];
      if (k !== 0xB0 || !this.lay || (this.status & 15) !== this.lay.ch - 1) continue;
      const n = this.nrpn;
      if (a === 99) n.num = v << 7;
      else if (a === 98) n.num = (n.num || 0) & 0x3F80 | v;
      else if (a === 6) n.hi = v;
      else if (a === 38 && n.hi !== undefined) { this.reported(n.num, n.hi << 7 | v); n.hi = undefined; }   // zonder CC 38: 7 bit, overslaan
    }
  }
  reported(num, raw) {
    for (const it of this.rx.get(num) || []) {
      this.heard = true; it.expect = null;
      const now = performance.now();
      if (it.held || now < it.until) {                       // je bedient hem: pas daarna overnemen
        it.wait = raw;
        if (!it.held && !it.waiting) { it.waiting = true; this.later(it.until - now + 1, () => this.settle(it)); }
        continue;
      }
      this.take(it, raw);
    }
  }
  settle(it) {
    it.waiting = false;
    if (it.held || it.wait === undefined) return;
    if (performance.now() < it.until) { it.waiting = true; return this.later(20, () => this.settle(it)); }
    this.take(it, it.wait);
  }
  take(it, raw) {
    it.wait = undefined;
    const x = raw / 16383, before = it.v;
    if (it.t === "toggle" || it.t === "steps") {
      const s = it.states || [0, 1], lo = Math.min(...s), v = lo + x * (Math.max(...s) - lo);
      let best = 0;
      s.forEach((q, k) => { if (Math.abs(q - v) < Math.abs(s[best] - v)) best = k; });
      it.v = best;
    } else {
      it.v = it.int ? raw : it.lo + x * (it.hi - it.lo);
    }
    if (it.v !== before) { it.moved = true; this.dirty = true; }
  }

  // ---- aanraken ----
  items() { return this.lay ? this.lay.pages[this.page].items : []; }
  frac(it) { return it.hi === it.lo ? 0 : clamp((it.v - it.lo) / (it.hi - it.lo), 0, 1); }
  setFrac(it, x) {
    let v = it.lo + clamp(x, 0, 1) * (it.hi - it.lo);
    if (it.int) v = Math.round(v);
    if (v !== it.v) { it.v = v; this.dirty = true; }
    this.put(it, this.frac(it));
  }
  down(id, x, y) {
    if (!this.lay) return;
    if (y < this.lay.tab) return this.tapTab(x);
    // het dichtstbijzijnde onderdeel onder of vlak naast de vinger
    let hit = null, best = 12;
    for (const it of this.items()) {
      if (!it.tx) continue;
      const d = Math.hypot(Math.max(it.x - x, 0, x - it.x - it.w), Math.max(it.y - y, 0, y - it.y - it.h));
      if (d < best) { best = d; hit = it; }
    }
    if (!hit) return;
    hit.held++; this.touches.set(id, {it: hit, y, x0: hit.lo === undefined ? 0 : this.frac(hit)}); this.dirty = true;
    if (hit.t === "toggle") { hit.v = hit.v ? 0 : 1; this.note(hit, true); }
    else if (hit.t === "trigger") this.note(hit, true);
    else this.move(id, x, y);
  }
  move(id, x, y) {
    const t = this.touches.get(id), it = t.it;
    if (it.t === "slider") this.setFrac(it, it.vert ? 1 - (y - it.y) / it.h : (x - it.x) / it.w);
    else if (it.t === "knob" || it.t === "num") this.setFrac(it, t.x0 + (t.y - y) / 220);
    else if (it.t === "steps") {
      const n = it.states.length, k = clamp(Math.floor((it.vert ? 1 - (y - it.y) / it.h : (x - it.x) / it.w) * n), 0, n - 1);
      if (it.tx[0] === "note") {                              // een noot kiest de volgende stand
        if (!t.done) { t.done = true; it.v = (it.v + 1) % n; this.note(it, true); this.dirty = true; }
      } else if (k !== it.v || !t.done) { t.done = true; it.v = k; this.put(it, (k + 0.5) / n); this.dirty = true; }
    }
  }
  up(id) {
    const t = this.touches.get(id);
    if (!t) return;
    this.touches.delete(id);
    const it = t.it;
    it.held--; it.until = performance.now() + HOLD_MS; this.dirty = true;
    if (it.t === "toggle" || it.t === "trigger" || it.t === "steps" && it.tx[0] === "note") this.note(it, false);
    if (it.wait !== undefined && !it.waiting) { it.waiting = true; this.later(HOLD_MS + 1, () => this.settle(it)); }
  }
  tabs() {
    const l = this.lay, w = Math.min(160, (l.w - 60) / l.pages.length);
    return l.pages.map((p, k) => ({k, x: k * w, w, name: p.name}));
  }
  tapTab(x) {
    if (x > this.lay.w - 56) return this.sync();
    const t = this.tabs().find(q => x >= q.x && x < q.x + q.w);
    if (t && t.k !== this.page) { for (const id of [...this.touches.keys()]) this.up(id); this.page = t.k; this.dirty = true; }
  }

  // ---- tekenen ----
  text(s, x, y, size, col, align = "center", max) {
    const g = this.g;
    g.font = `${Math.round(size)}px system-ui, sans-serif`; g.fillStyle = col; g.textAlign = align; g.textBaseline = "middle";
    g.fillText(s, x, y, max);
  }
  show(it) {
    if (it.int) return String(Math.round(it.v));
    const span = Math.abs(it.hi - it.lo);
    return it.v.toFixed(span >= 100 ? 0 : span >= 10 ? 1 : 2);
  }
  draw() {
    const g = this.g, l = this.lay;
    if (!l) return;
    g.fillStyle = COL.bg; g.fillRect(0, 0, l.w, l.h);
    g.fillStyle = COL.tab; g.fillRect(0, 0, l.w, l.tab);
    for (const t of this.tabs()) {
      if (t.k === this.page) { g.fillStyle = COL.tabOn; g.fillRect(t.x, 0, t.w, l.tab); g.fillStyle = COL.fill; g.fillRect(t.x, l.tab - 3, t.w, 3); }
      this.text(t.name, t.x + t.w / 2, l.tab / 2, 16, t.k === this.page ? COL.text : COL.soft, "center", t.w - 12);
    }
    this.text("sync", l.w - 28, l.tab / 2, 14, COL.soft);
    for (const it of this.items()) this.item(it);
  }
  item(it) {
    const g = this.g, {x, y, w, h} = it, hot = it.held > 0, on = hot ? COL.hot : it.level ? COL.level : COL.fill;
    if (it.t === "text") return this.text(it.s, x + 2, y + h / 2, clamp(h * 0.6, 12, 20), COL.soft, "left", w - 4);
    const known = it.v !== undefined, box = (a, b, c, d, col) => { g.fillStyle = col; g.beginPath(); g.roundRect(a, b, c, d, 6); g.fill(); };
    if (it.t !== "knob") {
      box(x, y, w, h, COL.box);
      g.save(); g.beginPath(); g.roundRect(x, y, w, h, 6); g.clip();
      if (it.t === "slider" && known) {
        const f = this.frac(it);
        g.fillStyle = on; g.fillRect(x, it.vert ? y + h * (1 - f) : y, it.vert ? w : w * f, it.vert ? h * f : h);
      } else if (it.t === "steps") {
        const n = it.states.length;
        for (let k = 0; k < n; k++) {
          const a = it.vert ? [x, y + h * (n - 1 - k) / n, w, h / n] : [x + w * k / n, y, w / n, h];
          if (k === it.v) { g.fillStyle = on; g.fillRect(...a); }
          this.text(String(it.states[k]), a[0] + a[2] / 2, a[1] + a[3] / 2, clamp(Math.min(a[2], a[3]) * 0.45, 11, 22), k === it.v ? COL.bg : COL.soft);
          if (k) { g.fillStyle = COL.edge; it.vert ? g.fillRect(x, a[1] + a[3] - 1, w, 1) : g.fillRect(a[0], y, 1, h); }
        }
      } else if (it.t === "toggle" && it.v || it.t === "trigger" && hot) { g.fillStyle = on; g.fillRect(x, y, w, h); }
      g.restore();
      g.strokeStyle = hot ? COL.hot : COL.edge; g.lineWidth = 1.5; g.beginPath(); g.roundRect(x, y, w, h, 6); g.stroke();
    }
    if (it.t === "trigger" && !hot) { g.fillStyle = COL.edge; g.beginPath(); g.arc(x + w / 2, y + h / 2, Math.min(w, h) * 0.22, 0, 7); g.fill(); }
    if (it.t === "toggle" && it.states) this.text(String(it.states[it.v]), x + w / 2, y + h / 2, clamp(h * 0.35, 11, 22), it.v ? COL.bg : COL.soft);
    if (it.t === "knob") {
      const label = h >= 70 && it.hi !== undefined, r = Math.min(w, label ? h - 20 : h) / 2 - 5, cx = x + w / 2, cy = y + (label ? h - 18 : h) / 2;
      const a0 = Math.PI * 0.75, a = a0 + Math.PI * 1.5 * (known ? this.frac(it) : 0);
      const arc = (p, q, col) => { g.strokeStyle = col; g.lineWidth = Math.max(4, r * 0.2); g.lineCap = "round"; g.beginPath(); g.arc(cx, cy, r, p, q); g.stroke(); };
      arc(a0, a0 + Math.PI * 1.5, COL.box);
      if (known) {
        arc(a0, Math.max(a, a0 + 0.01), on);
        g.strokeStyle = COL.text; g.lineWidth = 3; g.beginPath(); g.moveTo(cx + Math.cos(a) * r * 0.3, cy + Math.sin(a) * r * 0.3);
        g.lineTo(cx + Math.cos(a) * r * 0.7, cy + Math.sin(a) * r * 0.7); g.stroke();
        if (label) this.text(this.show(it), cx, y + h - 9, 14, COL.soft);
      }
    }
    if (known && it.t === "slider" && w >= 36 && h >= 22) {
      const f = this.frac(it), ty = it.vert ? y + h - 14 : y + h / 2, tx = it.vert ? x + w / 2 : x + 8;
      this.text(this.show(it), tx, ty, 14, f > (it.vert ? 28 / h : 40 / w) ? COL.bg : COL.text, it.vert ? "center" : "left", w - 6);
    }
    if (known && it.t === "num") this.text(this.show(it), x + w / 2, y + h / 2, clamp(h * 0.5, 12, 34), on === COL.fill ? COL.text : on, "center", w - 8);
  }
}
if (typeof module !== "undefined") module.exports = {Panel};
