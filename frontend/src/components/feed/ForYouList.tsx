import type { Article } from "../../types";
import { FeedCard, type CardProps } from "./FeedCard";

/** For You: a single ranked, cross-tier list. */
export function ForYouList({
  articles,
  compactFor,
  isMobile,
  cardProps,
}: {
  articles: Article[];
  compactFor: (a: Article) => boolean;
  isMobile: boolean;
  cardProps: (a: Article) => CardProps;
}) {
  return (
    <div className="space-y-3">
      {articles.map((a) => (
        <FeedCard
          key={a.id}
          article={a}
          compact={a.tier === "T1" || a.tier === "T2" ? false : compactFor(a)}
          isMobile={isMobile}
          {...cardProps(a)}
        />
      ))}
    </div>
  );
}
