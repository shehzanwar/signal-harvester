import type { ProfileInfo } from "../../types";

interface NicheProps {
  niches: ProfileInfo["niches"];
  nicheFilter: string | null;
  onSelect: (key: string | null) => void;
}

/**
 * Niche filter row — the personal-interest lens (soccer, US politics,
 * economy, AI, screen, etc.). Visible on both mobile and desktop, unlike the
 * tag row below: this is the mechanism meant to surface T2/T3 stories that
 * matter to you specifically, not a rarely-touched filter, so it stays above
 * the fold everywhere.
 */
export function NicheFilterRow({ niches, nicheFilter, onSelect }: NicheProps) {
  if (!niches || Object.keys(niches).length === 0) return null;
  return (
    <div className="flex gap-1.5 overflow-x-auto pb-1 mb-3 -mx-1 px-1">
      {nicheFilter && (
        <button
          onClick={() => onSelect(null)}
          className="shrink-0 text-xs px-2.5 py-1.5 rounded-full border border-neutral-600
                     text-neutral-400 hover:text-neutral-200 transition-colors whitespace-nowrap"
        >
          ✕ All
        </button>
      )}
      {Object.entries(niches).map(([key, n]) => (
        <button
          key={key}
          onClick={() => onSelect(nicheFilter === key ? null : key)}
          className={`shrink-0 text-xs px-2.5 py-1.5 rounded-full border transition-colors whitespace-nowrap ${
            nicheFilter === key
              ? "bg-blue-600 border-blue-500 text-white"
              : "bg-neutral-800 border-neutral-700 text-neutral-300 hover:border-neutral-500 hover:text-neutral-100"
          }`}
        >
          {n.emoji} {n.label}
        </button>
      ))}
    </div>
  );
}

interface TagProps {
  topTags: string[];
  selectedTags: ReadonlySet<string>;
  onClear: () => void;
  onToggle: (tag: string) => void;
}

/** Tag filter chips — desktop only. On mobile this is a filter control, not
 * content, so it moves into the Filters sheet instead of taking a full row
 * above the feed. */
export function TagFilterRow({ topTags, selectedTags, onClear, onToggle }: TagProps) {
  if (topTags.length === 0) return null;
  return (
    <div className="hidden sm:flex gap-1.5 overflow-x-auto pb-1 mb-4 -mx-1 px-1">
      {selectedTags.size > 0 && (
        <button
          onClick={onClear}
          className="shrink-0 text-xs px-2.5 py-1 rounded-full border border-neutral-600
                     text-neutral-400 hover:text-neutral-200 transition-colors whitespace-nowrap"
        >
          ✕ Clear
        </button>
      )}
      {topTags.map((tag) => (
        <button
          key={tag}
          onClick={() => onToggle(tag)}
          className={`shrink-0 text-xs px-2.5 py-1 rounded-full border transition-colors whitespace-nowrap ${
            selectedTags.has(tag)
              ? "bg-blue-600 border-blue-500 text-white"
              : "bg-neutral-800 border-neutral-700 text-neutral-400 hover:border-neutral-500 hover:text-neutral-200"
          }`}
        >
          {tag}
        </button>
      ))}
    </div>
  );
}
