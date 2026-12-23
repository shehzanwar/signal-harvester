// Keyboard shortcuts on a computer. Stories are links, so Enter opens the story
// page by itself; the rest act on the focused story.
import { useEffect } from "react";
import { recordEngagement } from "../lib/affinity";
import { noteRead } from "../lib/readList";
import { IS_PRIVATE } from "../lib/session";
import type { Hub } from "./context";
import { href, navigate, replaceStory } from "./route";

export function useKeys(hub: Hub) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const at = document.activeElement as HTMLElement | null;
      if (e.metaKey || e.ctrlKey || e.altKey || at?.matches("input, textarea, select")) return;
      // A story beside its list: j and k move through the list, and going
      // elsewhere takes the story's place in history.
      const beside = !!document.querySelector(".shell.split");
      const go = (screen: string, arg?: string) =>
        (beside ? replaceStory(href(screen, arg)) : navigate(screen, arg));
      if (e.key === "/") {
        e.preventDefault();
        go("search");
        return;
      }
      if (e.key === "n") {
        document.querySelector<HTMLButtonElement>(".next-bar .next")?.click();
        return;
      }
      const scope = (beside ? document.querySelector("main") : document.querySelector(".story-page")) ?? document;
      if (e.key === "j" || e.key === "k") {
        e.preventDefault();
        const rows = [...scope.querySelectorAll<HTMLElement>("[data-article-id]")];
        let i = rows.indexOf(at as HTMLElement);
        // From the story, the next row is counted from the story's own.
        if (i < 0 && beside) i = rows.findIndex((row) => row.getAttribute("aria-current") === "true");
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
        if (IS_PRIVATE) noteRead(article);
        window.open(article.url, "_blank", "noopener,noreferrer");
      } else if (e.key === "s") hub.toggleSave(article.id);
      else if (e.key === "r") hub.toggleRead(article.id);
      else if (e.key === "d") go("story", article.id);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [hub]);
}
