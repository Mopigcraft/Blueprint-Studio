// Blueprint Studio in the browser (1.1): the service worker of the page.
// 1. Threads that share memory (the program waits for the engine) need a page "isolated from other sites"
//    (COOP/COEP headers). GitHub Pages cannot send headers, so this worker adds them to every file of the site.
// 2. Icons: the page asks for api/icon/<name> as the desktop app serves them; here they are files that came with the page.
// 3. Cache API (1.4.1): versioned assets (?v=) and game icons stay in the browser's cache across visits.
const CACHE = "bp-studio-assets-v1";
const ICON_RE = /\/api\/icon\/([a-z0-9_-]+)$/;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", event => event.waitUntil(
  caches.keys().then(keys => Promise.all(keys.filter(k => k.startsWith("bp-studio-") && k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim())
));

function isolated(res) {
  if (!res || res.status === 0) return res;  // an opaque answer cannot be changed
  const headers = new Headers(res.headers);
  headers.set("Cross-Origin-Embedder-Policy", "require-corp");
  headers.set("Cross-Origin-Opener-Policy", "same-origin");
  headers.set("Cross-Origin-Resource-Policy", "same-origin");
  return new Response(res.body, { status: res.status, statusText: res.statusText, headers });
}

async function cachedOrFetch(target, cacheable) {
  if (!cacheable) {
    return isolated(await fetch(target));
  }
  const cache = await caches.open(CACHE);
  const hit = await cache.match(target);
  if (hit) return isolated(hit);
  const res = await fetch(target);
  if (res && res.ok) {
    // Drop older ?v= copies of the same file so storage does not grow over releases
    const u = new URL(target.url);
    if (u.searchParams.has("v")) {
      cache.keys().then(keys => keys.forEach(k => {
        const ku = new URL(k.url);
        if (ku.pathname === u.pathname && ku.search !== u.search) cache.delete(k);
      })).catch(() => {});
    }
    cache.put(target, res.clone()).catch(() => {});
  }
  return isolated(res);
}

self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.method !== "GET") return;
  if (req.cache === "only-if-cached" && req.mode !== "same-origin") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;  // other sites (the Python and HiGHS files) send their own headers
  const icon = url.pathname.match(ICON_RE);
  const target = icon ? new Request(new URL(`web/data/icons/${icon[1]}.png`, self.registration.scope)) : req;
  const cacheable = Boolean(icon) || url.searchParams.has("v") || url.pathname.includes("/web/data/icons/");
  event.respondWith(cachedOrFetch(target, cacheable).catch(() => new Response("", { status: 404 })));
});
