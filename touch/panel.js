// Het Direk-touchscreen: tekenen, aanraken en MIDI. Zonder afhankelijkheden; dit is ook het voorbeeld voor de firmware van de ESP32.
//   const p = new Panel(canvas, sendBytes);  p.load(layout);  p.receive([bytes]);  p.sync();
// sendBytes(bytes) krijgt hooguit wat over een MIDI-kabel past (3125 bytes per seconde).
"use strict";

const RATE = 3.125;            // bytes per ms over een MIDI-kabel
const HOLD_MS = 150;           // zo lang na het loslaten telt een terugmelding nog niet (die kan van een oudere stand zijn)
const NOTE_MS = 40;            // een noot duurt minstens zo lang: de Daisy kijkt een keer per blok en mist een kortere
const CONFIRM_MS = 500;        // zo lang wachten we op de bevestiging van een toggle
const TWICE_MS = 6;            // tijd tussen de twee berichten van een waarde die de Daisy al kent (zie put)
// De looks. Een onderdeel is aan (on) of uit (off), zonder tussentinten; het verschil zit in vullen, lijndikte en stippels.
// dim: de dunne lijnen (randen, het spoor van een knop). glow: gloed om wat brandt;
// core: de kern van wat brandt, zo fel dat hij bijna wit is (de gloed eromheen houdt de kleur van on).
// unlit: een letter die in een verlicht vlak is uitgespaard; die vangt licht van zijn omgeving.
const LOOKS = {
  oled: {name: "OLED zwart-wit", on: "#ffffff", off: "#000000", dim: "#ffffff", glow: 0},
  pixel: {name: "OLED met pixels", on: "#e6f0ff", off: "#000000", dim: "#e6f0ff", glow: 0, pixel: true},
  vfd: {name: "Vacuum Fluorescent Display", on: "#5cffe1", core: "#c4fff5", off: "#010807", unlit: "#06443d", dim: "#1f7d70", glow: 0.75, mesh: 1},
  green: {name: "Beeldbuis groen", on: "#2bff6a", core: "#b4ffc6", off: "#010602", unlit: "#04380f", dim: "#157a34", glow: 0.7, scan: 1},
  amber: {name: "Beeldbuis amber", on: "#ffa21a", core: "#ffe0a0", off: "#070300", unlit: "#4a2600", dim: "#8a5208", glow: 0.7, scan: 1},
  lcd: {name: "Lcd grijsgroen", on: "#26331a", off: "#93a35c", pixel: true, shadow: 0.22},
  blue: {name: "Lcd blauw", on: "#e4f1ff", off: "#1638c4", pixel: true, shadow: 0.12},
  plasma: {name: "Plasma oranje", on: "#ff6a1f", off: "#120300", pixel: true, glow: 0.18},
  led: {name: "Rode leds", on: "#ff2a1c", off: "#0c0101", pixel: true, glow: 0.16, round: true},
  neon: {name: "Neon", on: "#ff1f8f", core: "#fff0f8", off: "#030205", dim: "#1b86b0", glow: 0.8, tube: true, wall: true,
    words: "#18d8ff", wordsCore: "#d8faff"},
};
// mesh: het fijne rooster van een VFD. scan: de beeldlijnen en donkere hoeken van een beeldbuis. shadow: een lcd werpt schaduw op de
// achtergrond. round: ronde punten, zoals leds.
// tube: neonbuizen in plaats van gevulde vlakken. wall: een tegelmuur erachter, die je alleen ziet waar het licht erop
// valt. words: eigen kleur voor de tekst.
// pixel: een klein display. Alles wordt op halve grootte getekend (400 x 240), elk beeldpunt is aan of uit, en dan vergroot.
// De letters ervoor, 5 x 7 (de bekende displayletters, zoals in Adafruit GFX): per teken vanaf de spatie 5 kolommen, laagste bit boven.
const GLYPHS = [
  "000000000000005F00000007000700147F147F14242A7F2A12231308646236495620500008070300001C2241000041221C002A1C7F1C2A08083E0808",
  "00807030000808080808000060600020100804023E5149453E00427F400072494949462141494D331814127F1027454545393C4A4949314121110907",
  "3649494936464949291E0000140000004034000000081422411414141414004122140802015909063E415D594E7C1211127C7F494949363E41414122",
  "7F4141413E7F494949417F090909013E414151737F0808087F00417F41002040413F017F081422417F404040407F021C027F7F0408107F3E4141413E",
  "7F090909063E4151215E7F09192946264949493203017F01033F4040403F1F2040201F3F4038403F631408146303047804036159494D43007F414141",
  "0204081020004141417F04020102044040404040000307080020545478407F284444383844444428384444287F385454541800087E090218A4A49C78",
  "7F0804047800447D40002040403D007F1028440000417F40007C047804787C080404783844444438FC1824241818242418FC7C080404084854545424",
  "04043F44243C4040207C1C2040201C3C4030403C44281028444C9090907C4464544C440008364100000077000000413608000201020402",
].join("");
const SMALL = 20;                       // gewone letters van 20 zijn even hoog als pixelletters
const FONT = "ui-monospace, Consolas, 'Roboto Mono', monospace";
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

