// This week: the next 7 days of fixtures and race sessions for the teams you
// follow, each opening its match and each with an .ics file for the calendar.
import { useMemo } from "react";
import { phase, matches, type Card } from "../lib/scores";
import { addDays, dayKey, ics, icsName, WEEK_DAYS, weekEntries, type WeekEntry } from "../lib/week";
import { useScores } from "../hooks/useScores";
import { Back, Empty, Title } from "./chrome";
import { useHub } from "./context";
import { MatchCard, RaceCard } from "./Scores";
import { href } from "./route";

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
              <a className="link" href={href(e.to.screen, e.to.arg)}>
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

/** One match, or a race weekend, opened from This week. */
export function MatchScreen({ id }: { id: string }) {
  const { follows } = useHub();
  const { file, updates, now } = useScores();
  const followed = new Set(follows.map((f) => f.id));
  const found = file && matches(file, updates, now).find((m) => m.match.id === id);
  const card: Card | null = found
    ? {
        match: found.match,
        follow: Object.keys(found.match.sides).find((s) => followed.has(s)) ?? Object.keys(found.match.sides)[0],
        phase: phase(found.match, now) ?? "before",
        asOf: found.asOf,
      }
    : null;
  const race = id.startsWith("f1:") ? file?.sources.f1?.data ?? null : null;
  return (
    <>
      <Back to="week" label="This week" />
      {card && <MatchCard card={card} />}
      {race && <RaceCard race={race} now={now} />}
      {!card && !race && (
        <Empty title="That match isn't in the list any more">
          <a className="outline" href={href("week")}>Back to this week</a>
        </Empty>
      )}
    </>
  );
}
