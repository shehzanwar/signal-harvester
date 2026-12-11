"""Which stories get reader text and a library link, and the dashboard's "today"."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from harvester.access import is_free, library_link, reader_text
from harvester.config import LibraryConfig, load_profile
from harvester.store.db import Database

_PROFILE = Path(__file__).parent.parent / "configs" / "profiles" / "daily-briefing.yaml"
_ACCESS_PAGE = "https://library.example.org/nyt"


def _cfg():
    cfg = load_profile(_PROFILE)
    # Not whatever configs/library.local.yaml holds on this machine.
    cfg.libraries = {"x": LibraryConfig(name="Example Library", links={"nytimes.com": _ACCESS_PAGE})}
    return cfg


def test_library_link_follows_the_article_domain() -> None:
    cfg = _cfg()
    link = {"name": "Example Library", "url": _ACCESS_PAGE}
    assert library_link("https://www.nytimes.com/a", cfg) == link
    assert library_link("https://www.bloomberg.com/a", cfg) is None
    assert library_link("https://notnytimes.com/a", cfg) is None


def test_only_free_outlets_are_free_even_through_aggregators() -> None:
    cfg = _cfg()
    assert is_free({"feed_name": "BBC World News", "url": "https://www.bbc.co.uk/a"}, cfg)
    for feed, url in (
        ("NYT Business", "https://www.nytimes.com/a"),
        ("Hacker News Front Page", "https://www.nytimes.com/a"),
        ("Bloomberg Markets", "https://www.bloomberg.com/a"),
        ("No such feed", "https://www.bbc.co.uk/a"),
    ):
        assert not is_free({"feed_name": feed, "url": url}, cfg), (feed, url)


def test_local_library_file_is_merged(tmp_path: Path) -> None:
    profiles = tmp_path / "configs" / "profiles"
    profiles.mkdir(parents=True)
    (profiles / "p.yaml").write_text(_PROFILE.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "configs" / "library.local.yaml").write_text(
        "libraries:\n  y:\n    name: Y\n    links:\n      wsj.com: https://y.example.org\n",
        encoding="utf-8",
    )
    assert load_profile(profiles / "p.yaml").libraries["y"].name == "Y"


def test_today_is_the_latest_day_with_stories(tmp_path: Path) -> None:
    db = Database(tmp_path / "t.db")
    db.init_schema()
    latest = datetime.now(UTC) - timedelta(days=3)
    with db._conn() as con:
        for aid, when in (("new", latest), ("old", latest - timedelta(days=2))):
            con.execute(
                "INSERT INTO articles (id, feed_name, url, title, fetched_at, status)"
                " VALUES (?,'f','u','t',?,'enriched')",
                (aid, when.isoformat()),
            )
            con.execute(
                "INSERT INTO enrichments (article_id, summary, tier, sentiment_label,"
                " sentiment_score, tags, model, prompt_version, enriched_at)"
                " VALUES (?,'s','T2','neutral',0.0,'[]','m','v1',?)",
                (aid, when.isoformat()),
            )
    total, items = db.get_articles_page(today_only=True)
    assert (total, [a["id"] for a in items]) == (1, ["new"])


def test_player_notices_are_stripped_and_a_stub_gets_no_reader_view() -> None:
    cfg = _cfg()
    notice = (
        "One of your browser extensions seems to be blocking the video player from loading. "
        "To watch this content, you may need to disable it on this site."
    )
    body = "Lawmakers voted on Thursday. " * 20
    article = {"feed_name": "BBC World News", "url": "https://www.bbc.co.uk/a"}

    cleaned = reader_text({**article, "extracted_text": f"{notice}\n- Published\n{body}"}, cfg)
    assert cleaned == body.strip()
    stub = f"{notice}\nTo display this content from YouTube, you must enable tracking.\nShort blurb."
    assert reader_text({**article, "extracted_text": stub}, cfg) is None
