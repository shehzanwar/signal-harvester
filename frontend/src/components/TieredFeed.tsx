import type { ReactNode, RefObject } from "react";
import { useRef, useState } from "react";
import { useExploredForYou } from "../hooks/useExploredForYou";
import { collapseClusters } from "../lib/clusters";
import { filterArticles } from "../lib/filterArticles";
import { useImpressionTracker, useIsMobile } from "../lib/hooks";
import type { Article } from "../types";
import { BriefView } from "./feed/BriefView";
import { ForYouList } from "./feed/ForYouList";
import { TieredView } from "./feed/TieredView";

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
  statsSlot?: ReactNode;
  openedIdsRef?: RefObject<Set<string>>;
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

  // Section expand/collapse state is held here (not in TieredView) so it
  // survives switching between Tiered / 5-min / For You.
  const [showNoise, setShowNoise] = useState(false);
  // Collapsed by default (Part 3, Move 4 of the niches/T2-T3 proposal):
  // "the daily briefing is T1 + T2, T3 is archive" — reachable via this
  // toggle, search, niche views, and For You's own (low) weighting, but
  // no longer part of the default scroll on every visit.
  const [showT3, setShowT3] = useState(false);
  const [showRestT1, setShowRestT1] = useState(false);

  const filtered = filterArticles(articles, {
    search, skipSearchFilter, showSavedOnly, savedIds, hideRead, readIds, isMuted,
  });

  // Collapse corroborating clusters to one representative each BEFORE splitting
  // into tiers, so a T1 representative also suppresses its lower-tier members.
  const reps = collapseClusters(filtered);

  // Impression tracking (Task 3.2) — see useImpressionTracker's own doc
  // comment for why this is a ref-callback rather than a container scan.
  const fallbackOpenedIdsRef = useRef<Set<string>>(new Set());
  const observeCard = useImpressionTracker(reps, openedIdsRef ?? fallbackOpenedIdsRef);

  const exploredForYou = useExploredForYou(reps, mode, forYouOrder);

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

  if (briefMode) {
    return (
      <BriefView
        reps={reps}
        compact={compact}
        isMobile={isMobile}
        cardProps={cardProps}
        onExitBriefMode={onExitBriefMode}
      />
    );
  }

  if (mode === "foryou") {
    return <ForYouList articles={exploredForYou} compactFor={compactFor} isMobile={isMobile} cardProps={cardProps} />;
  }

  return (
    <TieredView
      reps={reps}
      statsSlot={statsSlot}
      isMobile={isMobile}
      t1Compact={t1Compact}
      t2Compact={t2Compact}
      cardProps={cardProps}
      observeCard={observeCard}
      showRestT1={showRestT1}
      onToggleRestT1={() => setShowRestT1((v) => !v)}
      showT3={showT3}
      onToggleT3={() => setShowT3((v) => !v)}
      showNoise={showNoise}
      onToggleNoise={() => setShowNoise((v) => !v)}
    />
  );
}
