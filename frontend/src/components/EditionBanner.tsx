import { showWaiting, useEdition } from "../lib/edition";

/** A newer edition is saved on the phone and waits; showing it never happens by itself. */
export function EditionBanner() {
  const { status, waiting } = useEdition();
  if (!waiting || status !== "ready") return null;
  return (
    <div role="status" className="banner">
      <span>New edition ready</span>
      <button type="button" onClick={() => void showWaiting()}>Show</button>
    </div>
  );
}
