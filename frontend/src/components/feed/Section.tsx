import type { ReactNode } from "react";

export function DateLabel({ label }: { label: string }) {
  return (
    <div className="text-[10px] font-semibold uppercase tracking-widest text-neutral-600 mb-2 mt-1">
      {label}
    </div>
  );
}

export function Section({
  id,
  title,
  emoji,
  count,
  accent,
  children,
  collapsible,
  open,
  onToggle,
}: {
  id?: string;
  title: string;
  emoji: string;
  count: number;
  accent: string;
  children: ReactNode;
  collapsible?: boolean;
  open?: boolean;
  onToggle?: () => void;
}) {
  return (
    <section id={id}>
      <div className="flex items-center gap-2 mb-4">
        {collapsible ? (
          <button
            onClick={onToggle}
            className="flex items-center gap-2 text-left"
            aria-expanded={open}
          >
            <h2 className={`text-sm font-semibold uppercase tracking-wider ${accent}`}>
              {emoji} {title}
            </h2>
            <span className="text-neutral-500 text-sm">({count})</span>
            <span className="text-neutral-600 text-xs ml-1">{open ? "▲" : "▼"}</span>
          </button>
        ) : (
          <>
            <h2 className={`text-sm font-semibold uppercase tracking-wider ${accent}`}>
              {emoji} {title}
            </h2>
            <span className="text-neutral-500 text-sm">({count})</span>
          </>
        )}
        <div className="flex-1 h-px bg-neutral-800" />
      </div>
      {children}
    </section>
  );
}
