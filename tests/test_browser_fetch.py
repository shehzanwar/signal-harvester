"""Fetch fallback: method selection, trigger, rate limit, run cap, backoff, URL skip. No network."""
from __future__ import annotations

from pathlib import Path

import pytest

from harvester import extract as X
from harvester.browser_fetch import BrowserFetcher
from harvester.config import load_profile

_PAGE = "<html><body><article><p>" + ("A full sentence about the news story. " * 30) + "</p></article></body></html>"
_STUB = "<html><body><p>Subscribe to read.</p></body></html>"
_PROFILES = Path(__file__).parent.parent / "configs" / "profiles"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, secs: float) -> None:
        self.sleeps.append(secs)
        self.now += secs


def _fetcher(responses, clock: Clock | None = None, **kw) -> tuple[BrowserFetcher, list[str]]:
    clock = clock or Clock()
    calls: list[str] = []

    def getter(url: str) -> tuple[int, str]:
        calls.append(url)
        r = responses(url) if callable(responses) else responses
        return r

    return BrowserFetcher(getter=getter, clock=clock, sleep=clock.sleep, **kw), calls


@pytest.fixture
def plain(monkeypatch: pytest.MonkeyPatch):
    state = {"html": None, "n": 0}

    def fake(url: str):
        state["n"] += 1
        return state["html"]

    monkeypatch.setattr(X.trafilatura, "fetch_url", fake)
    return state


def test_feed_methods_in_the_profile() -> None:
    cfg = load_profile(_PROFILES / "daily-briefing.yaml")
    by_name = {f.name: f for f in cfg.feeds}
    chosen = {n for n, f in by_name.items() if f.extract == "browser_like" and "soccer" not in n}
    assert chosen == {"Axios", "MIT Technology Review", "MarketWatch Top Stories", "The Athletic", "Politico"}
    assert by_name["The Hill"].extract == "plain"
    assert "/video/" in by_name["Politico"].extract_skip


def test_plain_is_the_default_and_never_calls_the_browser(plain) -> None:
    f, calls = _fetcher((200, _PAGE))
    out = X.extract_text("https://a.test/x", "teaser", "plain", f)
    assert out.startswith("[feed summary]") and calls == []


def test_full_plain_text_skips_the_fallback(plain) -> None:
    plain["html"] = _PAGE
    f, calls = _fetcher((200, _PAGE))
    out = X.extract_text("https://a.test/x", "teaser", "browser_like", f)
    assert not out.startswith("[feed summary]") and calls == []


@pytest.mark.parametrize("plain_html", [None, _STUB])  # 401/403 (nothing) or teaser-only page
def test_fallback_runs_when_plain_fails(plain, plain_html) -> None:
    plain["html"] = plain_html
    f, calls = _fetcher((200, _PAGE))
    out = X.extract_text("https://a.test/x", "teaser", "browser_like", f)
    assert not out.startswith("[feed summary]") and calls == ["https://a.test/x"]


def test_fallback_that_also_fails_keeps_the_teaser(plain) -> None:
    f, _ = _fetcher((200, _STUB))
    assert X.extract_text("https://a.test/x", "<b>teaser</b>", "browser_like", f) == "[feed summary]\nteaser"


def test_non_article_links_are_skipped(plain) -> None:
    f, calls = _fetcher((200, _PAGE))
    skip = ["/video/", "/gallery/"]
    out = X.extract_text("https://p.test/video/clip", "t", "browser_like", f, skip)
    assert out.startswith("[feed summary]") and calls == []
    X.extract_text("https://p.test/news/story", "t", "browser_like", f, skip)
    assert calls == ["https://p.test/news/story"]


def test_one_request_per_host_every_two_seconds() -> None:
    clock = Clock()
    f, calls = _fetcher((200, _PAGE), clock)
    for i in range(3):
        f.fetch(f"https://a.test/{i}")
    f.fetch("https://b.test/0")  # other host: no wait
    assert clock.sleeps == [2.0, 2.0]
    assert len(calls) == 4


def test_run_budget_stops_the_fallback() -> None:
    clock = Clock()
    f, calls = _fetcher((200, _PAGE), clock, budget=5.0)
    results = [f.fetch(f"https://a.test/{i}") for i in range(6)]
    assert results[0] is not None
    assert results[-1] is None
    assert len(calls) < 6


@pytest.mark.parametrize("status", [403, 429])
def test_block_backs_off_that_host_for_the_run(status: int) -> None:
    f, calls = _fetcher(lambda u: (status, "") if "bad.test" in u else (200, _PAGE))
    assert f.fetch("https://bad.test/1") is None
    assert f.fetch("https://bad.test/2") is None
    assert len(calls) == 1
    assert f.fetch("https://good.test/1") == _PAGE


def test_network_error_is_not_fatal() -> None:
    def boom(url: str):
        raise OSError("down")

    f = BrowserFetcher(getter=boom, sleep=lambda s: None)
    assert f.fetch("https://a.test/x") is None
