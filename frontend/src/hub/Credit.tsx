// Open Cabinet asks for credit and a link wherever its data is shown.
import { dayText } from "../lib/filings";

export function OpenCabinet({ asOf }: { asOf?: string }) {
  return (
    <p className="credit">
      Executive-branch trades from{" "}
      <a href="https://open-cabinet.org" target="_blank" rel="noopener noreferrer">Open Cabinet</a>, read from
      Office of Government Ethics filings{asOf ? `; data of ${dayText(asOf)}` : ""}.
    </p>
  );
}
