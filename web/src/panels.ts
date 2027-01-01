/** De vensters over de patch: instellingen van de Daisy, de meldingen en de hulp. */
import { argNames, BANK, BOARD, BOARDS, IF, LOOKUP_NODE, SPEC, SYSEX_TEXT, type Spec } from "./core";
import { DEFAULTS, type Session, type Settings } from "./session";

const BLOCKS = [8, 16, 24, 32, 48, 64, 96, 128], USB: [number, number][] = [[0, 0], [8, 0], [6, 2], [4, 4], [2, 6], [0, 8]];
const OVERLOAD = ["rafelig doorrekenen", "stilte"], LOG_MAX = 300;
type Item = Node | string;
export function el<K extends keyof HTMLElementTagNameMap>(tag: K, props: Partial<HTMLElementTagNameMap[K]> = {}, ...kids: Item[]): HTMLElementTagNameMap[K] {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids);
  return e;
}
export const usbText = (i: number, o: number): string => (i + o ? `${i} in, ${o} uit` : "uit");

/** De USB-indeling met plaats voor deze aantallen kanalen, zo gelijk mogelijk verdeeld; past het niet samen, dan 4 en 4. */
export const usbFor = (i: number, o: number): [number, number] => USB.slice(1).filter(([a, b]) => a >= i && b >= o).sort((x, y) => Math.abs(x[0] - x[1]) - Math.abs(y[0] - y[1]))[0] ?? [4, 4];

/** Er staat een venster of menu tegelijk open. */
export function closePanels() { for (const p of document.querySelectorAll<HTMLElement>(".venster")) p.hidden = true; }

/** Een venster blijft open terwijl je verder werkt (een menu niet): het gaat dicht met Esc, zijn kruisje of nog een klik op de knop `from`, die
 *  zolang ingedrukt blijft. */
export class Panel {
  constructor(protected box: HTMLElement, title: string, from: HTMLElement | null, private onOpen: () => void) {
    box.append(el("div", { className: "titel" }, title, el("button", { className: "dicht", title: "sluiten (Esc)", textContent: "\u00d7", onclick: () => this.close() })));
    if (from) new MutationObserver(() => from.classList.toggle("open", this.open)).observe(box, { attributeFilter: ["hidden"] });
    addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || box.hidden) return;
      e.stopImmediatePropagation();
      this.close();
    }, true);
  }
  get open(): boolean { return !this.box.hidden; }
  close() { this.box.hidden = true; }
  toggle() {
    if (this.open) return this.close();
    closePanels();
    this.box.hidden = false;
    this.onOpen();
  }
}

/** Instellingen: die van de patch (bord, samplerate, blok, USB, hoe vaak waarden komen) en die van de Daisy. */
export class DaisyPanel extends Panel {
  private rows: (() => void)[] = [];

