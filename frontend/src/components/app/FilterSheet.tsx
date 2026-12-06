import { BottomSheet } from "../BottomSheet";

interface Props {
  open: boolean;
  onClose: () => void;
  todayOnly: boolean;
  onTodayOnly: (v: boolean) => void;
  hideRead: boolean;
  onHideRead: (v: boolean) => void;
  showSavedOnly: boolean;
  onShowSavedOnly: (v: boolean) => void;
  savedCount: number;
  topTags: string[];
  selectedTags: ReadonlySet<string>;
  onClearTags: () => void;
  onToggleTag: (tag: string) => void;
  onMoreSettings: () => void;
}

/** Mobile filter sheet — Settings lives here now (BottomNav dropped its own
 * tab for it, Task 2.6) rather than as a 5th nav icon. */
export function FilterSheet({
  open, onClose, todayOnly, onTodayOnly, hideRead, onHideRead, showSavedOnly, onShowSavedOnly,
  savedCount, topTags, selectedTags, onClearTags, onToggleTag, onMoreSettings,
}: Props) {
  return (
    <BottomSheet open={open} onClose={onClose} title="Filters">
      <div className="flex flex-col gap-1">
        <SheetToggle label="Today only" checked={todayOnly} onChange={onTodayOnly} />
        <SheetToggle label="Hide read" checked={hideRead} onChange={onHideRead} />
        <SheetToggle
          label={`Saved${savedCount > 0 ? ` (${savedCount})` : ""}`}
          checked={showSavedOnly}
          onChange={onShowSavedOnly}
        />
      </div>

      {/* Tag chips — mobile-only home for the row hidden in the main view. */}
      {topTags.length > 0 && (
        <div className="mt-3 pt-3 border-t border-neutral-800">
          <div className="flex items-center justify-between mb-2">
            <span className="text-xs font-medium text-neutral-400">Tags</span>
            {selectedTags.size > 0 && (
              <button
                onClick={onClearTags}
                className="text-xs text-neutral-500 hover:text-neutral-300"
              >
                ✕ Clear
              </button>
            )}
          </div>
          <div className="flex gap-1.5 flex-wrap">
            {topTags.map((tag) => (
              <button
                key={tag}
                onClick={() => onToggleTag(tag)}
                className={`text-xs px-2.5 py-1.5 rounded-full border transition-colors ${
                  selectedTags.has(tag)
                    ? "bg-blue-600 border-blue-500 text-white"
                    : "bg-neutral-800 border-neutral-700 text-neutral-400"
                }`}
              >
                {tag}
              </button>
            ))}
          </div>
        </div>
      )}

      <button
        onClick={onMoreSettings}
        className="mt-3 flex items-center justify-between w-full min-h-[48px] px-3 rounded-lg text-left text-sm text-neutral-300 border-t border-neutral-800 pt-3 active:bg-neutral-800"
      >
        <span>⚙ More settings</span>
        <span className="text-neutral-600">→</span>
      </button>
    </BottomSheet>
  );
}

function SheetToggle({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <button
      onClick={() => onChange(!checked)}
      className="flex items-center justify-between w-full min-h-[48px] px-3 rounded-lg text-left text-sm text-neutral-200 active:bg-neutral-800"
      aria-pressed={checked}
    >
      <span>{label}</span>
      <span
        className={`relative inline-flex h-6 w-11 rounded-full transition-colors ${
          checked ? "bg-blue-600" : "bg-neutral-700"
        }`}
      >
        <span
          className={`absolute top-0.5 h-5 w-5 rounded-full bg-white transition-transform ${
            checked ? "translate-x-[22px]" : "translate-x-0.5"
          }`}
        />
      </span>
    </button>
  );
}
