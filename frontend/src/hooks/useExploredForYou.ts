import { useEffect, useMemo } from "react";
import { maybeExplore, recordCategoryImpression } from "../lib/exploration";
import type { Article } from "../types";

/**
 * Category exploration (Task 3.4) — only meaningful in "For You" mode, but
 * called unconditionally (hooks can't sit behind TieredFeed's mode branches,
 * which come after early returns). `maybeExplore` rolls real randomness, so
 * its result is memoized on the ranked list's top-10 id signature rather than
 * recomputed every render — otherwise an unrelated re-render (toggling
 * read/save on any card) would re-roll the dice and could flicker a different
 * explore pick in or out.
 */
export function useExploredForYou(
  reps: Article[],
  mode: "tiered" | "foryou",
  forYouOrder?: (reps: Article[]) => Article[],
): Article[] {
  const nonNoiseReps = useMemo(() => reps.filter((a) => a.tier !== "NOISE"), [reps]);
  const rankedForYou =
    mode === "foryou" && forYouOrder ? forYouOrder(reps).filter((a) => a.tier !== "NOISE") : nonNoiseReps;
  const exploreKey = mode === "foryou" ? rankedForYou.slice(0, 10).map((a) => a.id).join(",") : "";
  const exploredForYou = useMemo(
    () => (mode === "foryou" ? maybeExplore(rankedForYou, nonNoiseReps) : rankedForYou),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- exploreKey is the intended stability key, not rankedForYou/nonNoiseReps by reference
    [exploreKey, mode],
  );
  const shownCategoriesKey = useMemo(
    () => [...new Set(exploredForYou.map((a) => a.category).filter((c): c is string => !!c))].sort().join(","),
    [exploredForYou],
  );
  useEffect(() => {
    if (mode !== "foryou" || !shownCategoriesKey) return;
    for (const c of shownCategoriesKey.split(",")) recordCategoryImpression(c);
  }, [mode, shownCategoriesKey]);

  return exploredForYou;
}
