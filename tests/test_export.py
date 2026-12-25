"""Tests for the public demo's data export: layout, and what must never be in it."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from harvester.config import load_profile
from harvester.export import (
    CARD_FIELDS,
    DETAIL_FIELDS,
    add_coverage,
    add_relevance,
    export_site,
)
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


@pytest.mark.parametrize("private", [False, True])
def test_metered_feed_stories_still_export(tmp_path: Path, private: bool) -> None:
    """`access` only decides the reading view: the story, its summary and its link stay."""
    cfg = load_profile(_PROFILE)
    cfg.libraries = {}
    metered = [f.name for f in cfg.feeds if f.access == "metered"]
    assert {"Deadline", "The Verge", "STAT News", "Wired", "MIT Technology Review"} <= set(metered)
    cfg.output.root = str(tmp_path / "db")
    db = Database.from_config(cfg)
    db.init_schema()
    for i, feed in enumerate(metered):
        _add(db, f"m{i}", 0)
        with db._conn() as con:
            con.execute(
                "UPDATE articles SET feed_name=?, extracted_text=? WHERE id=?",
                (feed, f"{_SECRET} " * 100, f"m{i}"),
            )
    export_site(cfg, out_dir=str(tmp_path / "out"), private=private)
    data = tmp_path / "out" / "data"

    cards = {c["feed_name"]: c for c in _read(data, "index-today.json")["items"]}
    assert set(cards) == set(metered)
    for card in cards.values():
        assert card["enrich_summary"].startswith("AI summary")
        assert card["url"].startswith("https://example.org/")
    assert all("reader_text" not in d for d in _read(data, "detail/2026-12-10.json").values())


def test_a_retired_feeds_stories_keep_their_category(tmp_path: Path) -> None:
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    db = Database.from_config(cfg)
    db.init_schema()
    _add(db, "money", 0)
    with db._conn() as con:
        con.execute("UPDATE articles SET feed_name='Yahoo Finance' WHERE id='money'")
    export_site(cfg, out_dir=str(tmp_path / "out"))
    data = tmp_path / "out" / "data"

    card = _read(data, "index-today.json")["items"][0]
    assert (card["category"], card["subcategory"]) == ("finance", "markets")
    assert "Yahoo Finance" not in {f["name"] for f in _read(data, "profile.json")["feeds"]}


def test_retired_feeds_are_not_fetched() -> None:
    cfg = load_profile(_PROFILE)
    retired = {f.name for f in cfg.retired_feeds}
    assert len(retired) == 8
    assert not retired & {f.name for f in cfg.feeds}
    assert all(cfg.feed_category_map()[name] != "general" for name in retired)


def _story(aid: str, feed: str, url: str, **more: object) -> dict:
    return {"id": aid, "cluster_id": "c1", "feed_name": feed, "url": url, "title": f"Title {aid}",
            "published_at": f"2026-12-10T0{aid[-1]}:00:00+00:00", **more}


def test_a_paid_story_points_at_a_free_outlet() -> None:
    cfg = load_profile(_PROFILE)
    paid = _story("a1", "Bloomberg Markets", "https://www.bloomberg.com/x")
    free = _story("a2", "BBC World News", "https://www.bbc.co.uk/x")
    add_coverage([paid, free], cfg)
    assert paid["access"] == "paywalled"
    assert paid["free_link"] == {"outlet": "BBC World News", "url": "https://www.bbc.co.uk/x"}
    assert free["access"] is None and free["free_link"] is None
    assert [o["outlet"] for o in free["also"]] == ["Bloomberg Markets"]
    assert free["also"][0]["access"] == "paywalled"


def test_a_library_outlet_counts_as_free_only_on_the_private_site() -> None:
    cfg = load_profile(_PROFILE)
    library = {"name": "Library", "url": "https://library.example/x"}
    paid = _story("a1", "Bloomberg Markets", "https://www.bloomberg.com/x", library=library)
    free = _story("a2", "BBC World News", "https://www.bbc.co.uk/x")
    add_coverage([paid, free], cfg, private=True)
    assert paid["free_link"] is None
    assert "access" not in free["also"][0]


def test_a_passing_name_is_marked_without_changing_the_score() -> None:
    cfg = load_profile(_PROFILE)
    records = {"title": "Mbappe double topples Arsenal as records from Ronaldo, Messi fall",
               "enrich_summary": "Kylian Mbappe scored twice.", "tags": ["soccer"]}
    chasing = {"title": "Raphinha has Messi and Ronaldo's scoring records in sight",
               "enrich_summary": "Raphinha has scored 26 goals.", "tags": ["soccer"]}
    beaten = {"title": "Giants linebacker answers critic",
              "enrich_summary": "He spoke after a loss to the 49ers.", "tags": ["nfl"]}
    own = {"title": "Messi breaks his own scoring record",
           "enrich_summary": "Messi scored again.", "tags": ["soccer"]}
    add_relevance([records, chasing, beaten, own], cfg)
    assert records["follow_places"]["lionel-messi"] == "passing"
    assert chasing["follow_places"]["lionel-messi"] == "passing"
    assert beaten["follow_places"] == {"san-francisco-49ers": "passing"}
    assert own["follow_places"]["lionel-messi"] == "title"
    assert records["relevance"] == 3 and beaten["relevance"] == 2


def _export_with_text(tmp_path: Path, private: bool, texts: dict[str, tuple[int, str]]) -> Path:
    """Export stories given as {id: (days ago, article text)}; returns the data folder."""
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    db = Database.from_config(cfg)
    db.init_schema()
    for aid, (days_ago, text) in texts.items():
        _add(db, aid, days_ago)
        with db._conn() as con:
            con.execute("UPDATE articles SET extracted_text=? WHERE id=?", (text, aid))
    export_site(cfg, out_dir=str(tmp_path / "out"), private=private)
    return tmp_path / "out" / "data"


_BODY = "word " * 500


def test_article_text_has_its_own_file_only_on_the_private_site(tmp_path: Path) -> None:
    data = _export_with_text(tmp_path, True, {"today": (0, _BODY), "old": (45, _BODY)})
    detail = _read(data, "detail/2026-12-10.json")["today"]
    assert detail["words"] == 500 and "reader_text" not in detail
    assert _read(data, "text/2026-12-10.json") == {"today": {"reader_text": _BODY.strip()}}
    # An older day is in its month's files, text included.
    assert _read(data, "detail/2026-10.json")["old"]["words"] == 500
    assert set(_read(data, "text/2026-10.json")) == {"old"}
    for path in (data / "detail").glob("*.json"):
        assert "reader_text" not in path.read_text(encoding="utf-8"), path


def test_the_public_export_has_no_text_word_count_or_fingerprint(tmp_path: Path) -> None:
    data = _export_with_text(tmp_path, False, {"today": (0, _BODY)})
    assert not (data / "text").exists()
    assert "text_files" not in _read(data, "meta.json")
    assert set(_read(data, "detail/2026-12-10.json")["today"]) <= set(DETAIL_FIELDS)


def test_an_article_over_the_word_limit_has_no_text(tmp_path: Path) -> None:
    data = _export_with_text(
        tmp_path, True, {"today": (0, "word " * 20_000), "midweek": (0, "word " * 20_001)}
    )
    detail = _read(data, "detail/2026-12-10.json")
    assert detail["today"]["words"] == 20_000
    assert "words" not in detail["midweek"]
    assert set(_read(data, "text/2026-12-10.json")) == {"today"}


def test_each_text_file_has_a_fingerprint_of_its_bytes(tmp_path: Path) -> None:
    texts = {"today": (0, _BODY), "midweek": (3, _BODY)}
    data = _export_with_text(tmp_path, True, texts)
    prints = _read(data, "meta.json")["text_files"]
    assert set(prints) == {"2026-12-10", "2026-12-07"}
    for key, value in prints.items():
        raw = (data / f"text/{key}.json").read_bytes()
        assert value == hashlib.sha256(raw).hexdigest()[:16]
    # Exported again with one day's text changed: only that day's fingerprint moves.
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    with Database.from_config(cfg)._conn() as con:
        con.execute("UPDATE articles SET extracted_text=? WHERE id='today'", (_BODY + "more",))
    export_site(cfg, out_dir=str(tmp_path / "out"), private=True)
    again = _read(data, "meta.json")["text_files"]
    assert again["2026-12-07"] == prints["2026-12-07"]
    assert again["2026-12-10"] != prints["2026-12-10"]


def test_the_deploy_check_catches_a_text_file(tmp_path: Path) -> None:
    workflow = Path(__file__).parent.parent / ".github" / "workflows" / "deploy.yml"
    found = re.search(r"grep -rlE '([^']+)'", workflow.read_text(encoding="utf-8"))
    assert found
    data = _export_with_text(tmp_path, True, {"today": (0, _BODY)})
    text = (data / "text" / "2026-12-10.json").read_text(encoding="utf-8")
    assert re.search(found.group(1), text)


@pytest.mark.parametrize("private", [False, True])
def test_html_codes_are_decoded_once_and_links_and_rows_are_not(tmp_path: Path, private: bool) -> None:
    cfg = load_profile(_PROFILE)
    cfg.output.root = str(tmp_path / "db")
    db = Database.from_config(cfg)
    db.init_schema()
    title = "Pe&ntilde;a&#8217;s &amp;lt;b&gt; &lt;script&gt; &copy=1"
    url = "https://example.org/x?a=1&amp;b=2"
    _add(db, "today", 0)
    _add(db, "other", 0)
    with db._conn() as con:
        con.execute("UPDATE articles SET cluster_id='c'")
        con.execute("UPDATE articles SET title=?, url=?, extracted_text=? WHERE id='today'",
                    (title, url, "It&#8217;s &copy=1 " * 60))
        con.execute("UPDATE articles SET feed_name='DW World' WHERE id='other'")
    export_site(cfg, out_dir=str(tmp_path / "out"), private=private)
    data = tmp_path / "out" / "data"

    shown = "Peña’s &lt;b> <script> &copy=1"
    cards = {c["id"]: c for c in _read(data, "index-today.json")["items"]}
    assert cards["today"]["title"] == shown and cards["today"]["url"] == url
    also = _read(data, "detail/2026-12-10.json")["other"]["also"]
    assert [(o["title"], o["url"]) for o in also] == [(shown, url)]
    if private:
        text = _read(data, "text/2026-12-10.json")["today"]["reader_text"]
        assert text.startswith("It’s &copy=1 It’s") and "&#8217;" not in text
    with db._conn() as con:
        stored = con.execute("SELECT title, extracted_text FROM articles WHERE id='today'").fetchone()
    assert stored["title"] == title and stored["extracted_text"].startswith("It&#8217;s")
