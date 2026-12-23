// Only one outlet (blindspots), On This Day, weekend catch-up, Rising, Sources, Reading stats
// ("Your reading" on the private site) and Settings.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { useWikipediaOnThisDay } from "../hooks/useWikipediaOnThisDay";
import { getWeights, importWeights, resetWeights, topWeights } from "../lib/affinity";
import { SECTIONS } from "../lib/home";
import { useWide } from "../lib/hooks";
import { blindspots, catchUp, onThisDay } from "../lib/lookback";
import { isFollowed } from "../lib/personal";
import { parsePrefs, tabOrder, TEXT_SIZES } from "../lib/prefsData";
import { IS_PRIVATE } from "../lib/session";
import { WEEKLY_GOAL } from "../lib/streak";
import { Back, Empty, Title } from "./chrome";
import { useHub } from "./context";
import { when } from "./format";
import { Icon } from "./Icon";
import { Meter } from "./Meter";
import { href } from "./route";
import { Row } from "./Row";
import { YourReading } from "./YourReading";
import type { RisingName, SourceLine, SourcesFile } from "../types";

const more = <Back to="more" label="More" />;

export function BlindspotsScreen() {
  const hub = useHub();
  const list = blindspots(hub.recent);
  return (
    <>
      {more}
      <Title note="Rated important, but only one outlet reported them in the last two days.">Only one outlet</Title>
      {list.length ? (
        <section className="sec">{list.map((a) => <Row key={a.id} article={a} tier />)}</section>
      ) : (
        <Empty title="No single-outlet stories right now"><p>Every important story has more than one outlet.</p></Empty>
      )}
    </>
  );
}

export function CatchUpScreen() {
  const hub = useHub();
  const list = catchUp(hub.recent, hub.readIds);
  return (
    <>
      {more}
      <Title note="Up to three stories you haven't read, a few days old, that readers elsewhere reacted to.">Weekend catch-up</Title>
      {list.length ? (
        <section className="sec">{list.map((a) => <Row key={a.id} article={a} tier />)}</section>
      ) : (
        <Empty title="Nothing to catch up on"><p>No older story has had much reaction.</p></Empty>
      )}
    </>
  );
}

export function OnThisDayScreen() {
  const hub = useHub();
  const past = onThisDay(hub.recent, hub.memories);
  const { events, error } = useWikipediaOnThisDay();
  return (
    <>
      {more}
      <Title>On This Day</Title>
      {past.map(({ label, article }) => (
        <section key={label} className="sec">
          <h2>{label}</h2>
          <Row article={article} variant="full" />
        </section>
      ))}
      {!error && events.length > 0 && (
        <section className="sec">
          <h2>In history</h2>
          {events.map((event, i) => (
            <details key={i}>
              <summary>{event.year}: {event.text}<Icon name="chev" size={18} /></summary>
              {event.pages[0] && (
                <div>
                  <p>{event.pages[0].extract}</p>
                  {event.pages[0].url && (
                    <a className="outline" href={event.pages[0].url} target="_blank" rel="noopener noreferrer">
                      {event.pages[0].title} on Wikipedia
                    </a>
                  )}
                </div>
              )}
            </details>
          ))}
        </section>
      )}
      {!past.length && !events.length && <Empty title="Nothing for today" />}
    </>
  );
}

