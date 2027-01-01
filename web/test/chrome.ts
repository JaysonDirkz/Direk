/** Een browser zonder venster besturen voor de tests, via zijn debugpoort op een pijp (geen extra pakket nodig). */
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Readable, Writable } from "node:stream";

const PLACES = ["C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/BraveSoftware/Brave-Browser/Application/brave.exe", "/usr/bin/google-chrome", "/usr/bin/chromium",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"];
/** De browsers die er zijn. */
export const browsers = () => PLACES.filter(existsSync);
type Reply = { id?: number; method?: string; params?: Record<string, never>; result?: never; error?: { message: string } };

export class Chrome {
  errors: string[] = [];                               // fouten in de pagina
  requests: string[] = [];
  private id = 0;
  private session: string | undefined;
  private waiting = new Map<number, [(r: never) => void, (e: Error) => void]>();
  private constructor(private p: ReturnType<typeof spawn>, private dir: string) {
    let buf = "";
    (p.stdio[4] as Readable).on("data", (d) => {
      const all = (buf + d).split("\0");
      buf = all.pop()!;
      for (const t of all) this.take(JSON.parse(t));
    });
  }
  private take(m: Reply) {
    const w = this.waiting.get(m.id ?? -1);
    if (w) {
      this.waiting.delete(m.id!);
      if (m.error) w[1](new Error(m.error.message)); else w[0](m.result!);
    }
    if (m.method === "Runtime.exceptionThrown") this.errors.push(JSON.stringify(m.params).slice(0, 600));
    if (m.method === "Network.requestWillBeSent") this.requests.push((m.params as unknown as { request: { url: string } }).request.url.slice(0, 80));
  }
  cmd<T = Record<string, never>>(method: string, params: object = {}): Promise<T> {
    return new Promise((ok, no) => {
      this.waiting.set(++this.id, [ok as (r: never) => void, no]);
      (this.p.stdio[3] as Writable).write(`${JSON.stringify({ id: this.id, method, params, sessionId: this.session })}\0`);
    });
  }

  /** Opent url (standaard zonder internet), met `script` in de pagina voordat die begint. */
  static async start(url: string, script = "", exe = PLACES.find(existsSync), offline = true, flags: string[] = []): Promise<Chrome> {
    if (!exe) throw new Error("geen Chrome of Edge gevonden");
    const dir = mkdtempSync(join(tmpdir(), "direk-")), p = spawn(exe, ["--headless=new", "--remote-debugging-pipe", `--user-data-dir=${dir}`, "--no-first-run", ...flags, "--window-size=1400,900", "about:blank"],
      { stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"] }), c = new Chrome(p, dir);
    let tab: { type: string; targetId: string } | undefined;
    for (const end = Date.now() + 20000; !tab && Date.now() < end;) {      // op een drukke computer is het tabblad er nog niet meteen
      tab = (await c.cmd<{ targetInfos: { type: string; targetId: string }[] }>("Target.getTargets")).targetInfos.find((t) => t.type === "page");
      if (!tab) await new Promise((r) => setTimeout(r, 50));
    }
    if (!tab) throw new Error("de browser opent geen tabblad");
    c.session = (await c.cmd<{ sessionId: string }>("Target.attachToTarget", { targetId: tab.targetId, flatten: true })).sessionId;
    for (const d of ["Runtime", "Page", "Network"]) await c.cmd(`${d}.enable`);
    await c.cmd("Network.emulateNetworkConditions", { offline, latency: 0, downloadThroughput: 0, uploadThroughput: 0 });
    if (script) await c.cmd("Page.addScriptToEvaluateOnNewDocument", { source: script });
    await c.cmd("Page.navigate", { url });
    await c.until("window.direk");
    return c;
  }
  async js<T>(expression: string): Promise<T> {
    const r = await this.cmd<{ result: { value: T }; exceptionDetails?: { text: string; exception?: { description?: string } } }>("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
    return r.result.value;
  }
  /** Wacht tot de uitdrukking waar is; false na `ms`. Laadt de pagina net opnieuw, dan breekt de browser de vraag af: nog eens vragen. */
  async until(expression: string, ms = 5000): Promise<boolean> {
    const ask = () => this.js(`!!(${expression})`).catch((e: Error) => { if (e.message.includes("navigated or closed")) return false; throw e; });
    for (const end = Date.now() + ms; Date.now() < end; await new Promise((r) => setTimeout(r, 15))) if (await ask()) return true;
    return false;
  }
  async mouse(type: "Pressed" | "Moved" | "Released", x: number, y: number, more: object = {}) {
    await this.cmd("Input.dispatchMouseEvent", { type: `mouse${type}`, x, y, button: type === "Moved" ? "none" : "left", buttons: type === "Released" ? 0 : 1, clickCount: 1, ...more });
  }
  async key(key: string) { for (const type of ["keyDown", "keyUp"]) await this.cmd("Input.dispatchKeyEvent", { type, key }); }
  async shot(): Promise<Buffer> { return Buffer.from((await this.cmd<{ data: string }>("Page.captureScreenshot")).data, "base64"); }
  async stop() {
    const gone = new Promise((r) => this.p.once("exit", r));
    this.session = undefined;
    void this.cmd("Browser.close").catch(() => {});
    await Promise.race([gone, new Promise((r) => setTimeout(r, 3000))]);
    this.p.kill();
    try { rmSync(this.dir, { recursive: true, force: true, maxRetries: 5 }); } catch { /* Windows laat soms nog even een bestand vasthouden */ }
  }
}
