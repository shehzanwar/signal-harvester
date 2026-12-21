// "New" and "Rising" labels for story groups, counted from the outlets already in
// the export: no AI, nothing stored. Tested in test/momentum.test.ts.
import type { Article } from "../types";
import { at, group } from "./home.ts";

/** The numbers behind the labels. Change them here. */
export const MOMENTUM = {
  /** The length of "now" and of "before" for the count: hours. */
  windowHours: 24,
  /** New: a group with no report before the last window, covered by at least this many outlets. */
  newMinOutlets: 2,
  /** Rising: at least this many outlets now... */
  risingMinOutlets: 3,
  /** ...and at least this many times the outlets of the window before. */
  risingFactor: 2,
  /** Reports older than this many days aren't loaded into the grouping. */
  lookbackDays: 7,
};

export type Momentum = "new" | "rising";
export type Config = typeof MOMENTUM;

const HOUR = 3_600_000;
const when = (a: Article) => at(a.published_at) || at(a.fetched_at);

/** Label for each article that belongs to a group worth marking, by article id. */
export function momentum(articles: Article[], now: number, config: Config = MOMENTUM): Map<string, Momentum> {
  const span = config.windowHours * HOUR;
  const pool = articles.filter((a) => a.tier !== "NOISE" && now - when(a) <= config.lookbackDays * 24 * HOUR && when(a) <= now);
  const labels = new Map<string, Momentum>();
  for (const members of group(pool)) {
    const lately = new Set<string>();
    const before = new Set<string>();
    let earlier = false;
    for (const a of members) {
      const age = now - when(a);
      const outlets = [a.feed_name, ...(a.cluster_sources ?? [])];
      if (age <= span) outlets.forEach((o) => lately.add(o));
      else if (age <= 2 * span) outlets.forEach((o) => before.add(o));
      if (age > span) earlier = true;
    }
    const label: Momentum | null =
      !earlier && lately.size >= config.newMinOutlets ? "new"
      : lately.size >= config.risingMinOutlets && lately.size >= config.risingFactor * before.size ? "rising"
      : null;
    if (label) for (const a of members) labels.set(a.id, label);
  }
  return labels;
}
