"""Read a typed periodic transaction report into lines, or say it can't be read.

The Clerk's electronic reports are PDFs with a text layer laid out as a table. Paper
reports are scanned pictures with no text at all. We take every word with its position
(poppler's `pdftotext -tsv`) and read each table column by where it sits, because the
plain text mixes a wrapped asset name with the next column. A report is only used whole:
if any row, or the count of rows, is not clear, nothing from it is guessed.
"""
from __future__ import annotations

import csv
import io
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

_DATE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
_AMOUNT = re.compile(r"^(\$[\d,]+ - \$[\d,]+|Over \$[\d,]+)$")
_TICKER = re.compile(r"\(([A-Z][A-Z0-9.\-]{0,9})\)")
_KIND = re.compile(r"\[([A-Z]{2})\]")
# The small labelled lines under each row: Filing Status, Subholding Of, Description, Comments.
_DETAIL = re.compile(r"^(?:F S|S O|[DCL])\s*:")
_ACTIONS = {"P": "buy", "S": "sell", "S (partial)": "sell", "E": "exchange"}


class PdfToolMissing(RuntimeError):
    """No poppler pdftotext that can give word positions."""


@dataclass
class Line:
    asset: str
    ticker: str | None
    asset_kind: str | None
    action: str  # buy, sell or exchange
    partial: bool
    amount: str
    traded: date
    notified: date
    owner: str
    detail: str


@dataclass
class Report:
    doc_id: str
    member_name: str
    state_dst: str
    amended: bool
    lines: list[Line] = field(default_factory=list)


def find_tool(configured: str | None = None) -> str:
    """pdftotext from the config, PDFTOTEXT, the PATH, or poppler installed with winget."""
    for cand in (configured, os.environ.get("PDFTOTEXT"), shutil.which("pdftotext")):
        if cand and _supports_tsv(cand):
            return cand
    base = os.environ.get("LOCALAPPDATA")
    if base:
        for path in sorted((Path(base) / "Microsoft" / "WinGet" / "Packages").glob(
                "*Poppler*/**/pdftotext.exe")):
            if _supports_tsv(str(path)):
                return str(path)
    raise PdfToolMissing("pdftotext (poppler 22 or newer) was not found; "
                         "set house_trades.pdftotext or PDFTOTEXT")


