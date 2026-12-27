// Het Direk-touchscreen: tekenen, aanraken en MIDI. Zonder afhankelijkheden; dit is ook het voorbeeld voor de firmware van de ESP32.
//   const p = new Panel(canvas, sendBytes);  p.load(layout);  p.receive([bytes]);  p.sync();  p.onlayout = layout => ...
// De layout haalt het scherm zelf uit de Daisy (zie fetchLayout); load() is voor een layout die langs een andere weg kwam.
// sendBytes(bytes) krijgt hooguit wat over een MIDI-kabel past (3125 bytes per seconde).
"use strict";

const RATE = 3.125;            // bytes per ms over een MIDI-kabel
const HOLD_MS = 150;           // zo lang na het loslaten telt een terugmelding nog niet (die kan van een oudere stand zijn)
const NOTE_MS = 40;            // een noot duurt minstens zo lang: de Daisy kijkt een keer per blok en mist een kortere
const CONFIRM_MS = 500;        // zo lang wachten we op de bevestiging van een toggle
const TWICE_MS = 6;            // tijd tussen de twee berichten van een waarde die de Daisy al kent (zie put)
const ASK_MS = 600, ASK_TRIES = 5;   // zo lang op een stuk uit de Daisy wachten, en zo vaak vragen
const CHECK_MS = 2000;         // zo vaak kijken of er een andere layout in de Daisy staat
// Acht eindeloze draaiknoppen naast het scherm (2 rijen van 4), elk met een eigen kleur.
const DIAL_COLORS = ["#ff5a4f", "#ff9f2e", "#ffe14a", "#5fe36b", "#42d9e8", "#6f9bff", "#c084ff", "#ff7ac8"];
const DETENT = 1 / 96, DETENT_FINE = 1 / 1000;   // een klik, als deel van het bereik; ingedrukt gaat het fijn
const SYNC_TRIES = 5;         // zo vaak vraagt het scherm opnieuw naar standen die niet aankwamen
const META_PATCH = 8192, META_END = 24576;   // hier begint in de meta-ruimte van de Daisy de patch, met de layout erachter, en hier eindigt hij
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
  matrix: {name: "Ledpaneel 32 x 24", on: "#ff2a1c", core: "#ffc2b4", off: "#0c0101", glow: 0.35, matrix: true, below: "led"},
};
// matrix: geen beeldscherm maar een printplaat met leds, zie leds(). below: de look van het deel onder het scherm.
const COLS = 32, ROWS = 24, TABS = 3;   // leds; de bovenste 3 rijen zijn voor de tabladen (de derde blijft donker)
const FAINT = 0.05;                     // zo fel brandt een led die alleen een plek aanwijst
const STRIP = 1 / 8;                    // hoogte van de strook met het OLED'je boven de leds, als deel van de breedte
const SHOW_MS = 1500;                   // zo lang blijft de waarde na het loslaten op het OLED'je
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
const column = (code, c) => { const at = 10 * ((code >= 32 && code < 127 ? code : 63) - 32) + 2 * c; return parseInt(GLYPHS.slice(at, at + 2), 16); };
const SMALL = 20;                       // gewone letters van 20 zijn even hoog als pixelletters
const FONT = "ui-monospace, Consolas, 'Roboto Mono', monospace";
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

const crc32 = data => {
  let c = ~0;
  for (const b of data) { c ^= b; for (let k = 0; k < 8; k++) c = c >>> 1 ^ (c & 1 ? 0xEDB88320 : 0); }
  return ~c >>> 0;
};

