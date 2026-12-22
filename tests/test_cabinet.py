"""Open Cabinet's files: which rows are kept, and what happens when the files go wrong. All made up."""
from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import pytest

from harvester.config import ProfileConfig, load_profile
from harvester.disclosures import cabinet, web

NOW = datetime(2027, 3, 1, 14, tzinfo=UTC)
PROFILE = Path(__file__).parent.parent / "configs" / "profiles" / "daily-briefing.yaml"
URL = "https://extapps2.oge.gov/201/Presiden.nsf/PAS+Index/AB1/$FILE/Pat Example (2).pdf"


SEC = {str(n): {"cik_str": cik, "ticker": tick, "title": title} for n, (cik, tick, title) in enumerate([
    (1, "EXM", "EXAMPLE CO"), (2, "ONE", "Widget Holdings, Inc. /DE/"), (2, "ONE-PA", "Widget Holdings, Inc. /DE/"),
    (3, "TWA", "Twin Corp"), (4, "TWB", "Twin Inc."),
])}


def row(**more: str) -> dict[str, str]:
    base = {name: "" for name in sorted(cabinet._COLUMNS)}
    base.update(official_name="Example, Pat, Jr.", official_title="Secretary", description="Example Co",
                ticker="EXM", type="Purchase", date="2027-02-01", amount_range="$1,001-$15,000",
                late_filing="no", source_filing_url=URL, verificationState="checked",
                instrument_type="common_stock", historical_report="no", source_kind="278-T")
    return {**base, **more}


