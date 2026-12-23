import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { checkEdition, onEditionActivated, startEdition } from "./lib/edition";
import { IS_PRIVATE } from "./lib/session";
import { applyTextSize, loadPrefs } from "./lib/prefs";
import { flushTaps } from "./lib/taps";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 60_000,
      refetchOnWindowFocus: false,
    },
  },
});

applyTextSize(loadPrefs().textSize);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);

// Register the service worker for installability + offline reading.
if ("serviceWorker" in navigator) {
  // A new version of the app took over from one already running: start again on
  // it, so the page and its files are the same version.
  const hadWorker = !!navigator.serviceWorker.controller;
  let reloaded = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (!hadWorker || reloaded) return;
    reloaded = true;
    window.location.reload();
  });
  window.addEventListener("load", () => {
    navigator.serviceWorker
      .register(`${import.meta.env.BASE_URL}sw.js`, { updateViaCache: "none" })
      .catch(() => {
        /* SW registration is best-effort; app works without it */
      });
  });
}

// The offline edition: open from the saved one, then look for a newer one.
// When a different edition is shown, every screen reads its data again.
onEditionActivated(() => void queryClient.invalidateQueries());
void startEdition();
let lastCheck = Date.now();
window.addEventListener("online", () => void checkEdition());
document.addEventListener("visibilitychange", () => {
  // Coming back to the app after a while: is there a new edition?
  if (document.visibilityState === "visible" && Date.now() - lastCheck > 10 * 60_000) {
    lastCheck = Date.now();
    void checkEdition();
  }
});

// Send taps left over from an offline or signed-out moment.
if (IS_PRIVATE) {
  void flushTaps();
  window.addEventListener("online", () => void flushTaps());
}
