// Following: the follows and their week, adding one with its matches shown first,
// mutes, and what More and Less have changed. The demo only lists the profile's.
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { api } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { covers, normalise, tappedFollow, type Follow } from "../lib/follows";
import { BROAD, followStories, fullerNames, nudges, preview, strength } from "../lib/following";
import { SECTIONS, type FollowInfo } from "../lib/home";
import { MAX_ALSO } from "../lib/personal";
import { IS_PRIVATE } from "../lib/session";
import type { Article } from "../types";
import { Back, Empty, Title } from "./chrome";
import { useHub } from "./context";
import { ago } from "./format";
import { Icon } from "./Icon";
import { More, Row, useSwipe } from "./Row";
import { href } from "./route";
import { StoriesSection } from "./Thread";
import type { Settings } from "./useActions";

const KIND: Record<string, string> = { person: "Player", team: "Team", competition: "Competition" };
const NOTHING: Settings = { also: [], only: [] };

const sectionNames = (keys: string[]) =>
  SECTIONS.filter((s) => keys.includes(s.key)).map((s) => s.label).join(", ");

function useWeek() {
  const hub = useHub();
  return useMemo(() => followStories(hub.week, hub.personal), [hub.week, hub.personal]);
}

export function FollowingScreen({ id }: { id: string }) {
  const hub = useHub();
  const stories = useWeek();
  const editable = IS_PRIVATE && !!hub.personal;
  const defined = (follow: string) => hub.personal?.follows.find((f) => f.id === follow);
  const one = hub.follows.find((f) => f.id === id);

  if (id && one) {
    return <OneFollow key={one.id} follow={one} list={stories.get(one.id) ?? []} definition={editable ? defined(one.id) : undefined} />;
  }

  return (
    <>
      <Title note={editable ? "Counts are stories in the last 7 days." : "What this edition watches for, over the last 7 days."}>
        Following
      </Title>
      {editable && <AddFollow />}
      {editable && <StoriesSection />}
      <section className="sec">
        <h2>Your follows<span>{hub.follows.length}</span></h2>
        {hub.follows.map((f) => (
          <FollowRow key={f.id} follow={f} only={defined(f.id)?.only} editable={editable}
            count={hub.weekLoaded ? stories.get(f.id)?.length ?? 0 : null} />
        ))}
        {!hub.follows.length && <p className="small">You aren't following anything.</p>}
      </section>
      {editable && <Muted />}
      {editable && <Nudges />}
    </>
  );
}

function FollowRow({ follow, only, editable, count }: {
  follow: FollowInfo; only?: string[]; editable: boolean; count: number | null;
}) {
  const hub = useHub();
  const unfollow = () => hub.actions.unfollow(follow);
  const { offset, handlers } = useSwipe(editable ? unfollow : () => {}, () => {});
  const slid = editable ? Math.min(0, offset) : 0;
  return (
    <div className="row follow">
      {slid !== 0 && <div className="under unfollow" aria-hidden="true">Unfollow</div>}
      <a className="link item" href={href("following", follow.id)} style={slid ? { transform: `translateX(${slid}px)` } : undefined}
        {...(editable ? handlers : {})}>
        <span>
          <b>{follow.label}</b>
          <small>{KIND[follow.kind] ?? "Topic"}{only?.length ? `, only in ${sectionNames(only)}` : ""}</small>
        </span>
        <span className="end-n">
          {count === null ? "…" : count}
          <Icon name="chev" size={16} />
        </span>
      </a>
      {editable && (
        <button type="button" className="drop" aria-label={`Unfollow ${follow.label}`} onClick={unfollow}>
          <Icon name="close" size={18} />
        </button>
      )}
    </div>
  );
}

function OneFollow({ follow, list, definition }: { follow: FollowInfo; list: Article[]; definition?: Follow }) {
  const hub = useHub();
  const [limit, setLimit] = useState(30);
  const [editing, setEditing] = useState<Settings | null>(null);
  const current: Settings = { also: definition?.also ?? [], only: definition?.only ?? [] };

  return (
    <>
      <Back to="following" label="Following" />
      <Title note={hub.weekLoaded ? `${list.length} ${list.length === 1 ? "story" : "stories"} in the last 7 days` : "Loading the week's stories"}>
        {follow.label}
      </Title>
      {definition && (
        <>
          <div className="tools">
            <button type="button" aria-expanded={!!editing} onClick={() => setEditing((v) => (v ? null : current))}>
              <Icon name="filter" size={18} />Adjust
            </button>
            <button type="button" onClick={() => hub.actions.unfollow(follow)}>
              <Icon name="close" size={18} />Unfollow
            </button>
          </div>
          {editing && (
            <div className="sec">
              <Adjust value={editing} change={setEditing} />
              <button type="button" className="primary" onClick={() => {
                hub.actions.adjust(follow, clean(editing));
                setEditing(null);
              }}>Save changes</button>
            </div>
          )}
        </>
      )}
      {list.length ? (
        <section className="sec">
          <h2 className="sr-only">Stories</h2>
          {list.slice(0, limit).map((a) => <Row key={a.id} article={a} />)}
          {list.length > limit && <More onClick={() => setLimit((n) => n + 30)}>{list.length - limit} more</More>}
        </section>
      ) : (
        hub.weekLoaded && (
          <Empty title="No stories this week">
            <p>No stories found in your sources. You'll see them if they appear.</p>
          </Empty>
        )
      )}
    </>
  );
}

const clean = (s: Settings): Settings => ({
  also: s.also.map((a) => a.trim()).filter((a) => normalise(a).length >= 3).slice(0, MAX_ALSO),
  only: s.only,
});

/** "Only in" some sections, and up to three other names. */
function Adjust({ value, change }: { value: Settings; change: (s: Settings) => void }) {
  const boxes = value.also.length < MAX_ALSO ? [...value.also, ""] : value.also;
  return (
    <>
      <h3 className="ask">Only in<small>Nothing chosen means every section.</small></h3>
      <div className="chips">
        {SECTIONS.map((s) => {
          const on = value.only.includes(s.key);
          return (
            <button key={s.key} type="button" className="chip" aria-pressed={on}
              onClick={() => change({ ...value, only: on ? value.only.filter((k) => k !== s.key) : [...value.only, s.key] })}>
              {s.label}
            </button>
          );
        })}
      </div>
      <h3 className="ask">Also match<small>Up to three other names, of three letters or more.</small></h3>
      {boxes.map((name, i) => (
        <input key={i} className="input also" value={name} maxLength={40} aria-label={`Other name ${i + 1}`}
          placeholder="Another name"
          onChange={(e) => {
            const also = [...boxes];
            also[i] = e.target.value;
            while (also.length && !also[also.length - 1]) also.pop();
            change({ ...value, also });
          }} />
      ))}
    </>
  );
}

function AddFollow() {
  const hub = useHub();
  const [text, setText] = useState("");
  const [settings, setSettings] = useState<Settings>(NOTHING);
  const [adjusting, setAdjusting] = useState(false);
  const typed = useDebouncedValue(text.trim(), 150);
  const { data } = useQuery({ queryKey: ["names"], queryFn: api.names, staleTime: Infinity });

  const existing = typed ? hub.personal?.follows.find((f) => covers(f, typed)) : undefined;
  const also = clean(settings).also.join("\n");
  const only = settings.only.join("\n");
  // What the PC will match once this is followed: an old follow comes back as it
  // was, a new name is matched as typed.
  const matches = useMemo(() => {
    const base = existing ?? tappedFollow(typed);
    if (!base) return null;
    return preview(hub.week, {
      ...base,
      ...(also && { also: also.split("\n") }),
      ...(only && { only: only.split("\n") }),
    });
  }, [existing, typed, also, only, hub.week]);
  const fuller = useMemo(() => fullerNames(typed, data?.names ?? []), [typed, data]);
  const label = existing?.label ?? typed;
  const long = normalise(typed).length >= 2;

  const reset = () => {
    setText("");
    setSettings(NOTHING);
    setAdjusting(false);
  };

  return (
    <>
      <form className="field" onSubmit={(e) => e.preventDefault()}>
        <Icon name="plus" size={20} />
        <input type="search" value={text} maxLength={60} aria-label="Add a team, player or topic"
          placeholder="Add a team, player or topic" onChange={(e) => setText(e.target.value)} />
      </form>
      {long && existing?.active && (
        <div className="found">
          <p>You already follow <a href={href("following", existing.id)}>{existing.label}</a>.</p>
        </div>
      )}
      {long && !existing?.active && (
        <div className="found">
          {!hub.weekLoaded || !matches ? (
            <p className="small">Loading the week's stories…</p>
          ) : (
            <>
              <h3 role="status">{matches.length} {matches.length === 1 ? "story" : "stories"} in the last 7 days</h3>
              {matches.length > BROAD && <p className="warn">This may be too broad.</p>}
              {!matches.length && <p className="warn">No stories found in your sources. You'll see them if they appear.</p>}
              {matches.slice(0, 3).map((a) => (
                <a key={a.id} className="alt" href={href("story", a.id)}>
                  <span className="what">{a.title}</span>
                  <span className="small">{a.feed_name} · {ago(a.published_at)}</span>
                </a>
              ))}
              {fuller.length > 0 && (
                <>
                  <h3 className="ask">Did you mean</h3>
                  <div className="chips">
                    {fuller.map((name) => (
                      <button key={name} type="button" className="chip" onClick={() => setText(name)}>{name}</button>
                    ))}
                  </div>
                </>
              )}
              <button type="button" className="more" aria-expanded={adjusting} onClick={() => setAdjusting((v) => !v)}>
                <span>Adjust<small>Limit to sections, or add other names</small></span>
                <Icon name={adjusting ? "down" : "chev"} size={18} />
              </button>
              {adjusting && <Adjust value={settings} change={setSettings} />}
              <button type="button" className="primary" onClick={() => {
                hub.actions.follow(label, undefined, clean(settings));
                reset();
              }}>
                Follow {label}
              </button>
            </>
          )}
        </div>
      )}
    </>
  );
}

function Muted() {
  const hub = useHub();
  const mutes = hub.personal!.mutes;
  const row = (name: string, kind: string, undo: () => void) => (
    <div key={`${kind} ${name}`} className="link">
      <span><b>{name}</b><small>{kind}</small></span>
      <span className="end-n"><button type="button" className="outline" onClick={undo}>Unmute</button></span>
    </div>
  );
  return (
    <section className="sec">
      <h2>Muted</h2>
      {mutes.tags.map((tag) => row(tag.replace(/_/g, " "), "Topic", () => hub.actions.unmuteTag(tag)))}
      {mutes.sources.map((name) => row(name, "Source", () => hub.actions.unmuteSource(name)))}
      {!mutes.tags.length && !mutes.sources.length && <p className="small">Nothing is muted.</p>}
    </section>
  );
}

function Nudges() {
  const hub = useHub();
  const [all, setAll] = useState(false);
  const list = nudges(hub.personal!.weights);
  const name = (kind: string, key: string) =>
    kind === "Follow" ? hub.follows.find((f) => f.id === key)?.label ?? key : key;
  return (
    <section className="sec">
      <h2>What your taps changed</h2>
      {list.slice(0, all ? list.length : 8).map((n) => (
        <div key={`${n.kind} ${n.key}`} className="link">
          <span><b>{name(n.kind, n.key)}</b><small>{n.kind}</small></span>
          <span className="end-n">
            <Icon name={n.weight > 0 ? "up" : "down"} size={16} />
            {n.weight > 0 ? "Up" : "Down"} {strength(n.weight)}
          </span>
        </div>
      ))}
      {list.length > 8 && <More onClick={() => setAll((v) => !v)}>{all ? "Show fewer" : `${list.length - 8} more`}</More>}
      {!list.length && <p className="small">Nothing yet. More like this and Less like this show up here.</p>}
    </section>
  );
}
