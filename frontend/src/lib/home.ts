// Which stories the new home page shows, and in what order. No screen code here;
// tested in test/home.test.ts on made-up stories.
import { matcher, normalise, type Follow } from "./follows.ts";
import type { Article, Tier } from "../types";

/** Where a story names a follow. "passing": named, but not what the story is about. */
export type Place = "title" | "tag" | "summary" | "passing";

export interface FollowInfo {
  id: string;
  label: string;
  kind: string;
}

export interface Story {
  /** The lead card's id. */
  id: string;
  lead: Article;
  members: Article[];
  tier: Tier;
  outlets: string[];
  places: Record<string, Place>;
  /** For each follow, a member whose headline names it. */
  headlines: Record<string, Article>;
  relevance: number;
  /** Interests the model flagged and a tag agreed with. */
  interests: string[];
  published: string;
  /** When the first of its articles reached the app. */
  arrived: string;
}

const LEVEL: Record<Place, number> = { passing: 0, summary: 1, tag: 2, title: 3 };
const TIER_ORDER: Record<Tier, number> = { T1: 0, T2: 1, T3: 2, NOISE: 3 };
/** The most specific kind of follow first: a story appears once, under that one. */
const SPECIFIC: Record<string, number> = { person: 0, team: 1, competition: 2 };

export const level = (story: Story, follow: string): number => LEVEL[story.places[follow] ?? "passing"];
/** An article's time as a number. Sources write offsets differently, so text can't be compared. */
export const at = (iso?: string): number => (iso && Date.parse(iso)) || 0;
const newest = (a: Story, b: Story) => at(b.published) - at(a.published);
const best = <T extends string>(a: T | undefined, b: T, rank: Record<T, number>): T =>
  a === undefined || rank[b] > rank[a] ? b : a;

// ── one article ──────────────────────────────────────────────────────────────

export interface PhoneFollows {
  follows: (Follow & { active: boolean })[];
}

interface Scored {
  article: Article;
  places: Record<string, Place>;
  relevance: number;
  interests: string[];
}

/**
 * What the export says about a story, brought up to date with follows tapped on
 * this phone since: a new follow counts at once and a removed one stops.
 */
function scorer(personal: PhoneFollows | null) {
  const match = personal ? matcher(personal.follows.filter((f) => f.active)) : null;
  const removed = new Set(personal?.follows.filter((f) => !f.active).map((f) => f.id));
  const limits = new Map(personal?.follows.filter((f) => f.only?.length).map((f) => [f.id, f.only!]));
  return (article: Article): Scored => {
    const places: Record<string, Place> = { ...(article.follow_places ?? {}) };
    if (!article.follow_places) for (const id of article.follows ?? []) places[id] = "summary";
    let changed = false;
    for (const id of Object.keys(places)) {
      const only = limits.get(id);
      if (removed.has(id) || (only && !only.includes(article.category ?? ""))) {
        delete places[id];
        changed = true;
      }
    }
    if (match) {
      const found = match(article.title, article.enrich_summary ?? "", article.tags, article.category ?? "");
      for (const [id, place] of Object.entries(found)) {
        if (!places[id]) {
          places[id] = place;
          changed = true;
        }
      }
    }
    const interests = article.interests ?? [];
    let relevance = article.relevance ?? 0;
    if (changed) {
      relevance = Object.values(places).includes("title") ? 3 : Object.keys(places).length ? 2 : interests.length ? 1 : 0;
    }
    const all = Object.values(places);
    if (all.length && all.every((p) => p === "passing")) relevance = interests.length ? 1 : 0;
    return { article, places, relevance, interests };
  };
}

/** The follows one article names, brought up to date with this phone's taps. */
export function follower(personal: PhoneFollows | null): (a: Article) => string[] {
  const score = scorer(personal);
  return (a) => Object.keys(score(a).places);
}

// ── one event, once ──────────────────────────────────────────────────────────

