/** Placeholder rows while the first articles load. */
export function LoadingSkeleton() {
  return (
    <div className="space-y-4">
      {[...Array(6)].map((_, i) => (
        <div
          key={i}
          className="h-28 rounded-lg bg-neutral-800 animate-pulse"
          style={{ opacity: 1 - i * 0.12 }}
        />
      ))}
    </div>
  );
}

export function LoadError() {
  return (
    <div className="text-center py-20">
      <p className="text-red-400 mb-2">Failed to load articles</p>
      <p className="text-neutral-500 text-sm">
        Is the harvester server running?{" "}
        <code className="text-neutral-400">python -m harvester serve</code>
      </p>
    </div>
  );
}

export function ReadingProgressBar({ read, total }: { read: number; total: number }) {
  return (
    <div className="mb-4">
      <div className="flex items-center justify-between text-xs text-neutral-700 mb-1">
        <span>{read} / {total} read</span>
        {read === total && (
          <span className="text-emerald-700">All caught up ✓</span>
        )}
      </div>
      <div className="h-0.5 bg-neutral-800 rounded-full overflow-hidden">
        <div
          className="h-full bg-neutral-600 rounded-full transition-all duration-500"
          style={{ width: `${(read / total) * 100}%` }}
        />
      </div>
    </div>
  );
}
