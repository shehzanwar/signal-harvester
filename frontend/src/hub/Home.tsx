import { Fragment, useState, type ReactNode } from "react";
import { SECTIONS, mainFollow, section, type SectionKey } from "../lib/home";
import { useWide } from "../lib/hooks";
import { todayColumns, type TodayBlock } from "../lib/layout";
import { blindspots, catchUp, onThisDay } from "../lib/lookback";
import { EditionLine } from "./Briefing";
import { Masthead, Empty } from "./chrome";
import { useHub } from "./context";
import { when } from "./format";
import { Icon } from "./Icon";
import { MarkAll, More, Row } from "./Row";
import { MarketsTrades } from "./Traders";
import { ScoreCards, useScoreCards } from "./Scores";
import { href } from "./route";
import { IS_PRIVATE } from "../lib/session";

export function Home() {
  const hub = useHub();
  const { must, teams, forYou } = hub;
  const wide = useWide();
  const [allMust, setAllMust] = useState(false);
  const [allTeams, setAllTeams] = useState(false);
  const sunday = new Date().getDay() === 0 ? catchUp(hub.recent, hub.readIds) : [];
  const scores = useScoreCards();
  const memory = onThisDay(hub.recent, hub.memories)[0];
  // Stories one outlet reported that Home isn't already showing.
  const onHome = new Set(
    [...must.top, ...teams.groups.flatMap((g) => g.items.map((i) => i.story)), ...forYou.top.map((x) => x.story)]
      .flatMap((s) => s.members.map((m) => m.id)),
  );
  const single = blindspots(hub.recent).filter((a) => !onHome.has(a.id));

  if (hub.loading) return <><Masthead /><Empty title="Loading today's stories" /></>;
  if (hub.failed) {
    return (
      <>
        <Masthead />
        <Empty title="The stories didn't load">
          <p>Check the connection, then try again.</p>
          <button type="button" className="outline" onClick={() => location.reload()}>Try again</button>
        </Empty>
      </>
    );
  }

  const nothingNew = hub.since !== null && !hub.today.some(hub.isNew);

  const hasTeams = teams.groups.length > 0 || scores.matches.length > 0 || !!scores.race;
  const hasAfter = sunday.length > 0 || !!memory || single.length > 0;
  const blocks: Record<TodayBlock, ReactNode> = {
    must: must.top.length > 0 && (
      <section className="sec" id="sec-1">
        <h2>Must know</h2>
        {must.top.map((s, i) => <Row trend key={s.id} article={s.lead} story={s} variant={i === 0 ? "lead" : "full"} />)}
        {allMust && must.rest.map((s) => <Row trend key={s.id} article={s.lead} story={s} />)}
        {must.rest.length > 0 && (
          <More onClick={() => setAllMust((v) => !v)}>
            {allMust ? "Show fewer" : `${must.rest.length} more important stories`}
          </More>
        )}
      </section>
    ),
    teams: hasTeams && (
      <section className="sec" id="sec-2">
        <h2>Your teams</h2>
        <ScoreCards {...scores} />
        {IS_PRIVATE && (scores.matches.length > 0 || scores.race) && <More href={href("week")}>This week</More>}
        {teams.groups.map((g) => (
          <div key={g.follow.id}>
            <h3 className="team">{g.follow.label}</h3>
            {g.items.map(({ story, article }) => <Row trend key={story.id} article={article} story={story} />)}
          </div>
        ))}
        {allTeams && hub.follows.map((follow) => {
          const more = teams.rest.filter((s) => mainFollow(s, hub.follows)?.id === follow.id);
          return more.length > 0 && (
            <div key={follow.id}>
              <h3 className="team">More {follow.label}</h3>
              {more.map((s) => <Row trend key={s.id} article={s.headlines[follow.id] ?? s.lead} story={s} />)}
            </div>
          );
        })}
        {teams.rest.length > 0 && (
          <More onClick={() => setAllTeams((v) => !v)}>
            {allTeams ? "Show fewer" : `${teams.rest.length} more team stories`}
          </More>
        )}
      </section>
    ),
    forYou: forYou.top.length > 0 && (
      <section className="sec" id="sec-3">
        <h2>For you</h2>
        {forYou.top.filter((x) => !allMust || !must.rest.includes(x.story)).map(({ story, label, because }) => (
          <Row trend key={story.id} article={story.lead} story={story} label={label} because={because} />
        ))}
        {forYou.rest.length > 0 && <More href={href("foryou")}>{forYou.rest.length} more for you</More>}
      </section>
    ),
    end: (
      <div className="end">
        <h2>You're caught up</h2>
        <p>{hub.since ? `Last visit ${when(hub.since)}` : "Welcome. This is today's edition."}</p>
        <a className="outline" href={href("all")}>All {hub.today.length} of today's stories</a>
      </div>
    ),
    // After the finish line: neither counts towards it.
    after: hasAfter && (
      <div className="after">
        {single.length > 0 && (
          <section>
            <h2>Only one outlet</h2>
            <p className="small">Important, and no one else has it yet.</p>
            {single.slice(0, 3).map((a) => <Row key={a.id} article={a} />)}
            <More href={href("blindspots")}>View all</More>
          </section>
        )}
        {sunday.length > 0 && (
          <>
            <h2>Weekend catch-up</h2>
            <p className="small">Stories you skipped this week that readers everywhere liked.</p>
            {sunday.map((a) => <Row key={a.id} article={a} />)}
          </>
        )}
        {memory && (
          <a className="link" href={href("onthisday")}>
            <Icon name="calendar" />
            <span><b>On This Day</b><small>{memory.label}: {memory.article.title}</small></span>
            <span className="end-n"><Icon name="chev" size={16} /></span>
          </a>
        )}
      </div>
    ),
  };
  const columns = todayColumns(wide);
  const column = (names: TodayBlock[]) => names.map((name) => <Fragment key={name}>{blocks[name]}</Fragment>);
  const side = hasTeams || hasAfter;

  return (
    <>
      <Masthead line={<EditionLine />} />
      {nothingNew && (
        <div className="note">
          <h2>Nothing new since {when(hub.since)}</h2>
          <p>This is the edition you've already seen.</p>
        </div>
      )}

      {wide ? (
        <div className={side ? "front" : "front alone"}>
          <div className="front-main">{column(columns[0])}</div>
          {side && <aside className="front-side">{column(columns[1])}</aside>}
        </div>
      ) : column(columns[0])}
    </>
  );
}

