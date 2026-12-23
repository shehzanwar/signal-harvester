import { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { DEFAULT_PREFS, parsePrefs, textScale, type Prefs, type TextSize } from "./prefsData";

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

/** One CSS variable carries the size; set before the first paint too (main.tsx). */
export function applyTextSize(size: TextSize): void {
  document.documentElement.style.setProperty("--text", String(textScale(size)));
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
  useLayoutEffect(() => applyTextSize(prefs.textSize), [prefs.textSize]);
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

