/** Het venster "Nieuwe Daisy inrichten": bootloader en firmware op een lege of vastgelopen Daisy zetten. */
import { BOARD, BOARDS } from "./core/board";
import { DFU, Dfu, type UsbDeviceLike, type UsbLike } from "./dfu";
import { inflate, type Bundle } from "./firmware";
import { el, Panel } from "./panels";

const BOOTLOADER_AT = 0x08000000, APP_AT = 0x90040000;

export class Setup extends Panel {
  busy = false;
  private say = el("div");
  private go = el("button", { textContent: "Find the Daisy", id: "zoekdfu", onclick: () => void this.choose() });
  private which: HTMLSelectElement;

  constructor(box: HTMLElement, private usb: UsbLike, private bundle: Bundle, private status: (text: string, bad?: boolean) => void) {
    super(box, "Set up a new Daisy", null, () => { const k = bundle.apps.findIndex((a) => a.board === BOARD.id); if (k >= 0) this.which.value = String(k); });      // het bord van de patch
    this.which = el("select", {}, ...bundle.apps.map((a, k) => el("option", { value: String(k), textContent: `${Object.hasOwn(BOARDS, a.board) ? BOARDS[a.board].name : a.board}, firmware ${a.version}` })));
    const steps = (title: string, ...lines: string[]) => [el("h3", { textContent: title }), el("ol", {}, ...lines.map((t) => el("li", { textContent: t })))];
    box.append(...steps("An empty Daisy", "Connect the Daisy with USB.", "Hold BOOT, press RESET briefly and release BOOT.", "Click Find the Daisy and choose \"DFU in FS Mode\". This installs the bootloader.",
      "Then click Find the Daisy again and choose \"Daisy Bootloader\". This installs the firmware."),
    ...steps("Does it already have the bootloader, but the firmware does not work?", "Press RESET and right after that briefly BOOT: the bootloader then keeps waiting.", "Click Find the Daisy."),
    el("div", { textContent: "If the Daisy is not in the list on Windows, use Zadig to put the WinUSB driver on the device. Patches already saved on the Daisy are kept." }),
    el("label", {}, "Board", this.which), this.go, this.say);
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
        if (dfu.rom && !boot) throw new Error("this version of Direk contains no bootloader");
        what = dfu.rom ? "bootloader" : `firmware ${app.version}`;
        await dfu.write(dfu.rom ? BOOTLOADER_AT : APP_AT, await inflate(boot ?? app.data), (x) => this.tell(`${what}: ${Math.floor(100 * x)}%`));
      } finally { await dfu.close(); }
      this.tell(dfu.rom ? "The bootloader is installed. Now click Find the Daisy once more, for the firmware." : "Done: the firmware is installed. Click Connect.");
      this.status(`${what} installed on the Daisy`);
    } catch (e) {
      const m = (e as Error).message;
      this.tell(`${what ? `${what}: ` : ""}${m}. Start again at step 2.`, true);
      this.status(`setting up the Daisy failed: ${m}`, true);
    }
    this.busy = this.go.disabled = false;
  }
}
