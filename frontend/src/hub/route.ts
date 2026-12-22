// Addresses are kept after "#", so the same build works on GitHub Pages and
// behind the login, and the phone's back gesture closes a story instead of
// leaving the app.
import { useCallback, useEffect, useRef, useState } from "react";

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

/**
 * `page` is the screen underneath; `story` is the id of the open story, which
 * lies over it so the list keeps its place.
 */
export function useRoute(): { page: Route; story: string | null; closeStory: () => void } {
  const [route, setRoute] = useState(() => parse(location.hash));
  const page = useRef<Route>(route.screen === "story" ? { screen: "home", arg: "" } : route);
  // Whether the app itself opened the story, so back is safe to use to close it.
  const opened = useRef(false);
  const places = useRef(new Map<string, number>());

  useEffect(() => {
    let previous = location.hash;
    const onChange = () => {
      const next = parse(location.hash);
      const from = parse(previous);
      if (next.screen === "story") {
        if (from.screen !== "story") opened.current = true;
      } else if (from.screen !== "story") {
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
    closeStory,
  };
}
