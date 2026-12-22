// Trades officials reported: House, Senate and the executive branch, each from the
// original filing (private site only). The files are written by harvester/house and
// harvester/disclosures. Nothing here scores or ranks anyone.

export type Source = "house" | "senate" | "exec";

export interface TradeLine {
  asset: string;
  ticker: string | null;
  /** House: the Clerk's two-letter asset code. Senate: its asset type, "ST" for stock. */
  kind: string | null;
  action: "buy" | "sell" | "exchange";
  partial: boolean;
  /** As reported: a range, never a figure. Empty when the filer left it out. */
  amount: string;
  traded: string;
  /** Days from the trade until it was public; null when an amendment can't say. */
  days: number | null;
  /** Filed more than 45 days after the trade. House files don't carry it. */
  late?: boolean;
  owner: string;
  note: string;
}

export interface Filing {
  id: string;
  member: string;
  /** Executive branch and Senate only. */
  role?: string;
  party: string;
  state: string;
  filed: string;
  /** When it could first be seen; the filing date when the file doesn't say. */
  public?: string;
  /** Executive branch: the day it was posted isn't known. */
  undated?: boolean;
  url: string;
  /** False for a scanned or unclear report: only the link is shown. */
  typed: boolean;
  amended: boolean;
  total: number;
  lines: TradeLine[];
}

export interface FilingsFile {
  generated_at: string;
  source: string;
  /** Executive branch: the day of Open Cabinet's data. */
  as_of?: string;
  filings: Filing[];
}

export interface Entry {
  key: string;
  source: Source;
  filing: Filing;
}

/** The legal limit for filing after a trade, in days. */
export const LIMIT = 45;
export const NOTICE =
  "From public filings, which can be late or corrected. Information only, not investment advice.";

export const SOURCES: { key: Source; label: string; credit: string }[] = [
  { key: "house", label: "House", credit: "Clerk of the House" },
  { key: "senate", label: "Senate", credit: "Senate Office of Public Records" },
  { key: "exec", label: "Executive", credit: "Open Cabinet, from Office of Government Ethics filings" },
];

const KINDS: Record<string, string> = {
  OP: "Option", GS: "Government security", CS: "Bond or note", MF: "Mutual fund", ET: "ETF",
  OT: "Other asset", CT: "Crypto", AB: "Asset-backed security", EF: "ETF", PS: "Private holding",
};

const OWNERS: Record<string, string> = { SP: "Spouse", JT: "Joint", DC: "Dependent child" };

export const publicDate = (f: Filing): string => f.public ?? f.filed;

/** Every filing from every source, newest first. Lines stay under their filing. */
export function entries(files: Partial<Record<Source, FilingsFile | null>>): Entry[] {
  return SOURCES.flatMap(({ key }) =>
    (files[key]?.filings ?? []).map((filing): Entry => ({ key: `${key}:${filing.id}`, source: key, filing })),
  ).sort((a, b) => publicDate(b.filing).localeCompare(publicDate(a.filing)));
}

/**
 * Filings by a matching name, whole; otherwise only the lines naming a matching company
 * or ticker.
 */
export function search(rows: Entry[], text: string): Entry[] {
  const q = text.trim().toLowerCase();
  if (!q) return rows;
  return rows.flatMap((e) => {
    if (e.filing.member.toLowerCase().includes(q)) return [e];
    const lines = e.filing.lines.filter((l) => l.asset.toLowerCase().includes(q) || l.ticker?.toLowerCase() === q);
    return lines.length ? [{ ...e, filing: { ...e.filing, lines, total: lines.length } }] : [];
  });
}

export function actionText(line: TradeLine): string {
  if (line.action === "buy") return "Bought";
  if (line.action === "exchange") return "Exchanged";
  return line.partial ? "Sold part of" : "Sold";
}

/** The asset's type, when it is worth saying: plain stock is not. */
export function kindText(line: TradeLine): string {
  if (!line.kind || line.kind === "ST") return "";
  if (line.kind.length === 2) return KINDS[line.kind] ?? "";
  return line.kind;
}

export const ownerText = (owner: string): string => OWNERS[owner] ?? (owner === "Self" ? "" : owner);

/** "R-TX", or just the state when the party isn't known. */
export function place(filing: Filing): string {
  const state = filing.state.slice(0, 2);
  if (!state) return ""; // the executive branch: the post is said instead
  return filing.party ? `${filing.party}-${state}` : state;
}

/** Who filed: name with party and state, or with the post they hold. */
export function who(filing: Filing): { name: string; role: string } {
  const at = place(filing);
  return { name: at ? `${filing.member} (${at})` : filing.member, role: at ? "" : filing.role ?? "" };
}

/** "$1,001 - $15,000" as "$1,001–$15,000". */
export const amountText = (amount: string): string =>
  amount ? amount.replace(" - ", "–") : "Amount not given";

/** House and Senate reports are public when filed; OGE posts its own later. */
export function daysText(line: TradeLine, source: Source): string {
  if (line.days === null) return "";
  const verb = source === "exec" ? "Public" : "Filed";
  if (line.days <= 0) return `${verb} the same day`;
  return `${verb} ${line.days} ${line.days === 1 ? "day" : "days"} after`;
}

export const overLimit = (line: TradeLine): boolean =>
  line.late ?? (line.days !== null && line.days > LIMIT);

const monthDay = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
/** "2026-12-04" as "Dec 4". The date has no time zone, so none is applied. */
export const dayText = (iso: string): string => monthDay.format(new Date(`${iso}T00:00:00Z`));

/** "Filed Dec 4", or for the executive branch the day OGE posted it. */
export function datesText(filing: Filing, source?: Source): string {
  const shown = publicDate(filing);
  if (source === "exec") return filing.undated ? "Posting date not known" : `Posted ${dayText(shown)}`;
  return shown === filing.filed
    ? `Filed ${dayText(filing.filed)}`
    : `Posted ${dayText(shown)}, signed ${dayText(filing.filed)}`;
}

const addDays = (iso: string, n: number): string =>
  new Date(Date.parse(`${iso}T00:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);

/**
 * What to say about "yesterday": reports that became public the day before the newest
 * file was made, and a plain note when that file is more than a day and a half old.
 */
export function yesterday(
  files: Partial<Record<Source, FilingsFile | null>>, now = Date.now(),
): { count: number; stale: boolean; made: string } {
  const made = Math.max(...SOURCES.map(({ key }) => Date.parse(files[key]?.generated_at ?? "") || 0));
  if (!made) return { count: 0, stale: true, made: "" };
  const date = new Date(made).toISOString().slice(0, 10);
  const day = addDays(date, -1);
  return {
    count: entries(files).filter((e) => publicDate(e.filing) >= day).length,
    stale: now - made > 36 * 3_600_000,
    made: date,
  };
}
