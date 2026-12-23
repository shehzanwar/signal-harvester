// The desktop layout's rules, kept apart from the screens so they can be tested
// (test/layout.test.ts). Under 1200 px nothing here changes what the phone does.

/** From this width the page has columns, and a story opens beside its list. */
export const WIDE = "(min-width: 1200px)";

export type TodayBlock = "must" | "teams" | "forYou" | "end" | "after";

/**
 * Where Today's blocks stand. Next walks through stories in page order, so the
 * phone keeps its one column and the wide page goes down the main column first,
 * then the right one.
 */
export function todayColumns(wide: boolean): TodayBlock[][] {
  return wide
    ? [["must", "forYou", "end"], ["teams", "after"]]
    : [["must", "teams", "forYou", "end", "after"]];
}

const LISTS = new Set([
  "s", "foryou", "saved", "search", "all", "briefing", "week", "list", "blindspots", "catchup", "onthisday",
]);

/** How wide a screen's column may be on a computer. Settings and forms keep the usual one. */
export function widthClass({ screen, arg }: { screen: string; arg: string }): string {
  if (screen === "home") return "w-front";
  if (screen === "traders" || (screen === "sources" && !arg)) return "w-table";
  return LISTS.has(screen) || ((screen === "following" || screen === "rising") && arg) ? "w-list" : "";
}

/**
 * What a click on a link does while a story stands beside its list. From the
 * list or the menu it takes the story's place in history ("swap" to another
 * story, "leave" for another screen), so one step back still returns to where
 * the first story was opened. A link inside the story, a new tab and anything
 * off this site are left to the browser.
 */
export function linkMove(click: {
  split: boolean; inStory: boolean; href: string; button: number; modified: boolean; handled: boolean;
}): "native" | "swap" | "leave" {
  const { split, inStory, href, button, modified, handled } = click;
  if (!split || inStory || handled || modified || button !== 0 || !href.startsWith("#/")) return "native";
  return href.startsWith("#/story/") ? "swap" : "leave";
}

/**
 * The list Next walks after another story is picked beside the open one. It is
 * kept, unless the pick wasn't in it (rows opened out since, or a new search):
 * then the list on the page takes over, if the pick is in that.
 */
export function listAfterPick<T extends { ids: string[] }>(kept: T | null, id: string, onPage: T): T | null {
  if (kept?.ids.includes(id)) return kept;
  return onPage.ids.includes(id) ? onPage : kept;
}
