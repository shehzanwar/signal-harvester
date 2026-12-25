import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useArticleWithText } from "../hooks/useArticleDetail";
import { useStoryTaps } from "../hooks/usePersonal";
import { MAX_DRAG, usePanelSwipeDismiss } from "../hooks/usePanelSwipeDismiss";
import { recordEngagement } from "../lib/affinity";
import { useFocusTrap } from "../lib/hooks";
import { at, reasons } from "../lib/home";
import { isFollowed } from "../lib/personal";
import { minutesFor, placeIn, readingMinutes } from "../lib/reading";
import { noteOpened, noteRead } from "../lib/readLog";
import { IS_PRIVATE } from "../lib/session";
import { followedLabels, type TapAction } from "../lib/taps";
import type { Article, Coverage, Tier } from "../types";
import { followable } from "./CardMenu";
import { useHub } from "./context";
import { filmMark, when } from "./format";
import { Icon } from "./Icon";
import { PreviousCoverage, RelatedStories } from "./Related";
import { nextStory, type StoryList } from "./route";
import { StoryTrades } from "./StoryTrades";
import { FollowStory } from "./Thread";
import { useReadOnLeave } from "./useReadOnLeave";

const TIER_NAME: Record<Tier, string> = { T1: "Critical", T2: "Notable", T3: "Background", NOISE: "Noise" };

/** `beside`: it stands next to the list on a wide screen, so it is no pop-up. */
export function Story({ id, list, beside, onClose }: {
  id: string; list: StoryList | null; beside: boolean; onClose: () => void;
}) {
  const hub = useHub();
  const card = hub.find(id) ?? null;
  const { article, textPending } = useArticleWithText(card);
  const { panelRef, dragY, dragging, handlers } = usePanelSwipeDismiss(onClose, id);
  useFocusTrap(!beside, panelRef);
  const opening = useReadOnLeave(article?.id ?? null);
  const shownId = article?.id;
  useEffect(() => {
    if (IS_PRIVATE && article) noteOpened(article);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per story shown
  }, [shownId]);
  const place = list ? placeIn(list.ids, id) : null;
  const upNext = place?.next ?? null;

  // The panel is kept from story to story: each one starts at its top.
  useLayoutEffect(() => {
    if (panelRef.current) panelRef.current.scrollTop = 0;
  }, [id, panelRef]);

  // After Next, focus goes to the new headline.
  const moved = useRef(false);
  useEffect(() => {
    if (!moved.current) return;
    moved.current = false;
    panelRef.current?.querySelector<HTMLElement>(".story h1, .empty h2")?.focus({ preventScroll: true });
  }, [id, panelRef]);

  // Beside the list, the headline takes the focus as each story opens.
  useEffect(() => {
    if (beside) panelRef.current?.querySelector<HTMLElement>(".story h1, .empty h2")?.focus({ preventScroll: true });
  }, [beside, id, article?.id, panelRef]);

  const goNext = () => {
    if (!upNext) return;
    opening.next();
    moved.current = true;
    nextStory(upNext);
  };

  return (
    <div
      ref={panelRef as React.RefObject<HTMLDivElement>}
      className={place ? "story-page has-next" : "story-page"}
      role={beside ? "region" : "dialog"}
      aria-modal={beside ? undefined : true}
      aria-label="Story"
      style={{ transform: dragY ? `translateY(${Math.min(dragY, MAX_DRAG)}px)` : undefined, transition: dragging ? "none" : "transform 0.25s ease-out" }}
      {...handlers}
    >
      <div className="story-bar">
        <button type="button" className="back" onClick={onClose}>
          <Icon name="back" />
          Back
        </button>
        {article && (
          <>
            <button type="button" aria-pressed={hub.savedIds.has(article.id)} onClick={() => hub.toggleSave(article.id)}>
              <Icon name="bookmark" size={20} />
              {hub.savedIds.has(article.id) ? "Saved" : "Save"}
            </button>
            <button type="button" aria-pressed={hub.readIds.has(article.id)} onClick={() => hub.toggleRead(article.id)}>
              <Icon name="check" size={20} />
              {hub.readIds.has(article.id) ? "Read" : "Mark read"}
            </button>
          </>
        )}
      </div>
      {article ? (
        <Body key={article.id} article={article} textPending={textPending} />
      ) : (
        <div className="empty">
          <h2 tabIndex={-1}>{hub.loading ? "Loading the story" : "This story is no longer in the archive"}</h2>
          {!hub.loading && <p>Older, lesser stories are removed after a few weeks.</p>}
        </div>
      )}
      {place && (
        <nav className="next-bar" aria-label="Next story">
          {upNext ? (
            <button type="button" className="next" onClick={goNext}>
              <span className="what">Next: {hub.find(upNext)?.title}</span>
              <span className="of">{place.at} of {place.total}</span>
              <Icon name="chev" size={18} />
            </button>
          ) : (
            <div className="done">
              <span className="what">{list?.today ? "You're caught up" : "End of this list"}</span>
              <span className="of">{place.at} of {place.total}</span>
              {list?.today && <button type="button" className="outline" onClick={onClose}>Back</button>}
            </div>
          )}
        </nav>
      )}
    </div>
  );
}

