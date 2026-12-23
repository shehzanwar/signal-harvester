// Private site: what "Your reading" says, worked out on the device from its own
// log. No screen code here; tested in test/yourReading.test.ts.
import { covers, matcher, normalise, type Follow } from "./follows.ts";
import { SECTIONS, type FollowInfo } from "./home.ts";
import type { ReadEntry, ReadLog } from "./readLog.ts";

export const WEEKS = 4;
/** Fewer stories read than this, and the page says there isn't much to show. */
export const LITTLE = 5;
export const MAX_SUGGESTIONS = 3;
/** A name read in this many stories, on two days or more, is read often. */
export const OFTEN = 3;
/** A follow is worth reviewing after this many stories, none opened, over this many days. */
export const IGNORED = 8;
export const IGNORED_DAYS = 14;

export type Suggestion =
  | { kind: "follow"; name: string; count: number }
  | { kind: "review"; id: string; label: string; total: number };

export interface Reading {
  total: number;
  /** This week first, each from its Monday in local time. */
  weeks: { start: Date; count: number }[];
  sections: { key: string; label: string; count: number }[];
  follows: { id: string; label: string; opened: number; total: number }[];
  suggestions: Suggestion[];
}

/** Monday 00:00 local, `back` weeks before the week that `now` is in. */
export function weekStart(now: number, back = 0): Date {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  // Moved by calendar days, so a clock change doesn't shift the boundary.
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7) - 7 * back);
  return d;
}

const TITLES = new Set(
  ("president vice prime minister senator sen representative rep governor gov secretary speaker chancellor " +
    "king queen prince princess pope sir dame dr mr mrs ms judge justice chief coach manager former").split(" "),
);
/** Too broad to be worth following. */
const BROAD_NAMES = new Set(
  ["us", "u s", "usa", "u s a", "united states", "america", "uk", "u k", "united kingdom", "britain", "england",
    "europe", "european union", "eu", "china", "russia", "ukraine", "india", "israel", "iran", "gaza", "canada",
    "mexico", "france", "germany", "japan", "washington", "london", "new york", "california", "texas",
    "congress", "senate", "house", "white house", "government", "supreme court", "reuters", "ap", "bbc"],
);

/** A name without its titles: "President Trump" is "Trump". */
function bare(name: string): string {
  const words = name.trim().split(/\s+/);
  while (words.length > 1 && TITLES.has(normalise(words[0]))) words.shift();
  return words.join(" ");
}

interface Name {
  name: string;
  stories: Set<string>;
  days: Set<string>;
}

/** The names in what was read, most often first, each person once where it can be told. */
function namesRead(entries: ReadEntry[]): Name[] {
  const found = new Map<string, Name>();
  for (const e of entries) {
    for (const raw of e.names ?? []) {
      const name = bare(raw);
      const key = normalise(name);
      if (!key) continue;
      const held = found.get(key) ?? { name, stories: new Set<string>(), days: new Set<string>() };
      held.stories.add(e.id);
      held.days.add(new Date(e.readAt!).toDateString());
      found.set(key, held);
    }
  }
  // A lone surname joins a full name only when exactly one full name has it.
  for (const [key, lone] of found) {
    if (key.includes(" ")) continue;
    const full = [...found].filter(([other]) => other.endsWith(` ${key}`));
    if (full.length !== 1) continue;
    for (const id of lone.stories) full[0][1].stories.add(id);
    for (const day of lone.days) full[0][1].days.add(day);
    found.delete(key);
  }
  return [...found.values()].sort((a, b) => b.stories.size - a.stories.size || a.name.localeCompare(b.name));
}

export interface Owner {
  follows: FollowInfo[];
  /** The owner's follows as they are matched; empty until they have loaded. */
  matched: (Follow & { active: boolean })[];
  mutedTags: string[];
}

export function yourReading(log: ReadLog, owner: Owner | null, now = Date.now()): Reading {
  const weeks = Array.from({ length: WEEKS }, (_, i) => ({ start: weekStart(now, i), count: 0 }));
  const from = weeks[WEEKS - 1].start.getTime();
  const read = log.entries.filter((e) => e.readAt !== undefined && e.readAt >= from);
  const bySection = new Map<string, number>();
  for (const e of read) {
    weeks.find((w) => e.readAt! >= w.start.getTime())!.count++;
    if (e.section) bySection.set(e.section, (bySection.get(e.section) ?? 0) + 1);
  }
  const sections = SECTIONS.flatMap((s) => {
    const count = bySection.get(s.key);
    return count ? [{ key: s.key, label: s.label, count }] : [];
  }).sort((a, b) => b.count - a.count);

  const opened = new Set(log.entries.filter((e) => e.openedAt !== undefined || e.readAt !== undefined).map((e) => e.id));
  const follows = (owner?.follows ?? []).flatMap((f) => {
    const had = (log.offered[f.id] ?? []).filter((o) => o.at >= from);
    if (!had.length) return [];
    const got = had.filter((o) => o.ids.some((id) => opened.has(id))).length;
    return [{ id: f.id, label: f.label, opened: got, total: had.length }];
  }).sort((a, b) => b.total - a.total || a.label.localeCompare(b.label));

  return { total: read.length, weeks, sections, follows, suggestions: suggest(read, follows, log, owner, now) };
}

/** At most three: a name to follow and a follow to review, turn about. */
function suggest(
  read: ReadEntry[], follows: Reading["follows"], log: ReadLog, owner: Owner | null, now: number,
): Suggestion[] {
  if (!owner?.matched.length) return [];
  const active = owner.matched.filter((f) => f.active);
  const match = matcher(active);
  const muted = new Set(owner.mutedTags.map(normalise));
  const names: Suggestion[] = namesRead(read)
    .filter((n) => n.stories.size >= OFTEN && n.days.size >= 2)
    .filter(({ name }) => {
      const key = normalise(name);
      return !BROAD_NAMES.has(key) && !muted.has(key)
        && !active.some((f) => covers(f, name))
        && !Object.keys(match(name, "", [])).length;
    })
    .map((n) => ({ kind: "follow", name: n.name, count: n.stories.size }));
  const longEnough = now - log.since >= IGNORED_DAYS * 86_400_000;
  const reviews: Suggestion[] = !longEnough ? [] : follows
    .filter((f) => !f.opened && f.total >= IGNORED)
    .map((f) => ({ kind: "review", id: f.id, label: f.label, total: f.total }));
  const out: Suggestion[] = [];
  for (let i = 0; i < Math.max(names.length, reviews.length); i++) {
    if (names[i]) out.push(names[i]);
    if (reviews[i]) out.push(reviews[i]);
  }
  return out.slice(0, MAX_SUGGESTIONS);
}
