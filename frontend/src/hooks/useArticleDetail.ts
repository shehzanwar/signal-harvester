import { useQuery } from "@tanstack/react-query";
import { IS_STATIC_MODE, api } from "../api/client";
import type { Article } from "../types";

/**
 * A story's card with the fields loaded on open merged in: from that day's
 * detail file in the demo, or from the API in the private reader (which also
 * adds the library link and, for free articles, the text).
 */
export function useArticleDetail(card: Article | null): Article | null {
  const day = card?.fetched_at.slice(0, 10) ?? "";
  const id = card?.id ?? "";
  const { data } = useQuery({
    queryKey: IS_STATIC_MODE ? ["detail-day", day] : ["detail", id],
    queryFn: async () =>
      IS_STATIC_MODE ? api.detailDay(day) : { [id]: await api.detail(id) },
    enabled: !!card,
    staleTime: IS_STATIC_MODE ? Infinity : 60_000,
  });
  if (!card) return null;
  return { ...card, ...data?.[card.id] };
}
