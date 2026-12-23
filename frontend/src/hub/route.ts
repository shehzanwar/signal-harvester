// Addresses are kept after "#", so the same build works on GitHub Pages and
// behind the login, and the phone's back gesture closes a story instead of
// leaving the app.
import { useCallback, useEffect, useRef, useState } from "react";
import { listOrder } from "../lib/reading.ts";

export interface Route {
  screen: string;
  arg: string;
}

const parse = (hash: string): Route => {
  const [, screen = "", arg = ""] = hash.split("/");
  return { screen: screen || "home", arg: decodeURIComponent(arg) };
};

export const href = (screen: string, arg?: string): string =>
  screen === "home" ? "#/" : `#/${screen}${arg ? `/${encodeURIComponent(arg)}` : ""}`;

// A match opens from Home and from This week; its back link returns to that one.
let matchList: "home" | "week" = "home";
export const openedMatchFrom = (list: "home" | "week"): void => { matchList = list; };
export const matchListScreen = (): "home" | "week" => matchList;

export const navigate = (screen: string, arg?: string): void => {
  location.hash = href(screen, arg);
};

/** The stories of the list a story was opened from, which Next walks through. */
export interface StoryList {
  ids: string[];
  /** Today ends with "You're caught up". */
  today: boolean;
}

/** The next story takes this one's place in history, so back still returns to the list. */
export const nextStory = (id: string): void => location.replace(href("story", id));

// The story links of a list, and a muted story folded to one line.
const ROWS = "main .item[data-article-id], main .folded[data-article-id], main .days a[href^='#/story/']";

const onScreen = (): string[] =>
  listOrder([...document.querySelectorAll<HTMLElement>(ROWS)].map((el) => ({
    id: el.dataset.articleId ?? parse(el.getAttribute("href") ?? "").arg,
    folded: el.classList.contains("folded"),
    extra: !!el.closest(".after"),
  })));

/** Back on the list after Next: the last story read is brought into view. */
function showRow(id: string) {
  const row = [...document.querySelectorAll<HTMLElement>(ROWS)].find((el) =>
    (el.dataset.articleId ?? parse(el.getAttribute("href") ?? "").arg) === id && !el.closest(".after"));
  if (!row) return;
  row.focus({ preventScroll: true });
  const { top, bottom } = row.getBoundingClientRect();
  // Clear of the section tabs above and the bar below.
  if (top < 100 || bottom > window.innerHeight - 80) row.scrollIntoView({ block: "center" });
}

/**
 * `page` is the screen underneath; `story` is the id of the open story, which
 * lies over it so the list keeps its place.
 */
export function useRoute(): { page: Route; story: string | null; list: StoryList | null; closeStory: () => void } {
  const [route, setRoute] = useState(() => parse(location.hash));
  const page = useRef<Route>(route.screen === "story" ? { screen: "home", arg: "" } : route);
  // Whether the app itself opened the story, so back is safe to use to close it.
  const opened = useRef(false);
  const places = useRef(new Map<string, number>());
  const [list, setList] = useState<StoryList | null>(null);

  useEffect(() => {
    let previous = location.hash;
    // The list's address and the story first opened from it.
    let origin = { hash: "", id: "" };
    const onChange = () => {
      const next = parse(location.hash);
      const from = parse(previous);
      if (next.screen === "story") {
        if (from.screen !== "story") {
          opened.current = true;
          // The list is still on screen under the story that is about to show.
          const ids = onScreen();
          origin = { hash: previous || "#/", id: next.arg };
          setList(ids.includes(next.arg) ? { ids, today: from.screen === "home" } : null);
        }
      } else if (from.screen === "story") {
        const back = (location.hash || "#/") === origin.hash && from.arg !== origin.id;
        // Twice: after the story has gone and focus has been handed back.
        if (back) requestAnimationFrame(() => requestAnimationFrame(() => showRow(from.arg)));
        setList(null);
      } else {
        places.current.set(previous || "#/", window.scrollY);
        const top = places.current.get(location.hash || "#/") ?? 0;
        requestAnimationFrame(() => window.scrollTo(0, top));
      }
      if (next.screen !== "story") page.current = next;
      previous = location.hash;
      setRoute(next);
    };
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);

  const closeStory = useCallback(() => {
    if (opened.current) {
      opened.current = false;
      history.back();
    } else {
      location.replace(href(page.current.screen, page.current.arg));
    }
  }, []);

  return {
    page: route.screen === "story" ? page.current : route,
    story: route.screen === "story" ? route.arg : null,
    list,
    closeStory,
  };
}
