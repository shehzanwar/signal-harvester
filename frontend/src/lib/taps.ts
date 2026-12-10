// Private site only: feedback and follow taps. Each tap gets its id here and
// waits in localStorage until the server has it, so a tap made offline or after
// the login expired is sent later, and sending one twice stores it once.
import { privateFetch } from "./session";

export type TapAction =
  | "more"
  | "less"
  | "mute_topic"
  | "mute_source"
  | "wrong_tier"
  | "follow"
  | "unfollow";

interface Tap {
  id: string;
  article_id: string | null;
  action: TapAction;
  value: string | null;
  created_at: string;
}

const QUEUE_KEY = "signal-tap-queue";
const FOLLOW_KEY = "signal-follows";

function read<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

function write(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage disabled */
  }
}

let sending = false;

export async function flushTaps(): Promise<void> {
  if (sending) return;
  sending = true;
  try {
    // Re-read each time: more taps can be queued while one is sending.
    let previous = "";
    for (;;) {
      const tap = read<Tap[]>(QUEUE_KEY, [])[0];
      // Same tap again means the queue could not be rewritten; stop.
      if (!tap || tap.id === previous) break;
      previous = tap.id;
      const res = await privateFetch("/api/taps", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(tap),
      });
      // 400 means the server will never take it; anything else is retried later.
      if (!res.ok && res.status !== 400) return;
      write(QUEUE_KEY, read<Tap[]>(QUEUE_KEY, []).filter((t) => t.id !== tap.id));
    }
  } catch {
    /* offline or signed out: the queue is kept */
  } finally {
    sending = false;
  }
}

export function sendTap(action: TapAction, articleId: string | null, value: string | null = null): void {
  const tap: Tap = {
    id: crypto.randomUUID(),
    article_id: articleId,
    action,
    value: value?.slice(0, 200) ?? null,
    created_at: new Date().toISOString(),
  };
  write(QUEUE_KEY, [...read<Tap[]>(QUEUE_KEY, []), tap]);
  void flushTaps();
}

export const followedLabels = (): string[] => read<string[]>(FOLLOW_KEY, []);

/** Follow or unfollow a name or tag. Returns the new list. */
export function toggleFollow(label: string, articleId: string): string[] {
  const current = followedLabels();
  const following = current.includes(label);
  const next = following ? current.filter((l) => l !== label) : [...current, label];
  write(FOLLOW_KEY, next);
  sendTap(following ? "unfollow" : "follow", articleId, label);
  return next;
}
