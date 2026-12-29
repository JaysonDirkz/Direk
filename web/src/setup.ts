/** Het venster "Nieuwe Daisy inrichten": bootloader en firmware op een lege of vastgelopen Daisy zetten. */
import { BOARD, BOARDS } from "./core/board";
import { DFU, Dfu, type UsbDeviceLike, type UsbLike } from "./dfu";
import { inflate, type Bundle } from "./firmware";
import { el, Panel } from "./panels";

const BOOTLOADER_AT = 0x08000000, APP_AT = 0x90040000;

export class Setup extends Panel {
  busy = false;
  private say = el("div");
  private go = el("button", { textContent: "Zoek de Daisy", id: "zoekdfu", onclick: () => void this.choose() });
  private which: HTMLSelectElement;

  constructor(box: HTMLElement, private usb: UsbLike, private bundle: Bundle, private status: (text: string, bad?: boolean) => void) {
    super(box, "Nieuwe Daisy inrichten", null, () => { const k = bundle.apps.findIndex((a) => a.board === BOARD.id); if (k >= 0) this.which.value = String(k); });      // het bord van de patch
    this.which = el("select", {}, ...bundle.apps.map((a, k) => el("option", { value: String(k), textContent: `${Object.hasOwn(BOARDS, a.board) ? BOARDS[a.board].name : a.board}, firmware ${a.version}` })));
    const steps = (title: string, ...lines: string[]) => [el("h3", { textContent: title }), el("ol", {}, ...lines.map((t) => el("li", { textContent: t })))];
    box.append(...steps("Een lege Daisy", "Sluit de Daisy aan met USB.", "Houd BOOT ingedrukt, druk kort op RESET en laat BOOT los.", "Klik op Zoek de Daisy en kies \"DFU in FS Mode\". De bootloader gaat erop.",
      "Klik daarna nog een keer op Zoek de Daisy en kies \"Daisy Bootloader\". De firmware gaat erop."),
    ...steps("Heeft hij de bootloader al, maar doet de firmware het niet?", "Druk op RESET en meteen daarna kort op BOOT: de bootloader blijft dan wachten.", "Klik op Zoek de Daisy."),
    el("div", { textContent: "Staat de Daisy op Windows niet in de lijst, zet dan met Zadig de driver WinUSB op het apparaat. Patches die al op de Daisy bewaard zijn blijven staan." }),
    el("label", {}, "Bord", this.which), this.go, this.say);
    usb.addEventListener("connect", (e) => {             // een apparaat waar al toestemming voor is
      const d = (e as Event & { device?: UsbDeviceLike & { vendorId?: number; productId?: number } }).device;
      if (d && this.open && !this.busy && d.vendorId === DFU.vendorId && d.productId === DFU.productId) void this.install(d);
    });
  }
  private tell(text: string, bad = false) {
    this.say.textContent = text;
    this.say.className = bad ? "fout" : "";
  }
  private async choose() {
    let d: UsbDeviceLike;
    try { d = await this.usb.requestDevice({ filters: [DFU] }); } catch { return; }      // (niets gekozen)
    await this.install(d);
  }
  private async install(d: UsbDeviceLike) {
    if (this.busy) return;
    this.busy = this.go.disabled = true;
    let what = "";
    try {
      const dfu = await Dfu.open(d), app = this.bundle.apps[Number(this.which.value)], boot = dfu.rom ? this.bundle.bootloader : undefined;
      try {
        if (dfu.rom && !boot) throw new Error("in deze versie van Direk zit geen bootloader");
        what = dfu.rom ? "bootloader" : `firmware ${app.version}`;
        await dfu.write(dfu.rom ? BOOTLOADER_AT : APP_AT, await inflate(boot ?? app.data), (x) => this.tell(`${what}: ${Math.floor(100 * x)}%`));
      } finally { await dfu.close(); }
      this.tell(dfu.rom ? "De bootloader staat erop. Klik nu nog een keer op Zoek de Daisy, voor de firmware." : "Klaar: de firmware staat erop. Klik op Verbinden.");
      this.status(`${what} op de Daisy gezet`);
    } catch (e) {
      const m = (e as Error).message;
      this.tell(`${what ? `${what}: ` : ""}${m}. Begin opnieuw bij stap 2.`, true);
      this.status(`Daisy inrichten mislukt: ${m}`, true);
    }
    this.busy = this.go.disabled = false;
  }
}
