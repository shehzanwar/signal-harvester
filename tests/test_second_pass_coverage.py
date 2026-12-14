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
    ("ceo_departure", {"event_kind": "ceo_transition"}, {"event_kind": "not_the_news"}),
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
    ("ceo_departure", {"event_kind": "ceo_transition"}, "The company reported quarterly sales on Thursday."),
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


# -- disasters against outbreaks (final targeted iteration) -----------------------------------------
DISASTERS = [
    ("an earthquake", "A magnitude 7.4 earthquake has killed more than 300 people, officials said, and rescuers are digging through collapsed homes."),
    ("a flood", "Floods in the north have left 210 people dead and thousands homeless, the disaster agency said on Tuesday."),
    ("a building collapse", "A residential tower collapsed in the capital, killing 112 people, according to the fire service."),
    ("a plant explosion", "An explosion at a chemical plant killed 150 workers and injured hundreds, the company confirmed."),
    ("a typhoon", "Typhoon Mara killed 420 people as it crossed the coast, the government said."),
]
OUTBREAKS = [
    ("ebola", "Ebola deaths in Congo surge past 1,300 as the virus spreads, health officials said on Tuesday."),
    ("cholera", "A cholera outbreak has killed 480 people and sickened 12,000 since March, the health ministry said."),
    ("measles", "A fourth measles death was reported in Pennsylvania as cases rise to 140, state officials said."),
    ("covid", "The pandemic has killed an estimated 7 million people worldwide, the WHO said in its yearly report."),
    ("mpox", "Mpox cases passed 30,000 across the continent with 900 deaths, the African health agency said."),
    ("dengue", "Dengue fever has killed 1,200 people this year across the region, health officials said."),
]
HISTORICAL = [
    ("a war", "Researchers estimate that 400,000 people died in the war between 2014 and 2020, according to a new study."),
    ("a past famine", "Historians now estimate that 2 million people died in the famine of the 1840s."),
]


def _dis_article(text):
    return {"id": "d", "title": text.split(",")[0][:80], "extracted_text": text}


@pytest.mark.parametrize("name,text", DISASTERS, ids=[d[0] for d in DISASTERS])
def test_acute_disasters_pass_the_disaster_item(monkeypatch, name, text):
    n = int(next(w for w in text.replace(",", "").split() if w.isdigit() and int(w) > 100 and int(w) < 1000))
    quote = text.split(". ")[0] if "." in text[:-1] else text
    reply = {"criterion": "disaster_casualties", "evidence_quote": quote, "figures": {"event_kind": "casualties", "amount": n}}
    result, calls = _run(monkeypatch, _dis_article(text), [reply])
    assert result["_t2_gate"]["result"] == "kept" and len(calls) == 2


@pytest.mark.parametrize("name,text", OUTBREAKS, ids=[d[0] for d in OUTBREAKS])
def test_outbreaks_are_rerouted_to_the_health_item_once(monkeypatch, name, text):
    wrong = {"criterion": "disaster_casualties", "evidence_quote": text, "figures": {"event_kind": "outbreak_or_health_statistic", "amount": 1300}}
    right = {"criterion": "breach_or_health_data", "evidence_quote": text, "figures": {"event_kind": "health_data"}}
    result, calls = _run(monkeypatch, _dis_article(text), [wrong, right])
    gate = result["_t2_gate"]
    assert gate["result"] == "kept" and gate["criterion"] == "breach_or_health_data" and gate["repicked"]["criterion"] == "disaster_casualties"
    assert len(calls) == 3
    feedback = calls[2]["messages"][-1]["content"]
    assert "breach_or_health_data" in feedback and "health_data" in feedback


@pytest.mark.parametrize("name,text", OUTBREAKS, ids=[d[0] for d in OUTBREAKS])
def test_an_outbreak_forced_through_the_disaster_item_is_demoted(monkeypatch, name, text):
    wrong = {"criterion": "disaster_casualties", "evidence_quote": text, "figures": {"event_kind": "outbreak_or_health_statistic", "amount": 1300}}
    result, calls = _run(monkeypatch, _dis_article(text), [wrong])  # the repeat answer is the same
    assert result["tier"] == "T3" and result["_t2_gate"]["result"] == "demoted_figures" and len(calls) == 3


@pytest.mark.parametrize("name,text", HISTORICAL, ids=[d[0] for d in HISTORICAL])
def test_conflict_and_historical_estimates_do_not_pass_the_disaster_item(name, text):
    item = _item("disaster_casualties")
    for kind in ("conflict_or_historical", "other"):
        assert not check_figures(item, {"event_kind": kind, "amount": 400000}, text)[0]
    assert not check_figures(item, {"event_kind": "outbreak_or_health_statistic", "amount": 1300}, text)[0]


def test_disaster_item_text_names_the_exclusions_and_the_health_path_exists():
    cfg = _real_gate_config()
    item = _item("disaster_casualties")
    for word in ("outbreaks", "epidemics", "armed conflict", "past events"):
        assert word in item.text
    assert item.params["reroute_to"] in {i.id for i in cfg.tiers.T2_gate}
    health = _item("breach_or_health_data")
    assert "health_data" in health.params["free_kinds"]


# -- CEO rule: the current CEO, a confirmed transition, reported as the news ---------------------------------
CEO_CASES = [
    ("current CEO resigns", {"event_kind": "ceo_transition"}, "Chief executive Dana Lee resigned on Monday, the company said.", True),
    ("current CEO fired", {"event_kind": "ceo_transition"}, "The board fired chief executive Sam Ortiz with immediate effect.", True),
    ("successor confirmed", {"event_kind": "ceo_transition"}, "The board named Priya Nair as the next chief executive, succeeding Tom Ellis.", True),
    ("CEO reinstated", {"event_kind": "ceo_transition"}, "The company brings back its founder as chief executive after the board reversed course.", True),
    ("timeline or background", {"event_kind": "not_the_news"}, "A timeline of the scandal: the chief executive resigned last year.", False),
    ("former CEO mentioned", {"event_kind": "not_the_news"}, "The former chief executive, who resigned in 2019, spoke at a conference.", False),
    ("rumour", {"event_kind": "not_the_news"}, "Sources say the chief executive may step down, the company denied it.", False),
    ("other executive", {"event_kind": "other"}, "The chief financial officer resigned on Monday.", False),
]


@pytest.mark.parametrize("name,figures,quote,expected", CEO_CASES, ids=[c[0] for c in CEO_CASES])
def test_ceo_item_needs_a_confirmed_transition_reported_as_the_news(name, figures, quote, expected):
    assert check_figures(_item("ceo_departure"), figures, quote)[0] is expected


def test_ceo_item_text_states_all_conditions():
    text = _item("ceo_departure").text
    for phrase in ("current chief executive", "binding decision on a successor", "major company", "the new development"):
        assert phrase in text
    assert "chair" not in text
