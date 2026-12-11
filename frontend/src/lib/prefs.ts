import { useCallback, useEffect, useState } from "react";
import { DEFAULT_PREFS, parsePrefs, type Prefs } from "./prefsData";

export type { Prefs } from "./prefsData";

const KEY = "signal-prefs";

export function loadPrefs(): Prefs {
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? parsePrefs(JSON.parse(raw)) : { ...DEFAULT_PREFS };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

export function savePrefs(p: Prefs): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(p));
  } catch {
    /* storage disabled — ignore */
  }
}

export function usePrefs(): [Prefs, (updater: (p: Prefs) => Prefs) => void, (p: Prefs) => void] {
  const [prefs, setPrefs] = useState<Prefs>(loadPrefs);
  const update = useCallback((updater: (p: Prefs) => Prefs) => {
    setPrefs((prev) => {
      const next = updater(prev);
      savePrefs(next);
      return next;
    });
  }, []);
  const replace = useCallback((p: Prefs) => {
    savePrefs(p);
    setPrefs(p);
  }, []);
  // Keep in sync if another tab edits prefs.
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === KEY) setPrefs(loadPrefs());
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);
  return [prefs, update, replace];
}

/** True if the article should be hidden by the user's mute rules. */
export function isMuted(
  article: { tags?: string[]; title?: string; enrich_summary?: string },
  prefs: Prefs,
): boolean {
  if (prefs.mutedTags.length) {
    const muted = new Set(prefs.mutedTags.map((t) => t.toLowerCase()));
    if ((article.tags ?? []).some((t) => muted.has(t.toLowerCase()))) return true;
  }
  if (prefs.mutedKeywords.length) {
    const hay = `${article.title ?? ""} ${article.enrich_summary ?? ""}`.toLowerCase();
    if (prefs.mutedKeywords.some((k) => k && hay.includes(k.toLowerCase()))) return true;
  }
  return false;
}
