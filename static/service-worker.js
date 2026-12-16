const CACHE = "budgetbee-shell-v1";
const OFFLINE_URL = "/static/offline.html";

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll([
      OFFLINE_URL,
      "/static/css/style.css",
      "/static/css/cashly-widget.css",
      "/static/js/app-ui.js",
      "/static/js/cashly-widget.js",
    ])),
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))),
    ),
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET" || request.url.includes("/media/")) {
    return;
  }

  event.respondWith(
    fetch(request).catch(async () => {
      const cached = await caches.match(request);
      if (cached) {
        return cached;
      }
      if (request.mode === "navigate") {
        return caches.match(OFFLINE_URL);
      }
      return Response.error();
    }),
  );
});
