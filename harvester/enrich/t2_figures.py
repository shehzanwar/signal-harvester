"""Numeric checks for the T2 second pass.

The 8B model reads figures well but does arithmetic and threshold comparisons badly (an article
that says EPS $3.46 vs a $2.94 estimate was answered "no item applies"). So for list items that
contain a number, the second pass asks the model only to copy the raw figures out of the
article, and the thresholds are applied here, in code.

A T2GateItem opts in with `rule` (one of RULES), `figures` (field name -> description shown to
the model) and `params` (thresholds). A missing, null or unparseable figure fails the check:
the story is demoted to T3, never kept on the model's say-so."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from harvester.config import T2GateItem

_SUFFIX = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}


def parse_number(value: Any) -> float | None:
    """A figure as the model wrote it (3.46, "3.46", "$3.46", "14 million", "1,200") as a float,
    or None if it is missing or not a number."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.fullmatch(r"\s*[-+]?[$£€]?\s*(-?\d[\d,]*(?:\.\d+)?)\s*%?\s*([a-zA-Z]*)\s*", str(value))
    if not match:
        return None
    number = float(match.group(1).replace(",", ""))
    suffix = match.group(2).lower()
    if suffix:
        if suffix not in _SUFFIX:
            return None
        number *= _SUFFIX[suffix]
    return number


def _text(figures: dict[str, Any], name: str) -> str:
    value = figures.get(name)
    return str(value).strip().lower().replace(" ", "_") if value is not None else ""


def _gap(item: T2GateItem, figures: dict[str, Any]) -> tuple[float, float] | str:
    """(actual, expected) or the reason a figure is unusable."""
    required_unit = item.params.get("require_unit")
    if required_unit and _text(figures, "unit") != required_unit:
        return f"unit is not {required_unit}"
    actual, expected = parse_number(figures.get("actual")), parse_number(figures.get("expected"))
    if actual is None or expected is None:
        return "actual or expected figure missing"
    return actual, expected


def _relative_gap(item: T2GateItem, figures: dict[str, Any], quote: str = "") -> tuple[bool, str]:
    pair = _gap(item, figures)
    if isinstance(pair, str):
        return False, pair
    actual, expected = pair
    if expected == 0:
        return False, "expected figure is zero"
    gap = abs(actual - expected) / abs(expected)
    threshold = float(item.params["threshold"])
    ok = round(gap, 6) > threshold
    return ok, f"{actual:g} vs {expected:g} is {gap:.1%}; needs more than {threshold:.0%}"


def _abs_gap(item: T2GateItem, figures: dict[str, Any], quote: str = "") -> tuple[bool, str]:
    pair = _gap(item, figures)
    if isinstance(pair, str):
        return False, pair
    actual, expected = pair
    gap = abs(actual - expected)
    threshold = float(item.params["threshold"])
    return round(gap, 6) > threshold, f"{actual:g} vs {expected:g} differs by {gap:g}; needs more than {threshold:g}"


def _data_gap(item: T2GateItem, figures: dict[str, Any], quote: str = "") -> tuple[bool, str]:
    """Economic data release against a stated consensus or prior reading.

    Percent figures need a forecast (not the prior reading) and a gap of more than params.threshold
    points. Any other unit (a count such as payrolls, an index, an amount) passes when the gap to the
    stated forecast or prior reading is more than params.other_rel_threshold of that figure."""
    actual, expected = parse_number(figures.get("actual")), parse_number(figures.get("expected"))
    if actual is None or expected is None:
        return False, "actual or expected figure missing"
    unit = _text(figures, "unit")
    source = _text(figures, "expected_source")
    if unit == "percent":
        if source == "prior":
            return False, "percent figures need a forecast, not the prior reading"
        gap = abs(actual - expected)
        threshold = float(item.params["threshold"])
        return round(gap, 6) > threshold, f"{actual:g} vs {expected:g} differs by {gap:g}; needs more than {threshold:g}"
    if expected == 0:
        return False, "expected figure is zero"
    rel = abs(actual - expected) / abs(expected)
    threshold = float(item.params["other_rel_threshold"])
    return round(rel, 6) > threshold, f"{actual:g} vs {expected:g} ({source or 'forecast'}) is {rel:.1%}; needs more than {threshold:.0%}"


