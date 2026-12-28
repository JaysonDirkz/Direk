/** De map voor een website: opent ook als de website weg is, werkt zichzelf bij, en laat andere pagina's met rust. In elke browser die er is.
 *  node pagesite.mjs map-van-build_web */
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { Chrome, browsers } from "./chrome";

let bad = 0, checks = 0;
async function one(dir: string, exe: string) {
  const who = exe.split("/").pop()!.replace(".exe", ""), TYPES: Record<string, string> = { html: "text/html", js: "text/javascript", svg: "image/svg+xml", webmanifest: "application/manifest+json" };
  const check = (what: string, ok: boolean, more: unknown = "") => { checks++; if (!ok) { bad++; console.log(`FOUT ${who}: ${what}`, more); } };
  let up = true, next = false;
  const server = createServer((q, r) => {
    if (!up) return void q.socket.destroy();
    const name = q.url!.split("?")[0].replace("/direk/", "") || "index.html";
    if (q.url === "/direk/anders.html") return void r.writeHead(200, { "content-type": "text/html" }).end("<title>iets anders</title>");
    try {
      let text = readFileSync(`${dir}/${name}`, "utf8");
      if (next) text = name === "sw.js" ? text.replace('"direk-', '"direk-nieuw') : name === "index.html" ? text.replace("<title>", '<meta name="proef" content="nieuw"><title>') : text;
      r.writeHead(200, { "content-type": TYPES[name.split(".").pop()!] }).end(text);
    } catch { r.writeHead(404).end(); }
  });
  await new Promise<void>((ok) => server.listen(0, "127.0.0.1", ok));
  const url = `http://localhost:${(server.address() as AddressInfo).port}/direk/`, b = await Chrome.start(url, "", exe, false), js = b.js.bind(b);
  const go = async (u: string) => { const { errorText } = await b.cmd<{ errorText?: string }>("Page.navigate", { url: u }); return errorText ?? ""; };
  try {
    check("de offline-kopie staat klaar", await b.until("navigator.serviceWorker.controller"));
    check("te installeren als app", !(await b.cmd<{ errors: unknown[] }>("Page.getAppManifest")).errors.length && !(await b.cmd<{ installabilityErrors: { errorId: string }[] }>("Page.getInstallabilityErrors")).installabilityErrors.filter((e) => e.errorId !== "in-incognito").length,
      JSON.stringify(await b.cmd("Page.getInstallabilityErrors")));
    await go(`${url}anders.html`);
    check("een andere pagina in dezelfde map blijft die pagina", await b.until("document.title === 'iets anders'"), await js("document.title"));
    up = false;
    server.closeAllConnections();
    for (const u of [url, `${url}index.html`, `${url}?patch=1`]) check(`opent zonder website: ${u.slice(url.length) || "/"}`, !(await go(u)) && (await b.until("window.direk")));
    check("en werkt", (await js<number>(`(direk.run(() => { direk.cv.newBox(50, 50); direk.cv.commitEdit("clip 0 1"); }), direk.cv.root.nodes.size)`)) === 1);
    await js("direk.openText('{\"format\":\"direk\",\"version\":6,\"nodes\":[],\"wires\":[]}', 'leeg.direk')");      // (anders vraagt hij of je weg wilt)
    up = next = true;
    await go(url);
    check("een nieuwe versie wordt gemeld", (await b.until("window.direk")) && (await b.until("document.getElementById('status').textContent.includes('nieuwe versie')", 10000)), await js("document.getElementById('status').textContent"));
    await go(url);
    check("en is er na verversen", (await b.until("window.direk")) && (await b.until("document.querySelector('meta[name=proef]')")));
    check("de oude kopie is weg", (await js<number>("caches.keys().then((k) => k.length)")) === 1);
    check("geen fouten in de pagina", !b.errors.length, b.errors);
  } finally { await b.stop(); server.closeAllConnections(); server.close(); }
}
const all = browsers();
Promise.all(all.map((exe) => one(process.argv[2], exe))).then(() => { console.log(bad ? `${bad} van ${checks} controles mislukt` : `${checks} controles goed (${all.map((e) => e.split("/").pop()).join(", ")})`); process.exit(bad ? 1 : 0); }, (e) => { console.log("FOUT", e.stack); process.exit(1); });
