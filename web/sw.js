// Blueprint Studio in the browser (1.1): the service worker of the page.
// 1. Threads that share memory (the program waits for the engine) need a page "isolated from other sites"
//    (COOP/COEP headers). GitHub Pages cannot send headers, so this worker adds them to every file of the site.
// 2. Icons: the page asks for api/icon/<name> as the desktop app serves them; here they are files that came with the page.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));

function isolated(res) {
  if (!res || res.status === 0) return res;  // an opaque answer cannot be changed
  const headers = new Headers(res.headers);
  headers.set("Cross-Origin-Embedder-Policy", "require-corp");
  headers.set("Cross-Origin-Opener-Policy", "same-origin");
  headers.set("Cross-Origin-Resource-Policy", "same-origin");
  return new Response(res.body, { status: res.status, statusText: res.statusText, headers });
}

self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.cache === "only-if-cached" && req.mode !== "same-origin") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;  // other sites (the Python and HiGHS files) send their own headers
  const icon = url.pathname.match(/\/api\/icon\/([^/]+)$/);
  const target = icon ? new Request(new URL(`web/data/icons/${icon[1]}.png`, self.registration.scope)) : req;
  event.respondWith(fetch(target).then(isolated).catch(() => new Response("", { status: 404 })));
});
