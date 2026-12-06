import type { Dispatch, RefObject, SetStateAction } from "react";

interface DesktopProps {
  search: string;
  onSearch: (v: string) => void;
  searchRef: RefObject<HTMLInputElement>;
  todayOnly: boolean;
  onTodayOnly: (v: boolean) => void;
  compact: boolean;
  onCompact: (v: boolean) => void;
  hideRead: boolean;
  onHideRead: (v: boolean) => void;
  showSavedOnly: boolean;
  setShowSavedOnly: Dispatch<SetStateAction<boolean>>;
  savedCount: number;
  countLabel: string;
}

/** Toolbar — desktop. */
export function DesktopToolbar({
  search, onSearch, searchRef, todayOnly, onTodayOnly, compact, onCompact,
  hideRead, onHideRead, showSavedOnly, setShowSavedOnly, savedCount, countLabel,
}: DesktopProps) {
  return (
    <div className="hidden sm:flex items-center gap-3 mb-6 flex-wrap">
      <div className="flex-1 min-w-48">
        <label htmlFor="search" className="sr-only">Search articles</label>
        <input
          id="search"
          ref={searchRef}
          type="search"
          placeholder="Search titles, summaries, tags… (press / to focus)"
          value={search}
          onChange={(e) => onSearch(e.target.value)}
          className="w-full bg-neutral-800 border border-neutral-700 rounded-lg px-3 py-2
                     text-sm text-neutral-100 placeholder-neutral-500
                     focus:outline-none focus:border-neutral-500 transition-colors"
        />
      </div>

      <label className="flex items-center gap-2 text-sm text-neutral-400 cursor-pointer select-none">
        <input
          type="checkbox"
          checked={todayOnly}
          onChange={(e) => onTodayOnly(e.target.checked)}
          className="rounded border-neutral-600 bg-neutral-800 text-blue-500"
        />
        Today
      </label>

      <label className="flex items-center gap-2 text-sm text-neutral-400 cursor-pointer select-none">
        <input
          type="checkbox"
          checked={compact}
          onChange={(e) => onCompact(e.target.checked)}
          className="rounded border-neutral-600 bg-neutral-800 text-blue-500"
        />
        Compact
      </label>

      <label className="flex items-center gap-2 text-sm text-neutral-400 cursor-pointer select-none">
        <input
          type="checkbox"
          checked={hideRead}
          onChange={(e) => onHideRead(e.target.checked)}
          className="rounded border-neutral-600 bg-neutral-800 text-blue-500"
        />
        Hide read
      </label>

      <button
        onClick={() => setShowSavedOnly((v) => !v)}
        className={`text-sm px-3 py-1.5 rounded-lg border transition-colors ${
          showSavedOnly
            ? "bg-amber-900/40 border-amber-700 text-amber-300"
            : "border-neutral-700 text-neutral-400 hover:border-neutral-600"
        }`}
      >
        ★ Saved{savedCount > 0 ? ` (${savedCount})` : ""}
      </button>

      <span className="text-xs text-neutral-600 ml-auto">{countLabel}</span>
    </div>
  );
}

/** Toolbar — mobile: search only (filters/saved/today in BottomNav). */
export function MobileSearch({
  search,
  onSearch,
  searchRef,
}: {
  search: string;
  onSearch: (v: string) => void;
  searchRef: RefObject<HTMLInputElement>;
}) {
  return (
    <div className="flex sm:hidden items-center mb-4">
      <label htmlFor="search-m" className="sr-only">Search articles</label>
      <input
        id="search-m"
        ref={searchRef}
        type="search"
        placeholder="Search articles…"
        value={search}
        onChange={(e) => onSearch(e.target.value)}
        className="w-full bg-neutral-800 border border-neutral-700 rounded-lg px-3 py-2.5
                   text-sm text-neutral-100 placeholder-neutral-500
                   focus:outline-none focus:border-neutral-500 transition-colors"
      />
    </div>
  );
}