const STOP = new Set(
  ("a an and are as at after amid be been but by can could for from has have he her his how into is it its live may more " +
    "new news not now of on or our out over report reports say says said she should than that the their them they this to " +
    "up us was were what when where which who why will with would you your about against first last next year week day " +
    "today watch video update updates latest here set back just one two three").split(" "),
);

const words = (text: string): string[] =>
  normalise(text)
    .split(" ")
    .filter((w) => w.length > 2 && !STOP.has(w))
    .map((w) => w.replace(/(es|s|ed|ing)$/, "").slice(0, 7));

/** Words too common in headlines to show two stories are about the same thing. */
const GENERIC = new Set(
  words(
    "house senate pass bill court government president minister leader state vote deal plan talks officials police " +
      "company market stocks shares record season final win beat loss draw league world",
  ),
);

interface Profile {
  title: Set<string>;
  tags: Set<string>;
  vector: Map<string, number>;
  size: number;
  time: number;
}

function profiles(articles: Article[]): Profile[] {
  const raw = articles.map((a) => ({
    title: new Set(words(a.title)),
    body: new Set(words(a.enrich_summary ?? "")),
    tags: new Set((a.tags ?? []).map(normalise)),
    time: Date.parse(a.published_at ?? a.fetched_at) || 0,
  }));
  const seen = new Map<string, number>();
  for (const r of raw) {
    for (const w of new Set([...r.title, ...r.body])) seen.set(w, (seen.get(w) ?? 0) + 1);
  }
  const n = raw.length + 1;
  return raw.map((r) => {
    const vector = new Map<string, number>();
    const add = (word: string, weight: number) => {
      const rare = Math.log(n / (1 + (seen.get(word) ?? 0)));
      vector.set(word, Math.max(vector.get(word) ?? 0, weight * rare));
    };
    for (const w of r.body) add(w, 1);
    for (const w of r.title) add(w, 2);
    const size = Math.sqrt([...vector.values()].reduce((s, v) => s + v * v, 0));
    return { title: r.title, tags: r.tags, vector, size, time: r.time };
  });
}

function cosine(a: Profile, b: Profile): number {
  let dot = 0;
  for (const [word, weight] of a.vector) dot += weight * (b.vector.get(word) ?? 0);
  return a.size && b.size ? dot / (a.size * b.size) : 0;
}

const shared = (a: Set<string>, b: Set<string>) => [...a].filter((x) => b.has(x)).length;

/** Two reports of one event: close wording, with headline words or tags in common. */
function sameEvent(a: Profile, b: Profile): boolean {
  if (Math.abs(a.time - b.time) > 36 * 3_600_000) return false;
  const headline = shared(a.title, new Set([...b.title].filter((w) => !GENERIC.has(w))));
  const tags = shared(a.tags, b.tags);
  if (!headline && tags < 2) return false;
  const alike = cosine(a, b);
  if (alike >= 0.34) return true;
  if (headline >= 2 && tags >= 1 && alike >= 0.2) return true;
  return headline >= 3 && alike >= 0.17;
}

/**
 * Groups of articles about one event. The private site's cards come grouped by the PC
 * and are left as they are. For the rest (the demo, older months, a morning the PC
 * didn't finish): the pipeline's clusters, then close ones joined.
 */
export function group(articles: Article[]): Article[][] {
  const settled = new Map<string, Article[]>();
  const clusters = new Map<string, Article[]>();
  for (const a of articles) {
    const key = a.cluster_id || a.id;
    const into = a.grouped ? settled : clusters;
    const list = into.get(key);
    if (list) list.push(a);
    else into.set(key, [a]);
  }
  // Biggest and most important first, so each later one is compared with good leads.
  const ordered = [...clusters.values()].sort(
    (x, y) => TIER_ORDER[x[0].tier] - TIER_ORDER[y[0].tier] || y.length - x.length,
  );
  const prof = profiles(ordered.map((c) => c[0]));
  const groups: { leads: number[]; members: Article[] }[] = [];
  ordered.forEach((cluster, i) => {
    // The first few clusters of a group speak for it: more would chain stories together.
    const home = groups.find((g) => g.leads.some((lead) => sameEvent(prof[lead], prof[i])));
    if (home) {
      home.members.push(...cluster);
      if (home.leads.length < 3) home.leads.push(i);
    } else {
      groups.push({ leads: [i], members: [...cluster] });
    }
  });
  return [...settled.values(), ...groups.map((g) => g.members)];
}

