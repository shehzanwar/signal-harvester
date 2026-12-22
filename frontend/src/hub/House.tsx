// House trades at the top of Markets: what members reported, linked to the filing itself.
import { useState } from "react";
import { useHouseTrades } from "../hooks/useHouseTrades";
import {
  NOTICE, actionText, amountText, dayText, daysText, items, kindText, overLimit, place, yesterday,
  type Item,
} from "../lib/house";
import { More } from "./Row";

const FIRST = 6;
const STEP = 30;

export function HouseTrades() {
  const file = useHouseTrades();
  const [shown, setShown] = useState(FIRST);
  if (!file) return null;
  const rows = items(file);
  const { count, stale } = yesterday(file);
  return (
    <section className="sec" id="house">
      <h2>House trades <span>Reported by members</span></h2>
      {count === 0 && (
        <p className="quiet">
          {stale ? `Nothing filed since ${dayText(file.generated_at.slice(0, 10))}` : "Nothing notable filed yesterday"}
        </p>
      )}
      {rows.slice(0, shown).map((row) => <Trade key={row.key} row={row} />)}
      {rows.length > shown && (
        <More onClick={() => setShown((n) => n + STEP)}>
          {rows.length - shown} more
        </More>
      )}
      <p className="credit">{NOTICE} Source: Clerk of the House.</p>
    </section>
  );
}

function Trade({ row }: { row: Item }) {
  const { filing, line } = row;
  const who = `${filing.member} (${place(filing)})`;
  const open = { href: filing.url, target: "_blank", rel: "noopener noreferrer" };
  if (!line) {
    return (
      <a className="trade" {...open}>
        <b>Filed a report</b>
        <span className="meta">
          <span>{who}</span><span>Filed {dayText(filing.filed)}</span><span>Open the PDF for the trades</span>
        </span>
      </a>
    );
  }
  const kind = kindText(line);
  return (
    <a className="trade" {...open}>
      <b>
        {actionText(line)} {line.asset}{line.ticker ? ` (${line.ticker})` : ""}
        {kind && line.kind !== "ST" ? <small> {kind}</small> : null}
      </b>
      <span className="meta">
        <span>{who}</span>
        <span>{amountText(line.amount)}</span>
        <span>Traded {dayText(line.traded)}</span>
        <span className={overLimit(line) ? "late" : undefined}>
          {daysText(line.days)}{overLimit(line) ? ", past the 45-day limit" : ""}
        </span>
        {filing.amended && <span>Amended</span>}
      </span>
      {line.note && <span className="note">{line.note}</span>}
    </a>
  );
}