class Panel {
  constructor(canvas, send) {
    this.cv = canvas; this.g = canvas.getContext("2d"); this.sendBytes = send;
    this.lay = null; this.page = 0; this.touches = new Map(); this.rx = new Map();
    this.queue = []; this.values = new Map(); this.credit = 24; this.last = performance.now(); this.timers = [];
    this.look = LOOKS.oled; this.nrpn = {}; this.status = 0; this.data = []; this.dirty = true; this.heard = false; this.syncAt = 0; this.again = 0; this.sent = 0;
    this.sysex = null; this.want = null; this.fetching = false; this.fetchAt = 0; this.daisyId = null; this.onlayout = null;
    this.dialsOn = false; this.banks = new Map(); this.turned = null; this.ondraw = null;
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
    const r = this.cv.getBoundingClientRect(), l = this.lay || {w: 800, h: 480, tab: 44}, s = this.size(l);
    const x = (e.clientX - r.left) * s.w / r.width, y = (e.clientY - r.top) * s.h / r.height;
    return [x, this.look.matrix ? this.rowY((y - l.w * STRIP) * COLS / l.w, l) : y];
  }
  size(l = this.lay) { return this.look.matrix ? {w: l.w, h: l.w * (STRIP + ROWS / COLS)} : l; }      // van het hele beeld
  rowY(row, l = this.lay) { return row < TABS ? row * l.tab / TABS : l.tab + (row - TABS) * (l.h - l.tab) / (ROWS - TABS); }
  // De plek van een onderdeel in de layout. Op het ledpaneel op hele leds: c, r, cols en rows, waarvan de laatste kolom en rij donker
  // blijven, zodat buren los van elkaar staan. lw en lh: het stuk dat licht geeft.
  box(it) {
    if (!this.look.matrix) return {x: it.x, y: it.y, w: it.w, h: it.h, lw: it.w, lh: it.h, vert: it.vert};
    const l = this.lay, cw = l.w / COLS, rh = (l.h - l.tab) / (ROWS - TABS);
    const cols = clamp(Math.round(it.w / cw), 2, COLS), rows = clamp(Math.round(it.h / rh), 2, ROWS - TABS);
    const c = clamp(Math.round(it.x / cw), 0, COLS - cols), r = clamp(TABS + Math.round((it.y - l.tab) / rh), TABS, ROWS - rows);
    const vert = it.t === "slider" || it.t === "steps" ? it.vert : rows > cols;
    return {c, r, cols, rows, vert, x: c * cw, y: this.rowY(r), w: cols * cw, h: rows * rh, lw: (cols - 1) * cw, lh: (rows - 1) * rh};
  }

  // ---- layout ----
  load(lay) {
    for (const id of [...this.touches.keys()]) this.up(id);
    this.lay = lay; this.page = Math.min(this.page, lay.pages.length - 1); this.rx.clear(); this.values.clear(); this.banks.clear(); this.turned = null;
    this.resize();
    for (const p of lay.pages) for (const it of p.items) {
      it.held = 0; it.until = 0; it.sentVal = null; it.turnAt = 0;
      if (it.rx !== undefined) { if (!this.rx.has(it.rx)) this.rx.set(it.rx, []); this.rx.get(it.rx).push(it); }
    }
    this.dirty = true; this.again = 0; this.sync();
  }

  resize() {
    let d = window.devicePixelRatio || 1;
    if (this.look.pixel) d = Math.max(4, Math.ceil(2 * d * this.cv.getBoundingClientRect().width / this.lay.w)) / 2;   // hele stappen per beeldpunt
    const s = this.size();
    this.cv.width = s.w * d; this.cv.height = s.h * d; this.g.setTransform(d, 0, 0, d, 0, 0);
  }

