// Which follows a story names. The same rule as harvester/follows.py, so the
// phone and the PC agree; both are tested against tests/fixtures/follow_cases.json.
// Change them together.
//
// Matching reads the title, the summary and the tags, never the entity list.

export interface Follow {
  id: string;
  label: string;
  kind: string;
  names: string[];
  guarded?: string[];
  needs?: string[];
  not?: string[];
  tags_only?: boolean;
  /** The owner's own settings: other names to match, and the sections it is limited to. */
  also?: string[];
  only?: string[];
}

export type Place = "title" | "summary" | "tag";
const PLACES: Place[] = ["title", "summary", "tag"];

/** Names shorter than this, typed by tapping Follow, only match a tag. */
const SHORT = 3;

/** Lowercase words only: no accents, no 's, and punctuation and _ become spaces. */
export function normalise(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/['’]s(?![\p{L}\p{N}])/gu, "")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}

/** Each phrase with a space at both ends, so only whole words can match. */
const spaced = (phrases: string[] = []): string[] =>
  phrases.map(normalise).filter(Boolean).map((p) => ` ${p} `);

const cut = (text: string, phrases: string[]): string =>
  phrases.reduce((t, p) => {
    while (t.includes(p)) t = t.replace(p, " | ");
    return t;
  }, text);

/** A follow made from a tapped name or tag that no existing follow covers. */
export function tappedFollow(value: string): Follow | null {
  const name = normalise(value);
  if (!name) return null;
  return {
    id: name.replace(/ /g, "-"),
    label: value.replace(/_/g, " ").trim(),
    kind: "other",
    names: [name],
    tags_only: name.length < SHORT,
  };
}

/**
 * Is `value` (a tapped name) another way of writing this follow? `withAlso: false`
 * leaves out the owner's own extra names, to tell a follow's own name from one it
 * was given.
 */
export function covers(follow: Follow, value: string, withAlso = true): boolean {
  const name = normalise(value);
  const known = [
    follow.label, follow.id, ...follow.names, ...(follow.guarded ?? []),
    ...(withAlso ? (follow.also ?? []) : []),
  ];
  return !!name && known.some((k) => normalise(k) === name);
}

/** A set of follows, ready to be matched against many stories. */
export function matcher(follows: Follow[]) {
  const ready = follows.map((f) => ({
    id: f.id,
    tagsOnly: !!f.tags_only,
    names: spaced(f.names),
    also: spaced(f.also),
    only: f.only ?? [],
    guarded: spaced(f.guarded),
    needs: spaced(f.needs),
    ignore: spaced(f.not),
  }));
  /**
   * {follow id: where it was named}, for every follow the story names. `category`
   * is the story's section: a follow limited to some sections is skipped for a
   * story in another one. Without it no limit applies.
   */
  return (title: string, summary: string, tags: string[], category?: string): Record<string, Place> => {
    const fields = [
      ` ${normalise(title)} `,
      ` ${normalise(summary)} `,
      // The bar keeps a name from running over from one tag into the next.
      ` ${tags.map(normalise).join(" | ")} `,
    ];
    const found: Record<string, Place> = {};
    for (const f of ready) {
      if (f.only.length && category !== undefined && !f.only.includes(category)) continue;
      const texts = f.ignore.length ? fields.map((t) => cut(t, f.ignore)) : fields;
      const allowed =
        f.guarded.length && texts.some((t) => f.needs.some((n) => t.includes(n)));
      const names = allowed ? [...f.names, ...f.guarded] : f.names;
      for (let i = 0; i < PLACES.length; i++) {
        // A short tapped name only matches a tag; the other names match anywhere.
        const wanted = f.tagsOnly && PLACES[i] !== "tag" ? f.also : [...names, ...f.also];
        if (wanted.some((n) => texts[i].includes(n))) {
          found[f.id] = PLACES[i];
          break;
        }
      }
    }
    return found;
  };
}
