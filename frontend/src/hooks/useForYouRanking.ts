import { useCallback, useEffect, useMemo, useState, type RefObject } from "react";
import { getWeights, recordEngagement } from "../lib/affinity";
import type { Prefs } from "../lib/prefs";
import { IS_PRIVATE } from "../lib/session";
import { sendTap } from "../lib/taps";
import { breakdownRows, forYouOrder, scoreArticle } from "../lib/scoring";
import type { Article } from "../types";

export interface ForYouRankingResult {
  sortMode: "tiered" | "foryou";
  setSortMode: (mode: "tiered" | "foryou") => void;
  briefMode: boolean;
  setBriefMode: (v: boolean) => void;
  forYouOrderFn: (reps: Article[]) => Article[];
  activateForYou: () => void;
  /** Hide one of a story's tags. */
  muteArticle: (a: Article, tag: string) => void;
  whyRanked: ReturnType<typeof breakdownRows> | null;
}

/**
 * "For You" ranking mode: affinity-weighted ordering, re-rank trigger, mute
 * action, and the "why ranked" breakdown shown in the detail panel. Weights
 * are re-read from localStorage (affinity.ts's own decay-persist store) on
 * mount and on every explicit re-rank, not on every render.
 */
export function useForYouRanking(
  prefs: Prefs,
  updatePrefs: (updater: (p: Prefs) => Prefs) => void,
  readIds: Set<string>,
  readIdsRef: RefObject<Set<string>>,
  articlesDataRef: RefObject<Article[]>,
  detailArticle: Article | null,
  setDetailArticle: (a: Article | null) => void,
  showToast: (message: string, undo: () => void) => void,
): ForYouRankingResult {
  // Defaults to "foryou" (Week B of the niches/T2-T3 proposal): behavior
  // data showed T2/T3 essentially never got read under the tier-separated
  // Tiered layout, so the merged, personally-ranked view is now the
  // morning-briefing default. Tiered remains available as the "full scan"
  // tab for browsing everything in strict editorial order.
  const [sortMode, setSortMode] = useState<"tiered" | "foryou">("foryou");
  const [briefMode, setBriefMode] = useState(false);
  const [rankSeed, setRankSeed] = useState(0);
  const [affinityWeights, setAffinityWeights] = useState<Record<string, number>>({});

  useEffect(() => {
    setAffinityWeights(getWeights());
  }, [rankSeed]);

  const forYouOrderFn = useMemo(() => {
    const weights = affinityWeights;
    const now = Date.now();
    return (reps: Article[]) => {
      const readIds_ = readIdsRef.current ?? new Set<string>();
      const clusterReadCounts: Record<string, number> = {};
      for (const a of reps) {
        if (a.cluster_id && readIds_.has(a.id)) {
          clusterReadCounts[a.cluster_id] = (clusterReadCounts[a.cluster_id] ?? 0) + 1;
        }
      }
      return forYouOrder(reps, (a) => {
        const readClusterCount = a.cluster_id ? (clusterReadCounts[a.cluster_id] ?? 0) : 0;
        return scoreArticle(a, { prefs, weights, isRead: readIds_.has(a.id), now, readClusterCount }).total;
      });
    };
  }, [prefs, affinityWeights, readIdsRef]);

  const activateForYou = useCallback(() => {
    setSortMode("foryou");
    setBriefMode(false);
    setRankSeed((s) => s + 1);
  }, []);

  const muteArticle = useCallback(
    (a: Article, tag: string) => {
      const prevMuted = [...prefs.mutedTags];
      updatePrefs((p) => ({ ...p, mutedTags: [...new Set([...p.mutedTags, tag.toLowerCase()])] }));
      // Only the chosen tag counts against "For You", not the story's others.
      recordEngagement({ ...a, tags: [tag] }, "mute");
      setDetailArticle(null);
      showToast(`Muted "${tag}"`, () => {
        updatePrefs((p) => ({ ...p, mutedTags: prevMuted }));
        if (IS_PRIVATE) sendTap("unmute_topic", a.id, tag);
      });
    },
    [prefs.mutedTags, updatePrefs, setDetailArticle, showToast],
  );

  const whyRanked = useMemo(() => {
    if (sortMode !== "foryou" || !detailArticle) return null;
    const readClusterCount = detailArticle.cluster_id
      ? (articlesDataRef.current ?? []).filter(
          (a) => a.cluster_id === detailArticle.cluster_id && readIds.has(a.id),
        ).length
      : 0;
    const b = scoreArticle(detailArticle, {
      prefs,
      weights: affinityWeights,
      isRead: readIds.has(detailArticle.id),
      now: Date.now(),
      readClusterCount,
    });
    return breakdownRows(b);
  }, [sortMode, detailArticle, prefs, readIds, affinityWeights, articlesDataRef]);

  return { sortMode, setSortMode, briefMode, setBriefMode, forYouOrderFn, activateForYou, muteArticle, whyRanked };
}
