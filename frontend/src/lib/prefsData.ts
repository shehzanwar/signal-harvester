// The shape of the saved settings, and how to read what earlier versions wrote.

export interface Prefs {
  mutedTags: string[]; // exact (lowercased) tag matches -> hide card
  mutedKeywords: string[]; // substring match on title/summary -> hide card
  categoryOrder: string[]; // order of the section tabs
}

export const DEFAULT_CATEGORY_ORDER = ["world", "politics", "sports", "entertainment", "games", "technology", "finance"];
/** The untouched order of the app before the section tabs. */
const OLD_DEFAULT = "technology,finance,politics,sports,world";

export const DEFAULT_PREFS: Prefs = { mutedTags: [], mutedKeywords: [], categoryOrder: DEFAULT_CATEGORY_ORDER };

const strings = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

/** Anything stored or pasted becomes usable settings; dropped fields are ignored. */
export function parsePrefs(raw: unknown): Prefs {
  const p = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const saved = strings(p.categoryOrder);
  const order = !saved.length || saved.join(",") === OLD_DEFAULT ? [...DEFAULT_CATEGORY_ORDER] : [...saved];
  for (const key of DEFAULT_CATEGORY_ORDER) if (!order.includes(key)) order.push(key);
  return { mutedTags: strings(p.mutedTags), mutedKeywords: strings(p.mutedKeywords), categoryOrder: order };
}
