// The short Markets page: who traded the most, said as "at least", and nothing about how
// well anyone did.
import { useState } from "react";
import { pinOf, useTraders } from "../hooks/useTraders";
import { NOTICE, actionText, amountText, dayText, daysText, ownerText, type TradeLine } from "../lib/filings";
import {
  money, newLines, newText, shown, sinceText, totalText, tradeCount, traderName, verb,
  type Company, type Trade, type Trader, type TradersFile,
} from "../lib/traders";
import { Back, Empty, Title } from "./chrome";
import { More } from "./Row";
import { href } from "./route";

const open = (url: string) => ({ href: url, target: "_blank", rel: "noopener noreferrer" });
const COMPANIES = 10;
const TRADES = 3;

/** The block on Markets, before the news: seven lines at most, and the way in. */
export function MarketsTrades() {
  const { file, pins } = useTraders();
  if (file === undefined) return null;
  if (!file) return <section className="sec"><More href={href("filings")}>All filings</More></section>;
  const fresh = newLines(file, pins);
  return (
    <section className="sec" id="traders">
      <h2>Top traders <span>New this week</span></h2>
      {!fresh.length && <p className="quiet">No large new trades from top traders this week.</p>}
      {fresh.map(({ person, line }, i) => (
        <a key={i} className="trade" href={href("trader", person.id)}>
          <b>{newText({ person, line })}</b>
          <span className="meta">
            <span>Filed {dayText(line.public)}</span>
            {(line.lots ?? 0) > 1 && <span>{tradeCount(line.lots!)}</span>}
            {line.owner && <span>{ownerText(line.owner)}</span>}
          </span>
        </a>
      ))}
      {file.together.map((c) => (
        <a key={`${c.name}-${c.action}`} className="trade" href={href("filings", c.ticker ?? c.name)}>
          <b>{c.members} members {verb(c.action)} {c.name}</b>
          <span className="meta">
            <span>Trades in the last 30 days</span>
            <span>Latest {dayText(c.latest)}</span>
          </span>
        </a>
      ))}
      <More href={href("traders")}>Top traders</More>
      <p className="credit">{NOTICE}</p>
    </section>
  );
}

function Loading({ file }: { file: TradersFile | null | undefined }) {
  return (
    <Empty title={file === null ? "No totals yet" : "Loading the totals"}>
      {file === null && <a className="outline" href={href("filings")}>All filings</a>}
    </Empty>
  );
}

function PersonRow({ person, always }: { person: Trader; always: boolean }) {
  return (
    <a className="trade" href={href("trader", person.id)}>
      <b>{traderName(person)}</b>
      <span className="meta">
        <span>{totalText(person)}</span>
        {person.largest && (
          <span>Largest {amountText(person.largest.amount)}, {person.largest.ticker ?? person.largest.name}</span>
        )}
        <span>Latest filing {dayText(person.latest)}</span>
        {person.chamber === "exec" && <span>Executive</span>}
        {always && <span>Always shown</span>}
      </span>
    </a>
  );
}

export function TradersScreen() {
  const { file, pins } = useTraders();
  const back = <Back to="s" arg="finance" label="Markets" />;
  if (!file) return <>{back}<Loading file={file} /></>;
  const { top, extra, hidden } = shown(file, pins);
  return (
    <>
      {back}
      <Title note={`By how much they traded, House and Senate together. ${sinceText(file, dayText)}`}>Top traders</Title>
      <section className="sec">
        {[...top, ...extra].map((p) => <PersonRow key={p.id} person={p} always={pinOf(p, pins) === "show"} />)}
        <p className="credit">
          Each total is the bottom of the reported ranges, so the real figure is higher. Government securities and
          bonds are left out. {NOTICE}
        </p>
      </section>
      {hidden.length > 0 && (
        <section className="sec">
          <h2>Hidden</h2>
          {hidden.map((p) => <PersonRow key={p.id} person={p} always={false} />)}
        </section>
      )}
      <section className="sec"><More href={href("filings")}>All filings</More></section>
    </>
  );
}

export function TraderScreen({ id }: { id: string }) {
  const { file, pins, setPin } = useTraders();
  const [limit, setLimit] = useState(COMPANIES);
  const back = <Back to="traders" label="Top traders" />;
  if (!file) return <>{back}<Loading file={file} /></>;
  const person = file.people.find((p) => p.id === id || p.ids.includes(id));
  if (!person) {
    return <>{back}<Empty title="Nothing filed in this period"><p>{sinceText(file, dayText)}</p></Empty></>;
  }
  const pin = pinOf(person, pins);
  return (
    <>
      {back}
      <Title note={`${totalText(person)}. ${sinceText(file, dayText)}`}>{traderName(person)}</Title>
      <section className="sec">
        {person.role && person.chamber === "exec" && <p className="quiet">{person.role}</p>}
        <div className="chips" role="group" aria-label="On Top traders">
          <button type="button" className="chip" aria-pressed={pin === "show"}
            onClick={() => setPin(person, pin === "show" ? null : "show")}>Always show</button>
          <button type="button" className="chip" aria-pressed={pin === "hide"}
            onClick={() => setPin(person, pin === "hide" ? null : "hide")}>Hide</button>
        </div>
      </section>
      {person.companies.slice(0, limit).map((c) => (
        <Holding key={c.ticker ?? c.name} company={c} person={person} />
      ))}
      <section className="sec">
        {person.companies.length > limit && (
          <More onClick={() => setLimit((n) => n + 20)}>{person.companies.length - limit} more companies</More>
        )}
        {person.unread > 0 && (
          <p className="quiet">
            {person.unread === 1
              ? "1 report is a scan or unclear, so its trades are not in the total."
              : `${person.unread} reports are scans or unclear, so their trades are not in the total.`}
          </p>
        )}
        {person.left_out > 0 && (
          <p className="quiet">
            {person.left_out} government or bond {person.left_out === 1 ? "trade is" : "trades are"} not counted.
          </p>
        )}
        <More href={href("filings", person.name)}>All their filings</More>
        <p className="credit">{NOTICE}</p>
      </section>
    </>
  );
}

const asLine = (t: Trade, company: Company): TradeLine => ({
  asset: company.name, ticker: company.ticker, kind: null, action: t.action, partial: t.partial,
  amount: t.amount, traded: t.traded, days: t.days, late: t.late, owner: t.owner, note: t.note,
});

function Holding({ company, person }: { company: Company; person: Trader }) {
  const [count, setCount] = useState(TRADES);
  const hidden = company.trades.length - count;
  return (
    <section className="sec holding">
      <h2>
        {company.name}{company.ticker ? ` (${company.ticker})` : ""}
        {person.total !== null && <span>at least {money(company.total)}</span>}
      </h2>
      {company.trades.slice(0, count).map((t, i) => {
        const line = asLine(t, company);
        const days = daysText(line, person.chamber);
        return (
          <a key={i} className="trade" {...open(t.url)}>
            <b>{actionText(line)}{t.option ? " options" : ""}: {amountText(t.amount)}</b>
            <span className="meta">
              <span>Traded {dayText(t.traded)}</span>
              {days && <span>{days}</span>}
              {ownerText(t.owner) && <span>{ownerText(t.owner)}</span>}
              {t.late && <span className="late">Past the 45-day filing limit</span>}
            </span>
            {t.note && <span className="detail">{t.note}</span>}
          </a>
        );
      })}
      {hidden > 0 && <More onClick={() => setCount((n) => n + 25)}>{hidden} more trades</More>}
    </section>
  );
}
