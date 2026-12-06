/** Pull-to-refresh indicator. */
export function PullIndicator({
  pullDistance,
  threshold,
  refreshing,
}: {
  pullDistance: number;
  threshold: number;
  refreshing: boolean;
}) {
  return (
    <div
      className="fixed top-0 left-0 right-0 z-50 flex justify-center items-center pointer-events-none"
      style={{ height: pullDistance }}
      aria-hidden
    >
      <span className={`text-2xl transition-transform ${pullDistance > threshold ? "rotate-180" : ""}`}>
        {refreshing ? "⟳" : "↓"}
      </span>
    </div>
  );
}
