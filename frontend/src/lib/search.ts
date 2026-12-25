// Story search: which stories match, in what order, one row per event. No screen
// code here; tested in test/search.test.ts.
import { normalise } from "./follows.ts";
import type { Article } from "../types";

export type SearchOrder = "best" | "newest";

interface Term {
  /** The word as typed. */
  word: string;
  /** What every way of matching begins with: a story without it is passed over at once. */
  stem: string;
  /** Whole words that count as this one: itself and its simple plural or singular. */
  whole: string[];
  /** Also the start of a word: not for words of one or two letters. */
  start: string;
}

export interface Query {
  words: Term[];
  /** Quoted text, each with a space where a word must begin or end. */
  phrases: string[];
  /** Everything typed, for the exact phrase in a headline. "" for a single word. */
  exact: string;
}

const HEADLINE = 10;
const TAG = 6;
const SUMMARY = 3;
const EXACT_HEADLINE = 4;
const NEWNESS = 3;
const HALF_LIFE_DAYS = 14;
const TIER_LIFT: Record<string, number> = { T1: 1.5, T2: 1 };

/** Words that only look like plurals. */
const NOT_PLURAL = new Set(["news"]);

function forms(word: string): string[] {
  if (word.length < 3) return [word];
  const bases = [word];
  if (word.length > 3 && word.endsWith("s") && !word.endsWith("ss") && !NOT_PLURAL.has(word)) {
    bases.push(word.slice(0, -1));
    if (word.endsWith("ies")) bases.push(`${word.slice(0, -3)}y`);
    else if (/(s|x|z|ch|sh|o)es$/.test(word)) bases.push(word.slice(0, -2));
  }
  const all = new Set(bases);
  for (const base of bases.length > 1 ? bases.slice(1) : bases) {
    all.add(`${base}s`);
    if (/(s|x|z|ch|sh|o)$/.test(base)) all.add(`${base}es`);
    if (/[^aeiou]y$/.test(base)) all.add(`${base.slice(0, -1)}ies`);
  }
  return [...all];
}

// Single letters with dots between them: U.S., E.U, J.D. A space follows, so a
// sentence that runs straight on stays a word of its own.
const INITIALS = /(?<![\p{L}\p{N}])\p{L}(?:\.\p{L})+(?![\p{L}\p{N}])\.?/gu;

const joinInitials = (text: string): string => text.replace(INITIALS, (found) => `${found.replace(/\./g, "")} `);

/** `normalise`, with dotted initials as one word, so "U.S." and "US" are the same. */
const plain = (text: string): string => normalise(joinInitials(text));

function term(word: string): Term {
  const all = forms(word);
  let shared = word;
  for (const form of all) while (!form.startsWith(shared)) shared = shared.slice(0, -1);
  return { word, stem: ` ${shared}`, whole: all.map((f) => ` ${f} `), start: word.length > 2 ? ` ${word}` : "" };
}

/** Null when there is nothing to search for: nothing typed, only symbols, or one letter. */
export function parseQuery(text: string): Query | null {
  const phrases: string[] = [];
  // Phones type curly quotes. An unclosed one is still being typed: its last word may go on.
  const typed = joinInitials(text);
  const rest = typed.replace(/["“”„]([^"“”„]*)(["“”„]|$)/g, (_, inside: string, close: string) => {
    const phrase = normalise(inside);
    if (phrase) phrases.push(close ? ` ${phrase} ` : ` ${phrase}`);
    return " ";
  });
  const found = [...new Set(normalise(rest).split(" ").filter(Boolean))];
  const words = found.map(term);
  if (!words.length && !phrases.length) return null;
  if (!phrases.length && words.length === 1 && found[0].length < 2) return null;
  const whole = normalise(typed);
  return { words, phrases, exact: whole.includes(" ") ? ` ${whole} ` : "" };
}

interface Prepared {
  title: string;
  tags: string;
  /** Summary and outlet name. */
  rest: string;
  /** All three, to drop a story that lacks a word without looking further. */
  all: string;
  at: number;
}

