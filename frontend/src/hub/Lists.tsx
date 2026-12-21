// More, For you in full, Saved and search.
import { useEffect, useState } from "react";
import { IS_PRIVATE } from "../lib/session";
import { clearPhone, offlineReport, useEdition } from "../lib/edition";
import { at } from "../lib/home";
import { blindspots } from "../lib/lookback";
import { Back, Empty, Title } from "./chrome";
import { useHub } from "./context";
import { when } from "./format";
import { Icon, type IconName } from "./Icon";
import { More, Row } from "./Row";
import { href } from "./route";

function Link({ to, icon, name, note, count }: { to: string; icon: IconName; name: string; note: string; count?: number }) {
  return (
    <a className="link" href={href(to)}>
      <Icon name={icon} />
      <span><b>{name}</b><small>{note}</small></span>
      <span className="end-n">{count}<Icon name="chev" size={16} /></span>
    </a>
  );
}

/** Removes what the app saved on this phone, for one that is sold or handed on. */
function OfflineLine() {
  const { held, status } = useEdition();
  const [text, setText] = useState("");
  useEffect(() => {
    let live = true;
    void offlineReport().then((r) => { if (live) setText(r.text); });
    return () => { live = false; };
  }, [held, status]);
  return text ? <p className="small" role="status">{text}</p> : null;
}

function ClearPhone() {
  const { held } = useEdition();
  const [step, setStep] = useState<"idle" | "ask" | "busy" | "done">("idle");
  if (step === "done") {
    return <p className="small" role="status">Cleared. Close the app. It will download again the next time you open it.</p>;
  }
  if (step === "ask" || step === "busy") {
    return (
      <div className="actions">
        <p className="small">
          This removes the saved stories, your settings and the app files from this phone. Taps waiting to be sent are
          sent first.{IS_PRIVATE ? " Your follows, mutes and saved stories are kept on the PC." : ""}
        </p>
        <button type="button" className="outline" disabled={step === "busy"}
          onClick={() => { setStep("busy"); void clearPhone().then(() => setStep("done")); }}>
          {step === "busy" ? "Clearing\u2026" : "Clear this phone"}
        </button>
        <button type="button" className="outline" disabled={step === "busy"} onClick={() => setStep("idle")}>Cancel</button>
      </div>
    );
  }
  return (
    <button type="button" className="link" onClick={() => setStep("ask")}>
      <Icon name="gear" />
      <span><b>Clear this phone</b><small>{held ? `Saved edition from ${when(held.exportedAt)}. ` : ""}Removes everything saved here</small></span>
      <span className="end-n"><Icon name="chev" size={16} /></span>
    </button>
  );
}

export function MoreScreen() {
  const hub = useHub();
  const total = hub.meta?.total_articles ?? hub.stats?.enriched_articles;
  return (
    <>
      <Title>More</Title>
      <a className="field" href={href("search")}>
        <Icon name="search" size={20} />
        Search all{total ? ` ${total.toLocaleString()}` : ""} stories
      </a>
      <section className="group">
        <h2>Read more</h2>
        <Link to="all" icon="read" name="All stories" note="By tier, with filters and the 5-minute view" count={hub.today.length} />
        <Link to="onthisday" icon="calendar" name="On This Day" note="Past front-page stories and history" />
        {IS_PRIVATE && <Link to="week" icon="calendar" name="This week" note="Matches and race sessions for your follows, with calendar files" />}
        <Link to="catchup" icon="bookmark" name="Weekend catch-up" note="Stories worth a second look. On Home on Sundays." />
      </section>
      <section className="group">
        <h2>Look closer</h2>
        <Link to="blindspots" icon="eye" name="Only one outlet" note="Important stories no other outlet has reported" count={blindspots(hub.recent).length} />
        <Link to="trends" icon="chart" name="Trends" note="What is rising, volume and tone by day" />
        <Link to="stats" icon="stats" name="Reading stats" note="Your week, streak and the pipeline's numbers" />
      </section>
      <section className="group">
        <h2>App</h2>
        <Link to="settings" icon="gear" name="Settings" note="Mutes, sections, backup and about" />
        <OfflineLine />
        <ClearPhone />
      </section>
    </>
  );
}

