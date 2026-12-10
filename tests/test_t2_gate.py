"""Tests for the T2 second pass (EnrichmentClient._check_t2): mocked HTTP, no server needed."""
from __future__ import annotations

import json

import httpx

from harvester.config import ProfileConfig, load_profile
from harvester.enrich.client import EnrichmentClient, _quote_in_article
from harvester.enrich.t2_figures import check_figures, parse_number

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


def _first_pass(tier: str, summary: str = "A grocer was hit by a cyberattack and shut its online shop after hackers took customer records.") -> str:
    return json.dumps({
        "summary": summary,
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
    result, _ = _enrich(monkeypatch, [_first_pass("T2"), "I think this is notable.", "Still not JSON."])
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


# --- looser quote matching -------------------------------------------------------------------

_PBS_TEXT = (
    "The Department of Justice charged a Chinese CEO with smuggling powerful AI chips made by "
    "Nvidia into China, on behalf of the Singapore-based cloud computing company Megaspeed. "
    "It comes after news broke last month of Jensen Huang\ufffds affair with a former Megaspeed "
    "executive and alleged Chinese intelligence asset. Amna Nawaz discussed the indictment."
)


def test_quote_with_mojibake_in_the_article_matches():
    # the scraped text holds U+FFFD where an apostrophe was; the model copies a plain apostrophe
    quote = "It comes after news broke last month of Jensen Huang's affair with a former Megaspeed executive."
    assert _quote_in_article(quote, _PBS_TEXT)


def test_replacement_character_stands_for_a_letter_too():
    assert _quote_in_article("The caf\u00e9 owner was charged on Monday.", "The caf\ufffd owner was charged on Monday.")


def test_pbs_megaspeed_quote_with_dropped_comma_and_word_matches():
    # real case: the model dropped the comma and wrote "on behalf of" with a changed word order
    quote = (
        "The Department of Justice charged a Chinese CEO with smuggling powerful AI chips made by "
        "Nvidia into China on behalf of the Singapore-based cloud computing company Megaspeed."
    )
    assert _quote_in_article(quote, "DOJ says Chinese CEO helped Megaspeed smuggle Nvidia chips\n" + _PBS_TEXT)


def test_dashes_and_unicode_forms_are_normalized():
    article = "The Singapore\u2011based firm paid \u00a31m \u2014 a record \u2014 to settle."
    assert _quote_in_article("The Singapore-based firm paid \u00a31m - a record - to settle.", article)


def test_quote_matching_does_not_accept_words_spread_over_sentences():
    article = "The grocer shut its online shop. Hackers took records. Police are investigating the breach."
    assert not _quote_in_article("Hackers breached the grocer and Police shut its online shop records.", article)


def test_unrelated_quote_is_still_rejected():
    assert not _quote_in_article("The president signed the bill into law on Monday.", _PBS_TEXT)


def test_t2_kept_when_quote_is_close_but_not_exact(monkeypatch):
    sloppy = "Hackers breached the customer database holding 14 million records."  # one word swapped
    gate_reply = json.dumps({"criterion": "breach_or_health_data", "evidence_quote": sloppy})
    result, _ = _enrich(monkeypatch, [_first_pass("T2"), gate_reply])
    assert result["tier"] == "T2"
    assert result["_t2_gate"]["result"] == "kept"


# --- numeric items: the model copies figures, code applies the thresholds ----------------------

_MS_TEXT = (
    "Morgan Stanley on Wednesday posted record revenue and profit for the second quarter, driven by a "
    "69% surge in equities trading revenue.\nHere's what the company reported:\n"
    "- Earnings per share: $3.46 vs. $2.94 LSEG estimate\n- Revenue: $21.35 billion vs. $19.64 billion estimate\n"
    "The company said profit jumped 58% from a year earlier to $5.58 billion."
)


def _real_gate_config() -> ProfileConfig:
    cfg = load_profile("configs/profiles/daily-briefing.yaml")
    cfg.llm.base_url = "http://localhost:11435/v1"
    cfg.tiers.T2_gate_enabled = True
    return cfg


def _enrich_real_gate(monkeypatch, article: dict, gate_reply: dict):
    cfg = _real_gate_config()
    summary = f"{article['title']}, reported on the day, with the details given in the article text."
    replies = [_first_pass("T2", summary), json.dumps(gate_reply)]
    calls: list[dict] = []

    def fake_post(url, json=None, timeout=None):  # noqa: A002
        calls.append(json)
        return _resp(replies[len(calls) - 1])

    monkeypatch.setattr(httpx, "post", fake_post)
    return EnrichmentClient(cfg).enrich(article, cfg), calls


def _item(item_id: str):
    return next(i for i in _real_gate_config().tiers.T2_gate if i.id == item_id)


def test_morgan_stanley_eps_beat_of_17_7_percent_is_kept(monkeypatch):
    article = {"id": "ms", "title": "Morgan Stanley posts record quarterly revenue and profit", "extracted_text": _MS_TEXT}
    reply = {
        "criterion": "earnings_surprise",
        "evidence_quote": "Earnings per share: $3.46 vs. $2.94 LSEG estimate",
        "figures": {"actual": 3.46, "expected": 2.94},
    }
    result, calls = _enrich_real_gate(monkeypatch, article, reply)
    assert result["tier"] == "T2"
    assert result["_t2_gate"]["result"] == "kept"
    assert "17.7%" in result["_t2_gate"]["figures_detail"]
    # the model is told to copy figures, not compute them
    assert "never calculate" in calls[1]["messages"][0]["content"].lower()
    assert "actual =" in calls[1]["messages"][0]["content"]


def test_earnings_beat_of_exactly_10_percent_is_demoted():
    ok, _ = check_figures(_item("earnings_surprise"), {"actual": 1.10, "expected": 1.00})
    assert not ok
    ok, _ = check_figures(_item("earnings_surprise"), {"actual": "$1.12", "expected": "$1.00"})
    assert ok


def test_missile_launch_with_zero_casualties_is_demoted(monkeypatch):
    article = {
        "id": "nk",
        "title": "North Korea fires multiple short-range ballistic missiles",
        "extracted_text": "North Korea fired several short-range ballistic missiles into the sea on Tuesday, "
        "South Korea's military said. No casualties or damage were reported.",
    }
    reply = {
        "criterion": "conflict_escalation",
        "evidence_quote": "North Korea fired several short-range ballistic missiles into the sea on Tuesday",
        "figures": {"event_kind": "casualties", "amount": 0},
    }
    result, _ = _enrich_real_gate(monkeypatch, article, reply)
    assert result["tier"] == "T3"
    assert result["_t2_gate"]["result"] == "demoted_figures"
    assert result["tier_rationale"].startswith("T2 not confirmed (conflict_escalation:")


def test_conflict_casualties_threshold_and_free_kinds():
    item = _item("conflict_escalation")
    assert check_figures(item, {"event_kind": "casualties", "amount": 100})[0]
    assert not check_figures(item, {"event_kind": "casualties", "amount": 99})[0]
    assert check_figures(item, {"event_kind": "ceasefire_signed", "amount": None})[0]
    assert not check_figures(item, {"event_kind": "other", "amount": 500})[0]


def test_in_line_fed_decision_is_demoted(monkeypatch):
    article = {
        "id": "fed",
        "title": "Fed holds rates steady as expected",
        "extracted_text": "The Federal Reserve held interest rates steady on Wednesday, as markets widely expected.",
    }
    reply = {
        "criterion": "rate_surprise",
        "evidence_quote": "The Federal Reserve held interest rates steady on Wednesday, as markets widely expected.",
        "figures": {"decision": "hold", "expected_decision": "hold"},
    }
    result, _ = _enrich_real_gate(monkeypatch, article, reply)
    assert result["tier"] == "T3"
    assert result["_t2_gate"]["result"] == "demoted_figures"


def test_central_bank_surprises_are_kept():
    item = _item("rate_surprise")
    assert check_figures(item, {"decision": "hold", "expected_decision": "cut"})[0]
    assert check_figures(item, {"decision": "emergency_action", "expected_decision": None})[0]
    assert not check_figures(item, {"decision": "cut", "expected_decision": None})[0]  # expectation missing


def test_economic_data_needs_a_gap_over_0_3_points_in_percent():
    item = _item("data_surprise")
    assert check_figures(item, {"actual": 3.5, "expected": 3.1, "unit": "percent"})[0]
    assert not check_figures(item, {"actual": 3.4, "expected": 3.1, "unit": "percent"})[0]  # exactly 0.3
    assert not check_figures(item, {"actual": 250, "expected": 150, "unit": "other"})[0]


def test_transfer_fee_converted_in_code_and_other_sports_kinds_pass():
    item = _item("sports_major")
    assert check_figures(item, {"event_kind": "transfer", "amount": 117, "currency": "GBP"})[0]
    assert not check_figures(item, {"event_kind": "transfer", "amount": 48, "currency": "GBP"})[0]
    assert not check_figures(item, {"event_kind": "transfer", "amount": 55, "currency": "EUR"})[0]  # 46.75m pounds
    assert check_figures(item, {"event_kind": "transfer", "amount": 60, "currency": "EUR"})[0]  # 51m pounds
    assert not check_figures(item, {"event_kind": "transfer", "amount": 90, "currency": "JPY"})[0]
    assert check_figures(item, {"event_kind": "championship_result"})[0]


def test_breach_needs_10_million_people_unless_a_service_was_shut_down():
    item = _item("breach_or_health_data")
    assert check_figures(item, {"event_kind": "breach", "amount": "14 million"})[0]
    assert not check_figures(item, {"event_kind": "breach", "amount": 2_000_000})[0]
    assert check_figures(item, {"event_kind": "service_shutdown", "amount": None})[0]


def test_missing_or_unparseable_figures_demote():
    item = _item("earnings_surprise")
    assert not check_figures(item, None)[0]
    assert not check_figures(item, {"actual": 3.46})[0]
    assert not check_figures(item, {"actual": "n/a", "expected": 2.94})[0]
    assert not check_figures(item, {"actual": True, "expected": 2.94})[0]


def test_parse_number_handles_the_forms_models_write():
    assert parse_number("$3.46") == 3.46
    assert parse_number("1,200") == 1200
    assert parse_number("14 million") == 14_000_000
    assert parse_number("21.35 billion") == 21.35e9
    assert parse_number("3.1%") == 3.1
    assert parse_number(None) is None
    assert parse_number("about 3") is None


def test_item_without_a_rule_keeps_on_item_and_quote_alone(monkeypatch):
    gate_reply = json.dumps({"criterion": "breach_or_health_data", "evidence_quote": _QUOTE})
    result, _ = _enrich(monkeypatch, [_first_pass("T2"), gate_reply])  # test list items have no rule
    assert result["tier"] == "T2"


# --- top court rulings, attacks on leaders, wider central-bank rule, malformed-reply retry --------

_SCOTUS_RULING = (
    "In a 9-0 decision today, the Supreme Court adopted a broad definition of the word consumer in a 1988 law "
    "that protects the privacy of customers who buy goods or services from video providers. The court ruled "
    "against media giant Paramount, which argued for a narrow definition of consumer."
)
_SCOTUS_ARGUMENT = (
    "WASHINGTON (AP) - The Supreme Court wrestled Tuesday with a strict Arizona law that requires proof of "
    "citizenship for voter registration. The high court heard arguments in an appeal from the Republican "
    "National Committee after lower courts found the provisions ran afoul of federal voting laws."
)
_COLOMBIA = (
    "Colombian President Abelardo De La Espriella said on Wednesday that a drone attack in the southwestern "
    "city of Pasto, which killed one person, appeared to have been directed at him. He called the incident "
    "a terrorist attack and said the drone missed the helicopter assigned for his travel in the city."
)


def test_supreme_court_9_0_ruling_is_kept(monkeypatch):
    article = {"id": "sc", "title": "Supreme Court's 9-0 ruling against Paramount helps users fight privacy violations",
               "extracted_text": _SCOTUS_RULING}
    reply = {"criterion": "top_court_ruling", "evidence_quote": "In a 9-0 decision today, the Supreme Court adopted a broad "
             "definition of the word consumer in a 1988 law that protects the privacy of customers who buy goods or services from video providers.",
             "figures": {"event_kind": "final_ruling"}}
    result, _ = _enrich_real_gate(monkeypatch, article, reply)
    assert result["tier"] == "T2"
    assert result["_t2_gate"]["result"] == "kept"


def test_supreme_court_oral_argument_is_demoted(monkeypatch):
    article = {"id": "sa", "title": "Supreme Court hears RNC appeal over Arizona citizenship proof",
               "extracted_text": _SCOTUS_ARGUMENT}
    reply = {"criterion": "top_court_ruling",
             "evidence_quote": "The Supreme Court wrestled Tuesday with a strict Arizona law that requires proof of citizenship for voter registration.",
             "figures": {"event_kind": "oral_argument"}}
    result, _ = _enrich_real_gate(monkeypatch, article, reply)
    assert result["tier"] == "T3"
    assert result["_t2_gate"]["result"] == "demoted_figures"
    # a model that names the item but gives no kind is demoted as well
    assert not check_figures(_item("top_court_ruling"), {})[0]
    assert not check_figures(_item("top_court_ruling"), {"event_kind": "lower_court"})[0]


def test_colombia_president_drone_attack_is_kept_with_one_death(monkeypatch):
    article = {"id": "co", "title": "Colombia president says he was targeted by drone strike", "extracted_text": _COLOMBIA}
    reply = {"criterion": "leader_attack",
             "evidence_quote": "Colombian President Abelardo De La Espriella said on Wednesday that a drone attack in the southwestern city of Pasto, which killed one person, appeared to have been directed at him.",
             "figures": {"event_kind": "attack_on_leader"}}
    result, _ = _enrich_real_gate(monkeypatch, article, reply)
    assert result["tier"] == "T2"
    assert result["_t2_gate"]["result"] == "kept"
    assert not check_figures(_item("leader_attack"), {"event_kind": "other"})[0]


def test_expected_fed_hike_is_kept_even_when_the_expected_decision_is_missing():
    item = _item("rate_surprise")
    assert check_figures(item, {"bank": "Federal Reserve", "decision": "hike", "expected_decision": None})[0]
    assert check_figures(item, {"bank": "the Fed", "decision": "cut"})[0]
    assert check_figures(item, {"bank": "European Central Bank", "decision": "hike", "expected_decision": "hike"})[0]
    assert check_figures(item, {"bank": "Bank of Japan", "decision": "hike"})[0]
    assert check_figures(item, {"bank": "Bank of England", "decision": "cut"})[0]


def test_hong_kong_follow_on_hike_is_demoted(monkeypatch):
    article = {"id": "hk", "title": "Hong Kong Follows Fed Rate Hike, Testing Property Rebound",
               "extracted_text": "The Hong Kong Monetary Authority followed the US Federal Reserve in raising interest rates "
               "for the second time in three months, a move that adds pressure on banks and a property market recovery."}
    reply = {"criterion": "rate_surprise",
             "evidence_quote": "The Hong Kong Monetary Authority followed the US Federal Reserve in raising interest rates for the second time in three months",
             "figures": {"bank": "Hong Kong Monetary Authority", "decision": "hike", "expected_decision": None}}
    result, _ = _enrich_real_gate(monkeypatch, article, reply)
    assert result["tier"] == "T3"
    assert result["_t2_gate"]["result"] == "demoted_figures"


def test_other_banks_and_holds_still_need_a_stated_surprise():
    item = _item("rate_surprise")
    assert not check_figures(item, {"bank": "Federal Reserve", "decision": "hold", "expected_decision": "hold"})[0]
    assert not check_figures(item, {"bank": "Federal Reserve", "decision": "hold", "expected_decision": None})[0]
    assert check_figures(item, {"bank": "Federal Reserve", "decision": "hold", "expected_decision": "cut"})[0]
    assert check_figures(item, {"bank": "Reserve Bank of Australia", "decision": "hike", "expected_decision": "hold"})[0]
    assert not check_figures(item, {"bank": "Reserve Bank of Australia", "decision": "hike", "expected_decision": "hike"})[0]
    assert check_figures(item, {"bank": "Swiss National Bank", "decision": "emergency_action"})[0]
    assert not check_figures(item, {"bank": "Feddan Bank", "decision": "hike", "expected_decision": None})[0]  # not the Fed


def test_malformed_gate_reply_is_retried_once_and_then_used(monkeypatch):
    good = json.dumps({"criterion": "breach_or_health_data", "evidence_quote": _QUOTE})
    result, calls = _enrich(monkeypatch, [_first_pass("T2"), '{"criterion": "breach_or_health_data" "evidence_quote":', good])
    assert result["tier"] == "T2"
    assert result["_t2_gate"]["result"] == "kept"
    assert len(calls) == 3
    # the retry shows the model its bad reply and the parse error
    roles = [m["role"] for m in calls[2]["messages"]]
    assert roles[-2:] == ["assistant", "user"]
    assert "invalid" in calls[2]["messages"][-1]["content"].lower()


def test_malformed_gate_reply_twice_keeps_t2(monkeypatch):
    result, calls = _enrich(monkeypatch, [_first_pass("T2"), "not json", '{"criterion": '])
    assert result["tier"] == "T2"
    assert result["_t2_gate"]["result"] == "error"
    assert len(calls) == 3


def test_text_after_the_json_object_is_ignored(monkeypatch):
    reply = json.dumps({"criterion": "none", "evidence_quote": ""}) + '\n{"note": "second object"}'
    result, calls = _enrich(monkeypatch, [_first_pass("T2"), reply])
    assert result["tier"] == "T3"  # parsed on the first try: no retry call
    assert len(calls) == 2