export function SectionScreen({ name }: { name: string }) {
  const hub = useHub();
  const known = SECTIONS.find((s) => s.key === name) ?? SECTIONS[0];
  const { top, latest } = section(hub.today, known.key as SectionKey);
  const [limit, setLimit] = useState(20);

  return (
    <>
      <Masthead section={known.key} />
      {known.key === "finance" && <MarketsTrades />}
      {!top.length && !latest.length && (
        <Empty title={`No ${known.label.toLowerCase()} stories today`}>
          <p>Nothing in today's edition is filed here.</p>
          <a className="outline" href={href("home")}>Back to Today</a>
        </Empty>
      )}
      {top.length > 0 && (
        <section className="sec top">
          <h2>Top</h2>
          {top.map((s) => <Row key={s.id} article={s.lead} story={s} variant="full" />)}
        </section>
      )}
      {latest.length > 0 && (
        <section className="sec">
          <h2>Latest</h2>
          {latest.slice(0, limit).map((s) => <Row key={s.id} article={s.lead} story={s} />)}
          {latest.length > limit && (
            <More onClick={() => setLimit((n) => n + 40)}>{latest.length - limit} more in {known.label}</More>
          )}
        </section>
      )}
      <MarkAll stories={[...top, ...latest]} />
    </>
  );
}
