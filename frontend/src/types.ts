export type Tier = "T1" | "T2" | "T3" | "NOISE";
export type SentimentLabel = "positive" | "negative" | "neutral" | "mixed";

export interface Article {
  id: string;
  feed_name: string;
  url: string;
  guid?: string;
  title: string;
  published_at?: string;
  fetched_at: string;
  extracted_text?: string;
  summary?: string;
  status?: string;
  // enrichment fields (joined)
  enrich_summary?: string;
  tier: Tier;
  tier_rationale?: string;
  sentiment_label: SentimentLabel;
  sentiment_score: number;
  sentiment_rationale?: string;
  // predicted_reaction: how the general public would likely react (present on v5+ enrichments)
  predicted_reaction_label?: SentimentLabel;
  predicted_reaction_score?: number;
  predicted_reaction_rationale?: string;
  tags: string[];
  // Named people/orgs/places mentioned by name (v11+ enrichments) — absent
  // or empty on older rows enriched before this field existed.
  entities?: string[];
  // Personal-interest niche keys this article was flagged as serving (e.g.
  // ["soccer"]) — see NicheConfig in harvester/config.py. Empty/absent for
  // profiles with no niches configured, or pre-v12 enrichments.
  niches?: string[];
  /** Private site: the database has deleted it. Only the card is left, with no detail or text. */
  archived?: boolean;
  // Confirmed Letterboxd/Trakt taste-profile match (v13+ enrichments,
  // entertainment-category articles only) — null/absent for everything
  // else, including entertainment articles with no match.
  taste_match?: {
    title: string;
    type: "movie" | "show";
    status: "watched" | "watchlist" | "rated";
    rating: number | null;
    source: "letterboxd" | "trakt";
  } | null;
  model?: string;
  enriched_at?: string;
  latency_ms?: number;
  prompt_version?: string;
  // feed-derived category (technology / finance / politics / sports / entertainment / games / world)
  category?: string;
  // optional second-level bucket within category (e.g. category=technology,
  // subcategory=security) — "" or undefined when the feed doesn't declare one
  subcategory?: string;
  // Exports only: ids of the follows this story names, and how relevant it is,
  // 0 to 3 (absent when 0). See harvester/follows.py.
  follows?: string[];
  relevance?: number;
  // Where each follow is named, and the interests a tag agreed with.
  follow_places?: Record<string, "title" | "tag" | "summary" | "passing">;
  interests?: string[];
  // Set when the story's own outlet isn't free; free_link is another outlet that is.
  access?: "metered" | "paywalled";
  free_link?: { outlet: string; url: string };
  // cluster fields
  cluster_id?: string;
  cluster_size?: number;
  cluster_sources?: string[];
  /** Private site: the PC settled the event (harvester/events.py), so cluster_id is all of it. */
  grouped?: boolean;
  // social signals — aggregated across providers (hn, lemmy, mastodon)
  social?: SocialSignal[];
  social_score?: number;
  // Private site only; never present in the public demo's data.
  library?: { name: string; url: string };
  reader_text?: string;
  /** Private site: how long that text is, while it is still in its own file. */
  words?: number;
  /** Other outlets covering the story (in the detail file). */
  also?: Coverage[];
}

export interface Coverage {
  outlet: string;
  url: string;
  title: string;
  published_at?: string;
  access?: "metered" | "paywalled";
}

/** The fields loaded only when a story is opened. */
export type ArticleDetail = Pick<
  Article,
  | "tier_rationale"
  | "sentiment_rationale"
  | "predicted_reaction_rationale"
  | "entities"
  | "enriched_at"
  | "reader_text"
  | "words"
  | "also"
>;

export interface SocialSignal {
  source: string;
  score: number;
  comments: number;
  permalink?: string | null;
}

export interface Stats {
  total_articles: number;
  enriched_articles: number;
  failed_llm: number;
  today_new: number;
  noise_filtered: number;
  avg_sentiment: number | null;
  avg_sentiment_7d: number | null;
  tiers: Record<Tier, number>;
  t1_7d: number;
  last_run: Run | null;
}

export interface Run {
  id: string;
  profile: string;
  started_at: string;
  finished_at: string;
  fetched: number;
  new: number;
  enriched: number;
  failed: number;
  notes?: string;
}

export interface ProfileInfo {
  profile: string;
  dashboard_title: string;
  watch_topics: string[];
  feeds: Array<{ name: string; url: string; trust: string }>;
  model: string;
  // {niche_key: {label, emoji}} — empty object for profiles with no niches
  // configured, absent entirely on older backends/static exports predating
  // this field.
  niches?: Record<string, { label: string; emoji: string }>;
  follows?: Array<{ id: string; label: string; kind: string }>;
  // Sent only by the local dashboard with the reader's own my-settings.yaml.
  own_title?: string;
  own_sections?: string[];
}

export interface ArticlesResponse {
  total: number;
  items: Article[];
}

export interface TrendsDay {
  date: string;
  T1: number;
  T2: number;
  T3: number;
  NOISE: number;
  avg_sentiment: number | null;
}

export interface TopTag {
  tag: string;
  count: number;
}

export interface TrendingTag {
  tag: string;
  today: number;
  // null for brand-new tags (status "new") that have no trailing-window history.
  avg7d: number | null;
  ratio: number | null;
  status: "trending" | "new";
}

export interface TrendsResponse {
  daily: TrendsDay[];
  top_tags: TopTag[];
  trending: TrendingTag[];
}

/** rising.json: names in the news much more than the week before. */
export interface RisingName {
  name: string;
  events: number;
  /** Its daily average over the days before. */
  usual: number;
  outlets: string[];
  /** One story for each of the day's events. */
  ids: string[];
}
export interface RisingFile {
  day: string;
  /** How many of the seven days before had stories. 0: nothing to compare with. */
  days_before: number;
  names: RisingName[];
}
/** sources.json: one line per outlet for the last 30 days. */
export interface SourceLine {
  name: string;
  category: string;
  /** Stories, noise not counted. */
  count: number;
  /** Notable or Critical. */
  notable: number;
  /** Events another outlet reported too; `first` only with enough of them. */
  shared?: number;
  first?: number;
  /** Private site only. */
  follows?: number;
  interests?: number;
}
export interface SourcesFile {
  from: string;
  to: string;
  min_shared: number;
  outlets: SourceLine[];
}
export interface StaticMeta {
  exported_at: string;
  prompt_version: string;
  total_articles: number;
  profile: string;
  static: boolean;
  // Months with an archive file, newest first.
  archive?: string[];
  // Private site: days with their own detail file; older days are in a month file.
  detail_days?: string[];
  // Private site: months with stories the database has deleted, for search only.
  older?: { months: string[]; stories: number };
}
