"""Selection tests for backfill targeting (prompt-version / stale filters)."""
from __future__ import annotations

import sqlite3

import pytest

from harvester.config import ProfileConfig
from harvester.pipeline import backfill
from harvester.store.db import Database


def _make_db(tmp_path):
    db = Database(tmp_path / "bf.db")
    db.init_schema()
    return db


def _insert(con, aid, version, day="2026-07-16"):
    ts = f"{day}T12:00:00+00:00"
    con.execute(
        """INSERT INTO articles (id, feed_name, url, title, fetched_at, status)
           VALUES (?, 'feed', ?, ?, ?, 'enriched')""",
        (aid, f"https://example.com/{aid}", f"title {aid}", ts),
    )
    con.execute(
        """INSERT INTO enrichments
           (article_id, summary, tier, sentiment_label, sentiment_score,
            tags, model, prompt_version, enriched_at)
           VALUES (?, 's', 'T3', 'neutral', 0.0, '[]', 'm', ?, ?)""",
        (aid, version, ts),
    )


def _seed(con):
    for i in range(3):
        _insert(con, f"v1_{i}", "v1")
    for i in range(2):
        _insert(con, f"v4_{i}", "v4")
    _insert(con, "pf_0", "pre-filter")
    con.commit()


def test_exclude_current_version_selects_all_stale(tmp_path):
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _seed(con)
    # "stale" relative to v4 = the 3 v1 rows + 1 pre-filter row.
    stale = db.get_articles_for_backfill(exclude_prompt_version="v4")
    ids = {a["id"] for a in stale}
    assert ids == {"v1_0", "v1_1", "v1_2", "pf_0"}


def test_stale_includes_orphans_from_an_interrupted_run(tmp_path):
    """An interrupted backfill leaves articles whose enrichment row was already
    deleted (status back to 'extracted'). --stale must still pick those up, or
    they are stranded with no enrichment at all."""
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _seed(con)
        # Simulate the interruption: reset one v1 article mid-flight.
        con.execute("DELETE FROM enrichments WHERE article_id='v1_0'")
        con.execute("UPDATE articles SET status='extracted' WHERE id='v1_0'")
        con.commit()

    stale = db.get_articles_for_backfill(exclude_prompt_version="v4")
    ids = {a["id"] for a in stale}
    assert "v1_0" in ids, "orphaned article was skipped — it would never be re-enriched"
    assert ids == {"v1_0", "v1_1", "v1_2", "pf_0"}


def test_exact_prompt_version_selects_only_that(tmp_path):
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _seed(con)
    v1 = db.get_articles_for_backfill(prompt_version="v1")
    assert {a["id"] for a in v1} == {"v1_0", "v1_1", "v1_2"}


def test_prompt_version_combines_with_date(tmp_path):
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _insert(con, "old_v1", "v1", day="2026-07-01")
        _insert(con, "new_v1", "v1", day="2026-07-16")
        con.commit()
    recent = db.get_articles_for_backfill(prompt_version="v1", from_date="2026-07-10")
    assert {a["id"] for a in recent} == {"new_v1"}


def _run_backfill(tmp_path, monkeypatch, enrich, **kwargs):
    cfg = ProfileConfig.model_validate({
        "profile": "bf",
        "feeds": [{"name": "feed", "url": "https://example.com/feed.xml"}],
        "watch_topics": ["security"],
        "sentiment_target": "a security team",
        "tiers": {"T1": "a", "T2": "b", "T3": "c"},
        "llm": {"backend": "llamacpp", "base_url": "http://localhost:11435/v1", "model": "m"},
        "output": {"root": str(tmp_path)},
    })
    monkeypatch.setattr("harvester.pipeline.EnrichmentClient.enrich", enrich)
    backfill(cfg, **kwargs)


def _rows(db):
    with sqlite3.connect(str(db._path)) as con:
        return {
            r[0]: r[1:] for r in con.execute(
                "SELECT a.id, a.status, e.summary, e.tier, e.prompt_version "
                "FROM articles a LEFT JOIN enrichments e ON e.article_id = a.id"
            )
        }


def _seed_texts(tmp_path):
    db = _make_db(tmp_path)
    with sqlite3.connect(str(db._path)) as con:
        _insert(con, "kept", "v1")
        _insert(con, "slimmed", "v1")
        con.execute("UPDATE articles SET extracted_text='body' WHERE id='kept'")
        con.commit()
    return db


def test_backfill_skips_stories_without_text(tmp_path, monkeypatch, capsys):
    db = _seed_texts(tmp_path)
    seen = []

    def enrich(self, art, cfg, taste_candidates=None):
        seen.append(art["id"])
        return {"summary": "new", "tier": "T2", "_prompt_version": "v9"}

    _run_backfill(tmp_path, monkeypatch, enrich)
    assert seen == ["kept"]
    assert _rows(db)["slimmed"] == ("enriched", "s", "T3", "v1")
    assert _rows(db)["kept"] == ("enriched", "new", "T2", "v9")
    assert "Skipping 1 of 2" in capsys.readouterr().out


def test_failed_backfill_keeps_the_old_result(tmp_path, monkeypatch):
    db = _seed_texts(tmp_path)

    def enrich(self, art, cfg, taste_candidates=None):
        raise RuntimeError("no server")

    _run_backfill(tmp_path, monkeypatch, enrich)
    assert _rows(db)["kept"] == ("enriched", "s", "T3", "v1")


def test_interrupted_backfill_keeps_old_results_and_resumes(tmp_path, monkeypatch):
    db = _seed_texts(tmp_path)

    def interrupt(self, art, cfg, taste_candidates=None):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _run_backfill(tmp_path, monkeypatch, interrupt, stale=True)
    assert _rows(db)["kept"] == ("enriched", "s", "T3", "v1")
    assert "kept" in {a["id"] for a in db.get_articles_for_backfill(exclude_prompt_version="v9")}
