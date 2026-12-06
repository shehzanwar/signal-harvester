import { useWindowVirtualizer } from "@tanstack/react-virtual";
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { collapseClusters } from "../lib/clusters";
import { maybeExplore, recordCategoryImpression } from "../lib/exploration";
import { useImpressionTracker, useIsMobile } from "../lib/hooks";
import type { Article } from "../types";
import { ArticleCard } from "./ArticleCard";
import { MobileHeadlineCard } from "./MobileHeadlineCard";
import { SwipeableCard } from "./SwipeableCard";

interface Props {
  articles: Article[];
  search: string;
  skipSearchFilter?: boolean;
  compact: boolean;
  mode?: "tiered" | "foryou";
  briefMode?: boolean;
  newSince?: Date | null;
  batchMode?: boolean;
  selectedIds?: ReadonlySet<string>;
  forYouOrder?: (reps: Article[]) => Article[];
  isMuted?: (a: Article) => boolean;
  lowInterest?: (a: Article) => boolean;
  readIds: Set<string>;
  savedIds: Set<string>;
  hideRead: boolean;
  showSavedOnly: boolean;
  focusedId: string | null;
  onDetail: (article: Article) => void;
  onToggleSave: (id: string) => void;
  onToggleRead: (id: string) => void;
  onToggleSelect?: (id: string) => void;
  onExitBriefMode?: () => void;
  statsSlot?: React.ReactNode;
  openedIdsRef?: React.RefObject<Set<string>>;
}

const T1_HERO_COUNT = 5;
const BRIEF_T1_LIMIT = 7;
const NOTABLE_RAIL_COUNT = 5;
const CROWD_RAIL_COUNT = 3;
// "The internet loved this, tiering underrated it" — a T3 needs real social
// traction to earn a spot here, not just a nonzero score.
const CROWD_RAIL_THRESHOLD = 200;

/** Recency-weighted score for the "Best of Notable" rail — social signal
 * matters, but a 6-day-old T2 with old engagement shouldn't outrank a
 * fresh one with less. Not full affinity scoring (that needs prefs/weights
 * threaded down from App.tsx, which this component doesn't currently take)
 * — a lighter proxy that still beats the plain publish-date sort T2 used
 * to get by default. */
function notableScore(a: Article): number {
  const social = a.social_score ?? 0;
  const ageMs = a.published_at ? Date.now() - new Date(a.published_at).getTime() : Number.MAX_SAFE_INTEGER;
  const ageDays = Math.max(ageMs / 86_400_000, 0);
  return social / (1 + ageDays);
}

function dateBucket(publishedAt?: string): "Today" | "Yesterday" | "This Week" | "Earlier" {
  if (!publishedAt) return "Earlier";
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const yesterday = new Date(today.getTime() - 86_400_000);
  const weekAgo = new Date(today.getTime() - 7 * 86_400_000);
  const d = new Date(publishedAt);
  const pub = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  if (pub >= today) return "Today";
  if (pub >= yesterday) return "Yesterday";
  if (pub >= weekAgo) return "This Week";
  return "Earlier";
}

function groupByDate(items: Article[]): Array<{ label: string; items: Article[] }> {
  const buckets: Partial<Record<string, Article[]>> = {};
  for (const a of items) {
    const b = dateBucket(a.published_at);
    (buckets[b] ??= []).push(a);
  }
  return (["Today", "Yesterday", "This Week", "Earlier"] as const)
    .filter((l) => buckets[l])
    .map((l) => ({ label: l, items: buckets[l]! }));
}

function DateLabel({ label }: { label: string }) {
  return (
    <div className="text-[10px] font-semibold uppercase tracking-widest text-neutral-600 mb-2 mt-1">
      {label}
    </div>
  );
}

// Routes every card render through one place: mobile always gets the
// lightweight headline variant (regardless of the desktop `compact`
// toggle — see the `t1Compact`/`t2Compact` comment below on why those two
// concerns are independent), desktop keeps ArticleCard as before.
type CardProps = Omit<React.ComponentProps<typeof ArticleCard>, "article" | "compact">;

