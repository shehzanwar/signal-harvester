// Private site: the one record of what the owner opened and read, for "Because you
// read" and "Your reading". Kept in this browser only and never sent. Kept 90 days.
// Tested in test/readLog.test.ts and test/related.test.ts.
import { follower, SECTIONS, type PhoneFollows } from "./home.ts";
import type { Article } from "../types";

export interface ReadEntry {
  id: string;
  title: string;
  /** The last thing done with it, in milliseconds: what the 90 days count from. */
  at: number;
  outlet?: string;
  section?: string;
  /** Follow ids it names. */
  follows?: string[];
  /** People, teams and places it names. */
  names?: string[];
  /** When it was first opened, and first read. A bulk "mark read" sets neither. */
  openedAt?: number;
  readAt?: number;
  /** When time was last spent on it or it was saved: "Because you read" goes by this. */
  spentAt?: number;
  /** On the "Because you read" list only because it was saved: unsaving takes it off. */
  saveOnly?: boolean;
}

/** One event a follow had a story about, whether or not it was opened. */
export interface Offered {
  ids: string[];
  /** When it first reached the app. */
  at: number;
}

export interface ReadLog {
  /** When the log began on this device. */
  since: number;
  entries: ReadEntry[];
  /** {follow id: the events that named it}, to compare with what was opened. */
  offered: Record<string, Offered[]>;
}

export const KEEP_DAYS = 90;
export const READ_DAYS = 7;
export const READ_MAX = 50;
const MAX_NAMES = 12;
const DAY = 86_400_000;

const KEY = "signal-read-log";
/** Before the log: only what "Because you read" needed. */
const OLD_KEY = "signal-read-list";

const num = (v: unknown): number | undefined => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
const text = (v: unknown): string | undefined => (typeof v === "string" && v ? v : undefined);
const texts = (v: unknown): string[] | undefined =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === "string" && !!x) : undefined;

/** A stored entry made safe to use, or nothing when it isn't one. */
function parseEntry(v: unknown): ReadEntry[] {
  if (!v || typeof v !== "object") return [];
  const e = v as Record<string, unknown>;
  const [id, at] = [text(e.id), num(e.at)];
  if (!id || at === undefined || typeof e.title !== "string") return [];
  const out: ReadEntry = { id, title: e.title, at };
  const [outlet, section, follows, names] = [text(e.outlet), text(e.section), texts(e.follows), texts(e.names)];
  if (outlet) out.outlet = outlet;
  if (section) out.section = section;
  if (follows?.length) out.follows = follows;
  if (names?.length) out.names = names;
  for (const key of ["openedAt", "readAt", "spentAt"] as const) {
    const when = num(e[key]);
    if (when !== undefined) out[key] = when;
  }
  if (e.saveOnly === true) out.saveOnly = true;
  return [out];
}

function parseOffered(v: unknown): ReadLog["offered"] {
  const out: ReadLog["offered"] = {};
  if (!v || typeof v !== "object" || Array.isArray(v)) return out;
  for (const [follow, list] of Object.entries(v)) {
    if (!Array.isArray(list)) continue;
    out[follow] = list.flatMap((o: unknown) => {
      const item = (o ?? {}) as Record<string, unknown>;
      const [ids, at] = [texts(item.ids), num(item.at)];
      return ids?.length && at !== undefined ? [{ ids, at }] : [];
    });
  }
  return out;
}

function trimmed(log: ReadLog, now: number): ReadLog {
  const kept = (at: number) => now - at < KEEP_DAYS * DAY;
  const offered: ReadLog["offered"] = {};
  for (const [follow, list] of Object.entries(log.offered)) {
    const left = list.filter((o) => kept(o.at));
    if (left.length) offered[follow] = left;
  }
  return { since: log.since, entries: log.entries.filter((e) => kept(e.at)), offered };
}

/** What an earlier version kept, with its own dates and nothing made up. */
function carried(raw: string | null): ReadEntry[] {
  const list = JSON.parse(raw ?? "[]") as unknown;
  if (!Array.isArray(list)) return [];
  return list.flatMap(parseEntry).map(({ id, title, at, saveOnly }) => ({
    id, title, at, spentAt: at,
    // A story only saved was not opened or read.
    ...(saveOnly ? { saveOnly } : { openedAt: at, readAt: at }),
  }));
}

/** True once stored. Storage may be full or blocked. */
function write(log: ReadLog): boolean {
  try {
    localStorage.setItem(KEY, JSON.stringify(log));
    return true;
  } catch {
    return false;
  }
}

export function loadLog(now = Date.now()): ReadLog {
  const empty: ReadLog = { since: now, entries: [], offered: {} };
  try {
    const raw = localStorage.getItem(KEY);
    if (raw !== null) {
      const data = JSON.parse(raw) as Record<string, unknown> | null;
      if (!data || !Array.isArray(data.entries)) return empty;
      return trimmed({
        since: num(data.since) ?? now,
        entries: data.entries.flatMap(parseEntry),
        offered: parseOffered(data.offered),
      }, now);
    }
    const old = localStorage.getItem(OLD_KEY);
    if (old === null) return empty;
    const log = trimmed({ ...empty, entries: carried(old) }, now);
    // The old list is dropped only once the new one is safely stored.
    if (write(log)) localStorage.removeItem(OLD_KEY);
    return log;
  } catch {
    return empty;
  }
}

