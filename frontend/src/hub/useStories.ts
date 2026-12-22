// Followed stories on this phone: what the PC kept (stories.json) brought up to
// date with the stories loaded here, so a story followed a moment ago already
// has its days.
import { useQueries, useQuery, type UseQueryResult } from "@tanstack/react-query";
import { useCallback, useMemo, useSyncExternalStore } from "react";
import { api } from "../api/client";
import { dayOf, itemOf, lines, merge, type Day, type StoryDef, type StoryItem } from "../lib/stories";
import type { ArticlesResponse } from "../types";
import { useHub } from "./context";

const SEEN_KEY = "signal-story-seen";
const CHANGED = "signal:story-seen";

function combine(results: UseQueryResult<ArticlesResponse>[]) {
  return { items: results.flatMap((r) => r.data?.items ?? []), pending: results.some((r) => r.isLoading) };
}

/**
 * The stories this phone holds, as items. `load` fetches every older month too;
 * without it, months already fetched still count.
 */
export function useAllItems(load: boolean): { items: StoryItem[]; ready: boolean } {
  const hub = useHub();
  const older = useQueries({
    queries: (hub.meta?.archive ?? []).map((month) => ({
      queryKey: ["archive", month],
      queryFn: () => api.archive(month),
      staleTime: Infinity,
      enabled: load,
    })),
    combine,
  });
  const items = useMemo(() => {
    const byId = new Map([...older.items, ...hub.recent].map((a) => [a.id, a]));
    return [...byId.values()].map(itemOf);
  }, [older.items, hub.recent]);
  return { items, ready: hub.weekLoaded && !!hub.meta && !older.pending };
}

export interface Thread {
  story: StoryDef;
  days: Day[];
}

/** The followed stories, the one with the newest line first. */
export function useThreads(): { threads: Thread[]; ready: boolean; today: string } {
  const hub = useHub();
  const defs = useMemo(() => hub.personal?.stories ?? [], [hub.personal]);
  const wanted = defs.length > 0;
  const kept = useQuery({ queryKey: ["stories"], queryFn: api.stories, enabled: wanted, staleTime: Infinity });
  // Older months are only needed for a story the PC has kept nothing for yet.
  const all = useAllItems(wanted && !kept.isLoading && defs.some((d) => !kept.data?.stories[d.id]));
  const threads = useMemo(
    () =>
      defs
        .map((story) => ({
          story,
          days: lines(merge(story, kept.data?.stories[story.id]?.items ?? [], all.items)),
        }))
        .sort((a, b) => (b.days[0]?.day ?? "").localeCompare(a.days[0]?.day ?? "")),
    [defs, kept.data, all.items],
  );
  const exported = hub.meta?.exported_at;
  return { threads, ready: !wanted || (all.ready && !kept.isLoading), today: dayOf(exported, exported) };
}

// ── since you last looked ────────────────────────────────────────────────────
// {story id: the newest day seen on this phone}.

const read = (): string => {
  try {
    return localStorage.getItem(SEEN_KEY) ?? "{}";
  } catch {
    return "{}";
  }
};

function subscribe(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}

export function useSeen(): [Record<string, string>, (id: string, day: string) => void] {
  const raw = useSyncExternalStore(subscribe, read);
  const seen = useMemo(() => {
    try {
      return JSON.parse(raw) as Record<string, string>;
    } catch {
      return {};
    }
  }, [raw]);
  const mark = useCallback((id: string, day: string) => {
    try {
      const now = JSON.parse(read()) as Record<string, string>;
      if (now[id] === day) return;
      localStorage.setItem(SEEN_KEY, JSON.stringify({ ...now, [id]: day }));
      window.dispatchEvent(new Event(CHANGED));
    } catch {
      /* storage disabled */
    }
  }, []);
  return [seen, mark];
}
