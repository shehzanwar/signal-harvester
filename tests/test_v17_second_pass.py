"""v17 second pass: updated items and the T2 exception. Mocked HTTP, no server."""
from __future__ import annotations

import json

import httpx

from harvester.config import ProfileConfig, T2GateItem, load_profile
from harvester.enrich.client import EXCEPTION_ITEM_ID, EnrichmentClient, _exception_names_item
from tests.test_t2_gate import _first_pass, _resp

_GATE = [
    {"id": "product_launch", "text": "Confirmed release or change that materially alters capability, competition, price or access in a major sector"},
    {"id": "cve_exploited", "text": "CVE with active exploitation in the wild (a vendor patch being available is noted but does not decide)"},
    {"id": EXCEPTION_ITEM_ID, "text": "None of the items above fits but the story is comparable to one of them"},
]
_QUOTE = "The regulator ordered the airline to ground its entire fleet of 120 aircraft from Monday."
_ARTICLE = {"id": "7", "title": "Airline grounded", "url": "https://example.com/g",
            "extracted_text": f"Flights were cancelled across the country. {_QUOTE} Passengers were rebooked."}


def _run(monkeypatch, rationale: str, gate_reply: dict):
    cfg = ProfileConfig(**{
        "profile": "t", "feeds": [{"name": "F", "url": "https://e.com/f.xml"}], "watch_topics": ["x"],
        "sentiment_target": "x",
        "tiers": {"T1": "a", "T2": "b", "T3": "c", "T2_gate": _GATE, "T2_gate_enabled": True},
        "llm": {"backend": "llamacpp", "base_url": "http://localhost:11435/v1", "model": "m"},
    })
    first = json.loads(_first_pass("T2", summary="The regulator grounded the airline's entire fleet of 120 aircraft, cancelling flights across the country from Monday."))
    first["tier_rationale"] = rationale
    replies = [json.dumps(first), json.dumps(gate_reply)]
    calls: list = []

    def fake_post(url, json=None, timeout=None):  # noqa: A002
        calls.append(json)
        return _resp(replies[len(calls) - 1])

    monkeypatch.setattr(httpx, "post", fake_post)
    return EnrichmentClient(cfg).enrich(_ARTICLE, cfg), calls


def test_exception_survives_when_rationale_names_a_listed_example(monkeypatch):
    reply = {"criterion": EXCEPTION_ITEM_ID, "evidence_quote": _QUOTE, "figures": {}}
    result, calls = _run(monkeypatch, "Fleet grounding materially alters access in a major sector, comparable to the product launch item.", reply)
    assert result["tier"] == "T2" and result["model_tier"] == "T2" and result["tier_change_reason"] is None
    assert result["_t2_gate"]["result"] == "kept"
    assert EXCEPTION_ITEM_ID in calls[1]["messages"][0]["content"]


def test_exception_demoted_when_rationale_names_nothing(monkeypatch):
    reply = {"criterion": EXCEPTION_ITEM_ID, "evidence_quote": _QUOTE, "figures": {}}
    result, _ = _run(monkeypatch, "This is a big and important story.", reply)
    assert result["tier"] == "T3" and result["model_tier"] == "T2" and result["tier_change_reason"] == "second_pass"
    assert result["_t2_gate"]["result"] == "demoted_exception_unnamed"
    assert "does not name the listed example" in result["tier_rationale"]


def test_exception_still_needs_a_real_quote(monkeypatch):
    reply = {"criterion": EXCEPTION_ITEM_ID, "evidence_quote": "The airline was shut down by the regulator for good.", "figures": {}}
    result, _ = _run(monkeypatch, "Comparable to the product launch item: access changed in a major sector.", reply)
    assert result["_t2_gate"]["result"] == "demoted_bad_quote" and result["tier"] == "T3"


def test_none_still_demotes(monkeypatch):
    result, _ = _run(monkeypatch, "Comparable to the product launch item.", {"criterion": "none", "evidence_quote": ""})
    assert result["_t2_gate"]["result"] == "demoted_no_item"


def test_exception_named_by_item_id_or_words():
    gate = [T2GateItem(**v) for v in _GATE]
    assert _exception_names_item("Matches cve_exploited.", gate)
    assert _exception_names_item("Active exploitation in the wild of a flaw", gate)
    assert not _exception_names_item("Important prominent viral story", gate)


def test_profile_gate_items_follow_v17_wording():
    cfg = load_profile("configs/profiles/daily-briefing.yaml")
    items = {i.id: i.text for i in cfg.tiers.T2_gate}
    assert "Apple" not in items["product_launch"] and "materially alters capability" in items["product_launch"]
    assert "vendor patch available" not in items["cve_exploited"] and "does not decide" in items["cve_exploited"]
    assert list(items)[-1] == EXCEPTION_ITEM_ID
