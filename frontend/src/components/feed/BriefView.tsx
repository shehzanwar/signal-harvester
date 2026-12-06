import type { Article } from "../../types";
import { FeedCard, type CardProps } from "./FeedCard";
import { Section } from "./Section";

const BRIEF_T1_LIMIT = 7;

/** 5-Minute Brief: all T1 + top 3 T2 by social score, T3/NOISE hidden. */
export function BriefView({
  reps,
  compact,
  isMobile,
  cardProps,
  onExitBriefMode,
}: {
  reps: Article[];
  compact: boolean;
  isMobile: boolean;
  cardProps: (a: Article) => CardProps;
  onExitBriefMode?: () => void;
}) {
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
