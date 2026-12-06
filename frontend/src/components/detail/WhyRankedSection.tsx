import { SectionHeading } from "./SectionHeading";

export function WhyRankedSection({ rows }: { rows: { label: string; value: number }[] }) {
  return (
    <section>
      <SectionHeading>Why ranked here</SectionHeading>
      <div className="flex flex-col gap-1">
        {rows.map((r) => (
          <div key={r.label} className="flex items-center gap-2 text-xs">
            <span className="w-32 text-neutral-400">{r.label}</span>
            <div className="flex-1 h-1.5 rounded-full bg-neutral-800 overflow-hidden">
              <div
                className={`h-full rounded-full ${r.value >= 0 ? "bg-green-500" : "bg-red-500"}`}
                style={{ width: `${Math.min(100, (Math.abs(r.value) / 3) * 100)}%` }}
              />
            </div>
            <span
              className={`tabular-nums w-10 text-right ${r.value >= 0 ? "text-green-400" : "text-red-400"}`}
            >
              {r.value >= 0 ? "+" : ""}
              {r.value.toFixed(1)}
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}
