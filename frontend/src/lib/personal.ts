// The owner's follows, mutes and weights on the phone: personal.json from the
// last export, plus the taps the PC had not pulled by then. The same rules as
// harvester/personal.py; tests/fixtures/follow_cases.json checks both.
import { covers, matcher, normalise, tappedFollow, type Follow } from "./follows.ts";

export interface Personal {
  pulled_at: string | null;
  follows: (Follow & { active: boolean })[];
  mutes: { tags: string[]; sources: string[] };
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
  /** The tapped story, when the phone knew it. */
  story?: { title: string; source: string; tags: string[] } | null;
}

const TAG_STEP = 0.25;
const FOLLOW_STEP = 0.25;
const SOURCE_STEP = 0.1;
const FADE_DAYS = 30;

const clamp = (x: number) => Math.max(-1, Math.min(1, x));

/** 1 for a tap made now, falling to 0 over FADE_DAYS. */
function fade(createdAt: string, now: Date): number {
  const age = (now.getTime() - Date.parse(createdAt)) / 86_400_000;
  return Number.isNaN(age) ? 0 : Math.max(0, Math.min(1, 1 - age / FADE_DAYS));
}

export function replay(base: Personal, taps: ReplayTap[], now = new Date()): Personal {
  const follows = base.follows.map((f) => ({ ...f }));
  const tags = new Set(base.mutes.tags);
  const sources = new Set(base.mutes.sources);
  const votes: { sign: number; tap: ReplayTap }[] = [];

  const inOrder = [...new Map(taps.map((t) => [t.id, t])).values()].sort((a, b) =>
    a.created_at === b.created_at
      ? a.id.localeCompare(b.id)
      : a.created_at < b.created_at ? -1 : 1,
  );
  for (const tap of inOrder) {
    const value = (tap.value ?? "").trim();
    const { action } = tap;
    if (action === "follow" || action === "unfollow") {
      const hit = follows.filter((f) => covers(f, value));
      for (const f of hit) f.active = action === "follow";
      const added = action === "follow" && !hit.length ? tappedFollow(value) : null;
      if (added) follows.push({ ...added, active: true });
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
    weights,
  };
}

/** Follow state of a tapped name or tag: is any current follow another way of writing it? */
export const isFollowed = (personal: Personal, name: string): boolean =>
  personal.follows.some((f) => f.active && covers(f, name));

/**
 * Hidden by a mute? A T1 story never is: a mute is about everyday noise, not
 * about missing something major.
 */
export function mutedByPersonal(
  article: { tier: string; feed_name: string; tags: string[] },
  personal: Personal,
): boolean {
  if (article.tier === "T1") return false;
  if (personal.mutes.sources.includes(article.feed_name)) return true;
  return article.tags.some((t) => personal.mutes.tags.includes(normalise(t)));
}
