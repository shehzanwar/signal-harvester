import { useEffect } from "react";
import { useArticleDetail } from "../hooks/useArticleDetail";
import { MAX_DRAG, usePanelSwipeDismiss } from "../hooks/usePanelSwipeDismiss";
import { recordEngagement } from "../lib/affinity";
import { clusterSiblings } from "../lib/clusters";
import { formatRelative } from "../lib/format";
import type { Personal } from "../lib/personal";
import { IS_PRIVATE } from "../lib/session";
import { useFocusTrap } from "../lib/hooks";
import type { Article } from "../types";
import { DetailHeader } from "./detail/DetailHeader";
import { FeedbackSection } from "./detail/FeedbackSection";
import { SectionHeading } from "./detail/SectionHeading";
import { SentimentSection } from "./detail/SentimentSection";
import { SocialSection } from "./detail/SocialSection";
import { StoryTimeline } from "./detail/StoryTimeline";
import { LibraryLink, ReaderView } from "./detail/ReaderSection";
import { EntitiesSection, TagsSection } from "./detail/TagChips";
import { WhyRankedSection } from "./detail/WhyRankedSection";

interface Props {
  article: Article | null;
  clusterMembers?: Map<string, Article[]>;
  whyRanked?: { label: string; value: number }[] | null;
  onClose: () => void;
  isSaved: boolean;
  isRead: boolean;
  onToggleSave: (id: string) => void;
  onToggleRead: (id: string) => void;
  onMute?: (a: Article, tag: string) => void;
  onMuteSource?: (a: Article) => void;
  personal?: Personal | null;
}

