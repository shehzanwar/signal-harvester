import type { ReactNode } from "react";

// Tailwind needs the full class names present in source, hence the literal map.
const MARGIN = { 1: "mb-1", 2: "mb-2", 3: "mb-3" } as const;

export function SectionHeading({ children, mb = 2 }: { children: ReactNode; mb?: keyof typeof MARGIN }) {
  return (
    <h3 className={`text-xs font-semibold uppercase tracking-wider text-neutral-500 ${MARGIN[mb]}`}>
      {children}
    </h3>
  );
}
