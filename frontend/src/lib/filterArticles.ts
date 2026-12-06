import type { Article } from "../types";

export interface FeedFilters {
  search: string;
  skipSearchFilter?: boolean;
  showSavedOnly: boolean;
  savedIds: Set<string>;
  hideRead: boolean;
  readIds: Set<string>;
  isMuted?: (a: Article) => boolean;
}

/** Search / saved-only / hide-read / muted filtering applied before clustering. */
export function filterArticles(articles: Article[], f: FeedFilters): Article[] {
  let filtered = articles;

  if (f.search && !f.skipSearchFilter) {
    const q = f.search.toLowerCase();
    filtered = filtered.filter(
      (a) =>
        a.title.toLowerCase().includes(q) ||
        (a.enrich_summary ?? "").toLowerCase().includes(q) ||
        a.tags.some((t) => t.toLowerCase().includes(q)),
    );
  }

  if (f.showSavedOnly) {
    filtered = filtered.filter((a) => f.savedIds.has(a.id));
  }

  if (f.hideRead) {
    filtered = filtered.filter((a) => !f.readIds.has(a.id));
  }

  // Muted tags/keywords hide cards everywhere.
  if (f.isMuted) {
    filtered = filtered.filter((a) => !f.isMuted!(a));
  }

  return filtered;
}
