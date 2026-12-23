// Private site: what previous.json says, the older stories that led up to each one.
// No screen code here; tested in test/previous.test.ts.

export interface PastStory {
  title: string;
  outlet: string;
  date: string;
  url: string;
  summary: string;
  tier: string;
  tags: string[];
}

export interface PreviousFile {
  /** {article id: older stories, newest first}. */
  stories: Record<string, string[]>;
  items: Record<string, PastStory>;
}

/** The older stories to show under one story. A muted one is left out unless it is Critical. */
export function pastOf(
  file: PreviousFile | null | undefined,
  id: string,
  muted: (story: PastStory) => boolean,
): [string, PastStory][] {
  const found: [string, PastStory][] = [];
  for (const other of file?.stories[id] ?? []) {
    const story = file?.items[other];
    if (story && (story.tier === "T1" || !muted(story))) found.push([other, story]);
  }
  return found;
}
