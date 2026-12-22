// Trades in public filings, at the top of Markets: what officials reported, grouped
// under the filing it came from and linked to the filing itself.
import { useState } from "react";
import { useFilings } from "../hooks/useFilings";
import {
  NOTICE, SOURCES, actionText, amountText, dayText, datesText, daysText, entries, kindText, overLimit,
  ownerText, who, yesterday, type Entry, type Source, type TradeLine,
} from "../lib/filings";
import { More } from "./Row";

const FIRST = 4; // filings
const STEP = 10;
const LINES = 3; // lines shown per filing before it is opened
const LINE_STEP = 25;

export function PublicFilings() {
  const files = useFilings();
  const [only, setOnly] = useState<Source | "">("");
  const [shown, setShown] = useState(FIRST);
  const here = SOURCES.filter((s) => files[s.key]);
  if (!here.length) return null;
  const rows = entries(files).filter((e) => !only || e.source === only);
  const { count, stale, made } = yesterday(files);
  const pick = (source: Source | "") => {
    setOnly(source);
    setShown(FIRST);
  };
  return (
    <section className="sec" id="filings">
      <h2>Trades in filings <span>Reported by officials</span></h2>
      {here.length > 1 && (
        <div className="chips" role="group" aria-label="Source">
          {[{ key: "" as const, label: "All" }, ...here].map((s) => (
            <button key={s.label} type="button" className="chip" aria-pressed={only === s.key} onClick={() => pick(s.key)}>
              {s.label}
            </button>
          ))}
        </div>
      )}
      {count === 0 && (
        <p className="quiet">
          {stale && made ? `Nothing filed since ${dayText(made)}` : "Nothing notable filed yesterday"}
        </p>
      )}
      {rows.slice(0, shown).map((e) => <Report key={e.key} entry={e} />)}
      {rows.length > shown && (
        <More onClick={() => setShown((n) => n + STEP)}>
          {rows.length - shown} more {rows.length - shown === 1 ? "filing" : "filings"}
        </More>
      )}
      <p className="credit">{NOTICE} Sources: {here.map((s) => s.credit).join(", ")}.</p>
    </section>
  );
}

const open = (href: string) => ({ href, target: "_blank", rel: "noopener noreferrer" });

function Report({ entry: { filing, source } }: { entry: Entry }) {
  const [shown, setShown] = useState(LINES);
  const { name, role } = who(filing);
  const label = SOURCES.find((s) => s.key === source)!.label;
  const read = filing.typed && filing.lines.length > 0;
  const hidden = filing.lines.length - shown;
  const cut = filing.total - filing.lines.length;
  return (
    <div className="filing">
      <a className="filer" {...open(filing.url)}>
        <b>{name}</b>
        <span className="meta">
          <span>{label}</span>
          {role && role !== "Senator" && <span>{role}</span>}
          <span>{datesText(filing)}</span>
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