def sheet(rows: list[dict[str, str]], columns: list[str] | None = None) -> str:
    out = io.StringIO()
    out.write('# How these rows were checked, in words.\n')
    writer = csv.DictWriter(out, columns or sorted(cabinet._COLUMNS), extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


class Site:
    """Answers by path, with an ETag, and says 304 to the one it gave."""

    def __init__(self, text: str, posted: str = "2027-02-20") -> None:
        self.files = {
            "/data/all-transactions.csv": text,
            "/tbrown034/open-cabinet/main/data/meta/sources/sec-company-tickers.json": json.dumps(SEC),
            "/tbrown034/open-cabinet/main/data/meta/officials-index.json": json.dumps(
                {"officials": [{"name": "Example, Pat, Jr.", "slug": "example-pat", "party": "R"}]}),
            "/tbrown034/open-cabinet/main/data/officials/example-pat.json": json.dumps(
                {"sourceFilings": [{"url": URL, "date": posted}]}),
        }
        self.asked: list[str] = []
        self.cookies: dict[str, str] = {}

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        path = urlsplit(url).path
        self.asked.append(path.rsplit("/", 1)[-1])
        body = self.files.get(path)
        if body is None:
            return SimpleNamespace(status_code=404, content=b"", url=url, headers={})
        tag = f'"{hash(body)}"'
        same = kwargs.get("headers", {}).get("If-None-Match") == tag
        return SimpleNamespace(
            status_code=304 if same else 200, content=b"" if same else body.encode(), url=url,
            headers={"ETag": tag, "Last-Modified": "Sun, 28 Feb 2027 02:00:00 GMT"})


@pytest.fixture
def cfg() -> ProfileConfig:
    conf = load_profile(PROFILE)
    conf.oge_trades.enabled = True
    conf.oge_trades.lookback_days = 184
    return conf


def read(cfg: ProfileConfig, site: Site, path: Path, days: int = 0) -> dict[str, Any]:
    quick = web.Web(site, sleep=lambda s: None)
    return cabinet.collect(cfg, now=NOW + timedelta(days=days), web=quick, state_path=path)


@pytest.mark.parametrize("bad", [
    {"date": "2027-13-01"}, {"date": "2028-01-01"}, {"date": ""}, {"amount_range": "$5-$10"},
    {"amount_range": ""}, {"type": "Unstated"}, {"source_filing_url": "https://elsewhere.example/a.pdf"},
    {"description": " "}, {"verificationState": "one_model_only"}, {"late_filing": "maybe"},
])
def test_a_row_with_any_unclear_field_is_dropped_and_counted(bad: dict[str, str]) -> None:
    good, dropped = cabinet.parse(sheet([row(), row(**bad)]), date(2027, 3, 1))
    assert (len(good), dropped) == (1, 1)


def test_annual_report_rows_and_old_disclosures_are_left_alone() -> None:
    good, dropped = cabinet.parse(
        sheet([row(source_kind="annual-278e"), row(historical_report="yes")]), date(2027, 3, 1))
    assert (good, dropped) == ([], 0)


def test_a_missing_ticker_comes_from_the_same_company_elsewhere_in_the_file() -> None:
    good, _ = cabinet.parse(sheet([
        row(description="EXAMPLE CO INC CLASS A", ticker=""),
        row(description="Example Company", source_kind="annual-278e"),
        row(description="Example Software, Inc. (a private firm)", ticker=""),
    ]), date(2027, 3, 1))
    assert [(r["ticker"], r["kind"]) for r in good] == [("EXM", "ST"), (None, None)]


def test_a_filing_has_its_posting_date_and_a_link_to_the_pdf(cfg: ProfileConfig, tmp_path: Path) -> None:
    found = read(cfg, Site(sheet([row(), row(type="Sale (Partial)", date="2027-02-02")])), tmp_path / "s.json")
    [filing] = found["filings"]
    assert (filing["member"], filing["public"], filing["party"]) == ("Pat Example Jr.", "2027-02-20", "R")
    assert filing["url"].endswith("Pat%20Example%20(2).pdf")
    assert [(x["action"], x["partial"], x["days"], x["amount"]) for x in filing["lines"]] == [
        ("sell", True, 18, "$1,001 - $15,000"), ("buy", False, 19, "$1,001 - $15,000")]
    assert (found["source"], found["as_of"]) == ("Open Cabinet", "2027-02-28")


def test_it_asks_once_a_day_and_only_for_what_changed(cfg: ProfileConfig, tmp_path: Path) -> None:
    site, path = Site(sheet([row()])), tmp_path / "s.json"
    read(cfg, site, path)
    assert site.asked == [
        "officials-index.json", "sec-company-tickers.json", "all-transactions.csv", "example-pat.json"]
    site.asked = []
    read(cfg, site, path)
    assert site.asked == []
    assert len(read(cfg, site, path, days=1)["filings"]) == 1
    assert site.asked == ["officials-index.json", "sec-company-tickers.json", "all-transactions.csv"]


@pytest.mark.parametrize("broken", [
    None,  # the file is gone
    "a warning page",
    sheet([row()], columns=["official_name", "date"]),
    sheet([row()]),  # one row where there were ten
])
def test_a_missing_changed_or_shrunken_file_keeps_the_last_good_copy(
        cfg: ProfileConfig, tmp_path: Path, broken: str | None) -> None:
    path = tmp_path / "s.json"
    read(cfg, Site(sheet([row(date=f"2027-02-{d:02d}") for d in range(1, 11)])), path)
    site = Site(broken or "")
    if broken is None:
        del site.files["/data/all-transactions.csv"]
    found = read(cfg, site, path, days=1)
    assert found["filings"][0]["total"] == 10
    assert found["as_of"] == "2027-02-28"


def test_nothing_ever_read_is_said_rather_than_shown_empty(cfg: ProfileConfig, tmp_path: Path) -> None:
    site = Site("")
    site.files.clear()
    with pytest.raises(web.FetchError):
        read(cfg, site, tmp_path / "s.json")


def test_a_row_two_models_agree_on_is_kept_and_says_so() -> None:
    good, dropped = cabinet.parse(sheet([row(), row(verificationState="two_models_agree")]), date(2027, 3, 1))
    assert ([r["note"] for r in good], dropped) == (["", cabinet.TWO_READS], 0)


def test_a_stock_without_a_ticker_is_placed_only_by_an_exact_single_name_or_an_alias() -> None:
    listed = cabinet.listed_names(SEC)
    names = ["WIDGET HOLDINGS INC CLASS A", "Twin Corp", "Widget", "FIDELITY NATL INFORMATION"]
    rows = [row(description=n, ticker="") for n in names]
    rows.append(row(description="Widget Holdings", ticker="", instrument_type="private"))
    good, _ = cabinet.parse(sheet(rows), date(2027, 3, 1), listed)
    assert [r["ticker"] for r in good] == ["ONE", None, None, "FIS", None]