// ── stories ──────────────────────────────────────────────────────────────────

const paid = (a: Article) => (a.access ? 1 : 0);

/**
 * One entry per event. `hidden` is the owner's mutes; a T1 story is never hidden.
 * A report that isn't muted leads, so muting one outlet doesn't fold an event
 * others cover. The story keeps the best tier of its reports.
 */
export function buildStories(
  articles: Article[],
  personal: PhoneFollows | null = null,
  hidden: (a: Article) => boolean = () => false,
): Story[] {
  const visible = articles.filter((a) => a.tier !== "NOISE" && (a.tier === "T1" || !hidden(a)));
  const score = scorer(personal);
  return group(visible).map((members) => {
    const scored = members.map(score);
    const lead = [...members].sort(
      (a, b) =>
        Number(hidden(a)) - Number(hidden(b)) ||
        TIER_ORDER[a.tier] - TIER_ORDER[b.tier] ||
        paid(a) - paid(b) ||
        (b.cluster_size ?? 1) - (a.cluster_size ?? 1) ||
        at(b.published_at) - at(a.published_at),
    )[0];
    const places: Record<string, Place> = {};
    const headlines: Record<string, Article> = {};
    for (const s of scored) {
      for (const [id, place] of Object.entries(s.places)) {
        places[id] = best(places[id], place, LEVEL);
        if (place === "title") headlines[id] ??= s.article;
      }
    }
    return {
      id: lead.id,
      lead,
      members,
      tier: members.reduce<Tier>((t, m) => (TIER_ORDER[m.tier] < TIER_ORDER[t] ? m.tier : t), lead.tier),
      outlets: [...new Set(members.flatMap((m) => [m.feed_name, ...(m.cluster_sources ?? [])]))],
      places,
      headlines,
      relevance: Math.max(...scored.map((s) => s.relevance)),
      interests: [...new Set(scored.flatMap((s) => s.interests))],
      published: lead.published_at ?? lead.fetched_at,
      arrived: members.map((m) => m.fetched_at).sort()[0],
    };
  });
}

// ── home ─────────────────────────────────────────────────────────────────────

export interface Picked {
  top: Story[];
  rest: Story[];
}

/**
 * Four places for Critical stories and the last for the best Notable one, so a
 * heavy day can't crowd every Notable story out. If either runs short the other
 * fills in. Within a tier: more outlets first, then newest. A story is Critical
 * if any report in it is.
 */
export function mustKnow(stories: Story[], limit = 5): Picked {
  const ranked = (tier: Tier) =>
    stories.filter((s) => s.tier === tier).sort((a, b) => b.outlets.length - a.outlets.length || newest(a, b));
  const critical = ranked("T1");
  const notable = ranked("T2");
  const forNotable = Math.min(notable.length, limit - Math.min(critical.length, limit - 1));
  const forCritical = Math.min(critical.length, limit - forNotable);
  return {
    top: [...critical.slice(0, forCritical), ...notable.slice(0, forNotable)],
    rest: [...critical.slice(forCritical), ...notable.slice(forNotable)],
  };
}

export interface TeamGroup {
  follow: FollowInfo;
  items: { story: Story; article: Article }[];
}

/** The follow a story is filed under: the most specific one it is really about. */
export function mainFollow(story: Story, follows: FollowInfo[]): FollowInfo | undefined {
  return follows
    .filter((f) => level(story, f.id) > 0)
    .sort((a, b) =>
      Number(level(story, b.id) > 1) - Number(level(story, a.id) > 1) ||
      (SPECIFIC[a.kind] ?? 3) - (SPECIFIC[b.kind] ?? 3) ||
      level(story, b.id) - level(story, a.id))[0];
}

