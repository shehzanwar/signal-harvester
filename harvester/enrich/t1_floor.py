"""A floor under the T2 second pass for stories whose first-pass rationale argues T1-level facts.

The second pass exists to pull down over-generous T2s, but a first-pass T2 whose own rationale cites
a T1-level criterion (a mass-casualty disaster, a $10B+ deal, an exploited zero-day) is more likely
a story that deserved more than T2 than one that deserved less. Those stories are never demoted
below T2. The rule is deliberately narrow: the rationale must cite the criterion AND the article
text must contain the number or term that the criterion needs, so a model that merely says
"mass casualties" about two deaths does not get a free pass.

    t1_floor(rationale, article_text) -> a short reason, or None
"""
from __future__ import annotations

import re

_NEGATION = re.compile(
    r"not T1|does not meet T1|T1 requires|T1 criteri\w+ as it lacks|no change in governing|without a change in governing",
    re.IGNORECASE,
)
_DISASTER_CUE = re.compile(r"mass[- ]casualt|death toll|natural disaster", re.IGNORECASE)
_DEAL_CUE = re.compile(r"acquisition above|above \$?10\s?B|\$10\s?B", re.IGNORECASE)
_ZERO_DAY_CUE = re.compile(r"zero[- ]day", re.IGNORECASE)
_DEATHS = (
    re.compile(r"(\d[\d,]*)\s+(?:\w+\s+)?(?:dead|killed|deaths|died|fatalities|lives)", re.IGNORECASE),
    re.compile(r"death toll[^.\d]{0,60}(\d[\d,]*)", re.IGNORECASE),
)
_BIG_MONEY = re.compile(r"[$£€]\s?(\d+(?:\.\d+)?)\s?(billion|bn|b)\b", re.IGNORECASE)

MIN_DEATHS = 100
MIN_DEAL_BILLIONS = 10.0


def _max_deaths(text: str) -> int:
    best = 0
    for pattern in _DEATHS:
        for m in pattern.finditer(text):
            try:
                best = max(best, int(m.group(1).replace(",", "")))
            except ValueError:
                continue
    return best


def _max_billions(text: str) -> float:
    return max((float(m.group(1)) for m in _BIG_MONEY.finditer(text)), default=0.0)


def t1_floor(rationale: str, article_text: str) -> str | None:
    """Why this story must not be demoted below T2, or None if no floor applies."""
    if not rationale or _NEGATION.search(rationale):
        return None
    if _DISASTER_CUE.search(rationale):
        deaths = _max_deaths(article_text)
        if deaths >= MIN_DEATHS:
            return f"rationale cites a mass-casualty disaster and the article reports {deaths} deaths"
    if _DEAL_CUE.search(rationale):
        billions = _max_billions(article_text)
        if billions >= MIN_DEAL_BILLIONS:
            return f"rationale cites a $10B+ deal and the article reports {billions:g} billion"
    if _ZERO_DAY_CUE.search(rationale) and _ZERO_DAY_CUE.search(article_text):
        return "rationale cites an exploited zero-day and the article mentions one"
    return None
