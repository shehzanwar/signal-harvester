"""SQLite store. `Database` is assembled from per-area mixins (articles, queries, stats,
signals, feeds, runs, retention, schema); all share the connection handling in base.py."""
from __future__ import annotations

from pathlib import Path

from harvester.config import ProfileConfig
from harvester.store.articles import ArticlesMixin
from harvester.store.base import StoreBase, _article_id
from harvester.store.embeddings import EmbeddingsMixin
from harvester.store.feeds import FeedsMixin
from harvester.store.queries import QueriesMixin
from harvester.store.retention import RetentionMixin
from harvester.store.runs import RunsMixin
from harvester.store.schema import SchemaMixin
from harvester.store.signals import SignalsMixin
from harvester.store.stats import StatsMixin

__all__ = ["Database", "_article_id"]


class Database(
    SchemaMixin, ArticlesMixin, QueriesMixin, StatsMixin,
    SignalsMixin, FeedsMixin, RunsMixin, RetentionMixin, EmbeddingsMixin, StoreBase,
):
    @classmethod
    def from_config(cls, cfg: ProfileConfig) -> Database:
        root = Path(cfg.output.root)
        root.mkdir(parents=True, exist_ok=True)
        return cls(root / f"{cfg.profile}.db")
