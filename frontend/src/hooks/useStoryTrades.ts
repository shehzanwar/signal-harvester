// Private site only: the trades the morning's export matched to stories.
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { IS_PRIVATE } from "../lib/session";
import type { StoryTradeBlock, StoryTradesFile } from "../lib/storyTrades";

export function useStoryTrades(id: string): { block?: StoryTradeBlock; file?: StoryTradesFile } {
  const { data } = useQuery({
    queryKey: ["story-trades"], queryFn: api.storyTrades, enabled: IS_PRIVATE, staleTime: Infinity,
  });
  return { block: data?.stories[id], file: data ?? undefined };
}
