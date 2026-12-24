import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { isRead } from "../lib/briefing.ts";
import { useEdition } from "../lib/edition";
import { SECTIONS, sectionOf, sectionTabs } from "../lib/home";
import { tabOrder } from "../lib/prefsData";
import { useHub } from "./context";
import { longDate, when } from "./format";
import { Icon, type IconName } from "./Icon";
import { href } from "./route";

const BAR: { screen: string; label: string; icon: IconName }[] = [
  { screen: "home", label: "Today", icon: "home" },
  { screen: "following", label: "Following", icon: "star" },
  { screen: "saved", label: "Saved", icon: "bookmark" },
  { screen: "more", label: "More", icon: "more" },
];
const UNDER_MORE = ["more", "all", "search", "blindspots", "rising", "sources", "stats", "onthisday", "catchup", "settings", "week", "match"];

export function BottomBar({ screen }: { screen: string }) {
  const current = UNDER_MORE.includes(screen) ? "more" : screen === "following" || screen === "saved" ? screen : screen === "thread" ? "following" : "home";
  return (
    <nav className="nav" aria-label="Main">
      {BAR.map((item) => (
        <a key={item.screen} href={href(item.screen)} aria-current={current === item.screen ? "page" : undefined}
          // Tapping the screen you are on goes to its top.
          onClick={() => current === item.screen && window.scrollTo(0, 0)}>
          <Icon name={item.icon} />
          <span>{item.label}</span>
        </a>
      ))}
    </nav>
  );
}

function useOnline(): boolean {
  const [online, setOnline] = useState(() => navigator.onLine);
  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);
  return online;
}

/** The date or section name, when the data was built, and the section tabs. */
export function Masthead({ section, line }: { section?: string; line?: ReactNode }) {
  const hub = useHub();
  const online = useOnline();
  const { status } = useEdition();
  // No connection, no answer in time, or the login has run out: this is the saved copy.
  const saved = !online || status === "offline" || status === "expired";
  const tabs = useRef<HTMLDivElement>(null);
  const updated = hub.meta?.exported_at ?? hub.stats?.last_run?.finished_at;
  const counts = new Map<string, number>();
  for (const story of hub.today) {
    if (hub.isNew(story) && !isRead(story, hub.readIds)) counts.set(sectionOf(story), (counts.get(sectionOf(story)) ?? 0) + 1);
  }

  // The fade on the right edge shows while there is more to scroll to.
  const [more, setMore] = useState(false);
  const measure = useCallback(() => {
    const el = tabs.current;
    if (el) setMore(el.scrollLeft + el.clientWidth < el.scrollWidth - 4);
  }, []);
  useEffect(() => {
    // The selected section is brought into view along the bar only: the page itself doesn't move.
    const el = tabs.current;
    const current = el?.querySelector<HTMLElement>("[aria-current]");
    if (el && current) el.scrollLeft = current.offsetLeft - (el.clientWidth - current.offsetWidth) / 2;
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [section, hub.prefs.categoryOrder, hub.prefs.pinnedSections, hub.profile?.own_sections, measure]);

  const order = sectionTabs(
    tabOrder(
      SECTIONS.map((s) => s.key).sort((a, b) => hub.prefs.categoryOrder.indexOf(a) - hub.prefs.categoryOrder.indexOf(b)),
      hub.prefs.pinnedSections,
    ),
    hub.profile?.own_sections,
  ).map((key) => SECTIONS.find((s) => s.key === key)!);
  const title = section ? SECTIONS.find((s) => s.key === section)?.label : longDate.format(new Date());

  return (
    <>
      <header className="mast">
        {!section && hub.profile?.own_title && <p className="own-title">{hub.profile.own_title}</p>}
        <h1>{title}</h1>
        <p className="status">
          {updated && <span>{saved ? "Saved at" : "Updated"} {when(updated)}</span>}
        </p>
        {line}
      </header>
      <div className={more ? "tabs-wrap fades" : "tabs-wrap"}>
      <div className="tabs" ref={tabs} onScroll={measure}>
        <a href={href("home")} aria-current={section ? undefined : "page"}>Today</a>
        {order.map((s) => (
          <a key={s.key} href={href("s", s.key)} aria-current={section === s.key ? "page" : undefined}>
            {s.label}
            {!!counts.get(s.key) && <sup aria-label={`${counts.get(s.key)} new`}>{counts.get(s.key)}</sup>}
          </a>
        ))}
      </div>
      </div>
    </>
  );
}

export function Back({ to, label, arg }: { to: string; label: string; arg?: string }) {
  return (
    <a className="back" href={href(to, arg)}>
      <Icon name="back" />
      {label}
    </a>
  );
}

export function Title({ children, note }: { children: ReactNode; note?: ReactNode }) {
  return (
    <div className="title">
      <h1>{children}</h1>
      {note && <p>{note}</p>}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <h2>{title}</h2>
      {children}
    </div>
  );
}
