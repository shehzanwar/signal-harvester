import type { Article } from "../../types";
import { SentimentBadge } from "../SentimentBadge";
import { SectionHeading } from "./SectionHeading";

/** Editorial tone + predicted public reaction. */
export function SentimentSection({ article }: { article: Article }) {
  return (
    <section>
      <SectionHeading>Sentiment</SectionHeading>
      <div className="space-y-2">
        {article.sentiment_rationale && (
          <div className="flex items-start gap-2">
            <span className="text-xs text-neutral-600 w-20 shrink-0 pt-0.5">Editorial</span>
            <div className="flex-1 min-w-0">
              <SentimentBadge
                label={article.sentiment_label}
                score={article.sentiment_score}
                compact
              />
              <p className="text-xs text-neutral-500 mt-0.5">{article.sentiment_rationale}</p>
            </div>
          </div>
        )}
        {article.predicted_reaction_label && (
          <div className="flex items-start gap-2">
            <span className="text-xs text-neutral-600 w-20 shrink-0 pt-0.5">Predicted</span>
            <div className="flex-1 min-w-0">
              <SentimentBadge
                label={article.predicted_reaction_label}
                score={article.predicted_reaction_score ?? 0}
                compact
              />
              {article.predicted_reaction_rationale && (
                <p className="text-xs text-neutral-500 mt-0.5">{article.predicted_reaction_rationale}</p>
              )}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
