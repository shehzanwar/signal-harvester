// Private site only: Cloudflare Access sits in front of every request. When the
// login expires, a fetch gets a redirect to the login page instead of data.

export const IS_PRIVATE = import.meta.env.VITE_PRIVATE === "true";

const EVENT = "signal:session-expired";
let expired = false;

export function markSessionExpired(): void {
  expired = true;
  window.dispatchEvent(new Event(EVENT));
}

export function sessionExpired(): boolean {
  return expired;
}

export function onSessionExpired(listener: () => void): () => void {
  window.addEventListener(EVENT, listener);
  return () => window.removeEventListener(EVENT, listener);
}

/**
 * fetch that notices an expired login. Redirects are not followed, so the login
 * page is never mistaken for data (or cached as it).
 */
export async function privateFetch(url: string, init?: RequestInit): Promise<Response> {
  const res = await fetch(url, { ...init, redirect: "manual" });
  const html = res.headers.get("content-type")?.includes("text/html");
  if (res.type === "opaqueredirect" || res.status === 401 || res.status === 403 || (res.ok && html)) {
    markSessionExpired();
    throw new Error("Signed out");
  }
  return res;
}
