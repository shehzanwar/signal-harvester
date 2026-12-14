"""Stored article vectors (see harvester/embed.py for how they are made and packed)."""
from __future__ import annotations

from typing import Any

from harvester.store.base import StoreBase, _now_utc


class EmbeddingsMixin(StoreBase):
    def save_embeddings(self, rows: list[tuple[str, str, int, bytes]]) -> None:
        """rows of (article_id, model, dim, vector blob). Replaces an older vector of the
        same article (a changed recipe re-embeds it)."""
        now = _now_utc()
        with self._conn() as con:
            con.executemany(
                "INSERT OR REPLACE INTO embeddings (article_id, model, dim, vector, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                [(aid, model, dim, blob, now) for aid, model, dim, blob in rows],
            )

    def get_embeddings(self, article_ids: list[str] | None = None, model: str | None = None) -> dict[str, bytes]:
        """article_id -> vector blob."""
        sql = "SELECT article_id, vector FROM embeddings"
        cond: list[str] = []
        params: list[Any] = []
        if model:
            cond.append("model = ?")
            params.append(model)
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        with self._conn() as con:
            rows = con.execute(sql, params).fetchall()
        out = {r["article_id"]: r["vector"] for r in rows}
        if article_ids is not None:
            wanted = set(article_ids)
            out = {k: v for k, v in out.items() if k in wanted}
        return out

    def count_embeddings(self, model: str | None = None) -> int:
        with self._conn() as con:
            if model:
                return con.execute("SELECT COUNT(*) FROM embeddings WHERE model = ?", (model,)).fetchone()[0]
            return con.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]

    def get_articles_to_embed(self, model: str, since: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """Enriched articles (newest first) with no vector for `model` yet. The fields
        embed.build_text reads: title, extracted_text, summary (feed), enrich_summary."""
        sql = (
            "SELECT a.id, a.feed_name, a.title, a.published_at, a.fetched_at, a.extracted_text, "
            "a.summary, e.summary AS enrich_summary "
            "FROM articles a JOIN enrichments e ON e.article_id = a.id "
            "LEFT JOIN embeddings v ON v.article_id = a.id AND v.model = ? "
            "WHERE a.status = 'enriched' AND v.article_id IS NULL"
        )
        params: list[Any] = [model]
        if since:
            sql += " AND a.fetched_at >= ?"
            params.append(since)
        sql += " ORDER BY a.fetched_at DESC"
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        with self._conn() as con:
            return [dict(r) for r in con.execute(sql, params).fetchall()]