function Body({ article, textPending }: { article: Article; textPending: boolean }) {
  const hub = useHub();
  const story = hub.storyOf(article.id);
  const [reading, setReading] = useState(false);
  const outlets = story?.outlets.length ?? article.cluster_sources?.length ?? 1;

  // Every other outlet: the export's list, plus stories merged with this one here.
  const others = new Map<string, Coverage>();
  for (const c of article.also ?? []) others.set(c.outlet, c);
  for (const m of story?.members ?? []) {
    if (m.id === article.id || others.has(m.feed_name)) continue;
    others.set(m.feed_name, { outlet: m.feed_name, url: m.url, title: m.title, published_at: m.published_at, access: m.access });
  }
  others.delete(article.feed_name);
  const coverage = [...others.values()].sort((a, b) => at(a.published_at) - at(b.published_at));
  // Sources the data names without a link to their story.
  const unlinked = (story?.outlets ?? article.cluster_sources ?? []).filter((s) => s !== article.feed_name && !others.has(s));
  const first = at(coverage[0]?.published_at) && at(coverage[0]?.published_at) < at(article.published_at)
    ? coverage[0].outlet : null;

  // The main button goes to a free outlet when this one isn't and another is.
  const library = article.library;
  const free = article.access && !library ? article.free_link ?? coverage.find((c) => !c.access) : undefined;
  const main = free ?? { outlet: article.feed_name, url: article.url };
  const social = [...(article.social ?? [])].sort((a, b) => b.score - a.score);
  const why = reasons(
    story ?? { id: article.id, lead: article, members: [article], tier: article.tier, outlets: [article.feed_name], places: {},
      headlines: {}, relevance: 0, interests: article.interests ?? [], published: "", arrived: "" },
    { follows: hub.follows, interestLabel: hub.interestLabel, learned: hub.learned(article) },
  );
  const film = filmMark(article);
  // Spending time on a story counts for "Because you read", kept on this device.
  const note = () => {
    if (IS_PRIVATE) noteRead(article);
  };
  const open = () => {
    recordEngagement(article, "open");
    note();
  };
  // Offered on the word count alone: the text itself may still be on its way.
  const minutes = article.reader_text ? readingMinutes(article.reader_text) : minutesFor(article.words ?? 0);

  return (
    <article className="story">
      <h1 tabIndex={-1}>{article.title}</h1>
      <p className="meta">
        <span>{article.feed_name}</span>
        {article.access && <span><span className="access">{article.access}</span></span>}
        <span>{when(article.published_at)}</span>
        {outlets > 1 && <span>{outlets} outlets</span>}
        {film && <span className="film">{film}{article.taste_match ? `: ${article.taste_match.title}` : ""}</span>}
      </p>
      {article.enrich_summary && <p className="lede">{article.enrich_summary}</p>}

      <div className="actions">
        {minutes > 0 && (
          <button type="button" className="primary" aria-expanded={reading} onClick={() => {
            if (!reading) note();
            setReading(!reading);
          }}>
            <Icon name="read" size={20} />
            {reading ? "Hide the article" : `Read here · ${minutes} min`}
          </button>
        )}
        <a className={minutes > 0 ? "outline" : "primary"} href={main.url} target="_blank" rel="noopener noreferrer" onClick={open}>
          <Icon name="out" size={20} />
          Open {main.outlet}{free ? ", free" : ""}
        </a>
        {free && (
          <a className="outline" href={article.url} target="_blank" rel="noopener noreferrer" onClick={open}>
            {article.feed_name}, {article.access}
          </a>
        )}
        {library && (
          <a className="outline" href={library.url} target="_blank" rel="noopener noreferrer" title={library.name} onClick={note}>
            Open via library
          </a>
        )}
      </div>

      {reading && (
        <div className="reader">
          {article.reader_text
            ? article.reader_text.split(/\n+/).filter(Boolean).map((p, i) => <p key={i}>{p}</p>)
            : <p role="status">{textPending ? "Loading the article\u2026" : "The article could not be loaded. It may need a signal."}</p>}
        </div>
      )}

      {(coverage.length > 0 || unlinked.length > 0) && (
        <>
          <h2>Also covered by</h2>
          {coverage.map((c) => (
            <a key={c.outlet} className="alt" href={c.url} target="_blank" rel="noopener noreferrer" onClick={note}>
              <span className="who">
                {c.outlet}
                {c.access && <span className="access">{c.access}</span>}
                {c.outlet === first && <span className="small">First reported</span>}
              </span>
              <span className="what">{c.title}</span>
            </a>
          ))}
          {unlinked.length > 0 && <p className="small">Also: {unlinked.join(", ")}</p>}
        </>
      )}

      {IS_PRIVATE && <RelatedStories id={article.id} />}
      {IS_PRIVATE && <PreviousCoverage id={article.id} />}

      {IS_PRIVATE && <StoryTrades id={article.id} />}

      {social.length > 0 && (
        <>
          <h2>Discussion</h2>
          {social.map((s) => (
            <a key={s.source} className="alt" target="_blank" rel="noopener noreferrer"
              href={s.permalink ?? `https://hn.algolia.com/?q=${encodeURIComponent(article.title)}`}>
              <span className="who">{s.source === "hn" ? "Hacker News" : s.source}</span>
              <span className="what">{s.score.toLocaleString()} points{s.comments > 0 && `, ${s.comments.toLocaleString()} comments`}</span>
            </a>
          ))}
        </>
      )}

      <p>
        <a className="outline" href={`https://www.reddit.com/search/?q=${encodeURIComponent(article.title)}`}
          target="_blank" rel="noopener noreferrer">
          <Icon name="search" size={18} />
          Search Reddit
        </a>
      </p>

      <FollowStory article={article} />

      {IS_PRIVATE && <Feedback article={article} />}

      <details>
        <summary>
          {article.archived ? "Details: tier and tags" : "Details: why it's here, tier, tone and tags"}
          <Icon name="chev" size={18} />
        </summary>
        {why.length > 0 && <p><b>Why ranked here:</b> {why.join(" ")}</p>}
        <p>{TIER_NAME[article.tier]} (Tier {article.tier.replace("T", "")}). {article.tier_rationale}</p>
        {article.sentiment_label && <p>Tone: {article.sentiment_label}. {article.sentiment_rationale}</p>}
        {article.predicted_reaction_label && (
          <p>Likely reaction: {article.predicted_reaction_label}. {article.predicted_reaction_rationale}</p>
        )}
        {!!article.entities?.length && <p>Names: {article.entities.join(", ")}</p>}
        {article.tags.length > 0 && <p>Tags: {article.tags.join(", ")}</p>}
      </details>
    </article>
  );
}

