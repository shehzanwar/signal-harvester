// What the Following screen works out: the week's stories for each follow, what a
// new follow would match, and fuller names to offer. No screen code here; tested
// in test/following.test.ts on made-up stories.
import { matcher, normalise, type Follow } from "./follows.ts";
import { at, follower, type PhoneFollows } from "./home.ts";
import type { Article } from "../types";

/** More matches than this in a week, and the name is probably too broad. */
export const BROAD = 100;

/** The last 7 days of stories, noise left out, newest first, one report per event. */
export function week(articles: Article[]): Article[] {
  const latest = articles.reduce((day, a) => (a.fetched_at > day ? a.fetched_at : day), "").slice(0, 10);
  if (!latest) return [];
  const from = new Date(Date.parse(`${latest}T00:00:00Z`) - 6 * 86_400_000).toISOString().slice(0, 10);
  return articles
    .filter((a) => a.tier !== "NOISE" && a.fetched_at.slice(0, 10) >= from)
    .sort((a, b) => at(b.published_at) - at(a.published_at));
}

function onePerEvent(articles: Article[]): Article[] {
  const seen = new Set<string>();
  return articles.filter((a) => {
    const key = a.cluster_id || a.id;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** {follow id: its stories}, from `week()`. */
export function followStories(recent: Article[], personal: PhoneFollows | null): Map<string, Article[]> {
  const names = follower(personal);
  const out = new Map<string, Article[]>();
  for (const article of recent) {
    for (const id of names(article)) {
      const list = out.get(id);
      if (list) list.push(article);
      else out.set(id, [article]);
    }
  }
  for (const [id, list] of out) out.set(id, onePerEvent(list));
  return out;
}

/** What a follow would match, from `week()`. */
export function preview(recent: Article[], follow: Follow): Article[] {
  const match = matcher([follow]);
  return onePerEvent(
    recent.filter((a) => follow.id in match(a.title, a.enrich_summary ?? "", a.tags, a.category ?? "")),
  );
}

/** Longer names that hold the typed words, most often seen first. */
export function fullerNames(typed: string, names: [string, number][], limit = 4): string[] {
  const wanted = normalise(typed);
  if (wanted.length < 3) return [];
  const found = new Map<string, { name: string; count: number }>();
  for (const [name, count] of names) {
    const key = normalise(name);
    if (key === wanted || !` ${key} `.includes(` ${wanted} `)) continue;
    const have = found.get(key);
    // The same name written two ways counts once, as the commoner one.
    found.set(key, { name: have && have.count >= count ? have.name : name, count: count + (have?.count ?? 0) });
  }
  return [...found.values()].sort((a, b) => b.count - a.count || a.name.localeCompare(b.name))
    .slice(0, limit).map((x) => x.name);
}

export interface Nudge {
  kind: "Topic" | "Source" | "Follow";
  key: string;
  weight: number;
}

/** What More and Less have moved, biggest first. */
export function nudges(weights: {
  tags: Record<string, number>;
  follows: Record<string, number>;
  sources: Record<string, number>;
}): Nudge[] {
  const of = (kind: Nudge["kind"], from: Record<string, number>) =>
    Object.entries(from).map(([key, weight]) => ({ kind, key, weight }));
  return [...of("Follow", weights.follows), ...of("Source", weights.sources), ...of("Topic", weights.tags)]
    .sort((a, b) => Math.abs(b.weight) - Math.abs(a.weight) || a.key.localeCompare(b.key));
}

export const strength = (weight: number): string =>
  Math.abs(weight) >= 0.67 ? "a lot" : Math.abs(weight) >= 0.34 ? "some" : "a little";