const prepared = new WeakMap<Article, Prepared>();

/** A story's words, worked out once. Tags and the two texts are kept apart so a phrase can't run across. */
function prepare(a: Article): Prepared {
  let p = prepared.get(a);
  if (!p) {
    const spaced = (text: string) => ` ${plain(text)} `;
    const title = spaced(a.title);
    const tags = (a.tags ?? []).map(spaced).join("|");
    const rest = `${spaced(a.enrich_summary ?? "")}|${spaced(a.feed_name ?? "")}`;
    p = { title, tags, rest, all: `${title}|${tags}|${rest}`, at: Date.parse(a.published_at || a.fetched_at) || 0 };
    prepared.set(a, p);
  }
  return p;
}

/** Prepare stories as they arrive, so the first letter typed doesn't wait for them. */
export function prepareAll(articles: readonly Article[]): void {
  for (const a of articles) prepare(a);
}

/** 1 for the whole word (or its plural), half for a word's beginning, else 0. */
function hit(field: string, term: Term): number {
  for (const form of term.whole) if (field.includes(form)) return 1;
  return term.start && field.includes(term.start) ? 0.5 : 0;
}

/** The match score before newness and importance, or -1 when a word is missing. */
function score(p: Prepared, query: Query): number {
  // Most stories lack a word: one look each settles that.
  for (const term of query.words) if (!p.all.includes(term.stem)) return -1;
  let total = 0;
  for (const phrase of query.phrases) {
    if (p.title.includes(phrase)) total += HEADLINE + EXACT_HEADLINE;
    else if (p.tags.includes(phrase)) total += TAG;
    else if (p.rest.includes(phrase)) total += SUMMARY;
    else return -1;
  }
  for (const term of query.words) {
    if (!term.whole.some((f) => p.all.includes(f)) && !(term.start && p.all.includes(term.start))) return -1;
    total += HEADLINE * hit(p.title, term) + TAG * hit(p.tags, term) + SUMMARY * hit(p.rest, term);
  }
  if (query.exact && !query.phrases.length && p.title.includes(query.exact)) total += EXACT_HEADLINE;
  return total;
}

/** What newness and importance add to a story's score. */
function lift(a: Article, p: Prepared, newest: number): number {
  const age = Math.max(0, newest - p.at) / 86_400_000;
  return NEWNESS * 0.5 ** (age / HALF_LIFE_DAYS) + (TIER_LIFT[a.tier] ?? 0);
}

/** With fewer full matches than this, stories with only some of the words are listed too. */
export const FEW = 5;
const NEAR_MOST = 20;
/** Words past this many are left aside, so that pasted text doesn't stall a phone. */
const NEAR_WORDS = 30;

// Question and filler words. They are ignored when only some words have to match.
const FILLER = new Set(
  ("a an the and or of to in on at for from by with about as into up around " +
    "who what when where which why how is are was were be been do does did " +
    "has have had will would can could it its itself this that these those " +
    "there their they i my me you your s t ever now since much many happen happened").split(" "),
);

/** How often a story has a word: a whole word counts 1, a word's beginning half. */
function count(text: string, term: Term): number {
  let n = 0;
  for (let at = text.indexOf(term.stem); at >= 0; at = text.indexOf(term.stem, at + 1)) {
    if (term.whole.some((f) => text.startsWith(f, at))) n += 1;
    else if (term.start && text.startsWith(term.start, at)) n += 0.5;
  }
  return n;
}

/**
 * Stories with some of the words, for a search that few stories match in full
 * (those are passed as `full` and left out). Ranked by BM25, so a rare word
 * counts for more than a common one. Every quoted phrase is still required. One
 * per event, the best ones only; "newest" reorders the ones chosen.
 */
