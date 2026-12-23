import { createContext, useContext } from "react";
import type { FollowInfo, ForYouStory, Picked, Story, TeamGroup } from "../lib/home";
import type { Momentum } from "../lib/momentum";
import type { Personal } from "../lib/personal";
import type { Prefs } from "../lib/prefs";
import type { OlderSearch } from "../lib/search";
import type { Article, ProfileInfo, StaticMeta, Stats, TrendsResponse } from "../types";
import type { Actions } from "./useActions";

export interface Hub {
  profile?: ProfileInfo;
  stats?: Stats;
  meta?: StaticMeta | null;
  trends?: TrendsResponse;
  personal: Personal | null;
  follows: FollowInfo[];
  interestLabel: (key: string) => string;

  /** Today's stories, one per event. */
  today: Story[];
  todayArticles: Article[];
  /** The last 7 days and any older months loaded. */
  recent: Article[];
  /** Everything loaded, as the All stories and search screens use it. */
  loaded: Article[];
  memories: Article[];
  /** Private site: the saved stories the PC holds, however old. */
  savedStories: Article[];
  /** The last 7 days, one report per event, and whether they have arrived. */
  week: Article[];
  weekLoaded: boolean;
  /** What a mute names in this story, or null. */
  muted: (a: Article) => string | null;
  actions: Actions;
  /** The story whose card menu is open. */
  menu: Article | null;
  openMenu: (a: Article) => void;
  closeMenu: () => void;
  noise: number;
  must: Picked;
  teams: { groups: TeamGroup[]; rest: Story[] };
  forYou: { top: ForYouStory[]; rest: ForYouStory[] };
  find: (id: string) => Article | undefined;
  storyOf: (id: string) => Story | undefined;

  since: string | null;
  isNew: (story: Story) => boolean;
  /** "new" or "rising" by outlets covering the group, or null. */
  trend: (story: Story) => Momentum | null;
  learned: (a: Article) => number;

  readIds: Set<string>;
  savedIds: Set<string>;
  toggleRead: (id: string) => void;
  toggleSave: (id: string) => void;
  /** Sets one story read, without a toast. */
  markRead: (id: string) => void;
  markMany: (ids: Iterable<string>, how: "read" | "save") => void;

  prefs: Prefs;
  updatePrefs: (updater: (p: Prefs) => Prefs) => void;
  replacePrefs: (p: Prefs) => void;
  streak: { current: number; weeklyRead: number };

  todayOnly: boolean;
  setTodayOnly: (v: boolean) => void;
  hasOlder: boolean;
  loadingOlder: boolean;
  loadOlder: () => void;
  search: string;
  setSearch: (v: string) => void;
  /** Whether a search covers the older months too, and how they are doing. */
  searchOlder: OlderSearch;
  setSearchOlder: (v: OlderSearch) => void;
  older: { items: Article[]; pending: boolean; failed: boolean };
  searchWeek: Article[];
  searchAll: Article[];
  months: string[];
  serverSearched: boolean;
  loading: boolean;
  failed: boolean;
}

export const HubContext = createContext<Hub | null>(null);

export function useHub(): Hub {
  const hub = useContext(HubContext);
  if (!hub) throw new Error("no hub");
  return hub;
}

/** The story standing beside the list on a wide screen, to mark its row. */
export const OpenStory = createContext<string | null>(null);
