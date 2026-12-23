import { useCallback, useMemo, useRef, type RefObject } from "react";
import { recordEngagement } from "../lib/affinity";
import { useLocalSet } from "../lib/hooks";
import { forgetRead, noteRead } from "../lib/readList";
import { IS_PRIVATE } from "../lib/session";
import { sendTap, undoTaps } from "../lib/taps";
import type { Article } from "../types";

export interface ReadSaveTrackingResult {
  readIds: Set<string>;
  savedIds: Set<string>;
  /** Sets read, never flips it, and counts it for the week. No toast. */
  markRead: (id: string) => void;
  /** Bulk changes, no learning and no weekly count: the caller shows one toast. */
  setReadMany: (ids: string[], want: boolean) => void;
  /** Saves every id, and returns a function that takes it back. */
  saveMany: (ids: string[]) => () => void;
  /** Single-article toggles: records the affinity signal, bumps the reading streak, and shows an undo toast. */
  toggleReadTracked: (id: string) => void;
  toggleSaveTracked: (id: string) => void;
}

/**
 * Read/saved id sets, the "tracked" wrappers used by single card and story
 * actions, and the quiet changes used by bulk actions and by reading a story.
 */
export function useReadSaveTracking(
  articlesDataRef: RefObject<Article[]>,
  showToast: (message: string, undo: () => void) => void,
  onMarkRead: () => void,
  /** The owner's saved list, once loaded: the private site's, not this phone's. */
  owners: string[] | undefined,
): ReadSaveTrackingResult {
  const [readIds, toggleRead, setReadMany] = useLocalSet("signal-read");
  const [local, setLocal, setLocalMany] = useLocalSet("signal-saved");
  // Read at the moment a story is left, which is between two drawings of the screen.
  const readNow = useRef(readIds);
  readNow.current = readIds;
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

  const saveMany = useCallback(
    (ids: string[]) => {
      setLocalMany(ids, true);
      const taps = IS_PRIVATE ? ids.map((id) => sendTap("save", id)) : [];
      return () => {
        for (const tap of taps) undoTaps(tap);
        setLocalMany(ids, false);
      };
    },
    [setLocalMany],
  );

  const markRead = useCallback(
    (id: string) => {
      if (readNow.current.has(id)) return;
      readNow.current = new Set(readNow.current).add(id);
      toggleRead(id, true);
      onMarkRead();
    },
    [toggleRead, onMarkRead],
  );

  const toggleSaveTracked = useCallback(
    (id: string) => {
      const isSaving = !savedIds.has(id);
      let restore: (() => void) | undefined;
      if (isSaving) {
        const a = (articlesDataRef.current ?? []).find((x) => x.id === id);
        if (a) recordEngagement(a, "save");
        if (a && IS_PRIVATE) noteRead(a, "save");
      } else if (IS_PRIVATE) {
        restore = forgetRead(id, { saveOnly: true });
      }
      const undo = toggleSave(id);
      showToast(isSaving ? "Saved" : "Removed from saved", () => {
        undo();
        if (isSaving && IS_PRIVATE) forgetRead(id, { saveOnly: true });
        restore?.();
      });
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

  return { readIds, savedIds, markRead, setReadMany, saveMany, toggleReadTracked, toggleSaveTracked };
}
