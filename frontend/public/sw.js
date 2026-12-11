// Signal Harvester service worker — network-first with cache fallback so the
// last-loaded snapshot (app shell + data JSON) is readable offline.
const CACHE = "signal-harvester-v4";

self.addEventListener("install", () => self.skipWaiting());

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)));
      await self.clients.claim();
    })(),
  );
});

// Only a real answer is kept. Behind a login, a redirect or a sign-in page must
// never replace the app or its data in the cache.
function cacheable(url, res) {
  if (!res || res.status !== 200 || res.redirected || res.type !== "basic") return false;
  if (!url.pathname.includes("/data/")) return true;
  return (res.headers.get("content-type") || "").includes("json");
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  // The API is live data, and /cdn-cgi/ is the login itself.
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/cdn-cgi/")) return;

  event.respondWith(
    (async () => {
      try {
        const res = await fetch(req);
        if (cacheable(url, res)) {
          const cache = await caches.open(CACHE);
          cache.put(req, res.clone());
        }
        return res;
      } catch {
        const cached = await caches.match(req);
        if (cached) return cached;
        // Offline navigation: fall back to the cached app shell.
        if (req.mode === "navigate") {
          const shell = await caches.match(self.registration.scope);
          if (shell) return shell;
        }
        throw new Error("offline and uncached");
      }
    })(),
  );
});
