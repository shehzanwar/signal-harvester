"""The House Clerk's yearly disclosure index, and the member roster for party names."""
from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import date, datetime

BASE = "https://disclosures-clerk.house.gov/public_disc"
ROSTER_URL = "https://clerk.house.gov/xml/lists/MemberData.xml"
# A periodic transaction report is type P. A, C, D, H, T, W and X are annual reports,
# candidate reports, extensions and the like.
PTR = "P"


@dataclass(frozen=True)
class Entry:
    doc_id: str
    year: int
    last: str
    first: str
    suffix: str
    state_dst: str
    filed: date

    @property
    def url(self) -> str:
        return f"{BASE}/ptr-pdfs/{self.year}/{self.doc_id}.pdf"


def index_url(year: int) -> str:
    return f"{BASE}/financial-pdfs/{year}FD.zip"


def parse_index(raw: bytes, year: int) -> list[Entry]:
    """The periodic transaction reports in a year's index zip, newest first."""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".xml"))
        root = ET.fromstring(z.read(name).decode("utf-8-sig"))
    found: list[Entry] = []
    for m in root.findall("Member"):
        def g(tag: str, node: ET.Element = m) -> str:
            return (node.findtext(tag) or "").strip()
        if g("FilingType") != PTR or not g("DocID").isdigit():
            continue
        try:
            filed = datetime.strptime(g("FilingDate"), "%m/%d/%Y").date()
            entry_year = int(g("Year") or year)
        except ValueError:
            continue  # no filing date: not a usable line
        found.append(Entry(g("DocID"), entry_year, g("Last"), g("First"), g("Suffix"),
                           g("StateDst"), filed))
    return sorted(found, key=lambda e: (e.filed, e.doc_id), reverse=True)


def parse_roster(raw: bytes) -> dict[str, tuple[str, str]]:
    """{state+district: (last name, party letter)} for the sitting members."""
    root = ET.fromstring(raw)
    out: dict[str, tuple[str, str]] = {}
    for m in root.iter("member"):
        dist = (m.findtext("statedistrict") or "").strip()
        info = m.find("member-info")
        if not dist or info is None:
            continue
        out[dist] = ((info.findtext("lastname") or "").strip(),
                     (info.findtext("party") or "").strip())
    return out
