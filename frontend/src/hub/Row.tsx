import { useContext, useRef, useState, type PointerEvent, type ReactNode } from "react";
import { TAP_SLOP } from "../lib/gestures";
import { WIDE } from "../lib/layout";
import type { Story } from "../lib/home";
import { IS_PRIVATE } from "../lib/session";
import type { Article } from "../types";
import { OpenStory, useHub } from "./context";
import { ago, filmMark, when } from "./format";
import { Icon } from "./Icon";
import { href } from "./route";

const THRESHOLD = 80;

/** Swipe left saves, swipe right marks read. A tap or a vertical drag passes through. */
export function useSwipe(onLeft: () => void, onRight: () => void) {
  const [offset, setOffset] = useState(0);
  const start = useRef<{ x: number; y: number; id: number } | null>(null);
  const axis = useRef<"x" | "y" | null>(null);
  const swiped = useRef(false);

  const end = () => {
    if (offset < -THRESHOLD) onLeft();
    else if (offset > THRESHOLD) onRight();
    if (Math.abs(offset) > THRESHOLD) navigator.vibrate?.(10);
    setOffset(0);
    start.current = axis.current = null;
  };

  return {
    offset,
    handlers: {
      onPointerDown: (e: PointerEvent) => {
        // Swipes are for touch: a mouse in the wide layout has none.
        if (e.pointerType === "mouse" && (e.button !== 0 || window.matchMedia(WIDE).matches)) return;
        swiped.current = false;
        start.current = { x: e.clientX, y: e.clientY, id: e.pointerId };
      },
      onPointerMove: (e: PointerEvent) => {
        const from = start.current;
        if (!from || from.id !== e.pointerId) return;
        const dx = e.clientX - from.x;
        const dy = e.clientY - from.y;
        if (!axis.current && Math.max(Math.abs(dx), Math.abs(dy)) > TAP_SLOP) {
          axis.current = Math.abs(dx) > Math.abs(dy) ? "x" : "y";
        }
        if (axis.current !== "x") return;
        e.stopPropagation(); // not a pull to refresh
        try {
          e.currentTarget.setPointerCapture(e.pointerId);
        } catch {
          /* the pointer is already gone */
        }
        swiped.current = true;
        setOffset(Math.max(-120, Math.min(120, dx)));
      },
      onPointerUp: end,
      onPointerCancel: end,
      onClickCapture: (e: { preventDefault: () => void; stopPropagation: () => void }) => {
        if (swiped.current) {
          e.preventDefault();
          e.stopPropagation();
          swiped.current = false;
        }
      },
      draggable: false,
    },
  };
}

interface Props {
  article: Article;
  story?: Story;
  variant?: "lead" | "slim" | "full";
  /** What the story is here for, shown first in the small line. */
  label?: string;
  /** The headline For you shows this story for, private site only. */
  because?: string;
  tier?: boolean;
  /** Show "New story" or "Rising" (Home only). */
  trend?: boolean;
  observe?: (el: HTMLElement | null) => void;
}

export function Row({ article, story: given, variant = "slim", label, because, tier, trend, observe }: Props) {
  const hub = useHub();
  const beside = useContext(OpenStory) === article.id;
  const story = given ?? hub.storyOf(article.id); // the same outlet count on every screen
  const read = hub.readIds.has(article.id);
  const saved = hub.savedIds.has(article.id);
  const { offset, handlers } = useSwipe(
    () => hub.toggleSave(article.id),
    () => hub.toggleRead(article.id),
  );
  const outlets = story?.outlets.length ?? article.cluster_sources?.length ?? 1;
  const film = filmMark(article);
  const heat = trend && story ? hub.trend(story) : null;
  const [revealed, setRevealed] = useState(false);
  // Lesser muted stories are left out of the lists; a Critical one is folded.
  // Judged on the report shown, which is a muted one only when there is no other.
  const muted = (story?.tier ?? article.tier) === "T1" ? hub.muted(article) : null;
  const level = story?.tier ?? article.tier;

  if (muted && !revealed) {
    return (
      <div className="row">
        <button type="button" className="folded" data-article-id={article.id} onClick={() => setRevealed(true)}>
          Muted: {muted}. Tap to show
        </button>
      </div>
    );
  }

  return (
    <div className={IS_PRIVATE ? "row has-menu" : "row"}>
      {offset !== 0 && (
        <div className={`under ${offset > 0 ? "read" : "save"}`} aria-hidden="true">
          {offset > 0 ? (read ? "Mark unread" : "Mark read") : saved ? "Remove" : "Save"}
        </div>
      )}
      <a
        ref={observe}
        className={`item ${variant}${read ? " is-read" : ""}`}
        href={href("story", article.id)}
        data-article-id={article.id}
        aria-current={beside ? "true" : undefined}
        style={offset ? { transform: `translateX(${offset}px)` } : undefined}
        {...handlers}
      >
        <h3>{article.title}</h3>
        {variant !== "slim" && article.enrich_summary && <p>{article.enrich_summary}</p>}
        {because && <span className="because">Because you read: {because}</span>}
        <span className="meta">
          {story && hub.isNew(story) && <span className="new">New</span>}
          {heat && <span className={`heat ${heat}`}>{heat === "new" ? "New story" : "Rising"}</span>}
          {!tier && level === "T1" && <span className="crit">Critical</span>}
          {!tier && level === "T2" && <span className="notable">Notable</span>}
          {tier && <span><span className={`tag ${article.tier.toLowerCase()}`}>{article.tier}</span></span>}
          {read && <span>Read</span>}
          {saved && <span>Saved</span>}
          {label && <span>{label}</span>}
          <span>{outlets > 1 ? `${outlets} outlets` : article.feed_name}</span>
          <span title={when(article.published_at)}>{ago(article.published_at)}</span>
          {film && <span className="film">{film}</span>}
        </span>
      </a>
      {IS_PRIVATE && (
        <button type="button" className="dots" aria-label={`Options for: ${article.title}`} onClick={() => hub.openMenu(article)}
          style={offset ? { transform: `translateX(${offset}px)` } : undefined}>
          <Icon name="dots" size={20} />
        </button>
      )}
    </div>
  );
}

/** Marks a whole list read, the stories behind "more" included. */
export function MarkAll({ stories }: { stories: Story[] }) {
  const hub = useHub();
  const ids = stories.map((s) => s.lead.id).filter((id) => !hub.readIds.has(id));
  if (!ids.length) return null;
  return (
    <div className="mark-all">
      <button type="button" className="outline" onClick={() => hub.markMany(ids, "read")}>
        <Icon name="check" size={20} />
        Mark all {ids.length} read
      </button>
    </div>
  );
}

export function More({ href: to, onClick, children }: { href?: string; onClick?: () => void; children: ReactNode }) {
  const body = (
    <>
      <span>{children}</span>
      <Icon name="chev" size={18} />
    </>
  );
  return to ? (
    <a className="more" href={to}>{body}</a>
  ) : (
    <button type="button" className="more" onClick={onClick}>{body}</button>
  );
}
