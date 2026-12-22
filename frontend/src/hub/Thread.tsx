// Following a story: choosing its names on the story page, the list on
// Following, and the timeline with one line a day. Private site only.
import { useEffect, useMemo, useState } from "react";
import { normalise } from "../lib/follows";
import { SECTIONS } from "../lib/home";
import { IS_PRIVATE } from "../lib/session";
import {
  MAX_STORIES, QUIET_DAYS, isQuiet, lines, newDays, pick, storyFromTap, suggestNames,
  type Day, type StoryDef, type StoryItem,
} from "../lib/stories";
import type { Article } from "../types";
import { Back, Empty, Title } from "./chrome";
import { useHub } from "./context";
import { Icon } from "./Icon";
import { href, navigate } from "./route";
import type { StoryChoice } from "./useActions";
import { useAllItems, useSeen, useThreads, type Thread } from "./useStories";

const dayLabel = new Intl.DateTimeFormat("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" });
const showDay = (day: string) => dayLabel.format(new Date(`${day}T12:00:00Z`));
const storyId = (name: string) => normalise(name).replace(/ /g, "-");
const count = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** A story still on the phone opens here; an older one at its outlet. */
function Line({ item, className, children }: { item: StoryItem; className: string; children: React.ReactNode }) {
  const hub = useHub();
  return hub.find(item.id) ? (
    <a className={className} href={href("story", item.id)}>{children}</a>
  ) : (
    <a className={className} href={item.url} target="_blank" rel="noopener noreferrer">{children}</a>
  );
}

function Days({ days, fresh }: { days: Day[]; fresh?: string }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <ol className="days">
      {days.map(({ day, line, others }) => (
        <li key={day}>
          <h3>
            {showDay(day)}
            {fresh !== undefined && day > fresh && <span className="new">New</span>}
          </h3>
          <Line item={line} className="day-line">
            <span className="what">{line.what ?? line.title}</span>
            <span className="small">
              {line.outlet}{line.outlets.length > 1 ? `, ${line.outlets.length} outlets` : ""}
            </span>
          </Line>
          {others.length > 0 && (
            <>
              <button type="button" className="more" aria-expanded={open === day}
                onClick={() => setOpen((d) => (d === day ? null : day))}>
                <span>{others.length} more</span>
                <Icon name={open === day ? "down" : "chev"} size={18} />
              </button>
              {open === day && others.map((o) => (
                <Line key={o.id} item={o} className="alt">
                  <span className="who">{o.outlet}</span>
                  <span className="what">{o.title}</span>
                </Line>
              ))}
            </>
          )}
        </li>
      ))}
    </ol>
  );
}

// ── choosing the names ───────────────────────────────────────────────────────

const parts = (text: string): string[] => text.split(",").map((p) => p.trim()).filter(Boolean);

