"""Tests for the prompt v17 code changes: the title pre-filter, the T1 cutback ranking,
and the model_tier / tier_change_reason columns. No server needed."""
from __future__ import annotations

import json
import sqlite3

import pytest

from harvester.stages.enrich import _is_title_noise
from harvester.stages.finalize import tier_distribution
from harvester.stages.social import _apply_t1_budget, t1_rank_key
from harvester.store.db import Database
from tests.test_t2_gate import _QUOTE, _enrich, _first_pass

# -- pre-filter ---------------------------------------------------------------


@pytest.mark.parametrize("title", [
    "Live updates: explosion reported in capital",
    "LIVE BLOG: ceasefire talks resume",
    "Live blog: markets plunge as tariffs land",
])
def test_live_update_and_live_blog_reach_the_model(title):
    assert not _is_title_noise(title)


@pytest.mark.parametrize("title", [
    "Predicted lineup for Saturday",
    "Predicted lineups: Chelsea vs Arsenal",
    "Starting lineups confirmed",
    "Tee times for round two",
    "Tee time announced",
    "Live score: Spurs 1-0 Leeds",
    "Live scores from the weekend",
    "How to watch the final",
    "Watch live: the launch event",
    "Kick-off times for the weekend",
    "Kick off time and TV channel",
    "Fantasy picks for week 9",
    "Fantasy lineups for week 9",
])
def test_remaining_patterns_still_filter_and_match_plurals(title):
    assert _is_title_noise(title)


# -- T1 cutback ranking ---------------------------------------------------------


def _art(aid, outlets=1, social=0, published="2026-12-13T05:00:00+00:00"):
    return {"id": aid, "tier": "T1", "feed_name": f"f{aid}", "cluster_id": aid,
            "cluster_size": outlets, "social_score": social, "published_at": published}


def _ranked(arts):
    return [a["id"] for a in sorted(arts, key=t1_rank_key)]


def test_rank_formula_weights_outlets_over_social():
    import math
    a = _art("a", outlets=3, social=0)
    assert -t1_rank_key(a)[0] == pytest.approx(2 * math.log1p(3))
    b = _art("b", outlets=1, social=100)
    assert -t1_rank_key(b)[0] == pytest.approx(2 * math.log1p(1) + 0.5 * math.log1p(100))


def test_story_with_no_social_score_still_ranks_by_outlets():
    # Old formula: outlets * log1p(0) = 0 for every story with no social score.
    assert _ranked([_art("one", outlets=1), _art("four", outlets=4)]) == ["four", "one"]


def test_ties_go_to_more_outlets_then_earliest_published():
    import math
    # Same score and outlets: the earlier publish time wins. The key is (score, outlets, published).
    early = _art("early", outlets=2, social=5, published="2026-12-13T01:00:00+00:00")
    late = _art("late", outlets=2, social=5, published="2026-12-13T04:00:00+00:00")
    assert _ranked([late, early]) == ["early", "late"]
    key = t1_rank_key(early)
    assert key == (-(2 * math.log1p(2) + 0.5 * math.log1p(5)), -2, "2026-12-13T01:00:00+00:00")
    # A missing publish time loses the tie.
    undated = _art("undated", outlets=2, social=5, published=None)
    assert _ranked([undated, late]) == ["late", "undated"]


def test_negative_or_missing_social_does_not_break_ranking():
    a = _art("a", outlets=2, social=None)
    b = _art("b", outlets=2, social=-5)
    assert t1_rank_key(a)[0] == t1_rank_key(b)[0]


def _db_with(tmp_path, tiers: dict[str, str]) -> Database:
    db = Database(tmp_path / "t.db")
    db.init_schema()
    for aid, tier in tiers.items():
        with db._conn() as con:
            con.execute(
                "INSERT INTO articles (id, feed_name, url, title, fetched_at, status)"
                " VALUES (?, 'F', ?, ?, '2026-12-13', 'enriched')",
                (aid, f"https://x.test/{aid}", f"Title {aid}"),
            )
        db.save_enrichment(aid, {
            "summary": "s", "tier": tier, "tier_rationale": "r", "tags": [],
            "_model": "m", "_prompt_version": "v17",
        })
    return db


def _row(db, aid):
    with db._conn() as con:
        return dict(con.execute(
            "SELECT tier, model_tier, tier_change_reason, demoted_from_t1 FROM enrichments WHERE article_id=?",
            (aid,)).fetchone())


