// When did the owner last look? "New" marks and counts are measured from there.
// A visit ends after 30 minutes away, so switching apps for a moment keeps it.

export const AWAY_MS = 30 * 60_000;
const KEY = "signal-visit";

export interface Visit {
  /** The end of the visit before this one: anything that arrived later is new. */
  since: string | null;
  /** The last time the app was on screen. */
  seen: string;
}

export function nextVisit(stored: Visit | null, now: Date): Visit {
  const seen = now.toISOString();
  if (!stored) return { since: null, seen };
  const away = now.getTime() - Date.parse(stored.seen);
  return { since: away > AWAY_MS ? stored.seen : stored.since, seen };
}

/** Read, move on to `now`, and store. */
export function touchVisit(now = new Date()): Visit {
  let stored: Visit | null = null;
  try {
    stored = JSON.parse(localStorage.getItem(KEY) ?? "null") as Visit | null;
    // The app before this one kept only the time of the last page load.
    const old = localStorage.getItem("signal-last-visit");
    if (!stored && old) stored = { since: null, seen: new Date(old.replace(/"/g, "")).toISOString() };
  } catch {
    stored = null;
  }
  const visit = nextVisit(stored, now);
  try {
    localStorage.setItem(KEY, JSON.stringify(visit));
  } catch {
    /* storage disabled */
  }
  return visit;
}