export function DetailPanel({
  article: card,
  clusterMembers,
  whyRanked,
  onClose,
  isSaved,
  isRead,
  onToggleSave,
  onToggleRead,
  onMute,
  onMuteSource,
  personal = null,
}: Props) {
  // Close on Escape
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handler);
    return () => document.removeEventListener("keydown", handler);
  }, [onClose]);

  const { panelRef, dragY, dragging, handlers } = usePanelSwipeDismiss(onClose);
  useFocusTrap(!!card, panelRef);
  const article = useArticleDetail(card);

  if (!article) return null;

  const siblings = clusterMembers ? clusterSiblings(article, clusterMembers) : [];
  const hasCluster = (article.cluster_size ?? 1) > 1;
  const social = (article.social ?? []).slice().sort((a, b) => b.score - a.score);
  const hasSocial = social.length > 0;

  return (
    <>
      {/* Backdrop — fades out as the panel is dragged away, so the dismiss
          gesture reads as "the panel is leaving," not just a static scrim */}
      <div
        className="fixed inset-0 bg-black/50 z-40"
        style={dragY > 0 ? { opacity: 1 - Math.min(dragY / MAX_DRAG, 1) * 0.7 } : undefined}
        onClick={onClose}
        aria-hidden
      />

      {/* Panel */}
      <aside
        ref={panelRef}
        {...handlers}
        style={{
          transform: dragY > 0 ? `translateY(${dragY}px)` : undefined,
          transition: dragging ? "none" : "transform 0.3s ease-out",
        }}
        className="fixed right-0 top-0 h-full w-full max-w-lg bg-neutral-900 border-l border-neutral-700
                   z-50 overflow-y-auto overscroll-contain shadow-2xl flex flex-col"
        role="dialog"
        aria-modal
        aria-label="Article detail"
      >
        {/* Drag handle — mobile only; signals the panel is swipe-dismissible */}
        <div className="sm:hidden flex justify-center pt-2 pb-1 shrink-0" aria-hidden>
          <div className="h-1 w-10 rounded-full bg-neutral-600" />
        </div>

        <DetailHeader
          article={article}
          isSaved={isSaved}
          isRead={isRead}
          onToggleSave={onToggleSave}
          onToggleRead={onToggleRead}
          onClose={onClose}
        />

        {/* Body */}
        <div className="p-4 flex-1 space-y-5">
          {/* Title */}
          <a
            href={article.url}
            target="_blank"
            rel="noopener noreferrer"
            onClick={() => recordEngagement(article, "open")}
            className="block text-lg font-semibold text-neutral-100 hover:text-white hover:underline leading-snug"
          >
            {article.title}
          </a>

          {/* Metadata row */}
          <p className="text-xs text-neutral-500">
            {article.feed_name}
            {article.published_at && (
              <> · {formatRelative(article.published_at)}</>
            )}
            {article.enriched_at && (
              <> · enriched {formatRelative(article.enriched_at)}</>
            )}
          </p>

          {/* Why ranked here (For You mode) */}
          {whyRanked && whyRanked.length > 0 && <WhyRankedSection rows={whyRanked} />}

          {/* Less like this — mute one of this story's tags */}
          {!IS_PRIVATE && onMute && article.tags.length > 0 && (
            <select
              aria-label="Less like this: pick a tag to mute"
              className="text-xs px-3 py-1.5 rounded border border-neutral-700 bg-neutral-900 text-neutral-400 hover:border-red-700 hover:text-red-400 transition-colors"
              value=""
              onChange={(e) => e.target.value && onMute(article, e.target.value)}
            >
              <option value="">🔇 Less like this…</option>
              {article.tags.map((tag) => (
                <option key={tag} value={tag}>
                  Mute {tag}
                </option>
              ))}
            </select>
          )}

          {/* Summary */}
          {article.enrich_summary && (
            <section>
              <SectionHeading mb={1}>Summary</SectionHeading>
              <p className="text-sm text-neutral-200 leading-relaxed">
                {article.enrich_summary}
              </p>
            </section>
          )}

          {/* Tier rationale */}
          {article.tier_rationale && (
            <section>
              <SectionHeading mb={1}>Tier Rationale</SectionHeading>
              <p className="text-sm text-neutral-400 italic">{article.tier_rationale}</p>
            </section>
          )}

          {(article.sentiment_rationale || article.predicted_reaction_label) && (
            <SentimentSection article={article} />
          )}

          {/* Taste match — Letterboxd/Trakt watch history (Part 2 of the
              niches proposal). Only ever set on entertainment-category
              articles that passed both the token-overlap pre-filter and
              LLM confirmation, so this is high-confidence when present. */}
          {article.taste_match && (
            <div className="text-sm px-3 py-2 rounded-lg bg-amber-900/20 border border-amber-800/50 text-amber-200">
              {article.taste_match.status === "watchlist"
                ? `On your Letterboxd/Trakt watchlist: ${article.taste_match.title}`
                : `You watched this ${article.taste_match.type === "show" ? "show" : "film"} on ${
                    article.taste_match.source === "letterboxd" ? "Letterboxd" : "Trakt"
                  }${article.taste_match.rating != null ? ` · rated ${article.taste_match.rating}` : ""}`}
            </div>
          )}

          {/* Entities — absent on pre-v11 enrichments, so guarded the same way tags is. */}
          {article.entities && article.entities.length > 0 && <EntitiesSection entities={article.entities} />}

          {article.tags.length > 0 && <TagsSection tags={article.tags} />}

          {article.reader_text && <ReaderView key={article.id} text={article.reader_text} />}

          {hasCluster && <StoryTimeline article={article} siblings={siblings} />}

          {hasSocial && <SocialSection signals={social} title={article.title} />}

          {IS_PRIVATE && (
            <FeedbackSection
              key={article.id}
              article={article}
              personal={personal}
              onMute={onMute}
              onMuteSource={onMuteSource}
            />
          )}
        </div>

        {/* Footer */}
        <div className="p-4 border-t border-neutral-800 space-y-2">
          {article.library && <LibraryLink library={article.library} />}
          <a
            href={article.url}
            target="_blank"
            rel="noopener noreferrer"
            className="block w-full text-center py-2 rounded-lg bg-neutral-800 hover:bg-neutral-700
                       text-sm text-neutral-200 hover:text-white transition-colors"
          >
            Open original article
          </a>
        </div>
      </aside>
    </>
  );
}
