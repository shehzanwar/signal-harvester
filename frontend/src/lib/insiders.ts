// Company insiders' large trades and what the named funds changed last quarter (private
// site only). harvester/insiders and harvester/funds write the files. Nothing here
// scores or ranks anyone.

export interface InsiderLine {
  type: "group" | "buy" | "sale";
  ticker: string;
  company: string;
  value: number;
  /** The day of the last trade, and of the first when there was more than one. */
  traded: string;
  since?: string;
  filed: string;
  url: string;
  /** Buyers in a group, or filers counted into one line. */
  people: number;
  /** A group: who bought, with their role. */
  names?: string[];
  /** One buyer or seller. */
  who?: string;
  role?: string;
  /** Related filers who reported the same trade. */
  also?: string[];
  /** A sale Equibles confirmed was not made under an advance plan. */
  plan_checked?: boolean;
}

export interface InsidersFile {
  generated_at: string;
  /** The newest filing day read. */
  as_of: string;
  days: { date: string; lines: InsiderLine[]; total: number }[];
}

export type Move = "new" | "added" | "cut" | "sold";

export interface Position {
  company: string;
  ticker: string;
  kind: "shares" | "put" | "call" | "debt";
  now: number;
  before: number;
  change_pct: number | null;
}

export type FundCard = {
  name: string;
  url: string;
  /** The last day of the quarter the card is about. */
  as_of: string;
  compact: boolean;
} & (
  | { status: "not_filed" }
  | ({ status: "filed"; is_news: boolean; previous_date: string; totals: Record<Move, number> }
      & Record<Move, Position[]>)
);

export interface FundsFile {
  generated_at: string;
  funds: FundCard[];
}

/** The most lines in the block on Markets, from every source together. */
export const FRONT = 7;

export interface Counts {
  /** New lines from Congress and the President, and "several members" lines. */
  people: number;
  together: number;
  insiders: number;
  /** 1 in a week with new fund filings. */
  funds: number;
}

/**
 * How many lines of each go in the block. Funds take one line in the week they file.
 * Insiders are sure of two and "several members" of one, so a busy day for Congress
 * can't push them out; Congress and the President have up to five of what is left. A
 * place nobody else wants goes to a third insider line or a second "several members".
 */
export function share(have: Counts): Counts {
  let left = FRONT;
  const take = (wanted: number) => {
    const got = Math.max(0, Math.min(wanted, left));
    left -= got;
    return got;
  };
  const funds = take(have.funds);
  const insiders = take(Math.min(have.insiders, 2));
  const kept = Math.min(have.together, 1);
  left -= kept;
  const people = take(Math.min(have.people, 5));
  left += kept;
  const together = take(Math.min(have.together, 2));
  return { funds, insiders: insiders + take(Math.min(have.insiders, 3) - insiders), people, together };
}

const daysBetween = (from: string, to: number): number => (to - Date.parse(`${from}T00:00:00Z`)) / 86_400_000;

/** The newest day's lines, unless the reading has fallen more than a week behind. */
export function latestLines(file: InsidersFile | null | undefined, now = Date.now()): InsiderLine[] {
  const day = file?.days.find((d) => d.date === file.as_of);
  return day && daysBetween(day.date, now) < 8 ? day.lines : [];
}

/** Funds whose new quarter appeared in the last week. */
export const newFilers = (file: FundsFile | null | undefined): FundCard[] =>
  (file?.funds ?? []).filter((f) => f.status === "filed" && f.is_news);

const quarter = new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" });

/** "2025-09-30" as "September 2025": a fund that stopped filing needs the year said. */
export const quarterText = (iso: string): string => quarter.format(new Date(`${iso}T00:00:00Z`));

export function nameList(names: string[], shown = 3): string {
  return names.length > shown
    ? `${names.slice(0, shown).join(", ")} and ${names.length - shown} more`
    : names.join(", ");
}

/**
 * An insider's amount is exact, not the floor of a range, so it is rounded: 1,977,600 is
 * "$2.0M" and 5,049,000,000 is "$5.0B".
 */
export function amountUsd(value: number): string {
  if (value >= 999_950_000) return `$${(value / 1e9).toFixed(1)}B`;
  if (value >= 999_500) return `$${(value / 1e6).toFixed(1)}M`;
  if (value >= 1_000) return `$${Math.round(value / 1e3)}K`;
  return `$${Math.round(value)}`;
}

/** Who traded: one person and how many with them, or a group of officers. */
export function whoText(line: InsiderLine): string {
  if (line.type === "group") return `${line.people} officers and directors`;
  const others = line.people > 1 ? ` and ${line.people - 1} ${line.people === 2 ? "other" : "others"}` : "";
  return `${line.who}${others}`;
}

export const didText = (line: InsiderLine): "Bought" | "Sold" => (line.type === "sale" ? "Sold" : "Bought");

/** "Jane Doe bought Acme (ACME), $1.2M". */
export function lineText(line: InsiderLine): string {
  return `${whoText(line)} ${didText(line).toLowerCase()} ${line.company} (${line.ticker}), ${amountUsd(line.value)}`;
}

const KINDS: Record<Position["kind"], string> = {
  shares: "", put: "Put options", call: "Call options", debt: "Debt",
};

export const kindLabel = (kind: Position["kind"]): string => KINDS[kind];

/** "+25% to 1,200,000 shares"; debt is counted in dollars. */
export function positionText(p: Position, move: Move): string {
  const unit = p.kind === "debt" ? "of face value" : p.kind === "shares" ? "shares" : "shares under option";
  const n = (move === "sold" ? p.before : p.now).toLocaleString("en-US");
  const size = p.kind === "debt" ? `$${n} ${unit}` : `${n} ${unit}`;
  if (move === "new") return size;
  if (move === "sold") return `All of ${size}`;
  const change = p.change_pct === null ? "" : `${p.change_pct > 0 ? "+" : ""}${p.change_pct}% to `;
  return `${change}${size}`;
}
