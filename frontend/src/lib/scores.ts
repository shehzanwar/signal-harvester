// Which score cards Home shows, and what they say. No screen code here; tested
// in test/scores.test.ts on made-up matches.

export type MatchStatus = "scheduled" | "live" | "finished" | "off";
export type Source = "football-data" | "nba" | "nfl";

export interface Match {
  id: string;
  source: Source;
  kickoff: string;
  time_known: boolean;
  status: MatchStatus;
  detail: string;
  competition: string;
  home: string;
  away: string;
  home_score: number | null;
  away_score: number | null;
  /** {follow id: which side they are} */
  sides: Record<string, "home" | "away">;
}

export interface Update {
  status: MatchStatus;
  detail: string;
  home_score: number | null;
  away_score: number | null;
  updated_at: string;
}

export interface Place {
  position: number;
  name: string;
  team: string;
}

export interface Standing {
  position: number;
  name: string;
  points: number;
}

export interface Weekend {
  follows: string[];
  next: {
    name: string;
    sessions: { name: string; start: string; time_known: boolean }[];
    qualifying: Place[];
  } | null;
  last: { name: string; date: string; results: Place[] } | null;
  drivers: Standing[];
  constructors: Standing[];
}

interface Held<T> {
  fetched_at: string;
  ok: boolean;
  data: T;
}

export interface ScoresFile {
  generated_at: string;
  sources: Partial<Record<Source, Held<Match[]>>> & { f1?: Held<Weekend | null> };
}

export type Phase = "before" | "underway" | "after";

export interface Card {
  match: Match;
  /** The followed team this card is for. */
  follow: string;
  phase: Phase;
  /** When the score or fixture was last read from its source. */
  asOf: string;
}

const HOUR = 3_600_000;
const SOURCES: Source[] = ["football-data", "nba", "nfl"];
/** How long after kick-off a match can still be going (as in the Cloudflare function). */
const WINDOW: Record<Source, number> = { "football-data": 3.5 * HOUR, nba: 4 * HOUR, nfl: 5 * HOUR };
/** A source's last answer older than this says nothing any more. */
const STALE = 72 * HOUR;
/** A result stays for two days. */
const AFTER = 48 * HOUR;

/** Every match the morning file holds, brought up to date with the live answers. */
export function matches(file: ScoresFile, updates: Record<string, Update>, now: number) {
  return SOURCES.flatMap((source) => {
    const held = file.sources[source];
    if (!held) return [];
    return held.data.flatMap((match) => {
      const live = updates[match.id];
      const newer = live && Date.parse(live.updated_at) >= Date.parse(held.fetched_at);
      const asOf = newer ? live.updated_at : held.fetched_at;
      if (now - Date.parse(asOf) > STALE) return [];
      return [{ match: newer ? { ...match, ...live } : match, asOf }];
    });
  });
}

/** Is anyone followed playing now? Only then does the app keep asking every minute. */
export function anyOn(file: ScoresFile, updates: Record<string, Update>, now: number): boolean {
  return matches(file, updates, now).some(({ match }) => {
    const start = Date.parse(match.kickoff);
    return match.time_known && match.status !== "finished" && match.status !== "off" &&
      now >= start - 5 * 60_000 && now <= start + WINDOW[match.source];
  });
}

/** Where a match stands, or null when there is nothing honest to show. */
export function phase(match: Match, now: number): Phase | null {
  const start = Date.parse(match.kickoff);
  if (match.status === "finished") return now - start <= AFTER ? "after" : null;
  if (match.status === "off") return now <= start + 24 * HOUR ? "before" : null;
  // A date with no time yet is held at midday; keep it for the whole of that day.
  if (!match.time_known) return now < start + 12 * HOUR ? "before" : null;
  if (now < start) return match.status === "live" ? "underway" : "before";
  if (now <= start + WINDOW[match.source]) return "underway";
  // Over, but no final score was read: say so until the next morning brings it.
  return now - start <= 24 * HOUR ? "after" : null;
}

const RANK: Record<Phase, number> = { underway: 0, after: 1, before: 2 };

/**
 * One card per followed team: a match on now, else the newest result of the last
 * two days, else the next one. A match between two followed teams shows once.
 */
export function cards(
  file: ScoresFile, updates: Record<string, Update>, followed: ReadonlySet<string>, now: number,
): Card[] {
  const found: Card[] = [];
  for (const { match, asOf } of matches(file, updates, now)) {
    const at = phase(match, now);
    if (!at) continue;
    for (const follow of Object.keys(match.sides)) {
      if (followed.has(follow)) found.push({ match, follow, phase: at, asOf });
    }
  }
  const start = (c: Card) => Date.parse(c.match.kickoff);
  found.sort((a, b) =>
    RANK[a.phase] - RANK[b.phase] || (a.phase === "after" ? start(b) - start(a) : start(a) - start(b)));
  const teams = new Set<string>();
  const shown = new Set<string>();
  return found.filter((card) => {
    if (teams.has(card.follow) || shown.has(card.match.id)) return false;
    // The other followed side is covered by this card too.
    for (const side of Object.keys(card.match.sides)) if (followed.has(side)) teams.add(side);
    shown.add(card.match.id);
    return true;
  });
}

/** A team's other results, newest first, and its next fixtures, for a match's own page. */
export function teamMatches(
  file: ScoresFile, updates: Record<string, Update>, team: string, except: string, now: number, limit = 4,
): { results: Match[]; next: Match[] } {
  const own = matches(file, updates, now).map((m) => m.match)
    .filter((m) => m.id !== except && team in m.sides)
    .sort((a, b) => Date.parse(a.kickoff) - Date.parse(b.kickoff));
  return {
    results: own.filter((m) => m.status === "finished").reverse().slice(0, limit),
    next: own.filter((m) => m.status === "scheduled" && phase(m, now) === "before").slice(0, limit),
  };
}

/** The race weekend to show, if F1 is still followed and there is anything to say. */
export function weekend(file: ScoresFile, followed: ReadonlySet<string>, now: number): Weekend | null {
  const held = file.sources.f1;
  if (!held?.data || now - Date.parse(held.fetched_at) > STALE) return null;
  return held.data.follows.some((f) => followed.has(f)) ? held.data : null;
}

/** "Sat, Jan 9, 8:30 AM" in the phone's own zone; a date alone when the time isn't set. */
export function kickoffText(iso: string, timeKnown: boolean, timeZone?: string): string {
  return new Intl.DateTimeFormat("en-US", {
    weekday: "short", month: "short", day: "numeric",
    // A day with no time is held at midday UTC, so it reads as that day anywhere.
    ...(timeKnown ? { hour: "numeric", minute: "2-digit", timeZone } : { timeZone: "UTC" }),
  }).format(new Date(iso));
}

/** Stories about the followed team since kick-off, newest first. */
export function matchStories<T extends { follows?: string[]; published_at?: string | null; title: string }>(
  articles: T[], card: Card, limit = 3,
): T[] {
  const start = Date.parse(card.match.kickoff);
  return articles
    .filter((a) => Object.keys(card.match.sides).some((id) => a.follows?.includes(id)))
    .filter((a) => Date.parse(a.published_at ?? "") >= start)
    .sort((a, b) => Date.parse(b.published_at!) - Date.parse(a.published_at!))
    .slice(0, limit);
}
