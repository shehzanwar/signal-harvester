// Everything the screens read: the loaded stories, what is on Home, and what the
// owner has saved, read, muted and followed.
import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { api } from "../api/client";
import { useArticlesData } from "../hooks/useArticlesData";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { usePersonal } from "../hooks/usePersonal";
import { useReadSaveTracking } from "../hooks/useReadSaveTracking";
import { useReadingStreak } from "../hooks/useReadingStreak";
import { articleFeatures, getWeights, rawAffinity } from "../lib/affinity";
import { week as lastWeek } from "../lib/following";
import { buildStories, forYou, isNew, mustKnow, yourTeams, type FollowInfo, type Story } from "../lib/home";
import { momentum, type Momentum } from "../lib/momentum";
import { muteReason } from "../lib/personal";
import { notYet } from "../lib/reading";
import { loadReadList, onRemoved, removalCount, syncLog } from "../lib/readLog";
import { becauseOf, closeToRead } from "../lib/related";
import { usePrefs } from "../lib/prefs";
import type { OlderSearch } from "../lib/search";
import { IS_PRIVATE } from "../lib/session";
import { sendEarlier } from "../lib/taps";
import { touchVisit } from "../lib/visit";
import type { Article } from "../types";
import type { Hub } from "./context";
import { useActions } from "./useActions";

/** When the last visit ended. It moves only after 30 minutes away. */
function useVisit(): string | null {
  const [since, setSince] = useState(() => touchVisit().since);
  useEffect(() => {
    const touch = () => document.visibilityState === "visible" && setSince(touchVisit().since);
    const leave = () => document.visibilityState === "hidden" && touchVisit();
    const timer = setInterval(touch, 60_000);
    document.addEventListener("visibilitychange", touch);
    document.addEventListener("visibilitychange", leave);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", touch);
      document.removeEventListener("visibilitychange", leave);
    };
  }, []);
  return since;
}