/** The names, a second name to require and the sections, with the matching days shown at once. */
function StoryForm({ offered, initial, submit, onSubmit }: {
  offered: string[];
  initial?: StoryDef;
  submit: (id: string) => string;
  onSubmit: (choice: StoryChoice) => void;
}) {
  const [name, setName] = useState(initial?.name ?? offered[0] ?? "");
  const [also, setAlso] = useState(initial?.also.join(", ") ?? "");
  const [second, setSecond] = useState(initial?.needs.join(", ") ?? "");
  const [only, setOnly] = useState<string[]>(initial?.only ?? []);
  const [all, setAll] = useState(false);
  const { items, ready } = useAllItems(true);

  const choice: StoryChoice = {
    ...(initial && { id: initial.id }),
    name: name.trim(), also: parts(also), needs: parts(second), only,
  };
  const rule = JSON.stringify(choice);
  const days = useMemo(() => {
    const story = storyFromTap(rule, "");
    return story ? lines(pick(story, items)) : null;
  }, [rule, items]);
  const others = offered.filter((n) => normalise(n) !== normalise(name));

  return (
    <div className="found">
      <h3 className="ask">Which name?</h3>
      {offered.length > 0 && (
        <div className="chips">
          {offered.map((n) => (
            <button key={n} type="button" className="chip" aria-pressed={normalise(n) === normalise(name)}
              onClick={() => setName(n)}>
              {n}
            </button>
          ))}
        </div>
      )}
      <input className="input also name" value={name} maxLength={60} aria-label="Name to follow"
        placeholder="Or type a name" onChange={(e) => setName(e.target.value)} />
      <p className="count" role="status">
        {!days ? "Type a name of three letters or more." : !ready ? "Loading older stories…" : `${count(days.length, "day")} so far, shown below`}
      </p>

      <h3 className="ask">Must also mention<small>Optional. Separate alternatives with commas.</small></h3>
      {others.length > 0 && (
        <div className="chips">
          {others.map((n) => {
            const on = parts(second).some((p) => normalise(p) === normalise(n));
            return (
              <button key={n} type="button" className="chip" aria-pressed={on}
                onClick={() => setSecond((v) => (on ? parts(v).filter((p) => normalise(p) !== normalise(n)) : [...parts(v), n]).join(", "))}>
                {n}
              </button>
            );
          })}
        </div>
      )}
      <input className="input also name" value={second} maxLength={80} aria-label="Second name the story must mention"
        placeholder="A second name" onChange={(e) => setSecond(e.target.value)} />

      {initial && (
        <>
          <h3 className="ask">Also match<small>Other names for it, separated by commas.</small></h3>
          <input className="input also" value={also} maxLength={80} aria-label="Other names"
            placeholder="Another name" onChange={(e) => setAlso(e.target.value)} />
        </>
      )}

      <h3 className="ask">Only in<small>Nothing chosen means every section.</small></h3>
      <div className="chips">
        {SECTIONS.map((s) => {
          const on = only.includes(s.key);
          return (
            <button key={s.key} type="button" className="chip" aria-pressed={on}
              onClick={() => setOnly((v) => (on ? v.filter((k) => k !== s.key) : [...v, s.key]))}>
              {s.label}
            </button>
          );
        })}
      </div>

      {days && ready && (
        <>
          <h3>{count(days.length, "day")} so far</h3>
          {!days.length && <p className="warn">No headline names this yet. Days appear when one does.</p>}
          <Days days={all ? days : days.slice(0, 4)} />
          {days.length > 4 && (
            <button type="button" className="more" onClick={() => setAll((v) => !v)}>
              <span>{all ? "Show fewer days" : `${days.length - 4} more days`}</span>
            </button>
          )}
        </>
      )}
      <button type="button" className="primary" disabled={!days} onClick={() => onSubmit(choice)}>{submit(initial?.id ?? storyId(choice.name))}</button>
    </div>
  );
}

/** On the story page. */
export function FollowStory({ article }: { article: Article }) {
  const hub = useHub();
  const [open, setOpen] = useState(false);
  const [, mark] = useSeen();
  const followed = hub.personal?.stories ?? [];
  const here = useMemo(() => {
    const item = { id: article.id, day: "-", title: article.title, summary: article.enrich_summary ?? "",
      tags: article.tags, category: article.category ?? "", cluster: article.id, outlets: [], tier: "T3",
      url: "", outlet: "", published: "" };
    return (hub.personal?.stories ?? []).filter((s) => pick(s, [item]).length > 0);
  }, [article, hub.personal]);
  const offered = useMemo(() => suggestNames(article.title, article.entities ?? []), [article]);
  if (!IS_PRIVATE || !hub.personal) return null;

  return (
    <>
      <h2>Follow this story</h2>
      {here.map((s) => (
        <a key={s.id} className="link" href={href("thread", s.id)}>
          <span><b>{s.name}</b><small>You follow this story</small></span>
          <span className="end-n"><Icon name="chev" size={16} /></span>
        </a>
      ))}
      {followed.length >= MAX_STORIES ? (
        <p className="small">You follow {MAX_STORIES} stories, the most there can be. Stop one to add another.</p>
      ) : (
        <>
          <button type="button" className="more" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
            <span>{here.length ? "Follow another part of it" : "One line a day, as it develops"}</span>
            <Icon name={open ? "down" : "chev"} size={18} />
          </button>
          {open && <Choose article={article} offered={offered} mark={mark} done={() => setOpen(false)} />}
        </>
      )}
    </>
  );
}

