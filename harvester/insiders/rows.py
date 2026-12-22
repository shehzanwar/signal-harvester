"""Check every field of a Form4API transaction before any of it is used."""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Any

_TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")
_ACCESSION = re.compile(r"^\d{10}-\d{2}-\d{6}$")
_CIK = re.compile(r"^\d{10}$")
# Not the company's ordinary shares: preferred stock and debt are financings, not a view on them.
_NOT_SHARES = re.compile(r"prefer|\bnotes?\b|debenture|\bbonds?\b|warrant", re.IGNORECASE)
_SEC = re.compile(r"^https://www\.sec\.gov/Archives/edgar/data/(\d+)/")


class BadRow(ValueError):
    """Why one row was left out."""


def _text(row: dict[str, Any], key: str, *, required: bool = True, limit: int = 200) -> str:
    value = row.get(key)
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
        raise BadRow(key)
    return " ".join(value.split())


def _number(row: dict[str, Any], key: str, *, high: float) -> float:
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BadRow(key)
    if not math.isfinite(value) or not 0 < value <= high:
        raise BadRow(key)
    return float(value)


def _flag(row: dict[str, Any], key: str) -> bool:
    value = row.get(key)
    if not isinstance(value, bool):
        raise BadRow(key)
    return value


def _day(row: dict[str, Any], key: str) -> date:
    try:
        return date.fromisoformat(_text(row, key, limit=40)[:10])
    except ValueError:
        raise BadRow(key) from None


def trade(row: Any, *, code: str, filed_on: date) -> dict[str, Any]:
    """The fields we keep for one row of an open-market, unplanned, non-derivative trade."""
    if not isinstance(row, dict):
        raise BadRow("row")
    # The query asks for these; a row that says otherwise means the filter wasn't applied.
    if row.get("transactionCode") != code:
        raise BadRow("transactionCode")
    if _flag(row, "is10b5Plan"):
        raise BadRow("is10b5Plan")
    if _flag(row, "isDerivative"):
        raise BadRow("isDerivative")
    if row.get("valueQuality") is not None:
        raise BadRow("valueQuality")  # the source doubts the filer's own numbers
    if _NOT_SHARES.search(_text(row, "securityTitle", limit=300)):
        raise BadRow("securityTitle")
    ticker = _text(row, "ticker", limit=12).upper()
    if not _TICKER.match(ticker) or ticker in ("NONE", "N/A"):
        raise BadRow("ticker")  # unlisted funds file Form 4s too
    accession, cik = _text(row, "accessionNumber"), _text(row, "insiderCik")
    if not _ACCESSION.match(accession):
        raise BadRow("accessionNumber")
    if not _CIK.match(cik):
        raise BadRow("insiderCik")
    link = _SEC.match(_text(row, "documentUrl", limit=300))
    if not link:
        raise BadRow("documentUrl")
    filed, traded = _day(row, "filedAt"), _day(row, "transactionDate")
    if filed != filed_on:
        raise BadRow("filedAt")
    if traded > filed:
        raise BadRow("transactionDate")
    after = row.get("sharesOwnedAfter")
    if after is not None and (isinstance(after, bool) or not isinstance(after, (int, float))):
        raise BadRow("sharesOwnedAfter")
    direct = row.get("directIndirect")
    if direct not in ("D", "I"):
        raise BadRow("directIndirect")
    return {
        "ticker": ticker,
        "company": _text(row, "companyName"),
        "who": _text(row, "insiderName"),
        "cik": cik,
        "title": _text(row, "insiderTitle", required=False),
        "director": _flag(row, "isDirector"),
        "officer": _flag(row, "isOfficer"),
        "ten": _flag(row, "is10PctOwner"),
        "code": code,
        "shares": _number(row, "sharesAmount", high=5e9),
        "price": _number(row, "pricePerShare", high=1e6),
        "after": None if after is None else float(after),
        "direct": direct,
        "joint": row.get("jointDuplicateOf") is not None,
        "traded": traded.isoformat(),
        "filed": filed.isoformat(),
        "accession": accession,
        # The filing's index page reads better on a phone than the raw XML the source links.
        "url": (f"https://www.sec.gov/Archives/edgar/data/{link.group(1)}/"
                f"{accession.replace('-', '')}/{accession}-index.htm"),
    }
