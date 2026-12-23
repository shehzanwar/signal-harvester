// Private site: the stories the owner spent time on, for "Because you read" in For
// you. Kept in this browser only and never sent. Tested in test/related.test.ts.

export interface ReadEntry {
  id: string;
  title: string;
  /** When it was last spent time on, in milliseconds. */
  at: number;
  /** Here only because it was saved: unsaving takes it off again. */
  saveOnly?: boolean;
}

export const READ_DAYS = 7;
export const READ_MAX = 50;

const KEY = "signal-read-list";

/** The entries that still count, newest first. */
export function current(list: ReadEntry[], now: number): ReadEntry[] {
  return list
    .filter((e) => now - e.at < READ_DAYS * 86_400_000)
    .sort((a, b) => b.at - a.at)
    .slice(0, READ_MAX);
}

export function withEntry(list: ReadEntry[], entry: ReadEntry): ReadEntry[] {
  const held = list.find((e) => e.id === entry.id);
  // Saving a story already read leaves it on the list when it is unsaved.
  const saveOnly = entry.saveOnly && (!held || held.saveOnly);
  const next = { id: entry.id, title: entry.title, at: entry.at, ...(saveOnly && { saveOnly }) };
  return current([next, ...list.filter((e) => e.id !== entry.id)], entry.at);
}

let removals = 0;
const listeners = new Set<() => void>();

/** Told when something is taken off, so For you drops it at once. */
export function onRemoved(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
export const removalCount = (): number => removals;

function write(list: ReadEntry[]): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(list));
  } catch {
    /* storage disabled */
  }
}

export function loadReadList(now = Date.now()): ReadEntry[] {
  try {
    const list = JSON.parse(localStorage.getItem(KEY) ?? "[]") as unknown;
    if (!Array.isArray(list)) return [];
    return current(
      list.filter((e): e is ReadEntry =>
        !!e && typeof e.id === "string" && typeof e.title === "string" && typeof e.at === "number"),
      now,
    );
  } catch {
    return [];
  }
}

export function noteRead(article: { id: string; title: string }, how: "read" | "save" = "read"): void {
  write(withEntry(loadReadList(), {
    id: article.id, title: article.title, at: Date.now(), ...(how === "save" && { saveOnly: true }),
  }));
}

function removed(): void {
  removals++;
  listeners.forEach((l) => l());
}

/** Takes a story off the list. Returns what puts it back, for an Undo. */
export function forgetRead(id: string, { saveOnly = false } = {}): () => void {
  const list = loadReadList();
  const held = list.find((e) => e.id === id && (!saveOnly || e.saveOnly));
  if (!held) return () => undefined;
  write(list.filter((e) => e !== held));
  removed();
  return () => {
    write(withEntry(loadReadList(), held));
    removed();
  };
}

export function clearReadList(): void {
  try {
    localStorage.removeItem(KEY);
  } catch {
    /* storage disabled */
  }
  removed();
}
