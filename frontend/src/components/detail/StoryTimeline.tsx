import { formatRelative } from "../../lib/format";
import type { Article } from "../../types";
import { SectionHeading } from "./SectionHeading";

/**
 * Cluster corroboration — a chronological timeline when the actual sibling
 * article data is loaded (has titles/urls/dates to sequence); falls back to a
 * bare list of source names (article.cluster_sources) when clusterMembers
 * wasn't passed in or none of the siblings are in the currently loaded
 * dataset — in that case there's nothing to build a real timeline from.
 */
export function StoryTimeline({ article, siblings }: { article: Article; siblings: Article[] }) {
  return (
    <section>
      <SectionHeading mb={3}>📡 Story Timeline ({article.cluster_size} sources)</SectionHeading>
      {siblings.length > 0 ? (
        <div className="relative pl-4 border-l border-neutral-700 space-y-4">
          {[article, ...siblings]
            .slice()
            .sort((a, b) => (a.published_at ?? "").localeCompare(b.published_at ?? ""))
            .map((m, i) => (
              <div key={m.id} className="relative">
                <span
                  className={`absolute -left-[21px] top-1 h-3 w-3 rounded-full border-2 border-neutral-900 ${
                    i === 0 ? "bg-emerald-500" : "bg-neutral-600"
                  }`}
                  aria-hidden
                />
                <div className="text-xs text-neutral-500">
                  {formatRelative(m.published_at)}
                  {i === 0 && <span className="ml-2 text-emerald-400">First reported</span>}
                </div>
                {m.id === article.id ? (
                  <span className="text-sm text-neutral-100 line-clamp-1">
                    {m.feed_name}: {m.title} <span className="text-neutral-600">(this article)</span>
                  </span>
                ) : (
                  <a
                    href={m.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="group flex flex-col gap-0.5"
                  >
                    <span className="text-sm text-neutral-300 group-hover:text-blue-300 transition-colors line-clamp-1">
                      {m.feed_name}: {m.title}
                    </span>
                  </a>
                )}
                {(m.social_score ?? 0) > 0 && (
                  <span className="text-xs text-neutral-600 ml-0">{m.social_score}pts</span>
                )}
              </div>
            ))}
        </div>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {(article.cluster_sources ?? []).map((src) => (
            <span
              key={src}
              className="text-xs px-2 py-0.5 rounded bg-blue-950 text-blue-300 border border-blue-800"
            >
              {src}
            </span>
          ))}
        </div>
      )}
    </section>
  );
}
