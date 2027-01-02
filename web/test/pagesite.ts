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
    if (name === "los.html") {                         // zoals dist/Direk.html: zonder manifest
      const page = readFileSync(`${dir}/index.html`, "utf8").replace(/<link rel="manifest"[^>]*>/, "");
      return void r.writeHead(200, { "content-type": "text/html" }).end(page.replace(/name="website" content="[^"]*"/, `name="website" content="${q.url!.includes("adres") ? "https://voorbeeld.test/direk/" : ""}"`));
    }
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
    check("de offline-kopie staat klaar", await b.until("navigator.serviceWorker.controller", 20000));      // (een browser die net start op een drukke computer is traag)
    check("te installeren als app", !(await b.cmd<{ errors: unknown[] }>("Page.getAppManifest")).errors.length && !(await b.cmd<{ installabilityErrors: { errorId: string }[] }>("Page.getInstallabilityErrors")).installabilityErrors.filter((e) => e.errorId !== "in-incognito").length,
      JSON.stringify(await b.cmd("Page.getInstallabilityErrors")));
    // De installatieknop: eerst het echte bericht van de browser, daarna een nagemaakt bericht om de klik te volgen.
    const first = await js<boolean>("document.getElementById('update').hidden"), seen = "!document.getElementById('install').hidden", ask = "(() => { const e = new Event('beforeinstallprompt', { cancelable: true }); window.asked = 0; e.prompt = () => { window.asked++; return Promise.resolve(); }; dispatchEvent(e); return e.defaultPrevented; })()";
    check("de browser biedt installeren zelf aan", await b.until(seen, 10000));
    await js("addEventListener('beforeinstallprompt', (e) => { if (e.isTrusted) e.stopImmediatePropagation(); }, true)");      // (de browser kan het intussen nog eens zeggen)
    check("installeren kan: de knop is er", (await js<boolean>(ask)) && (await js<boolean>(seen)));
    await js("document.getElementById('install').click()");
    check("een klik stelt de vraag, een keer", (await js("window.asked")) === 1 && !(await js(seen)));
    await js(ask);
    // in een keer vragen: even later kan er al een andere melding staan (de pagina zoekt intussen naar poorten en zegt dan "not connected")
    check("geinstalleerd: de knop is weg, met een melding", await js<boolean>(`(dispatchEvent(new Event('appinstalled')), !(${seen}) && document.getElementById('status').textContent.includes("installed"))`));
    await go(`${url}los.html`);
    check("los bestand zonder adres: geen knop", (await b.until("window.direk")) && !(await js(seen)));
    await go(`${url}los.html?adres`);
    await js("window.open = (u) => { window.opened = u; }");
    check("los bestand met adres: een knop daarheen", (await b.until("window.direk")) && (await js<boolean>(seen)) && (await js("(document.getElementById('install').click(), window.opened)")) === "https://voorbeeld.test/direk/");
    await go(`${url}anders.html`);
    check("een andere pagina in dezelfde map blijft die pagina", await b.until("document.title === 'iets anders'"), await js("document.title"));
    up = false;
    server.closeAllConnections();
    for (const u of [url, `${url}index.html`, `${url}?patch=1`]) check(`opent zonder website: ${u.slice(url.length) || "/"}`, !(await go(u)) && (await b.until("window.direk")));
    const versie = `[...document.querySelectorAll("#instellingen label")].find((l) => l.textContent.startsWith("App")).querySelector(".versie span").textContent`;
    await js("document.getElementById('settings').click()");
    check("zonder website zegt het venster dat", await b.until(`${versie}.includes("cannot be reached")`, 20000), await js(versie));
    check("en werkt", (await js<number>(`(direk.run(() => { direk.cv.newBox(50, 50); direk.cv.commitEdit("clip 0 1"); }), direk.cv.root.nodes.size)`)) === 1);
    await js("direk.openText('{\"format\":\"direk\",\"version\":6,\"nodes\":[],\"wires\":[]}', 'leeg.direk')");      // (anders vraagt hij of je weg wilt)
    up = next = true;
    await go(url);
    check("zonder nieuwe versie geen knop daarvoor", (await b.until("window.direk")) && first);
    check("een nieuwe versie geeft een knop", await b.until("!document.getElementById('update').hidden", 20000));
    await js("document.getElementById('settings').click()");
    check("ook in het venster Daisy", (await b.until(`${versie}.includes("new version")`)) && (await js(`!document.querySelector("#instellingen .versie button").hidden`)), await js(versie));
    await js(`setTimeout(() => document.querySelector("#instellingen .versie button").click(), 0)`);
    check("en is er na verversen", (await b.until("window.direk")) && (await b.until("document.querySelector('meta[name=proef]') && window.direk", 20000)));
    await js("document.getElementById('settings').click()");
    check("daarna is de app de nieuwste", (await b.until(`${versie} === "the latest"`, 20000)) && (await js(`document.querySelector("#instellingen .versie button").hidden`)), await js(versie));
    check("de oude kopie is weg", (await js<number>("caches.keys().then((k) => k.length)")) === 1);
    check("geen fouten in de pagina", !b.errors.length, b.errors);
  } finally { await b.stop(); server.closeAllConnections(); server.close(); }
}
const all = browsers();
all.reduce((before, exe) => before.then(() => one(process.argv[2], exe)), Promise.resolve()).then(() => { console.log(bad ? `${bad} van ${checks} controles mislukt` : `${checks} controles goed (${all.map((e) => e.split("/").pop()).join(", ")})`); process.exit(bad ? 1 : 0); }, (e) => { console.log("FOUT", e.stack); process.exit(1); });
