// Followed stories: one line a day about a subject. The same rule as
// harvester/stories.py, so the phone and the PC pick the same lines; both are
// tested against tests/fixtures/story_cases.json. Change them together.
//
// A followed story is not a follow: it changes no story's score.
import { matcher, normalise, type Follow } from "./follows.ts";
import type { Article } from "../types";

export const MAX_STORIES = 20;
export const MAX_NAMES = 3;
const MAX_PER_DAY = 8;
/** Days with nothing new before a story is quiet. */
export const QUIET_DAYS = 10;
/** The day a story belongs to is the owner's day, on the PC and the phone alike. */
const ZONE = "America/Los_Angeles";
const TIER_ORDER: Record<string, number> = { T1: 0, T2: 1, T3: 2 };

export interface StoryDef {
  id: string;
  name: string;
  also: string[];
  /** A second name the story must also mention: any one of these. */
  needs: string[];
  only: string[];
  since: string;
}

export interface StoryItem {
  id: string;
  day: string;
  title: string;
  url: string;
  outlet: string;
  published: string;
  tier: string;
  cluster: string;
  outlets: string[];
  summary: string;
  tags: string[];
  category: string;
  /** The headline names the subject. */
  named?: boolean;
  /** A briefing's "What happened" sentence, once there are briefings. */
  what?: string;
}

export interface Day {
  day: string;
  line: StoryItem;
  others: StoryItem[];
}

const names = (value: unknown, shortest: number): string[] =>
  Array.isArray(value)
    ? [...new Set(value.filter((v): v is string => typeof v === "string").map(normalise)
        .filter((n) => n.length >= shortest))].slice(0, MAX_NAMES)
    : [];

/** {"id"?, "name", "also"?, "needs"?, "only"?}. Null when damaged or too short. */
export function storyFromTap(value: string, createdAt: string): StoryDef | null {
  try {
    const data = JSON.parse(value) as Record<string, unknown>;
    const name = (data.name as string).trim();
    const id = data.id || normalise(name).replace(/ /g, "-");
    const only = Array.isArray(data.only) ? data.only : [];
    if (normalise(name).length < 3 || typeof id !== "string") return null;
    return {
      id, name, also: names(data.also, 3), needs: names(data.needs, 2),
      only: only.filter((s): s is string => typeof s === "string" && !!s), since: createdAt,
    };
  } catch {
    return null;
  }
}

export function ruleOf(story: StoryDef): Follow {
  const all = [story.name, ...story.also];
  const second = story.needs.length > 0;
  return {
    id: story.id, label: story.name, kind: "other", only: story.only, needs: story.needs,
    names: second ? [] : all, guarded: second ? all : [],
  };
}

// ── picking the lines ────────────────────────────────────────────────────────

const dayFormat = new Intl.DateTimeFormat("en-CA", { timeZone: ZONE, year: "numeric", month: "2-digit", day: "2-digit" });

/** The day it happened: when it was published, unless that is missing or in the future. */
export function dayOf(published?: string | null, fetched?: string | null): string {
  let made = Date.parse(published ?? "");
  const got = Date.parse(fetched ?? "");
  if (Number.isNaN(made) || made > got + 86_400_000) made = got;
  return Number.isNaN(made) ? "" : dayFormat.format(made);
}

export function itemOf(a: Article): StoryItem {
  return {
    id: a.id,
    day: dayOf(a.published_at, a.fetched_at),
    title: a.title,
    url: a.url,
    outlet: a.feed_name,
    published: a.published_at || a.fetched_at,
    tier: a.tier,
    cluster: a.cluster_id || a.id,
    outlets: [...new Set([a.feed_name, ...(a.cluster_sources ?? [])].filter(Boolean))].sort(),
    summary: a.enrich_summary ?? "",
    tags: a.tags ?? [],
    category: a.category ?? "",
  };
}

/** Best first: named in the headline, then outlets, then tier, then the earliest. */
function compare(a: StoryItem, b: StoryItem): number {
  return (
    Number(!a.named) - Number(!b.named) ||
    b.outlets.length - a.outlets.length ||
    (TIER_ORDER[a.tier] ?? 3) - (TIER_ORDER[b.tier] ?? 3) ||
    (Date.parse(a.published) || 0) - (Date.parse(b.published) || 0) ||
    (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)
  );
}

