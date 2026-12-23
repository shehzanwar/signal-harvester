// Private site: what related.json says, and which stories on this device are close
// to one the owner spent time on. No screen code here; tested in test/related.test.ts.
import type { ReadEntry } from "./readList.ts";

export interface RelatedFile {
  /** {article id: close stories from other events, newest first}. */
  stories: Record<string, string[]>;
  /** {article id: the story tapped More or Save on the PC that it is close to}. */
  taps: Record<string, { id: string; title: string }>;
}

/**
 * {article id: the headline it is close to}. What was read on this device comes
 * first, the latest read before older ones; taps the PC knows fill in the rest.
 */
export function closeToRead(file: RelatedFile | null | undefined, read: ReadEntry[]): Map<string, string> {
  const found = new Map<string, string>();
  if (!file) return found;
  // A list holds at most five, so a link is looked for from both ends.
  const listedBy = new Map<string, string[]>();
  for (const [story, others] of Object.entries(file.stories)) {
    for (const other of others) listedBy.set(other, [...(listedBy.get(other) ?? []), story]);
  }
  for (const entry of read) {
    for (const id of [...(file.stories[entry.id] ?? []), ...(listedBy.get(entry.id) ?? [])]) {
      if (!found.has(id)) found.set(id, entry.title);
    }
  }
  for (const [id, tap] of Object.entries(file.taps)) if (!found.has(id)) found.set(id, tap.title);
  return found;
}

/** The headline for a story of several reports; null once any of them was read. */
export function becauseOf(
  close: Map<string, string>,
  members: { id: string }[],
  read: ReadonlySet<string>,
): string | undefined {
  if (members.some((m) => read.has(m.id))) return undefined;
  for (const m of members) {
    const title = close.get(m.id);
    if (title !== undefined) return title;
  }
  return undefined;
}