  constructor(box: HTMLElement, from: HTMLElement, private session: Session, pickBoard: (id: string) => void, onAutosave: (on: boolean) => void, versions: [label: string, title: string, text: () => string, install: () => HTMLElement][], more: Node[] = []) {
    super(box, "Daisy", from, () => this.update());
    const now = () => ({ ...DEFAULTS, ...session.settings }), head = (t: string) => box.append(el("h3", { textContent: t }));
    const sorted = (all: number[]) => [...new Set(all)].sort((a, b) => a - b);
    head("Bij deze patch");
    this.select("Bord", "het bord waar de patch voor is: daar horen de audiokanalen en pinnen bij. Zit er een apparaat aan, dan bepaalt dat het bord",
      () => Object.values({ ...BOARDS, [BOARD.id]: BOARD }).map((b) => [b.id, b.name]), () => BOARD.id, pickBoard, () => !!session.can);
    this.select("Samplerate", "de audio valt even stil; een hogere samplerate kost evenredig meer rekentijd", () => {
      const r = session.can?.rates ?? BOARD.audio.rates; // (wat er al staat blijft te zien, ook als dit bord het niet kan)
      return sorted([...r, now().samplerate]).map((v) => [String(v), `${v / 1000} kHz`]);
    }, () => String(now().samplerate), (v) => session.set({ samplerate: Number(v) }));
    this.select("Blokgrootte", "een kort blok geeft minder vertraging, maar kost meer rekentijd", () => {
      const [lo, hi] = session.can?.blocks ?? BOARD.audio.blocks;
      return sorted([...(session.can && !session.can.rates.length ? [] : BLOCKS.filter((b) => b >= lo && b <= hi)), now().blocksize]).map((v) => [String(v), `${v} samples`]);
    }, () => String(now().blocksize), (v) => session.set({ blocksize: Number(v) }));
    this.select("USB-audio", "de Daisy als geluidskaart van de computer; bij een andere keuze is hij even weg", () => {
      const s = now(), some = (session.can ? session.can.flags & 16 : BOARD.features.includes("usb_audio")) ? USB : [[0, 0]];
      const all = some.some(([i, o]) => i === s.usb_in && o === s.usb_out) ? some : [...some, [s.usb_in, s.usb_out]];
      return all.map(([i, o]) => [`${i} ${o}`, usbText(i, o)]);
    }, () => `${now().usb_in} ${now().usb_out}`, (v) => { const [usb_in, usb_out] = v.split(" ").map(Number); session.set({ usb_in, usb_out }); });
    const hz = el("input", { type: "number", min: "1", max: "100", step: "1" });
    hz.onchange = () => session.set({ update_hz: Math.max(1, Math.min(100, Math.round(Number(hz.value) || DEFAULTS.update_hz))) });
    this.row("Waarden per seconde", "hoe vaak de Daisy de waarden van meters en getalboxen stuurt", hz, () => { if (document.activeElement !== hz) hz.value = String(now().update_hz); });
    head("Op de Daisy");
    this.select("Als het te zwaar is", "wat de audio doet als een blok langer rekent dan het duurt", () => [...(session.overload === null ? [["", "?"] as [string, string]] : []), ...OVERLOAD.map((t, k): [string, string] => [String(k), t])],
      () => String(session.overload ?? ""), (v) => { if (v) session.setOverload(Number(v)); });
    this.check("Vanzelf bewaren", "bewaart de patch op de Daisy als er 10 seconden niets verandert", () => session.autosave, (on) => { session.autosave = on; onAutosave(on); });
    this.check("Rekentijd per box", "hoeveel procent van een blok elke box kost, boven de box; steekproeven, dus het schommelt wat", () => session.profiling, (on) => session.setProfile(on));
    const save = el("button", { textContent: "Nu bewaren", id: "bewaar", onclick: () => void session.save() });
    this.rows.push(() => { save.disabled = !session.live || !session.keeps || session.isSaving; });
    box.append(save);
    head("Versies");
    for (const [label, title, text, install] of versions) {            // is er een nieuwere, dan staat hier dezelfde knop als in de balk
      const said = el("span"), bar = install(), b = el("button", { textContent: bar.textContent!, title: bar.title, onclick: () => bar.click() }), both = el("span", { className: "versie" });
      both.append(said, b);
      this.row(label, title, both, () => { said.textContent = text(); b.hidden = bar.hidden; });
    }
    box.append(...more);
  }
  private row(label: string, title: string, input: HTMLElement, update: () => void) {
    this.box.append(el("label", { title }, label, input));
    this.rows.push(update);
  }
  private select(label: string, title: string, options: () => [string, string][], value: () => string, set: (v: string) => void, locked = () => false) {
    const s = el("select");
    let shown = "";
    s.onchange = () => { set(s.value); this.update(); };
    this.row(label, title, s, () => {
      const all = options(), key = JSON.stringify(all);
      if (key !== shown) s.replaceChildren(...all.map(([v, text]) => el("option", { value: v, textContent: text })));
      shown = key;
      s.value = value();
      s.disabled = locked();
    });
  }
  private check(label: string, title: string, value: () => boolean, set: (on: boolean) => void) {
    const c = el("input", { type: "checkbox" });
    c.onchange = () => { set(c.checked); this.update(); };
    this.row(label, title, c, () => { c.checked = value(); });
  }
  update() { if (this.open) for (const f of this.rows) f(); }
}

/** De laatste meldingen, de nieuwste bovenaan. */
export class Log extends Panel {
  private all: { time: Date; text: string; bad: boolean }[] = [];
  private list = el("div", { className: "lijst" });
  private unseen = 0;
  constructor(box: HTMLElement, private count: HTMLElement) {
    super(box, "Meldingen", null, () => { this.unseen = 0; this.show(); });
    box.append(el("button", { textContent: "Wissen", onclick: () => { this.all = []; this.unseen = 0; this.show(); } }), this.list);
  }
  add(text: string, bad: boolean) {
    if (text === this.all.at(-1)?.text) return;
    this.all.push({ time: new Date(), text, bad });
    if (this.all.length > LOG_MAX) this.all.shift();
    if (bad && !this.open) this.unseen++;
    this.show();
  }
  private show() {
    this.count.textContent = this.unseen ? String(this.unseen) : "";
    this.count.hidden = !this.unseen;
    if (this.open) this.list.replaceChildren(...this.all.map((m) => el("div", { className: m.bad ? "fout" : "" }, `${m.time.toLocaleTimeString("nl-NL")}  ${m.text}`)).reverse());
  }
}

