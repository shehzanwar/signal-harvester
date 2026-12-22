// The owner's follows, mutes and weights on the phone: personal.json from the
// last export, plus the taps the PC had not pulled by then. The same rules as
// harvester/personal.py and saves.py; tests/fixtures/follow_cases.json checks both.
import { covers, matcher, normalise, tappedFollow, type Follow } from "./follows.ts";
import { MAX_STORIES, storyFromTap, type StoryDef } from "./stories.ts";

export interface Personal {
  pulled_at: string | null;
  follows: (Follow & { active: boolean })[];
  mutes: { tags: string[]; sources: string[] };
  /** Article ids. Absent in data built before saves were kept. */
  saved?: string[];
  /** Followed stories. Absent in data built before there were any. */
  stories?: StoryDef[];
  weights: {
    tags: Record<string, number>;
    follows: Record<string, number>;
    sources: Record<string, number>;
  };
}

export interface ReplayTap {
  id: string;
  action: string;
  value: string | null;
  created_at: string;
  article_id?: string | null;
  /** The tapped story, when the phone knew it. */
  story?: { title: string; source: string; tags: string[] } | null;
}

const TAG_STEP = 0.25;
const FOLLOW_STEP = 0.25;
const SOURCE_STEP = 0.1;
const FADE_DAYS = 30;
export const MAX_ALSO = 3;

const clamp = (x: number) => Math.max(-1, Math.min(1, x));

/** 1 for a tap made now, falling to 0 over FADE_DAYS. */
function fade(createdAt: string, now: Date): number {
  const age = (now.getTime() - Date.parse(createdAt)) / 86_400_000;
  return Number.isNaN(age) ? 0 : Math.max(0, Math.min(1, 1 - age / FADE_DAYS));
}

/** The taps that still count, oldest first: each once, without the undone ones. */
export function liveTaps<T extends ReplayTap>(taps: T[]): T[] {
  const unique = [...new Map(taps.map((t) => [t.id, t])).values()];
  const undone = new Set(unique.filter((t) => t.action === "undo").map((t) => t.value));
  return unique
    .filter((t) => t.action !== "undo" && !undone.has(t.id))
    .sort((a, b) =>
      a.created_at === b.created_at
        ? a.id.localeCompare(b.id)
        : a.created_at < b.created_at ? -1 : 1,
    );
}

const strings = (v: unknown): string[] =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === "string").map((x) => x.trim()) : [];

/** {"name": follow, "also": [...], "only": [...]}, replacing the last. Damaged ones are skipped. */
function applySettings(follows: Personal["follows"], value: string): void {
  let data: { name?: unknown; also?: unknown; only?: unknown };
  try {
    data = JSON.parse(value) ?? {};
  } catch {
    return;
  }
  const name = data.name;
  if (typeof name !== "string") return;
  const also = [...new Set(strings(data.also).map(normalise).filter((a) => a.length >= 3))].slice(0, MAX_ALSO);
  const only = strings(data.only).filter(Boolean);
  // Its own id first, then a follow with that name of its own, before one that was
  // only given it as another name.
  const own = follows.filter((f) => f.id === name);
  const named = own.length ? own : follows.filter((f) => covers(f, name, false));
  for (const f of named.length ? named : follows.filter((f) => covers(f, name))) {
    if (also.length) f.also = also;
    else delete f.also;
    if (only.length) f.only = only;
    else delete f.only;
  }
}

