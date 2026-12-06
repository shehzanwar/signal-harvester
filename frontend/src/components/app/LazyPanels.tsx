import { lazy, Suspense } from "react";
import type { Article } from "../../types";

// Split out of the initial bundle — each is only requested the first time
// it's actually opened (detail panel, preferences sheet, stats sheet), not
// on first paint. All three already return null internally when closed, so
// gating the JSX on that same condition (see the callers below) means the
// lazy import is only triggered on first open, not on mount.
const DetailPanel = lazy(() => import("../DetailPanel").then((m) => ({ default: m.DetailPanel })));
const PrefsPanel = lazy(() => import("../PrefsPanel").then((m) => ({ default: m.PrefsPanel })));
const StatsPanel = lazy(() => import("../StatsPanel").then((m) => ({ default: m.StatsPanel })));

const fallback = <div className="fixed inset-0 bg-black/50 z-40" aria-hidden />;

type DetailProps = React.ComponentProps<typeof DetailPanel>;
type PrefsProps = React.ComponentProps<typeof PrefsPanel>;
type StatsProps = React.ComponentProps<typeof StatsPanel>;

export function LazyDetailPanel(props: DetailProps & { article: Article }) {
  return (
    <Suspense fallback={fallback}>
      <DetailPanel {...props} />
    </Suspense>
  );
}

export function LazyPrefsPanel(props: PrefsProps) {
  return (
    <Suspense fallback={fallback}>
      <PrefsPanel {...props} />
    </Suspense>
  );
}

export function LazyStatsPanel(props: StatsProps) {
  return (
    <Suspense fallback={fallback}>
      <StatsPanel {...props} />
    </Suspense>
  );
}
