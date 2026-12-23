// An opened story marks itself read on Next, or when it is left after 10 seconds.
import { useEffect, useRef } from "react";
import { noteFinished } from "../lib/readLog";
import { marksRead } from "../lib/reading";
import { IS_PRIVATE } from "../lib/session";
import { useHub } from "./context";

export function useReadOnLeave(id: string | null): { next: () => void } {
  const hub = useHub();
  // Read on the private site is also noted in the log on this device.
  const readIt = (story: string) => {
    hub.markRead(story);
    const article = IS_PRIVATE ? hub.find(story) : undefined;
    if (article) noteFinished(article);
  };
  const mark = useRef(readIt);
  mark.current = readIt;
  const opening = useRef({ at: 0, off: false, done: false });
  const read = !!id && hub.readIds.has(id);
  const seen = useRef({ id, read });

  // One opening per story: it begins when the story shows and ends when it is left.
  useEffect(() => {
    if (!id) return;
    const current = { at: Date.now(), off: false, done: false };
    opening.current = current;
    return () => {
      if (!current.done && marksRead({ next: false, openMs: Date.now() - current.at, turnedOff: current.off })) mark.current(id);
    };
  }, [id]);

  // Read switched off while the story is open, by the button or an Undo, holds.
  useEffect(() => {
    if (seen.current.id === id && seen.current.read !== read) opening.current.off = !read;
    seen.current = { id, read };
  }, [id, read]);

  return {
    next: () => {
      const current = opening.current;
      if (id && marksRead({ next: true, openMs: Date.now() - current.at, turnedOff: current.off })) mark.current(id);
      current.done = true;
    },
  };
}
