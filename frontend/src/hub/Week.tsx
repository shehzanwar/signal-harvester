// This week: the next 7 days of fixtures and race sessions for the teams you
// follow, each opening its match and each with an .ics file for the calendar.
import { useMemo, useState } from "react";
import { kickoffText, phase, matches, teamMatches, type Card, type Match } from "../lib/scores";
import { addDays, dayKey, ics, icsName, WEEK_DAYS, weekEntries, type WeekEntry } from "../lib/week";
import { useScores } from "../hooks/useScores";
import { Back, Empty, Title } from "./chrome";
import { useHub } from "./context";
import { MatchCard, RaceCard } from "./Scores";
import { Row } from "./Row";
import { href, matchListScreen, openedMatchFrom } from "./route";
import type { Article } from "../types";

const dayName = new Intl.DateTimeFormat("en-US", { weekday: "long", month: "long", day: "numeric", timeZone: "UTC" });
const clock = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit" });

/** Downloads the entry as a calendar file; a phone offers to add it to its calendar. */
function addToCalendar(entry: WeekEntry) {
  const file = new Blob([ics(entry, Date.now())], { type: "text/calendar;charset=utf-8" });
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = icsName(entry);
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function WeekScreen() {
  const { follows } = useHub();
  const { file, updates, now } = useScores();
  const entries = useMemo(
    () => (file ? weekEntries(file, updates, new Set(follows.map((f) => f.id)), now) : []),
    [file, updates, follows, now],
  );
  // The slot for briefings' "What's next" events: pass them to weekEntries as `extra`.
  const days = [...new Set(entries.map((e) => e.day))];
  const today = dayKey(now);
  const label = (day: string) =>
    day === today ? "Today" : day === addDays(today, 1) ? "Tomorrow" : dayName.format(new Date(`${day}T12:00:00Z`));

  return (
    <>
      <Back to="more" label="More" />
      <Title note={`The next ${WEEK_DAYS} days, in your time.`}>This week</Title>
      {days.map((day) => (
        <section className="sec" key={day}>
          <h2>{label(day)}{day !== today && day !== addDays(today, 1) ? "" : <span>{dayName.format(new Date(`${day}T12:00:00Z`))}</span>}</h2>
          {entries.filter((e) => e.day === day).map((e) => (
            <div className="week-entry" key={e.id}>
              <a className="link" href={href(e.to.screen, e.to.arg)} onClick={() => openedMatchFrom("week")}>
                <span>
                  <b>{e.title}</b>
                  <small>{e.timeKnown ? clock.format(new Date(e.start)) : "Time not announced"} · {e.where}</small>
                </span>
              </a>
              <button type="button" className="outline" onClick={() => addToCalendar(e)}>Add to calendar</button>
            </div>
          ))}
        </section>
      ))}
      {!days.length && (
        <Empty title={file ? "Nothing on this week" : "No fixtures yet"}>
          <p>{file ? "No matches or race sessions for your follows in the next 7 days." : "Fixtures arrive with the morning's edition."}</p>
        </Empty>
      )}
    </>
  );
}

const NEWS = 6;

/** This week's stories that name any of these follows, newest first. */
function newsFor(articles: Article[], ids: string[]): Article[] {
  return articles
    .filter((a) => ids.some((id) => a.follows?.includes(id)))
    .sort((a, b) => Date.parse(b.published_at ?? "") - Date.parse(a.published_at ?? ""));
}

function MatchList({ title, list }: { title: string; list: Match[] }) {
  if (!list.length) return null;
  return (
    <section className="sec">
      <h2>{title}</h2>
      {list.map((m) => (
        <a key={m.id} className="link" href={href("match", m.id)}>
          <span>
            <b>{m.home} {m.status === "finished" && m.home_score !== null ? `${m.home_score}–${m.away_score}` : "v"} {m.away}</b>
            <small>{kickoffText(m.kickoff, m.time_known)} · {m.competition}</small>
          </span>
        </a>
      ))}
    </section>
  );
}

/** One match, or a race weekend: the score, its news, and the team's other matches. */
export function MatchScreen({ id }: { id: string }) {
  const { follows, recent, storyOf } = useHub();
  const { file, updates, now } = useScores();
  const [list] = useState(matchListScreen);
  const followed = new Set(follows.map((f) => f.id));
  const found = file && matches(file, updates, now).find((m) => m.match.id === id);
  const card: Card | null = found
    ? {
        match: found.match,
        follow: Object.keys(found.match.sides).find((s) => followed.has(s)) ?? Object.keys(found.match.sides)[0],
        // A result older than Home keeps is still a result here.
        phase: found.match.status === "finished" ? "after" : phase(found.match, now) ?? "before",
        asOf: found.asOf,
      }
    : null;
  const race = id === "f1" || id.startsWith("f1:") ? file?.sources.f1?.data ?? null : null;
  const teams = card ? Object.keys(card.match.sides).filter((s) => followed.has(s)) : [];
  const label = (team: string) => follows.find((f) => f.id === team)?.label ?? "";
  // One line per story, as everywhere else: several outlets on one event are one story.
  const told = new Set<string>();
  const news = newsFor(recent, race ? race.follows.filter((f) => followed.has(f)) : teams).filter((a) => {
    const key = storyOf(a.id)?.id ?? a.id;
    return !told.has(key) && !!told.add(key);
  }).slice(0, NEWS);
  const entry = file && card?.phase === "before" && card.match.status === "scheduled"
    ? weekEntries(file, updates, followed, now, undefined, [], 60).find((e) => e.id === id)
    : undefined;
  return (
    <>
      <Back to={list} label={list === "week" ? "This week" : "Today"} />
      {card && <MatchCard card={card} />}
      {entry && <button type="button" className="outline match-add" onClick={() => addToCalendar(entry)}>Add to calendar</button>}
      {race && <RaceCard race={race} now={now} />}
      {news.length > 0 && (
        <section className="sec">
          <h2>{race ? "Formula 1 news" : "Team news"}</h2>
          {news.map((a) => <Row key={a.id} article={a} story={storyOf(a.id)} />)}
        </section>
      )}
      {file && teams.map((team) => {
        const { results, next } = teamMatches(file, updates, team, id, now);
        return (
          <div key={team}>
            <MatchList title={`${label(team)}: next`} list={next} />
            <MatchList title={`${label(team)}: results`} list={results} />
          </div>
        );
      })}
      {!card && !race && (
        <Empty title="That match isn't in the list any more">
          <a className="outline" href={href(list)}>{list === "week" ? "Back to this week" : "Back to today"}</a>
        </Empty>
      )}
    </>
  );
}
