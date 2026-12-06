import type { Dispatch, SetStateAction } from "react";

interface Props {
  sortMode: string;
  setSortMode: (m: "tiered" | "foryou") => void;
  briefMode: boolean;
  setBriefMode: (v: boolean) => void;
  activateForYou: () => void;
  batchMode: boolean;
  setBatchMode: Dispatch<SetStateAction<boolean>>;
  clearSelection: () => void;
  onOpenStats: () => void;
  onOpenPrefs: () => void;
}

/** Sort mode (Tiered / 5-min / For You) + multi-select, stats and preferences buttons. */
export function ModeToolbar({
  sortMode,
  setSortMode,
  briefMode,
  setBriefMode,
  activateForYou,
  batchMode,
  setBatchMode,
  clearSelection,
  onOpenStats,
  onOpenPrefs,
}: Props) {
  return (
    <div className="flex items-center gap-2 mb-4">
      <div className="inline-flex rounded-lg border border-neutral-700 overflow-hidden text-sm">
        <button
          onClick={() => { setSortMode("tiered"); setBriefMode(false); }}
          className={`px-3 py-1.5 transition-colors ${
            sortMode === "tiered" && !briefMode
              ? "bg-neutral-800 text-neutral-100"
              : "text-neutral-500 hover:text-neutral-300"
          }`}
        >
          Tiered
        </button>
        <button
          onClick={() => { setSortMode("tiered"); setBriefMode(true); }}
          className={`px-3 py-1.5 transition-colors ${
            briefMode
              ? "bg-emerald-900/50 text-emerald-200"
              : "text-neutral-500 hover:text-neutral-300"
          }`}
          title="5-minute briefing: all Critical + top 3 Notable articles"
        >
          ⚡ 5-min
        </button>
        <button
          onClick={activateForYou}
          className={`px-3 py-1.5 transition-colors ${
            sortMode === "foryou"
              ? "bg-blue-900/50 text-blue-200"
              : "text-neutral-500 hover:text-neutral-300"
          }`}
        >
          For You
        </button>
      </div>
      {sortMode === "foryou" && (
        <button
          onClick={activateForYou}
          className="text-xs px-2.5 py-1.5 rounded-lg border border-neutral-700 text-neutral-400 hover:text-neutral-200 hover:border-neutral-500"
          title="Re-rank with your latest activity"
        >
          ↻ Re-rank
        </button>
      )}
      <button
        onClick={() => setBatchMode((v) => { if (v) clearSelection(); return !v; })}
        className={`text-sm px-2.5 py-1.5 rounded-lg border transition-colors ${
          batchMode
            ? "bg-blue-900/40 border-blue-700 text-blue-300"
            : "border-neutral-700 text-neutral-500 hover:text-neutral-300 hover:border-neutral-600"
        }`}
        title="Multi-select mode (x)"
      >
        ☐ Select
      </button>
      <button
        onClick={onOpenStats}
        className="flex items-center justify-center h-9 w-9 rounded-lg border border-neutral-700 text-neutral-400 hover:text-neutral-100 hover:border-neutral-500"
        aria-label="Reading stats"
        title="Reading stats"
      >
        📊
      </button>
      <button
        onClick={onOpenPrefs}
        className="flex items-center justify-center h-9 w-9 rounded-lg border border-neutral-700 text-neutral-400 hover:text-neutral-100 hover:border-neutral-500"
        aria-label="Preferences"
        title="Preferences"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <circle cx="12" cy="12" r="3" />
          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
        </svg>
      </button>
    </div>
  );
}
