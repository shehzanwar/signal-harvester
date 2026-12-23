// The shape of the saved settings, and how to read what earlier versions wrote.

export interface Prefs {
  mutedTags: string[]; // exact (lowercased) tag matches -> hide card
  mutedKeywords: string[]; // substring match on title/summary -> hide card
  categoryOrder: string[]; // order of the section tabs
  pinnedSections: string[]; // favourite sections, shown first in the tabs
  textSize: TextSize; // headlines, summaries and article text
}

export const TEXT_SIZES = [
  { key: "small", label: "Small", scale: 0.9 },
  { key: "normal", label: "Normal", scale: 1 },
  { key: "large", label: "Large", scale: 1.15 },
  { key: "xlarge", label: "Extra large", scale: 1.3 },
] as const;

export type TextSize = (typeof TEXT_SIZES)[number]["key"];

export const textScale = (size: TextSize): number => TEXT_SIZES.find((s) => s.key === size)?.scale ?? 1;

export const DEFAULT_CATEGORY_ORDER = ["world", "politics", "sports", "entertainment", "games", "technology", "finance"];
/** The untouched order of the app before the section tabs. */
const OLD_DEFAULT = "technology,finance,politics,sports,world";

export const DEFAULT_PREFS: Prefs = { mutedTags: [], mutedKeywords: [], categoryOrder: DEFAULT_CATEGORY_ORDER, pinnedSections: [], textSize: "normal" };

const strings = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

/** Anything stored or pasted becomes usable settings; dropped fields are ignored. */
export function parsePrefs(raw: unknown): Prefs {
  const p = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const saved = strings(p.categoryOrder);
  const order = !saved.length || saved.join(",") === OLD_DEFAULT ? [...DEFAULT_CATEGORY_ORDER] : [...saved];
  for (const key of DEFAULT_CATEGORY_ORDER) if (!order.includes(key)) order.push(key);
  const pinned = strings(p.pinnedSections).filter((k) => DEFAULT_CATEGORY_ORDER.includes(k));
  return {
    mutedTags: strings(p.mutedTags),
    mutedKeywords: strings(p.mutedKeywords),
    categoryOrder: order,
    pinnedSections: [...new Set(pinned)],
    textSize: TEXT_SIZES.find((s) => s.key === p.textSize)?.key ?? "normal",
  };
}

/** The tabs' order: pinned sections first, each group in the owner's order. */
export function tabOrder(order: string[], pinned: string[]): string[] {
  return [...order.filter((k) => pinned.includes(k)), ...order.filter((k) => !pinned.includes(k))];
}