const shortDay = (d: string) => new Date(`${d}T12:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" });

const usually = (n: number) => (n < 0.05 ? "usually none" : n < 0.75 ? "usually under 1" : `usually ${Math.round(n)}`);
const risingNote = (r: RisingName) => `${r.events} events today, ${usually(r.usual)}`;

/** Follow, or a mark that it is followed. Only the owner's site can follow. */
function FollowName({ name }: { name: string }) {
  const hub = useHub();
  if (!IS_PRIVATE || !hub.personal) return null;
  if (isFollowed(hub.personal, name)) {
    return <span className="followed"><Icon name="check" size={16} />Following</span>;
  }
  return (
    <button type="button" className="outline" aria-label={`Follow ${name}`} onClick={() => hub.actions.follow(name)}>
      Follow
    </button>
  );
}

function RisingStories({ found }: { found: RisingName }) {
  const hub = useHub();
  const list = found.ids.flatMap((id) => hub.find(id) ?? []);
  return (
    <>
      <Back to="rising" label="Rising" />
      <Title note={`${risingNote(found)} · ${found.outlets.join(", ")}`}>{found.name}</Title>
      {list.length ? (
        <section className="sec">{list.map((a) => <Row key={a.id} article={a} tier />)}</section>
      ) : (
        <Empty title={hub.weekLoaded ? "These stories aren't here yet" : "Loading"}>
          {hub.weekLoaded && <p>They come with the newest edition.</p>}
        </Empty>
      )}
    </>
  );
}

export function RisingScreen({ name }: { name?: string }) {
  const hub = useHub();
  const { data, isLoading } = useQuery({ queryKey: ["rising"], queryFn: api.rising, staleTime: Infinity });
  const found = name ? data?.names.find((r) => r.name === name) : undefined;
  if (found) return <RisingStories found={found} />;
  const days = hub.trends?.daily.slice(-14) ?? [];
  const volume = Math.max(1, ...days.map((d) => d.T1 + d.T2 + d.T3));
  return (
    <>
      {more}
      <Title note="People, teams, companies and places in the news much more than in the week before.">Rising</Title>
      {isLoading ? <Empty title="Loading" />
        : !data ? <Empty title="No list this time"><p>It is made when the site is built.</p></Empty>
        : !data.days_before ? <Empty title="Not enough days to compare yet" />
        : !data.names.length ? <Empty title="A quiet day"><p>No name is in the news much more than usual.</p></Empty>
        : (
          <section className="sec">
            <h2>{shortDay(data.day)}</h2>
            {data.names.map((r) => (
              <div key={r.name} className="rise">
                <a className="link" href={href("rising", r.name)}>
                  <span><b>{r.name}</b><small>{risingNote(r)}</small><small>{r.outlets.join(", ")}</small></span>
                </a>
                <FollowName name={r.name} />
              </div>
            ))}
          </section>
        )}
      {days.length > 0 && (
        <section className="sec">
          <h2>Stories a day</h2>
          {days.map((d) => <Meter key={d.date} label={shortDay(d.date)} value={d.T1 + d.T2 + d.T3} max={volume} />)}
        </section>
      )}
    </>
  );
}

const stories = (n: number) => `${n.toLocaleString("en-US")} ${n === 1 ? "story" : "stories"}`;
const wasFirst = (line: SourceLine) => (line.first === undefined ? null : `${line.first} of ${line.shared}`);

function SourceTable({ lines, owner, first, muted }: {
  lines: SourceLine[]; owner: boolean; first: boolean; muted: (name: string) => boolean;
}) {
  return (
    <table className="data sources" aria-label="Sources">
      <thead>
        <tr>
          <th scope="col">Outlet</th>
          <th scope="col" className="num">Stories</th>
          <th scope="col" className="num">Notable or Critical</th>
          {owner && <th scope="col" className="num">Your follows</th>}
          {owner && <th scope="col" className="num">Your interests</th>}
          {first && <th scope="col" className="num">Had it first</th>}
        </tr>
      </thead>
      <tbody>
        {lines.map((l) => (
          <tr key={l.name}>
            <th scope="row">
              <a href={href("sources", l.name)}>{l.name}</a>
              {muted(l.name) && <small>Muted</small>}
            </th>
            <td className="num">{l.count.toLocaleString("en-US")}</td>
            <td className="num">{l.notable}</td>
            {owner && <td className="num">{l.follows}</td>}
            {owner && <td className="num">{l.interests}</td>}
            {first && <td className="num">{wasFirst(l)}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function SourceDetail({ line, data }: { line: SourceLine; data: SourcesFile }) {
  const hub = useHub();
  const muted = !!hub.personal?.mutes.sources.includes(line.name);
  const rows: [string, string | number][] = [
    ["Stories", line.count.toLocaleString("en-US")],
    ["Notable or Critical", line.notable],
  ];
  if (line.follows !== undefined) rows.push(["Matched your follows", line.follows]);
  if (line.interests !== undefined) rows.push(["Matched your interests", line.interests]);
  if (line.first !== undefined) rows.push(["Had an event first", `${line.first} of ${line.shared} shared`]);
  return (
    <>
      <Back to="sources" label="Sources" />
      <Title note={`Since ${shortDay(data.from)}, up to ${shortDay(data.to)}`}>{line.name}</Title>
      <section className="sec">
        {rows.map(([label, value]) => (
          <div key={label} className="link"><span><b>{label}</b></span><span className="end-n">{value}</span></div>
        ))}
        {line.shared !== undefined && line.first === undefined && (
          <p className="quiet">
            {line.shared} {line.shared === 1 ? "event" : "events"} shared with another outlet: too few to say who was first.
          </p>
        )}
      </section>
      {IS_PRIVATE && hub.personal && (
        <div className="tools">
          <button type="button"
            onClick={() => (muted ? hub.actions.unmuteSource(line.name) : hub.actions.muteOutlet(line.name))}>
            <Icon name="mute" size={20} />{muted ? "Unmute source" : "Mute source"}
          </button>
        </div>
      )}
    </>
  );
}

export function SourcesScreen({ name }: { name?: string }) {
  const hub = useHub();
  const wide = useWide();
  const { data, isLoading } = useQuery({ queryKey: ["sources"], queryFn: api.sources, staleTime: Infinity });
  const line = name ? data?.outlets.find((l) => l.name === name) : undefined;
  if (data && line) return <SourceDetail line={line} data={data} />;
  const muted = (outlet: string) => !!hub.personal?.mutes.sources.includes(outlet);
  const owner = !!data?.outlets.some((l) => l.follows !== undefined);
  const first = !!data?.outlets.some((l) => l.first !== undefined);
  return (
    <>
      {more}
      <Title note={data && `Since ${shortDay(data.from)}. Noise is not counted.${first
        ? ` "First": at least 10 minutes ahead of other outlets, for outlets with ${data.min_shared} or more shared events.` : ""}`}>
        Sources
      </Title>
      {isLoading ? <Empty title="Loading" />
        : !data ? <Empty title="No list this time"><p>It is made when the site is built.</p></Empty>
        : wide ? <div className="sec"><SourceTable lines={data.outlets} owner={owner} first={first} muted={muted} /></div>
        : (
          <section className="sec">
            <h2 className="sr-only">Outlets</h2>
            {data.outlets.map((l) => (
              <a key={l.name} className="link" href={href("sources", l.name)}>
                <span>
                  <b>{l.name}</b>
                  <small>
                    {stories(l.count)} · {l.notable} Notable or Critical
                    {l.follows !== undefined && ` · follows ${l.follows}, interests ${l.interests}`}
                    {wasFirst(l) && ` · first ${wasFirst(l)}`}
                    {muted(l.name) && " · Muted"}
                  </small>
                </span>
                <span className="end-n"><Icon name="chev" size={16} /></span>
              </a>
            ))}
          </section>
        )}
    </>
  );
}

function Pipeline() {
  const hub = useHub();
  const s = hub.stats;
  const rows: [string, string | number][] = [
    ["New in the last run", s?.today_new ?? 0],
    ["Critical reports, 7 days", s?.t1_7d ?? 0],
    ["Tone, 7 days", s?.avg_sentiment_7d?.toFixed(2) ?? "–"],
    ["Filtered as noise", s?.noise_filtered ?? 0],
    ["Failed in the last run", s?.last_run?.failed ?? 0],
    ["Data built", hub.meta ? when(hub.meta.exported_at) : when(s?.last_run?.finished_at)],
  ];
  return (
    <section className="sec">
      <h2>The pipeline</h2>
      {rows.map(([label, value]) => (
        <div key={label} className="link"><span><b>{label}</b></span><span className="end-n">{value}</span></div>
      ))}
    </section>
  );
}

export function StatsScreen() {
  return (
    <>
      {more}
      {IS_PRIVATE ? <YourReading><Pipeline /></YourReading> : <ReadingStats />}
    </>
  );
}

/** The public demo's page: the visitor's own reading on this device. */
function ReadingStats() {
  const hub = useHub();
  const weekAgo = Date.now() - 7 * 86_400_000;
  const reps = hub.recent.filter((a) => a.tier !== "NOISE");
  const week = reps.filter((a) => a.published_at && Date.parse(a.published_at) >= weekAgo);
  const read = week.filter((a) => hub.readIds.has(a.id));
  const savedUnread = [...hub.savedIds].filter((id) => !hub.readIds.has(id)).length;
  const sources = new Map<string, number>();
  for (const a of reps) if (hub.readIds.has(a.id)) sources.set(a.feed_name, (sources.get(a.feed_name) ?? 0) + 1);
  const top = [...sources].sort((a, b) => b[1] - a[1]).slice(0, 6);
  const readToday = hub.today.filter((s) => hub.readIds.has(s.lead.id)).length;
  return (
    <>
      <Title note={`${hub.streak.current}-day streak · ${hub.streak.weeklyRead} of ${WEEKLY_GOAL} this week`}>Reading stats</Title>
      <section className="sec">
        <h2>Today</h2>
        <Meter label="Read" value={readToday} max={hub.today.length} shown={`${readToday}/${hub.today.length}`} />
      </section>
      <section className="sec">
        <h2>Your week</h2>
        <Meter label="Available" value={week.length} max={week.length} />
        <Meter label="Read" value={read.length} max={week.length} />
        <Meter label="Saved, unread" value={savedUnread} max={Math.max(1, hub.savedIds.size)} />
        {(["T1", "T2", "T3"] as const).map((t) => {
          const all = week.filter((a) => a.tier === t);
          const done = all.filter((a) => hub.readIds.has(a.id)).length;
          return <Meter key={t} label={{ T1: "Critical", T2: "Notable", T3: "Background" }[t]} value={done} max={all.length} shown={`${done}/${all.length}`} />;
        })}
      </section>
      {top.length > 0 && (
        <section className="sec">
          <h2>Sources you read</h2>
          {top.map(([name, n]) => <Meter key={name} label={name} value={n} max={top[0][1]} />)}
        </section>
      )}
      <Pipeline />
    </>
  );
}

function Editable({ items, add, remove, placeholder }: {
  items: string[]; add?: (v: string) => void; remove: (v: string) => void; placeholder?: string;
}) {
  const [text, setText] = useState("");
  const submit = () => {
    if (text.trim()) add?.(text.trim());
    setText("");
  };
  return (
    <>
      <div className="chips sec">
        {items.map((v) => (
          <button key={v} type="button" className="chip" onClick={() => remove(v)} aria-label={`Remove ${v}`}>
            {v}<Icon name="close" size={14} />
          </button>
        ))}
        {!items.length && <p className="small">None.</p>}
      </div>
      {add && (
        <div className="tools">
          <input className="input" value={text} placeholder={placeholder} aria-label={placeholder}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && submit()} />
          <button type="button" style={{ flex: "none", padding: "0 20px" }} onClick={submit}>Add</button>
        </div>
      )}
    </>
  );
}

/** On the private site it asks first: the reading log goes too, and no backup holds it. */
function ResetLearning() {
  const [asking, setAsking] = useState(false);
  const [done, setDone] = useState(false);
  // The same button throughout, so the focus stays on it.
  const main = useRef<HTMLButtonElement>(null);
  const press = () => {
    if (IS_PRIVATE && !asking) {
      setAsking(true);
      setDone(false);
      return;
    }
    resetWeights();
    setAsking(false);
    setDone(IS_PRIVATE);
  };
  return (
    <>
      <div className="tools">
        <button type="button" ref={main} onClick={press}>{asking ? "Erase reading history too?" : "Reset learning"}</button>
        {asking && (
          <button type="button" onClick={() => { setAsking(false); main.current?.focus(); }}>Cancel</button>
        )}
      </div>
      <p className="sr-only" role="status">
        {asking ? "Erase reading history too? Press again to reset, or Cancel." : done ? "Reset." : ""}
      </p>
    </>
  );
}

export function SettingsScreen() {
  const hub = useHub();
  const { prefs, updatePrefs, personal } = hub;
  const [learned, setLearned] = useState(() => topWeights());
  const [backup, setBackup] = useState("");
  const [message, setMessage] = useState("");
  useEffect(() => {
    const refresh = () => setLearned(topWeights());
    window.addEventListener("affinity-change", refresh);
    return () => window.removeEventListener("affinity-change", refresh);
  }, []);

  // With the owner's data, its mutes are the list, the same on every device.
  const mutedTags = personal ? personal.mutes.tags : prefs.mutedTags;
  const mute = (tag: string) =>
    personal
      ? hub.actions.muteTag(tag)
      : updatePrefs((p) => ({ ...p, mutedTags: [...new Set([...p.mutedTags, tag.toLowerCase()])] }));
  const unmute = (tag: string) =>
    personal
      ? hub.actions.unmuteTag(tag)
      : updatePrefs((p) => ({ ...p, mutedTags: p.mutedTags.filter((x) => x !== tag) }));
  const order = prefs.categoryOrder.filter((k) => SECTIONS.some((s) => s.key === k));
  const pinned = prefs.pinnedSections.filter((k) => order.includes(k));
  const shown = tabOrder(order, pinned);
  const pin = (key: string) =>
    updatePrefs((p) => ({
      ...p,
      pinnedSections: p.pinnedSections.includes(key) ? p.pinnedSections.filter((k) => k !== key) : [...p.pinnedSections, key],
    }));
  const move = (key: string, by: -1 | 1) => {
    // Pinned sections stay above the others, so a move stays within its group.
    const next = [...shown];
    const i = next.indexOf(key);
    const j = i + by;
    if (j < 0 || j >= next.length || pinned.includes(next[j]) !== pinned.includes(key)) return;
    [next[i], next[j]] = [next[j], next[i]];
    updatePrefs((p) => ({ ...p, categoryOrder: next }));
  };
  const restore = () => {
    try {
      const data = JSON.parse(backup) as { prefs?: unknown; weights?: Record<string, number> };
      if (data.prefs) hub.replacePrefs(parsePrefs(data.prefs));
      if (data.weights) importWeights(data.weights);
      setBackup("");
      setMessage("Restored.");
    } catch {
      setMessage("That isn't a backup: the text didn't read as JSON.");
    }
  };
  const copy = () =>
    navigator.clipboard
      .writeText(JSON.stringify({ version: 1, prefs, weights: getWeights() }, null, 2))
      .then(() => setMessage("Backup copied."), () => setMessage("Copying isn't allowed here."));

  return (
    <>
      {more}
      <Title>Settings</Title>
      <section className="group">
        <h2>Text size</h2>
        <p className="small">Headlines, summaries and article text. Kept on this device.</p>
        <div className="seg sizes">
          {TEXT_SIZES.map((s) => (
            <button key={s.key} type="button" aria-pressed={prefs.textSize === s.key}
              onClick={() => updatePrefs((p) => ({ ...p, textSize: s.key }))}>{s.label}</button>
          ))}
        </div>
      </section>
      <section className="group">
        <h2>Muted topics</h2>
        <p className="small">Stories with these tags are hidden. A muted Critical story shows as one line.</p>
        <Editable items={mutedTags} remove={unmute} add={mute} placeholder="A tag, for example golf" />
      </section>
      {personal && personal.mutes.sources.length > 0 && (
        <section className="group">
          <h2>Muted sources</h2>
          <Editable items={personal.mutes.sources} remove={hub.actions.unmuteSource} />
        </section>
      )}
      <section className="group">
        <h2>Muted words</h2>
        <p className="small">Stories whose headline or summary contains these are hidden. Critical ones show as one line.</p>
        <Editable items={prefs.mutedKeywords} placeholder="A word or phrase"
          add={(v) => updatePrefs((p) => ({ ...p, mutedKeywords: [...new Set([...p.mutedKeywords, v])] }))}
          remove={(v) => updatePrefs((p) => ({ ...p, mutedKeywords: p.mutedKeywords.filter((x) => x !== v) }))} />
      </section>
      <section className="group">
        <h2>Section bar</h2>
        <p className="small">Pin your favourite sections to put them first in the bar, then move them up or down. Kept on this device.</p>
        {shown.map((key, i) => {
          const name = SECTIONS.find((s) => s.key === key)?.label ?? key;
          const on = pinned.includes(key);
          const edge = (by: -1 | 1) => { const j = i + by; return j < 0 || j >= shown.length || pinned.includes(shown[j]) !== on; };
          return (
            <div key={key} className="link">
              <span><b>{name}</b></span>
              <span className="end-n">
                <button type="button" className="outline pin" aria-pressed={on} aria-label={`${on ? "Unpin" : "Pin"} ${name}`} onClick={() => pin(key)}><Icon name="star" size={18} /></button>
                <button type="button" className="outline" disabled={edge(-1)} aria-label={`Move ${name} up`} onClick={() => move(key, -1)}><Icon name="up" size={18} /></button>
                <button type="button" className="outline" disabled={edge(1)} aria-label={`Move ${name} down`} onClick={() => move(key, 1)}><Icon name="down" size={18} /></button>
              </span>
            </div>
          );
        })}
      </section>
      <section className="group">
        <h2>What you've been opening</h2>
        <p className="small">Learned on this device. It only orders stories of equal relevance under For you.</p>
        {IS_PRIVATE && <p className="small">A log of what you open and read is kept here for 90 days, for Your reading and “Because you read”. It is never sent. Reset learning clears it.</p>}
        {[...learned.liked, ...learned.disliked].filter((r) => !r.feature.startsWith("tier:")).map((r) => (
          <div key={r.feature} className="link">
            <span><b>{r.label}</b></span>
            <span className="end-n">{r.weight > 0 ? "+" : ""}{r.weight.toFixed(1)}</span>
          </div>
        ))}
        {!learned.liked.length && !learned.disliked.length && <p className="small">Nothing yet.</p>}
        <ResetLearning />
      </section>
      <section className="group">
        <h2>Backup and restore</h2>
        <div className="tools">
          <button type="button" onClick={copy}>Copy backup</button>
          <button type="button" onClick={restore} disabled={!backup.trim()}>Restore pasted</button>
        </div>
        <div className="sec">
          <textarea className="input" rows={4} value={backup} aria-label="Paste a backup here" placeholder="Paste a backup here"
            onChange={(e) => setBackup(e.target.value)} />
          <p className="small" role="status">{message}</p>
        </div>
      </section>
      <section className="group">
        <h2>About</h2>
        <div className="link"><span><b>Signal Harvester</b><small>
          Profile {hub.profile?.profile} · model {hub.profile?.model}
          {hub.meta ? ` · data built ${when(hub.meta.exported_at)}` : ""}
        </small></span></div>
        {!hub.meta && <a className="link" href="/api/docs" target="_blank" rel="noreferrer"><span><b>API docs</b></span></a>}
      </section>
    </>
  );
}
