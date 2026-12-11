"""Player and consent notices are removed before the model reads an article."""
from __future__ import annotations

from pathlib import Path

import pytest

from harvester.access import strip_notices
from harvester.config import load_profile
from harvester.enrich.client import EnrichmentClient

_PROFILE = Path(__file__).parent.parent / "configs" / "profiles" / "daily-briefing.yaml"

_NOTICES = [
    "One of your browser extensions seems to be blocking the video player from loading.",
    "To display this content from YouTube, you must enable advertisement tracking.",
    "Please use Chrome browser for a more accessible video player",
    "- Published1 day ago",
    "- Published 22 hours ago",
    "- Published28 August",
    "- Published28 April 2024",
    "- Published",
    "This content is provided by , which may be using cookies and other technologies.",
    "To show you this content, we need your permission to use cookies.",
    "You can use the buttons below to amend your preferences to enable cookies or to allow those cookies just once.",
    "Unfortunately we have been unable to verify if you have consented to cookies.",
    "To view this content you can use the button below to allow cookies for this session only.",
]
_STORY = [
    "The senate passed the cookie privacy bill on Tuesday after a long debate.",
    "Players said the content of the deal was provided by the league office.",
]


def test_a_bullet_that_starts_like_the_byline_is_kept() -> None:
    bullets = "\n".join([
        "- Published figures show 4,200 deaths",
        "- Published 3 days ago, the report drew criticism",
        "- Published in March, the study covers 12 countries",
    ])
    assert strip_notices(bullets) == bullets


def test_notices_are_dropped_and_the_story_kept() -> None:
    assert strip_notices("\n".join([_STORY[0], *_NOTICES, _STORY[1]])) == "\n".join(_STORY)


def test_the_model_is_sent_the_stripped_text(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_profile(_PROFILE)
    client = EnrichmentClient(cfg)
    sent: list[str] = []

    def fake_call(user_msg: str, **_: object) -> str:
        sent.append(user_msg)
        raise RuntimeError("stop after the request is built")

    monkeypatch.setattr(client, "_call_llamacpp", fake_call)
    article = {"id": "1", "title": "Bill passes", "extracted_text": "\n".join([_NOTICES[0], *_STORY])}
    with pytest.raises(RuntimeError):
        client.enrich(article, cfg)

    assert _STORY[0] in sent[0]
    assert "browser extensions" not in sent[0]
    assert "browser extensions" in article["extracted_text"]  # the caller's row is not changed
