// Keyboard shortcuts on a computer. Stories are links, so Enter opens the story
// page by itself; the rest act on the focused story.
import { useEffect } from "react";
import { recordEngagement } from "../lib/affinity";
import type { Hub } from "./context";
import { navigate } from "./route";

export function useKeys(hub: Hub) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const at = document.activeElement as HTMLElement | null;
      if (e.metaKey || e.ctrlKey || e.altKey || at?.matches("input, textarea, select")) return;
      if (e.key === "/") {
        e.preventDefault();
        navigate("search");
        return;
      }
      if (e.key === "n") {
        document.querySelector<HTMLButtonElement>(".next-bar .next")?.click();
        return;
      }
      const scope = document.querySelector(".story-page") ?? document;
      if (e.key === "j" || e.key === "k") {
        e.preventDefault();
        const rows = [...scope.querySelectorAll<HTMLElement>("[data-article-id]")];
        const i = rows.indexOf(at as HTMLElement);
        const next = rows[i < 0 ? 0 : Math.max(0, Math.min(rows.length - 1, i + (e.key === "j" ? 1 : -1)))];
        next?.focus();
        next?.scrollIntoView({ block: "nearest" });
        return;
      }
      if (e.key === "1" || e.key === "2" || e.key === "3") {
        document.getElementById(`sec-${e.key}`)?.scrollIntoView({ block: "start" });
        return;
      }
      const id = at?.getAttribute("data-article-id") ?? (location.hash.startsWith("#/story/")
        ? decodeURIComponent(location.hash.slice("#/story/".length)) : null);
      const article = id ? hub.find(id) : undefined;
      if (!article) return;
      if (e.key === "o") {
        recordEngagement(article, "open");
        window.open(article.url, "_blank", "noopener,noreferrer");
      } else if (e.key === "s") hub.toggleSave(article.id);
      else if (e.key === "r") hub.toggleRead(article.id);
      else if (e.key === "d") navigate("story", article.id);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [hub]);
}