def test_cutback_keeps_best_and_records_model_tier(tmp_path):
    ids = ["a", "b1", "b2", "b3", "c1", "c2"]
    db = _db_with(tmp_path, {i: "T1" for i in ids})
    cluster = {"a": "A", "b1": "B", "b2": "B", "b3": "B", "c1": "C", "c2": "C"}
    arts = [{**_art(i), "cluster_id": cluster[i]} for i in ids]
    # Outlets are counted per cluster among today's T1s: B has 3, C has 2, A has 1.
    demoted = _apply_t1_budget(db, arts, cap=3)
    assert demoted == 3
    for aid in ("b1", "b2", "b3"):
        assert _row(db, aid) == {"tier": "T1", "model_tier": "T1", "tier_change_reason": None, "demoted_from_t1": 0}
    for aid in ("a", "c1", "c2"):
        assert _row(db, aid) == {"tier": "T2", "model_tier": "T1", "tier_change_reason": "daily_cap", "demoted_from_t1": 1}
    assert {a["id"]: a["tier"] for a in arts} == {
        "a": "T2", "b1": "T1", "b2": "T1", "b3": "T1", "c1": "T2", "c2": "T2"}


# -- columns ----------------------------------------------------------------------


def test_save_enrichment_defaults_model_tier_to_tier(tmp_path):
    db = _db_with(tmp_path, {"a": "T2"})
    assert _row(db, "a") == {"tier": "T2", "model_tier": "T2", "tier_change_reason": None, "demoted_from_t1": 0}


def test_save_enrichment_stores_given_model_tier_and_reason(tmp_path):
    db = _db_with(tmp_path, {})
    with db._conn() as con:
        con.execute("INSERT INTO articles (id, feed_name, url, title, fetched_at) VALUES ('z','F','u','t','d')")
    db.save_enrichment("z", {"summary": "s", "tier": "T3", "model_tier": "T2", "tier_change_reason": "second_pass",
                             "tags": [], "_model": "m"})
    assert _row(db, "z")["model_tier"] == "T2"
    assert _row(db, "z")["tier_change_reason"] == "second_pass"


def test_old_database_gets_columns_and_backfill(tmp_path):
    path = tmp_path / "old.db"
    db = Database(path)
    db.init_schema()
    # Make it look like a v16 database: no new columns, rows with tiers.
    con = sqlite3.connect(str(path))
    con.execute("INSERT INTO articles (id, feed_name, url, title, fetched_at) VALUES ('a','F','u','t','d')")
    con.execute("INSERT INTO articles (id, feed_name, url, title, fetched_at) VALUES ('b','F','u2','t2','d')")
    for aid, tier in (("a", "T2"), ("b", "NOISE")):
        con.execute(
            "INSERT INTO enrichments (article_id, summary, tier, sentiment_label, sentiment_score, tags,"
            " model, prompt_version, enriched_at) VALUES (?, 's', ?, 'neutral', 0, '[]', 'm', 'v16', 'd')",
            (aid, tier))
    con.execute("ALTER TABLE enrichments DROP COLUMN model_tier")
    con.execute("ALTER TABLE enrichments DROP COLUMN tier_change_reason")
    con.commit()
    con.close()

    Database(path).init_schema()
    Database(path).init_schema()  # idempotent
    assert _row(Database(path), "a") == {"tier": "T2", "model_tier": "T2", "tier_change_reason": None, "demoted_from_t1": 0}
    assert _row(Database(path), "b")["model_tier"] == "NOISE"


def test_get_enriched_articles_exposes_model_tier(tmp_path):
    db = _db_with(tmp_path, {"a": "T2"})
    with db._conn() as con:
        con.execute("UPDATE articles SET published_at = datetime('now')")
    rows = db.get_enriched_articles()
    assert rows and rows[0]["model_tier"] == "T2" and rows[0]["tier_change_reason"] is None


# -- second pass keeps the model's tier ---------------------------------------------


def test_second_pass_demotion_keeps_model_tier(monkeypatch):
    replies = [_first_pass("T2"), json.dumps({"criterion": "none", "evidence_quote": "", "figures": {}})]
    result, _ = _enrich(monkeypatch, replies)
    assert result["tier"] == "T3"
    assert result["model_tier"] == "T2"
    assert result["tier_change_reason"] == "second_pass"


def test_kept_t2_has_no_change_reason(monkeypatch):
    replies = [_first_pass("T2"), json.dumps({
        "criterion": "breach_or_health_data", "evidence_quote": _QUOTE,
        "figures": {"event_kind": "breach", "amount": 14000000}})]
    result, _ = _enrich(monkeypatch, replies)
    assert result["tier"] == "T2" and result["model_tier"] == "T2" and result["tier_change_reason"] is None


def test_non_t2_first_pass_sets_model_tier(monkeypatch):
    result, _ = _enrich(monkeypatch, [_first_pass("T3")])
    assert result["model_tier"] == "T3" and result["tier_change_reason"] is None


# -- distribution ------------------------------------------------------------------------


def test_tier_distribution_text():
    assert tier_distribution(["T1", "T2", "T2", "T3"]) == "T1 1 (25%) | T2 2 (50%) | T3 1 (25%) | NOISE 0 (0%)"
    assert tier_distribution([]) == "no stories"
