// The edition line and the 5-minute briefing. Pure functions on stories, so
// the screens stay thin; tested in test/briefing.test.ts.
import { isNew, at, type Story } from "./home.ts";

export interface EditionCounts {
  critical: number;
  notable: number;
  /** Stories that arrived after the last visit ended; 0 on a first visit. */
  fresh: number;
}

/** What today's edition holds, for the one quiet line under the date. */
export function editionCounts(today: Story[], since: string | null): EditionCounts {
  return {
    critical: today.filter((s) => s.tier === "T1").length,
    notable: today.filter((s) => s.tier === "T2").length,
    fresh: today.filter((s) => isNew(s, since)).length,
  };
}

/** A story is read once any report in it has been opened. */
export const isRead = (story: Story, readIds: ReadonlySet<string>): boolean =>
  story.members.some((m) => readIds.has(m.id));

export const BRIEFING_CRITICAL = 7;
export const BRIEFING_NOTABLE = 3;
export const BRIEFING_FOLLOWING = 2;
/** About how many stories a reader gets through a minute. */
const PER_MINUTE = 3;

export interface Briefing {
  /** Unread Critical stories, then anything updated (later), then the rest. */
  critical: Story[];
  /** Hook for B3: stories read before that have since changed. Empty until then. */
  updated: Story[];
  notable: Story[];
  following: Story[];
  all: Story[];
  minutes: number;
}

const byOutlets = (a: Story, b: Story) => b.outlets.length - a.outlets.length || at(b.published) - at(a.published);
/** Named in the headline or tags of a follow, not just in passing. */
const followed = (s: Story) => Object.values(s.places).some((p) => p === "title" || p === "tag");

/**
 * Unread Critical first, then the Notable stories with the most outlets, then
 * one or two from Following. Read stories drop out, so this differs from the
 * tier view, which keeps them.
 */
export function briefing(
  today: Story[],
  readIds: ReadonlySet<string>,
  updated: Story[] = [],
): Briefing {
  const shownAsUpdated = new Set(updated.map((s) => s.id));
  const unread = today.filter((s) => !isRead(s, readIds) && !shownAsUpdated.has(s.id));
  const critical = unread.filter((s) => s.tier === "T1").sort(byOutlets).slice(0, BRIEFING_CRITICAL);
  const notable = unread.filter((s) => s.tier === "T2").sort(byOutlets).slice(0, BRIEFING_NOTABLE);
  const taken = new Set([...critical, ...notable].map((s) => s.id));
  const following = unread
    .filter((s) => !taken.has(s.id) && s.tier !== "NOISE" && followed(s))
    .sort((a, b) => b.relevance - a.relevance || byOutlets(a, b))
    .slice(0, BRIEFING_FOLLOWING);
  const all = [...critical, ...updated, ...notable, ...following];
  return { critical, updated, notable, following, all, minutes: Math.max(1, Math.round(all.length / PER_MINUTE)) };
}
