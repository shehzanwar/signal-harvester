import type { Personal } from "../lib/personal";
import { IS_PRIVATE, privateFetch } from "../lib/session";
import type {
  Article,
  ArticleDetail,
  ArticlesResponse,
  ProfileInfo,
  Run,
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

  // Static only: older T1 cards for "On This Day".
  memories: (): Promise<ArticlesResponse> =>
    getStatic<ArticlesResponse>("memories.json"),

  // Static only: the details of one day's stories (or one month's), keyed by id.
  detailFile: (name: string): Promise<Record<string, ArticleDetail>> =>
    getStatic<Record<string, ArticleDetail>>(`detail/${name}.json`),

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

  // Private site only: the owner's follows, mutes and weights. Without it the
  // app works as it did before there was one.
  personal: (): Promise<Personal | null> =>
    getStatic<Personal>("personal.json")
      .then((p) => (Array.isArray(p.follows) && p.mutes && p.weights ? p : null))
      .catch(() => null),

  meta: (): Promise<StaticMeta | null> =>
    IS_STATIC ? getStatic<StaticMeta>("meta.json").catch(() => null) : Promise.resolve(null),
};

export const IS_STATIC_MODE = IS_STATIC;

export function getArticlesByTier(articles: Article[]): Record<string, Article[]> {
  const buckets: Record<string, Article[]> = { T1: [], T2: [], T3: [], NOISE: [] };
  for (const a of articles) {
    buckets[a.tier]?.push(a);
  }
  return buckets;
}
