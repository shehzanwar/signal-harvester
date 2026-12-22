// "This week": the next 7 calendar days of fixtures and race sessions, and the
// calendar file for one of them. No screen code here; tested in test/week.test.ts.
//
// Days are the phone's own calendar days (never now + 168 hours), so a week that
// holds a clock change still has 7 days and nothing lands on the wrong one.
import { matches, type ScoresFile, type Update, type Weekend } from "./scores.ts";

export interface WeekEntry {
  /** Stable: also the calendar event's id, so adding it twice doesn't double it. */
  id: string;
  kind: "match" | "f1" | "briefing";
  title: string;
  /** The competition, or the grand prix. */
  where: string;
  start: string;
  /** False when the source has a date and no time yet: held at midday UTC. */
  timeKnown: boolean;
  minutes: number;
  /** Local calendar day, "2027-03-14". */
  day: string;
  /** Where the entry opens: a match, or a story for entries from briefings. */
  to: { screen: string; arg: string };
}

export const WEEK_DAYS = 7;
const MINUTES = { "football-data": 120, nba: 150, nfl: 210 } as const;
const SESSION_MINUTES: Record<string, number> = { Race: 120 };

/** "2027-03-14" for the instant, on the calendar of `timeZone` (the phone's by default). */
export function dayKey(ms: number, timeZone?: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" })
    .format(new Date(ms));
}

/** A calendar day moved by whole days, with no clock in it, so clock changes can't matter. */
export function addDays(key: string, days: number): string {
  const [y, m, d] = key.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10);
}

function entryDay(start: string, timeKnown: boolean, timeZone?: string): string {
  // A day with no time is held at midday UTC: it is that UTC date everywhere.
  return timeKnown ? dayKey(Date.parse(start), timeZone) : start.slice(0, 10);
}

function races(race: Weekend | null): WeekEntry[] {
  if (!race?.next) return [];
  const next = race.next;
  return next.sessions.map((s) => ({
    id: `f1:${next.name}:${s.name}`,
    kind: "f1" as const,
    title: `${next.name}: ${s.name}`,
    where: "Formula 1",
    start: s.start,
    timeKnown: s.time_known,
    minutes: SESSION_MINUTES[s.name] ?? 60,
    day: "",
    to: { screen: "match", arg: `f1:${next.name}` },
  }));
}

/**
 * Entries for today and the six days after it. Past ones are left out, and so is
 * anything not at an exact day. `extra` is where entries from briefings'
 * "What's next" will join, once there are any: they only need an exact day.
 */
export function weekEntries(
  file: ScoresFile,
  updates: Record<string, Update>,
  followed: ReadonlySet<string>,
  now: number,
  timeZone?: string,
  extra: WeekEntry[] = [],
  /** How many calendar days, today included. */
  days = WEEK_DAYS,
): WeekEntry[] {
  const first = dayKey(now, timeZone);
  const last = addDays(first, days - 1);
  const found: WeekEntry[] = [];
  for (const { match } of matches(file, updates, now)) {
    if (match.status === "finished" || match.status === "off") continue;
    if (!Object.keys(match.sides).some((id) => followed.has(id))) continue;
    found.push({
      id: match.id,
      kind: "match",
      title: `${match.home} v ${match.away}`,
      where: match.competition,
      start: match.kickoff,
      timeKnown: match.time_known,
      minutes: MINUTES[match.source],
      day: "",
      to: { screen: "match", arg: match.id },
    });
  }
  const f1 = file.sources.f1;
  if (f1?.data?.follows.some((f) => followed.has(f))) found.push(...races(f1.data));

  return [...found, ...extra]
    .map((e) => ({ ...e, day: e.day || entryDay(e.start, e.timeKnown, timeZone) }))
    .filter((e) => e.day >= first && e.day <= last)
    // Earlier today is past. A day with no time yet is still ahead until its day is over.
    .filter((e) => !e.timeKnown || Date.parse(e.start) >= now)
    .sort((a, b) => a.day.localeCompare(b.day) || Number(a.timeKnown) - Number(b.timeKnown) || a.start.localeCompare(b.start))
    .filter((e, i, all) => all.findIndex((o) => o.id === e.id) === i);
}

// ── the calendar file ───────────────────────────────────────────────────────

const stamp = (ms: number) => new Date(ms).toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
const escape = (s: string) => s.replace(/\\/g, "\\\\").replace(/;/g, "\\;").replace(/,/g, "\\,").replace(/\r?\n/g, "\\n");

/** Lines over 75 bytes continue on the next line after a space; cut on characters, not bytes. */
function fold(line: string): string[] {
  const out: string[] = [];
  let current = "";
  let bytes = 0;
  const limit = (n: number) => (n === 0 ? 75 : 74);
  for (const ch of line) {
    const size = new TextEncoder().encode(ch).length;
    if (bytes + size > limit(out.length)) {
      out.push(current);
      current = "";
      bytes = 0;
    }
    current += ch;
    bytes += size;
  }
  out.push(current);
  return out.map((l, i) => (i ? ` ${l}` : l));
}

/**
 * One event as an .ics file. A timed entry is written in UTC, which every calendar
 * moves to its own zone, clock changes included. A day with no time is an all-day
 * event on that date.
 */
export function ics(entry: WeekEntry, madeAt: number): string {
  const start = Date.parse(entry.start);
  const when = entry.timeKnown
    ? [`DTSTART:${stamp(start)}`, `DTEND:${stamp(start + entry.minutes * 60_000)}`]
    : [`DTSTART;VALUE=DATE:${entry.start.slice(0, 10).replace(/-/g, "")}`,
       `DTEND;VALUE=DATE:${addDays(entry.start.slice(0, 10), 1).replace(/-/g, "")}`];
  const lines = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//Signal Harvester//This week//EN",
    "CALSCALE:GREGORIAN",
    "BEGIN:VEVENT",
    `UID:${entry.id}@signal-harvester`,
    `DTSTAMP:${stamp(madeAt)}`,
    ...when,
    `SUMMARY:${escape(entry.title)}`,
    `DESCRIPTION:${escape(entry.where)}${entry.timeKnown ? "" : "\\nTime not announced yet"}`,
    "END:VEVENT",
    "END:VCALENDAR",
  ];
  return lines.flatMap(fold).join("\r\n") + "\r\n";
}

export const icsName = (entry: WeekEntry): string =>
  `${entry.title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60) || "event"}.ics`;