/**
 * Teams and players with news. Every one gets a story before any gets a second,
 * up to `each` per follow and `limit` in all. A story only mentioning the name in
 * its summary shows only when that follow has nothing better.
 */
export function yourTeams(
  stories: Story[],
  follows: FollowInfo[],
  shown: ReadonlySet<string>,
  limit = 10,
  each = 3,
): { groups: TeamGroup[]; rest: Story[] } {
  const teams = follows.filter((f) => f.kind in SPECIFIC);
  const pool = stories.filter((s) => !shown.has(s.id) && s.relevance >= 2 && mainFollow(s, teams));
  const byFollow = new Map<FollowInfo, Story[]>();
  for (const story of pool) {
    const follow = mainFollow(story, teams)!;
    byFollow.set(follow, [...(byFollow.get(follow) ?? []), story]);
  }
  for (const [follow, list] of byFollow) {
    list.sort((a, b) => level(b, follow.id) - level(a, follow.id) || b.outlets.length - a.outlets.length || newest(a, b));
    if (level(list[0], follow.id) > 1) byFollow.set(follow, list.filter((s) => level(s, follow.id) > 1));
  }
  const order = [...byFollow].sort(
    ([a, x], [b, y]) =>
      Number(a.kind === "competition") - Number(b.kind === "competition") ||
      level(y[0], b.id) - level(x[0], a.id) ||
      y.length - x.length ||
      a.label.localeCompare(b.label),
  );
  const taken = new Map<string, TeamGroup>();
  const used = new Set<string>();
  let total = 0;
  for (let round = 0; round < each; round++) {
    for (const [follow, list] of order) {
      const story = list[round];
      if (!story || total >= limit) continue;
      const entry = taken.get(follow.id) ?? { follow, items: [] };
      const named = story.headlines[follow.id];
      const leadNames = story.headlines[follow.id] === story.lead;
      entry.items.push({ story, article: named && !leadNames ? named : story.lead });
      taken.set(follow.id, entry);
      used.add(story.id);
      total++;
    }
  }
  return {
    groups: order.map(([f]) => taken.get(f.id)).filter((g): g is TeamGroup => !!g),
    rest: pool.filter((s) => !used.has(s.id)),
  };
}

export interface ForYouStory {
  story: Story;
  /** The follow or interest it is here for: an id and the words to show. */
  key: string;
  label: string;
  /** Private site: the headline it is close to, when it has a reading place. */
  because?: string;
}

/**
 * Relevance 1 or more. Order: relevance level, then what this phone has learned,
 * then outlets, then newest; learning never moves a story between levels. At most
 * `perInterest` of one follow or interest in the first `limit`.
 *
 * `because` names what a story is close to. The best `readPlaces` of those are
 * marked: they join even with no follow or interest (as the lowest level) and go
 * first within their level.
 */
