// A bottom sheet that the phone's back gesture closes, instead of leaving the screen.
import { useCallback, useEffect, useRef } from "react";

export function useSheet(onClose: () => void): () => void {
  const latest = useRef(onClose);
  latest.current = onClose;
  useEffect(() => {
    // StrictMode runs this twice; one entry is enough.
    if (!history.state?.sheet) history.pushState({ sheet: true }, "");
    const onPop = () => latest.current();
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  return useCallback(() => (history.state?.sheet ? history.back() : latest.current()), []);
}
