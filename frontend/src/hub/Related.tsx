// Private site: stories from other events that are close in meaning to the open one.
import { useQuery } from "@tanstack/react-query";
import type { MouseEvent } from "react";
import { api } from "../api/client";
import { at } from "../lib/home";
import type { Article } from "../types";
import { useHub } from "./context";
import { dayName } from "./format";
import { href, openRelated } from "./route";

export function RelatedStories({ id }: { id: string }) {
  const hub = useHub();
  const { data } = useQuery({ queryKey: ["related"], queryFn: api.related, staleTime: Infinity });
  // The phone's own grouping and mutes count too: they may be newer than the PC's.
  const seen = new Set([hub.storyOf(id)?.id ?? id]);
  const list: Article[] = [];
  for (const other of data?.stories[id] ?? []) {
    const article = hub.find(other);
    const event = hub.storyOf(other)?.id ?? other;
    if (!article || seen.has(event) || (article.tier !== "T1" && hub.muted(article))) continue;
    seen.add(event);
    list.push(article);
  }
  if (!list.length) return null;

  const open = (e: MouseEvent, to: string) => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    openRelated(to);
  };
  return (
    <>
      <h2>Related stories</h2>
      {list.sort((a, b) => at(b.published_at) - at(a.published_at)).map((a) => (
        <a key={a.id} className="alt related" href={href("story", a.id)} onClick={(e) => open(e, a.id)}>
          <span className="who">
            {a.feed_name}
            <span className="small">{dayName(a.published_at ?? a.fetched_at)}</span>
          </span>
          <span className="what">{a.title}</span>
        </a>
      ))}
    </>
  );
}
