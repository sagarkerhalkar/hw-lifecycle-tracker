// Service worker: lets phones, tablets and desktops install the app from the browser
// ("Add to Home screen" / "Install app") and shows a friendly page when the network drops.
const CACHE = "hwtrack-v2";
const SHELL = ["/static/style.css", "/static/icon-192.png", "/static/icon-512.png", "/offline"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).catch(() => {}).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.pathname.startsWith("/static/")) {
    // static files: cache first
    // static files: cache first; a request cut off by leaving the page (or a dropped network) never throws
    event.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res.ok) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {});
      }
      return res;
    }).catch(() => caches.match(req).then((again) => again || new Response("", { status: 504 })))));
    return;
  }
  if (req.mode === "navigate") {
    // pages: always live data, offline page if the server cannot be reached
    event.respondWith(fetch(req).catch(() => caches.match("/offline").then((page) => page || new Response(
      "You are offline. Please check the connection and try again.", { status: 503, headers: { "Content-Type": "text/plain" } }))));
  }
});
