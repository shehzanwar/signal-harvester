// Every filing, on its own screen: what officials reported, grouped under the filing it
// came from and linked to the filing itself, searchable by name or company.
import { useState } from "react";
import { useFilings } from "../hooks/useFilings";
import { useTraders } from "../hooks/useTraders";
import {
  NOTICE, SOURCES, actionText, amountText, dayText, datesText, daysText, entries, kindText, overLimit,
  ownerText, search, who, yesterday, type Entry, type Source, type TradeLine,
} from "../lib/filings";
import { Back, Empty, Title } from "./chrome";
import { OpenCabinet } from "./Credit";
import { Icon } from "./Icon";
import { More } from "./Row";
import { href } from "./route";

const FIRST = 10; // filings
const STEP = 10;
const LINES = 3; // lines shown per filing before it is opened
const LINE_STEP = 25;

export function FilingsScreen({ query }: { query: string }) {
  const files = useFilings();
  const { file: traders } = useTraders();
  const [only, setOnly] = useState<Source | "">("");
  const [text, setText] = useState(query);
  const [shown, setShown] = useState(FIRST);
  const here = SOURCES.filter((s) => files[s.key]);
  const back = <Back to="s" arg="finance" label="Markets" />;
  if (!here.length) return <>{back}<Empty title="No filings yet" /></>;
  const rows = search(entries(files).filter((e) => !only || e.source === only), text);
  const person = new Map(traders?.people.flatMap((p) => p.reports.map((key) => [key, p.id] as const)));
  const { count, stale, made } = yesterday(files);
  const pick = (source: Source | "") => {
    setOnly(source);
    setShown(FIRST);
  };
  return (
    <>
      {back}
      <Title note="Every report read, newest first.">All filings</Title>
      <form className="field" onSubmit={(e) => e.preventDefault()}>
        <Icon name="search" size={20} />
        <input type="search" value={text} maxLength={60} aria-label="Search by name or company"
          placeholder="Name or company" onChange={(e) => { setText(e.target.value); setShown(FIRST); }} />
      </form>
    <section className="sec" id="filings">
      {here.length > 1 && (
        <div className="chips" role="group" aria-label="Source">
          {[{ key: "" as const, label: "All" }, ...here].map((s) => (
            <button key={s.label} type="button" className="chip" aria-pressed={only === s.key} onClick={() => pick(s.key)}>
              {s.label}
            </button>
          ))}
        </div>
      )}
      {text.trim() && !rows.length && <p className="quiet">Nothing matches that.</p>}
      {!text.trim() && count === 0 && (
        <p className="quiet">
          {stale && made ? `Nothing filed since ${dayText(made)}` : "Nothing notable filed yesterday"}
        </p>
      )}
      {rows.slice(0, shown).map((e) => <Report key={e.key} entry={e} person={person.get(e.key)} />)}
      {rows.length > shown && (
        <More onClick={() => setShown((n) => n + STEP)}>
          {rows.length - shown} more {rows.length - shown === 1 ? "filing" : "filings"}
        </More>
      )}
      <p className="credit">{NOTICE} Sources: {here.map((s) => s.credit).join(", ")}.</p>
      {files.exec && <OpenCabinet asOf={files.exec.as_of} />}
    </section>
    </>
  );
}

const open = (href: string) => ({ href, target: "_blank", rel: "noopener noreferrer" });

function Report({ entry: { filing, source }, person }: { entry: Entry; person?: string }) {
  const [shown, setShown] = useState(LINES);
  const { name, role } = who(filing);
  const label = SOURCES.find((s) => s.key === source)!.label;
  const read = filing.typed && filing.lines.length > 0;
  const hidden = filing.lines.length - shown;
  const cut = filing.total - filing.lines.length;
  return (
    <div className="filing">
      <a className="filer" {...(person ? { href: href("trader", person) } : open(filing.url))}>
        <b>{name}</b>
        <span className="meta">
          <span>{label}</span>
          {role && role !== "Senator" && <span>{role}</span>}
          <span>{datesText(filing, source)}</span>
          {read && <span>{filing.total} {filing.total === 1 ? "trade" : "trades"}</span>}
          {filing.amended && <span>Amended</span>}
        </span>
      </a>
      {!read && (
        <a className="trade" {...open(filing.url)}>
          <b>Filed a report</b>
          <span className="meta"><span>Open it for the trades</span></span>
        </a>
      )}
      {read && filing.lines.slice(0, shown).map((line, i) => (
        <Trade key={i} line={line} source={source} url={filing.url} />
      ))}
      {read && hidden > 0 && (
        <More onClick={() => setShown((n) => n + LINE_STEP)}>{hidden} more in this report</More>
      )}
      {read && hidden <= 0 && cut > 0 && (
        <p className="quiet">{cut} more are listed in the report itself.</p>
      )}
    </div>
  );
}

function Trade({ line, source, url }: { line: TradeLine; source: Source; url: string }) {
  const kind = kindText(line);
  const owner = ownerText(line.owner);
  const days = daysText(line, source);
  const late = overLimit(line);
  return (
    <a className="trade" {...open(url)}>
      <b>
        {actionText(line)} {line.asset}{line.ticker ? ` (${line.ticker})` : ""}
        {kind ? <small> {kind}</small> : null}
      </b>
      <span className="meta">
        <span>{amountText(line.amount)}</span>
        {owner && <span>{owner}</span>}
        <span>Traded {dayText(line.traded)}</span>
        {days && <span>{days}</span>}
        {late && <span className="late">Past the 45-day filing limit</span>}
      </span>
      {line.note && <span className="detail">{line.note}</span>}
    </a>
  );
}