  // ---- de layout uit de Daisy ----
  // De Daisy geeft op verzoek een stuk van zijn meta-ruimte (hoogstens 56 bytes). Daar staat de patch [NGP3][lengte u32][...] met erachter
  // de layout [NGT1][lengte u32][crc32 u32][zlib(JSON)]. Verandert die crc, dan halen we de nieuwe layout op.
  ask(off, n) {
    return new Promise((done, fail) => {
      const want = this.want = {off, n, done};
      const send = left => {
        if (this.want !== want) return;
        if (!left) { this.want = null; return fail(new Error("geen antwoord")); }
        this.queue.push([0xF0, 0x7D, 0x44, 1, off >> 14, off >> 7 & 127, off & 127, n, 0xF7]);
        this.later(ASK_MS, () => send(left - 1));
      };
      send(ASK_TRIES);
    });
  }
  gotSysex(d) {
    const w = this.want;
    if (!w || d[0] !== 0x7D || d[1] !== 0x44 || d[2] !== 2 || (d[3] << 14 | d[4] << 7 | d[5]) !== w.off || d[6] !== w.n) return;
    const out = new Uint8Array(w.n);
    if (d.length !== 7 + w.n + Math.ceil(w.n / 7)) return;
    for (let k = 0; k < w.n; k++) { const at = 7 + 8 * Math.floor(k / 7); out[k] = d[at + 1 + k % 7] | (d[at] >> k % 7 & 1) << 7; }
    this.want = null; w.done(out);
  }
  async fetchLayout() {
    this.fetching = true;
    const u32 = (b, at) => new DataView(b.buffer).getUint32(at, true), magic = b => String.fromCharCode(...b.slice(0, 4));
    try {
      let at = META_PATCH, head = await this.ask(at, 12);
      if (magic(head) === "NGP3") { at += 8 + u32(head, 4); if (at + 12 <= META_END) head = await this.ask(at, 12); }
      if (magic(head) !== "NGT1") return;
      const size = u32(head, 4), id = u32(head, 8), data = new Uint8Array(Math.min(size, META_END));
      if (id === this.daisyId || at + 12 + size > META_END) return;
      for (let k = 0; k < size; k += 56) data.set(await this.ask(at + 12 + k, Math.min(56, size - k)), k);
      if (crc32(data) !== id) return;                       // de editor schreef er net in: straks opnieuw
      this.daisyId = id;                                    // ook als we hem niet kunnen lezen: niet blijven proberen
      const lay = JSON.parse(await new Response(new Blob([data]).stream().pipeThrough(new DecompressionStream("deflate"))).text());
      if (lay.format !== "direk-touch" || lay.version !== 1) return;
      this.heard = false; this.load(lay);
      if (this.onlayout) this.onlayout(lay);
    } catch (_) { /* geen Daisy, oudere firmware of een kapotte layout: we houden wat we hebben */
    } finally { this.fetching = false; this.fetchAt = performance.now() + CHECK_MS; }
  }
  // Andere MIDI-poorten: misschien een andere Daisy.
  reconnect() { this.heard = false; this.again = 0; this.daisyId = null; this.fetchAt = 0; this.sync(); }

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
    if (!this.fetching && now > this.fetchAt && !this.touches.size) this.fetchLayout();
    // de Daisy start misschien later dan het scherm: opnieuw vragen tot er iets terugkomt
    if (this.lay && !this.heard && this.rx.size && now > this.syncAt + 2500) this.sync();
    else if (this.heard && this.again < SYNC_TRIES && now > this.syncAt + 1000) {      // er kan een stap weggevallen zijn
      if ([...this.rx.values()].some(its => its.some(it => it.v === undefined))) { this.again++; this.sync(); }
      else this.again = SYNC_TRIES;
    }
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
      if (b === 0xF7 && this.sysex) this.gotSysex(this.sysex);
      if (b & 0x80) this.sysex = b === 0xF0 ? [] : null;
      else if (this.sysex) { if (this.sysex.length < 256) this.sysex.push(b); continue; }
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
  frac(it) { return it.hi === it.lo || it.v === undefined ? 0 : clamp((it.v - it.lo) / (it.hi - it.lo), 0, 1); }
  setFrac(it, x) {
    let v = it.lo + clamp(x, 0, 1) * (it.hi - it.lo);
    if (it.int) v = Math.round(v);
    if (v !== it.v) { it.v = v; this.dirty = true; }
    this.put(it, this.frac(it));
  }
  down(id, x, y) {
    if (!this.lay || y < 0) return;                          // boven 0: het OLED'je van het ledpaneel
    if (y < this.lay.tab) return this.tapTab(x);
    // het dichtstbijzijnde onderdeel onder of vlak naast de vinger
    let hit = null, best = 12;
    for (const it of this.items()) {
      if (!it.tx) continue;
      const b = this.box(it), d = Math.hypot(Math.max(b.x - x, 0, x - b.x - b.w), Math.max(b.y - y, 0, y - b.y - b.h));
      if (d < best) { best = d; hit = it; }
    }
    if (!hit) return;
    hit.held++; this.touches.set(id, {it: hit, y, x0: hit.lo === undefined ? 0 : this.frac(hit)}); this.recent = hit; this.dirty = true;
    this.pick(hit);
    if (hit.t === "toggle") { hit.v = hit.v ? 0 : 1; this.note(hit, true); }
    else if (hit.t === "trigger") this.note(hit, true);
    else this.move(id, x, y);
  }
  move(id, x, y) {
    const t = this.touches.get(id), it = t.it, b = this.box(it);
    // op het ledpaneel is een knob of num ook een balk
    if (it.t === "slider" || this.look.matrix && (it.t === "knob" || it.t === "num")) this.setFrac(it, b.vert ? 1 - (y - b.y) / b.lh : (x - b.x) / b.lw);
    else if (it.t === "knob" || it.t === "num") this.setFrac(it, t.x0 + (t.y - y) / 220);
    else if (it.t === "steps") {
      const n = it.states.length, k = clamp(Math.floor((b.vert ? 1 - (y - b.y) / b.h : (x - b.x) / b.w) * n), 0, n - 1);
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
    if (this.look.matrix) { const mark = this.shown = {}; this.later(SHOW_MS, () => { if (this.shown === mark && !this.touches.size) { this.recent = null; this.dirty = true; } }); }
    if (it.t === "toggle" || it.t === "trigger" || it.t === "steps" && it.tx[0] === "note") this.note(it, false);
    if (it.wait !== undefined && !it.waiting) { it.waiting = true; this.later(HOLD_MS + 1, () => this.settle(it)); }
  }

  // ---- draaiknoppen ----
  // Alles op deze pagina wat een draaiknop kan bedienen, in leesvolgorde: rij voor rij, van links naar rechts.
  turnable() {
    const rows = [], all = this.items().filter(i => i.tx && (i.t === "knob" || i.t === "slider" || i.t === "num"));
    for (const it of all.sort((a, b) => a.y - b.y || a.x - b.x)) {
      const row = rows[rows.length - 1];
      if (row && it.y < row[0].y + row[0].h / 2) row.push(it); else rows.push([it]);
    }
    return rows.flatMap(r => r.sort((a, b) => a.x - b.x));
  }
  // De onderdelen onder de acht knoppen. Heeft een pagina er meer, dan kies je het achttal door er een van aan te raken.
  dials() { const n = 8 * (this.banks.get(this.page) || 0); return this.turnable().slice(n, n + 8); }
  pick(it) { const k = this.turnable().indexOf(it); if (k >= 0) this.banks.set(this.page, Math.floor(k / 8)); }
  // Draaiknop k (0..7) gaat n klikken verder. Hij werkt vanaf de stand van nu, dus na een paginawissel springt er niets.
  turn(k, n, fine = false) {
    const it = this.lay && this.dials()[k];
    if (!it || !n || it.v === undefined && it.rx !== undefined) return;      // stand nog niet bekend: afwachten, anders begint hij bij nul
    const now = performance.now(), gap = (now - it.turnAt) / Math.abs(n), one = it.int ? 1 / Math.max(1, Math.abs(it.hi - it.lo)) : 0;
    it.turnAt = now;
    this.setFrac(it, this.frac(it) + n * Math.max(one, fine ? DETENT_FINE : DETENT * (gap < 25 ? 4 : gap < 50 ? 2 : 1)));     // snel draaien: grotere stappen
    it.until = now + HOLD_MS;                                // de terugmelding van een vorige stap niet overnemen
    this.turned = this.recent = it; this.dirty = true;
    const mark = this.turnMark = {};
    this.later(SHOW_MS, () => {
      if (this.turnMark !== mark) return;
      if (this.recent === this.turned && !this.touches.size) this.recent = null;
      this.turned = null; this.dirty = true;
    });
  }
  // Het nummer van de draaiknop, in zijn kleur, op de hoek van zijn onderdeel. Het ledpaneel is er te grof voor.
  marks() {
    if (!this.dialsOn || this.look.matrix) return;
    this.dials().forEach((it, k) => this.badge(it.x + 1, it.y + 1, Math.min(it.w, it.h) < 40 ? 14 : 20, k));
  }
  badge(x, y, size, k) {
    const g = this.g;
    g.save(); g.fillStyle = DIAL_COLORS[k]; g.fillRect(x, y, size, size);
    g.fillStyle = "#000"; g.font = `bold ${size * 0.75}px ${FONT}`; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(k + 1, x + size / 2, y + size / 2 + 1);
    g.restore();
  }

  tabs() {
    const l = this.lay, w = this.look.matrix ? clamp(Math.floor((COLS - 3) / l.pages.length), 1, 6) * l.w / COLS : Math.min(160, (l.w - 60) / l.pages.length);
    return l.pages.map((p, k) => ({k, x: k * w, w, name: p.name}));
  }
  tapTab(x) {
    if (x > this.lay.w - 64) return this.sync();
    const t = this.tabs().find(q => x >= q.x && x < q.x + q.w);
    if (t && t.k !== this.page) { for (const id of [...this.touches.keys()]) this.up(id); this.page = t.k; this.recent = this.turned = null; this.dirty = true; }
  }

  // ---- tekenen ----
  setLook(id) { for (const t of [...this.touches.keys()]) this.up(t); this.recent = null; this.look = LOOKS[id] || LOOKS.oled; if (this.lay) this.resize(); this.dirty = true; }
  // Gloed: het beeld in stappen verkleinen en vergroot op de achtergrond leggen (zonder canvas-filter: dat kent niet elke telefoon). Het
  // scherpe beeld komt er daarna weer overheen, zodat donkere tekst op een verlicht vlak donker blijft.
  shrink() {
    const l = this.size();
    const levels = this.look.wall ? 6 : 4;                   // neon verlicht ook de muur eromheen: een bredere gloed
    if (!this.small || this.small.length !== levels) this.small = Array.from({length: levels}, () => document.createElement("canvas"));
    let from = this.cv;
    this.small.forEach((c, k) => {
      c.width = Math.ceil(l.w / (2 << k)); c.height = Math.ceil(l.h / (2 << k));
      c.getContext("2d").drawImage(from, 0, 0, c.width, c.height); from = c;
    });
  }
  addGlow(alpha) {
    const g = this.g, l = this.size();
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
      for (let c = 0; c < 5; c++) {
        const bits = column(s.charCodeAt(n), c);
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
    if (!this.lay) return;
    this.scene(); this.marks();
    if (this.ondraw) this.ondraw();
  }
  scene() {
    const g = this.g, l = this.lay;
    if (this.look.pixel) return this.pixels();
    if (this.look.matrix) return this.leds();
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
    if (this.turned) {                                        // de naam en waarde van waar je aan draait, als er naast de tabladen plek is
      const last = this.tabs().pop(), x = last.x + last.w + 16, room = l.w - 80 - x;
      if (room >= 120) this.text(`${this.names().get(this.turned).trim()}  ${this.show(this.turned)}`, x, l.tab / 2, SMALL, "left", room);
    }
    for (const it of this.items()) this.item(it);
  }
  item(it) {
    const g = this.g, {x, y, w, h} = it, hot = it.held > 0 || it === this.turned, known = it.v !== undefined, thin = 2;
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
  // ---- ledpaneel ----
  // Een printplaat met 32 x 24 leds om de 4 mm en aanraakvlakjes ertussen. Te grof voor letters: namen en waarden staan op een OLED'je van
  // 128 x 32 erboven. Elke led heeft een helderheid van 0 t/m 1. Knobs en nums zijn balken.
  leds() {
    const g = this.g, l = this.lay, s = this.size(), step = l.w / COLS, top = l.w * STRIP;
    const v = this.lit = new Float32Array(COLS * ROWS);
    for (const t of this.tabs()) this.block(Math.round(t.x / step), 0, Math.max(1, Math.round(t.w / step) - 1), 2, t.k === this.page ? 1 : FAINT);
    this.block(COLS - 2, 0, 2, 2, FAINT);                     // sync
    for (const it of this.items()) if (it.t !== "text") this.ledItem(it);
    g.fillStyle = this.look.off; g.fillRect(0, 0, s.w, s.h);
    const dot = (k, r) => { g.beginPath(); g.arc((k % COLS + 0.5) * step, top + (Math.floor(k / COLS) + 0.5) * step, r * step, 0, 7); g.fill(); };
    for (let k = 0; k < v.length; k++) {
      g.fillStyle = "#210706"; dot(k, 0.3);
      if (!v[k]) continue;
      g.globalAlpha = Math.sqrt(v[k]); g.fillStyle = this.look.on; dot(k, 0.36);       // het oog ziet zwak licht feller dan het is
      g.globalAlpha = v[k] * v[k]; g.fillStyle = this.look.core; dot(k, 0.17);
      g.globalAlpha = 1;
    }
    this.shrink(); this.addGlow(this.look.glow);
    this.oled();
  }
  block(c, r, cols, rows, v) {
    for (let y = r; y < r + rows; y++) for (let x = c; x < c + cols; x++) this.lit[y * COLS + x] = Math.max(this.lit[y * COLS + x], v);
  }
  ledItem(it) {
    const b = this.box(it), hot = it.held > 0 || it === this.turned, faint = hot ? 3 * FAINT : FAINT, cols = b.cols - 1, rows = b.rows - 1;
    if (it.t === "toggle") return this.block(b.c, b.r, cols, rows, it.v ? 1 : faint);
    if (it.t === "trigger") return this.block(b.c, b.r, cols, rows, hot ? 1 : FAINT);
    const along = (k, v) => b.vert ? this.block(b.c, b.r + (it.t === "steps" ? b.rows : rows) - 1 - k, cols, 1, v) : this.block(b.c + k, b.r, 1, rows, v);
    if (it.t === "steps") {                                   // een blokje per stand; de led ertussen gloeit nog net, zodat je ziet wat bij elkaar hoort
      const n = it.states.length, size = b.vert ? b.rows : b.cols, gap = size >= 2 * n;
      for (let k = 0; k < size; k++) {
        const s = Math.floor(k * n / size), next = Math.floor((k + 1) * n / size), on = n > size ? Math.floor((it.v + 0.5) * size / n) === k : s === it.v;
        if (!gap || next === s) along(k, on ? 1 : faint); else if (k < size - 1) along(k, FAINT / 4);
      }
      return;
    }
    if (it.level && it.int && it.hi - it.lo > cols * rows) {  // een getal om af te lezen, zonder zinnige grenzen: zoveel leds
      for (let k = 0; k < cols * rows; k++) this.block(b.c + k % cols, b.r + Math.floor(k / cols), 1, 1, k < it.v ? 1 : FAINT);
      return;
    }
    const size = b.vert ? rows : cols, f = it.v === undefined ? 0 : this.frac(it), zero = it.lo < 0 && it.hi > 0 ? -it.lo / (it.hi - it.lo) : 0;
    const from = it.v === undefined ? 0 : Math.min(f, zero) * size, to = Math.max(f, it.v === undefined ? 0 : zero) * size;
    for (let k = 0; k < size; k++) {                          // de led aan het eind brandt naar verhouding: zo zie je ook de standen ertussen
      const part = clamp(Math.min(to, k + 1) - Math.max(from, k), 0, 1);
      along(k, part > 0.02 ? Math.max(faint, part) : faint);
    }
  }
  // De naam van een onderdeel: de tekst er vlak boven, anders die links ervan. Delen er meer dezelfde tekst, dan met een nummer, per rij geteld.
  label(it) {
    let text = null, best = Infinity;
    for (const t of this.items()) {
      if (t.t !== "text") continue;
      const over = t.x < it.x + it.w && it.x < t.x + t.w && t.y < it.y, left = t.y < it.y + it.h && it.y < t.y + t.h && t.x < it.x;
      const d = over ? Math.max(0, it.y - t.y - t.h) : left ? 1000 + it.x - t.x - t.w : Infinity;
      if (d < best) { best = d; text = t; }
    }
    return text;
  }
  names() {
    const out = new Map(), groups = new Map(), all = this.items().filter(i => i.t !== "text").sort((a, b) => a.y - b.y || a.x - b.x);
    for (const it of all) { const t = this.label(it); if (!groups.has(t)) groups.set(t, []); groups.get(t).push(it); }
    for (const [t, its] of groups) its.forEach((it, k) => out.set(it, (t ? t.s : "") + (its.length > 1 || !t ? ` ${k + 1}` : "")));
    return out;
  }
  // 21 tekens per regel. Tijdens het bedienen de naam en groot de waarde, anders de pagina met wat er af te lezen valt en de namen.
  oled() {
    const g = this.g, l = this.lay, p = l.w / 296, x0 = (l.w - 128 * p) / 2, y0 = (l.w * STRIP - 32 * p) / 2, it = this.recent;
    g.fillStyle = "#000"; g.fillRect(x0 - 4 * p, y0 - 2 * p, 136 * p, 36 * p);
    g.strokeStyle = "#4a1512"; g.lineWidth = 1; g.strokeRect(x0 - 4 * p, y0 - 2 * p, 136 * p, 36 * p);
    g.fillStyle = "#e6f0ff";
    const line = (s, x, y, k = 1) => {
      s = s.trim().normalize("NFD").replace(/[\u0300-\u036f]/g, "").slice(0, Math.floor((128 - x + k) / (6 * k)));
      for (let n = 0; n < s.length; n++) for (let c = 0; c < 5; c++) {
        const bits = column(s.charCodeAt(n), c);
        for (let b = 0; b < 8; b++) if (bits >> b & 1) g.fillRect(x0 + (x + (6 * n + c) * k) * p, y0 + (y + b * k) * p, k * p * 0.92, k * p * 0.92);
      }
    };
    const names = this.names(), value = i => i.v === undefined ? "-" : i.states ? String(i.states[i.v]) : i.t === "toggle" ? (i.v ? "aan" : "uit") : i.t === "trigger" ? "" : this.show(i);
    if (it && names.has(it)) { line(names.get(it), 0, 0); return line(value(it), 0, 14, 2); }
    line(l.pages[this.page].name, 0, 0);
    const read = [], rest = new Set();
    for (const [i, name] of names) if (i.level || !i.tx) read.push(`${name.trim()} ${value(i)}`); else { const t = this.label(i); if (t) rest.add(t.s); }
    const lines = [""];
    for (const word of [...read, ...rest]) {
      const last = lines[lines.length - 1];
      if (last && last.length + 2 + word.length > 21) lines.push(word); else lines[lines.length - 1] = last + (last && "  ") + word;
    }
    lines.slice(0, 3).forEach((s, k) => line(s, 0, 8 * k + 8));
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
if (typeof module !== "undefined") module.exports = {Panel, LOOKS, DIAL_COLORS};