function FeedCard({
  article,
  compact,
  isMobile,
  observeCard,
  ...rest
}: { article: Article; compact: boolean; isMobile: boolean; observeCard?: (el: HTMLElement | null) => void } & CardProps) {
  const card = isMobile ? (
    // Swipe is the only read/save affordance on the mobile card (it has no
    // room for tap buttons — see Task 2.2's notes). Disabled in batch-select
    // mode, where a tap already means "select" and an accidental swipe
    // shouldn't silently mutate read/save state for a card mid-selection.
    <SwipeableCard
      disabled={rest.batchMode}
      onSwipeLeft={() => rest.onToggleSave?.(article.id)}
      onSwipeRight={() => rest.onToggleRead?.(article.id)}
    >
      <MobileHeadlineCard article={article} {...rest} />
    </SwipeableCard>
  ) : (
    <ArticleCard article={article} compact={compact} {...rest} />
  );

  // Only T3 is worth observing for the impression tracker (Task 3.2) — T1/T2
  // are editorially important regardless of engagement. Skip the wrapper
  // entirely for other tiers rather than paying for an unused IntersectionObserver target.
  if (article.tier !== "T3" || !observeCard) return card;
  return (
    <div ref={observeCard} data-article-id={article.id}>
      {card}
    </div>
  );
}

// ── T3 virtualization ──────────────────────────────────────────────────────
// T3 ("Background") routinely holds 70%+ of all articles (4,624 of 6,406 in
// the current export) and always renders as a single-column list, so it's
// the one section worth virtualizing — T1 is capped at a handful of items
// and T2 renders as a responsive CSS grid (2-3 cols), which @tanstack's
// row-based virtualizer doesn't model without also tracking Tailwind's
// breakpoints in JS. Left as a normal render for now.
type T3Item = { type: "header"; label: string } | { type: "article"; article: Article };

function flattenT3(t3: Article[]): T3Item[] {
  const groups = groupByDate(t3);
  const showHeaders = groups.length > 1;
  const flat: T3Item[] = [];
  for (const { label, items } of groups) {
    if (showHeaders) flat.push({ type: "header", label });
    for (const a of items) flat.push({ type: "article", article: a });
  }
  return flat;
}

