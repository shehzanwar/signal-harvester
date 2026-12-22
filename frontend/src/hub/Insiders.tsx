// The Insiders and Funds tabs beside Congress: what was filed, with the filing to open.
import { useState } from "react";
import { dayText } from "../lib/filings";
import {
  kindLabel, lineText, newFilers, nameList, positionText, quarterText,
  type FundCard, type FundsFile, type InsiderLine, type InsidersFile, type Move,
} from "../lib/insiders";
import { money } from "../lib/traders";
import { More } from "./Row";
import { href } from "./route";

const open = (url: string) => ({ href: url, target: "_blank", rel: "noopener noreferrer" });
const link = (name: string, url: string) => <a {...open(url)}>{name}</a>;
const span = (line: InsiderLine): string =>
  !line.since || line.since === line.traded ? dayText(line.traded) : `${dayText(line.since)}–${dayText(line.traded)}`;

export function InsiderRow({ line, label }: { line: InsiderLine; label?: boolean }) {
  return (
    <a className="trade" {...open(line.url)}>
      <b>{lineText(line, money)}</b>
      <span className="meta">
        {label && <span>Company insiders</span>}
        {line.role && <span>{line.role}</span>}
        <span>Traded {span(line)}</span>
        <span>Filed {dayText(line.filed)}</span>
        {line.type === "sale" && line.plan_checked && <span>No advance plan</span>}
      </span>
      {line.names && <span className="detail">{nameList(line.names)}</span>}
      {!!line.also?.length && <span className="detail">Reported jointly with {nameList(line.also, 2)}</span>}
    </a>
  );
}

export const InsiderCredit = ({ asOf }: { asOf: string }) => (
  <p className="credit">
    Insider trades from SEC Form 4 filings up to {dayText(asOf)}, by {link("Form4API", "https://www.form4api.com")};
    plans checked against {link("Equibles", "https://equibles.com")}.
  </p>
);

export const FundCredit = () => (
  <p className="credit">Fund holdings from SEC 13F filings, by {link("Equibles", "https://equibles.com")}.</p>
);

export function InsidersTab({ file }: { file: InsidersFile }) {
  return (
    <>
      {file.days.map((day) => (
        <section className="sec" key={day.date}>
          <h2>Filed {dayText(day.date)}</h2>
          {!day.lines.length && <p className="quiet">No trade this large.</p>}
          {day.lines.map((line, i) => <InsiderRow key={i} line={line} />)}
          {day.total > day.lines.length && (
            <p className="quiet">{day.total - day.lines.length} more passed the limits and are not listed.</p>
          )}
        </section>
      ))}
      <section className="sec">
        <p className="credit">
          Large purchases and sales made on a market. Sales the source marks as made under an advance plan are left
          out. From public filings, which can be late or corrected. Information only, not investment advice.
        </p>
        <InsiderCredit asOf={file.as_of} />
      </section>
    </>
  );
}

/** The one line on Markets in the week new quarters arrive. */
export function FundNews({ file }: { file: FundsFile }) {
  const filed = newFilers(file);
  return (
    <a className="trade" href={href("traders", "funds")}>
      <b>New fund filings: {nameList(filed.map((f) => f.name), 2)}</b>
      <span className="meta">
        <span>Holdings on {dayText(filed[0].as_of)}</span>
      </span>
    </a>
  );
}

const MOVES: { key: Move; label: string }[] = [
  { key: "new", label: "New" },
  { key: "added", label: "Added to" },
  { key: "cut", label: "Cut" },
  { key: "sold", label: "Sold" },
];
const SHOWN = 3;

function Moves({ card, move, label }: {
  card: FundCard & { status: "filed" }; move: Move; label: string;
}) {
  const [all, setAll] = useState(false);
  const total = card.totals[move];
  if (!total) return null;
  const list = card[move].slice(0, all ? undefined : SHOWN);
  return (
    <>
      <h3 className="team">{label} <small>{total.toLocaleString("en-US")}</small></h3>
      {list.map((p, i) => (
        <div className="trade" key={i}>
          <b>{p.company}{p.ticker ? ` (${p.ticker})` : ""}{kindLabel(p.kind) && <small> {kindLabel(p.kind)}</small>}</b>
          <span className="meta"><span>{positionText(p, move)}</span></span>
        </div>
      ))}
      {!all && card[move].length > SHOWN && (
        <More onClick={() => setAll(true)}>{card[move].length - SHOWN} more of the largest</More>
      )}
    </>
  );
}

function Card({ card }: { card: FundCard }) {
  // A fund with hundreds of changes shows its counts, and only the largest new and sold.
  const [open_, setOpen] = useState(!card.compact);
  return (
    <section className="sec">
      <h2>{card.name} {card.status === "filed" && <span>As of {dayText(card.as_of)}</span>}</h2>
      {card.status === "not_filed" ? (
        <p className="quiet">Has not filed since the quarter to {quarterText(card.as_of)}.</p>
      ) : (
        <>
          {card.compact && (
            <p className="quiet">
              {MOVES.map((m) => `${m.label} ${card.totals[m.key].toLocaleString("en-US")}`).join(" · ")}
            </p>
          )}
          {open_
            ? MOVES.filter((m) => !card.compact || m.key === "new" || m.key === "sold")
              .map((m) => <Moves key={m.key} card={card} move={m.key} label={m.label} />)
            : <More onClick={() => setOpen(true)}>Largest new and sold</More>}
        </>
      )}
      <a className="more" {...open(card.url)}>Filings on SEC.gov</a>
    </section>
  );
}

export function FundsTab({ file }: { file: FundsFile }) {
  // Those that filed come first; a fund that didn't is said so, not left out.
  const cards = [...file.funds].sort((a, b) => Number(a.status === "not_filed") - Number(b.status === "not_filed"));
  return (
    <>
      {cards.map((card) => <Card key={card.name} card={card} />)}
      <section className="sec">
        <p className="credit">
          Filed up to 45 days after each quarter ends, and may have changed since. Lists show U.S.-listed holdings
          only. Information only, not investment advice.
        </p>
        <FundCredit />
      </section>
    </>
  );
}
