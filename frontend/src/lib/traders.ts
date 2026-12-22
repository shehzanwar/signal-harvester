// Who traded the most (private site only). harvester/disclosures/traders.py adds the
// totals up on the PC; here the owner's "Always show" and "Hide" are applied, so a tap
// counts at once. A total is the bottom of each reported range: always "at least".

import type { ReplayTap } from "./personal.ts";
import { liveTaps } from "./personal.ts";

export type Pin = "show" | "hide";

export interface Trade {
  action: "buy" | "sell" | "exchange";
  partial: boolean;
  option: boolean;
  amount: string;
  traded: string;
  days: number | null;
  late: boolean;
  owner: string;
  note: string;
  public: string;
  url: string;
}

export interface Company {
  name: string;
  ticker: string | null;
  total: number;
  trades: Trade[];
}

/** One person's lots of one company in one report, or a report that couldn't be read. */
export interface NewLine {
  public: string;
  url: string;
  report?: boolean;
  name?: string;
  ticker?: string | null;
  action?: "buy" | "sell";
  option?: boolean;
  total?: number;
  lots?: number;
  owner?: string;
  /** The first and last day of those trades. */
  first?: string;
  last?: string;
}

/** A line in no total, and why. */
export interface Uncounted extends Trade {
  name: string;
  why: string;
}

export interface Trader {
  id: string;
  /** Also the ids of a seat they held before. */
  ids: string[];
  chamber: "house" | "senate" | "exec";
  name: string;
  party: string;
  state: string;
  role: string;
  /** Shown apart, above the ordered ten, with larger trades only. */
  president: boolean;
  /** Null for the executive branch other than the President. */
  total: number | null;
  trades: number;
  uncounted: Uncounted[];
  /** The President's smaller trades, in neither list here. */
  smaller: number;
  /** Scanned or unclear reports, whose trades are in no total. */
  unread: number;
  largest: { amount: string; name: string; ticker: string | null } | null;
  latest: string;
  companies: Company[];
  new: NewLine[];
  /** The keys of their filings in the full list, such as "house:20012345". */
  reports: string[];
}

export interface Together {
  name: string;
  ticker: string | null;
  action: "buy" | "sell";
  members: number;
  latest: string;
}

export interface TradersFile {
  generated_at: string;
  /** Where the window starts, and where what has been read starts. */
  since: string;
  from: string;
  complete: boolean;
  sources: string[];
  count: number;
  new_lines: number;
  president_new_lines: number;
  president_min: number;
  /** The day of the executive-branch data, "" without it. */
  exec_as_of: string;
  pins: Record<string, Pin>;
  pulled_at: string | null;
  together: Together[];
  people: Trader[];
}

const PIN_ACTIONS: Record<string, Pin | ""> = { show_trader: "show", hide_trader: "hide", reset_trader: "" };

/** The PC's pins with this phone's later taps on top. */
export function pinsNow(file: TradersFile, taps: ReplayTap[]): Record<string, Pin> {
  const pins: Record<string, Pin | ""> = { ...file.pins };
  for (const tap of liveTaps(taps)) {
    const pin = PIN_ACTIONS[tap.action];
    if (pin !== undefined && tap.value) pins[tap.value] = pin;
  }
  return Object.fromEntries(Object.entries(pins).filter((e): e is [string, Pin] => e[1] !== ""));
}

export function pinOf(person: Trader, pins: Record<string, Pin>): Pin | null {
  const found = [person.id, ...person.ids].map((id) => pins[id]).filter(Boolean);
  return found[0] ?? null;
}

export interface Shown {
  /** Pinned above the ten unless hidden. */
  president: Trader | null;
  top: Trader[];
  /** Always shown, but not among the top. */
  extra: Trader[];
  hidden: Trader[];
}

export function shown(file: TradersFile, pins: Record<string, Pin>): Shown {
  const ranked = file.people.filter((p) => p.chamber !== "exec" && p.trades > 0 && pinOf(p, pins) !== "hide");
  const top = ranked.slice(0, file.count);
  const president = file.people.find((p) => p.president && pinOf(p, pins) !== "hide") ?? null;
  return {
    president,
    top,
    extra: file.people.filter((p) => pinOf(p, pins) === "show" && p !== president && !top.includes(p)),
    hidden: file.people.filter((p) => pinOf(p, pins) === "hide"),
  };
}

export interface NewEntry {
  person: Trader;
  line: NewLine;
}

/** The latest large trades of the people shown, newest first. */
export function newLines(file: TradersFile, pins: Record<string, Pin>): NewEntry[] {
  const { president, top, extra } = shown(file, pins);
  let presidents = 0;
  return [...(president ? [president] : []), ...top, ...extra]
    .flatMap((person) => person.new.map((line) => ({ person, line })))
    .sort((a, b) => b.line.public.localeCompare(a.line.public) || (b.line.total ?? 0) - (a.line.total ?? 0))
    // One report of the President's runs to hundreds of trades: it may not take the block.
    .filter(({ person }) => !person.president || ++presidents <= file.president_new_lines)
    .slice(0, file.new_lines);
}

/** 1050000 as "$1M" and 389179 as "$389K": rounded down, so "at least" stays true. */
export function money(value: number): string {
  if (value >= 1_000_000) return `$${Math.floor(value / 100_000) / 10}M`;
  if (value >= 1_000) return `$${Math.floor(value / 1_000)}K`;
  return `$${value}`;
}

export const tradeCount = (n: number): string => `${n} ${n === 1 ? "trade" : "trades"}`;

/** "at least $1.8M in 14 trades"; no sum for the executive branch. */
export function totalText(person: Trader): string {
  return person.total === null ? tradeCount(person.trades) : `at least ${money(person.total)} in ${tradeCount(person.trades)}`;
}

/** "Nancy Pelosi (D-CA)", or the name alone. */
export function traderName(person: Trader): string {
  const state = person.state ? `${person.party ? `${person.party}-` : ""}${person.state}` : "";
  return state ? `${person.name} (${state})` : person.name;
}

export const verb = (action: "buy" | "sell" | "exchange"): string =>
  action === "buy" ? "bought" : action === "sell" ? "sold" : "exchanged";

export function newText({ person, line }: NewEntry): string {
  if (line.report) return `${person.name} filed a report`;
  const what = line.option ? `${line.name} options` : line.name;
  return `${person.name} ${verb(line.action!)} ${what}, at least ${money(line.total ?? 0)}`;
}

/** How far back the totals go, said plainly. `day` writes a date. */
export function sinceText(file: TradersFile, day: (iso: string) => string): string {
  return file.complete
    ? `Trades since ${day(file.since)}.`
    : `Still reading back to ${day(file.since)}; totals so far cover trades since ${day(file.from)}.`;
}
