import type { Article } from "../types";

const clock = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit" });
const weekday = new Intl.DateTimeFormat("en-US", { weekday: "short" });
const date = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" });
const dated = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric" });
export const longDate = new Intl.DateTimeFormat("en-US", { weekday: "long", month: "long", day: "numeric" });

const dayOf = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

/** "Sep 12", with the year once it isn't this one. */
export function pastDay(iso?: string | null, now = new Date()): string {
  const then = iso ? new Date(iso) : null;
  if (!then || Number.isNaN(then.getTime())) return "";
  return (then.getFullYear() === now.getFullYear() ? date : dated).format(then);
}

/** "5:18 AM" today, "Wed 9:49 PM" this week, "Dec 4" before that. */
export function when(iso?: string | null, now = new Date()): string {
  const then = iso ? new Date(iso) : null;
  if (!then || Number.isNaN(then.getTime())) return "";
  const days = Math.round((dayOf(now) - dayOf(then)) / 86_400_000);
  if (days <= 0) return clock.format(then);
  return days < 7 ? `${weekday.format(then)} ${clock.format(then)}` : date.format(then);
}

/** The day alone: "Today", "Yesterday", then "Tue, Dec 16". */
export function dayName(iso?: string | null, now = new Date()): string {
  const then = iso ? new Date(iso) : null;
  if (!then || Number.isNaN(then.getTime())) return "";
  const days = Math.round((dayOf(now) - dayOf(then)) / 86_400_000);
  if (days <= 0) return "Today";
  return days === 1 ? "Yesterday" : `${weekday.format(then)}, ${date.format(then)}`;
}

/**
 * How long ago, for cards: "Just now", "24m ago", "3h ago", "Yesterday", "2d ago",
 * then the date after a week. Days count on the local calendar, so 11 PM
 * seen at 8 AM is Yesterday. The story page keeps the exact time (`when`).
 */
export function ago(iso?: string | null, now = new Date()): string {
  const then = iso ? new Date(iso) : null;
  if (!then || Number.isNaN(then.getTime())) return "";
  const ms = now.getTime() - then.getTime();
  if (ms < 60_000) return "Just now"; // also a clock a little ahead of ours
  const days = Math.round((dayOf(now) - dayOf(then)) / 86_400_000);
  if (days <= 0) {
    const minutes = Math.floor(ms / 60_000);
    return minutes < 60 ? `${minutes}m ago` : `${Math.floor(minutes / 60)}h ago`;
  }
  if (days === 1) return "Yesterday";
  return days < 7 ? `${days}d ago` : date.format(then);
}

/** The film mark, from the private site's diary and watchlist matches. */
export function filmMark(a: Article): string {
  const match = a.taste_match;
  if (!match) return "";
  if (match.status === "watchlist") return "On your watchlist";
  return match.rating != null ? `You rated this ${match.rating}` : "You watched this";
}
