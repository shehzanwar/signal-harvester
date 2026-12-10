import { IS_STATIC_MODE, api } from "./api/client";

// Installability and offline reading. The private reader also tells the worker
// where to go when the PC is off.
async function scriptUrl(): Promise<string> {
  const url = `${import.meta.env.BASE_URL}sw.js`;
  if (IS_STATIC_MODE) return url;
  const demo = (await api.profile()).public_demo_url;
  return demo?.startsWith("https://") ? `${url}?fallback=${encodeURIComponent(demo)}` : url;
}

export function registerServiceWorker(): void {
  if (!("serviceWorker" in navigator)) return;
  window.addEventListener("load", () => {
    scriptUrl()
      .then((url) => navigator.serviceWorker.register(url))
      .catch(() => {
        /* best-effort: the app works without it */
      });
  });
}
