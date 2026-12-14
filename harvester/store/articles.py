from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from harvester.store.base import StoreBase, _article_id, _now_utc

log = logging.getLogger(__name__)

# Maximum LLM retries across all pipeline runs before an article is abandoned
_MAX_ENRICH_RETRIES = 3


class ArticlesMixin(StoreBase):
    """Article lifecycle: insert, extract, enrich, retry, cluster, demote."""

    def insert_new_articles(self, articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Insert articles, silently skip duplicates. Return only the newly inserted ones."""
        new: list[dict[str, Any]] = []
        with self._conn() as con:
            for art in articles:
                art_id = _article_id(art["url"])
                try:
                    con.execute(
                        """INSERT INTO articles
                           (id, feed_name, url, guid, title, published_at, fetched_at, summary, status)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'fetched')""",
                        (
                            art_id,
                            art.get("feed_name", ""),
                            art["url"],
                            art.get("guid"),
                            art.get("title", "(no title)"),
                            art.get("published_at"),
                            art.get("fetched_at", _now_utc()),
                            art.get("summary"),
                        ),
                    )
                    new.append({**art, "id": art_id})
                except sqlite3.IntegrityError:
                    pass  # duplicate — skip silently
        return new

    def update_extracted(self, article_id: str, text: str) -> None:
        with self._conn() as con:
            con.execute(
                "UPDATE articles SET extracted_text=?, status='extracted' WHERE id=?",
                (text, article_id),
            )

    def mark_failed(self, article_id: str, status: str) -> None:
        with self._conn() as con:
            if status == "failed_llm":
                con.execute(
                    "UPDATE articles SET status=?, retry_count=COALESCE(retry_count, 0)+1 WHERE id=?",
                    (status, article_id),
                )
            else:
                con.execute("UPDATE articles SET status=? WHERE id=?", (status, article_id))

    def get_articles_for_enrichment(self) -> list[dict[str, Any]]:
        """Return articles ready to enrich: newly extracted + failed_llm below retry cap."""
        with self._conn() as con:
            rows = con.execute(
                f"""SELECT * FROM articles
                    WHERE status = 'extracted'
                       OR (status = 'failed_llm'
                           AND COALESCE(retry_count, 0) < {_MAX_ENRICH_RETRIES})
                    ORDER BY published_at DESC"""
            ).fetchall()
        return [dict(r) for r in rows]

    def save_enrichment(
        self,
        article_id: str,
        enrichment: dict[str, Any],
        *,
        latency_ms: int = 0,
    ) -> None:
        tone = enrichment.get("editorial_tone") or enrichment.get("sentiment") or {}
        reaction = enrichment.get("predicted_reaction") or {}
        with self._conn() as con:
            con.execute(
                """INSERT OR REPLACE INTO enrichments
                   (article_id, summary, tier, tier_rationale, sentiment_label, sentiment_score,
                    sentiment_rationale, predicted_reaction_label, predicted_reaction_score,
                    predicted_reaction_rationale, tags, entities, niches, taste_match, model, prompt_version, raw_response,
                    enriched_at, latency_ms, model_tier, tier_change_reason)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    article_id,
                    enrichment["summary"],
                    enrichment["tier"],
                    enrichment.get("tier_rationale", ""),
                    tone.get("label", "neutral"),
                    tone.get("score", 0.0),
                    tone.get("rationale", ""),
                    reaction.get("label"),
                    reaction.get("score"),
                    reaction.get("rationale"),
                    json.dumps(enrichment.get("tags", [])),
                    json.dumps(enrichment.get("entities", [])),
                    json.dumps(enrichment.get("niches", [])),
                    json.dumps(enrichment["taste_match"]) if enrichment.get("taste_match") else None,
                    enrichment.get("_model", ""),
                    enrichment.get("_prompt_version", "v1"),
                    enrichment.get("_raw_response"),
                    _now_utc(),
                    latency_ms,
                    enrichment.get("model_tier") or enrichment["tier"],
                    enrichment.get("tier_change_reason"),
                ),
            )
            con.execute("UPDATE articles SET status='enriched' WHERE id=?", (article_id,))

    def update_cluster_ids(self, cluster_map: dict[str, str]) -> None:
        """Write cluster_id for a batch of articles. cluster_map: {article_id: cluster_id}."""
        with self._conn() as con:
            con.executemany(
                "UPDATE articles SET cluster_id=? WHERE id=?",
                [(cid, aid) for aid, cid in cluster_map.items()],
            )

    def demote_from_t1(self, article_ids: list[str], new_tier: str = "T2") -> None:
        """Deterministic T1-budget enforcement (Part 3, Move 1 of the niches
        proposal): re-tier articles that lost the corroboration/social
        ranking once T1 exceeded the profile's daily cap. Sets
        demoted_from_t1 so the demotion is auditable/reversible-in-spirit
        even though the row now reads as an ordinary T2. model_tier keeps what the
        model chose."""
        if not article_ids:
            return
        with self._conn() as con:
            con.executemany(
                "UPDATE enrichments SET model_tier=COALESCE(model_tier, tier), tier=?, "
                "demoted_from_t1=1, tier_change_reason='daily_cap' WHERE article_id=?",
                [(new_tier, aid) for aid in article_ids],
            )

    def get_articles_for_backfill(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        status: str | None = None,
        prompt_version: str | None = None,
        exclude_prompt_version: str | None = None,
    ) -> list[dict[str, Any]]:
        """Select articles to re-enrich.

        prompt_version / exclude_prompt_version filter by the enrichment's
        version (join on enrichments) — e.g. exclude_prompt_version=current
        targets only "stale" rows left behind by an older prompt.
        """
        clauses: list[str] = []
        params: list[Any] = []
        if from_date:
            clauses.append("a.fetched_at >= ?")
            params.append(from_date)
        if to_date:
            clauses.append("a.fetched_at <= ?")
            params.append(to_date + "T23:59:59")
        if status:
            clauses.append("a.status = ?")
            params.append(status)
        else:
            clauses.append("a.status IN ('enriched', 'failed_llm', 'extracted')")

        join = ""
        if prompt_version is not None:
            join = "JOIN enrichments e ON e.article_id = a.id"
            clauses.append("e.prompt_version = ?")
            params.append(prompt_version)
        elif exclude_prompt_version is not None:
            # LEFT JOIN so stories with no enrichment row at all (failed, or
            # interrupted before a save) are picked up too.
            join = "LEFT JOIN enrichments e ON e.article_id = a.id"
            clauses.append("(e.prompt_version IS NULL OR e.prompt_version != ?)")
            params.append(exclude_prompt_version)

        where = " AND ".join(clauses) if clauses else "1=1"
        with self._conn() as con:
            rows = con.execute(
                f"SELECT a.*, EXISTS(SELECT 1 FROM enrichments x WHERE x.article_id = a.id) "
                f"AS has_enrichment FROM articles a {join} WHERE {where} ORDER BY a.fetched_at DESC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def reset_enrichment(self, article_id: str) -> None:
        with self._conn() as con:
            con.execute("DELETE FROM enrichments WHERE article_id=?", (article_id,))
            con.execute(
                "UPDATE articles SET status='extracted', retry_count=0, cluster_id=NULL WHERE id=?",
                (article_id,),
            )
