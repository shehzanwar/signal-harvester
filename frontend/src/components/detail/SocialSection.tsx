import type { SocialSignal } from "../../types";
import { SectionHeading } from "./SectionHeading";

function sourceSearchUrl(source: string, title: string): string {
  const q = encodeURIComponent(title);
  return source === "hn" ? `https://hn.algolia.com/?q=${q}` : "#";
}

/** Social signals — one row per source. */
export function SocialSection({ signals, title }: { signals: SocialSignal[]; title: string }) {
  return (
    <section>
      <SectionHeading>Social</SectionHeading>
      <div className="flex flex-col gap-2">
        {signals.map((s) => (
          <a
            key={s.source}
            href={s.permalink ?? sourceSearchUrl(s.source, title)}
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-2 text-sm text-orange-400 hover:text-orange-300 transition-colors"
          >
            <span className="font-semibold capitalize w-16">{s.source}</span>
            <span>
              {s.score.toLocaleString()} pts
              {s.comments > 0 && <> · {s.comments.toLocaleString()} comments</>}
            </span>
            <span className="text-neutral-600 text-xs">→</span>
          </a>
        ))}
      </div>
    </section>
  );
}
