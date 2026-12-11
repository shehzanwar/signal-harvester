import type { Article } from "../../types";
import { SentimentBadge } from "../SentimentBadge";
import { TierBadge } from "../TierBadge";

interface Props {
  article: Article;
  isSaved: boolean;
  isRead: boolean;
  onToggleSave: (id: string) => void;
  onToggleRead: (id: string) => void;
  onClose: () => void;
}

export function DetailHeader({ article, isSaved, isRead, onToggleSave, onToggleRead, onClose }: Props) {
  return (
    <div className="flex items-start justify-between gap-3 p-4 pt-[max(1rem,env(safe-area-inset-top))] border-b border-neutral-800 sticky top-0 bg-neutral-900">
      <div className="flex items-center gap-2 flex-wrap">
        <TierBadge tier={article.tier} />
        <SentimentBadge
          label={article.sentiment_label}
          score={article.sentiment_score}
          rationale={article.sentiment_rationale}
          compact
        />
        {article.predicted_reaction_label && article.predicted_reaction_score != null && (
          <SentimentBadge
            label={article.predicted_reaction_label}
            score={article.predicted_reaction_score}
            rationale={article.predicted_reaction_rationale}
            compact
          />
        )}
      </div>
      <div className="flex items-center gap-2 shrink-0">
        <button
          onClick={() => onToggleSave(article.id)}
          title={isSaved ? "Unsave" : "Save"}
          className="flex items-center justify-center text-lg leading-none p-1 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 rounded hover:bg-neutral-800 transition-colors"
          aria-pressed={isSaved}
        >
          {isSaved ? "★" : "☆"}
        </button>
        <button
          onClick={() => onToggleRead(article.id)}
          title={isRead ? "Mark unread" : "Mark read"}
          className="text-xs px-2 py-1 [@media(pointer:coarse)]:min-h-[40px] rounded border border-neutral-700 hover:bg-neutral-800 transition-colors text-neutral-400"
        >
          {isRead ? "Unread" : "Read"}
        </button>
        <button
          onClick={onClose}
          aria-label="Close detail panel"
          className="flex items-center justify-center text-neutral-500 hover:text-neutral-200 text-xl leading-none p-1 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 rounded hover:bg-neutral-800 transition-colors"
        >
          ×
        </button>
      </div>
    </div>
  );
}
