"""Which trade lines count towards totals: shares, options and funds bought on a market.

Decided from what the filing says the thing is, its ticker and its name, not from a list of
names. The one exception is upstream: cabinet.py gives some executive-branch stocks a ticker
from the SEC's list of public companies, or from a short reviewed alias table. In order:

1. Typed as a government security, bond or asset-backed security: not counted.
2. Typed as private stock, a partnership or other ownership stake, property or crypto:
   not counted.
3. The name is a debt's ("note", "bond", "due 2030", a coupon with a maturity) and not a
   fund's: not counted.
4. Typed as stock, an option or a mutual or exchange-traded fund: counted.
5. Any other or no type: counted if the line carries a ticker or says "ETF".
6. What is left can't be placed: not counted.

A line that isn't counted stays on the person's screen, marked with why.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

DEBT = "government security or bond"
BACKED = "asset-backed security"
PRIVATE = "private holding or property"
UNPLACED = "type not clear"

# House asset codes, and the Senate's asset types.
_DEBT_KINDS = {"GS", "CS", "Municipal Security", "Corporate Bond"}
_PRIVATE_KINDS = {"PS", "OL", "HN", "PE", "RP", "CT", "Non-Public Stock"}
_MARKET_KINDS = {"ST", "OP", "MF", "EF", "ET", "RS", "Stock", "Stock Option"}
_DEBT_NAME = re.compile(
    r"\bnotes?\b|\bbonds?\b|\bB/E\b|\bdue (?:\d|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b)"
    r"|\d\.\d+ ?%.*\b(?:mat|due)\b|\b(?:mat|due)\b.*\d\.\d+ ?%", re.I)
_FUND_NAME = re.compile(r"\b(?:ETF|fund|iShares|SPDR|Vanguard|trust shares)\b", re.I)


def why_not(line: Mapping[str, Any]) -> str:
    """Why a line isn't counted, or "" when it is."""
    kind, asset = line.get("kind") or "", str(line["asset"])
    if kind in _DEBT_KINDS:
        return DEBT
    if kind == "AB":
        return BACKED
    if kind in _PRIVATE_KINDS:
        return PRIVATE
    if _DEBT_NAME.search(asset) and not _FUND_NAME.search(asset):
        return DEBT
    if kind in _MARKET_KINDS or line.get("ticker") or re.search(r"\bETF\b", asset):
        return ""
    return UNPLACED
