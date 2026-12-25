import type { FilingsFile } from "../lib/filings";
import type { FundsFile, InsidersFile } from "../lib/insiders";
import type { Personal } from "../lib/personal";
import type { PreviousFile } from "../lib/previous";
import type { TradersFile } from "../lib/traders";
import type { RelatedFile } from "../lib/related";
import type { ScoresFile, Update } from "../lib/scores";
import type { StoryItem } from "../lib/stories";
import type { StoryTradesFile } from "../lib/storyTrades";
import { IS_PRIVATE, privateFetch } from "../lib/session";
import type {
  Article,
  ArticleDetail,
  ArticlesResponse,
  ProfileInfo,
  RisingFile,
  Run,
  SourcesFile,
  StaticMeta,
  Stats,
  TrendsResponse,
} from "../types";

const IS_STATIC = import.meta.env.VITE_STATIC === "true";
// Normally relative, proxied to the live backend by Vite's dev server (see
// vite.config.ts). Override via VITE_API_BASE (e.g. in a local, gitignored
// .env.development.local) to bypass the dev proxy entirely and hit the
// backend directly — a workaround for environments where large responses
// stall through that proxy hop specifically (confirmed via direct browser
// fetch: identical request completes in <1s straight to the backend, but
// hangs indefinitely through the Vite proxy). Has no effect on the Docker/
// static builds, which don't go through this proxy at all.
const API_BASE = import.meta.env.VITE_API_BASE || "/api";
const DATA_BASE = "./data";

// ── Live API helpers ─────────────────────────────────────────────────────────
async function get<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

