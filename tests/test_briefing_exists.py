"""Tests for Database.has_briefing_today — what publish.cmd uses to skip a duplicate run."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from harvester.store.db import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    d.init_schema()
    return d


def _record(db: Database, finished: datetime, *, new: int, enriched: int, profile: str = "p") -> None:
    started = finished - timedelta(minutes=45)
    counts = {
        "fetched": 100, "new": new, "enriched": enriched, "failed": new - enriched,
        "failed_extract": 0, "failed_llm": 0, "noise_prefiltered": 0,
    }
    db.record_run(f"run-{started.timestamp()}", profile, started.isoformat(), finished.isoformat(), counts)


def test_no_runs_means_no_briefing(db):
    assert db.has_briefing_today("p") is False


def test_completed_run_today_counts(db):
    _record(db, datetime.now(UTC), new=300, enriched=290)
    assert db.has_briefing_today("p") is True


def test_run_from_a_previous_day_does_not_count(db):
    _record(db, datetime.now(UTC) - timedelta(days=2), new=300, enriched=300)
    assert db.has_briefing_today("p") is False


def test_quiet_day_with_nothing_new_counts(db):
    _record(db, datetime.now(UTC), new=0, enriched=0)
    assert db.has_briefing_today("p") is True


def test_run_where_nothing_was_enriched_does_not_count(db):
    # New articles were found but the LLM backend was down: retrying later today is right.
    _record(db, datetime.now(UTC), new=250, enriched=0)
    assert db.has_briefing_today("p") is False


def test_other_profiles_runs_do_not_count(db):
    _record(db, datetime.now(UTC), new=300, enriched=300, profile="other")
    assert db.has_briefing_today("p") is False
