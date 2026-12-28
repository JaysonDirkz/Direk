// De offline-kopie van de editor op een website. tools/build_web.py vult de versie in: verandert de pagina, dan verandert dit bestand, en haalt de
// browser alles opnieuw op. Alleen de eigen bestanden komen hierlangs; andere pagina's in dezelfde map blijven gewoon van de website komen.
const CACHE = "direk-/*VERSION*/", FILES = ["index.html", "manifest.webmanifest", "icon.svg"], at = (f) => new URL(f, registration.scope).href;
self.addEventListener("install", (e) => e.waitUntil((async () => {
  await (await caches.open(CACHE)).addAll(FILES.map((f) => new Request(at(f), { cache: "reload" })));
  await self.skipWaiting();
})()));
self.addEventListener("activate", (e) => e.waitUntil((async () => {
  for (const k of await caches.keys()) if (k.startsWith("direk-") && k !== CACHE) await caches.delete(k);
  await clients.claim();
})()));
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url), url = u.origin + u.pathname, file = url === registration.scope ? at("index.html") : url;
  if (e.request.method !== "GET" || !FILES.some((f) => at(f) === file)) return;
  e.respondWith((async () => (await (await caches.open(CACHE)).match(file)) ?? fetch(e.request))());
});
