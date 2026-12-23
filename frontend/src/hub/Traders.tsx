// The short Markets page: who traded the most, said as "at least", and nothing about how
// well anyone did.
import { useState } from "react";
import { useInsiders } from "../hooks/useInsiders";
import { pinOf, useTraders } from "../hooks/useTraders";
import { useWide } from "../lib/hooks";
import { NOTICE, actionText, amountText, dayText, daysText, ownerText, type TradeLine } from "../lib/filings";
import { latestLines, newFilers, share } from "../lib/insiders";
import {
  money, newLines, newText, shown, sinceText, totalText, tradeCount, traderName, verb,
  type Company, type Trade, type Trader, type TradersFile, type Uncounted,
} from "../lib/traders";
import { OpenCabinet } from "./Credit";
import { Back, Empty, Title } from "./chrome";
import { FundCredit, FundNews, FundsTab, InsiderCredit, InsiderRow, InsidersTab } from "./Insiders";
import { More } from "./Row";
import { href } from "./route";

const open = (url: string) => ({ href: url, target: "_blank", rel: "noopener noreferrer" });
const COMPANIES = 10;
const TRADES = 3;

/** The block on Markets, before the news: seven lines at most, and the way in. */
export function MarketsTrades() {
  const { file, pins } = useTraders();
  const { insiders, funds } = useInsiders();
  if (file === undefined) return null;
  const fresh = file ? newLines(file, pins) : [];
  const together = file?.together ?? [];
  const bought = latestLines(insiders);
  const show = share({
    people: fresh.length, together: together.length, insiders: bought.length,
    funds: newFilers(funds).length ? 1 : 0,
  });
  if (!file && !insiders && !funds) {
    return <section className="sec"><More href={href("filings")}>All filings</More></section>;
  }
  const people = fresh.slice(0, show.people);
  const nothing = !show.people && !show.together && !show.insiders && !show.funds;
  return (
    <section className="sec" id="traders">
      <h2>Top traders <span>New this week</span></h2>
      {nothing && <p className="quiet">No large new trades this week.</p>}
      {people.map(({ person, line }, i) => (
        <a key={i} className="trade" href={href("trader", person.id)}>
          <b>{newText({ person, line })}</b>
          <span className="meta">
            {person.chamber === "exec" && line.first ? (
              <>
                <span>Traded {span(line.first, line.last!)}</span>
                <span>Public {dayText(line.public)}</span>
              </>
            ) : <span>Filed {dayText(line.public)}</span>}
            {(line.lots ?? 0) > 1 && <span>{tradeCount(line.lots!)}</span>}
            {line.owner && <span>{ownerText(line.owner)}</span>}
          </span>
        </a>
      ))}
      {together.slice(0, show.together).map((c) => (
        <a key={`${c.name}-${c.action}`} className="trade" href={href("filings", c.ticker ?? c.name)}>
          <b>{c.members} members {verb(c.action)} {c.name}</b>
          <span className="meta">
            <span>Trades in the last 30 days</span>
            <span>Latest {dayText(c.latest)}</span>
          </span>
        </a>
      ))}
      {bought.slice(0, show.insiders).map((line, i) => <InsiderRow key={i} line={line} label />)}
      {show.funds > 0 && <FundNews file={funds!} />}
      <More href={href("traders")}>Top traders</More>
      <p className="credit">{NOTICE}</p>
      {people.some(({ person }) => person.chamber === "exec") && <OpenCabinet asOf={file!.exec_as_of} />}
      {show.insiders > 0 && <InsiderCredit asOf={insiders!.as_of} />}
      {show.funds > 0 && <FundCredit />}
    </section>
  );
}

const span = (first: string, last: string): string =>
  first === last ? dayText(first) : `${dayText(first)}–${dayText(last)}`;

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
        {person.president ? <span>President, not ranked</span> : person.chamber === "exec" && <span>Executive</span>}
        {always && !person.president && <span>Always shown</span>}
      </span>
    </a>
  );
}