_OTHER_BANK = re.compile(
    r"\b(monetary authority|reserve bank|national bank|bundesbank|banque|banco|bank of (?!england\b|japan\b)\w+)"
)


def _named_major_bank(quote: str, aliases: list[str]) -> str | None:
    """The listed bank (alias) the evidence quote names, or None. The listed bank must be the
    first bank the quote mentions: "The Hong Kong Monetary Authority followed the US Federal
    Reserve" is about the Hong Kong authority, not the Fed."""
    text = " ".join(quote.lower().split())
    found = [(m.start(), alias) for alias in aliases if (m := re.search(rf"\b{re.escape(alias)}\b", text))]
    if not found:
        return None
    start, alias = min(found)
    other = _OTHER_BANK.search(text)
    if other and other.start() < start:
        return None
    return alias


def _decision_surprise(item: T2GateItem, figures: dict[str, Any], quote: str) -> tuple[bool, str]:
    """Emergency action passes. A cut or hike passes whatever was expected if the evidence quote
    names one of params.any_change_banks as the acting bank. Anything else (a hold, or a change
    by a bank the quote does not name) passes only if the article says a different decision was
    expected; no stated expectation fails."""
    decision, expected = _text(figures, "decision"), _text(figures, "expected_decision")
    if not decision:
        return False, "decision missing"
    if decision == "emergency_action":
        return True, "emergency action"
    bank = _named_major_bank(quote, item.params.get("any_change_banks", [])) if decision in ("cut", "hike") else None
    if bank:
        return True, f"{decision} by {bank} (named in the quote): any change by this bank counts"
    if expected not in ("cut", "hike", "hold"):
        return False, "expected decision missing"
    return decision != expected, f"decided {decision}, expected {expected}"


def _kind_min(item: T2GateItem, figures: dict[str, Any], quote: str = "") -> tuple[bool, str]:
    """The figure named by params.kind_field (default event_kind) is a closed enum. Kinds in
    params.free_kinds pass on their own; params.numeric_kind needs
    amount (x the currency rate, if params.rates is set) of at least params.threshold."""
    kind_field = item.params.get("kind_field", "event_kind")
    kind = _text(figures, kind_field)
    if kind in item.params.get("free_kinds", []):
        return True, f"{kind}"
    if kind != item.params.get("numeric_kind"):
        return False, f"event kind '{kind or 'missing'}' does not qualify"
    amount = parse_number(figures.get("amount"))
    if amount is None:
        return False, "amount missing"
    if item.params.get("abs_amount"):
        amount = abs(amount)
    rates: dict[str, float] = item.params.get("rates") or {}
    if rates:
        rate = rates.get(str(figures.get("currency") or "").strip().upper())
        if rate is None:
            return False, "currency missing or unknown"
        amount *= rate
    threshold = float(item.params["threshold"])
    return amount >= threshold, f"{kind} amount {amount:g}; needs at least {threshold:g}"


RULES: dict[str, Callable[[T2GateItem, dict[str, Any], str], tuple[bool, str]]] = {
    "relative_gap": _relative_gap,
    "abs_gap": _abs_gap,
    "data_gap": _data_gap,
    "decision_surprise": _decision_surprise,
    "kind_min": _kind_min,
}


def check_figures(item: T2GateItem, figures: Any, quote: str | None = None) -> tuple[bool, str]:
    """(passes, reason) for the figures the model returned for `item`. Items without a rule pass.

    `quote` is the evidence quote. If the item has quote_cues (regexes), a story whose
    rule passes is still demoted unless the quote matches one of them: the model picks the
    event kind itself and will label "accused of corruption" as "charged" to fit the item it
    chose, but it cannot make the quote contain words the article does not use. quote=None
    skips the cue check (unit tests of the figure rules alone)."""
    if not item.rule:
        return True, "no numeric rule"
    if item.rule not in RULES:
        raise ValueError(f"unknown T2 gate rule {item.rule!r} on item {item.id}")
    if not isinstance(figures, dict):
        return False, "no figures returned"
    ok, detail = RULES[item.rule](item, figures, quote or "")
    cues = item.quote_cues
    if ok and cues and quote is not None and not any(re.search(cue, quote, re.IGNORECASE) for cue in cues):
        return False, f"{detail}, but the quote has no wording of that event"
    return ok, detail
