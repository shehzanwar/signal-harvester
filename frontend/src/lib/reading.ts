// The rules behind reading: the order "Next" follows, when a story counts as
// read, and how long an article takes. No screen code here; tested in
// test/reading.test.ts.

/** A story link as it stands on the screen, top to bottom. */
export interface ListRow {
  id: string;
  /** A muted story folded to one line. */
  folded?: boolean;
  /** Below Today's finish line. */
  extra?: boolean;
}

/** The stories Next walks through: screen order, each one once. */
export function listOrder(rows: ListRow[]): string[] {
  return [...new Set(rows.filter((r) => !r.folded && !r.extra).map((r) => r.id))];
}

/** Where a story stands in its list, or null when it has no list behind it. */
export function placeIn(ids: readonly string[], id: string): { at: number; total: number; next: string | null } | null {
  const i = ids.indexOf(id);
  return i < 0 ? null : { at: i + 1, total: ids.length, next: ids[i + 1] ?? null };
}

/** How long a story stays open before leaving it marks it read. */
export const READ_AFTER_MS = 10_000;

/** "Read" turned off by hand holds for as long as that opening lasts. */
export function marksRead({ next, openMs, turnedOff }: { next: boolean; openMs: number; turnedOff: boolean }): boolean {
  return !turnedOff && (next || openMs >= READ_AFTER_MS);
}

/** The ones a bulk mark would change, each once: all that its Undo may take back. */
export function notYet(have: ReadonlySet<string>, ids: Iterable<string>): string[] {
  return [...new Set(ids)].filter((id) => !have.has(id));
}

/** Adds or removes every id. It sets and never flips. */
export function withAll(have: ReadonlySet<string>, ids: Iterable<string>, want: boolean): Set<string> {
  const out = new Set(have);
  for (const id of ids) {
    if (want) out.add(id);
    else out.delete(id);
  }
  return out;
}

const WORDS_A_MINUTE = 230;

/** Whole minutes to read that many words, rounded up. */
export function minutesFor(words: number): number {
  return Math.ceil(words / WORDS_A_MINUTE);
}

/** Whole minutes to read an article, rounded up. 0 when there is no text. */
export function readingMinutes(text: string): number {
  return minutesFor(text.split(/\s+/).filter(Boolean).length);
}
