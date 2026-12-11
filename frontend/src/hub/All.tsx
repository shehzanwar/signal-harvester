// All stories: today by tier, the 5-minute view, filters and multi-select.
import { useEffect, useMemo, useRef, useState } from "react";
import { SECTIONS, at, buildStories, sectionOf, type Story } from "../lib/home";
import { useFocusTrap } from "../lib/hooks";
import { mutedByPersonal } from "../lib/personal";
import { isMuted } from "../lib/prefs";
import type { Article } from "../types";
import { Back, Title } from "./chrome";
import { useHub } from "./context";
import { when } from "./format";
import { Icon } from "./Icon";
import { More, Row } from "./Row";

interface Filters {
  hideRead: boolean;
  compact: boolean;
  section: string;
  sub: string;
  interest: string;
  tags: string[];
}
const NONE: Filters = { hideRead: false, compact: false, section: "", sub: "", interest: "", tags: [] };

const social = (s: Story) => Math.max(...s.members.map((m) => m.social_score ?? 0));
const newest = (a: Story, b: Story) => at(b.published) - at(a.published);

export function AllScreen() {
  const hub = useHub();
  const [view, setView] = useState<"tiers" | "five">("tiers");
  const [filters, setFilters] = useState(NONE);
  const [sheet, setSheet] = useState(false);
  const [picked, setPicked] = useState<ReadonlySet<string> | null>(null);
  const [shown, setShown] = useState(60);
  // The phone's back gesture closes the filters, not the screen.
  const openSheet = () => {
    history.pushState({ sheet: true }, "");
    setSheet(true);
  };
  const closeSheet = () => (history.state?.sheet ? history.back() : setSheet(false));
  useEffect(() => {
    const onPop = () => setSheet(false);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) return;
      if (e.key === "x") setPicked((p) => (p ? null : new Set()));
      if (e.key === "Escape") setPicked(null);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  const base = hub.todayOnly ? hub.todayArticles : hub.loaded;
  const hidden = (a: Article) => isMuted(a, hub.prefs) || (!!hub.personal && mutedByPersonal(a, hub.personal));
  const wanted = (a: Article) =>
    !(filters.hideRead && hub.readIds.has(a.id)) &&
    (!filters.sub || a.subcategory === filters.sub) &&
    (!filters.interest || (a.niches ?? []).includes(filters.interest)) &&
    (!filters.tags.length || a.tags.some((t) => filters.tags.includes(t)));

  const stories = useMemo(
    () => buildStories(base.filter(wanted), hub.personal, hidden)
      .filter((s) => !filters.section || sectionOf(s) === filters.section)
      .sort(newest),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- readIds only matters when hiding read stories
    [base, hub.personal, hub.prefs, filters, filters.hideRead && hub.readIds],
  );
  const tier = (t: string) => stories.filter((s) => s.tier === t);
  const t1 = tier("T1");
  const t2 = tier("T2");
  const t3 = tier("T3");
  const noise = base.filter((a) => a.tier === "NOISE" && wanted(a));
  const notable = [...t2].sort((a, b) => social(b) - social(a)).slice(0, 5);
  const crowd = t3.filter((s) => social(s) >= 200).sort((a, b) => social(b) - social(a)).slice(0, 3);
  const active = [filters.hideRead, filters.section, filters.sub, filters.interest, filters.tags.length].filter(Boolean).length;

  const row = (s: Story) => <Row key={s.id} article={s.lead} story={s} tier />;

  if (picked) {
    const toggle = (id: string) => {
      const next = new Set(picked);
      if (!next.delete(id)) next.add(id);
      setPicked(next);
    };
    const act = (how: "read" | "save") => {
      hub.markMany(picked, how);
      setPicked(null);
    };
    return (
      <>
        <div className="story-bar"><button type="button" className="back" onClick={() => setPicked(null)}><Icon name="back" />Done</button></div>
        <Title note="Tap stories to choose them">Select stories</Title>
        <section className="sec">
          <h2>All tiers</h2>
          {[...t1, ...t2, ...t3].slice(0, shown).map((s) => (
            <button key={s.id} type="button" className="pick" aria-pressed={picked.has(s.lead.id)} onClick={() => toggle(s.lead.id)}>
              <span className="box">{picked.has(s.lead.id) && <Icon name="check" size={16} />}</span>
              <span>
                <h3>{s.lead.title}</h3>
                <span className="meta">
                  <span><span className="tag">{s.tier}</span></span>
                  <span>{s.outlets.length > 1 ? `${s.outlets.length} outlets` : s.lead.feed_name}</span>
                  <span>{when(s.published)}</span>
                </span>
              </span>
            </button>
          ))}
          {stories.length > shown && <More onClick={() => setShown((n) => n + 120)}>{stories.length - shown} more</More>}
        </section>
        {picked.size > 0 && (
          <div className="batch" role="toolbar" aria-label="Selected stories">
            <b>{picked.size} selected</b>
            <button type="button" onClick={() => act("read")}>Mark read</button>
            <button type="button" onClick={() => act("save")}>Save</button>
          </div>
        )}
      </>
    );
  }

  return (
    <div className={filters.compact ? "compact" : undefined}>
      <Back to="more" label="More" />
      <Title note={`${stories.length} stories ${hub.todayOnly ? "today" : "loaded"}, in tiers`}>All stories</Title>
      <div className="seg">
        <button type="button" aria-pressed={view === "tiers"} onClick={() => setView("tiers")}>Tiers</button>
        <button type="button" aria-pressed={view === "five"} onClick={() => setView("five")}>5-minute view</button>
      </div>
      <div className="tools">
        <button type="button" onClick={openSheet}><Icon name="filter" size={18} />Filters{active ? ` (${active})` : ""}</button>
        <button type="button" onClick={() => setPicked(new Set())}><Icon name="check" size={18} />Select</button>
      </div>
      <p className="small desk-only sec">
        Keys: j and k move, Enter opens, o original, s save, r read, x select, 1 2 3 jump to a tier, / search
      </p>

      {view === "five" ? (
        <>
          <TierSection id="sec-1" name="Critical" note={`Tier 1 · ${Math.min(7, t1.length)} of ${t1.length}`}>{t1.slice(0, 7).map(row)}</TierSection>
          <TierSection id="sec-2" name="Notable" note={`Tier 2 · ${Math.min(3, t2.length)} of ${t2.length}`}>{notable.slice(0, 3).map(row)}</TierSection>
          <div className="end">
            <h2>That's five minutes</h2>
            <p>
              {[t1.length > 7 && `${t1.length - 7} more critical`, t2.length > 3 && `${t2.length - 3} more notable`, `${t3.length} background`]
                .filter(Boolean).join(", ")} stories are in Tiers.
            </p>
            <button type="button" className="outline" onClick={() => setView("tiers")}>Show all tiers</button>
          </div>
        </>
      ) : (
        <>
          <Limited id="sec-1" name="Critical" code="Tier 1" items={t1} first={5} more={`All ${t1.length} critical`} row={row} />
          <section className="sec">
            <Fold title="Best of notable" note="Five Tier 2 stories readers reacted to most">{() => notable.map(row)}</Fold>
            {crowd.length > 0 && <Fold title="The crowd disagrees" note="Background stories with a lot of reaction elsewhere">{() => crowd.map(row)}</Fold>}
          </section>
          <Limited id="sec-2" name="Notable" code="Tier 2" items={t2} first={6} more={`${t2.length - 6} more notable`} row={row} />
          <section className="sec" id="sec-3">
            <Fold title={`Background · Tier 3 · ${t3.length}`} note="Closed until you ask">{() => <Paged items={t3} row={row} />}</Fold>
            <Fold title={`Filtered as noise · ${noise.length}`} note="Left out of the lists above">
              {() => noise.map((a) => <Row key={a.id} article={a} tier />)}
            </Fold>
            {hub.todayOnly ? (
              <More onClick={() => hub.setTodayOnly(false)}>Load earlier days</More>
            ) : (
              hub.hasOlder && <More onClick={hub.loadOlder}>{hub.loadingOlder ? "Loading older stories…" : "Load older stories"}</More>
            )}
          </section>
        </>
      )}

      {sheet && <FilterSheet filters={filters} set={setFilters} close={closeSheet} base={base} count={stories.length} />}
    </div>
  );
}

function TierSection({ id, name, note, children }: { id: string; name: string; note: string; children: React.ReactNode }) {
  return (
    <section className="sec" id={id}>
      <h2>{name}<span>{note}</span></h2>
      {children}
    </section>
  );
}

function Limited({ id, name, code, items, first, more, row }: {
  id: string; name: string; code: string; items: Story[]; first: number; more: string; row: (s: Story) => React.ReactNode;
}) {
  const [all, setAll] = useState(false);
  if (!items.length) return null;
  return (
    <TierSection id={id} name={name} note={`${code} · ${items.length}`}>
      {(all ? items : items.slice(0, first)).map(row)}
      {items.length > first && <More onClick={() => setAll((v) => !v)}>{all ? "Show fewer" : more}</More>}
    </TierSection>
  );
}

function Fold({ title, note, children }: { title: string; note: string; children: () => React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="more" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <span>{title}<small>{note}</small></span>
        <Icon name={open ? "down" : "chev"} size={18} />
      </button>
      {open && children()}
    </>
  );
}

function Paged({ items, row }: { items: Story[]; row: (s: Story) => React.ReactNode }) {
  const [limit, setLimit] = useState(40);
  return (
    <>
      {items.slice(0, limit).map(row)}
      {items.length > limit && <More onClick={() => setLimit((n) => n + 80)}>{items.length - limit} more</More>}
    </>
  );
}

function FilterSheet({ filters, set, close, base, count }: {
  filters: Filters; set: (f: Filters) => void; close: () => void; base: Article[]; count: number;
}) {
  const hub = useHub();
  const ref = useRef<HTMLDivElement>(null);
  useFocusTrap(true, ref);

  const subs = [...new Set(base.filter((a) => a.category === filters.section).map((a) => a.subcategory ?? "").filter(Boolean))].sort();
  const trending = [...(hub.trends?.trending.slice(0, 6) ?? []), ...(hub.trends?.top_tags ?? [])].map((t) => t.tag);
  const tags = [...new Set(trending)].slice(0, 12);

  const chip = (label: string, on: boolean, tap: () => void) => (
    <button key={label} type="button" className="chip" aria-pressed={on} onClick={tap}>{label}</button>
  );
  const toggle = (label: string, on: boolean, tap: () => void, extra = "") => (
    <button type="button" role="switch" className={`switch ${extra}`} aria-checked={on} onClick={tap}>
      <span>{label}</span><i />
    </button>
  );

  return (
    <>
      <div className="scrim" onClick={close} aria-hidden="true" />
      <div className="sheet" role="dialog" aria-modal="true" aria-label="Filters" ref={ref}
        onKeyDown={(e) => e.key === "Escape" && close()}>
        <div className="sheet-head">
          <h2>Filters</h2>
          <button type="button" aria-label="Close filters" onClick={close}><Icon name="close" /></button>
        </div>
        {toggle("Today only", hub.todayOnly, () => hub.setTodayOnly(!hub.todayOnly))}
        {toggle("Hide read", filters.hideRead, () => set({ ...filters, hideRead: !filters.hideRead }))}
        {toggle("Compact rows", filters.compact, () => set({ ...filters, compact: !filters.compact }), "desk-only")}
        <h3>Section</h3>
        <div className="chips">
          {chip("All", !filters.section, () => set({ ...filters, section: "", sub: "" }))}
          {SECTIONS.map((s) => chip(s.label, filters.section === s.key, () => set({ ...filters, section: s.key, sub: "" })))}
        </div>
        {subs.length > 1 && (
          <>
            <h3>Within the section</h3>
            <div className="chips">{subs.map((s) => chip(s, filters.sub === s, () => set({ ...filters, sub: filters.sub === s ? "" : s })))}</div>
          </>
        )}
        {hub.profile?.niches && (
          <>
            <h3>Interest</h3>
            <div className="chips">
              {Object.keys(hub.profile.niches).map((key) =>
                chip(hub.interestLabel(key), filters.interest === key, () => set({ ...filters, interest: filters.interest === key ? "" : key })))}
            </div>
          </>
        )}
        {tags.length > 0 && (
          <>
            <h3>Tags</h3>
            <div className="chips">
              {tags.map((tag) => chip(tag.replace(/_/g, " "), filters.tags.includes(tag), () =>
                set({ ...filters, tags: filters.tags.includes(tag) ? filters.tags.filter((t) => t !== tag) : [...filters.tags, tag] })))}
              {filters.tags.length > 0 && chip("Clear tags", false, () => set({ ...filters, tags: [] }))}
            </div>
          </>
        )}
        <button type="button" className="primary" onClick={close}>Show {count} stories</button>
      </div>
    </>
  );
}
