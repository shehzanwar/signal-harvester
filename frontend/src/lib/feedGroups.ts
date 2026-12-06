import type { Article } from "../types";

/** Recency-weighted score for the "Best of Notable" rail — social signal
 * matters, but a 6-day-old T2 with old engagement shouldn't outrank a
 * fresh one with less. Not full affinity scoring (that needs prefs/weights
 * threaded down from App.tsx, which TieredFeed doesn't currently take)
 * — a lighter proxy that still beats the plain publish-date sort T2 used
 * to get by default. */
export function notableScore(a: Article): number {
  const social = a.social_score ?? 0;
  const ageMs = a.published_at ? Date.now() - new Date(a.published_at).getTime() : Number.MAX_SAFE_INTEGER;
  const ageDays = Math.max(ageMs / 86_400_000, 0);
  return social / (1 + ageDays);
}

export function dateBucket(publishedAt?: string): "Today" | "Yesterday" | "This Week" | "Earlier" {
  if (!publishedAt) return "Earlier";
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const yesterday = new Date(today.getTime() - 86_400_000);
  const weekAgo = new Date(today.getTime() - 7 * 86_400_000);
  const d = new Date(publishedAt);
  const pub = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  if (pub >= today) return "Today";
  if (pub >= yesterday) return "Yesterday";
  if (pub >= weekAgo) return "This Week";
  return "Earlier";
}

export function groupByDate(items: Article[]): Array<{ label: string; items: Article[] }> {
  const buckets: Partial<Record<string, Article[]>> = {};
  for (const a of items) {
    const b = dateBucket(a.published_at);
    (buckets[b] ??= []).push(a);
  }
  return (["Today", "Yesterday", "This Week", "Earlier"] as const)
    .filter((l) => buckets[l])
    .map((l) => ({ label: l, items: buckets[l]! }));
}
