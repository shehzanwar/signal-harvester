// Fixtures, scores and the race weekend, at the top of Your teams.
import { cards, kickoffText, matchStories, weekend, type Card, type Place, type ScoresFile, type Standing, type Update, type Weekend } from "../lib/scores";
import { useScores } from "../hooks/useScores";
import { useHub } from "./context";
import { when } from "./format";
import { href, openedMatchFrom } from "./route";

export interface ScoreData {
  matches: Card[];
  race: Weekend | null;
  now: number;
}

/** What Your teams has to show from the sources; empty when scores are off. */
export function useScoreCards(): ScoreData {
  const { follows } = useHub();
  const { file, updates, now } = useScores();
  const followed = new Set(follows.map((f) => f.id));
  return read(file, updates, followed, now);
}

function read(file: ScoresFile | null, updates: Record<string, Update>, followed: Set<string>, now: number): ScoreData {
  if (!file) return { matches: [], race: null, now };
  return { matches: cards(file, updates, followed, now), race: weekend(file, followed, now), now };
}

export function ScoreCards({ matches, race, now }: ScoreData) {
  return (
    <>
      {matches.map((card) => <MatchCard key={card.match.id} card={card} opens />)}
      {matches.some((c) => c.match.source === "football-data") && (
        <p className="credit">Football data provided by the Football-Data.org API</p>
      )}
      {race && <RaceCard race={race} now={now} opens />}
    </>
  );
}

/** `opens`: the card links to the match's page. Not on that page itself. */
export function MatchCard({ card, opens }: { card: Card; opens?: boolean }) {
  const { recent } = useHub();
  const { match, follow, phase, asOf } = card;
  const scored = match.home_score !== null && match.away_score !== null;
  const stories = opens && phase === "after" ? matchStories(recent, card) : [];
  const side = (name: string, score: number | null, ours: boolean) => (
    <div className={ours ? "side ours" : "side"}>
      <span>{name}</span>
      {phase !== "before" && scored && <b>{score}</b>}
    </div>
  );
  const state = match.status === "off" ? match.detail || "Called off"
    : phase === "before" ? kickoffText(match.kickoff, match.time_known)
    : phase === "after" ? (match.status === "finished" ? "Full time" : "Result not in yet")
    : scored ? match.detail || "Live" : "Started, no score yet";
  const facts = (
    <>
      <div className="score-top">
        <span>{match.competition}</span>
        <span className={phase === "underway" ? "on" : undefined}>{state}</span>
      </div>
      {side(match.home, match.home_score, match.sides[follow] === "home")}
      {side(match.away, match.away_score, match.sides[follow] === "away")}
      {(phase === "underway" || (match.status !== "finished" && scored)) && (
        <p className="small">
          Updated {when(asOf)}{match.source === "football-data" ? ". Football scores run a little late." : ""}
        </p>
      )}
      {phase === "after" && <p className="small">{kickoffText(match.kickoff, match.time_known)}</p>}
    </>
  );
  return (
    <article className="score">
      {opens
        ? <a className="score-open" href={href("match", match.id)} onClick={() => openedMatchFrom("home")}>{facts}</a>
        : facts}
      {stories.map((a) => <a key={a.id} className="score-story" href={href("story", a.id)}>{a.title}</a>)}
    </article>
  );
}

function Places({ title, rows }: { title: string; rows: Place[] }) {
  if (!rows.length) return null;
  return (
    <>
      <h4>{title}</h4>
      <ol>
        {rows.slice(0, 3).map((r) => <li key={r.position}><span>{r.position}. {r.name}</span><span>{r.team}</span></li>)}
      </ol>
    </>
  );
}

function Standings({ title, rows }: { title: string; rows: Standing[] }) {
  if (!rows.length) return null;
  return (
    <>
      <h4>{title}</h4>
      <ol>
        {rows.slice(0, 5).map((r) => <li key={r.position}><span>{r.position}. {r.name}</span><span>{r.points}</span></li>)}
      </ol>
    </>
  );
}

export function RaceCard({ race, now, opens }: { race: Weekend; now: number; opens?: boolean }) {
  const { next, last } = race;
  const top = (
    <div className="score-top"><span>Formula 1</span><span>{next ? "Race weekend" : "Last race"}</span></div>
  );
  return (
    <article className="score race">
      {opens
        ? (
          <a className="score-open" href={href("match", "f1")} onClick={() => openedMatchFrom("home")}>
            {top}
            <h3>{next?.name ?? last?.name ?? "Standings"}</h3>
          </a>
        )
        : <>{top}{next && <h3>{next.name}</h3>}</>}
      {next && (
        <>
          <ul>
            {next.sessions.map((s) => (
              <li key={s.name} className={Date.parse(s.start) < now ? "past" : undefined}>
                <span>{s.name}</span><span>{kickoffText(s.start, s.time_known)}</span>
              </li>
            ))}
          </ul>
          <Places title="Qualifying" rows={next.qualifying} />
        </>
      )}
      {last && <Places title={`${last.name}: result`} rows={last.results} />}
      {(race.drivers.length > 0 || race.constructors.length > 0) && (
        <details>
          <summary>Standings</summary>
          <Standings title="Drivers" rows={race.drivers} />
          <Standings title="Constructors" rows={race.constructors} />
        </details>
      )}
      <p className="small">
        F1 data from <a href="https://github.com/jolpica/jolpica-f1" target="_blank" rel="noreferrer">Jolpica</a> (CC BY-NC-SA 4.0)
      </p>
    </article>
  );
}
