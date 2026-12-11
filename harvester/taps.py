"""Pull feedback and follow taps from the private site into the local database.

A tap is deleted from Cloudflare only after it is committed here. Every tap has
an id made on the phone, so pulling the same one twice stores it once. A failed
pull leaves the taps where they are for the next run.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import httpx

from harvester.cloudflare_api import CloudflareError, Settings
from harvester.config import ProfileConfig
from harvester.store.db import Database

log = logging.getLogger(__name__)

_MAX_BATCHES = 20


def _call(client: httpx.Client, method: str, path: str, **kwargs: Any) -> Any:
    try:
        res = client.request(method, path, **kwargs)
        # An Access login page is a redirect or HTML, never JSON with status 200.
        if res.status_code != 200:
            raise CloudflareError(f"{path} returned {res.status_code}")
        return res.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise CloudflareError(f"{path} failed: {type(exc).__name__}") from exc


_SNAPSHOT_SQL = """
INSERT OR IGNORE INTO feedback_articles (tap_id, article_id, title, source, tags, tier, text)
SELECT f.id, a.id, a.title, a.feed_name, e.tags, e.tier,
       CASE WHEN f.action = 'wrong_tier' THEN COALESCE(a.extracted_text, a.summary) END
FROM feedback f
JOIN articles a ON a.id = f.article_id
JOIN enrichments e ON e.article_id = a.id
"""


def _save(db: Database, taps: list[dict[str, Any]]) -> list[str]:
    """Store a batch and return the ids that are now safely in the database."""
    now = datetime.now(UTC).isoformat()
    rows = [
        (t["id"], t.get("article_id"), t["action"], t.get("value"), t["created_at"], now)
        for t in taps
    ]
    with db._conn() as con:  # one transaction: all of the batch or none of it
        con.executemany(
            "INSERT OR IGNORE INTO feedback (id, article_id, action, value, created_at, pulled_at)"
            " VALUES (?,?,?,?,?,?)",
            rows,
        )
        con.execute(_SNAPSHOT_SQL)  # copy the tapped stories before they can be pruned
    return [r[0] for r in rows]


def pull_taps(
    cfg: ProfileConfig, settings: Settings | None = None, client: httpx.Client | None = None
) -> int:
    """Returns a process exit code: 0 when there was nothing to do or all went well."""
    s = settings or Settings.from_env()
    if not (s.project and s.client_id and s.client_secret):
        print("Private site is not set up; no taps to pull.")
        return 0
    client = client or httpx.Client(
        base_url=f"https://{s.host}",
        headers={"CF-Access-Client-Id": s.client_id, "CF-Access-Client-Secret": s.client_secret},
        timeout=30,
        follow_redirects=False,
    )
    saved = 0
    try:
        db = Database.from_config(cfg)
        db.init_schema()
        with db._conn() as con:
            con.execute(_SNAPSHOT_SQL)  # taps stored before the copies were kept
        with client:
            for _ in range(_MAX_BATCHES):
                taps = _call(client, "GET", "/api/taps")["taps"]
                if not taps:
                    break
                ids = _save(db, taps)
                saved += len(ids)
                _call(client, "POST", "/api/taps/ack", json={"ids": ids})
    except (CloudflareError, KeyError, TypeError) as exc:
        log.warning("pull_taps_failed err=%s", exc)
        print(f"Could not pull taps ({exc}); they stay on the site for the next run.")
        return 1
    print(f"Pulled {saved} tap(s).")
    return 0
