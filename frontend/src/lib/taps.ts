// Private site only: feedback and follow taps. Each tap gets its id here and
// waits in localStorage until the server has it, so a tap made offline or after
// the login expired is sent later, and sending one twice stores it once.
import type { ReplayTap } from "./personal";
import { privateFetch } from "./session";

export type TapAction =
  | "more"
  | "less"
  | "mute_topic"
  | "mute_source"
  | "wrong_tier"
  | "follow"
  | "unfollow"
  | "unmute_topic"
  | "unmute_source"
  | "undo"
  | "save"
  | "unsave"
  | "follow_settings"
  | "follow_story"
  | "unfollow_story"
  | "show_trader"
  | "hide_trader"
  | "reset_trader";

interface Tap {
  id: string;
  article_id: string | null;
  action: TapAction;
  value: string | null;
  created_at: string;
  /** The tapped story, kept on the phone only: it is not sent. */
  story?: ReplayTap["story"];
}

/** A tap the server has, with when it got there. */
type SentTap = Tap & { sent_at: string };

const QUEUE_KEY = "signal-tap-queue";
const SENT_KEY = "signal-sent-taps";
// Enough for a week of taps and the one-off upload of an old phone's saves.
const SENT_KEPT = 1000;
const EARLIER_KEY = "signal-phone-sent";
// Dated before any real tap, so what a phone already held never overrides one.
const EARLIER = "1970-01-01T00:00:00.000Z";
const FOLLOW_KEY = "signal-follows";
const CHANGED = "signal:taps";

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

const changed = () => window.dispatchEvent(new Event(CHANGED));

export function onTapsChanged(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}

/**
 * Taps the export does not have yet: those still waiting to be sent, and those
 * sent after the PC last pulled.
 */
export function unpulledTaps(pulledAt: string | null): ReplayTap[] {
  const since = pulledAt ? Date.parse(pulledAt) : 0;
  return [
    ...read<SentTap[]>(SENT_KEY, []).filter((t) => Date.parse(t.sent_at) > since),
    ...read<Tap[]>(QUEUE_KEY, []),
  ];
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
        body: JSON.stringify({ ...tap, story: undefined }),
      });
      // 400 means the server will never take it; anything else is retried later.
      if (!res.ok && res.status !== 400) return;
      if (res.ok) {
        const sent = { ...tap, sent_at: new Date().toISOString() };
        write(SENT_KEY, [...read<SentTap[]>(SENT_KEY, []), sent].slice(-SENT_KEPT));
      }
      write(QUEUE_KEY, read<Tap[]>(QUEUE_KEY, []).filter((t) => t.id !== tap.id));
    }
  } catch {
    /* offline or signed out: the queue is kept */
  } finally {
    sending = false;
  }
}

function queue(taps: Tap[]): void {
  write(QUEUE_KEY, [...read<Tap[]>(QUEUE_KEY, []), ...taps]);
  changed();
  void flushTaps();
}

/** Returns the tap's id, which is what an undo names. */
export function sendTap(
  action: TapAction,
  articleId: string | null,
  value: string | null = null,
  article?: { title: string; feed_name: string; tags: string[] },
): string {
  const tap: Tap = {
    id: crypto.randomUUID(),
    article_id: articleId,
    action,
    // Settings are JSON, which a cut would break; the server takes up to 600.
    value: (action === "follow_settings" || action === "follow_story" ? value : value?.slice(0, 200)) ?? null,
    created_at: new Date().toISOString(),
    story: article && { title: article.title, source: article.feed_name, tags: article.tags },
  };
  queue([tap]);
  return tap.id;
}

export const undoTaps = (...ids: string[]): void => {
  for (const id of ids) sendTap("undo", null, id);
};

/**
 * Once per phone: send what it saved and muted before the PC kept either, so the
 * PC keeps those stories and another phone gets them back.
 */
export function sendEarlier(): void {
  if (read<boolean>(EARLIER_KEY, false)) return;
  const tap = (action: TapAction, article_id: string | null, value: string | null): Tap => ({
    id: crypto.randomUUID(), article_id, action, value, created_at: EARLIER,
  });
  const saved = read<unknown>("signal-saved", []);
  const prefs = read<{ mutedTags?: unknown }>("signal-prefs", {});
  const strings = (v: unknown) => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);
  const taps = [
    ...strings(saved).map((id) => tap("save", id, null)),
    ...strings(prefs.mutedTags).map((tag) => tap("mute_topic", null, tag.slice(0, 200))),
  ];
  write(EARLIER_KEY, true);
  if (taps.length) queue(taps);
}

export const followedLabels = (): string[] => read<string[]>(FOLLOW_KEY, []);

/** This phone's own list of tapped names, for when the owner's data is missing. */
export function noteFollow(label: string, following: boolean): string[] {
  const current = followedLabels().filter((l) => l !== label);
  const next = following ? [...current, label] : current;
  write(FOLLOW_KEY, next);
  return next;
}
