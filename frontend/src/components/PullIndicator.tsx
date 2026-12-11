import { Icon } from "../hub/Icon";

/** Pull-to-refresh indicator. */
export function PullIndicator({ pullDistance, threshold, refreshing }: { pullDistance: number; threshold: number; refreshing: boolean }) {
  return (
    <div className="pull" style={{ height: pullDistance }} aria-hidden="true">
      {refreshing ? "Refreshing…" : <Icon name={pullDistance > threshold ? "up" : "down"} />}
    </div>
  );
}
