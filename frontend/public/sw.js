// Signal Harvester service worker: the offline edition.
//
// Two kinds of saved files, each replaced whole, never mixed:
//   app-<build>      the app itself, saved when this version installs. A new
//                    version deletes the old one when it takes over.
//   edition-<id>     one complete morning's data, saved by the page (lib/edition.ts).
//                    The cache called "pointer" says which one the app reads.
//
// The app and the edition open from the phone at once, with no wait for the
// network. Anything else goes to the network and is not kept, so the phone
// never holds more than the newest edition. A login page, a redirect or any
// other answer that is not the real file is never kept.
//
// /*BUILD*/ and /*SHELL*/ are filled in by the build (vite.config.ts).
const BUILD = /*BUILD*/ "dev";
const SHELL = /*SHELL*/ [];

const APP = `app-${BUILD}`;
const SCOPE = self.registration.scope;
const POINTER = `${SCOPE}__active`;

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      if (SHELL.length) {
        const cache = await caches.open(APP);
        // Everything or nothing: a failed install leaves the last version in charge.
        await Promise.all(
          SHELL.map(async (file) => {
            // Cloudflare Pages answers /index.html with a redirect to /, so the app's page
            // is fetched, and saved, as the folder address, which is what a phone opens.
            const url = file === "index.html" ? SCOPE : new URL(file, SCOPE).href;
            const res = await fetch(url, { cache: "reload", redirect: "manual" });
            if (!real(res)) throw new Error(`Could not save ${file}`);
            await cache.put(url, res);
          }),
        );
      }
      await self.skipWaiting();
    })(),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      // Old app files go; editions and the pointer stay.
      await Promise.all(
        keys
          .filter((k) => k !== APP && k !== "pointer" && !k.startsWith("edition-"))
          .map((k) => caches.delete(k)),
      );
      await self.clients.claim();
    })(),
  );
});

// A real answer: not a redirect to a login, not an error, not another site's.
function real(res) {
  return !!res && res.status === 200 && !res.redirected && res.type === "basic";
}

async function activeEdition() {
  try {
    const pointer = await caches.open("pointer");
    const hit = await pointer.match(POINTER);
    return hit ? await hit.text() : "";
  } catch {
    return "";
  }
}

async function fromEdition(url) {
  const id = await activeEdition();
  if (!id) return undefined;
  const cache = await caches.open(`edition-${id}`);
  return cache.match(url.origin + url.pathname);
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  // The API is live data, /cdn-cgi/ is the login itself, and reset.html must
  // work even when everything else is broken.
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/cdn-cgi/")) return;
  if (url.pathname.endsWith("/reset.html") || url.pathname.endsWith("/sw.js")) return;

  if (url.pathname.includes("/data/")) {
    // ?net= is the page asking the network on purpose (checking for a new edition).
    if (url.searchParams.has("net")) return;
    event.respondWith(
      (async () => {
        const saved = await fromEdition(url);
        return saved || fetch(req);
      })(),
    );
    return;
  }

  event.respondWith(
    (async () => {
      const cache = await caches.open(APP);
      const hit = await cache.match(req.mode === "navigate" ? SCOPE : req, { ignoreSearch: true });
      if (hit) return hit;
      const res = await fetch(req);
      if (!real(res) || !SHELL.length) return res;
      const html = (res.headers.get("content-type") || "").includes("text/html");
      if (req.mode === "navigate") {
        // The saved copy was lost (a phone short of space clears them): save the app's own
        // page again, but never a page that is not the app.
        if (html && (await res.clone().text()).includes('id="root"')) cache.put(SCOPE, res.clone());
      } else if (!html) {
        cache.put(req, res.clone());
      }
      return res;
    })(),
  );
});