/** What stands beside a name: why this person is where they are. */
const standing = (person: Trader, always: boolean): string =>
  person.president ? "President, not ranked"
    : [person.chamber === "exec" && "Executive", always && "Always shown"].filter(Boolean).join(" · ");

/** The same people in the same order as the rows, as a table for a wide screen. */
function TraderTable({ label, people, always }: {
  label: string; people: Trader[]; always: (person: Trader) => boolean;
}) {
  return (
    <table className="data traders" aria-label={label}>
      <thead>
        <tr>
          <th scope="col">Name</th>
          <th scope="col" className="num">Amount traded</th>
          <th scope="col" className="num">Trades</th>
          <th scope="col">Largest trade</th>
          <th scope="col" className="num">Latest filing</th>
        </tr>
      </thead>
      <tbody>
        {people.map((person) => (
          <tr key={person.id}>
            <th scope="row">
              <a href={href("trader", person.id)}>{traderName(person)}</a>
              {standing(person, always(person)) && <small>{standing(person, always(person))}</small>}
            </th>
            {/* The executive branch's sales and purchases are not summed. */}
            <td className="num">{person.total === null ? "Not summed" : `at least ${money(person.total)}`}</td>
            <td className="num">{person.trades.toLocaleString("en-US")}</td>
            <td>
              {person.largest && `${amountText(person.largest.amount)}, ${person.largest.ticker ?? person.largest.name}`}
            </td>
            <td className="num">{dayText(person.latest)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const TABS = [
  { arg: "", label: "Congress" },
  { arg: "insiders", label: "Insiders" },
  { arg: "funds", label: "Funds" },
];

/** Congress (with the President), company insiders and big funds, as tabs. */
export function TradersScreen({ tab }: { tab: string }) {
  const { insiders, funds } = useInsiders();
  const here = TABS.filter((t) => !t.arg || (t.arg === "insiders" ? insiders : funds));
  const open = here.find((t) => t.arg === tab)?.arg ?? "";
  const loading = (tab === "insiders" && insiders === undefined) || (tab === "funds" && funds === undefined);
  return (
    <>
      <Back to="s" arg="finance" label="Markets" />
      {here.length > 1 && (
        <nav className="tabs" aria-label="Whose trades">
          {here.map((t) => (
            <a key={t.label} href={href("traders", t.arg)} aria-current={t.arg === open ? "page" : undefined}>
              {t.label}
            </a>
          ))}
        </nav>
      )}
      {loading ? <Empty title="Loading" /> : open === "insiders" ? (
        <><Title note="Company officers, directors and large holders.">Insiders</Title><InsidersTab file={insiders!} /></>
      ) : open === "funds" ? (
        <><Title note="What the named funds changed last quarter.">Funds</Title><FundsTab file={funds!} /></>
      ) : <Congress />}
    </>
  );
}

function Congress() {
  const { file, pins } = useTraders();
  const wide = useWide();
  if (!file) return <Loading file={file} />;
  const { president, top, extra, hidden } = shown(file, pins);
  const pinned = (p: Trader) => pinOf(p, pins) === "show";
  const listed = (label: string, people: Trader[], always: (p: Trader) => boolean) =>
    wide ? <TraderTable label={label} people={people} always={always} />
      : people.map((p) => <PersonRow key={p.id} person={p} always={always(p)} />);
  return (
    <>
      <Title note={`By how much they traded, House and Senate together. ${sinceText(file, dayText)}`}>Top traders</Title>
      {president && (
        <section className="sec">
          <h2>President</h2>
          {listed("President", [president], () => false)}
        </section>
      )}
      <section className="sec">
        {president && <h2>Congress</h2>}
        {listed("Top traders", [...top, ...extra], pinned)}
        <p className="credit">
          Each total is the bottom of the reported ranges, so the real figure is higher. Only shares, options and
          funds bought on a market are counted: not property, private holdings, government securities or bonds.{" "}
          {NOTICE}
        </p>
        {file.sources.includes("exec") && <OpenCabinet asOf={file.exec_as_of} />}
      </section>
      {hidden.length > 0 && (
        <section className="sec">
          <h2>Hidden</h2>
          {listed("Hidden", hidden, () => false)}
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
  const always = person.president ? pin !== "hide" : pin === "show";
  return (
    <>
      {back}
      <Title note={`${totalText(person)}. ${sinceText(file, dayText)}`}>{traderName(person)}</Title>
      <section className="sec">
        {person.role && person.chamber === "exec" && <p className="quiet">{person.role}</p>}
        <div className="chips" role="group" aria-label="On Top traders">
          <button type="button" className="chip" aria-pressed={always}
            onClick={() => setPin(person, person.president ? null : always ? null : "show")}>Always show</button>
          <button type="button" className="chip" aria-pressed={pin === "hide"}
            onClick={() => setPin(person, pin === "hide" ? null : "hide")}>Hide</button>
        </div>
        {person.president && (
          <p className="quiet">
            Listed here: a company whose purchases, or sales, in one report add up to more than{" "}
            {money(file.president_min - 1000)}. The total counts every trade; the smaller ones are under All filings.
          </p>
        )}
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
        <NotCounted lines={person.uncounted} chamber={person.chamber} />
        {person.smaller > 0 && (
          <p className="quiet">{person.smaller.toLocaleString("en-US")} smaller trades are under All filings.</p>
        )}
        <More href={href("filings", person.name)}>All their filings</More>
        <p className="credit">{NOTICE}</p>
        {person.chamber === "exec" && <OpenCabinet asOf={file.exec_as_of} />}
      </section>
    </>
  );
}

const asLine = (t: Trade, name: string, ticker: string | null): TradeLine => ({
  asset: name, ticker, kind: null, action: t.action, partial: t.partial,
  amount: t.amount, traded: t.traded, days: t.days, late: t.late, owner: t.owner, note: t.note,
});

/** One trade: what, how much, when it happened and when it became public. */
function TradeRow({ trade: t, chamber, name, why }: {
  trade: Trade; chamber: Trader["chamber"]; name?: string; why?: string;
}) {
  const line = asLine(t, name ?? "", null);
  const days = daysText(line, chamber);
  return (
    <a className="trade" {...open(t.url)}>
      <b>{actionText(line)}{name ? ` ${name}` : ""}{t.option ? " options" : ""}: {amountText(t.amount)}</b>
      <span className="meta">
        <span>Traded {dayText(t.traded)}</span>
        {chamber === "exec" && days && <span>Public {dayText(t.public)}</span>}
        {days && <span>{chamber === "exec" ? days.replace(/^Public /, "") : days}</span>}
        {ownerText(t.owner) && <span>{ownerText(t.owner)}</span>}
        {t.late && <span className="late">Past the 45-day filing limit</span>}
        {why && <span>Not counted: {why}</span>}
      </span>
      {t.note && <span className="detail">{t.note}</span>}
    </a>
  );
}

function NotCounted({ lines, chamber }: { lines: Uncounted[]; chamber: Trader["chamber"] }) {
  const [count, setCount] = useState(0);
  if (!lines.length) return null;
  const hidden = lines.length - count;
  return (
    <>
      {lines.slice(0, count).map((t, i) => (
        <TradeRow key={i} trade={t} chamber={chamber} name={t.name} why={t.why} />
      ))}
      {hidden > 0 && (
        <More onClick={() => setCount((n) => n + 25)}>
          {count ? `${hidden} more not counted` : `${hidden} ${hidden === 1 ? "trade" : "trades"} not counted`}
        </More>
      )}
    </>
  );
}

function Holding({ company, person }: { company: Company; person: Trader }) {
  const [count, setCount] = useState(TRADES);
  const hidden = company.trades.length - count;
  return (
    <section className="sec holding">
      <h2>
        {company.name}{company.ticker ? ` (${company.ticker})` : ""}
        {person.total !== null && <span>at least {money(company.total)}</span>}
      </h2>
      {company.trades.slice(0, count).map((t, i) => <TradeRow key={i} trade={t} chamber={person.chamber} />)}
      {hidden > 0 && <More onClick={() => setCount((n) => n + 25)}>{hidden} more {hidden === 1 ? "trade" : "trades"}</More>}
    </section>
  );
}
