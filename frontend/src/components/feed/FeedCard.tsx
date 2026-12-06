import type { ComponentProps } from "react";
import type { Article } from "../../types";
import { ArticleCard } from "../ArticleCard";
import { MobileHeadlineCard } from "../MobileHeadlineCard";
import { SwipeableCard } from "../SwipeableCard";

// Routes every card render through one place: mobile always gets the
// lightweight headline variant (regardless of the desktop `compact`
// toggle — see the `t1Compact`/`t2Compact` comment in TieredFeed on why those
// two concerns are independent), desktop keeps ArticleCard as before.
export type CardProps = Omit<ComponentProps<typeof ArticleCard>, "article" | "compact">;

export function FeedCard({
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
