// Only one outlet (blindspots), On This Day, weekend catch-up, Trends, Reading stats and Settings.
import { useEffect, useState } from "react";
import { useWikipediaOnThisDay } from "../hooks/useWikipediaOnThisDay";
import { getWeights, importWeights, resetWeights, topWeights } from "../lib/affinity";
import { SECTIONS } from "../lib/home";
import { blindspots, catchUp, onThisDay } from "../lib/lookback";
import { IS_PRIVATE } from "../lib/session";
import { parsePrefs, tabOrder, TEXT_SIZES } from "../lib/prefsData";
import { WEEKLY_GOAL } from "../lib/streak";
import { Back, Empty, Title } from "./chrome";
import { useHub } from "./context";
import { when } from "./format";
import { Icon } from "./Icon";
import { Row } from "./Row";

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

function Meter({ label, value, max, shown }: { label: string; value: number; max: number; shown?: string }) {
  return (
    <div className="meter">
      <span>{label}</span>
      <span><i style={{ width: `${max ? Math.max(0, (value / max) * 100) : 0}%` }} /></span>
      <b>{shown ?? value}</b>
    </div>
  );
}

export function TrendsScreen() {
  const hub = useHub();
  const days = hub.trends?.daily.slice(-14) ?? [];
  const volume = Math.max(1, ...days.map((d) => d.T1 + d.T2 + d.T3));
  const trending = hub.trends?.trending ?? [];
  const tags = hub.trends?.top_tags.slice(0, 10) ?? [];
  const date = (d: string) => new Date(`${d}T12:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" });
  return (
    <>
      {more}
      <Title>Trends</Title>
      {!days.length && <Empty title="No trend data yet" />}
      {trending.length > 0 && (
        <section className="sec">
          <h2>Rising today</h2>
          {trending.map((t) => (
            <Meter key={t.tag} label={t.tag.replace(/_/g, " ")} value={t.today} max={Math.max(...trending.map((x) => x.today))}
              shown={t.ratio == null ? "new" : `${t.ratio}x`} />
          ))}
        </section>
      )}
      {days.length > 0 && (
        <>
          <section className="sec">
            <h2>Stories a day</h2>
            {days.map((d) => <Meter key={d.date} label={date(d.date)} value={d.T1 + d.T2 + d.T3} max={volume} />)}
          </section>
          <section className="sec">
            <h2>Tone a day<span>below zero is negative</span></h2>
            {days.map((d) => (
              <Meter key={d.date} label={date(d.date)} value={Math.abs(d.avg_sentiment ?? 0)}
                max={Math.max(0.01, ...days.map((x) => Math.abs(x.avg_sentiment ?? 0)))} shown={(d.avg_sentiment ?? 0).toFixed(2)} />
            ))}
          </section>
        </>
      )}
      {tags.length > 0 && (
        <section className="sec">
          <h2>Top tags<span>30 days</span></h2>
          {tags.map((t) => <Meter key={t.tag} label={t.tag.replace(/_/g, " ")} value={t.count} max={tags[0].count} />)}
        </section>
      )}
    </>
  );
}

export function StatsScreen() {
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
    <>
      {more}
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
      <section className="sec">
        <h2>The pipeline</h2>
        {rows.map(([label, value]) => (
          <div key={label} className="link"><span><b>{label}</b></span><span className="end-n">{value}</span></div>
        ))}
      </section>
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
        {IS_PRIVATE && <p className="small">Stories you spent time on in the last week are kept here too, for “Because you read”. Reset learning clears them.</p>}
        {[...learned.liked, ...learned.disliked].filter((r) => !r.feature.startsWith("tier:")).map((r) => (
          <div key={r.feature} className="link">
            <span><b>{r.label}</b></span>
            <span className="end-n">{r.weight > 0 ? "+" : ""}{r.weight.toFixed(1)}</span>
          </div>
        ))}
        {!learned.liked.length && !learned.disliked.length && <p className="small">Nothing yet.</p>}
        <div className="tools"><button type="button" onClick={resetWeights}>Reset learning</button></div>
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
