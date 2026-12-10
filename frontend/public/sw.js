// Signal Harvester service worker — network-first with cache fallback so the
// last-loaded snapshot (app shell + data JSON) is readable offline.
// v2 drops the old single-file article export from phones that cached it.
const CACHE = "signal-harvester-v2";

// Set only by the private reader: where to send the phone when the PC is off.
const FALLBACK = new URL(self.location.href).searchParams.get("fallback");
const NAV_TIMEOUT_MS = 6000;

function fallbackPage() {
  const url = new URL(FALLBACK).href.replace(/"/g, "%22");
  const html = `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="3;url=${url}">
<title>PC unreachable</title>
<body style="background:#0a0a0a;color:#e5e5e5;font-family:system-ui;padding:2rem 1rem">
<p>Your PC can't be reached. Opening the public demo…</p>
<p><a style="color:#93c5fd" href="${url}">Open it now</a> · <a style="color:#93c5fd" href="">Try again</a></p>`;
  return new Response(html, { headers: { "Content-Type": "text/html; charset=utf-8" } });
}

// Private reader page loads: network, or the demo. A cached shell would only
// show an empty app, and a 502 means the PC is on but the dashboard is not.
async function navigateOrFallBack(req) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), NAV_TIMEOUT_MS);
  try {
    const res = await fetch(req, { signal: abort.signal });
    return res.status >= 502 ? fallbackPage() : res;
  } catch {
    return fallbackPage();
  } finally {
    clearTimeout(timer);
  }
}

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

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (FALLBACK) {
    if (url.pathname.startsWith("/api/")) return; // no article text in the cache
    if (req.mode === "navigate") {
      event.respondWith(navigateOrFallBack(req));
      return;
    }
  }

  event.respondWith(
    (async () => {
      try {
        const res = await fetch(req);
        // Cache a copy of successful same-origin responses for offline use.
        if (res && res.status === 200) {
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
