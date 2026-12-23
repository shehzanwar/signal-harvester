// Private site: "Your reading", the last 4 weeks on this device. The figures come
// from the log in this browser and are never sent; Follow is the usual tap.
import type { ReactNode } from "react";
import { loadLog } from "../lib/readLog";
import { LITTLE, WEEKS, yourReading, type Suggestion } from "../lib/yourReading";
import { Title } from "./chrome";
import { useHub } from "./context";
import { Meter } from "./Meter";
import { href } from "./route";

const shortDate = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" });

function Suggested({ item }: { item: Suggestion }) {
  const hub = useHub();
  return (
    <div className="rise">
      <div className="link">
        <span>
          <b>{item.kind === "follow" ? item.name : item.label}</b>
          <small>
            {item.kind === "follow"
              ? `In ${item.count} stories you read. You don't follow it.`
              : `${item.total} stories, none opened.`}
          </small>
        </span>
      </div>
      {item.kind === "follow" ? (
        <button type="button" className="outline" aria-label={`Follow ${item.name}`} onClick={() => hub.actions.follow(item.name)}>
          Follow
        </button>
      ) : (
        <a className="outline" aria-label={`Review ${item.label}`} href={href("following", item.id)}>Review</a>
      )}
    </div>
  );
}

export function YourReading({ children }: { children: ReactNode }) {
  const hub = useHub();
  // Read on each drawing: it is one small item, and a follow tapped here shows at once.
  const data = yourReading(loadLog(), hub.personal && {
    follows: hub.follows, matched: hub.personal.follows, mutedTags: hub.personal.mutes.tags,
  });
  const most = Math.max(1, ...data.weeks.map((w) => w.count));
  return (
    <>
      <Title note={`${hub.streak.current}-day streak · the last ${WEEKS} weeks, on this device only`}>Your reading</Title>
      {data.total < LITTLE && (
        <section className="sec">
          <h2>{data.total ? "Not much to show yet" : "Nothing to show yet"}</h2>
          <p className="quiet">
            This counts the stories you open and read from now on. It gets useful after about two weeks.
          </p>
        </section>
      )}
      {data.suggestions.length > 0 && (
        <section className="sec">
          <h2>Suggestions</h2>
          {data.suggestions.map((s) => <Suggested key={s.kind === "follow" ? s.name : s.id} item={s} />)}
        </section>
      )}
      {data.total > 0 && (
        <>
          <section className="sec">
            <h2>Stories read<span>{data.total}</span></h2>
            {data.weeks.map((w, i) => (
              <Meter key={w.start.getTime()} label={i ? shortDate.format(w.start) : "This week"} value={w.count} max={most} />
            ))}
          </section>
          {data.sections.length > 0 && (
            <section className="sec">
              <h2>By section</h2>
              {data.sections.map((s) => (
                <Meter key={s.key} label={s.label} value={s.count} max={data.sections[0].count} />
              ))}
            </section>
          )}
        </>
      )}
      {data.follows.length > 0 && (
        <section className="sec">
          <h2>Your follows</h2>
          {data.follows.map((f) => (
            <a key={f.id} className="link" href={href("following", f.id)}>
              <span><b>{f.label}</b></span>
              <span className="end-n">{f.opened} of {f.total} opened</span>
            </a>
          ))}
        </section>
      )}
      {children}
    </>
  );
}