/** One item per event, best first, with every outlet that carried it. */
function events(items: StoryItem[]): StoryItem[] {
  const held = new Map<string, StoryItem>();
  for (const item of [...items].sort(compare)) {
    const first = held.get(item.cluster);
    if (first) first.outlets = [...new Set([...first.outlets, ...item.outlets])].sort();
    else held.set(item.cluster, { ...item });
  }
  return [...held.values()].sort(compare);
}

/** The items that match the story's names, up to 8 events a day, newest day first. */
export function pick(story: StoryDef, items: Iterable<StoryItem>): StoryItem[] {
  const match = matcher([ruleOf(story)]);
  const days = new Map<string, StoryItem[]>();
  for (const item of items) {
    const found = match(item.title, item.summary, item.tags, item.category || undefined);
    if (!(story.id in found) || !item.day || item.tier === "NOISE") continue;
    const list = days.get(item.day) ?? [];
    list.push({ ...item, named: found[story.id] === "title" });
    days.set(item.day, list);
  }
  return [...days.keys()].sort().reverse().flatMap((d) => events(days.get(d)!).slice(0, MAX_PER_DAY));
}

/** The days that have a line, newest first: a day nothing names in a headline isn't shown. */
export function lines(items: StoryItem[]): Day[] {
  const days = new Map<string, StoryItem[]>();
  for (const item of items) {
    const list = days.get(item.day);
    if (list) list.push(item);
    else days.set(item.day, [item]);
  }
  return [...days].filter(([, found]) => found[0].named)
    .map(([day, [line, ...others]]) => ({ day, line, others }));
}

/** What the PC kept, brought up to date with the stories on this phone. */
export function merge(story: StoryDef, kept: StoryItem[], current: StoryItem[]): StoryItem[] {
  const byId = new Map(kept.map((i) => [i.id, i]));
  for (const item of current) {
    const old = byId.get(item.id);
    // Other outlets' copies may be gone by now: keep the count they gave.
    byId.set(item.id, old ? { ...item, outlets: [...new Set([...old.outlets, ...item.outlets])].sort() } : item);
  }
  return pick(story, byId.values());
}

// ── since you last looked, and endings ───────────────────────────────────────

/** How many days are newer than the newest one seen. Nothing is new until something was seen. */
export const newDays = (days: Day[], seen: string | undefined): number =>
  seen === undefined ? 0 : days.filter((d) => d.day > seen).length;

/** Quiet: 10 days with nothing new, counted from the last line, or from following. */
export function isQuiet(days: Day[], since: string, today: string): boolean {
  const last = days[0]?.day ?? dayOf(since, since);
  return (Date.parse(today) - Date.parse(last)) / 86_400_000 >= QUIET_DAYS;
}

// ── names to offer ───────────────────────────────────────────────────────────

/** Last words that say little on their own: "Manchester City" is not "City". */
const PLAIN = new Set(
  ("city united house court league bank party reserve state states council department ministry office news times " +
    "post group company corporation university cup club team open series championship government minister president " +
    "force army police agency commission committee administration fc inc").split(" "),
);

/**
 * Up to three names from one story, those in the headline first. A person is
 * offered by the surname when the headline uses only that.
 */
export function suggestNames(title: string, entities: string[]): string[] {
  const heading = ` ${normalise(title)} `;
  const inTitle = (name: string) => heading.includes(` ${normalise(name)} `);
  const found: { name: string; named: boolean }[] = [];
  for (const entity of entities) {
    let name = entity.replace(/_/g, " ").trim();
    const words = name.split(/\s+/);
    const last = words[words.length - 1];
    if (!inTitle(name) && words.length === 2 && last.length >= 4 && !PLAIN.has(normalise(last)) && inTitle(last)) {
      name = last;
    }
    // Written as the headline writes it: entity lists are sometimes all lower case.
    const at = title.toLowerCase().indexOf(name.toLowerCase());
    if (at >= 0) name = title.slice(at, at + name.length);
    if (normalise(name).length >= 3 && !found.some((f) => normalise(f.name) === normalise(name))) {
      found.push({ name, named: inTitle(name) });
    }
  }
  return found.sort((a, b) => Number(b.named) - Number(a.named)).slice(0, 3).map((f) => f.name);
}
