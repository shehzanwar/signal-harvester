import { useState } from "react";
import { isFollowed, type Personal } from "../../lib/personal";
import { followedLabels, sendTap, toggleFollow, type TapAction } from "../../lib/taps";
import type { Article, Tier } from "../../types";
import { SectionHeading } from "./SectionHeading";

const TIERS: Tier[] = ["T1", "T2", "T3", "NOISE"];
const button =
  "text-xs px-3 py-2 rounded border border-neutral-700 text-neutral-300 hover:text-white disabled:text-neutral-500";

/** Private site only: feedback on a story, and follows for its names and tags. */
export function FeedbackSection({
  article,
  personal,
  onMute,
  onMuteSource,
}: {
  article: Article;
  /** Current follows; null when there is no personal.json. */
  personal: Personal | null;
  /** Hides the chosen tag on this device straight away. */
  onMute?: (a: Article, tag: string) => void;
  onMuteSource?: (a: Article) => void;
}) {
  const [sent, setSent] = useState<TapAction[]>([]);
  const [follows, setFollows] = useState(followedLabels);

  const following = (name: string) =>
    personal ? isFollowed(personal, name) : follows.includes(name);

  const tap = (action: TapAction, value: string | null = null) => {
    sendTap(action, article.id, value, article);
    setSent((done) => [...done, action]);
  };
  const choice = (action: TapAction, label: string, value: string | null = null) => (
    <button className={button} disabled={sent.includes(action)} onClick={() => tap(action, value)}>
      {sent.includes(action) ? "✓ " : ""}
      {label}
    </button>
  );
  const names = [...new Set([...(article.entities ?? []), ...article.tags])];

  return (
    <section className="space-y-3">
      <SectionHeading>Feedback</SectionHeading>
      <div className="flex flex-wrap gap-1.5">
        {choice("more", "More like this")}
        {choice("less", "Less like this")}
        {article.tags.length > 0 && (
          <select
            aria-label="Mute topic: pick the tag"
            className={`${button} bg-neutral-900`}
            value=""
            disabled={sent.includes("mute_topic")}
            onChange={(e) => {
              if (!e.target.value) return;
              tap("mute_topic", e.target.value);
              onMute?.(article, e.target.value);
            }}
          >
            <option value="">{sent.includes("mute_topic") ? "✓ Mute topic" : "Mute topic…"}</option>
            {article.tags.map((tag) => (
              <option key={tag} value={tag}>
                Mute {tag}
              </option>
            ))}
          </select>
        )}
        <button
          className={button}
          disabled={sent.includes("mute_source")}
          onClick={() => {
            tap("mute_source", article.feed_name);
            onMuteSource?.(article);
          }}
        >
          {sent.includes("mute_source") ? "✓ " : ""}Mute source
        </button>
        <select
          aria-label="Wrong tier: pick the right one"
          className={`${button} bg-neutral-900`}
          value=""
          disabled={sent.includes("wrong_tier")}
          onChange={(e) => e.target.value && tap("wrong_tier", e.target.value)}
        >
          <option value="">{sent.includes("wrong_tier") ? "✓ Wrong tier" : "Wrong tier…"}</option>
          {TIERS.filter((t) => t !== article.tier).map((t) => (
            <option key={t} value={t}>
              Should be {t}
            </option>
          ))}
        </select>
      </div>
      {names.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {names.map((name) => (
            <button
              key={name}
              className={button}
              aria-pressed={following(name)}
              onClick={() => setFollows(toggleFollow(name, article.id, following(name)))}
            >
              {following(name) ? "✓ Following " : "+ Follow "}
              {name}
            </button>
          ))}
        </div>
      )}
      <p className="text-xs text-neutral-500">Saved for your next run.</p>
    </section>
  );
}