export function nearMatches(
  articles: readonly Article[],
  query: Query | null,
  order: SearchOrder,
  full: readonly Article[],
): Article[] {
  if (!query || full.length >= FEW) return [];
  const words = query.words.filter((t) => !FILLER.has(t.word)).slice(0, NEAR_WORDS);
  // One word typed is matched in full or not at all.
  if (!words.length || (query.words.length === 1 && !query.phrases.length)) return [];

  const inStories = words.map(() => 0);
  const found: { a: Article; p: Prepared; times: number[]; length: number }[] = [];
  let lengths = 0;
  let newest = 0;
  for (const a of articles) {
    const p = prepare(a);
    newest = Math.max(newest, p.at);
    let times: number[] | null = null;
    for (let i = 0; i < words.length; i++) {
      const n = p.all.includes(words[i].stem) ? count(p.all, words[i]) : 0;
      if (!n) continue;
      times ??= words.map(() => 0);
      times[i] = n;
      inStories[i]++;
    }
    if (times && query.phrases.every((f) => p.title.includes(f) || p.tags.includes(f) || p.rest.includes(f))) {
      const length = p.all.split(" ").length;
      lengths += length;
      found.push({ a, p, times, length });
    }
  }

  // A word no story has weighs nothing.
  const weights = inStories.map((n) => (n ? Math.log(1 + (articles.length - n + 0.5) / (n + 0.5)) : 0));
  const taken = new Set(full.map((a) => a.cluster_id || a.id));
  const events = new Map<string, { a: Article; rank: number; at: number }>();
  for (const { a, p, times, length } of found) {
    const key = a.cluster_id || a.id;
    if (taken.has(key)) continue;
    // BM25 with its usual constants, k = 1.2 and b = 0.75.
    const long = 1.2 * (0.25 + (0.75 * length * found.length) / lengths);
    // A tenth of the lift full matches get for being new or important.
    let rank = 0.1 * lift(a, p, newest);
    for (let i = 0; i < times.length; i++) {
      if (times[i]) rank += (weights[i] * times[i] * 2.2) / (times[i] + long);
    }
    const before = events.get(key);
    if (!before || rank > before.rank || (rank === before.rank && p.at > before.at)) {
      events.set(key, { a, rank, at: p.at });
    }
  }
  const best = [...events.values()].sort((x, y) => y.rank - x.rank || y.at - x.at).slice(0, NEAR_MOST);
  if (order === "newest") best.sort((x, y) => y.at - x.at || y.rank - x.rank);
  return best.map((e) => e.a);
}

/**
 * One story per event: the best match of its cluster. `keepAll` is for results
 * the PC already matched (the local dashboard): none are dropped, only ordered.
 */
export function searchStories(
  articles: readonly Article[],
  query: Query | null,
  order: SearchOrder = "best",
  keepAll = false,
): Article[] {
  if (!query) return [];
  let newest = 0;
  for (const a of articles) newest = Math.max(newest, prepare(a).at);
  const events = new Map<string, { a: Article; rank: number; at: number }>();
  for (const a of articles) {
    const p = prepare(a);
    let found = score(p, query);
    if (found < 0) {
      if (!keepAll) continue;
      found = 0;
    }
    const rank = found + lift(a, p, newest);
    const key = a.cluster_id || a.id;
    const held = events.get(key);
    if (!held || rank > held.rank || (rank === held.rank && p.at > held.at)) events.set(key, { a, rank, at: p.at });
  }
  return [...events.values()]
    .sort(order === "best" ? (x, y) => y.rank - x.rank || y.at - x.at : (x, y) => y.at - x.at || y.rank - x.rank)
    .map((e) => e.a);
}

export type OlderSearch = "off" | "auto" | "on";

/**
 * Should the older months be searched? A tap turns them on for as long as the
 * app is open. Otherwise they are fetched only for words the last 7 days lack.
 */
export function olderSearch(
  now: OlderSearch,
  { searching, weekLoaded, weekMatches }: { searching: boolean; weekLoaded: boolean; weekMatches: number },
): OlderSearch {
  if (now === "on") return "on";
  return searching && weekLoaded && weekMatches === 0 ? "auto" : "off";
}

/** Roughly what the older months weigh to download, from the measured size of a card. */
export function olderMegabytes(stories: number): number {
  return Math.max(1, Math.round((stories * 243) / 1_000_000));
}
