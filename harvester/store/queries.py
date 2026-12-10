from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

from harvester.social import ACTIVE_SOURCES
from harvester.store.base import StoreBase

log = logging.getLogger(__name__)

# SQL literal list of social sources still written by the pipeline; rows from removed
# sources (twitter/youtube/bluesky) may linger until pruned and must not be shown.
_ACTIVE_SOURCES_SQL = "(" + ",".join(f"'{src}'" for src in ACTIVE_SOURCES) + ")"


class QueriesMixin(StoreBase):
    """Read queries that return enriched articles for the dashboard, export and API."""

    def get_enriched_articles(
        self,
        today_only: bool = False,
        tier: str | None = None,
        since: str | None = None,
    ) -> list[dict[str, Any]]:
        conditions = ["a.status = 'enriched'"]
        params: list[Any] = []
        if today_only:
            today = datetime.now(UTC).strftime("%Y-%m-%d")
            conditions.append("a.fetched_at >= ?")
            params.append(today)
        if since:
            conditions.append("a.fetched_at >= ?")
            params.append(since)
        if tier:
            conditions.append("e.tier = ?")
            params.append(tier.upper())
        where = " AND ".join(conditions)
        with self._conn() as con:
            rows = con.execute(
                f"""SELECT a.*, e.summary AS enrich_summary, e.tier, e.tier_rationale,
                           e.sentiment_label, e.sentiment_score, e.sentiment_rationale,
                           e.predicted_reaction_label, e.predicted_reaction_score,
                           e.predicted_reaction_rationale,
                           e.tags, e.entities, e.niches, e.demoted_from_t1, e.taste_match, e.model, e.enriched_at, e.latency_ms, e.prompt_version
                    FROM articles a
                    JOIN enrichments e ON a.id = e.article_id
                    WHERE {where}
                    ORDER BY
                        CASE e.tier WHEN 'T1' THEN 1 WHEN 'T2' THEN 2
                                    WHEN 'T3' THEN 3 ELSE 4 END,
                        a.published_at DESC""",
                params,
            ).fetchall()
            results = []
            by_id: dict[str, dict[str, Any]] = {}
            for r in rows:
                d = dict(r)
                d["tags"] = json.loads(d["tags"]) if d.get("tags") else []
                d["entities"] = json.loads(d["entities"]) if d.get("entities") else []
                d["niches"] = json.loads(d["niches"]) if d.get("niches") else []
                d["demoted_from_t1"] = bool(d.get("demoted_from_t1"))
                d["taste_match"] = json.loads(d["taste_match"]) if d.get("taste_match") else None
                d["social"] = []
                d["social_score"] = 0
                results.append(d)
                by_id[d["id"]] = d

            # Attach social signals from all sources (aggregate score per article).
            if by_id:
                for s in con.execute(
                    "SELECT article_id, source, score, comments, permalink FROM social_signals"
                    f" WHERE source IN {_ACTIVE_SOURCES_SQL}"
                ).fetchall():
                    art = by_id.get(s["article_id"])
                    if art is None:
                        continue
                    art["social"].append({
                        "source": s["source"],
                        "score": s["score"] or 0,
                        "comments": s["comments"] or 0,
                        "permalink": s["permalink"],
                    })
                    art["social_score"] += s["score"] or 0
        return results

    def get_article_detail(self, article_id: str) -> dict[str, Any] | None:
        """One enriched article with its extracted text, for the private reader."""
        with self._conn() as con:
            row = con.execute(
                """SELECT a.id, a.feed_name, a.url, a.extracted_text,
                          e.tier_rationale, e.sentiment_rationale,
                          e.predicted_reaction_rationale, e.entities, e.enriched_at
                   FROM articles a
                   JOIN enrichments e ON a.id = e.article_id
                   WHERE a.id = ? AND a.status = 'enriched'""",
                (article_id,),
            ).fetchone()
        if row is None:
            return None
        detail = dict(row)
        detail["entities"] = json.loads(detail["entities"]) if detail.get("entities") else []
        return detail

    def get_articles_page(
        self,
        *,
        search: str | None = None,
        tier: str | None = None,
        today_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[int, list[dict[str, Any]]]:
        """Paginated article listing with optional FTS5 search.

        Returns (total_matching, page_of_articles). Unlike get_enriched_articles,
        this applies LIMIT/OFFSET at the SQL level and scopes the social-signal
        query to only the returned rows. Used by the API; not used in the pipeline.
        """
        conditions = ["a.status = 'enriched'"]
        params: list[Any] = []

        if today_only:
            # The latest day with stories, not the clock's UTC date: after 5pm
            # Pacific the UTC date is already tomorrow and the list would be empty.
            conditions.append(
                "a.fetched_at >= (SELECT substr(MAX(fetched_at), 1, 10)"
                " FROM articles WHERE status = 'enriched')"
            )
        if tier:
            conditions.append("e.tier = ?")
            params.append(tier.upper())

        fts_params: list[str] = []
        if search:
            tokens = re.findall(r"\w+", search)
            if tokens:
                fts_query = " ".join(f"{t}*" for t in tokens)
                conditions.append(
                    "e.article_id IN (SELECT article_id FROM articles_fts WHERE articles_fts MATCH ?)"
                )
                fts_params.append(fts_query)

        where = " AND ".join(conditions)
        all_params = params + fts_params
        order = (
            "ORDER BY CASE e.tier WHEN 'T1' THEN 1 WHEN 'T2' THEN 2"
            "              WHEN 'T3' THEN 3 ELSE 4 END, a.published_at DESC"
        )

        with self._conn() as con:
            total: int = con.execute(
                f"""SELECT COUNT(*) FROM articles a
                    JOIN enrichments e ON a.id = e.article_id
                    WHERE {where}""",
                all_params,
            ).fetchone()[0]

            rows = con.execute(
                f"""SELECT a.*, e.summary AS enrich_summary, e.tier, e.tier_rationale,
                           e.sentiment_label, e.sentiment_score, e.sentiment_rationale,
                           e.predicted_reaction_label, e.predicted_reaction_score,
                           e.predicted_reaction_rationale,
                           e.tags, e.entities, e.niches, e.demoted_from_t1, e.taste_match, e.model, e.enriched_at, e.latency_ms, e.prompt_version
                    FROM articles a
                    JOIN enrichments e ON a.id = e.article_id
                    WHERE {where}
                    {order}
                    LIMIT ? OFFSET ?""",
                all_params + [limit, offset],
            ).fetchall()

            results: list[dict[str, Any]] = []
            by_id: dict[str, dict[str, Any]] = {}
            for r in rows:
                d = dict(r)
                d["tags"] = json.loads(d["tags"]) if d.get("tags") else []
                d["entities"] = json.loads(d["entities"]) if d.get("entities") else []
                d["niches"] = json.loads(d["niches"]) if d.get("niches") else []
                d["demoted_from_t1"] = bool(d.get("demoted_from_t1"))
                d["taste_match"] = json.loads(d["taste_match"]) if d.get("taste_match") else None
                d["social"] = []
                d["social_score"] = 0
                results.append(d)
                by_id[d["id"]] = d

            if by_id:
                placeholders = ",".join("?" * len(by_id))
                for s in con.execute(
                    f"SELECT article_id, source, score, comments, permalink"
                    f" FROM social_signals WHERE article_id IN ({placeholders})"
                    f" AND source IN {_ACTIVE_SOURCES_SQL}",
                    list(by_id.keys()),
                ).fetchall():
                    art = by_id.get(s["article_id"])
                    if art:
                        art["social"].append({
                            "source": s["source"],
                            "score": s["score"] or 0,
                            "comments": s["comments"] or 0,
                            "permalink": s["permalink"],
                        })
                        art["social_score"] += s["score"] or 0

        return total, results
