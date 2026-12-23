// Which files make up one saved edition. No network or storage here, so it can
// be tested on its own.

/** Days of stories saved with their reading text. */
export const EDITION_DAYS = 2;
/** More than this and the download is abandoned, so a mistake cannot fill a phone. */
export const EDITION_MAX_BYTES = 12 * 1024 * 1024;

export interface EditionMeta {
  exported_at: string;
  detail_days?: string[];
}

/** Always part of an edition; a failure to get one means the edition is not saved. */
export const CORE_FILES = [
  "meta.json",
  "profile.json",
  "stats.json",
  "trends.json",
  "index-today.json",
  "index-7d.json",
  "memories.json",
];
/** Private site only. A missing one is skipped: not every export has them. */
export const OWNER_FILES = ["personal.json", "saved.json", "names.json", "scores.json", "stories.json", "story_trades.json"];

/** The newest `count` days that stories were fetched on, newest first. */
export function newestDays(items: { fetched_at?: string }[], count = EDITION_DAYS): string[] {
  const days = new Set<string>();
  for (const item of items) {
    const day = item.fetched_at?.slice(0, 10);
    if (day && /^\d{4}-\d{2}-\d{2}$/.test(day)) days.add(day);
  }
  return [...days].sort().reverse().slice(0, count);
}

/** The detail file holding a day's stories: its own, or its month's on the private site. */
export function detailFileFor(day: string, meta: EditionMeta): string {
  const own = !meta.detail_days || meta.detail_days.includes(day);
  return `detail/${own ? day : day.slice(0, 7)}.json`;
}

export function detailFiles(days: string[], meta: EditionMeta): string[] {
  return [...new Set(days.map((d) => detailFileFor(d, meta)))];
}

/** Is the edition on the server different from the one held? Compares moments, not text. */
export function isNewerEdition(held: string | null | undefined, offered: string): boolean {
  if (!held) return true;
  const a = Date.parse(held);
  const b = Date.parse(offered);
  if (Number.isNaN(a) || Number.isNaN(b)) return held !== offered;
  return b > a;
}

/** A name safe for a cache: the edition's moment, nothing else. */
export function editionId(exportedAt: string): string {
  return exportedAt.replace(/[^0-9A-Za-z]/g, "");
}
