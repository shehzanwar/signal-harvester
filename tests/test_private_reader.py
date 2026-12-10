"""Tests for the private reader's API: reader text, library links, "today"."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from harvester.access import is_free
from harvester.api import build_app
from harvester.config import LibraryConfig, ProfileConfig, load_profile
from harvester.store.db import Database

_PROFILE = Path(__file__).parent.parent / "configs" / "profiles" / "daily-briefing.yaml"
_ACCESS_PAGE = "https://library.example.org/nyt"


@pytest.fixture
def cfg(tmp_path: Path) -> ProfileConfig:
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path)
    # Not whatever configs/library.local.yaml holds on this machine.
    cfg.libraries = {"x": LibraryConfig(name="Example Library", links={"nytimes.com": _ACCESS_PAGE})}
    return cfg


def _add(db: Database, aid: str, feed: str, url: str, fetched: datetime) -> None:
    with db._conn() as con:
        con.execute(
            "INSERT INTO articles (id, feed_name, url, title, fetched_at, extracted_text,"
            " summary, status) VALUES (?,?,?,?,?,?,?,'enriched')",
            (aid, feed, url, f"Title {aid}", fetched.isoformat(), f"BODY {aid}", "teaser"),
        )
        con.execute(
            "INSERT INTO enrichments (article_id, summary, tier, sentiment_label, sentiment_score,"
            " tags, model, prompt_version, raw_response, enriched_at)"
            " VALUES (?,'s','T2','neutral',0.0,'[]','m','v1','raw',?)",
            (aid, fetched.isoformat()),
        )


@pytest.fixture
def client(cfg: ProfileConfig) -> TestClient:
    db = Database.from_config(cfg)
    db.init_schema()
    # Days in the past: "today" must mean the latest day with stories, not the clock's.
    day = datetime.now(UTC) - timedelta(days=3)
    _add(db, "free", "BBC World News", "https://www.bbc.co.uk/news/1", day)
    _add(db, "nyt", "NYT Business", "https://www.nytimes.com/2026/x", day)
    _add(db, "viahn", "Hacker News Front Page", "https://www.nytimes.com/2026/y", day)
    _add(db, "bloom", "Bloomberg Markets", "https://www.bloomberg.com/news/z", day)
    _add(db, "older", "BBC World News", "https://www.bbc.co.uk/news/2", day - timedelta(days=2))
    return TestClient(build_app(cfg))


def test_list_has_no_text_and_marks_library_outlets(client: TestClient) -> None:
    items = {a["id"]: a for a in client.get("/api/articles").json()["items"]}
    for a in items.values():
        assert not {"extracted_text", "summary", "raw_response", "reader_text"} & set(a)
    assert items["nyt"]["library"] == {"name": "Example Library", "url": _ACCESS_PAGE}
    assert items["viahn"]["library"]["url"] == _ACCESS_PAGE
    assert "library" not in items["free"]
    assert "library" not in items["bloom"]  # paywalled, and the library does not cover it


def test_reader_text_only_for_free_articles(client: TestClient) -> None:
    assert client.get("/api/articles/free").json()["reader_text"] == "BODY free"
    for blocked in ("nyt", "viahn", "bloom"):
        assert "reader_text" not in client.get(f"/api/articles/{blocked}").json(), blocked
    assert client.get("/api/articles/missing").status_code == 404


def test_today_is_the_latest_day_with_stories(client: TestClient) -> None:
    items = client.get("/api/articles", params={"today_only": True}).json()["items"]
    assert {a["id"] for a in items} == {"free", "nyt", "viahn", "bloom"}


def test_lookalike_domain_is_not_matched(cfg: ProfileConfig) -> None:
    article = {"feed_name": "BBC World News", "url": "https://notnytimes.com/a"}
    assert is_free(article, cfg)


def test_local_library_file_is_merged(tmp_path: Path) -> None:
    profiles = tmp_path / "configs" / "profiles"
    profiles.mkdir(parents=True)
    (profiles / "p.yaml").write_text(_PROFILE.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "configs" / "library.local.yaml").write_text(
        "libraries:\n  y:\n    name: Y\n    links:\n      wsj.com: https://y.example.org\n",
        encoding="utf-8",
    )
    assert load_profile(profiles / "p.yaml").libraries["y"].name == "Y"
