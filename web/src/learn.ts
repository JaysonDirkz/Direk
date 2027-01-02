/** MIDI learn: de geselecteerde bediening en midi-boxen koppelen, een voor een in leesvolgorde. Wat knippert is aan de beurt
 *  en wacht op een bericht van de Daisy. */
import type { Uid } from "./core";
import { canUnlearn, learnMode } from "./edit/learnable";
import type { Canvas } from "./edit/mouse";
import type { Ref } from "./edit/state";
import { boxMidiText, partMidiText } from "./midi";
import type { Session } from "./session";
import type { Box, Part } from "./view/layout";
import { textOf } from "./view/text";

const NAMES = ["controller (CC)", "note", "pitch bend", "NRPN", "channel aftertouch", "polyphonic aftertouch", "program change"], KEYS = ["cc", "note", "bend", "nrpn", "at", "pat", "prog"];

const waits = (p: Part): string => (p.stepped ? "waiting for a controller (CC/NRPN), pitch bend, aftertouch, program change or note (next step)"
  : { cc: "waiting for a controller (CC)", nrpn: "waiting for an NRPN (CC 99/98 + 6)", gate: "waiting for a note", ch: "waiting for a note, controller or pitch bend",
    value: "waiting for a controller (CC/NRPN), pitch bend, aftertouch, program change or note (velocity)" }[learnMode(p)!]);
/** Kort, voor bij de box zelf; de volledige tekst staat in de melding. */
const SHORT = { cc: "waiting for a CC", nrpn: "waiting for an NRPN", gate: "waiting for a note", ch: "waiting for a note or controller", value: "waiting for a controller or note" };
/** Hoe een box of onderdeel in een melding heet, bijvoorbeeld 'knobs 3 4, cel 5'. */
export const partName = (p: Part): string => (p.grid ? `${textOf(p.grid.n, p.grid.spec)}, cell ${p.cell + 1}` : textOf(p.n, p.spec));

export class Learn {
  private todo: { path: Uid[]; ref: Ref }[] = [];
  private count = 0;
  private used = new Set<string>();

  constructor(private cv: Canvas, private session: Session, private run: (f: () => void) => void, private say: (text: string, bad?: boolean) => void) {}
  get on(): boolean { return this.todo.length > 0; }
  /** Het onderdeel dat aan de beurt is en waar het op wacht, als het in beeld is. */
  get here(): { part: Part; text: string } | null {
    const [t] = this.todo, part = t && String(t.path) === String(this.cv.path) ? this.cv.part(t.ref) : null;
    return part && learnMode(part) ? { part, text: SHORT[learnMode(part)!] } : null;
  }

  /** De selectie, of alleen dit onderdeel. Loopt er al een MIDI learn, dan stopt die. */
  start(only: Ref | null = null) {
    const { cv, session } = this;
    if (this.on) return this.stop("MIDI learn stopped");
    const refs = only ? [only] : cv.reading(cv.sel, (p) => learnMode(p) !== null);
    if (!refs.length) return this.say("MIDI learn: first select controls (slider, knob, num, toggle, trigger, momentary or a matrix) or a midi box, and press L", true);
    if (!session.live) return this.say(session.ready ? "MIDI learn only works when this patch runs on the device" : "MIDI learn only works with a connected device", true);
    this.todo = refs.map((ref) => ({ path: [...cv.path], ref }));
    this.count = refs.length;
    this.used.clear();
    this.next();
  }
  stop(text = "") {
    if (!this.on) return;
    this.todo = [];
    this.session.learn(false);
    if (text) this.say(text);
  }

  /** Doet f op de plek van wat aan de beurt is; dat kan een andere module zijn dan wat je nu ziet. */
  private there<T>(f: (p: Part, box: Box) => T): T | null {
    const { path, ref } = this.todo[0], { cv } = this;
    return cv.has(path) ? cv.within(path, () => { const p = cv.part(ref); return p && learnMode(p) ? f(p, cv.box(ref.uid)) : null; }) : null;
  }
  private arm(p: Part) { const m = learnMode(p); this.session.learn(true, m === "nrpn", m === "value"); }
  /** Zet de Daisy klaar voor het volgende onderdeel. said: wat er net geleerd is. */
  private next(said = "") {
    for (; this.todo.length; this.todo.shift()) {      // wat er niet meer is, valt weg
      const text = this.there((p) => { this.arm(p); return `'${partName(p)}'${this.count > 1 ? ` (${this.count - this.todo.length + 1} of ${this.count})` : ""} ${waits(p)}`; });
      if (text) return this.say(`${said ? `${said}; now ` : "MIDI learn: "}${text} (L or Esc stops)`);
    }
    this.say((said || "MIDI learn: the box no longer exists") + (said && this.count > 1 ? `; done (${this.count})` : ""));
  }

  /** Een bericht van de Daisy; ch telt vanaf 0. */
  learned(kind: number, ch: number, num: number) {
    if (!this.on) return;
    const key = `${kind},${ch},${num}`;
    this.run(() => {
      const wrong = this.there((p) => {
        const mode = learnMode(p)!;
        if (this.used.has(key)) return "";             // dezelfde regelaar stuurt nog
        if (mode === "gate" && kind !== 1) return `that was a ${NAMES[kind]}; press a key (note) for this box`;
        if (mode === "cc" && kind !== 0) return `that was a ${NAMES[kind]}, not a ${NAMES[0]}; move a controller (CC) for this box`;
        if (mode === "nrpn" && kind !== 3) return `that was a ${NAMES[kind]}, not a ${NAMES[3]}; move an NRPN controller for this box`;
        return null;
      });
      if (wrong !== null) {                            // blijf wachten: de Daisy stopt na elk bericht met luisteren
        this.there((p) => this.arm(p));
        if (wrong) this.say(`MIDI learn: ${wrong}`, true);
        return;
      }
      const said = this.there((p, box) => {
        const learn = { kind: KEYS[kind], ch: ch + 1, num }, mode = learnMode(p)!, { args } = p.n;
        if (mode === "gate" || mode === "value") this.cv.setLearn(box.uid, p.n, learn);
        else this.cv.setArgs(box.uid, mode === "ch" ? [ch + 1, ...args.slice(1)] : [ch + 1, num, ...(mode === "nrpn" ? args.slice(2) : [])], learn);      // (nrpn: het aantal bits blijft)
        return `MIDI learn: '${partName(p)}' ${partMidiText(p.n, p.spec) || boxMidiText(this.cv.graph, box.uid)}`;
      });
      if (this.todo[0].path.length > this.cv.path.length) this.cv.fixOverlaps();        // het label maakt de bediening groter, en zo ook de box van de module
      if (said) this.used.add(key);
      this.todo.shift();
      this.next(said ?? "");
    });
  }

  /** De koppeling weghalen van de geselecteerde bediening, of alleen van dit onderdeel. */
  clear(only: Ref | null = null) {
    const { cv } = this, refs = only ? [only] : cv.reading(cv.sel, canUnlearn);
    if (!refs.length) return this.say("remove MIDI learn: select learned controls and press Shift+L", true);
    cv.clearLearn(refs);
    this.say(`MIDI learn removed (${refs.length}x)`);
  }
}
