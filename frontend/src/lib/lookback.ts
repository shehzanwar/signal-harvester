// The look-back lists: Blindspots, On This Day and the weekend catch-up. The
// rules are the ones the app already used.
import type { Article } from "../types";

const DAY = 86_400_000;
const time = (a: Article) => (a.published_at ? Date.parse(a.published_at) : NaN);
const social = (a: Article) => a.social_score ?? 0;

/** Important stories only one outlet reported, from the last two days. */
export function blindspots(articles: Article[], now = Date.now()): Article[] {
  return articles
    .filter((a) => (a.cluster_size ?? 1) === 1 && (a.tier === "T1" || a.tier === "T2") && time(a) >= now - 2 * DAY)
    .sort((a, b) => social(b) - social(a))
    .slice(0, 10);
}

/** The top Critical story from a week ago and from a month ago. */
export function onThisDay(articles: Article[], memories: Article[], now = new Date()): { label: string; article: Article }[] {
  const out: { label: string; article: Article }[] = [];
  for (const [days, label] of [[7, "1 week ago"], [30, "1 month ago"]] as const) {
    const target = new Date(now.getTime() - days * DAY);
    const day = [target.getFullYear(), target.getMonth() + 1, target.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
    const onDay = (a: Article) => a.tier === "T1" && !!a.published_at?.startsWith(day);
    const loaded = articles.filter(onDay);
    const found = (loaded.length ? loaded : memories.filter(onDay)).sort((a, b) => social(b) - social(a))[0];
    if (found) out.push({ label, article: found });
  }
  return out;
}

/** Up to three unread T2 or T3 stories, 2 to 7 days old, with real reaction elsewhere. */
export function catchUp(articles: Article[], readIds: ReadonlySet<string>, now = Date.now()): Article[] {
  return articles
    .filter((a) => (a.tier === "T2" || a.tier === "T3") && !readIds.has(a.id) && social(a) >= 100 &&
      time(a) >= now - 7 * DAY && time(a) <= now - 2 * DAY)
    .sort((a, b) => social(b) - social(a))
    .slice(0, 3);
}
