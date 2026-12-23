// Reported trades on an opened story (private site only). harvester/disclosures/story_trades.py
// matches stories to companies and writes story_trades.json; here the lines are only worded.

import { amountText, dayText } from "./filings.ts";
import { amountUsd, type InsiderLine } from "./insiders.ts";

export type Side = "buy" | "sell" | "both";

/** One person and one company. */
export interface TraderTrades {
  kind: "trader";
  company: string;
  who: string;
  president: boolean;
  count: number;
  side: Side;
  options: "none" | "some" | "all";
  /** As reported, when it is one trade; "" for several. */
  amount: string;
  partial: boolean;
  /** First and last day. */
  traded: [string, string];
  reported: [string, string];
  /** The newest filing. */
  url: string;
  /** The biggest of several trades; null when it is one. */
  largest: { action: "buy" | "sell"; option: boolean; amount: string } | null;
  note: string;
  exec: boolean;
}

/** Several of one insider's lines on one company. */
export interface InsiderTrades {
  kind: "insiders";
  company: string;
  who: string;
  role: string;
  side: Side;
  traded: [string, string];
  reported: [string, string];
  url: string;
  plan_checked: boolean;
  largest: { action: "buy" | "sell"; value: number };
}

export type StoryTradeLine = TraderTrades | InsiderTrades | { kind: "insider"; company: string; line: InsiderLine };

export interface StoryTradeBlock {
  companies: string[];
  lines: StoryTradeLine[];
  /** Lines that passed but are not listed. */
  more: number;
}

export interface StoryTradesFile {
  generated_at: string;
  exec_as_of: string;
  insiders_as_of: string;
  /** By article id. */
  stories: Record<string, StoryTradeBlock>;
}

export function companyText(names: string[]): string {
  return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0] ?? "";
}

const DID = { buy: "bought", sell: "sold" } as const;
const ALL = { buy: "all purchases", sell: "all sales", both: "both buys and sales" } as const;
const PLURAL = { buy: "purchases", sell: "sales", both: "trades, both buys and sales" } as const;
const OPTIONS = { none: "", some: ", some in options", all: ", all in options" } as const;

/** `named` is for a block about more than one company, where each line must say which. */
export function traderText(x: TraderTrades, named: boolean): string {
  if (x.count === 1 && x.side !== "both") {
    const what = [named ? x.company : "", x.options === "all" ? "options" : ""].filter(Boolean).join(" ");
    const part = x.partial ? " (partial sale)" : "";
    return `${x.who} ${DID[x.side]} ${what ? `${what}, ` : ""}${amountText(x.amount)}${part}.`;
  }
  return `${x.who} reported ${x.count} ${x.company} trades, ${ALL[x.side]}${OPTIONS[x.options]}.`;
}

/** The biggest of the trades a line sums up, or "" when it is one trade. */
export function largestText(x: TraderTrades | InsiderTrades): string {
  if (x.kind === "insiders") return `Largest: ${DID[x.largest.action]} ${amountUsd(x.largest.value)}.`;
  if (!x.largest) return "";
  const what = x.largest.option ? "options, " : "";
  return `Largest: ${DID[x.largest.action]} ${what}${amountText(x.largest.amount)}.`;
}

export function insiderText(x: InsiderTrades): string {
  return `${x.who} reported several ${x.company} ${PLURAL[x.side]}.`;
}

export const spanText = ([first, last]: [string, string]): string =>
  first === last ? dayText(first) : `${dayText(first)}–${dayText(last)}`;
