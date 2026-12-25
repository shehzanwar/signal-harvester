// More, For you in full, Saved and search.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { IS_STATIC_MODE } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { IS_PRIVATE } from "../lib/session";
import { clearPhone, offlineReport, useEdition } from "../lib/edition";
import { at } from "../lib/home";
import { blindspots } from "../lib/lookback";
import { nearMatches, olderMegabytes, olderSearch, parseQuery, searchStories, type SearchOrder } from "../lib/search";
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
        <Link to="rising" icon="chart" name="Rising" note="Names in the news much more than usual" />
        <Link to="sources" icon="filter" name="Sources" note="What each outlet brings" />
        <Link to="stats" icon="stats" name={IS_PRIVATE ? "Your reading" : "Reading stats"}
          note={IS_PRIVATE ? "What you read in the last 4 weeks" : "Your week, streak and the pipeline's numbers"} />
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
        {list.slice(0, limit).map(({ story, label, because }) => (
          <Row key={story.id} article={story.lead} story={story} label={label} because={because} />
        ))}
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

/** True while the phone says it has a connection. */
function useOnline(): boolean {
  return useSyncExternalStore(
    (changed) => {
      window.addEventListener("online", changed);
      window.addEventListener("offline", changed);
      return () => {
        window.removeEventListener("online", changed);
        window.removeEventListener("offline", changed);
      };
    },
    () => navigator.onLine,
  );
}

const monthName = (month: string) =>
  new Date(`${month}-15T12:00:00Z`).toLocaleDateString("en-US", { month: "long", timeZone: "UTC" });

/** Rows shown before "more": few enough that each letter typed is quick on a phone. */
const PAGE = 30;

export function SearchScreen() {
  const hub = useHub();
  const online = useOnline();
  const client = useQueryClient();
  const [limit, setLimit] = useState(PAGE);
  const [order, setOrder] = useState<SearchOrder>("best");
  const typed = hub.search;
  const query = useMemo(() => parseQuery(typed), [typed]);
  const { searchWeek, searchAll, searchOlder, setSearchOlder, older, months } = hub;
  // The local dashboard has a search server: what it has loaded is what there is.
  const local = !IS_STATIC_MODE;
  const deleted = hub.meta?.older;
  const oldest = local ? undefined : [...months, ...(deleted?.months ?? [])].sort()[0];

  const inWeek = useMemo(
    () => (local ? [] : searchStories(searchWeek, query, order)),
    [local, searchWeek, query, order],
  );
  const everywhere = searchOlder !== "off" || local;
  const pool = local ? hub.loaded : searchAll;
  const found = useMemo(
    () => (everywhere ? searchStories(pool, query, order, hub.serverSearched) : inWeek),
    [everywhere, pool, hub.serverSearched, query, order, inWeek],
  );

  // Older stories are fetched unasked only for words the last 7 days lack. The
  // wait is so that a half-typed word doesn't start the download.
  const settled = useDebouncedValue(typed, 700) === hub.search;
  useEffect(() => {
    if (!oldest || (!settled && query)) return;
    const next = olderSearch(searchOlder, {
      searching: !!query, weekLoaded: hub.weekLoaded, weekMatches: inWeek.length,
    });
    if (next !== searchOlder) setSearchOlder(next);
  }, [oldest, settled, query, searchOlder, setSearchOlder, hub.weekLoaded, inWeek]);

  const noSignal = !local && (!online || (everywhere && older.failed));
  const loading = everywhere && older.pending && !noSignal;
  // Nothing older is here, whether or not it was asked for.
  const weekOnly = !local && (!everywhere || (noSignal && !older.items.length));
  // Older stories are on their way, or will be once the typing stops.
  const coming = loading || (!!oldest && !everywhere && online && hub.weekLoaded && !inWeek.length);

  // Stories with only some of the words, when few have them all. Worked out after
  // a pause, so typing stays quick, and not while older ones are coming, which
  // would reorder the list under the reader's thumb.
  const paused = useDebouncedValue(typed, 250) === typed;
  const near = useMemo(
    () => (local || coming || !paused ? [] : nearMatches(everywhere ? pool : searchWeek, query, order, found)),
    [local, coming, paused, everywhere, pool, searchWeek, query, order, found],
  );

  return (
    <>
      <Back to="more" label="More" />
      <Title>Search</Title>
      <label className="field">
        <Icon name="search" size={20} />
        <span className="sr-only">Search stories</span>
        <input type="search" value={hub.search} autoFocus placeholder="Titles, summaries, tags, outlets"
          onChange={(e) => { hub.setSearch(e.target.value); setLimit(PAGE); }} />
      </label>
      {query && (
        <section className="sec">
          <div className="chips">
            <button type="button" className="chip" aria-pressed={order === "best"} onClick={() => setOrder("best")}>Best match</button>
            <button type="button" className="chip" aria-pressed={order === "newest"} onClick={() => setOrder("newest")}>Newest</button>
          </div>
          <p className="small" role="status">
            {!found.length && near.length ? "No story has every word" : `${found.length} ${found.length === 1 ? "story" : "stories"}`}
            {weekOnly && " in the last 7 days"}
            {loading && ". Searching older stories\u2026"}
          </p>
          {noSignal && (
            <p className="small" role="status">
              {!online ? "No signal: " : "Older stories could not be loaded: "}
              {weekOnly ? "only the last 7 days were searched." : "some were not searched."}
            </p>
          )}
          {noSignal && online && (
            <button type="button" className="outline"
              onClick={() => void client.refetchQueries({ queryKey: ["archive"] })}>
              Try again
            </button>
          )}
          {!found.length && !near.length && !coming && paused && <p className="small">Try fewer words, or a name or tag.</p>}
          {found.slice(0, limit).map((a) => <Row key={a.id} article={a} />)}
          {found.length > limit && <More onClick={() => setLimit((n) => n + PAGE)}>{found.length - limit} more</More>}
          {oldest && !everywhere && online && (
            <div className="end">
              <button type="button" className="outline" onClick={() => setSearchOlder("on")}>
                Search older stories, back to {monthName(oldest)} ·{" "}
                {olderMegabytes((hub.meta?.total_articles ?? 0) - searchWeek.length + (deleted?.stories ?? 0))}{"\u00a0"}MB
              </button>
            </div>
          )}
        </section>
      )}
      {near.length > 0 && (
        <section className="sec">
          <h2>Stories with some of these words</h2>
          {near.map((a) => <Row key={a.id} article={a} />)}
        </section>
      )}
    </>
  );
}
