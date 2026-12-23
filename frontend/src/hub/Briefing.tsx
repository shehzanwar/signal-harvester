// The edition line under the date, the 5-minute briefing, and the filtered
// lists the edition line opens.
import { useMemo, useState } from "react";
import { briefing, editionCounts, isRead } from "../lib/briefing.ts";
import { at, type Story } from "../lib/home";
import { Back, Empty, Title } from "./chrome";
import { useHub } from "./context";
import { MarkAll, Row } from "./Row";
import { href } from "./route";

/** "2 critical · 8 notable · 14 new since your last visit · 5-minute briefing →". Each part is a link. */
export function EditionLine() {
  const hub = useHub();
  const { critical, notable, fresh } = editionCounts(hub.today, hub.since);
  if (!hub.today.length) return null;
  const parts = [
    critical > 0 && { to: href("list", "critical"), text: `${critical} critical` },
    notable > 0 && { to: href("list", "notable"), text: `${notable} notable` },
    fresh > 0 && { to: href("list", "new"), text: `${fresh} new since last visit` },
    { to: href("briefing"), text: "5-minute briefing →", lead: true },
  ].filter((p): p is { to: string; text: string; lead?: boolean } => !!p);
  return (
    <p className="edition">
      {parts.map((p) => (
        <span key={p.to}>
          <a href={p.to} className={p.lead ? "go" : undefined}>{p.text}</a>
        </span>
      ))}
    </p>
  );
}

const newest = (a: Story, b: Story) => at(b.published) - at(a.published);

export function BriefingScreen() {
  const hub = useHub();
  // Fixed when the screen opens, so a story you read stays in place until next time.
  const [seen] = useState(() => hub.readIds);
  const plan = useMemo(
    () => briefing(hub.today, seen),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `seen` is a snapshot on purpose
    [hub.today],
  );
  const groups = [
    { name: "Critical", items: plan.critical },
    { name: "Updated", items: plan.updated },
    { name: "Notable", items: plan.notable },
    { name: "From Following", items: plan.following },
  ].filter((g) => g.items.length > 0);
  const left = plan.all.filter((s) => !isRead(s, hub.readIds)).length;

  return (
    <>
      <Back to="home" label="Today" />
      <Title note={plan.all.length ? `${plan.all.length} stories · about ${plan.minutes} min` : undefined}>
        5-minute briefing
      </Title>
      {groups.map((g, i) => (
        <section className="sec" key={g.name} id={`sec-${i}`}>
          <h2>{g.name}</h2>
          {g.items.map((s) => <Row key={s.id} article={s.lead} story={s} variant={i === 0 ? "full" : "slim"} />)}
        </section>
      ))}
      <div className="end">
        <h2>You're caught up</h2>
        <p>
          {plan.all.length
            ? `${plan.all.length} ${plan.all.length === 1 ? "story" : "stories"} · about ${plan.minutes} min${left === 0 ? " · all read" : ""}`
            : "Nothing unread in Critical, Notable or Following."}
        </p>
        <a className="outline" href={href("all")}>Explore all →</a>
      </div>
    </>
  );
}

const LISTS: Record<string, { title: string; note: string; pick: (s: Story) => boolean }> = {
  critical: { title: "Critical", note: "Today's Tier 1 stories", pick: (s) => s.tier === "T1" },
  notable: { title: "Notable", note: "Today's Tier 2 stories", pick: (s) => s.tier === "T2" },
};

/** Today's stories of one kind: Critical, Notable, or new since the last visit. */
export function ListScreen({ kind }: { kind: string }) {
  const hub = useHub();
  const [limit, setLimit] = useState(40);
  const list =
    kind === "new"
      ? { title: "New since your last visit", note: "Everything that arrived after you last looked", pick: hub.isNew }
      : LISTS[kind];
  if (!list) return <Empty title="Nothing here"><a className="outline" href={href("home")}>Back to Today</a></Empty>;
  const stories = hub.today.filter(list.pick).sort(newest);
  return (
    <>
      <Back to="home" label="Today" />
      <Title note={`${stories.length} ${stories.length === 1 ? "story" : "stories"} · ${list.note}`}>{list.title}</Title>
      {stories.length > 0 ? (
        <section className="sec">
          {stories.slice(0, limit).map((s) => <Row key={s.id} article={s.lead} story={s} variant="full" />)}
          {stories.length > limit && (
            <button type="button" className="outline" onClick={() => setLimit((n) => n + 40)}>{stories.length - limit} more</button>
          )}
        </section>
      ) : (
        <Empty title="Nothing here right now"><a className="outline" href={href("home")}>Back to Today</a></Empty>
      )}
      <MarkAll stories={stories} />
    </>
  );
}
