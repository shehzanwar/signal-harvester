import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { recordEngagement } from "../lib/affinity";
import { clusterSiblings } from "../lib/clusters";
import { formatRelative } from "../lib/format";
import { useFocusTrap, useIsMobile } from "../lib/hooks";
import type { Article, Comment } from "../types";
import { SentimentBadge } from "./SentimentBadge";
import { TierBadge } from "./TierBadge";

const DISMISS_THRESHOLD = 150;
const MAX_DRAG = 300;

const SOURCE_LABEL: Record<string, string> = {
  hn: "Hacker News", reddit: "Reddit", bluesky: "Bluesky",
  lemmy: "Lemmy", mastodon: "Mastodon", twitter: "Twitter/X", youtube: "YouTube",
};

function sourceSearchUrl(source: string, title: string): string {
  const q = encodeURIComponent(title);
  switch (source) {
    case "twitter": return `https://x.com/search?q=${q}`;
    case "youtube": return `https://www.youtube.com/results?search_query=${q}`;
    case "hn": return `https://hn.algolia.com/?q=${q}`;
    case "reddit": return `https://www.reddit.com/search/?q=${q}`;
    case "bluesky": return `https://bsky.app/search?q=${q}`;
    default: return "#";
  }
}

interface Props {
  article: Article | null;
  clusterMembers?: Map<string, Article[]>;
  whyRanked?: { label: string; value: number }[] | null;
  onClose: () => void;
  isSaved: boolean;
  isRead: boolean;
  onToggleSave: (id: string) => void;
  onToggleRead: (id: string) => void;
  onMute?: (a: Article) => void;
}