class Panel {
  constructor(canvas, send) {
    this.cv = canvas; this.g = canvas.getContext("2d"); this.sendBytes = send;
    this.lay = null; this.page = 0; this.touches = new Map(); this.rx = new Map();
    this.queue = []; this.values = new Map(); this.credit = 24; this.last = performance.now(); this.timers = [];
    this.look = LOOKS.oled; this.nrpn = {}; this.status = 0; this.data = []; this.dirty = true; this.heard = false; this.syncAt = 0; this.sent = 0;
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
    this.resize();
    for (const p of lay.pages) for (const it of p.items) {
      it.held = 0; it.until = 0; it.sentVal = null;
      if (it.rx !== undefined) { if (!this.rx.has(it.rx)) this.rx.set(it.rx, []); this.rx.get(it.rx).push(it); }
    }
    this.dirty = true; this.sync();
  }

  resize() {
    let d = window.devicePixelRatio || 1;
    if (this.look.pixel) d = Math.max(4, Math.ceil(2 * d * this.cv.getBoundingClientRect().width / this.lay.w)) / 2;   // hele stappen per beeldpunt
    this.cv.width = this.lay.w * d; this.cv.height = this.lay.h * d; this.g.setTransform(d, 0, 0, d, 0, 0);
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
      if (bytes.tap) { bytes.tap.at = now; if (bytes.tap.up) this.noteOff(bytes.tap); }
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
      const on = [0x90 | ch - 1, num, 100];
      on.tap = it.tap = {ch, num, at: null, up: false};      // at: wanneer de noot echt verstuurd is (zie pump)
      this.queue.push(on);
      if (it.rx !== undefined) {                             // een noot is "omzetten", geen stand: kwam hij niet aan, dan alles opvragen
        const mark = it.expect = {};
        this.later(CONFIRM_MS, () => { if (it.expect === mark) { it.expect = null; this.sync(); } });
      }
      return;
    }
    it.tap.up = true;
    if (it.tap.at !== null) this.noteOff(it.tap);            // anders zodra de noot verstuurd is
  }
  // De duur telt vanaf het versturen, niet vanaf de tik: loopt pump() achter, dan zouden aan en uit anders samen weggaan.
  noteOff(tap) {
    this.later(Math.max(0, NOTE_MS - (performance.now() - tap.at)), () => this.queue.push([0x80 | tap.ch - 1, tap.num, 0]));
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
    if (x > this.lay.w - 64) return this.sync();
    const t = this.tabs().find(q => x >= q.x && x < q.x + q.w);
    if (t && t.k !== this.page) { for (const id of [...this.touches.keys()]) this.up(id); this.page = t.k; this.dirty = true; }
  }

  // ---- tekenen ----
  setLook(id) { this.look = LOOKS[id] || LOOKS.oled; if (this.lay) this.resize(); this.dirty = true; }
  // Gloed: het beeld in stappen verkleinen en vergroot op de achtergrond leggen (zonder canvas-filter: dat kent niet elke telefoon). Het
  // scherpe beeld komt er daarna weer overheen, zodat donkere tekst op een verlicht vlak donker blijft.
  shrink() {
    const l = this.lay;
    const levels = this.look.wall ? 6 : 4;                   // neon verlicht ook de muur eromheen: een bredere gloed
    if (!this.small || this.small.length !== levels) this.small = Array.from({length: levels}, () => document.createElement("canvas"));
    let from = this.cv;
    this.small.forEach((c, k) => {
      c.width = Math.ceil(l.w / (2 << k)); c.height = Math.ceil(l.h / (2 << k));
      c.getContext("2d").drawImage(from, 0, 0, c.width, c.height); from = c;
    });
  }
  addGlow(alpha) {
    const g = this.g, l = this.lay;
    g.save(); g.globalCompositeOperation = "lighter"; g.globalAlpha = alpha; g.imageSmoothingEnabled = true;
    for (const c of this.small.slice(1)) { g.drawImage(c, 0, 0, l.w, l.h); g.globalAlpha *= 0.7; }
    g.restore();
  }
  // De voegen van een tegelmuur: donker, dus alleen te zien waar er licht op de tegels valt. Elke tegel weerkaatst iets anders.
  wall() {
    const g = this.g, l = this.lay, w = 40, h = 20;
    for (let y = 0, row = 0; y < l.h; y += h, row++) {
      g.fillStyle = "rgba(0, 0, 0, 0.5)"; g.fillRect(0, y, l.w, 1.5);
      for (let x = row % 2 ? -w / 2 : 0, n = 0; x < l.w; x += w, n++) {
        g.fillStyle = "rgba(0, 0, 0, 0.5)"; g.fillRect(x, y, 1.5, h);
        g.fillStyle = `rgba(0, 0, 0, ${(row * 37 + n * 61 + row * n * 13) % 17 / 17 * 0.3})`; g.fillRect(x + 1.5, y + 1.5, w - 1.5, h - 1.5);
      }
    }
  }
  bloom() {
    const g = this.g, l = this.lay, k = this.look;
    this.shrink();
    g.fillStyle = k.off; g.fillRect(0, 0, l.w, l.h);
    this.addGlow(k.glow);
    if (k.wall) this.wall();
    this.ink = k.core; this.words = k.wordsCore || k.core; this.paint();
    if (!k.wall) this.addGlow(k.glow * 0.12);                             // een zweem over het glas, ook over de donkere letters
    g.fillStyle = "rgba(0, 0, 0, 0.16)";
    if (k.mesh) for (let x = 0; x < l.w; x += 4) g.fillRect(x, 0, 1, l.h);
    if (k.scan) {
      g.fillStyle = "rgba(0, 0, 0, 0.28)";
      for (let y = 0; y < l.h; y += 3) g.fillRect(0, y, l.w, 1);
      const v = g.createRadialGradient(l.w / 2, l.h / 2, l.h * 0.45, l.w / 2, l.h / 2, l.w * 0.62);
      v.addColorStop(0, "rgba(0, 0, 0, 0)"); v.addColorStop(1, "rgba(0, 0, 0, 0.45)");
      g.fillStyle = v; g.fillRect(0, 0, l.w, l.h);
    }
  }
  // Verlichte tekst; binnen lit (een gevuld vlak [x, y, w, h]) is hij donker, ook als de rand halverwege een letter ligt.
  text(s, x, y, size, align = "center", max, lit) {
    const g = this.g;
    if (this.look.pixel) return this.glyphs(s, x, y, size, align, max, lit);
    g.save(); g.font = `${Math.round(size)}px ${FONT}`; g.textAlign = align; g.textBaseline = "middle";
    if (lit && this.look.tube) { g.fillStyle = this.ink; this.fill(...lit); }
    g.fillStyle = lit && this.look.tube ? this.ink : this.words; g.fillText(s, x, y, max);
    if (lit && !this.look.tube) {
      g.beginPath(); g.rect(...lit); g.clip(); g.fillStyle = this.ink; g.fillRect(...lit);
      if (this.look.glow) {                                   // het licht eromheen loopt over de rand van de letter: van fel via de kleur naar donker
        g.font = `600 ${g.font}`; g.lineJoin = "round"; g.strokeStyle = this.look.on;
        for (const [line, alpha] of [[5, 0.3], [3, 0.5], [1.5, 0.8]]) { g.lineWidth = line; g.globalAlpha = alpha; g.strokeText(s, x, y, max); }
        g.globalAlpha = 1;
      }
      g.fillStyle = this.look.unlit || this.paper; g.fillText(s, x, y, max);
    }
    g.restore();
  }
  // Hetzelfde met pixelletters, precies op de beeldpunten (een beeldpunt is 2 breed). Wat niet past valt weg.
  glyphs(s, x, y, size, align, max, lit) {
    const g = this.g, k = Math.max(1, Math.round(size * 0.05)), step = 12 * k;
    s = s.normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    if (max) s = s.slice(0, Math.max(1, Math.floor((max + 2 * k) / step)));
    const left = this.snap(align === "left" ? x : x - (s.length * step - 2 * k) / 2), top = this.snap(y - 7 * k - 2);
    if (lit) { g.fillStyle = this.ink; this.fill(...lit); }
    const [x0, y0, x1, y1] = lit ? [this.snap(lit[0]), this.snap(lit[1]), this.snap(lit[0] + lit[2]), this.snap(lit[1] + lit[3])] : [0, 0, 0, 0];
    for (let n = 0; n < s.length; n++) {
      const code = s.charCodeAt(n), at = 10 * ((code >= 32 && code < 127 ? code : 63) - 32);
      for (let c = 0; c < 5; c++) {
        const bits = parseInt(GLYPHS.slice(at + 2 * c, at + 2 * c + 2), 16);
        for (let b = 0; b < 8; b++) if (bits >> b & 1) for (let sub = 0; sub < k; sub++) {      // per rij: de rand van lit kan door een letter lopen
          const px = left + n * step + 2 * k * c, py = top + 2 * k * b + 2 * sub;
          g.fillStyle = px >= x0 && px < x1 && py >= y0 && py < y1 ? this.paper : this.ink; g.fillRect(px, py, 2 * k, 2);
        }
      }
    }
    g.fillStyle = this.ink;
  }
  ring(r) { return this.look.pixel ? 2 * Math.floor(r / 2) - 1 : r; }       // straal waarbij een cirkel van 1 beeldpunt rondom gelijk uitvalt
  snap(v) { return this.look.pixel ? 2 * Math.round(v / 2) : v; }
  fill(x, y, w, h) {
    if (this.look.tube && Math.min(w, h) > 12) { this.g.beginPath(); this.g.roundRect(x + 4, y + 4, w - 8, h - 8, Math.min(9, w / 2 - 4, h / 2 - 4)); return this.tube(4); }
    if (this.look.tube && Math.min(w, h) > 2) {               // te smal voor een omtrek (een slider bij nul): een los stuk buis, met ronde uiteinden
      const g = this.g, flat = w > h, n = Math.max(0, Math.max(w, h) - 20);
      g.save(); g.lineCap = "round"; g.beginPath();
      if (flat) { g.moveTo(x + w / 2 - n / 2, y + h - 4); g.lineTo(x + w / 2 + n / 2, y + h - 4); }
      else { g.moveTo(x + 4, y + h / 2 - n / 2); g.lineTo(x + 4, y + h / 2 + n / 2); }
      this.tube(4); g.restore(); return;
    }
    const a = this.snap(x), b = this.snap(y);
    this.g.fillRect(a, b, this.snap(x + w) - a, this.snap(y + h) - b);
  }
  // Het beeld in echte beeldpunten: klein tekenen, elk punt aan of uit maken, vergroten en de donkere lijntjes ertussen zetten.
  pixels() {
    const big = this.g, l = this.lay, w = Math.ceil(l.w / 2), h = Math.ceil(l.h / 2);
    if (!this.low) this.low = document.createElement("canvas");
    this.low.width = w; this.low.height = h;
    const g = this.low.getContext("2d", {willReadFrequently: true});
    g.fillStyle = "#000"; g.fillRect(0, 0, w, h); g.setTransform(0.5, 0, 0, 0.5, 0, 0);
    this.g = g; this.ink = this.dim = "#fff"; this.paper = "#000";
    try { this.paint(); } finally { this.g = big; }
    const img = g.getImageData(0, 0, w, h), d = img.data, on = [1, 3, 5].map(k => parseInt(this.look.on.slice(k, k + 2), 16));
    for (let k = 0; k < d.length; k += 4) { d[k + 3] = d[k + 1] > 110 ? 255 : 0; for (let c = 0; c < 3; c++) d[k + c] = on[c]; }
    g.putImageData(img, 0, 0);
    const look = this.look;
    big.fillStyle = look.off; big.fillRect(0, 0, l.w, l.h); big.imageSmoothingEnabled = false;
    if (look.shadow) { big.globalAlpha = look.shadow; big.drawImage(this.low, 2, 2, 2 * w, 2 * h); big.globalAlpha = 1; }
    big.drawImage(this.low, 0, 0, 2 * w, 2 * h);
    if (look.round) { big.fillStyle = this.dots(big); big.fillRect(0, 0, l.w, l.h); }
    else {
      big.globalAlpha = 0.25; big.fillStyle = look.off;
      for (let x = 0; x < l.w; x += 2) big.fillRect(x, 0, 0.5, l.h);
      for (let y = 0; y < l.h; y += 2) big.fillRect(0, y, l.w, 0.5);
      big.globalAlpha = 1;
    }
    if (look.glow) { this.shrink(); this.addGlow(look.glow); }
  }
  // Een masker dat van elk vierkant beeldpunt een ronde led maakt.
  dots(big) {
    const n = 8, c = document.createElement("canvas"), g = c.getContext("2d");
    c.width = c.height = n;
    g.fillStyle = this.look.off; g.globalAlpha = 0.85; g.fillRect(0, 0, n, n); g.globalAlpha = 1;
    g.globalCompositeOperation = "destination-out"; g.beginPath(); g.arc(n / 2, n / 2, n * 0.46, 0, 7); g.fill();
    const p = big.createPattern(c, "repeat");
    p.setTransform(new DOMMatrix().scale(2 / n));
    return p;
  }
  // Een neonbuis: gekleurd glas met een felle kern.
  tube(line) {
    const g = this.g;
    g.strokeStyle = this.look.on; g.lineWidth = line; g.stroke();
    g.strokeStyle = this.ink; g.lineWidth = line * 0.45; g.stroke();
  }
  // Een rand die binnen de rechthoek blijft.
  frame(x, y, w, h, line, dash = []) {
    const g = this.g;
    if (this.look.pixel) { w = this.snap(x + w); h = this.snap(y + h); x = this.snap(x); y = this.snap(y); w -= x; h -= y; g.lineDashOffset = 1; }
    g.save(); g.strokeStyle = line > 2 ? this.ink : this.dim; g.lineWidth = line; g.setLineDash(dash); g.beginPath();
    if (this.look.tube) g.roundRect(x + line / 2, y + line / 2, w - line, h - line, 8); else g.rect(x + line / 2, y + line / 2, w - line, h - line);
    g.stroke(); g.restore();
  }
  show(it) {
    if (it.int) return String(Math.round(it.v));
    const span = Math.abs(it.hi - it.lo);
    return it.v.toFixed(span >= 100 ? 0 : span >= 10 ? 1 : 2);
  }
  draw() {
    const g = this.g, l = this.lay;
    if (!l) return;
    if (this.look.pixel) return this.pixels();
    g.fillStyle = this.look.off; g.fillRect(0, 0, l.w, l.h);
    this.ink = this.look.on; this.paper = this.look.off; this.dim = this.look.dim; this.words = this.look.words || this.ink; this.paint();
    if (this.look.glow) this.bloom();
  }
  paint() {
    const g = this.g, l = this.lay, thin = 2;
    g.fillStyle = this.ink; this.fill(0, l.tab - thin, l.w, thin);
    for (const t of this.tabs()) {
      this.text(t.name, t.x + t.w / 2, l.tab / 2, SMALL, "center", t.w - 12, t.k === this.page && [t.x, 0, t.w, l.tab]);
    }
    this.text("sync", l.w - 36, l.tab / 2, SMALL);
    for (const it of this.items()) this.item(it);
  }
  item(it) {
    const g = this.g, {x, y, w, h} = it, hot = it.held > 0, known = it.v !== undefined, thin = 2;
    g.fillStyle = this.ink;
    if (it.t === "text") return this.text(it.s, x + 2, y + h / 2, SMALL, "left", w - 4);
    if (it.t === "knob") return this.knob(it, hot, known);
    if (it.t === "slider" && known) {
      const f = this.frac(it), lit = [x, it.vert ? y + h * (1 - f) : y, it.vert ? w : w * f, it.vert ? h * f : h];
      this.fill(...lit);
      if (w >= 36 && h >= 22) this.text(this.show(it), it.vert ? x + w / 2 : x + 8, it.vert ? y + h - 14 : y + h / 2, SMALL, it.vert ? "center" : "left", w - 6, lit);
    } else if (it.t === "steps") {
      const n = it.states.length;
      for (let k = 0; k < n; k++) {
        const a = it.vert ? [x, y + h * (n - 1 - k) / n, w, h / n] : [x + w * k / n, y, w / n, h];
        g.fillStyle = this.dim;
        if (k) it.vert ? this.fill(x, a[1] + a[3] - thin, w, thin) : this.fill(a[0], y, thin, h);
        this.text(String(it.states[k]), a[0] + a[2] / 2, a[1] + a[3] / 2, clamp(Math.min(a[2], a[3]) * 0.45, 11, 22), "center", undefined,
          k === it.v && [a[0] + 5, a[1] + 5, a[2] - 10, a[3] - 10]);
      }
    } else if (it.t === "toggle") {
      const lit = it.v && [x + 5, y + 5, w - 10, h - 10];
      if (lit) this.fill(...lit);
      if (it.states && known) this.text(String(it.states[it.v]), x + w / 2, y + h / 2, clamp(h * 0.35, 11, 22), "center", undefined, lit);
    } else if (it.t === "trigger") {
      if (hot) this.fill(x, y, w, h);
      g.fillStyle = hot && !this.look.tube ? this.paper : this.ink; g.beginPath(); g.arc(x + w / 2, y + h / 2, Math.min(w, h) * 0.22, 0, 7); g.fill();
    } else if (it.t === "num" && known) this.text(this.show(it), x + w / 2, y + h / 2, clamp(h * 0.6, 12, 40), "center", w - 8);
    this.frame(x, y, w, h, hot ? 4 : 2, it.level ? [2, 4] : []);      // stippels: alleen aflezen; dik: je hebt hem vast
  }
  knob(it, hot, known) {
    const g = this.g, {x, y, w, h} = it;
    const label = h >= 70 && it.hi !== undefined, r = this.ring(Math.min(w, label ? h - 20 : h) / 2 - 5), cx = this.snap(x + w / 2), cy = this.snap(y + (label ? h - 18 : h) / 2);
    const thin = this.look.pixel ? 2.4 : 2;
    const a0 = Math.PI * 0.75, a = a0 + Math.PI * 1.5 * (known ? this.frac(it) : 0), thick = this.snap(Math.max(this.look.tube ? 4 : 6, r * (this.look.tube ? 0.08 : 0.14)));
    const arc = (radius, to, line) => { g.lineWidth = line; g.beginPath(); g.arc(cx, cy, radius, a0, to); g.stroke(); };
    const tube = this.look.tube;
    g.save(); g.strokeStyle = this.dim; g.lineCap = this.look.tube ? "round" : "butt";
    arc(r, a0 + Math.PI * 1.5, thin);
    if (known) {
      g.strokeStyle = this.ink; arc(r - thick / 2, Math.max(a, a0 + 0.03), thick);
      if (tube) this.tube(thick);
      const face = r - thick - 4;                             // vastgehouden: de knop zelf licht op
      g.strokeStyle = this.dim; g.lineWidth = thin; g.beginPath(); g.arc(cx, cy, face, 0, 7);
      if (hot && tube) this.tube(4); else if (hot) g.fill(); else g.stroke();
      g.strokeStyle = hot && !tube ? this.paper : this.ink; g.lineWidth = Math.max(2 * Math.min(thin, 1.5), r * 0.05); g.beginPath();
      g.moveTo(cx + Math.cos(a) * face * 0.35, cy + Math.sin(a) * face * 0.35); g.lineTo(cx + Math.cos(a) * face, cy + Math.sin(a) * face); g.stroke();
    }
    g.restore();
    if (known && label) this.text(this.show(it), cx, y + h - 9, SMALL);
  }
}
if (typeof module !== "undefined") module.exports = {Panel, LOOKS};