export function ForYouScreen() {
  const hub = useHub();
  const [only, setOnly] = useState("");
  const [limit, setLimit] = useState(30);
  const all = hub.forYou.rest;
  const labels = [...new Set(all.map((x) => x.label).filter(Boolean))].sort();
  const list = only ? all.filter((x) => x.label === only) : all;
  return (
    <>
      <Back to="home" label="Today" />
      <Title note={`${all.length} more, beyond the ${hub.forYou.top.length} on Today. Your follows come first.`}>For you</Title>
      <div className="chips sec">
        <button type="button" className="chip" aria-pressed={!only} onClick={() => setOnly("")}>All</button>
        {labels.map((label) => (
          <button key={label} type="button" className="chip" aria-pressed={only === label} onClick={() => setOnly(label)}>{label}</button>
        ))}
      </div>
      <section className="sec">
        <h2>Next up</h2>
        {list.slice(0, limit).map(({ story, label }) => <Row key={story.id} article={story.lead} story={story} label={label} />)}
        {list.length > limit && <More onClick={() => setLimit((n) => n + 30)}>{list.length - limit} more</More>}
      </section>
      <div className="end"><a className="outline" href={href("home")}>Back to Today</a></div>
    </>
  );
}

const byDate = <T extends { published_at?: string }>(list: T[]) =>
  [...list].sort((a, b) => at(b.published_at) - at(a.published_at));

export function SavedScreen() {
  const hub = useHub();
  const seen = new Map([...hub.savedStories, ...hub.memories, ...hub.recent, ...hub.loaded].map((a) => [a.id, a]));
  const saved = byDate([...hub.savedIds].flatMap((id) => seen.get(id) ?? []));
  return (
    <>
      <Title note={saved.length
        ? hub.personal?.saved ? `${saved.length} saved, kept until you unsave them` : `${saved.length} saved on this device`
        : undefined}>Saved</Title>
      {saved.length ? (
        <section className="sec">
          <h2 className="sr-only">Saved stories</h2>
          {saved.map((a) => <Row key={a.id} article={a} />)}
        </section>
      ) : (
        <Empty title="Nothing saved yet">
          <p>Swipe a story left, or open it and tap Save.</p>
          <a className="outline" href={href("home")}>Back to Today</a>
        </Empty>
      )}
      {hub.savedIds.size > saved.length && (hub.todayOnly || hub.hasOlder) && (
        <div className="end">
          <button type="button" className="outline" onClick={() => (hub.todayOnly ? hub.setTodayOnly(false) : hub.loadOlder())}>
            Look further back
          </button>
        </div>
      )}
    </>
  );
}

export function SearchScreen() {
  const hub = useHub();
  const [limit, setLimit] = useState(50);
  const query = hub.search.trim().toLowerCase();
  const found = query.length < 2 ? [] : byDate(
    hub.loaded.filter((a) =>
      a.title.toLowerCase().includes(query) ||
      (a.enrich_summary ?? "").toLowerCase().includes(query) ||
      a.tags.some((t) => t.toLowerCase().includes(query))),
  );
  return (
    <>
      <Back to="more" label="More" />
      <Title>Search</Title>
      <label className="field">
        <Icon name="search" size={20} />
        <span className="sr-only">Search stories</span>
        <input type="search" value={hub.search} autoFocus placeholder="Titles, summaries and tags"
          onChange={(e) => hub.setSearch(e.target.value)} />
      </label>
      {query.length >= 2 && (
        <section className="sec">
          <p className="small">
            {found.length} {found.length === 1 ? "story" : "stories"}, newest first
            {found.length > 0 && `, back to ${when(found[found.length - 1].published_at)}`}
          </p>
          {!found.length && <p className="small">Try a shorter word, or a name or tag.</p>}
          {found.slice(0, limit).map((a) => <Row key={a.id} article={a} />)}
          {found.length > limit && <More onClick={() => setLimit((n) => n + 50)}>{found.length - limit} more</More>}
        </section>
      )}
    </>
  );
}
