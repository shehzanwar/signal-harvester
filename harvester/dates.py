"""Publish times as stored: UTC, ISO 8601."""
from __future__ import annotations

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime


def to_utc_iso(raw: str, *, latest: datetime) -> str | None:
    """An email-style ("Thu, 10 Dec 2026 ...") or ISO 8601 time as a UTC ISO string,
    no later than `latest` (feeds sometimes send future times). A time without a zone
    is read as UTC. None if neither format parses."""
    for parse in (parsedate_to_datetime, datetime.fromisoformat):
        try:
            when = parse(raw.strip())
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            return min(when.astimezone(UTC), latest).isoformat()
        except (TypeError, ValueError, OverflowError):
            continue
    return None
