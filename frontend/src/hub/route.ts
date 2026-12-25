// Addresses are kept after "#", so the same build works on GitHub Pages and
// behind the login, and the phone's back gesture closes a story instead of
// leaving the app.
import { useCallback, useEffect, useRef, useState } from "react";
import { WIDE, listAfterPick } from "../lib/layout.ts";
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

// A related story opened from inside a story is a step of its own, so back returns
// to the story it was opened from. Its history entry says how many steps deep it is.
const depth = (): number => (history.state as { related?: number } | null)?.related ?? 0;

export function openRelated(id: string): void {
  history.pushState({ related: depth() + 1 }, "", href("story", id));
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

/**
 * Puts `to` in the open story's place in history. From a related story it first
 * steps back to the story opened from the list, so back still returns to the list.
 */
export function replaceStory(to: string): void {
  const steps = depth();
  if (!steps) return location.replace(to);
  window.addEventListener("popstate", () => setTimeout(() => location.replace(to)), { once: true });
  history.go(-steps);
}

/** The next story takes this one's place in history, so back still returns to the list. */
export const nextStory = (id: string): void => replaceStory(href("story", id));

// The story links of a list, and a muted story folded to one line.
const ROWS = "main .item[data-article-id], main .folded[data-article-id], main .days a[href^='#/story/']";

const rowId = (el: HTMLElement): string => el.dataset.articleId ?? parse(el.getAttribute("href") ?? "").arg;

const onScreen = (): string[] =>
  listOrder([...document.querySelectorAll<HTMLElement>(ROWS)].map((el) => ({
    id: rowId(el),
    folded: el.classList.contains("folded"),
    extra: !!el.closest(".after"),
  })));

/** How much of the screen the bars at the top cover. */
const covered = (): number => document.querySelector(".notices")?.clientHeight ?? 0;

/** Back on the list after Next: the last story read is brought into view. */
function showRow(id: string) {
  const row = [...document.querySelectorAll<HTMLElement>(ROWS)].find((el) => rowId(el) === id && !el.closest(".after"));
  if (!row) return;
  row.focus({ preventScroll: true });
  const { top, bottom } = row.getBoundingClientRect();
  // Clear of the section tabs above and the bar below.
  if (top < covered() + 100 || bottom > window.innerHeight - 80) row.scrollIntoView({ block: "center" });
}

// ── beside the list, on a wide screen ───────────────────────────────────────

const isWide = (): boolean => window.matchMedia(WIDE).matches;

/** A story's link in the list, one above Today's finish line first. */
function rowOf(id: string): HTMLElement | undefined {
  const rows = [...document.querySelectorAll<HTMLElement>(ROWS)].filter((el) => rowId(el) === id);
  return rows.find((el) => !el.closest(".after")) ?? rows[0];
}

const inView = (el: HTMLElement): boolean => {
  const { top, bottom } = el.getBoundingClientRect();
  return top >= covered() && bottom <= window.innerHeight;
};

/** After a story closes: its row has the focus, without the list moving. */
function focusRow(id: string, first: string) {
  const last = rowOf(id);
  ((last && inView(last) ? last : rowOf(first)) ?? last)?.focus({ preventScroll: true });
}

/**
 * The list has just narrowed, or widened under an open story: its row is put back
 * at the height it was clicked at, or else brought into view.
 */
export function keepInView(id: string, top: number | null) {
  const row = rowOf(id);
  const list = row?.closest("main");
  if (!row || !list) return;
  if (top !== null) list.scrollTop += row.getBoundingClientRect().top - top;
  const box = row.getBoundingClientRect();
  if (box.top < covered() + 100 || box.bottom > window.innerHeight - 20) row.scrollIntoView({ block: "center" });
}

/** Twice: after the story has gone and focus has been handed back. */
const later = (run: () => void) => requestAnimationFrame(() => requestAnimationFrame(run));

/**
 * `page` is the screen underneath; `story` is the id of the open story, which
 * lies over it so the list keeps its place.
 */
export function useRoute(): {
  page: Route;
  story: string | null;
  list: StoryList | null;
  closeStory: () => void;
  /** Another story picked from the list beside the open one. */
  openBeside: (id: string) => void;
  /** The height the open story was clicked at, if it was opened from this list. */
  openedAt: (id: string) => number | null;
} {
  const [route, setRoute] = useState(() => parse(location.hash));
  const page = useRef<Route>(route.screen === "story" ? { screen: "home", arg: "" } : route);
  // Whether the app itself opened the story, so back is safe to use to close it.
  const opened = useRef(false);
  const places = useRef(new Map<string, number>());
  const [list, setList] = useState<StoryList | null>(null);
  // The list's address, the story first opened from it, and where the list stood.
  const origin = useRef({ hash: "", id: "", y: 0, top: null as number | null, wide: false });

  useEffect(() => {
    let previous = location.hash;
    const onChange = () => {
      const next = parse(location.hash);
      const from = parse(previous);
      if (next.screen === "story") {
        if (from.screen !== "story") {
          opened.current = true;
          // The list is still on screen under the story that is about to show.
          const ids = onScreen();
          origin.current = {
            hash: previous || "#/", id: next.arg, y: window.scrollY, wide: isWide(),
            top: rowOf(next.arg)?.getBoundingClientRect().top ?? null,
          };
          setList(ids.includes(next.arg) ? { ids, today: from.screen === "home" } : null);
        }
      } else if (from.screen === "story") {
        const there = location.hash || "#/";
        const { hash, id, y, wide } = origin.current;
        const back = there === hash && from.arg !== id;
        if (!isWide()) {
          if (back) later(() => showRow(from.arg));
        } else if (there === (hash || href(page.current.screen, page.current.arg))) {
          // The list returns to where it was, however many stories were read.
          later(() => {
            if (hash && wide) window.scrollTo(0, y);
            else showRow(from.arg);
            focusRow(from.arg, id);
          });
        } else {
          // Left for another screen from beside the list.
          if (hash) places.current.set(hash, y);
          later(() => window.scrollTo(0, places.current.get(there) ?? 0));
        }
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
    if (depth()) {
      history.back();
    } else if (opened.current) {
      opened.current = false;
      history.back();
    } else {
      location.replace(href(page.current.screen, page.current.arg));
    }
  }, []);

  const openBeside = useCallback((id: string) => {
    const onPage = { ids: onScreen(), today: page.current.screen === "home" };
    setList((kept) => listAfterPick(kept, id, onPage));
    nextStory(id);
  }, []);

  const openedAt = useCallback((id: string) => (origin.current.id === id ? origin.current.top : null), []);

  return {
    openBeside,
    openedAt,
    page: route.screen === "story" ? page.current : route,
    story: route.screen === "story" ? route.arg : null,
    // Next walks the list the first story came from, not a related one's.
    list: depth() ? null : list,
    closeStory,
  };
}