export function DetailPanel({
  article,
  clusterMembers,
  whyRanked,
  onClose,
  isSaved,
  isRead,
  onToggleSave,
  onToggleRead,
  onMute,
}: Props) {
  // Close on Escape
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handler);
    return () => document.removeEventListener("keydown", handler);
  }, [onClose]);

  const [comments, setComments] = useState<Comment[]>([]);
  useEffect(() => {
    if (!article) {
      setComments([]);
      return;
    }
    let cancelled = false;
    api.comments(article.id).then((c) => {
      if (!cancelled) setComments(c);
    }).catch(() => {
      if (!cancelled) setComments([]);
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refetch only when the article id changes, not on every object identity change
  }, [article?.id]);

  // Swipe-down-to-dismiss (mobile only — see onPointerDown's isMobile guard).
  // Only arms when the panel is scrolled to the very top: a downward drag
  // there is otherwise a dead gesture (can't scroll further up anyway), so
  // repurposing it for dismiss doesn't fight the panel's own scrolling.
  const isMobile = useIsMobile();
  const panelRef = useRef<HTMLElement>(null);
  useFocusTrap(!!article, panelRef);
  const [dragY, setDragY] = useState(0);
  const [dragging, setDragging] = useState(false);
  const dragStartY = useRef(0);
  const dragArmed = useRef(false);
  const activePointerId = useRef<number | null>(null);

  const onPanelPointerDown = (e: React.PointerEvent) => {
    if (!isMobile) return;
    if (!panelRef.current || panelRef.current.scrollTop > 0) return;
    dragStartY.current = e.clientY;
    dragArmed.current = true;
    activePointerId.current = e.pointerId;
  };

  const onPanelPointerMove = (e: React.PointerEvent) => {
    if (!dragArmed.current || activePointerId.current !== e.pointerId) return;
    const dy = e.clientY - dragStartY.current;
    if (dy <= 0) return; // upward/no movement — leave native scroll alone
    // The panel is a modal overlay mounted alongside the page's own
    // pull-to-refresh handler (App.tsx) — without this, dragging the panel
    // down to dismiss would also bubble up and open the pull-to-refresh
    // indicator behind it.
    e.stopPropagation();
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      // best-effort only, see SwipeableCard's identical guard
    }
    setDragging(true);
    setDragY(Math.min(dy, MAX_DRAG));
  };

  const endPanelDrag = () => {
    if (dragY > DISMISS_THRESHOLD) {
      onClose();
    }
    setDragY(0);
    setDragging(false);
    dragArmed.current = false;
    activePointerId.current = null;
  };

  if (!article) return null;

  const siblings = clusterMembers ? clusterSiblings(article, clusterMembers) : [];
  const hasCluster = (article.cluster_size ?? 1) > 1;
  const social = (article.social ?? []).slice().sort((a, b) => b.score - a.score);
  const hasSocial = social.length > 0;

  const commentsBySource = new Map<string, Comment[]>();
  for (const c of comments) {
    (commentsBySource.get(c.source) ?? commentsBySource.set(c.source, []).get(c.source)!).push(c);
  }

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
        onPointerDown={onPanelPointerDown}
        onPointerMove={onPanelPointerMove}
        onPointerUp={endPanelDrag}
        onPointerCancel={endPanelDrag}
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

        {/* Header */}
        <div className="flex items-start justify-between gap-3 p-4 border-b border-neutral-800 sticky top-0 bg-neutral-900">
          <div className="flex items-center gap-2 flex-wrap">
            <TierBadge tier={article.tier} />
            <SentimentBadge
              label={article.sentiment_label}
              score={article.sentiment_score}
              rationale={article.sentiment_rationale}
              compact
            />
            {article.public_sentiment_label != null &&
            article.public_sentiment_score != null &&
            article.sentiment_confidence !== "predicted" ? (
              <SentimentBadge
                label={article.public_sentiment_label}
                score={article.public_sentiment_score}
                rationale={article.dominant_emotion ? `Dominant emotion: ${article.dominant_emotion}` : undefined}
                compact
              />
            ) : (
              article.predicted_reaction_label && article.predicted_reaction_score != null && (
                <SentimentBadge
                  label={article.predicted_reaction_label}
                  score={article.predicted_reaction_score}
                  rationale={article.predicted_reaction_rationale}
                  compact
                />
              )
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
          {whyRanked && whyRanked.length > 0 && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-2">
                Why ranked here
              </h3>
              <div className="flex flex-col gap-1">
                {whyRanked.map((r) => (
                  <div key={r.label} className="flex items-center gap-2 text-xs">
                    <span className="w-32 text-neutral-400">{r.label}</span>
                    <div className="flex-1 h-1.5 rounded-full bg-neutral-800 overflow-hidden">
                      <div
                        className={`h-full rounded-full ${r.value >= 0 ? "bg-green-500" : "bg-red-500"}`}
                        style={{ width: `${Math.min(100, (Math.abs(r.value) / 3) * 100)}%` }}
                      />
                    </div>
                    <span
                      className={`tabular-nums w-10 text-right ${r.value >= 0 ? "text-green-400" : "text-red-400"}`}
                    >
                      {r.value >= 0 ? "+" : ""}
                      {r.value.toFixed(1)}
                    </span>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Less like this — mute this story's tags */}
          {onMute && article.tags.length > 0 && (
            <button
              onClick={() => onMute(article)}
              className="text-xs px-3 py-1.5 rounded border border-neutral-700 text-neutral-400 hover:border-red-700 hover:text-red-400 transition-colors"
            >
              🔇 Less like this
            </button>
          )}

          {/* Summary */}
          {article.enrich_summary && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-1">
                Summary
              </h3>
              <p className="text-sm text-neutral-200 leading-relaxed">
                {article.enrich_summary}
              </p>
            </section>
          )}

          {/* Tier rationale */}
          {article.tier_rationale && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-1">
                Tier Rationale
              </h3>
              <p className="text-sm text-neutral-400 italic">{article.tier_rationale}</p>
            </section>
          )}

          {/* Perception: editorial tone + predicted/actual public reaction + gap */}
          {(article.sentiment_rationale || article.predicted_reaction_label || article.perception_gap != null) && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-2">
                Perception
              </h3>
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
                {/* Show comment-informed public sentiment if available, else predicted */}
                {(article.public_sentiment_label ?? article.predicted_reaction_label) && (
                  <div className="flex items-start gap-2">
                    <span className="text-xs text-neutral-600 w-20 shrink-0 pt-0.5">
                      {article.public_sentiment_label ? "Public" : "Predicted"}
                    </span>
                    <div className="flex-1 min-w-0">
                      <SentimentBadge
                        label={(article.public_sentiment_label ?? article.predicted_reaction_label)!}
                        score={(article.public_sentiment_score ?? article.predicted_reaction_score)!}
                        compact
                      />
                      {article.dominant_emotion && (
                        <span className="ml-2 text-xs text-neutral-500 italic">{article.dominant_emotion}</span>
                      )}
                      {!article.public_sentiment_label && article.predicted_reaction_rationale && (
                        <p className="text-xs text-neutral-500 mt-0.5">{article.predicted_reaction_rationale}</p>
                      )}
                      {/* Source attribution — only when real comments drove the score */}
                      {article.public_sentiment_label && (() => {
                        const sources = (article.social ?? []).filter(s => s.comments > 0);
                        const total = sources.reduce((n, s) => n + s.comments, 0);
                        if (total === 0) return null;
                        const SOURCE_LABEL: Record<string, string> = { hn: "HN", reddit: "Reddit", bluesky: "Bluesky", lemmy: "Lemmy", mastodon: "Mastodon", twitter: "Twitter/X", youtube: "YouTube" };
                        const parts = sources.map(s => `${SOURCE_LABEL[s.source] ?? s.source} ${s.comments}`).join(" · ");
                        return (
                          <p className="text-[11px] text-neutral-600 mt-1">
                            {total} comment{total !== 1 ? "s" : ""} · {parts}
                          </p>
                        );
                      })()}
                    </div>
                  </div>
                )}
                {/* Perception gap */}
                {article.perception_gap != null && (
                  <div className="flex items-center gap-2 pt-1 border-t border-neutral-800 mt-1">
                    <span className="text-xs text-neutral-600 w-20 shrink-0">Gap</span>
                    <span
                      className={`text-sm font-semibold tabular-nums ${
                        article.perception_gap < -0.2 ? "text-red-400"
                        : article.perception_gap > 0.2 ? "text-emerald-400"
                        : "text-neutral-400"
                      }`}
                    >
                      {article.perception_gap > 0 ? "+" : ""}{article.perception_gap.toFixed(2)}
                    </span>
                    <span className="text-xs text-neutral-600">
                      {article.perception_gap < -0.2
                        ? "public angrier than press"
                        : article.perception_gap > 0.2
                        ? "public more positive than press"
                        : "press and public broadly agree"}
                    </span>
                    {article.sentiment_confidence && article.sentiment_confidence !== "predicted" && (
                      <span className="ml-auto text-[10px] px-1.5 py-0.5 rounded bg-neutral-800 text-neutral-500 border border-neutral-700">
                        {article.sentiment_confidence}
                      </span>
                    )}
                  </div>
                )}
              </div>
            </section>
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

          {/* Entities — named people/orgs/places, distinct from the topic
              tags below. Absent on pre-v11 enrichments, so guarded the same
              way tags is. */}
          {article.entities && article.entities.length > 0 && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-2">
                Entities
              </h3>
              <div className="flex flex-wrap gap-1.5">
                {article.entities.map((entity) => (
                  <span
                    key={entity}
                    className="text-xs px-2 py-0.5 rounded bg-blue-950/40 text-blue-300 border border-blue-900/60"
                  >
                    {entity}
                  </span>
                ))}
              </div>
            </section>
          )}

          {/* Tags */}
          {article.tags.length > 0 && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-2">
                Tags
              </h3>
              <div className="flex flex-wrap gap-1.5">
                {article.tags.map((tag) => (
                  <span
                    key={tag}
                    className="text-xs px-2 py-0.5 rounded bg-neutral-800 text-neutral-300 border border-neutral-700"
                  >
                    {tag}
                  </span>
                ))}
              </div>
            </section>
          )}

          {/* Cluster corroboration — a chronological timeline when the
              actual sibling article data is loaded (has titles/urls/dates
              to sequence); falls back to a bare list of source names
              (article.cluster_sources) when clusterMembers wasn't passed in
              or none of the siblings are in the currently loaded dataset —
              in that case there's nothing to build a real timeline from. */}
          {hasCluster && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-3">
                📡 Story Timeline ({article.cluster_size} sources)
              </h3>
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
          )}

          {/* Social signals — one row per source */}
          {hasSocial && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-2">
                Social
              </h3>
              <div className="flex flex-col gap-2">
                {social.map((s) => (
                  <a
                    key={s.source}
                    href={s.permalink ?? sourceSearchUrl(s.source, article.title)}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="flex items-center gap-2 text-sm text-orange-400 hover:text-orange-300 transition-colors"
                  >
                    <span className="font-semibold capitalize w-16">{s.source}</span>
                    <span>
                      {s.score.toLocaleString()} pts
                      {s.comments > 0 && <> · {s.comments.toLocaleString()} comments</>}
                    </span>
                    <span className="text-neutral-600 text-xs">→</span>
                  </a>
                ))}
              </div>
            </section>
          )}

          {/* Public reaction — actual comment excerpts, top 3 per source */}
          {commentsBySource.size > 0 && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-2">
                Public Reaction
              </h3>
              <div className="flex flex-col gap-4">
                {[...commentsBySource.entries()].map(([source, srcComments]) => (
                  <div key={source}>
                    <div className="flex items-center justify-between mb-1.5">
                      <span className="text-xs font-semibold text-neutral-400">
                        {SOURCE_LABEL[source] ?? source}
                      </span>
                      <a
                        href={sourceSearchUrl(source, article.title)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-[11px] text-neutral-600 hover:text-neutral-400 transition-colors"
                      >
                        View all →
                      </a>
                    </div>
                    <div className="flex flex-col gap-2">
                      {srcComments.slice(0, 3).map((c, i) => (
                        <blockquote
                          key={i}
                          className="border-l-2 border-neutral-800 pl-3 py-0.5"
                        >
                          <p className="text-sm text-neutral-300 leading-relaxed line-clamp-4">
                            {c.text}
                          </p>
                          <footer className="flex items-center gap-2 mt-1 text-[11px] text-neutral-600">
                            {c.author && <span>@{c.author}</span>}
                            {c.score != null && <span>▲ {c.score}</span>}
                            {c.url && (
                              <a
                                href={c.url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="hover:text-neutral-400 transition-colors"
                                title="Open this comment"
                              >
                                ↗
                              </a>
                            )}
                          </footer>
                        </blockquote>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>

        {/* Footer */}
        <div className="p-4 border-t border-neutral-800">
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
