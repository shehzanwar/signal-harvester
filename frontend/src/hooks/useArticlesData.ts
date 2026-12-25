import { useQueries, useQuery, useQueryClient, type QueryClient, type UseQueryResult } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState } from "react";
import { IS_STATIC_MODE, api } from "../api/client";
import { prepareAll } from "../lib/search";
import type { Article, ArticlesResponse, ProfileInfo, StaticMeta, Stats, TrendsResponse } from "../types";

// Outside the hook so react-query only re-runs it when a month's data changes.
function combineArchive(results: UseQueryResult<ArticlesResponse>[]) {
  return {
    items: results.flatMap((r) => r.data?.items ?? []),
    pending: results.some((r) => r.isLoading),
    // Not fetched, for lack of signal or anything else.
    failed: results.some((r) => r.isError || (r.fetchStatus === "paused" && !r.data)),
  };
}

const cardsQuery = (queryKey: string[], fetchCards: () => Promise<ArticlesResponse>) => ({
  queryKey,
  queryFn: () => fetchCards().then((data) => (prepareAll(data.items), data)),
  staleTime: Infinity,
  // Kept while the app is open, so a search for older stories stays on.
  gcTime: Infinity,
  retry: 1,
});

const monthQuery = (month: string) => cardsQuery(["archive", month], () => api.archive(month));
// Only a search reads these. Under "archive", so "Try again" covers them.
const deletedQuery = (month: string) => cardsQuery(["archive", "older", month], () => api.older(month));

export interface ArticlesDataResult {
  profile: ProfileInfo | undefined;
  stats: Stats | undefined;
  meta: StaticMeta | null | undefined;
  trendsData: TrendsResponse | undefined;
  articlesData: ArticlesResponse | undefined;
  isLoading: boolean;
  error: unknown;
  isServerSearch: boolean;
  allArticles: Article[];
  /** The last 7 days plus any older months loaded, regardless of the todayOnly toggle. */
  historicalArticles: Article[];
  showing: number;
  total: number;
  truncated: boolean;
  queryClient: QueryClient;
  /** Static mode only: there is an older month that is not loaded yet. */
  hasOlder: boolean;
  loadingOlder: boolean;
  loadOlder: () => void;
  /** Static mode only: older T1 cards for On This Day. */
  memories: Article[];
  /** The last 7 days have arrived, not just today's cards. */
  weekLoaded: boolean;
  /** The last 7 days alone, which a search always covers. */
  weekArticles: Article[];
  /** Static mode only: every older month, for a search that asked for them, and how they are doing. */
  older: { items: Article[]; pending: boolean; failed: boolean };
}

/**
 * All server/query state the dashboard is built on: profile, stats, trends,
 * and the articles. The static demo is split into files: today's cards, the
 * last 7 days (prefetched after first paint, so turning "Today only" off is
 * instant and the look-back panels have data), and one file per older month,
 * loaded on scroll, or for a search that asks for older stories.
 */
