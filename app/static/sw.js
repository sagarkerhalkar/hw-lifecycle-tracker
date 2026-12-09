// Service worker: lets phones, tablets and desktops install the app from the browser
// ("Add to Home screen" / "Install app") and shows a friendly page when the network drops.
const CACHE = "hwtrack-v7";
const SHELL = ["/static/style.css?v=1.6.1", "/static/icon-192.png", "/static/icon-512.png", "/offline"];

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
    // Static files are never intercepted: the browser's own cache serves them, and Firefox logged an error
  // whenever a page change cut an intercepted request off (seen in CI). Only page loads fall back offline.
  // Firefox can mark its tab-icon load as a navigation: only real pages of this site are handled here.
  if (new URL(req.url).pathname.startsWith("/static/") || (req.destination && req.destination !== "document")) return;
  if (req.mode === "navigate") {
    // pages: always live data, offline page if the server cannot be reached
    event.respondWith(fetch(req).catch(() => caches.match("/offline").then((page) => page || new Response(
      "You are offline. Please check the connection and try again.", { status: 503, headers: { "Content-Type": "text/plain" } }))));
  }
});
