// House members' reported trades, from the House Clerk's own filings (private site only).
// The file is written by harvester/house/fetch.py. Nothing here scores or ranks anyone.

export interface HouseLine {
  asset: string;
  ticker: string | null;
  /** The Clerk's two-letter asset code: ST stock, OP option, GS government security... */
  kind: string | null;
  action: "buy" | "sell" | "exchange";
  partial: boolean;
  /** As reported: a range, never a figure. */
  amount: string;
  traded: string;
  /** Filing date minus trade date. */
  days: number;
  owner: string;
  note: string;
}

export interface HouseFiling {
  id: string;
  member: string;
  party: string;
  state: string;
  filed: string;
  url: string;
  /** False for a scanned or handwritten report: only the link is shown. */
  typed: boolean;
  amended: boolean;
  total: number;
  lines: HouseLine[];
}

export interface HouseFile {
  generated_at: string;
  source: string;
  filings: HouseFiling[];
}

/** One row of the list: a trade, or a report we could not read. */
export interface Item {
  key: string;
  filing: HouseFiling;
  line: HouseLine | null;
}

/** The legal limit for filing after a trade, in days. */
export const LIMIT = 45;
export const NOTICE =
  "From public filings, which can be late or corrected. Information only, not investment advice.";

const KINDS: Record<string, string> = {
  OP: "Option", GS: "Government security", CS: "Bond or note", MF: "Mutual fund", ET: "ETF",
  OT: "Other asset", CT: "Crypto", AB: "Asset-backed security",
};

/** Latest filings first, each trade on its own line. */
export function items(file: HouseFile): Item[] {
  return file.filings.flatMap((filing): Item[] =>
    filing.typed && filing.lines.length
      ? filing.lines.map((line, i) => ({ key: `${filing.id}:${i}`, filing, line }))
      : [{ key: `${filing.id}:`, filing, line: null }],
  );
}

export function actionText(line: HouseLine): string {
  if (line.action === "buy") return "Bought";
  if (line.action === "exchange") return "Exchanged";
  return line.partial ? "Sold part of" : "Sold";
}

export const kindText = (line: HouseLine): string => (line.kind && KINDS[line.kind]) || "";

/** "R-TX", or just the state when the party isn't known. */
export function place(filing: HouseFiling): string {
  const state = filing.state.slice(0, 2);
  return filing.party ? `${filing.party}-${state}` : state;
}

/** "$1,001 - $15,000" as "$1,001–$15,000". */
export const amountText = (amount: string): string => amount.replace(" - ", "–");

export function daysText(days: number): string {
  if (days <= 0) return "Filed the same day";
  return `Filed ${days} ${days === 1 ? "day" : "days"} after`;
}

export const overLimit = (line: HouseLine): boolean => line.days > LIMIT;

const monthDay = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
/** "2026-12-04" as "Dec 4". The date has no time zone, so none is applied. */
export const dayText = (iso: string): string => monthDay.format(new Date(`${iso}T00:00:00Z`));

const addDays = (iso: string, n: number): string =>
  new Date(Date.parse(`${iso}T00:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);

/**
 * What to say about "yesterday": reports filed the day before the file was made, and a
 * plain note when the file itself is more than a day and a half old.
 */
export function yesterday(file: HouseFile, now = Date.now()): { count: number; stale: boolean } {
  const made = Date.parse(file.generated_at);
  const stale = Number.isNaN(made) || now - made > 36 * 3_600_000;
  const day = addDays(new Date(made).toISOString().slice(0, 10), -1);
  return { count: file.filings.filter((f) => f.filed >= day).length, stale };
}