const TIERS: Tier[] = ["T1", "T2", "T3", "NOISE"];

/** Private site only: follows and feedback on one story. */
function Feedback({ article }: { article: Article }) {
  const hub = useHub();
  const sent = useStoryTaps(article.id, hub.personal?.pulled_at ?? null);

  const following = (name: string) =>
    hub.personal ? isFollowed(hub.personal, name) : followedLabels().includes(name);
  const done = (action: TapAction) => sent.includes(action);
  const names = followable(article);

  return (
    <details className="fold">
      <summary>
        {article.archived ? "Follow or mute" : "Follow, mute or tune"}
        <Icon name="chev" size={18} />
      </summary>
      {names.length > 0 && (
        <>
          <h2>Follow</h2>
          <div className="chips">
            {names.map((name) => (
              <button key={name} type="button" className="chip" aria-pressed={following(name)}
                onClick={() => (following(name)
                  ? hub.actions.unfollow({ id: name, label: name }, article)
                  : hub.actions.follow(name, article))}>
                <Icon name={following(name) ? "check" : "plus"} size={16} />
                {name.replace(/_/g, " ")}
              </button>
            ))}
          </div>
        </>
      )}
      <h2>Tune your feed</h2>
      <div className="tune">
        {/* The PC can't learn from a story it has deleted. */}
        {!article.archived && <>
          <button type="button" disabled={done("more")} onClick={() => hub.actions.tune(article, "more")}><Icon name="up" size={20} />More like this</button>
          <button type="button" disabled={done("less")} onClick={() => hub.actions.tune(article, "less")}><Icon name="down" size={20} />Less like this</button>
        </>}
        {article.tags.length > 0 && (
          <select aria-label="Mute topic: pick the tag" value="" disabled={done("mute_topic")}
            onChange={(e) => e.target.value && hub.actions.muteTopic(article, e.target.value)}>
            <option value="">{done("mute_topic") ? "Topic muted" : "Mute topic…"}</option>
            {article.tags.map((tag) => <option key={tag} value={tag}>Mute {tag}</option>)}
          </select>
        )}
        <button type="button" disabled={done("mute_source")}
          onClick={() => hub.actions.muteSource(article)}>
          <Icon name="mute" size={20} />
          {done("mute_source") ? "Source muted" : "Mute source"}
        </button>
        {!article.archived && (
          <select aria-label="Wrong tier: pick the right one" value="" disabled={done("wrong_tier")}
            onChange={(e) => e.target.value && hub.actions.wrongTier(article, e.target.value as Tier)}>
            <option value="">{done("wrong_tier") ? "Tier noted" : "Wrong tier…"}</option>
            {TIERS.filter((t) => t !== article.tier).map((t) => <option key={t} value={t}>Should be {TIER_NAME[t]}</option>)}
          </select>
        )}
      </div>
      <p className="small">Saved for your next run.</p>
    </details>
  );
}
