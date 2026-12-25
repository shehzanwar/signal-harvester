"""data/stories.json for the private site: each followed story's days (harvester/stories.py).

Only harvester/private_site.py calls this, so the public demo never has the file;
publish.py refuses a folder that holds one.
"""
from __future__ import annotations

import json
from pathlib import Path

from harvester.cluster import attach_cluster_metadata
from harvester.config import ProfileConfig
from harvester.export import decode_codes
from harvester.personal import load_state, profile_follows
from harvester.store.db import Database
from harvester.stories import STORE_NAME, update_store


def store_path(cfg: ProfileConfig) -> Path:
    return Path(cfg.output.root) / STORE_NAME


def write_stories(cfg: ProfileConfig, data: Path) -> None:
    db = Database.from_config(cfg)
    state = load_state(db, profile_follows(cfg.follows))
    path = store_path(cfg)
    if not state.stories and not state.dropped_stories and not path.exists():
        return
    articles = []
    if state.stories:
        articles = db.get_enriched_articles()
        attach_cluster_metadata(articles)
        categories = cfg.feed_category_map()
        for a in articles:
            a["category"] = categories.get(a.get("feed_name", ""), "general")
    items = update_store(path, list(state.stories.values()), state.dropped_stories, articles)
    if items:
        # Decoded here only: the kept file holds headlines as they came.
        body = {"stories": {
            ident: {"items": [{**i, "title": decode_codes(i["title"])} for i in found]}
            for ident, found in items.items()
        }}
        (data / "stories.json").write_text(
            json.dumps(body, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