export function replay(base: Personal, taps: ReplayTap[], now = new Date()): Personal {
  const follows = base.follows.map((f) => ({ ...f }));
  const tags = new Set(base.mutes.tags);
  const sources = new Set(base.mutes.sources);
  const saved = new Set(base.saved);
  const votes: { sign: number; tap: ReplayTap }[] = [];
  const settings: string[] = [];
  const stories = new Map((base.stories ?? []).map((s) => [s.id, s]));

  for (const tap of liveTaps(taps)) {
    const value = (tap.value ?? "").trim();
    const { action } = tap;
    if (action === "follow" || action === "unfollow") {
      const hit = follows.filter((f) => covers(f, value));
      for (const f of hit) f.active = action === "follow";
      const added = action === "follow" && !hit.length ? tappedFollow(value) : null;
      if (added) follows.push({ ...added, active: true });
    } else if (action === "follow_story") {
      const story = storyFromTap(value, tap.created_at);
      const held = story && stories.get(story.id);
      if (story && (held || stories.size < MAX_STORIES)) {
        stories.set(story.id, held ? { ...story, since: held.since } : story);
      }
    } else if (action === "unfollow_story") {
      stories.delete(value);
    } else if (action === "follow_settings") {
      settings.push(value);
    } else if (action === "save" && tap.article_id) {
      saved.add(tap.article_id);
    } else if (action === "unsave" && tap.article_id) {
      saved.delete(tap.article_id);
    } else if (action === "more" || action === "less") {
      votes.push({ sign: action === "more" ? 1 : -1, tap });
    } else if (action === "mute_topic" && value.includes(",")) {
      // Muting used to send every tag on the story: that is a "less", not a mute.
      votes.push({ sign: -1, tap });
    } else if (action === "mute_topic" && normalise(value)) {
      tags.add(normalise(value));
    } else if (action === "unmute_topic") {
      tags.delete(normalise(value));
    } else if (action === "mute_source" && value) {
      sources.add(value);
    } else if (action === "unmute_source") {
      sources.delete(value);
    }
  }

  // After the follows are settled: a follow and its settings are tapped in one go.
  for (const value of settings) applySettings(follows, value);

  const weights = {
    tags: { ...base.weights.tags },
    follows: { ...base.weights.follows },
    sources: { ...base.weights.sources },
  };
  const add = (to: Record<string, number>, key: string, by: number) => {
    const next = Math.round(clamp((to[key] ?? 0) + by) * 10_000) / 10_000;
    if (next) to[key] = next;
    else delete to[key];
  };
  const match = matcher(follows.filter((f) => f.active));
  // Summed per key before clamping, as the PC does.
  const sums = { tags: {}, follows: {}, sources: {} } as Personal["weights"];
  const sum = (to: Record<string, number>, key: string, by: number) => {
    to[key] = (to[key] ?? 0) + by;
  };
  for (const { sign, tap } of votes) {
    const weight = sign * fade(tap.created_at, now);
    if (!tap.story || !weight) continue;
    for (const tag of new Set(tap.story.tags.map(normalise).filter(Boolean))) {
      sum(sums.tags, tag, weight * TAG_STEP);
    }
    for (const id of Object.keys(match(tap.story.title, "", tap.story.tags))) {
      sum(sums.follows, id, weight * FOLLOW_STEP);
    }
    if (tap.story.source) sum(sums.sources, tap.story.source, weight * SOURCE_STEP);
  }
  for (const kind of ["tags", "follows", "sources"] as const) {
    for (const [key, by] of Object.entries(sums[kind])) add(weights[kind], key, by);
  }

  return {
    pulled_at: base.pulled_at,
    follows,
    mutes: { tags: [...tags].sort(), sources: [...sources].sort() },
    // Left absent for older data: the phone's own list is then the only one.
    ...(base.saved && { saved: [...saved].sort() }),
    stories: [...stories.values()],
    weights,
  };
}

/** Follow state of a tapped name or tag: is any current follow another way of writing it? */
export const isFollowed = (personal: Personal, name: string): boolean =>
  personal.follows.some((f) => f.active && covers(f, name));

/**
 * What a mute names in this story: a tag, the source or a word; null when nothing
 * is muted. With the owner's data, its mutes replace this phone's own muted tags,
 * so unmuting on one device counts on all of them. Muted words stay on the phone.
 */
export function muteReason(
  article: { feed_name: string; title: string; tags: string[]; enrich_summary?: string },
  personal: Personal | null,
  local: { mutedTags: string[]; mutedKeywords: string[] },
): string | null {
  if (personal?.mutes.sources.includes(article.feed_name)) return article.feed_name;
  const muted = new Set(personal ? personal.mutes.tags : local.mutedTags.map(normalise));
  const tag = article.tags.find((t) => muted.has(normalise(t)));
  if (tag) return tag.replace(/_/g, " ");
  const text = `${article.title} ${article.enrich_summary ?? ""}`.toLowerCase();
  return local.mutedKeywords.find((k) => k && text.includes(k.toLowerCase())) ?? null;
}
