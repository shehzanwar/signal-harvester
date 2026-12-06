import type { ReactNode } from "react";
import { groupByDate, notableScore } from "../../lib/feedGroups";
import type { Article } from "../../types";
import { FeedCard, type CardProps } from "./FeedCard";
import { DateLabel, Section } from "./Section";
import { flattenT3, VirtualizedT3List } from "./VirtualizedT3List";

const T1_HERO_COUNT = 5;
const NOTABLE_RAIL_COUNT = 5;
const CROWD_RAIL_COUNT = 3;
// "The internet loved this, tiering underrated it" — a T3 needs real social
// traction to earn a spot here, not just a nonzero score.
const CROWD_RAIL_THRESHOLD = 200;

interface Props {
  reps: Article[];
  statsSlot?: ReactNode;
  isMobile: boolean;
  t1Compact: boolean;
  t2Compact: boolean;
  cardProps: (a: Article) => CardProps;
  observeCard: (el: HTMLElement | null) => void;
  // Expand/collapse state lives in TieredFeed so it survives switching modes.
  showRestT1: boolean;
  onToggleRestT1: () => void;
  showT3: boolean;
  onToggleT3: () => void;
  showNoise: boolean;
  onToggleNoise: () => void;
}

/** The default view: Critical hero + rails, Notable grid, collapsible Background, noise footer. */
export function TieredView({
  reps,
  statsSlot,
  isMobile,
  t1Compact,
  t2Compact,
  cardProps,
  observeCard,
  showRestT1,
  onToggleRestT1,
  showT3,
  onToggleT3,
  showNoise,
  onToggleNoise,
}: Props) {
  const t1 = reps.filter((a) => a.tier === "T1");
  const t2 = reps.filter((a) => a.tier === "T2");
  const t3 = reps.filter((a) => a.tier === "T3");
  const noise = reps.filter((a) => a.tier === "NOISE");

  const heroT1 = t1.slice(0, T1_HERO_COUNT);
  const restT1 = t1.slice(T1_HERO_COUNT);
  const injectInT1 = !!statsSlot && t1.length > 0;

  // "Best of Notable" + "The crowd disagrees" rails — only in this main
  // Tiered view (not brief/For You, which are already curated/ranked
  // subsets): the fix for T2/T3 stories getting buried below a long T1
  // wall is surfacing a handful of them right above the fold, not just
  // making the full T2/T3 sections marginally more prominent.
  const bestOfNotable = t2.slice().sort((a, b) => notableScore(b) - notableScore(a)).slice(0, NOTABLE_RAIL_COUNT);
  const crowdDisagrees = t3
    .filter((a) => (a.social_score ?? 0) >= CROWD_RAIL_THRESHOLD)
    .sort((a, b) => (b.social_score ?? 0) - (a.social_score ?? 0))
    .slice(0, CROWD_RAIL_COUNT);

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
                onClick={onToggleRestT1}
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
          onToggle={onToggleT3}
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
              onClick={onToggleNoise}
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
