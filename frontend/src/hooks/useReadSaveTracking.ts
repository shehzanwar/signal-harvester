import { useCallback, useMemo, type RefObject } from "react";
import { recordEngagement } from "../lib/affinity";
import { useLocalSet } from "../lib/hooks";
import { IS_PRIVATE } from "../lib/session";
import { sendTap, undoTaps } from "../lib/taps";
import type { Article } from "../types";

export interface ReadSaveTrackingResult {
  readIds: Set<string>;
  savedIds: Set<string>;
  /** Raw changes, no toast or learning — for batch operations, which show their own summary toast. */
  toggleRead: (id: string) => void;
  /** Saves or unsaves, and returns a function that takes it back. */
  toggleSave: (id: string) => () => void;
  /** Single-article toggles: records the affinity signal, bumps the reading streak, and shows an undo toast. */
  toggleReadTracked: (id: string) => void;
  toggleSaveTracked: (id: string) => void;
}

/**
 * Read/saved id sets plus the "tracked" wrappers used by individual card/
 * detail-panel actions (as opposed to batch operations, which mutate the
 * same underlying sets directly and show their own summary toast instead).
 */
export function useReadSaveTracking(
  articlesDataRef: RefObject<Article[]>,
  showToast: (message: string, undo: () => void) => void,
  onMarkRead: () => void,
  /** The owner's saved list, once loaded: the private site's, not this phone's. */
  owners: string[] | undefined,
): ReadSaveTrackingResult {
  const [readIds, toggleRead] = useLocalSet("signal-read");
  const [local, setLocal] = useLocalSet("signal-saved");
  const savedIds = useMemo(() => (owners ? new Set(owners) : local), [owners, local]);

  const toggleSave = useCallback(
    (id: string) => {
      const saving = !savedIds.has(id);
      // The phone's own list is kept in step, for when the owner's can't be read.
      setLocal(id, saving);
      const tap = IS_PRIVATE ? sendTap(saving ? "save" : "unsave", id) : null;
      return () => {
        if (tap) undoTaps(tap);
        setLocal(id, !saving);
      };
    },
    [savedIds, setLocal],
  );

  const toggleSaveTracked = useCallback(
    (id: string) => {
      const isSaving = !savedIds.has(id);
      if (isSaving) {
        const a = (articlesDataRef.current ?? []).find((x) => x.id === id);
        if (a) recordEngagement(a, "save");
      }
      showToast(isSaving ? "Saved" : "Removed from saved", toggleSave(id));
    },
    [savedIds, toggleSave, showToast, articlesDataRef],
  );

  const toggleReadTracked = useCallback(
    (id: string) => {
      const isMarkingRead = !readIds.has(id);
      toggleRead(id);
      if (isMarkingRead) onMarkRead();
      showToast(isMarkingRead ? "Marked read" : "Marked unread", () => toggleRead(id));
    },
    [readIds, toggleRead, showToast, onMarkRead],
  );

  return { readIds, savedIds, toggleRead, toggleSave, toggleReadTracked, toggleSaveTracked };
}
