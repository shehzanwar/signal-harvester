"""Second-pass coverage (2026-12-14): new closed-list items, non-percent data releases, the wrong-kind
re-pick, and the T1 floor. Mocked HTTP, no server."""
from __future__ import annotations

import json

import httpx
import pytest

from harvester.enrich.client import _T2_GATE_SYSTEM, EnrichmentClient
from harvester.enrich.t1_floor import t1_floor
from harvester.enrich.t2_figures import check_figures
from tests.test_t2_gate import _first_pass, _item, _real_gate_config, _resp

# -- coverage: every first-pass T2 criterion has an item -----------------------------------
REQUIRED = {
    "central bank decision": "rate_surprise", "economic data release": "data_surprise", "legislation enacted": "law_enacted",
    "armed conflict escalation": "conflict_escalation", "earnings beat/miss": "earnings_surprise",
    "trade deal / sanctions signed": "deal_signed", "transfer / injury": "sports_major", "technology launch": "product_launch",
    "CVE exploited": "cve_exploited", "national-level figure charged": "national_figure_charged",
    "record protests / emergency": "record_protests", "breach / health data": "breach_or_health_data",
    "guidance change": "guidance_change", "CEO departure": "ceo_departure", "fraud / restatement": "fraud_restatement",
    "layoffs / closures": "layoffs_closures", "election result": "election_result", "market move": "market_move",
    "tariffs / sanctions in force": "tariffs_sanctions_in_force", "court ruling": "court_ruling",
    "disaster casualties": "disaster_casualties", "cross-border strike": "cross_border_strike",
}


def test_every_first_pass_criterion_has_a_gate_item_and_the_new_items_come_last():
    ids = [i.id for i in _real_gate_config().tiers.T2_gate]
    assert set(REQUIRED.values()) <= set(ids)
    new = ["guidance_change", "ceo_departure", "fraud_restatement", "layoffs_closures", "election_result",
           "market_move", "tariffs_sanctions_in_force", "court_ruling", "disaster_casualties", "cross_border_strike"]
    assert ids[-len(new):] == new
    assert len(ids) == len(set(ids))


def test_gate_prompt_and_items_have_no_materiality_principle():
    cfg = _real_gate_config()
    assert "material" not in _T2_GATE_SYSTEM.lower()
    for item in cfg.tiers.T2_gate:
        assert "material" not in item.text.lower(), item.id


# -- data_surprise: non-percent figures ---------------------------------------------------------------
def test_payrolls_count_passes_against_a_forecast_or_prior_and_in_line_does_not():
    item = _item("data_surprise")
    assert check_figures(item, {"actual": 29000, "expected": 150000, "unit": "count_or_amount", "expected_source": "forecast"})[0]
    assert check_figures(item, {"actual": 29000, "expected": 150000, "unit": "count_or_amount", "expected_source": "prior"})[0]
    assert not check_figures(item, {"actual": 148000, "expected": 150000, "unit": "count_or_amount", "expected_source": "forecast"})[0]
    assert not check_figures(item, {"actual": 29000, "unit": "count_or_amount"})[0]  # no consensus or prior stated
    assert not check_figures(item, {"actual": 29000, "expected": 0, "unit": "count_or_amount"})[0]


def test_percent_data_still_needs_a_forecast_and_a_gap_over_0_3_points():
    item = _item("data_surprise")
    assert check_figures(item, {"actual": 4.1, "expected": 3.8, "unit": "percent", "expected_source": "forecast"})[0] is False  # exactly 0.3
    assert check_figures(item, {"actual": 4.6, "expected": 3.4, "unit": "percent", "expected_source": "forecast"})[0]
    assert not check_figures(item, {"actual": 4.6, "expected": 3.4, "unit": "percent", "expected_source": "prior"})[0]


