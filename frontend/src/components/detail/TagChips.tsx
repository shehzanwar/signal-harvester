import { SectionHeading } from "./SectionHeading";

/** Named people/orgs/places, distinct from the topic tags. */
export function EntitiesSection({ entities }: { entities: string[] }) {
  return (
    <section>
      <SectionHeading>Entities</SectionHeading>
      <div className="flex flex-wrap gap-1.5">
        {entities.map((entity) => (
          <span
            key={entity}
            className="text-xs px-2 py-0.5 rounded bg-blue-950/40 text-blue-300 border border-blue-900/60"
          >
            {entity}
          </span>
        ))}
      </div>
    </section>
  );
}

export function TagsSection({ tags }: { tags: string[] }) {
  return (
    <section>
      <SectionHeading>Tags</SectionHeading>
      <div className="flex flex-wrap gap-1.5">
        {tags.map((tag) => (
          <span
            key={tag}
            className="text-xs px-2 py-0.5 rounded bg-neutral-800 text-neutral-300 border border-neutral-700"
          >
            {tag}
          </span>
        ))}
      </div>
    </section>
  );
}
