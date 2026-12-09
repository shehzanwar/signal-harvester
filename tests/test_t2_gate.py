"""Tests for the T2 second pass (EnrichmentClient._check_t2): mocked HTTP, no server needed."""
from __future__ import annotations

import json

import httpx

from harvester.config import ProfileConfig
from harvester.enrich.client import EnrichmentClient

_GATE = [
    {"id": "law_enacted", "text": "Legislation enacted into law"},
    {"id": "breach_or_health_data", "text": "Confirmed data breach affecting 10M+ people"},
]

_CFG = {
    "profile": "test",
    "feeds": [{"name": "F", "url": "https://example.com/feed.xml"}],
    "watch_topics": ["security"],
    "sentiment_target": "a security team",
    "tiers": {"T1": "critical", "T2": "notable", "T3": "background", "T2_gate": _GATE, "T2_gate_enabled": True},
    "llm": {"backend": "llamacpp", "base_url": "http://localhost:11435/v1", "model": "qwen3-8b"},
}

_QUOTE = "Hackers breached a customer database holding 14 million records."
_ARTICLE = {
    "id": "1",
    "title": "Grocer hit by cyberattack",
    "extracted_text": f"The grocer shut its online shop. {_QUOTE} Police are investigating.",
    "url": "https://example.com/a",
}


def _first_pass(tier: str) -> str:
    return json.dumps({
        "summary": "A grocer was hit by a cyberattack and shut its online shop after hackers took customer records.",
        "tier": tier,
        "tier_rationale": "Confirmed breach.",
        "editorial_tone": {"label": "negative", "score": -0.5, "rationale": "Serious."},
        "predicted_reaction": {"label": "negative", "score": -0.5, "rationale": "Concern."},
        "tags": ["cyberattack", "grocer", "breach"],
    })


def _resp(content: str):
    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": content}}]}

    return R()


def _enrich(monkeypatch, replies: list[str], gate: bool = True):
    cfg = dict(_CFG)
    if not gate:
        cfg = {**_CFG, "tiers": {"T1": "critical", "T2": "notable", "T3": "background"}}
    config = ProfileConfig(**cfg)
    calls: list[dict] = []

    def fake_post(url, json=None, timeout=None):  # noqa: A002 - mirrors httpx.post
        calls.append(json)
        return _resp(replies[len(calls) - 1])

    monkeypatch.setattr(httpx, "post", fake_post)
    result = EnrichmentClient(config).enrich(_ARTICLE, config)
    return result, calls


def test_t2_kept_when_item_and_quote_check_out(monkeypatch):
    gate_reply = json.dumps({"criterion": "breach_or_health_data", "evidence_quote": _QUOTE})
    result, calls = _enrich(monkeypatch, [_first_pass("T2"), gate_reply])
    assert result["tier"] == "T2"
    assert result["_t2_gate"]["result"] == "kept"
    assert len(calls) == 2
    # the second call carries the closed list and the article
    assert "breach_or_health_data" in calls[1]["messages"][0]["content"]
    assert "Grocer hit by cyberattack" in calls[1]["messages"][1]["content"]


def test_t2_demoted_when_no_item_applies(monkeypatch):
    gate_reply = json.dumps({"criterion": "none", "evidence_quote": ""})
    result, _ = _enrich(monkeypatch, [_first_pass("T2"), gate_reply])
    assert result["tier"] == "T3"
    assert result["_t2_gate"]["result"] == "demoted_no_item"
    assert result["tier_rationale"].startswith("T2 not confirmed")


def test_t2_demoted_when_quote_is_not_in_the_article(monkeypatch):
    gate_reply = json.dumps({"criterion": "law_enacted", "evidence_quote": "The president signed the bill into law on Monday."})
    result, _ = _enrich(monkeypatch, [_first_pass("T2"), gate_reply])
    assert result["tier"] == "T3"
    assert result["_t2_gate"]["result"] == "demoted_bad_quote"


def test_quote_match_ignores_case_whitespace_and_curly_quotes(monkeypatch):
    messy = _QUOTE.upper().replace(" ", "  ")
    gate_reply = json.dumps({"criterion": "breach_or_health_data", "evidence_quote": messy})
    result, _ = _enrich(monkeypatch, [_first_pass("T2"), gate_reply])
    assert result["tier"] == "T2"


def test_t2_kept_when_gate_reply_is_unparseable(monkeypatch):
    result, _ = _enrich(monkeypatch, [_first_pass("T2"), "I think this is notable."])
    assert result["tier"] == "T2"
    assert result["_t2_gate"]["result"] == "error"


def test_t2_kept_when_gate_call_fails(monkeypatch):
    config = ProfileConfig(**_CFG)
    state = {"n": 0}

    def fake_post(url, json=None, timeout=None):  # noqa: A002
        state["n"] += 1
        if state["n"] == 1:
            return _resp(_first_pass("T2"))
        raise httpx.ConnectError("backend down")

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr("harvester.enrich.client.time.sleep", lambda s: None)
    result = EnrichmentClient(config).enrich(_ARTICLE, config)
    assert result["tier"] == "T2"
    assert result["_t2_gate"]["result"] == "error"


def test_non_t2_story_makes_no_second_call(monkeypatch):
    result, calls = _enrich(monkeypatch, [_first_pass("T3")])
    assert result["tier"] == "T3"
    assert "_t2_gate" not in result
    assert len(calls) == 1


def test_gate_list_present_but_not_enabled_makes_no_second_call(monkeypatch):
    cfg = {**_CFG, "tiers": {**_CFG["tiers"], "T2_gate_enabled": False}}
    config = ProfileConfig(**cfg)
    calls: list[dict] = []

    def fake_post(url, json=None, timeout=None):  # noqa: A002
        calls.append(json)
        return _resp(_first_pass("T2"))

    monkeypatch.setattr(httpx, "post", fake_post)
    result = EnrichmentClient(config).enrich(_ARTICLE, config)
    assert result["tier"] == "T2"
    assert "_t2_gate" not in result
    assert len(calls) == 1


def test_profile_without_gate_makes_no_second_call(monkeypatch):
    result, calls = _enrich(monkeypatch, [_first_pass("T2")], gate=False)
    assert result["tier"] == "T2"
    assert "_t2_gate" not in result
    assert len(calls) == 1
