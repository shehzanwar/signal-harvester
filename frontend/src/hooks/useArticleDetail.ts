import { useQuery } from "@tanstack/react-query";
import { IS_STATIC_MODE, api } from "../api/client";
import type { Article } from "../types";

/**
 * A story's card with the fields loaded on open merged in, from that day's
 * detail file (on the private site, a month file for older days, and the text of
 * free articles). The local dashboard's cards already carry everything.
 */
export function useArticleDetail(card: Article | null): Article | null {
  const { data: meta } = useQuery({
    queryKey: ["meta"],
    queryFn: api.meta,
    enabled: IS_STATIC_MODE,
  });
  const day = card?.fetched_at.slice(0, 10) ?? "";
  const file = meta?.detail_days && !meta.detail_days.includes(day) ? day.slice(0, 7) : day;
  const { data } = useQuery({
    queryKey: ["detail", file],
    queryFn: () => api.detailFile(file),
    enabled: IS_STATIC_MODE && !!card && meta !== undefined,
    staleTime: Infinity,
  });
  if (!card) return null;
  return { ...card, ...data?.[card.id] };
}
