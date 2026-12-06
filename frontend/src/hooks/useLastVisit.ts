import { useEffect, useState } from "react";

/**
 * The previous session's last-visit time (read once on mount), and saving the
 * current one on pagehide/unmount so the "NEW" badge shows on the next session.
 */
export function useLastVisit(): Date | null {
  const [lastVisit] = useState<Date | null>(() => {
    try { const s = localStorage.getItem("signal-last-visit"); return s ? new Date(s) : null; } catch { return null; }
  });

  useEffect(() => {
    const save = () => {
      try { localStorage.setItem("signal-last-visit", new Date().toISOString()); } catch { /* storage unavailable (private mode) */ }
    };
    window.addEventListener("pagehide", save);
    return () => { save(); window.removeEventListener("pagehide", save); };
  }, []);

  return lastVisit;
}