export function useArticlesData(todayOnly: boolean, debouncedSearch: string, searchOlder = false): ArticlesDataResult {
  const { data: profile } = useQuery({
    queryKey: ["profile"],
    queryFn: api.profile,
  });

  const { data: stats } = useQuery({
    queryKey: ["stats"],
    queryFn: api.stats,
    refetchInterval: IS_STATIC_MODE ? false : 60_000,
  });

  const { data: meta } = useQuery({
    queryKey: ["meta"],
    queryFn: api.meta,
    enabled: IS_STATIC_MODE,
  });

  const { data: trendsData } = useQuery({
    queryKey: ["trends"],
    queryFn: () => api.trends(30),
    refetchInterval: IS_STATIC_MODE ? false : 300_000,
  });

  // debouncedSearch is in the queryKey when live: FTS5 search runs server-side.
  // Static mode ignores search params (no server), so the key stays stable.
  const isServerSearch = !IS_STATIC_MODE && debouncedSearch.length > 0;
  // The static sites have no search server: a search covers at least the last 7 days.
  const isStaticSearch = IS_STATIC_MODE && debouncedSearch.length > 0;
  const scopeTodayOnly = todayOnly && !isStaticSearch;
  const queryClient = useQueryClient();
  const { data: articlesData, isLoading, error } = useQuery({
    queryKey: ["articles", scopeTodayOnly, IS_STATIC_MODE ? "" : debouncedSearch],
    queryFn: () =>
      api.articles({
        today_only: scopeTodayOnly,
        search: isServerSearch ? debouncedSearch : undefined,
        limit: isServerSearch ? 200 : 2000,
      }),
    refetchInterval: IS_STATIC_MODE ? false : 120_000,
  });

  // Static mode paints from today's cards first; once they are in, prefetch
  // the 7-day index in the background.
  useEffect(() => {
    if (IS_STATIC_MODE && scopeTodayOnly && articlesData) {
      queryClient.prefetchQuery({
        queryKey: ["articles", false, ""],
        queryFn: () => api.articles({ today_only: false, limit: 2000 }),
      });
    }
  }, [articlesData, scopeTodayOnly, queryClient]);

  // Reactive read of the cache the prefetch above warms — enabled: false means
  // it never fetches on its own. BlindspotPanel/OnThisDay/StatsPanel look back
  // several days, but the static default view is today-only.
  const { data: fullArticlesData } = useQuery({
    queryKey: ["articles", false, ""],
    queryFn: () => api.articles({ today_only: false, limit: 2000 }),
    enabled: false,
  });
  // Older months, newest first: none until asked for.
  const [olderMonths, setOlderMonths] = useState(0);
  const months = useMemo(() => meta?.archive ?? [], [meta]);
  const wanted = scopeTodayOnly ? [] : months.slice(0, olderMonths);
  const archive = useQueries({ queries: wanted.map(monthQuery), combine: combineArchive });
  // Kept apart from the lists, so older stories asked for by a search change no other screen.
  const searched = useQueries({
    queries: IS_STATIC_MODE && searchOlder
      ? [...months.map(monthQuery), ...(meta?.older?.months ?? []).map(deletedQuery)]
      : [],
    combine: combineArchive,
  });
  const loadOlder = useCallback(
    () => setOlderMonths((n) => Math.min(n + 1, months.length)),
    [months.length],
  );

  const { data: memoriesData } = useQuery({
    queryKey: ["memories"],
    queryFn: api.memories,
    enabled: IS_STATIC_MODE && !!articlesData,
    staleTime: Infinity,
  });

  const base = articlesData?.items;
  const older = archive.items;
  const allArticles = useMemo(
    () => (older.length ? [...(base ?? []), ...older] : base ?? []),
    [base, older],
  );
  const historicalArticles = useMemo(() => {
    const recent = fullArticlesData?.items ?? base ?? [];
    return older.length ? [...recent, ...older] : recent;
  }, [fullArticlesData, base, older]);

  const showing = allArticles.length;
  const total =
    IS_STATIC_MODE && !scopeTodayOnly
      ? meta?.total_articles ?? showing
      : articlesData?.total ?? 0;
  const truncated = showing < total;

  return {
    profile,
    stats,
    meta,
    trendsData,
    articlesData,
    isLoading,
    error,
    isServerSearch,
    allArticles,
    historicalArticles,
    showing,
    total,
    truncated,
    queryClient,
    hasOlder: IS_STATIC_MODE && !scopeTodayOnly && !isStaticSearch && olderMonths < months.length,
    loadingOlder: archive.pending,
    loadOlder,
    memories: memoriesData?.items ?? [],
    weekLoaded: !IS_STATIC_MODE || !!fullArticlesData || (!scopeTodayOnly && !!articlesData),
    weekArticles: fullArticlesData?.items ?? base ?? [],
    older: searched,
  };
}