function Choose({ article, offered, mark, done }: {
  article: Article;
  offered: string[];
  mark: (id: string, day: string) => void;
  done: () => void;
}) {
  const hub = useHub();
  const { items } = useAllItems(true);
  return (
    <StoryForm offered={offered}
      submit={(id) => (hub.personal?.stories?.some((s) => s.id === id) ? "Change the story you follow" : "Follow the story")}
      onSubmit={(choice) => {
      const story = storyFromTap(JSON.stringify(choice), "");
      if (!story) return;
      // Everything already there counts as seen: only what comes next is new.
      mark(story.id, lines(pick(story, items))[0]?.day ?? "");
      hub.actions.followStory(choice, article);
      done();
      navigate("thread", story.id);
    }} />
  );
}

// ── on Following ─────────────────────────────────────────────────────────────

export function StoriesSection() {
  const { threads, ready, today } = useThreads();
  return (
    <section className="sec">
      <h2>Stories<span>{threads.length}</span></h2>
      {threads.map((t) => <StoryRow key={t.story.id} thread={t} ready={ready} today={today} />)}
      {!threads.length && <p className="small">Open a story and choose Follow this story.</p>}
    </section>
  );
}

function StoryRow({ thread: { story, days }, ready, today }: { thread: Thread; ready: boolean; today: string }) {
  const [seen, mark] = useSeen();
  const latest = days[0]?.day ?? "";
  // A story followed on another device: what is there now counts as seen here.
  useEffect(() => {
    if (ready && seen[story.id] === undefined) mark(story.id, latest);
  }, [ready, seen, story.id, latest, mark]);
  const fresh = newDays(days, seen[story.id]);
  const quiet = ready && isQuiet(days, story.since, today);
  return (
    <a className="link" href={href("thread", story.id)}>
      <span>
        <b>{story.name}</b>
        <small>{days[0] ? `${showDay(days[0].day)}: ${days[0].line.title}` : ready ? "No days yet" : "Loading…"}</small>
      </span>
      <span className="end-n">
        {fresh > 0 ? <span className="new">{count(fresh, "new day")}</span> : quiet && "Quiet"}
        <Icon name="chev" size={16} />
      </span>
    </a>
  );
}

// ── the timeline ─────────────────────────────────────────────────────────────

export function ThreadScreen({ id }: { id: string }) {
  const { threads, ready, today } = useThreads();
  const thread = threads.find((t) => t.story.id === id);
  return (
    <>
      <Back to="following" label="Following" />
      {thread ? (
        <Timeline key={id} thread={thread} ready={ready} today={today} />
      ) : (
        <Empty title="You don't follow this story">
          <p>Open a story and choose Follow this story.</p>
        </Empty>
      )}
    </>
  );
}

function Timeline({ thread: { story, days }, ready, today }: { thread: Thread; ready: boolean; today: string }) {
  const hub = useHub();
  const [seen, mark] = useSeen();
  // What had been seen when the screen opened, so the marks stay while it is read.
  const [before] = useState(() => seen[story.id]);
  const [editing, setEditing] = useState(false);
  const latest = days[0]?.day ?? "";
  useEffect(() => {
    if (ready) mark(story.id, latest);
  }, [ready, story.id, latest, mark]);
  const stop = () => {
    hub.actions.unfollowStory(story);
    navigate("following");
  };

  return (
    <>
      <Title note={ready ? `${count(days.length, "day")}${story.needs.length ? `, only with ${story.needs.join(" or ")}` : ""}` : "Loading older stories"}>
        {story.name}
      </Title>
      <div className="tools">
        <button type="button" aria-expanded={editing} onClick={() => setEditing((v) => !v)}>
          <Icon name="filter" size={18} />Edit names
        </button>
        <button type="button" onClick={stop}>
          <Icon name="close" size={18} />Stop following
        </button>
      </div>
      {editing && (
        <StoryForm offered={[]} initial={story} submit={() => "Save changes"} onSubmit={(choice) => {
          hub.actions.followStory(choice);
          setEditing(false);
        }} />
      )}
      {ready && isQuiet(days, story.since, today) && (
        <div className="note">
          <h2>This story has gone quiet</h2>
          <p>Nothing new for {QUIET_DAYS} days or more.</p>
          <button type="button" className="primary" onClick={stop}>Stop following</button>
        </div>
      )}
      <section className="sec">
        <h2 className="sr-only">Timeline</h2>
        <Days days={days} fresh={before} />
        {ready && !days.length && <p className="small">No headline names this yet. Days appear when one does.</p>}
      </section>
    </>
  );
}
