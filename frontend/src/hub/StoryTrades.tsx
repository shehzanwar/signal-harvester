// The block after "Also covered by": what a top trader, the President or a company insider
// reported trading in the story's company. Nothing at all when there is nothing.
import { useStoryTrades } from "../hooks/useStoryTrades";
import { NOTICE } from "../lib/filings";
import {
  companyText, insiderText, largestText, spanText, traderText, type StoryTradeLine,
} from "../lib/storyTrades";
import { OpenCabinet } from "./Credit";
import { InsiderCredit, InsiderRow } from "./Insiders";
import { More } from "./Row";
import { href } from "./route";

export function StoryTrades({ id }: { id: string }) {
  const { block, file } = useStoryTrades(id);
  if (!block || !file) return null;
  const named = block.companies.length > 1;
  return (
    <>
      <h2>Reported trades: {companyText(block.companies)}</h2>
      {block.lines.map((line, i) => <Line key={i} x={line} named={named} />)}
      {block.more > 0 && <More href={href("s", "finance")}>and {block.more} more</More>}
      <p className="credit">
        See <a href={href("s", "finance")} style={{ textDecoration: "underline" }}>Markets</a>. {NOTICE}
      </p>
      {block.lines.some((x) => x.kind === "trader" && x.exec) && <OpenCabinet asOf={file.exec_as_of} />}
      {block.lines.some((x) => x.kind !== "trader") && <InsiderCredit asOf={file.insiders_as_of} />}
    </>
  );
}

function Line({ x, named }: { x: StoryTradeLine; named: boolean }) {
  if (x.kind === "insider") return <InsiderRow line={x.line} label />;
  return (
    <a className="trade" href={x.url} target="_blank" rel="noopener noreferrer">
      <b>{x.kind === "trader" ? traderText(x, named) : insiderText(x)}</b>
      <span className="meta">
        {x.kind === "insiders" && <span>Company insiders</span>}
        {x.kind === "insiders" && x.role && <span>{x.role}</span>}
        <span>Traded {spanText(x.traded)}</span>
        <span>{x.kind === "trader" ? "Reported" : "Filed"} {spanText(x.reported)}</span>
        {x.kind === "insiders" && x.plan_checked && <span>No advance plan</span>}
      </span>
      {largestText(x) && <span className="detail">{largestText(x)}</span>}
      {x.kind === "trader" && x.note && <span className="detail">{x.note}</span>}
    </a>
  );
}
