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
  if (screen === "traders") return "w-table";
  return LISTS.has(screen) || (screen === "following" && arg) ? "w-list" : "";
}