# -- the new items: one that passes and one that does not ------------------------------------------------------
CASES = [
    ("guidance_change", {"event_kind": "guidance_change", "amount": -60}, {"event_kind": "guidance_change", "amount": 4}),
    ("guidance_change", {"event_kind": "guidance_withdrawn"}, {"event_kind": "other"}),
    ("ceo_departure", {"event_kind": "unplanned_departure"}, {"event_kind": "planned_succession"}),
    ("fraud_restatement", {"event_kind": "restatement"}, {"event_kind": "allegation"}),
    ("layoffs_closures", {"event_kind": "layoffs", "amount": 1200}, {"event_kind": "layoffs", "amount": 80}),
    ("layoffs_closures", {"event_kind": "closure"}, {"event_kind": "other"}),
    ("election_result", {"event_kind": "result_declared"}, {"event_kind": "campaign_or_poll"}),
    ("election_result", {"event_kind": "leader_chosen"}, {"event_kind": "other"}),
    ("market_move", {"event_kind": "index_move", "amount": 2.4}, {"event_kind": "index_move", "amount": 0.8}),
    ("market_move", {"event_kind": "record_move"}, {"event_kind": "other"}),
    ("tariffs_sanctions_in_force", {"status": "in_force"}, {"status": "announced"}),
    ("court_ruling", {"event_kind": "decided"}, {"event_kind": "argument_or_filing"}),
    ("court_ruling", {"event_kind": "injunction_changed"}, {"event_kind": "other"}),
    ("disaster_casualties", {"event_kind": "casualties", "amount": 1000}, {"event_kind": "casualties", "amount": 14}),
    ("cross_border_strike", {"event_kind": "cross_border_strike"}, {"event_kind": "other"}),
]


@pytest.mark.parametrize("item_id,good,bad", CASES, ids=[f"{c[0]}-{i}" for i, c in enumerate(CASES)])
def test_new_item_figures(item_id, good, bad):
    item = _item(item_id)
    assert check_figures(item, good)[0], good
    assert not check_figures(item, bad)[0], bad
    assert not check_figures(item, {})[0]


QUOTE_CASES = [
    ("guidance_change", {"event_kind": "guidance_change", "amount": -60}, "Shares rose after a new colour theme shipped yesterday."),
    ("ceo_departure", {"event_kind": "unplanned_departure"}, "The company reported quarterly sales on Thursday."),
    ("fraud_restatement", {"event_kind": "restatement"}, "The bank opened a new branch in Leeds on Monday."),
    ("election_result", {"event_kind": "result_declared"}, "Flights were cancelled across the whole country."),
    ("tariffs_sanctions_in_force", {"status": "in_force"}, "Officials will meet again next week to discuss it."),
    ("court_ruling", {"event_kind": "decided"}, "Prices rose 3% in the quarter, the agency said."),
    ("disaster_casualties", {"event_kind": "casualties", "amount": 500}, "The minister visited the region on Tuesday."),
    ("cross_border_strike", {"event_kind": "cross_border_strike"}, "The festival opens on Friday with three bands."),
]


@pytest.mark.parametrize("item_id,figures,quote", QUOTE_CASES, ids=[c[0] for c in QUOTE_CASES])
def test_new_items_need_wording_of_the_event_in_the_quote(item_id, figures, quote):
    ok, detail = check_figures(_item(item_id), figures, quote)
    assert not ok and "no wording" in detail


# -- end to end through the client: a mock that answers each call in turn ---------------------------
def _run(monkeypatch, article, replies):
    cfg = _real_gate_config()
    summary = f"{article['title']}, reported on the day, with the details given in the article text."
    queue = [_first_pass("T2", summary), *[json.dumps(r) for r in replies]]
    calls: list[dict] = []

    def fake_post(url, json=None, timeout=None):  # noqa: A002
        calls.append(json)
        return _resp(queue[min(len(calls), len(queue)) - 1])

    monkeypatch.setattr(httpx, "post", fake_post)
    return EnrichmentClient(cfg).enrich(article, cfg), calls


_LG = {"id": "lg", "title": "South Korea's LG battery plants hit by cyberattack",
       "extracted_text": "South Korea's largest battery maker halted production at its factories around the world following "
                         "a cyberattack, before restarting the plants on Monday."}
_LG_QUOTE = ("South Korea's largest battery maker halted production at its factories around the world following "
             "a cyberattack, before restarting the plants on Monday.")


