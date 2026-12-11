import { createContext, useContext } from "react";
import type { FollowInfo, ForYouStory, Picked, Story, TeamGroup } from "../lib/home";
import type { Personal } from "../lib/personal";
import type { Prefs } from "../lib/prefs";
import type { Article, ProfileInfo, StaticMeta, Stats, TrendsResponse } from "../types";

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
  noise: number;
  must: Picked;
  teams: { groups: TeamGroup[]; rest: Story[] };
  forYou: { top: ForYouStory[]; rest: ForYouStory[] };
  find: (id: string) => Article | undefined;
  storyOf: (id: string) => Story | undefined;

  since: string | null;
  isNew: (story: Story) => boolean;
  learned: (a: Article) => number;

  readIds: Set<string>;
  savedIds: Set<string>;
  toggleRead: (id: string) => void;
  toggleSave: (id: string) => void;
  markMany: (ids: Iterable<string>, how: "read" | "save") => void;

  prefs: Prefs;
  updatePrefs: (updater: (p: Prefs) => Prefs) => void;
  replacePrefs: (p: Prefs) => void;
  muteTopic: (a: Article, tag: string) => void;
  muteSource: (a: Article) => void;
  streak: { current: number; weeklyRead: number };

  todayOnly: boolean;
  setTodayOnly: (v: boolean) => void;
  hasOlder: boolean;
  loadingOlder: boolean;
  loadOlder: () => void;
  search: string;
  setSearch: (v: string) => void;
  loading: boolean;
  failed: boolean;
}

export const HubContext = createContext<Hub | null>(null);

export function useHub(): Hub {
  const hub = useContext(HubContext);
  if (!hub) throw new Error("no hub");
  return hub;
}
