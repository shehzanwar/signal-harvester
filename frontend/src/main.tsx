import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { IS_PRIVATE } from "./lib/session";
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

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);

// Register the service worker for installability + offline reading.
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker
      .register(`${import.meta.env.BASE_URL}sw.js`)
      .catch(() => {
        /* SW registration is best-effort; app works without it */
      });
  });
}

// Send taps left over from an offline or signed-out moment.
if (IS_PRIVATE) {
  void flushTaps();
  window.addEventListener("online", () => void flushTaps());
}
