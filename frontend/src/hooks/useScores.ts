// Private site only: the morning's fixtures, and scores since then. The server is
// asked when the app opens or comes back into focus, and every minute only while a
// followed team plays. It asks the official sources at most every 5 minutes, for
// live matches and for results missed while the app was closed.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import { anyOn, type ScoresFile, type Update } from "../lib/scores";
import { IS_PRIVATE } from "../lib/session";

export function useScores(): { file: ScoresFile | null; updates: Record<string, Update>; now: number } {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(timer);
  }, []);
  const { data: file = null } = useQuery({
    queryKey: ["scores"], queryFn: api.scores, enabled: IS_PRIVATE, staleTime: Infinity,
  });
  // Opening and focus are what catch up a missed result: no timer does.
  const { data: live } = useQuery({
    queryKey: ["live-scores", file?.generated_at],
    queryFn: api.liveScores,
    enabled: !!file,
    refetchInterval: (query) =>
      file && anyOn(file, query.state.data?.updates ?? {}, Date.now()) ? 60_000 : false,
    refetchOnWindowFocus: true,
    staleTime: 60_000,
  });
  return { file, updates: live?.updates ?? {}, now };
}