def test_wrong_kind_gets_one_more_look_and_is_kept(monkeypatch):
    first = {"criterion": "breach_or_health_data", "evidence_quote": _LG_QUOTE, "figures": {"event_kind": "breach", "amount": None}}
    second = {"criterion": "breach_or_health_data", "evidence_quote": _LG_QUOTE, "figures": {"event_kind": "service_shutdown"}}
    result, calls = _run(monkeypatch, _LG, [first, second])
    assert result["tier"] == "T2" and result["_t2_gate"]["result"] == "kept"
    assert result["_t2_gate"]["repicked"]["detail"] == "amount missing"
    assert len(calls) == 3
    feedback = calls[2]["messages"][-1]["content"]
    assert "service_shutdown" in feedback and "amount missing" in feedback


def test_wrong_kind_twice_is_still_demoted(monkeypatch):
    bad = {"criterion": "breach_or_health_data", "evidence_quote": _LG_QUOTE, "figures": {"event_kind": "breach", "amount": None}}
    result, calls = _run(monkeypatch, _LG, [bad, bad])
    assert result["tier"] == "T3" and result["_t2_gate"]["result"] == "demoted_figures"
    assert len(calls) == 3  # one repick, never more


def test_a_low_amount_for_the_right_kind_is_not_repicked(monkeypatch):
    low = {"criterion": "breach_or_health_data", "evidence_quote": _LG_QUOTE, "figures": {"event_kind": "breach", "amount": 5000}}
    result, calls = _run(monkeypatch, _LG, [low])
    assert result["tier"] == "T3" and len(calls) == 2 and "repicked" not in result["_t2_gate"]


# -- T1 floor -------------------------------------------------------------------------------------------
def test_floor_rule_cases():
    flood = "Death toll from floods in Nepal passes 500 as rescue resumes. More than 500 people died."
    assert "500 deaths" in t1_floor("Confirmed natural disaster with mass casualties.", flood)
    assert t1_floor("Confirmed natural disaster with mass casualties.", "Two people died in a flood.") is None
    deal = "The $44 billion deal combines two cybersecurity firms."
    assert t1_floor("Confirmed acquisition above $10B.", deal)
    assert t1_floor("Confirmed acquisition above $10B.", "The company will pay $3.68B for the startup.") is None
    assert t1_floor("Rogue AI activity meeting the critical zero-day criterion.", "A report on AI agents.") is None
    assert t1_floor("An exploited zero-day.", "Hackers used a zero-day in the browser.")
    assert t1_floor("Mass casualties but this does not meet T1 criteria.", flood) is None
    assert t1_floor("", flood) is None


def test_gate_demotion_is_floored_at_t2_when_the_first_pass_argues_a_disaster(monkeypatch):
    article = {"id": "fl", "title": "Death toll from floods in Nepal and China surpasses 1,000",
               "extracted_text": "The death toll from floods in Nepal and China has passed 1,000, officials said, with hundreds missing."}
    cfg = _real_gate_config()
    first = json.loads(_first_pass("T2", f"{article['title']}, reported on the day, with the details given in the article text."))
    first["tier_rationale"] = "Confirmed death toll surpassing 1,000 - a major natural disaster with mass casualties."
    queue = [json.dumps(first), json.dumps({"criterion": "none", "evidence_quote": ""})]
    calls: list[dict] = []

    def fake_post(url, json=None, timeout=None):  # noqa: A002
        calls.append(json)
        return _resp(queue[min(len(calls), len(queue)) - 1])

    monkeypatch.setattr(httpx, "post", fake_post)
    result = EnrichmentClient(cfg).enrich(article, cfg)
    assert result["tier"] == "T2"
    assert result["_t2_gate"]["result"] == "kept_t1_floor" and result["_t2_gate"]["demoted_result"] == "demoted_no_item"


def test_without_a_floor_the_same_demotion_stands(monkeypatch):
    article = {"id": "x", "title": "Minister visits flood region", "extracted_text": "The minister visited the flood region on Tuesday."}
    result, _ = _run(monkeypatch, article, [{"criterion": "none", "evidence_quote": ""}])
    assert result["tier"] == "T3" and result["_t2_gate"]["result"] == "demoted_no_item"
