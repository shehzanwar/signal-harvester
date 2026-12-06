import { useWindowVirtualizer } from "@tanstack/react-virtual";
import { useLayoutEffect, useRef, useState } from "react";
import { groupByDate } from "../../lib/feedGroups";
import type { Article } from "../../types";
import { FeedCard, type CardProps } from "./FeedCard";
import { DateLabel } from "./Section";

// ── T3 virtualization ──────────────────────────────────────────────────────
// T3 ("Background") routinely holds 70%+ of all articles (4,624 of 6,406 in
// the current export) and always renders as a single-column list, so it's
// the one section worth virtualizing — T1 is capped at a handful of items
// and T2 renders as a responsive CSS grid (2-3 cols), which @tanstack's
// row-based virtualizer doesn't model without also tracking Tailwind's
// breakpoints in JS. Left as a normal render for now.
type T3Item = { type: "header"; label: string } | { type: "article"; article: Article };

export function flattenT3(t3: Article[]): T3Item[] {
  const groups = groupByDate(t3);
  const showHeaders = groups.length > 1;
  const flat: T3Item[] = [];
  for (const { label, items } of groups) {
    if (showHeaders) flat.push({ type: "header", label });
    for (const a of items) flat.push({ type: "article", article: a });
  }
  return flat;
}

export function VirtualizedT3List({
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
