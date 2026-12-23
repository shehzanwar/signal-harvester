import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { recordEngagement } from "./affinity";
import { WIDE } from "./layout";
import { withAll } from "./reading";
import type { Article } from "../types";

/** Reactive CSS media query. */
export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() =>
    typeof window !== "undefined" ? window.matchMedia(query).matches : false,
  );
  useEffect(() => {
    const mql = window.matchMedia(query);
    const onChange = () => setMatches(mql.matches);
    onChange();
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, [query]);
  return matches;
}

// Tailwind's `sm` breakpoint is 640px, so <640px is our "mobile" layout.
export const useIsMobile = () => useMediaQuery("(max-width: 639px)");
// The desktop layout: columns, and a story beside its list.
export const useWide = () => useMediaQuery(WIDE);

const IMPRESSION_MS = 2000;
const IMPRESSION_THRESHOLD = 0.7;

/**
 * Fires a weak "skip" engagement signal for T3 ("Background") articles that
 * sat >=70% visible for >=2s without being opened. T1/T2 are editorially
 * important regardless of engagement, and are excluded — T3 is the one
 * tier that otherwise generates zero learning signal, since almost nobody
 * opens most of it.
 *
 * Returns a ref-callback to put on each card, so a card is observed as it
 * mounts.
 */
export function useImpressionTracker(
  articles: Article[],
  openedIdsRef: React.RefObject<Set<string>>,
): (el: HTMLElement | null) => void {
  const impressionStart = useRef<Map<string, number>>(new Map());
  const fired = useRef<Set<string>>(new Set());
  const articlesByIdRef = useRef<Map<string, Article>>(new Map());
  articlesByIdRef.current = useMemo(() => new Map(articles.map((a) => [a.id, a])), [articles]);

  const observerRef = useRef<IntersectionObserver | null>(null);
  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const id = entry.target.getAttribute("data-article-id");
          if (!id) continue;
          if (entry.isIntersecting) {
            impressionStart.current.set(id, Date.now());
            continue;
          }
          const start = impressionStart.current.get(id);
          impressionStart.current.delete(id);
          if (start == null || fired.current.has(id)) continue;
          if (Date.now() - start < IMPRESSION_MS) continue;
          const article = articlesByIdRef.current.get(id);
          if (article && article.tier === "T3" && !openedIdsRef.current?.has(id)) {
            recordEngagement(article, "skip");
            fired.current.add(id);
          }
        }
      },
      { threshold: IMPRESSION_THRESHOLD },
    );
    observerRef.current = observer;
    return () => observer.disconnect();
  }, [openedIdsRef]);

  return useCallback((el: HTMLElement | null) => {
    if (el) observerRef.current?.observe(el);
  }, []);
}

const FOCUSABLE_SELECTOR = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

/**
 * Traps Tab/Shift+Tab focus cycling within `ref`'s subtree while `active`,
 * and restores focus to whatever had it before the modal opened once it
 * closes (the second half of the standard WAI-ARIA dialog pattern — a trap
 * that doesn't give focus back on close just relocates the problem).
 *
 * Queries the focusable set fresh on every Tab keypress rather than once
 * at mount: DetailPanel's comments load asynchronously after open, so a
 * one-time query taken at mount would treat a since-added last element as
 * unreachable via Tab, cycling back too early.
 */
export function useFocusTrap(active: boolean, ref: React.RefObject<HTMLElement | null>): void {
  const previouslyFocused = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!active) return;
    const container = ref.current;
    if (!container) return;

    previouslyFocused.current = document.activeElement as HTMLElement | null;

    const getFocusable = () =>
      Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
        (el) => !el.hasAttribute("disabled"),
      );

    getFocusable()[0]?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Tab") return;
      const focusable = getFocusable();
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };

    container.addEventListener("keydown", onKeyDown);
    return () => {
      container.removeEventListener("keydown", onKeyDown);
      // The page stays where it is: the list may have been moved on purpose.
      previouslyFocused.current?.focus?.({ preventScroll: true });
    };
  }, [active, ref]);
}

/** A Set<string> mirrored to localStorage under `key` (readIds, savedIds, etc). */
export function useLocalSet(key: string): [
  Set<string>,
  (id: string, want?: boolean) => void,
  (ids: string[], want: boolean) => void,
] {
  const [ids, setIds] = useState<Set<string>>(() => {
    try {
      return new Set<string>(JSON.parse(localStorage.getItem(key) ?? "[]") as string[]);
    } catch {
      return new Set<string>();
    }
  });
  const toggle = useCallback(
    // Flips, or sets it to `want` whatever it was: an Undo must not flip twice.
    (id: string, want?: boolean) => {
      setIds((prev) => {
        const next = new Set(prev);
        if (want ?? !next.has(id)) next.add(id);
        else next.delete(id);
        try {
          localStorage.setItem(key, JSON.stringify([...next]));
        } catch {
          /* quota / disabled storage — ignore */
        }
        return next;
      });
    },
    [key],
  );
  // Many at once, with one save.
  const setMany = useCallback(
    (changed: string[], want: boolean) => {
      setIds((prev) => {
        const next = withAll(prev, changed, want);
        try {
          localStorage.setItem(key, JSON.stringify([...next]));
        } catch {
          /* quota / disabled storage — ignore */
        }
        return next;
      });
    },
    [key],
  );
  return [ids, toggle, setMany];
}
