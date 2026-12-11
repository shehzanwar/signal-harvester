// Everything the screens read: the loaded stories, what is on Home, and what the
// owner has saved, read, muted and followed.
import { useCallback, useEffect, useMemo, useState } from "react";
import { useArticlesData } from "../hooks/useArticlesData";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { usePersonal } from "../hooks/usePersonal";
import { useReadSaveTracking } from "../hooks/useReadSaveTracking";
import { useReadingStreak } from "../hooks/useReadingStreak";
import { articleFeatures, getWeights, rawAffinity, recordEngagement } from "../lib/affinity";
import { buildStories, forYou, isNew, mustKnow, yourTeams, type FollowInfo, type Story } from "../lib/home";
import { mutedByPersonal } from "../lib/personal";
import { isMuted, usePrefs } from "../lib/prefs";
import { IS_PRIVATE } from "../lib/session";
import { sendTap } from "../lib/taps";
import { touchVisit } from "../lib/visit";
import type { Article } from "../types";
import type { Hub } from "./context";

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
  const data = useArticlesData(todayOnly, useDebouncedValue(search, 300));
  const { allArticles, historicalArticles: recent, memories, profile, trendsData } = data;
  const [prefs, updatePrefs, replacePrefs] = usePrefs();
  const personal = usePersonal();
  const since = useVisit();
  const { streak, recordRead } = useReadingStreak();

  const find = useMemo(() => {
    const byId = new Map<string, Article>();
    for (const list of [memories, recent, allArticles]) for (const a of list) byId.set(a.id, a);
    return (id: string) => byId.get(id);
  }, [memories, recent, allArticles]);
  const lookup = useMemo(() => ({ current: [] as Article[] }), []);
  lookup.current = allArticles.length >= recent.length ? allArticles : recent;
  const { readIds, savedIds, toggleRead, toggleSave, toggleReadTracked, toggleSaveTracked } =
    useReadSaveTracking(lookup, showToast, recordRead);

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
    () => buildStories(todayArticles, personal,
      (a) => isMuted(a, prefs) || (!!personal && mutedByPersonal(a, personal))),
    [todayArticles, personal, prefs],
  );

  // Learned weights are read once a visit, so the order holds still while reading.
  const learned = useMemo(() => {
    const weights = getWeights();
    return (a: Article) => rawAffinity(articleFeatures(a).filter((f) => !f.startsWith("tier:")), weights);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a new visit re-reads them
  }, [since]);

  const home = useMemo(() => {
    const must = mustKnow(today);
    const shown = new Set(must.top.map((s) => s.id));
    const teams = yourTeams(today, follows, shown);
    for (const g of teams.groups) for (const i of g.items) shown.add(i.story.id);
    const picks = forYou(today, {
      follows, shown, learned, interestLabel,
      grouped: new Set(teams.groups.map((g) => g.follow.id)),
    });
    return { must, teams, forYou: picks };
  }, [today, follows, learned, interestLabel]);

  const storyOf = useMemo(() => {
    const byId = new Map<string, Story>();
    for (const story of today) for (const m of story.members) byId.set(m.id, story);
    return (id: string) => byId.get(id);
  }, [today]);

  const markMany = useCallback(
    (ids: Iterable<string>, how: "read" | "save") => {
      const [have, toggle] = how === "read" ? [readIds, toggleRead] : [savedIds, toggleSave];
      const changed = [...ids].filter((id) => !have.has(id));
      changed.forEach(toggle);
      showToast(how === "read" ? `Marked ${changed.length} read` : `Saved ${changed.length}`, () => changed.forEach(toggle));
    },
    [readIds, savedIds, toggleRead, toggleSave, showToast],
  );

  const muteTopic = useCallback(
    (a: Article, tag: string) => {
      const before = prefs.mutedTags;
      updatePrefs((p) => ({ ...p, mutedTags: [...new Set([...p.mutedTags, tag.toLowerCase()])] }));
      // Only the chosen tag counts against it, not the story's others.
      recordEngagement({ ...a, tags: [tag] }, "mute");
      showToast(`Muted "${tag}"`, () => {
        updatePrefs((p) => ({ ...p, mutedTags: before }));
        if (IS_PRIVATE) sendTap("unmute_topic", a.id, tag);
      });
    },
    [prefs.mutedTags, updatePrefs, showToast],
  );
  const muteSource = useCallback(
    (a: Article) => showToast(`Muted ${a.feed_name}`, () => sendTap("unmute_source", a.id, a.feed_name)),
    [showToast],
  );

  return {
    profile, stats: data.stats, meta: data.meta, trends: trendsData, personal, follows, interestLabel,
    today, todayArticles, recent, loaded: allArticles, memories,
    noise: todayArticles.filter((a) => a.tier === "NOISE").length,
    ...home,
    find, storyOf,
    since, isNew: (story) => isNew(story, since), learned,
    readIds, savedIds, toggleRead: toggleReadTracked, toggleSave: toggleSaveTracked, markMany,
    prefs, updatePrefs, replacePrefs, muteTopic, muteSource,
    streak: { current: streak?.current ?? 0, weeklyRead: streak?.weeklyRead ?? 0 },
    todayOnly, setTodayOnly, hasOlder: data.hasOlder, loadingOlder: data.loadingOlder, loadOlder: data.loadOlder,
    search, setSearch,
    loading: !recent.length && data.isLoading,
    failed: !recent.length && !!data.error,
  };
}
