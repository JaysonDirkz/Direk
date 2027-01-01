/** De balk onderin: peilmeters van in- en uitgangen, MIDI, hoe zwaar en hoe vol de Daisy is, en of de patch daar bewaard is. */
import { channels, onBoard, type decodeActivity, type Way } from "./core";
import { midiText } from "./midi";
import type { Load, Session } from "./session";
import { C } from "./view/colors";

const FALL_S = 0.25, LAMP_MS = 120, LOAD_WARN = 85, ROOM_WARN = 0.9, SOME = 20;     // een meter zakt per zoveel seconden tot de helft; een lampje brandt zo lang
const BAR_W = 5, GAP = 2, AMBER = "#ffc850";
type Activity = ReturnType<typeof decodeActivity>;
const span = (title: string, parent: HTMLElement) => { const e = document.createElement("span"); e.title = title; parent.append(e); return e; };
const kb = (n: number) => (n < 10240 ? `${Math.round(n / 102.4) / 10} kB` : n < 1048576 ? `${Math.round(n / 1024)} kB` : `${Math.round(n / 104857.6) / 10} MB`);

/** Een staafje per audiokanaal van het bord; ze zakken langzaam. */
class Meters {
  private level = new Float64Array(0);
  private canvas = document.createElement("canvas");
  constructor(way: Way, parent: HTMLElement) {
    const { canvas } = this;
    canvas.height = 16;
    parent.append(canvas);
    onBoard(() => {
      const n = channels(way).length;
      this.level = new Float64Array(n);
      canvas.width = n * (BAR_W + GAP);
      parent.title = `pieken op de ${n} audio-${way === "in" ? "ingangen" : "uitgangen"}`;
      this.draw(0);
    });
  }
  peaks(p: number[]) { p.slice(0, this.level.length).forEach((v, i) => { this.level[i] = Math.max(this.level[i], v / 255); }); }
  /** seconds: sinds de vorige keer. True: er beweegt nog iets. */
  draw(seconds: number): boolean {
    const g = this.canvas.getContext("2d")!, h = this.canvas.height, k = 0.5 ** (seconds / FALL_S);
    g.clearRect(0, 0, this.canvas.width, h);
    this.level.forEach((v, i) => {
      const x = i * (BAR_W + GAP), top = Math.round(Math.sqrt(v) * h);        // (wortel: ook zacht geluid is te zien)
      g.fillStyle = C.off;
      g.fillRect(x, 0, BAR_W, h);
      g.fillStyle = v >= 0.98 ? C.error : v > 0.7 ? AMBER : C.live;
      g.fillRect(x, h - top, BAR_W, top);
      this.level[i] = v * k < 0.002 ? 0 : v * k;
    });
    return this.level.some((v) => v > 0);
  }
  clear() { this.level.fill(0); this.draw(0); }
}

export class Footer {
  private ins: Meters;
  private outs: Meters;
  private midi: { lamp: HTMLElement; text: HTMLElement; seq: number | null; until: number }[];
  private load: HTMLElement;
  private room: HTMLElement;
  private memory: HTMLElement;
  private store: HTMLElement;
  private last = 0;
  private running = false;

  constructor(box: HTMLElement, private session: Session) {
    const label = (text: string, title: string) => { const e = span(title, box); e.textContent = text; return e; };
    this.ins = new Meters("in", label("in ", ""));
    this.outs = new Meters("out", label("uit ", ""));
    this.midi = ["in", "uit"].map((way) => {
      const part = label(`midi ${way} `, `het laatste bericht dat de Daisy ${way === "in" ? "ontving" : "verstuurde"}`), lamp = document.createElement("i"), text = document.createElement("b");
      part.append(lamp, text);
      return { lamp, text, seq: null, until: 0 };
    });
    span("", box).className = "ruimte";
    this.load = span("samplerate, blokgrootte, en hoeveel van de rekentijd van een blok de patch gebruikt", box);
    this.memory = span("geheugen voor delays, buffers en DaisySP-boxen", box);
    this.room = span("", box);
    this.store = span("", box);
    this.update();
  }

  activity(a: Activity) {
    this.ins.peaks(a.in);
    this.outs.peaks(a.out);
    const now = performance.now();
    for (const [k, n, msg, seq] of [[0, a.midi_in, a.last, a.last_seq], [1, a.midi_out, a.last_out, a.last_out_seq]] as const) {
      const m = this.midi[k];
      if (n) { m.until = now + LAMP_MS; m.lamp.className = "aan"; }
      if (seq !== m.seq) {
        if (m.seq !== null) m.text.textContent = midiText(msg);              // (het eerste is nog van voor het verbinden)
        m.seq = seq;
      }
    }
    this.start();
  }
  private start() {
    if (this.running) return;
    this.running = true;
    this.last = performance.now();
    requestAnimationFrame((t) => this.step(t));
  }
  private step(t: number) {
    const dt = Math.max(0, t - this.last) / 1000, moving = [this.ins.draw(dt), this.outs.draw(dt)];
    this.last = Math.max(t, this.last);
    for (const m of this.midi) if (m.until && t >= m.until) { m.until = 0; m.lamp.className = ""; }
    this.running = moving.includes(true) || this.midi.some((m) => m.until > 0);
    if (this.running) requestAnimationFrame((n) => this.step(n));
  }

  stats(s: Load | null) {
    this.load.textContent = s ? `${s.rate / 1000} kHz, blok ${s.block}, cpu ${s.cpu}%${s.late ? `, ${s.late} te laat/s` : ""}` : "";
    this.load.className = s && (s.cpu >= LOAD_WARN || s.late) ? "fout" : "";
    if (s) return;
    this.ins.clear();
    this.outs.clear();
    for (const m of this.midi) { m.text.textContent = ""; m.seq = null; }
  }

  /** Na een wijziging van de patch of van het bewaren. */
  update() {
    const { session } = this, r = session.room();
    if (r) {
      const tight = (["boxen", "programma", "cellen"] as const).some((k) => r[k][0] / r[k][1] >= ROOM_WARN), [n] = r.boxen;
      const per = { boxen: 1, programma: n < SOME ? 14 : r.programma[0] / n, cellen: n < SOME ? 2 : r.cellen[0] / n };      // wat een box gemiddeld gebruikt
      const fits = Math.floor(Math.min(...(["boxen", "programma", "cellen"] as const).map((k) => (r[k][1] - r[k][0]) / per[k])));
      this.room.textContent = `nog ca. ${Math.max(0, fits)} boxen`;
      this.room.title = `in gebruik: ${r.boxen.join(" van ")} boxen, ${r.programma.join(" van ")} bytes programma, ${r.cellen.join(" van ")} cellen`;
      this.room.className = tight ? "let" : "";
      this.memory.textContent = `geheugen ${kb(r.geheugen[0])} van ${kb(r.geheugen[1])}`;
    } else this.room.textContent = this.memory.textContent = "";
    const s = !session.live || !session.keeps ? "" : session.isSaving ? "bewaren…" : session.saved ? "bewaard" : "nog niet bewaard";
    this.store.textContent = s;
    this.store.title = s === "nog niet bewaard" ? `na uitzetten draait de Daisy de vorige bewaarde versie${session.autosave ? "; hij bewaart vanzelf na 10 seconden rust" : "; bewaar met de knop Daisy"}` : s ? "na uitzetten draait de Daisy verder met deze patch" : "";
    this.store.className = s === "nog niet bewaard" ? "let" : "";
  }
}
