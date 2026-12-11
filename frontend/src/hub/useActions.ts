// Private site: everything that changes what the owner sees. Each is a tap with
// an Undo that cancels exactly that tap, so the phone and the PC end up where
// they were.
import { useMemo } from "react";
import { keepWeights, recordEngagement } from "../lib/affinity";
import { normalise } from "../lib/follows";
import type { Prefs } from "../lib/prefs";
import { noteFollow, sendTap, undoTaps } from "../lib/taps";
import type { Article, Tier } from "../types";

export interface Settings {
  also: string[];
  only: string[];
}

export interface Actions {
  tune: (a: Article, how: "more" | "less") => void;
  wrongTier: (a: Article, tier: Tier) => void;
  muteTopic: (a: Article, tag: string) => void;
  muteSource: (a: Article) => void;
  muteTag: (tag: string) => void;
  unmuteTag: (tag: string) => void;
  unmuteSource: (name: string) => void;
  follow: (name: string, article?: Article, settings?: Settings) => void;
  unfollow: (follow: { id: string; label: string }, article?: Article) => void;
  adjust: (follow: { id: string; label: string }, settings: Settings) => void;
}

const TIER_WORD: Record<Tier, string> = { T1: "Critical", T2: "Notable", T3: "Background", NOISE: "Noise" };
const plain = (tag: string) => tag.replace(/_/g, " ");

export function useActions(
  showToast: (message: string, undo: () => void) => void,
  updatePrefs: (updater: (p: Prefs) => Prefs) => void,
): Actions {
  return useMemo(() => {
    const done = (message: string, ids: string[], also?: () => void) =>
      showToast(message, () => {
        undoTaps(...ids);
        also?.();
      });

    // This phone's own muted tags, used when the owner's data can't be read.
    // Returns what puts them back.
    const keepTag = (tag: string, muted: boolean) => {
      let before: string[] = [];
      updatePrefs((p) => {
        before = p.mutedTags;
        const rest = p.mutedTags.filter((t) => normalise(t) !== normalise(tag));
        return { ...p, mutedTags: muted ? [...rest, tag.toLowerCase()] : rest };
      });
      return () => updatePrefs((p) => ({ ...p, mutedTags: before }));
    };

    return {
      tune: (a, how) =>
        done(how === "more" ? "More like this" : "Less like this", [sendTap(how, a.id, null, a)]),
      wrongTier: (a, tier) =>
        done(`Noted: should be ${TIER_WORD[tier]}`, [sendTap("wrong_tier", a.id, tier, a)]),
      muteTopic: (a, tag) => {
        const restore = keepWeights();
        // Only the chosen tag counts against it, not the story's others.
        recordEngagement({ ...a, tags: [tag] }, "mute");
        const back = keepTag(tag, true);
        done(`Muted ${plain(tag)}`, [sendTap("mute_topic", a.id, tag, a)], () => {
          back();
          restore();
        });
      },
      muteSource: (a) => done(`Muted ${a.feed_name}`, [sendTap("mute_source", a.id, a.feed_name, a)]),
      muteTag: (tag) => {
        const back = keepTag(tag, true);
        done(`Muted ${plain(tag)}`, [sendTap("mute_topic", null, tag)], back);
      },
      unmuteTag: (tag) => {
        const back = keepTag(tag, false);
        done(`Unmuted ${plain(tag)}`, [sendTap("unmute_topic", null, tag)], back);
      },
      unmuteSource: (name) => done(`Unmuted ${name}`, [sendTap("unmute_source", null, name)]),
      follow: (name, article, settings) => {
        const ids = [sendTap("follow", article?.id ?? null, name, article)];
        // Always sent, empty ones too: following again starts from no limits, not from
        // what an earlier follow of the same name was given.
        ids.push(sendTap("follow_settings", null, JSON.stringify({ name, also: settings?.also ?? [], only: settings?.only ?? [] })));
        noteFollow(name, true);
        done(`Following ${plain(name)}`, ids, () => noteFollow(name, false));
      },
      unfollow: (follow, article) => {
        noteFollow(follow.label, false);
        done(
          `Unfollowed ${plain(follow.label)}`,
          [sendTap("unfollow", article?.id ?? null, follow.id, article)],
          () => noteFollow(follow.label, true),
        );
      },
      adjust: (follow, settings) =>
        done(`Changed ${plain(follow.label)}`,
          [sendTap("follow_settings", null, JSON.stringify({ name: follow.id, ...settings }))]),
    };
  }, [showToast, updatePrefs]);
}