function VirtualizedT3List({
  items,
  cardProps,
  isMobile,
  observeCard,
}: {
  items: T3Item[];
  cardProps: (a: Article) => CardProps;
  isMobile: boolean;
  observeCard?: (el: HTMLElement | null) => void;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [scrollMargin, setScrollMargin] = useState(0);
  // Recompute after every commit, not just on mount: content above this
  // section (T1 hero, T2 grid) can change height as data/images settle,
  // which shifts this container's offsetTop out from under a one-shot
  // capture and desyncs the virtualizer's scroll-position math.
  // eslint-disable-next-line react-hooks/exhaustive-deps -- intentionally runs every commit; the offsetTop guard prevents update loops
  useLayoutEffect(() => {
    if (containerRef.current && containerRef.current.offsetTop !== scrollMargin) {
      setScrollMargin(containerRef.current.offsetTop);
    }
  });

  const virtualizer = useWindowVirtualizer({
    count: items.length,
    // Compact ArticleCard rows run ~57px, MobileHeadlineCard's two-line
    // layout runs closer to ~72px; date headers ~28px either way. Corrected
    // per-item after mount via measureElement — this estimate only affects
    // the very first paint.
    estimateSize: (i) => (items[i]?.type === "header" ? 28 : isMobile ? 72 : 57),
    overscan: 8,
    scrollMargin,
  });

  return (
    <div ref={containerRef} className="relative rounded-lg border border-neutral-800" style={{ height: virtualizer.getTotalSize() }}>
      {virtualizer.getVirtualItems().map((row) => {
        const item = items[row.index];
        return (
          <div
            key={row.key}
            data-index={row.index}
            ref={virtualizer.measureElement}
            style={{
              position: "absolute",
              top: 0,
              left: 0,
              width: "100%",
              transform: `translateY(${row.start - scrollMargin}px)`,
            }}
          >
            {item.type === "header" ? (
              <div className="px-1">
                <DateLabel label={item.label} />
              </div>
            ) : (
              <div className="border-b border-neutral-800 last:border-b-0">
                <FeedCard article={item.article} compact isMobile={isMobile} observeCard={observeCard} {...cardProps(item.article)} />
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function TieredFeed({
  articles,
  search,
  skipSearchFilter,
  compact,
  mode = "tiered",
  briefMode = false,
  newSince,
  batchMode = false,
  selectedIds,
  forYouOrder,
  isMuted,
  lowInterest,
  readIds,
  savedIds,
  hideRead,
  showSavedOnly,
  focusedId,
  onDetail,
  onToggleSave,
  onToggleRead,
  onToggleSelect,
  onExitBriefMode,
  statsSlot,
  openedIdsRef,
}: Props) {
  const isMobile = useIsMobile();
  // T1 and T2 compact list mode is only available on desktop — on mobile both
  // always render as full cards so all badges and the inline summary remain visible.
  const t1Compact = compact && !isMobile;
  const t2Compact = compact && !isMobile;

  const [showNoise, setShowNoise] = useState(false);
  // Collapsed by default (Part 3, Move 4 of the niches/T2-T3 proposal):
  // "the daily briefing is T1 + T2, T3 is archive" — reachable via this
  // toggle, search, niche views, and For You's own (low) weighting, but
  // no longer part of the default scroll on every visit.
  const [showT3, setShowT3] = useState(false);
  const [showRestT1, setShowRestT1] = useState(false);

  let filtered = articles;

  if (search && !skipSearchFilter) {
    const q = search.toLowerCase();
    filtered = filtered.filter(
      (a) =>
        a.title.toLowerCase().includes(q) ||
        (a.enrich_summary ?? "").toLowerCase().includes(q) ||
        a.tags.some((t) => t.toLowerCase().includes(q)),
    );
  }

  if (showSavedOnly) {
    filtered = filtered.filter((a) => savedIds.has(a.id));
  }

  if (hideRead) {
    filtered = filtered.filter((a) => !readIds.has(a.id));
  }

  // Muted tags/keywords hide cards everywhere.
  if (isMuted) {
    filtered = filtered.filter((a) => !isMuted(a));
  }

  // Collapse corroborating clusters to one representative each BEFORE splitting
  // into tiers, so a T1 representative also suppresses its lower-tier members.
  const reps = collapseClusters(filtered);

  // Impression tracking (Task 3.2) — see useImpressionTracker's own doc
  // comment for why this is a ref-callback rather than a container scan.
  const fallbackOpenedIdsRef = useRef<Set<string>>(new Set());
  const observeCard = useImpressionTracker(reps, openedIdsRef ?? fallbackOpenedIdsRef);

  // Category exploration (Task 3.4) — only meaningful in "For You" mode, but
  // computed unconditionally (hooks can't be called from inside the
  // mode === "foryou" branch below, which sits after two early returns).
  // `maybeExplore` rolls real randomness, so its result is memoized on the
  // ranked list's top-10 id signature rather than recomputed every render —
  // otherwise an unrelated re-render (toggling read/save on any card) would
  // re-roll the dice and could flicker a different explore pick in or out.
  const nonNoiseReps = useMemo(() => reps.filter((a) => a.tier !== "NOISE"), [reps]);
  const rankedForYou =
    mode === "foryou" && forYouOrder ? forYouOrder(reps).filter((a) => a.tier !== "NOISE") : nonNoiseReps;
  const exploreKey = mode === "foryou" ? rankedForYou.slice(0, 10).map((a) => a.id).join(",") : "";
  const exploredForYou = useMemo(
    () => (mode === "foryou" ? maybeExplore(rankedForYou, nonNoiseReps) : rankedForYou),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- exploreKey is the intended stability key, not rankedForYou/nonNoiseReps by reference
    [exploreKey, mode],
  );
  const shownCategoriesKey = useMemo(
    () => [...new Set(exploredForYou.map((a) => a.category).filter((c): c is string => !!c))].sort().join(","),
    [exploredForYou],
  );
  useEffect(() => {
    if (mode !== "foryou" || !shownCategoriesKey) return;
    for (const c of shownCategoriesKey.split(",")) recordCategoryImpression(c);
  }, [mode, shownCategoriesKey]);

  const cardProps = (a: Article) => ({
    isRead: readIds.has(a.id),
    isSaved: savedIds.has(a.id),
    isFocused: focusedId === a.id,
    isNew: newSince != null && !!a.published_at && new Date(a.published_at) > newSince,
    batchMode,
    isSelected: selectedIds?.has(a.id) ?? false,
    onDetail,
    onToggleSave,
    onToggleRead,
    onToggleSelect,
  });
  // Low-interest categories render compact so they take less space.
  const compactFor = (a: Article) => compact || (lowInterest?.(a) ?? false);

  if (filtered.length === 0) {
    return (
      <div className="text-center py-20 text-neutral-500">
        {search
          ? `No articles match "${search}"`
          : showSavedOnly
          ? "No saved articles. Star items to save them."
          : "Nothing here — try a different category or clear your mutes."}
      </div>
    );
  }

  // ── 5-Minute Brief: all T1 + top 3 T2 by social score, T3/NOISE hidden ────────
  if (briefMode) {
    const t1All = reps.filter((a) => a.tier === "T1");
    const t1b = t1All.slice(0, BRIEF_T1_LIMIT);
    const t2b = reps.filter((a) => a.tier === "T2");
    const top3 = [...t2b].sort((a, b) => (b.social_score ?? 0) - (a.social_score ?? 0)).slice(0, 3);
    const hiddenT1 = t1All.length - t1b.length;
    const hiddenT2 = t2b.length - top3.length;
    const hiddenOther = reps.filter((a) => a.tier === "T3" || a.tier === "NOISE").length;

    return (
      <div className="space-y-10">
        {t1b.length > 0 && (
          <Section title="Critical" emoji="🔴" count={t1All.length} accent="text-red-400">
            <div className="space-y-4">
              {t1b.map((a) => (
                <FeedCard key={a.id} article={a} compact={compact} isMobile={isMobile} {...cardProps(a)} />
              ))}
            </div>
          </Section>
        )}
        {top3.length > 0 && (
          <Section title="Notable" emoji="🟡" count={t2b.length} accent="text-amber-400">
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {top3.map((a) => (
                <FeedCard key={a.id} article={a} compact={false} isMobile={isMobile} {...cardProps(a)} />
              ))}
            </div>
          </Section>
        )}
        <div className="text-center py-4 border-t border-neutral-800">
          <p className="text-sm text-neutral-500 mb-2">
            {[hiddenT1 > 0 && `${hiddenT1} more critical`, hiddenT2 > 0 && `${hiddenT2} more notable`, hiddenOther > 0 && `${hiddenOther} background`]
              .filter(Boolean).join(" · ")} articles in the full briefing
          </p>
          {onExitBriefMode && (
            <button
              onClick={onExitBriefMode}
              className="text-xs px-3 py-1.5 rounded border border-neutral-700 text-neutral-400
                         hover:text-neutral-200 hover:border-neutral-500 transition-colors"
            >
              Read full briefing →
            </button>
          )}
        </div>
      </div>
    );
  }

  // ── For You: a single ranked, cross-tier list ────────────────────────────────
  if (mode === "foryou") {
    return (
      <div className="space-y-3">
        {exploredForYou.map((a) => (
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

  const t1 = reps.filter((a) => a.tier === "T1");
  const t2 = reps.filter((a) => a.tier === "T2");
  const t3 = reps.filter((a) => a.tier === "T3");
  const noise = reps.filter((a) => a.tier === "NOISE");

  const heroT1 = t1.slice(0, T1_HERO_COUNT);
  const restT1 = t1.slice(T1_HERO_COUNT);
  const injectInT1 = !!statsSlot && t1.length > 0;

  // "Best of Notable" + "The crowd disagrees" rails — only in the main
  // Tiered view (not brief/For You, which are already curated/ranked
  // subsets): the fix for T2/T3 stories getting buried below a long T1
  // wall is surfacing a handful of them right above the fold, not just
  // making the full T2/T3 sections marginally more prominent.
  const showRails = mode === "tiered" && !briefMode;
  const bestOfNotable = showRails
    ? t2.slice().sort((a, b) => notableScore(b) - notableScore(a)).slice(0, NOTABLE_RAIL_COUNT)
    : [];
  const crowdDisagrees = showRails
    ? t3
        .filter((a) => (a.social_score ?? 0) >= CROWD_RAIL_THRESHOLD)
        .sort((a, b) => (b.social_score ?? 0) - (a.social_score ?? 0))
        .slice(0, CROWD_RAIL_COUNT)
    : [];

  return (
    <div className="space-y-10">
      {/* T1 — top 5 rendered as a visually dominant "hero" block; the rest collapsed by default */}
      {t1.length > 0 && (
        <Section id="section-t1" title="Critical" emoji="🔴" count={t1.length} accent="text-red-400">
          {(() => {
            const heroGroups = groupByDate(heroT1);
            const showHeroHeaders = heroGroups.length > 1;
            return (
              <div className="space-y-6">
                {heroGroups.map(({ label, items }) => (
                  <div key={label}>
                    {showHeroHeaders && <DateLabel label={label} />}
                    <div className="space-y-4">
                      {items.map((a) => (
                        <FeedCard key={a.id} article={a} compact={false} isMobile={isMobile} {...cardProps(a)} />
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            );
          })()}

          {injectInT1 && <div className="mt-6">{statsSlot}</div>}

          {restT1.length > 0 && (
            <div className="mt-6">
              <button
                onClick={() => setShowRestT1((v) => !v)}
                className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-neutral-500 hover:text-neutral-300 transition-colors"
                aria-expanded={showRestT1}
              >
                <span className="text-neutral-600">{showRestT1 ? "▲" : "▼"}</span>
                All Critical ({t1.length})
              </button>
              {showRestT1 && (() => {
                const restGroups = groupByDate(restT1);
                const showRestHeaders = restGroups.length > 1;
                return (
                  <div className="mt-3 space-y-4">
                    {restGroups.map(({ label, items }) => (
                      <div key={label}>
                        {showRestHeaders && <DateLabel label={label} />}
                        <div className={t1Compact || isMobile ? "divide-y divide-neutral-800 rounded-lg border border-neutral-800" : "space-y-4"}>
                          {items.map((a) => (
                            <FeedCard key={a.id} article={a} compact={t1Compact} isMobile={isMobile} {...cardProps(a)} />
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                );
              })()}
            </div>
          )}
        </Section>
      )}

      {/* Stats slot fallback: shown before T2 when no T1 articles exist */}
      {!injectInT1 && statsSlot && <div className="mb-2">{statsSlot}</div>}

      {/* Best of Notable — top T2 by social+recency, always visible above
          the fold regardless of how long the T1 wall runs. */}
      {bestOfNotable.length > 0 && (
        <section>
          <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-amber-400/80 mb-3">
            🟡 Best of Notable
          </h2>
          <div className="divide-y divide-neutral-800 rounded-lg border border-neutral-800">
            {bestOfNotable.map((a) => (
              <FeedCard key={a.id} article={a} compact isMobile={isMobile} {...cardProps(a)} />
            ))}
          </div>
        </section>
      )}

      {/* The crowd disagrees — T3 stories the tiering model underrated but
          that clearly resonated with real engagement elsewhere. */}
      {crowdDisagrees.length > 0 && (
        <section>
          <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-blue-400/80 mb-3">
            🔵 The Crowd Disagrees
          </h2>
          <div className="divide-y divide-neutral-800 rounded-lg border border-neutral-800">
            {crowdDisagrees.map((a) => (
              <FeedCard key={a.id} article={a} compact isMobile={isMobile} {...cardProps(a)} />
            ))}
          </div>
        </section>
      )}

      {/* T2 */}
      {t2.length > 0 && (
        <Section id="section-t2" title="Notable" emoji="🟡" count={t2.length} accent="text-amber-400">
          {(() => {
            const groups = groupByDate(t2);
            const showHeaders = groups.length > 1;
            return (
              <div className="space-y-4">
                {groups.map(({ label, items }) => (
                  <div key={label}>
                    {showHeaders && <DateLabel label={label} />}
                    <div
                      className={
                        t2Compact || isMobile
                          ? "divide-y divide-neutral-800 rounded-lg border border-neutral-800"
                          : "grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
                      }
                    >
                      {items.map((a) => (
                        <FeedCard key={a.id} article={a} compact={t2Compact} isMobile={isMobile} {...cardProps(a)} />
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            );
          })()}
        </Section>
      )}

      {/* T3 */}
      {t3.length > 0 && (
        <Section
          id="section-t3"
          title="Background"
          emoji="🔵"
          count={t3.length}
          accent="text-blue-400"
          collapsible
          open={showT3}
          onToggle={() => setShowT3((v) => !v)}
        >
          {showT3 && (
            <VirtualizedT3List items={flattenT3(t3)} cardProps={cardProps} isMobile={isMobile} observeCard={observeCard} />
          )}
        </Section>
      )}

      {/* Noise */}
      <div className="text-xs text-neutral-600 text-center pt-2 border-t border-neutral-800">
        {noise.length > 0 && (
          <>
            <button
              onClick={() => setShowNoise((v) => !v)}
              className="hover:text-neutral-400 underline underline-offset-2 transition-colors"
            >
              {noise.length} item{noise.length !== 1 ? "s" : ""} filtered as noise
            </button>
            {showNoise && (
              <div className="mt-3 divide-y divide-neutral-800 rounded border border-neutral-800 text-left">
                {noise.map((a) => (
                  <FeedCard key={a.id} article={a} compact isMobile={isMobile} {...cardProps(a)} />
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

function Section({
  id,
  title,
  emoji,
  count,
  accent,
  children,
  collapsible,
  open,
  onToggle,
}: {
  id?: string;
  title: string;
  emoji: string;
  count: number;
  accent: string;
  children: React.ReactNode;
  collapsible?: boolean;
  open?: boolean;
  onToggle?: () => void;
}) {
  return (
    <section id={id}>
      <div className="flex items-center gap-2 mb-4">
        {collapsible ? (
          <button
            onClick={onToggle}
            className="flex items-center gap-2 text-left"
            aria-expanded={open}
          >
            <h2 className={`text-sm font-semibold uppercase tracking-wider ${accent}`}>
              {emoji} {title}
            </h2>
            <span className="text-neutral-500 text-sm">({count})</span>
            <span className="text-neutral-600 text-xs ml-1">{open ? "▲" : "▼"}</span>
          </button>
        ) : (
          <>
            <h2 className={`text-sm font-semibold uppercase tracking-wider ${accent}`}>
              {emoji} {title}
            </h2>
            <span className="text-neutral-500 text-sm">({count})</span>
          </>
        )}
        <div className="flex-1 h-px bg-neutral-800" />
      </div>
      {children}
    </section>
  );
}
