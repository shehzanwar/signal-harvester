// The "⋯" menu on a story card: quick feedback without opening the story.
// Private site only. Every choice closes the menu and offers Undo.
import { useEffect, useRef, useState } from "react";
import { useArticleDetail } from "../hooks/useArticleDetail";
import { useFocusTrap } from "../lib/hooks";
import { isFollowed } from "../lib/personal";
import { followedLabels } from "../lib/taps";
import type { Article, Tier } from "../types";
import { useHub } from "./context";
import { Icon, type IconName } from "./Icon";
import { useSheet } from "./useSheet";

type View = "main" | "topic" | "tier" | "follow";

const TIERS: [Tier, string][] = [["T1", "Critical"], ["T2", "Notable"], ["T3", "Background"], ["NOISE", "Noise"]];

/** Names and tags of a story that can be followed, as the story page offers them. */
export const followable = (a: Article): string[] => [...new Set([...(a.entities ?? []), ...a.tags])].slice(0, 12);

export function CardMenu({ article: card }: { article: Article }) {
  const hub = useHub();
  const article = useArticleDetail(card) ?? card;
  const [view, setView] = useState<View>("main");
  const ref = useRef<HTMLDivElement>(null);
  const close = useSheet(hub.closeMenu);
  useFocusTrap(true, ref);
  // A second list replaces the button that was focused: carry focus into it.
  useEffect(() => {
    if (view !== "main") ref.current?.querySelector<HTMLElement>(".option, .chip")?.focus();
  }, [view]);

  const act = (run: () => void) => {
    run();
    close();
  };
  const following = (name: string) =>
    hub.personal ? isFollowed(hub.personal, name) : followedLabels().includes(name);
  const item = (icon: IconName, label: string, tap: () => void, next = false) => (
    <button type="button" className="option" onClick={tap}>
      <Icon name={icon} size={20} />
      <span>{label}</span>
      {next && <Icon name="chev" size={16} />}
    </button>
  );
  const heading = { main: article.title, topic: "Mute which topic?", tier: "Which tier should it be?", follow: "Follow which?" };

  return (
    <>
      <div className="scrim" onClick={close} aria-hidden="true" />
      <div className="sheet" role="dialog" aria-modal="true" aria-label="Story options" ref={ref}
        onKeyDown={(e) => {
          if (e.key !== "Escape") return;
          e.stopPropagation();
          close();
        }}>
        <div className="sheet-head">
          <p>{heading[view]}</p>
          <button type="button" aria-label="Close" onClick={close}><Icon name="close" /></button>
        </div>
        {view === "main" && (
          <>
            {!article.archived && item("up", "More like this", () => act(() => hub.actions.tune(article, "more")))}
            {!article.archived && item("down", "Less like this", () => act(() => hub.actions.tune(article, "less")))}
            {article.tags.length > 0 && item("mute", "Mute topic", () => setView("topic"), true)}
            {item("close", "Mute source", () => act(() => hub.actions.muteSource(article)))}
            {!article.archived && item("flag", "Wrong tier", () => setView("tier"), true)}
            {followable(article).length > 0 && item("plus", "Follow", () => setView("follow"), true)}
          </>
        )}
        {view === "topic" && article.tags.map((tag) => (
          <button key={tag} type="button" className="option" onClick={() => act(() => hub.actions.muteTopic(article, tag))}>
            <span>{tag.replace(/_/g, " ")}</span>
          </button>
        ))}
        {view === "tier" && TIERS.filter(([t]) => t !== article.tier).map(([tier, name]) => (
          <button key={tier} type="button" className="option" onClick={() => act(() => hub.actions.wrongTier(article, tier))}>
            <span>{name}</span>
          </button>
        ))}
        {view === "follow" && (
          <div className="chips">
            {followable(article).map((name) => (
              <button key={name} type="button" className="chip" aria-pressed={following(name)}
                onClick={() => act(() => (following(name)
                  ? hub.actions.unfollow({ id: name, label: name }, article)
                  : hub.actions.follow(name, article)))}>
                <Icon name={following(name) ? "check" : "plus"} size={16} />
                {name.replace(/_/g, " ")}
              </button>
            ))}
          </div>
        )}
      </div>
    </>
  );
}