export function forYou(
  stories: Story[],
  options: {
    follows: FollowInfo[];
    shown: ReadonlySet<string>;
    /** Follows that already have a group under Your teams. */
    grouped: ReadonlySet<string>;
    interestLabel: (key: string) => string;
    learned?: (a: Article) => number;
    limit?: number;
    perInterest?: number;
    because?: (s: Story) => string | undefined;
    readPlaces?: number;
  },
): { top: ForYouStory[]; rest: ForYouStory[] } {
  const {
    follows, shown, grouped, interestLabel, learned = () => 0, limit = 10, perInterest = 3,
    because = () => undefined, readPlaces = 3,
  } = options;
  const all = stories
    .filter((s) => !shown.has(s.id))
    .filter((s) => !Object.keys(s.places).some((id) => grouped.has(id) && level(s, id) > 0))
    .map((story) => ({ story, learned: Math.round(learned(story.lead) * 2) / 2, because: because(story) }));
  type Entry = (typeof all)[number];
  const order = (marked: (x: Entry) => boolean) => (a: Entry, b: Entry) =>
    Math.max(Math.round(b.story.relevance), marked(b) ? 1 : 0) -
      Math.max(Math.round(a.story.relevance), marked(a) ? 1 : 0) ||
    Number(marked(b)) - Number(marked(a)) ||
    b.learned - a.learned ||
    b.story.outlets.length - a.story.outlets.length ||
    newest(a.story, b.story);
  const close = all.filter((x) => x.because !== undefined);
  const marked = new Set(close.sort(order(() => true)).slice(0, readPlaces));
  const pool = all
    .filter((x) => x.story.relevance >= 1 || marked.has(x))
    .sort(order((x) => marked.has(x)))
    .map((x): ForYouStory => {
      const { story } = x;
      const follow = mainFollow(story, follows);
      const interest = story.interests[0] ?? story.lead.niches?.[0] ?? "";
      const why = marked.has(x) ? { because: x.because } : {};
      return follow
        ? { story, key: follow.id, label: follow.label, ...why }
        : {
            story, key: interest || (marked.has(x) ? "because" : ""),
            label: interest ? interestLabel(interest) : "", ...why,
          };
    });
  const top: ForYouStory[] = [];
  const rest: ForYouStory[] = [];
  const count = new Map<string, number>();
  for (const item of pool) {
    const used = count.get(item.key) ?? 0;
    if (top.length < limit && used < perInterest) {
      top.push(item);
      count.set(item.key, used + 1);
    } else {
      rest.push(item);
    }
  }
  return { top, rest };
}

// ── sections ─────────────────────────────────────────────────────────────────

export const SECTIONS = [
  { key: "world", label: "World" },
  { key: "politics", label: "Politics" },
  { key: "sports", label: "Sports" },
  { key: "entertainment", label: "Entertainment" },
  { key: "games", label: "Games" },
  { key: "technology", label: "Tech" },
  { key: "finance", label: "Markets" },
] as const;

export type SectionKey = (typeof SECTIONS)[number]["key"];

/** The section tabs to show: all of them, unless the reader's own settings name theirs. */
export const sectionTabs = (order: string[], own?: string[]): string[] =>
  own ? order.filter((key) => own.includes(key)) : order;

export function sectionOf(story: Story): SectionKey {
  const category = story.lead.category;
  return SECTIONS.find((s) => s.key === category)?.key ?? "world";
}

/** A Top strip only when at least three stories have two or more outlets. */
export function section(stories: Story[], key: SectionKey): { top: Story[]; latest: Story[] } {
  const inside = stories.filter((s) => sectionOf(s) === key).sort(newest);
  const covered = inside
    .filter((s) => s.outlets.length >= 2)
    .sort((a, b) => b.outlets.length - a.outlets.length || newest(a, b));
  const top = covered.length >= 3 ? covered.slice(0, 3) : [];
  return { top, latest: inside.filter((s) => !top.includes(s)) };
}

/** "New": it reached the app after the last visit ended. */
export const isNew = (story: Story, since: string | null): boolean =>
  since !== null && Date.parse(story.arrived) > Date.parse(since);

/** Why a story is where it is, in plain words. */
export function reasons(
  story: Story,
  options: { follows: FollowInfo[]; interestLabel: (key: string) => string; learned?: number },
): string[] {
  const out: string[] = [];
  const follow = mainFollow(story, options.follows);
  if (follow) out.push(`You follow ${follow.label}.`);
  const interest = story.interests[0];
  if (interest) out.push(`It matches your interest in ${options.interestLabel(interest)}.`);
  if ((options.learned ?? 0) > 0.5) out.push("You often open stories like this.");
  if (story.tier === "T1") out.push("It is rated Critical.");
  if (story.outlets.length > 1) out.push(`${story.outlets.length} outlets covered it.`);
  return out;
}