def _supports_tsv(tool: str) -> bool:
    try:
        done = subprocess.run([tool, "-h"], capture_output=True, text=True, timeout=20,
                              encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return "-tsv" in (done.stdout + done.stderr)


def words(tool: str, pdf: bytes) -> list[list[tuple[float, float, str]]]:
    """Per page, every word as (left, top, text)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "report.pdf"
        path.write_bytes(pdf)
        done = subprocess.run([tool, "-tsv", str(path), "-"], capture_output=True, timeout=120,
                              check=False)
    if done.returncode != 0:
        return []  # damaged file: treated as one that can't be read
    rows = csv.DictReader(io.StringIO(done.stdout.decode("utf-8", errors="replace")),
                          delimiter="\t", quoting=csv.QUOTE_NONE)
    pages: dict[int, list[tuple[float, float, str]]] = {}
    for r in rows:
        text = (r.get("text") or "").strip()
        if r.get("level") == "5" and text:
            pages.setdefault(int(r["page_num"]), []).append(
                (float(r["left"]), float(r["top"]), text))
    return [pages[k] for k in sorted(pages)]


def _lines(page: list[tuple[float, float, str]]) -> list[list[tuple[float, str]]]:
    """Words of one page gathered into lines by height, each left to right."""
    out: list[list[tuple[float, str]]] = []
    tops: list[float] = []
    for left, top, text in sorted(page, key=lambda w: (w[1], w[0])):
        if tops and abs(top - tops[-1]) <= 2.5:
            out[-1].append((left, text))
        else:
            out.append([(left, text)])
            tops.append(top)
    return [sorted(line) for line in out]


def _date(text: str) -> date | None:
    try:
        return datetime.strptime(text, "%m/%d/%Y").date()
    except ValueError:
        return None


def read(tool: str, pdf: bytes, doc_id: str) -> Report | None:
    """The report's lines; None when it is not a typed report we can read in full."""
    pages = words(tool, pdf)
    if not pages:
        return None
    head = " ".join(t for _, _, t in pages[0])
    if f"#{doc_id}" not in head.replace(" ", ""):
        return None  # a scan, or a different kind of document

    member, state = "", ""
    cols: dict[str, float] = {}
    rows: list[list[list[tuple[float, str]]]] = []
    markers = 0
    for page in pages:
        lines = _lines(page)
        for line in lines:
            toks = [t for _, t in line]
            text = " ".join(toks)
            if toks[0] == "Name:":
                member = " ".join(toks[1:])
            elif toks[0] == "State/District:":
                state = toks[1] if len(toks) > 1 else ""
            if "Owner" in toks and "Asset" in toks:
                cols = {"owner": _x(line, "Owner"), "asset": _x(line, "Asset"),
                        "type": _x(line, "Transaction"), "traded": _x(line, "Date"),
                        "notified": _x(line, "Notification"), "amount": _x(line, "Amount"),
                        "cap": _x(line, "Cap.")}
                continue
            if not cols:
                continue
            if set(toks) <= {"Type", "Date", "Gains", ">", "$200?"}:
                continue  # the second and third lines of the column heading
            if line[0][0] < cols["owner"] - 8:
                continue  # a section heading or the footnote: not part of any row
            anchor = any(_DATE.match(t) and abs(x - cols["traded"]) < 8 for x, t in line)
            if anchor:
                rows.append([line])
            elif rows:
                rows[-1].append(line)
            if text.startswith("F S") and _DETAIL.match(text):
                markers += 1
    if not cols or not member or not rows or markers != len(rows):
        return None

    report = Report(doc_id, _name(member), state, amended=_amended(head))
    for row in rows:
        parsed = _row(row, cols)
        if parsed is None:
            return None  # one unclear row: none of the report is guessed
        report.lines.append(parsed)
    return report


def _x(line: list[tuple[float, str]], word: str) -> float:
    return next(x for x, t in line if t == word)


def _amended(head: str) -> bool:
    return bool(re.search(r"\bamend(?:ed|ment)\b", head, re.I))


def _name(raw: str) -> str:
    return re.sub(r"^(?:Hon\.|Mr\.|Mrs\.|Ms\.|Dr\.)\s*", "", raw).strip()


def _row(row: list[list[tuple[float, str]]], c: dict[str, float]) -> Line | None:
    first = row[0]
    owner = " ".join(t for x, t in first if x < c["asset"] - 3)
    kind = " ".join(t for x, t in first if c["type"] - 3 <= x < c["traded"] - 3)
    traded = _date(next((t for x, t in first if c["traded"] - 3 <= x < c["notified"] - 3), ""))
    notified = _date(next((t for x, t in first if c["notified"] - 3 <= x < c["amount"] - 3), ""))
    if kind not in _ACTIONS or traded is None or notified is None:
        return None
    asset: list[str] = []
    amount: list[str] = []
    detail: list[str] = []
    in_asset = True
    for line in row:
        text = " ".join(t for _, t in line)
        if _DETAIL.match(text):
            in_asset = False
            if text[0] in "DCL" and ":" in text:
                detail.append(text.split(":", 1)[1].strip())
            continue
        if in_asset:
            asset += [t for x, t in line if c["asset"] - 3 <= x < c["type"] - 3]
            amount += [t for x, t in line if c["amount"] - 3 <= x < c["cap"] - 3 and not _DATE.match(t)]
    amount_text = " ".join(amount)
    name = " ".join(asset)
    if not _AMOUNT.match(amount_text) or not name:
        return None
    tickers, kinds = _TICKER.findall(name), _KIND.findall(name)
    clean = _KIND.sub("", _TICKER.sub("", name))
    clean = re.sub(r"\s+", " ", clean).strip(" -")
    if not clean:
        return None
    return Line(asset=clean, ticker=tickers[-1] if tickers else None,
                asset_kind=kinds[-1] if kinds else None, action=_ACTIONS[kind],
                partial=kind == "S (partial)", amount=amount_text, traded=traded,
                notified=notified, owner=owner, detail=" ".join(detail))
