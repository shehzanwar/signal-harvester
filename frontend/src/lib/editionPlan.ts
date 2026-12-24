// Which files make up one saved edition, and how one is put together. No network
// or storage here (they are passed in), so it can be tested on its own.

/** Days of stories saved with their reading text. */
export const EDITION_DAYS = 2;
/** More than this and the download is abandoned, so a mistake cannot fill a phone. */
export const EDITION_MAX_BYTES = 12 * 1024 * 1024;

export interface EditionMeta {
  exported_at: string;
  detail_days?: string[];
  /** Private site: a fingerprint of each day's text file, by day or month. */
  text_files?: Record<string, string>;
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
/** On both sites. A missing one is skipped: an older export does not have them. */
export const EXTRA_FILES = ["rising.json", "sources.json"];
/** Private site only. A missing one is skipped: not every export has them. */
export const OWNER_FILES = [
  "personal.json", "saved.json", "names.json", "scores.json", "stories.json", "story_trades.json",
  "traders.json", "insiders.json", "funds.json", "related.json",
  "previous.json",
];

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

/** The text files beside those days' detail files, with the fingerprint each should have. */
export function textFiles(days: string[], meta: EditionMeta): { file: string; fingerprint: string }[] {
  return detailFiles(days, meta).flatMap((detail) => {
    const key = detail.slice("detail/".length, -".json".length);
    const fingerprint = meta.text_files?.[key];
    return fingerprint ? [{ file: `text/${key}.json`, fingerprint }] : [];
  });
}

/** The same fingerprint as the export's: the start of the file's SHA-256. */
export async function fingerprintOf(blob: Blob): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  return [...new Uint8Array(hash).slice(0, 8)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export interface EditionSource {
  /** A file from the network, or null when it is not there. Throws when there is no answer. */
  network: (file: string) => Promise<Blob | null>;
  /** The same file in the edition the phone holds, if it has one. */
  held: (file: string) => Promise<Blob | undefined>;
  keep: (file: string, body: Blob) => Promise<void>;
}

const CONCURRENCY = 4;

/**
 * Gather every file of a new edition, or throw. A text file the phone already
 * holds is copied instead of downloaded: it is taken only when its own bytes
 * give the fingerprint the new edition names.
 */
export async function collectEdition(
  meta: EditionMeta,
  source: EditionSource,
  { owner = false } = {},
): Promise<void> {
  let bytes = 0;
  const add = async (file: string, body: Blob): Promise<Blob> => {
    bytes += body.size;
    if (bytes > EDITION_MAX_BYTES) throw new Error("Edition is too large");
    await source.keep(file, body);
    return body;
  };
  const keep = async (file: string, optional: boolean): Promise<Blob | null> => {
    const body = await source.network(file);
    if (body) return add(file, body);
    if (optional) return null;
    throw new Error(`Missing ${file}`);
  };
  // A held file that can't be read is simply downloaded again.
  const reuse = async (file: string, fingerprint: string) => {
    const old = await source.held(file).catch(() => undefined);
    const same = old && (await fingerprintOf(old).catch(() => "")) === fingerprint;
    if (same) await add(file, old);
    else await keep(file, false);
  };
  const many = async <T>(files: T[], one: (file: T) => Promise<unknown>) => {
    const queue = [...files];
    await Promise.all(
      Array.from({ length: CONCURRENCY }, async () => {
        for (let file = queue.shift(); file !== undefined; file = queue.shift()) await one(file);
      }),
    );
  };

  const week = (await keep("index-7d.json", false)) as Blob;
  const items = (JSON.parse(await week.text()) as { items?: { fetched_at?: string }[] }).items ?? [];
  const days = newestDays(items);
  await many(CORE_FILES.filter((f) => f !== "index-7d.json"), (f) => keep(f, false));
  // A day in the cards without a file of its own is left out rather than failing the lot.
  await many(detailFiles(days, meta), (f) => keep(f, true));
  // A text file the edition names must be there.
  await many(textFiles(days, meta), (t) => reuse(t.file, t.fingerprint));
  await many(EXTRA_FILES, (f) => keep(f, true));
  if (owner) await many(OWNER_FILES, (f) => keep(f, true));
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
