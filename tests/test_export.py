"""Tests for the public demo's data export: layout, and what must never be in it."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from harvester.config import load_profile
from harvester.export import CARD_FIELDS, DETAIL_FIELDS, export_site
from harvester.store.db import Database

_PROFILE = Path(__file__).parent.parent / "configs" / "profiles" / "daily-briefing.yaml"
_NOW = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)
_SECRET = "FULL ARTICLE BODY"


def _add(db: Database, aid: str, days_ago: int, tier: str = "T2") -> None:
    when = (_NOW - timedelta(days=days_ago)).isoformat()
    with db._conn() as con:
        con.execute(
            "INSERT INTO articles (id, feed_name, url, title, published_at, fetched_at,"
            " extracted_text, summary, status) VALUES (?,?,?,?,?,?,?,?,'enriched')",
            (aid, "BBC World News", f"https://example.org/{aid}", f"Title {aid}", when, when,
             _SECRET, _SECRET),
        )
        con.execute(
            "INSERT INTO enrichments (article_id, summary, tier, tier_rationale, sentiment_label,"
            " sentiment_score, tags, model, prompt_version, raw_response, enriched_at, entities,"
            " taste_match) VALUES (?,?,?,?,'neutral',0.0,'[]','m','v1',?,?,?,?)",
            (aid, f"AI summary {aid}", tier, f"why {aid}", _SECRET, when, '["NATO"]',
             '{"title": "Private Film", "type": "movie", "status": "rated", "rating": 4.5,'
             ' "source": "letterboxd"}'),
        )


@pytest.fixture
def exported(tmp_path: Path) -> Path:
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    db = Database.from_config(cfg)
    db.init_schema()
    _add(db, "today", 0)
    _add(db, "midweek", 3)
    _add(db, "old", 45)
    _add(db, "memory", 30, tier="T1")
    out = tmp_path / "out"
    export_site(cfg, out_dir=str(out))
    return out / "data"


def _read(data: Path, name: str) -> dict:
    return json.loads((data / name).read_text(encoding="utf-8"))


def _ids(data: Path, name: str) -> set[str]:
    return {a["id"] for a in _read(data, name)["items"]}


def test_split_layout(exported: Path) -> None:
    assert _ids(exported, "index-today.json") == {"today"}
    assert _ids(exported, "index-7d.json") == {"today", "midweek"}
    assert _ids(exported, "memories.json") == {"memory"}
    meta = _read(exported, "meta.json")
    assert meta["total_articles"] == 4
    assert meta["archive"] == ["2026-11", "2026-10"]
    assert _ids(exported, "archive/2026-11.json") == {"memory"}
    assert _ids(exported, "archive/2026-10.json") == {"old"}
    detail = _read(exported, "detail/2026-12-10.json")["today"]
    assert detail["tier_rationale"] == "why today"
    assert detail["entities"] == ["NATO"]


def test_only_listed_fields_leave_the_machine(exported: Path) -> None:
    for path in exported.rglob("*.json"):
        text = path.read_text(encoding="utf-8")
        assert _SECRET not in text, path
        assert "Private Film" not in text, path
    for card in _read(exported, "index-7d.json")["items"]:
        assert set(card) <= set(CARD_FIELDS)
    for entry in _read(exported, "detail/2026-12-10.json").values():
        assert set(entry) <= set(DETAIL_FIELDS)
    assert "libraries" not in _read(exported, "profile.json")


def test_zero_sentiment_survives(exported: Path) -> None:
    # The UI calls Math.abs on it, so a neutral 0.0 must not be dropped as "empty".
    assert _read(exported, "index-today.json")["items"][0]["sentiment_score"] == 0.0


def test_stale_files_are_removed(exported: Path) -> None:
    stale = exported / "archive" / "1999-01.json"
    stale.write_text("{}", encoding="utf-8")
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(exported.parent.parent / "db")
    export_site(cfg, out_dir=str(exported.parent))
    assert not stale.exists()