export function useHubState(showToast: (message: string, undo: () => void) => void): Hub {
  const [todayOnly, setTodayOnly] = useState(true);
  const [search, setSearch] = useState("");
  const [searchOlder, setSearchOlder] = useState<OlderSearch>("off");
  const debounced = useDebouncedValue(search, 300);
  const data = useArticlesData(todayOnly, debounced, searchOlder !== "off");
  const { allArticles, historicalArticles: recent, memories, profile, trendsData } = data;
  const [prefs, updatePrefs, replacePrefs] = usePrefs();
  const personal = usePersonal();
  const since = useVisit();
  const { streak, recordRead } = useReadingStreak();
  const { data: savedData } = useQuery({
    queryKey: ["saved"],
    queryFn: api.saved,
    enabled: IS_PRIVATE,
    staleTime: Infinity,
  });
  const savedStories = useMemo(() => savedData?.items ?? [], [savedData]);
  useEffect(() => {
    if (IS_PRIVATE) sendEarlier();
  }, []);
  const actions = useActions(showToast, updatePrefs);
  const [menu, setMenu] = useState<Article | null>(null);
  const closeMenu = useCallback(() => setMenu(null), []);
  const muted = useCallback((a: Article) => muteReason(a, personal, prefs), [personal, prefs]);

  // What a search covers once it takes in the older months.
  const olderItems = data.older.items;
  const searchAll = useMemo(
    () => (olderItems.length ? [...data.weekArticles, ...olderItems] : data.weekArticles),
    [data.weekArticles, olderItems],
  );
  const find = useMemo(() => {
    const byId = new Map<string, Article>();
    for (const list of [savedStories, olderItems, memories, recent, allArticles]) for (const a of list) byId.set(a.id, a);
    return (id: string) => byId.get(id);
  }, [savedStories, olderItems, memories, recent, allArticles]);
  const lookup = useMemo(() => ({ current: [] as Article[] }), []);
  // A search of the older months holds everything the other lists do.
  lookup.current = olderItems.length ? searchAll : allArticles.length >= recent.length ? allArticles : recent;
  const { readIds, savedIds, markRead, setReadMany, saveMany, toggleReadTracked, toggleSaveTracked } =
    useReadSaveTracking(lookup, showToast, recordRead, personal?.saved);
  const week = useMemo(() => lastWeek(recent), [recent]);

  // Private site: the reading log on this device notes what each follow had.
  useEffect(() => {
    if (IS_PRIVATE && data.weekLoaded && personal) {
      syncLog(week.filter((a) => !muteReason(a, personal, prefs)), personal, find);
    }
  }, [data.weekLoaded, week, personal, prefs, find]);

  const follows = useMemo(() => {
    const byId = new Map<string, FollowInfo>((profile?.follows ?? []).map((f) => [f.id, f]));
    for (const f of personal?.follows ?? []) {
      if (f.active) byId.set(f.id, { id: f.id, label: f.label, kind: f.kind });
      else byId.delete(f.id);
    }
    return [...byId.values()];
  }, [profile, personal]);
  const interestLabel = useCallback((key: string) => profile?.niches?.[key]?.label ?? key, [profile]);

  // "Today" is the latest day with articles, not the clock's.
  const todayArticles = useMemo(() => {
    const latest = recent.reduce((day, a) => (a.fetched_at > day ? a.fetched_at : day), "").slice(0, 10);
    return recent.filter((a) => a.fetched_at.startsWith(latest));
  }, [recent]);
  const today = useMemo(
    () => buildStories(todayArticles, personal, (a) => !!muted(a)),
    [todayArticles, personal, muted],
  );

  // Learned weights are read once a visit, so the order holds still while reading.
  const learned = useMemo(() => {
    const weights = getWeights();
    return (a: Article) => rawAffinity(articleFeatures(a).filter((f) => !f.startsWith("tier:")), weights);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a new visit re-reads them
  }, [since]);

  // Private site: what is close to something read on this device or tapped. What was
  // read is taken once a visit, so the order holds still; taking off counts at once.
  const { data: related } = useQuery({
    queryKey: ["related"],
    queryFn: api.related,
    enabled: IS_PRIVATE,
    staleTime: Infinity,
  });
  const removals = useSyncExternalStore(onRemoved, removalCount);
  const because = useMemo(() => {
    const entries = loadReadList();
    const read = new Set([...readIds, ...entries.map((e) => e.id)]);
    const close = closeToRead(related, entries);
    return (story: Story) => becauseOf(close, story.members, read);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reading during a visit moves nothing
  }, [since, related, removals]);

  const home = useMemo(() => {
    const must = mustKnow(today);
    const shown = new Set(must.top.map((s) => s.id));
    const teams = yourTeams(today, follows, shown);
    for (const g of teams.groups) for (const i of g.items) shown.add(i.story.id);
    const picks = forYou(today, {
      follows, shown, learned, interestLabel, because,
      grouped: new Set(teams.groups.map((g) => g.follow.id)),
    });
    return { must, teams, forYou: picks };
  }, [today, follows, learned, interestLabel, because]);

  const storyOf = useMemo(() => {
    const byId = new Map<string, Story>();
    for (const story of today) for (const m of story.members) byId.set(m.id, story);
    return (id: string) => byId.get(id);
  }, [today]);

  // Counted at the edition's own time, so a day-old edition isn't called quiet.
  const trends = useMemo(() => {
    const edition = recent.reduce((t, a) => Math.max(t, Date.parse(a.fetched_at) || 0), 0);
    return edition ? momentum(recent, edition) : new Map<string, Momentum>();
  }, [recent]);

  const markMany = useCallback(
    (ids: Iterable<string>, how: "read" | "save") => {
      const changed = notYet(how === "read" ? readIds : savedIds, ids);
      if (!changed.length) return;
      let undo: () => void;
      if (how === "save") undo = saveMany(changed);
      else {
        setReadMany(changed, true);
        undo = () => setReadMany(changed, false);
      }
      showToast(how === "read" ? `Marked ${changed.length} read` : `Saved ${changed.length}`, undo);
    },
    [readIds, savedIds, setReadMany, saveMany, showToast],
  );

  return {
    profile, stats: data.stats, meta: data.meta, trends: trendsData, personal, follows, interestLabel,
    today, todayArticles, recent, loaded: allArticles, memories, savedStories,
    week, weekLoaded: data.weekLoaded, muted, actions, menu, openMenu: setMenu, closeMenu,
    noise: todayArticles.filter((a) => a.tier === "NOISE").length,
    ...home,
    find, storyOf,
    since, isNew: (story) => isNew(story, since), trend: (story) => trends.get(story.lead.id) ?? null, learned,
    readIds, savedIds, toggleRead: toggleReadTracked, toggleSave: toggleSaveTracked, markRead, markMany,
    prefs, updatePrefs, replacePrefs,
    streak: { current: streak?.current ?? 0, weeklyRead: streak?.weeklyRead ?? 0 },
    todayOnly, setTodayOnly, hasOlder: data.hasOlder, loadingOlder: data.loadingOlder, loadOlder: data.loadOlder,
    search, setSearch, searchOlder, setSearchOlder,
    searchWeek: data.weekArticles, searchAll, older: data.older, months: data.meta?.archive ?? [],
    // The local dashboard's server has already matched what it returns.
    serverSearched: data.isServerSearch && debounced === search,
    loading: !recent.length && data.isLoading,
    failed: !recent.length && !!data.error,
  };
}