// ── Static data helpers ──────────────────────────────────────────────────────
async function getStatic<T>(file: string): Promise<T> {
  const url = `${DATA_BASE}/${file}`;
  // Behind a login, an expired session must not look like data.
  const res = IS_PRIVATE ? await privateFetch(url) : await fetch(url);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

// A file that may not be there (most are the private site's). A plain fetch: some servers answer a missing file with the
// app's own page, which must not read as an expired login. The other data files
// notice that.
const owners = <T>(file: string, valid: (data: T) => boolean): Promise<T | null> =>
  fetch(`${DATA_BASE}/${file}`, { redirect: "manual" })
    .then((res) => (res.ok ? (res.json() as Promise<T>) : null))
    .then((data) => (data && valid(data) ? data : null))
    .catch(() => null);

// ── API client ───────────────────────────────────────────────────────────────
export const api = {
  articles: (params?: {
    tier?: string;
    search?: string;
    today_only?: boolean;
    limit?: number;
    offset?: number;
  }): Promise<ArticlesResponse> => {
    if (IS_STATIC) {
      // Today's cards for the first paint, otherwise the last 7 days. Older
      // months come from archive(), loaded on scroll or search.
      return getStatic<ArticlesResponse>(params?.today_only ? "index-today.json" : "index-7d.json");
    }
    const q = new URLSearchParams();
    if (params?.tier) q.set("tier", params.tier);
    if (params?.search) q.set("search", params.search);
    if (params?.today_only) q.set("today_only", "true");
    if (params?.limit != null) q.set("limit", String(params.limit));
    if (params?.offset != null) q.set("offset", String(params.offset));
    const qs = q.toString();
    return get<ArticlesResponse>(`/articles${qs ? `?${qs}` : ""}`);
  },

  // Static only: one month of cards older than the 7-day index.
  archive: (month: string): Promise<ArticlesResponse> =>
    getStatic<ArticlesResponse>(`archive/${month}.json`),

  // Private site: one month of stories the database has deleted, for search only.
  older: (month: string): Promise<ArticlesResponse> =>
    getStatic<ArticlesResponse>(`older/${month}.json`),

  // Static only: older T1 cards for "On This Day".
  memories: (): Promise<ArticlesResponse> =>
    getStatic<ArticlesResponse>("memories.json"),

  // Static only: the details of one day's stories (or one month's), keyed by id.
  detailFile: (name: string): Promise<Record<string, ArticleDetail>> =>
    getStatic<Record<string, ArticleDetail>>(`detail/${name}.json`),

  // Worked out during the export. Not there when that failed, or on a local run.
  rising: (): Promise<RisingFile | null> => owners<RisingFile>("rising.json", (r) => Array.isArray(r.names)),
  sources: (): Promise<SourcesFile | null> => owners<SourcesFile>("sources.json", (s) => Array.isArray(s.outlets)),

  // Private site: the article text beside a detail file.
  textFile: (name: string): Promise<Record<string, Pick<Article, "reader_text">>> =>
    getStatic<Record<string, Pick<Article, "reader_text">>>(`text/${name}.json`),

  stats: (): Promise<Stats> =>
    IS_STATIC ? getStatic<Stats>("stats.json") : get<Stats>("/stats"),

  trends: (days = 30): Promise<TrendsResponse> =>
    IS_STATIC
      ? getStatic<TrendsResponse>("trends.json")
      : get<TrendsResponse>(`/trends?days=${days}`),

  runs: (limit = 10): Promise<Run[]> =>
    IS_STATIC ? Promise.resolve([]) : get<Run[]>(`/runs?limit=${limit}`),

  profile: (): Promise<ProfileInfo> =>
    IS_STATIC ? getStatic<ProfileInfo>("profile.json") : get<ProfileInfo>("/profile"),

  // The owner's follows, mutes, saves and weights. Without it the app works as it
  // did before there was one.
  personal: (): Promise<Personal | null> =>
    owners<Personal>("personal.json", (p) => Array.isArray(p.follows) && !!p.mutes && !!p.weights),

  // The saved stories, each with its details, however old.
  saved: (): Promise<ArticlesResponse | null> =>
    owners<ArticlesResponse>("saved.json", (s) => Array.isArray(s.items)),

  // The days the PC has kept for each followed story.
  stories: (): Promise<{ stories: Record<string, { items: StoryItem[] }> } | null> =>
    owners<{ stories: Record<string, { items: StoryItem[] }> }>("stories.json", (s) => !!s.stories),

  // People and places named this week, as [name, stories].
  names: (): Promise<{ names: [string, number][] } | null> =>
    owners<{ names: [string, number][] }>("names.json", (n) => Array.isArray(n.names)),

  // Fixtures and scores. Not there when the switch is off.
  scores: (): Promise<ScoresFile | null> =>
    owners<ScoresFile>("scores.json", (s) => !!s.sources),

  // House members' reported trades. Not there when the switch is off.
  houseTrades: (): Promise<FilingsFile | null> =>
    owners<FilingsFile>("house_trades.json", (h) => Array.isArray(h.filings)),

  // Senators' and executive-branch trades, each there only when its switch is on.
  senateTrades: (): Promise<FilingsFile | null> =>
    owners<FilingsFile>("senate_trades.json", (s) => Array.isArray(s.filings)),
  ogeTrades: (): Promise<FilingsFile | null> =>
    owners<FilingsFile>("oge_trades.json", (s) => Array.isArray(s.filings)),

  // Who traded the most, added up on the PC.
  traders: (): Promise<TradersFile | null> =>
    owners<TradersFile>("traders.json", (t) => Array.isArray(t.people) && !!t.pins),

  // Trades matched to stories on the PC, by article id.
  storyTrades: (): Promise<StoryTradesFile | null> =>
    owners<StoryTradesFile>("story_trades.json", (s) => !!s.stories),

  // Related stories, matched on the PC. Not there when the switch is off.
  related: (): Promise<RelatedFile | null> =>
    owners<RelatedFile>("related.json", (r) => !!r.stories && !!r.taps),

  // Older stories that led up to each one, matched on the PC.
  previous: (): Promise<PreviousFile | null> =>
    owners<PreviousFile>("previous.json", (p) => !!p.stories && !!p.items),

  // Company insiders' trades and the named funds' changes, each behind its own switch.
  insiders: (): Promise<InsidersFile | null> =>
    owners<InsidersFile>("insiders.json", (i) => Array.isArray(i.days)),
  funds: (): Promise<FundsFile | null> =>
    owners<FundsFile>("funds.json", (f) => Array.isArray(f.funds)),

  // Scores since the morning, from the site's own function; never kept on the phone.
  liveScores: (): Promise<{ updates: Record<string, Update> }> =>
    fetch("/api/scores", { redirect: "manual", cache: "no-store" })
      .then((res) => (res.ok ? (res.json() as Promise<{ updates: Record<string, Update> }>) : null))
      .then((data) => data ?? { updates: {} }),

  meta: (): Promise<StaticMeta | null> =>
    IS_STATIC ? getStatic<StaticMeta>("meta.json").catch(() => null) : Promise.resolve(null),
};

export const IS_STATIC_MODE = IS_STATIC;