// ── "Because you read" ───────────────────────────────────────────────────────

/** The stories time was spent on in the last week, newest first. */
export function loadReadList(now = Date.now()): ReadEntry[] {
  return loadLog(now).entries
    .filter((e) => e.spentAt !== undefined && now - e.spentAt < READ_DAYS * DAY)
    .sort((a, b) => b.spentAt! - a.spentAt!)
    .slice(0, READ_MAX);
}

let removals = 0;
const listeners = new Set<() => void>();

/** Told when something is taken off, so For you drops it at once. */
export function onRemoved(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
export const removalCount = (): number => removals;

function removed(): void {
  removals++;
  listeners.forEach((l) => l());
}

// ── writing ──────────────────────────────────────────────────────────────────

type Seen = Pick<Article, "id" | "title"> & Partial<Article>;

const sectionKey = (category?: string): string => SECTIONS.find((s) => s.key === category)?.key ?? "world";

/** What an article says about itself. */
function about(a: Seen): Partial<ReadEntry> {
  return {
    ...(a.feed_name && { outlet: a.feed_name, section: sectionKey(a.category) }),
    ...(a.follows?.length && { follows: a.follows }),
    ...(a.entities?.length && { names: a.entities.slice(0, MAX_NAMES) }),
  };
}

function change(article: Seen, how: (held: ReadEntry, now: number) => ReadEntry): void {
  const now = Date.now();
  const log = loadLog(now);
  const held = log.entries.find((e) => e.id === article.id) ?? { id: article.id, title: article.title, at: now };
  const next = how({ ...held, ...about(article), title: article.title, at: now }, now);
  write({ ...log, entries: [next, ...log.entries.filter((e) => e.id !== article.id)] });
}

/** The story's page was shown. */
export function noteOpened(article: Seen): void {
  change(article, (e, now) => ({ ...e, openedAt: e.openedAt ?? now }));
}

/** It was left after long enough to count as read. */
export function noteFinished(article: Seen): void {
  change(article, (e, now) => ({ ...e, openedAt: e.openedAt ?? now, readAt: e.readAt ?? now }));
}

/** Time was spent on it, or it was saved: it counts for "Because you read". */
export function noteRead(article: Seen, how: "read" | "save" = "read"): void {
  change(article, (e, now) => {
    if (how === "read") {
      const next = { ...e, openedAt: e.openedAt ?? now, readAt: e.readAt ?? now, spentAt: now };
      delete next.saveOnly;
      return next;
    }
    // Saving a story already read leaves it on the list when it is unsaved.
    return { ...e, spentAt: now, ...((e.spentAt === undefined || e.saveOnly) && { saveOnly: true }) };
  });
}

/**
 * Takes a story off "Because you read". That it was read stays counted. Returns
 * what puts it back, for an Undo.
 */
export function forgetRead(id: string, { saveOnly = false } = {}): () => void {
  const log = loadLog();
  const held = log.entries.find((e) => e.id === id && e.spentAt !== undefined && (!saveOnly || e.saveOnly));
  if (!held) return () => undefined;
  const bare: ReadEntry = { ...held };
  delete bare.spentAt;
  delete bare.saveOnly;
  const stays = bare.openedAt !== undefined || bare.readAt !== undefined;
  write({ ...log, entries: log.entries.flatMap((e) => (e === held ? (stays ? [bare] : []) : [e])) });
  removed();
  return () => {
    const now = loadLog();
    const current = now.entries.find((e) => e.id === id);
    const back = { ...held, ...current, spentAt: held.spentAt, ...(held.saveOnly && { saveOnly: true }) };
    write({ ...now, entries: [back, ...now.entries.filter((e) => e.id !== id)] });
    removed();
  };
}

/** Everything, for "Reset learning". */
export function clearReadList(): void {
  try {
    localStorage.removeItem(KEY);
    localStorage.removeItem(OLD_KEY);
  } catch {
    /* storage disabled */
  }
  removed();
}

// ── kept up with the stories on the device ───────────────────────────────────

const midnight = (at: number): number => new Date(at).setHours(0, 0, 0, 0);

/**
 * Called as the week's stories arrive: notes what each follow had, from the day the
 * log began, and fills in what an entry didn't know about its story.
 */
export function syncLog(
  week: Article[],
  personal: PhoneFollows,
  find: (id: string) => Article | undefined,
  now = Date.now(),
): void {
  const log = loadLog(now);
  const named = follower(personal);
  const from = midnight(log.since);
  const offered = { ...log.offered };
  for (const a of week) {
    const at = Date.parse(a.fetched_at) || 0;
    if (at < from || now - at >= KEEP_DAYS * DAY) continue;
    // Reports of one event count once.
    const event = a.cluster_id || a.id;
    for (const follow of named(a)) {
      const list = offered[follow] ?? [];
      const held = list.find((o) => o.ids.includes(a.id) || o.ids.includes(event));
      const ids = [...new Set([...(held?.ids ?? []), event, a.id])];
      if (held && ids.length === held.ids.length) continue;
      const next = { ids, at: held?.at ?? at };
      offered[follow] = held ? list.map((o) => (o === held ? next : o)) : [...list, next];
    }
  }
  const entries = log.entries.map((e) => {
    const a = find(e.id);
    if (!a) return e;
    const follows = named(a);
    return { ...e, ...about(a), ...(follows.length && { follows }) };
  });
  write({ since: log.since, entries, offered });
}
