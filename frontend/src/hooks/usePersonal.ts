import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import { liveTaps, replay, type Personal } from "../lib/personal";
import { IS_PRIVATE } from "../lib/session";
import { onTapsChanged, unpulledTaps } from "../lib/taps";

/** Renders again after each tap on this phone. */
export function useTapCount(): number {
  const [taps, setTaps] = useState(0);
  useEffect(() => onTapsChanged(() => setTaps((n) => n + 1)), []);
  return taps;
}

/** What has been tapped on one story since the PC last pulled, undone taps left out. */
export function useStoryTaps(articleId: string, pulledAt: string | null): string[] {
  useTapCount();
  return liveTaps(unpulledTaps(pulledAt)).filter((t) => t.article_id === articleId).map((t) => t.action);
}

/**
 * Private site: follows, mutes and weights, with this phone's taps that the PC
 * has not pulled applied on top, so a tap counts at once. Null elsewhere, and
 * when personal.json cannot be read.
 */
export function usePersonal(): Personal | null {
  const { data } = useQuery({
    queryKey: ["personal"],
    queryFn: api.personal,
    enabled: IS_PRIVATE,
    staleTime: Infinity,
  });
  const taps = useTapCount();
  return useMemo(
    () => (data ? replay(data, unpulledTaps(data.pulled_at)) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `taps` marks a new tap
    [data, taps],
  );
}