const KEYS: [string, string][] = [
  ["N", "nieuwe box bij de muis; met een draad geselecteerd komt hij midden in die draad"],
  ["dubbelklik, Enter, F2", "de tekst van een box wijzigen, bijv. clip 0 1. Tab maakt hem af, Enter geeft een nieuwe regel, Esc laat hem zoals hij was"],
  ["draad maken", "sleep van een uitgang naar een ingang (of andersom), of klik, beweeg en klik. Alt+slepen aan een ingang pakt de draad die er zit"],
  ["draadeinde slepen", "een geselecteerde draad heeft handvatten; met meer draden geselecteerd gaat die kant van allemaal mee"],
  ["slepen op een lege plek", "selecteert de boxen die het kader raakt, of de draden als het alleen draden raakt; Alt: altijd de draden, Shift: erbij"],
  ["Shift+box slepen", "de box laat zijn draden los en de draad loopt door; loslaten op een draad zet hem erin"],
  ["Alt+box slepen", "een kopie slepen"],
  ["Ctrl+C, X, V", "kopiëren, knippen en plakken, ook naar een andere editor"],
  ["Ctrl+Z, Ctrl+Y", "ongedaan maken en opnieuw"],
  ["Ctrl+A, Delete", "alles selecteren; de selectie verwijderen"],
  ["Ctrl+E", "de selectie in een nieuwe module zetten. Ctrl+klik opent hem; de knop Terug, Esc zonder selectie of Backspace gaat terug"],
  ["box op een module slepen", "zet hem erin; alle draden blijven verbonden. Ook bij een if of loop"],
  ["U", "haalt de selectie uit de module waar je in bent, ook met alle draden"],
  ["dubbelklik op een aansluiting van een module", "geeft die in- of uitgang een naam"],
  ["naam achteraan", "slider 0 1 volume, audio.in 2 gitaar, midi.cc 1 74 filter: bediening en in- en uitgangen kunnen een eigen naam hebben. Of rechtsklik: Naam geven"],
  ["slider en knob", "na het bereik een kromme en een stapgrootte: knob 20 20000 3 is onderin fijner, slider 0 10 1 0.5 gaat in stappen van 0.5"],
  ["Ctrl+Shift+E", "de selectie in een if zetten: die rekent alleen als zijn eerste ingang niet 0 is"],
  ["pijltjes", "de selectie schuiven; met Shift 10 stappen"],
  ["Alt+pijltjes, Alt+H, Alt+V", "uitlijnen; met Shift+Alt+H of V gelijk verdelen"],
  ["T", "ingangen links en uitgangen rechts, of weer boven en onder"],
  ["R", "de rate forceren: automatisch, per blok (b), per sample (s)"],
  ["B", "blokvertraging op een draad: een lus erdoor rekent per blok, veel sneller dan per sample"],
  ["knob, num", "omhoog slepen is meer, Shift is fijner. Bij een getal bepaalt het cijfer onder de muis de stap; je kunt het ook typen, Enter zet het"],
  ["slider, toggle, trigger, momentary", "klikken of slepen bedient; aan de linkerrand (of met Ctrl) versleep je de box"],
  ["bediening in een module", "staat ook in de box van de module en werkt daar. Met Ctrl slepen verzet hem in die box; dubbelklik verandert zijn tekst (naam, bereik), en dat geldt voor elke module met die naam"],
  ["rand van een box slepen", "breder, smaller of hoger; lijnt uit op andere boxen"],
  ["L", "MIDI-learn voor wat geselecteerd is, een voor een: wat knippert wacht op een bericht. Nog eens L of Esc stopt; Shift+L koppelt los"],
  ["M", "bij de bediening laten zien aan welk MIDI-bericht hij gekoppeld is (CC74 k1), of niet; de paarse kleur blijft"],
  ["wiel, middelste of rechter knop", "zoomen; de patch schuiven"],
  ["F", "alles in beeld"],
  ["Ctrl+S, Ctrl+Shift+S, Ctrl+O", "opslaan, opslaan als project, openen. Een bestand of projectmap op de pagina slepen mag ook"],
  ["F1", "deze hulp"],
];
/** Uitleg van de bediening, en alle nodes met een zoekveld. */
export class Help extends Panel {
  private find = el("input", { placeholder: "zoek een node of woord", oninput: () => this.fill() });
  private list = el("div");
  constructor(box: HTMLElement, from: HTMLElement, private off: (s: Spec) => boolean) {
    super(box, "Hulp", from, () => { this.fill(); this.find.focus(); });
    box.append(el("h3", { textContent: "Nodes" }), this.find, el("div", { className: "lijst" }, this.list, el("h3", { textContent: "Bediening" }), ...KEYS.map(([k, v]) => el("div", {}, el("b", { textContent: k }), ` ${v}`))));
  }
  private fill() {
    const q = this.find.value.trim().toLowerCase(), specs = [...SPEC.nodes.filter((s) => !s.internal), IF, LOOKUP_NODE, BANK, SYSEX_TEXT];
    this.list.replaceChildren(...specs.filter((s) => !q || [s.name, ...(s.aliases ?? []), s.doc ?? ""].join(" ").toLowerCase().includes(q))
      .map((s) => el("div", { className: this.off(s) ? "uit" : "" }, el("b", { textContent: [s.name, ...argNames(s)].join(" ") }), ` ${s.doc ?? ""}${this.off(s) ? " [niet op de Daisy]" : ""}`)));
  }
}
