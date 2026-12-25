import { useQuery } from "@tanstack/react-query";
import { IS_STATIC_MODE, api } from "../api/client";
import type { Article } from "../types";

/** The day, or on the private site the month, whose files hold a story. */
function useDetailFile(card: Article | null): string {
  const { data: meta } = useQuery({
    queryKey: ["meta"],
    queryFn: api.meta,
    enabled: IS_STATIC_MODE,
  });
  const day = card?.fetched_at.slice(0, 10) ?? "";
  return meta?.detail_days && !meta.detail_days.includes(day) ? day.slice(0, 7) : day;
}

/**
 * A story's card with the fields loaded on open merged in, from that day's
 * detail file (on the private site, a month file for older days). The local
 * dashboard's cards already carry everything.
 */
export function useArticleDetail(card: Article | null): Article | null {
  const { data: meta } = useQuery({
    queryKey: ["meta"],
    queryFn: api.meta,
    enabled: IS_STATIC_MODE,
  });
  const file = useDetailFile(card);
  const { data } = useQuery({
    queryKey: ["detail", file],
    queryFn: () => api.detailFile(file),
    enabled: IS_STATIC_MODE && !!card && !card.archived && meta !== undefined,
    staleTime: Infinity,
  });
  if (!card) return null;
  return { ...card, ...data?.[card.id] };
}

/**
 * The same, with the text of a free article, which follows from its own file.
 * An edition saved by an older version still has the text in the detail.
 * `textPending`: the text is on its way and can't be shown yet.
 */
export function useArticleWithText(card: Article | null): { article: Article | null; textPending: boolean } {
  const article = useArticleDetail(card);
  const wantsText = !!article?.words && !article.reader_text;
  const file = useDetailFile(card);
  const text = useQuery({
    queryKey: ["text", file],
    queryFn: () => api.textFile(file),
    enabled: IS_STATIC_MODE && wantsText,
    staleTime: Infinity,
    retry: 1,
  });
  const reader_text = article ? text.data?.[article.id]?.reader_text : undefined;
  return {
    article: article && wantsText && reader_text ? { ...article, reader_text } : article,
    textPending: wantsText && !reader_text && text.isFetching,
  };
}
