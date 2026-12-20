"""The morning fetch: ask each source and write data/scores.json for the private site.

A source that fails keeps what it last said, with the time it said it, for up to
three days; after that its cards disappear. Nothing here can fail the upload.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import httpx

from harvester.config import ProfileConfig
from harvester.scores import balldontlie, footballdata, jolpica
from harvester.scores.common import new_client

log = logging.getLogger(__name__)

CACHE = Path(__file__).parent.parent.parent / "output" / "scores" / "last.json"
_KEEP = timedelta(days=3)
FOOTBALL_KEY = "FOOTBALL_DATA_API_KEY"
BALLDONTLIE_KEY = "BALLDONTLIE_API_KEY"


def _jobs(cfg: ProfileConfig, followed: set[str], client: httpx.Client,
          now: datetime) -> dict[str, Callable[[], Any] | None]:
    """One call per source that has something followed. None: its key isn't set."""
    today = now.date()
    teams = {k: v for k, v in cfg.scores.teams.items() if k in followed}
    jobs: dict[str, Callable[[], Any] | None] = {}

    football = {v.team_id: k for k, v in teams.items()
                if v.source == "football-data" and v.team_id}
    if football:
        key = os.environ.get(FOOTBALL_KEY, "")
        jobs["football-data"] = (
            partial(footballdata.fetch, client, key, football, today) if key else None
        )
    for league in ("nba", "nfl"):
        wanted = {v.abbreviation: k for k, v in teams.items()
                  if v.source == league and v.abbreviation}
        if wanted:
            key = os.environ.get(BALLDONTLIE_KEY, "")
            jobs[league] = (
                partial(balldontlie.fetch, client, key, league, wanted, today) if key else None
            )
    if followed & set(cfg.scores.f1_follows):
        jobs["f1"] = partial(_weekend, client, now, cfg.scores.f1_follows)
    return jobs


def _weekend(client: httpx.Client, now: datetime, follows: list[str]) -> dict[str, Any] | None:
    """The weekend, naming the follows that show it, so an unfollow on the phone counts."""
    found = jolpica.fetch(client, now)
    return None if found is None else {**found, "follows": follows}


def _read_cache(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def collect(cfg: ProfileConfig, followed: set[str], *, now: datetime | None = None,
            client: httpx.Client | None = None, cache: Path = CACHE) -> dict[str, Any]:
    """{generated_at, sources: {name: {fetched_at, ok, data}}}"""
    now = now or datetime.now(UTC)
    own = client is None
    client = client or new_client()
    old = _read_cache(cache)
    sources: dict[str, Any] = {}
    try:
        for name, job in _jobs(cfg, followed, client, now).items():
            if job is None:
                log.warning("scores: %s skipped, its API key is not set", name)
                continue
            try:
                sources[name] = {"fetched_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "ok": True,
                                 "data": job()}
            except Exception as exc:  # any source failing must not stop the others
                log.warning("scores: %s failed: %s", name, exc)
                last = old.get(name)
                if last and now - datetime.fromisoformat(
                        last["fetched_at"].replace("Z", "+00:00")) <= _KEEP:
                    sources[name] = {**last, "ok": False}
    finally:
        if own:
            client.close()
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(sources), encoding="utf-8")
    except OSError as exc:
        log.warning("scores: could not save %s: %s", cache, exc)
    return {"generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "sources": sources}


def check(cfg: ProfileConfig, **kwargs: Any) -> int:
    """Ask every source once, as the morning fetch would, and print what came back.

    For confirming the keys and team ids. Touches neither the database nor the site.
    """
    missing = [name for name in (FOOTBALL_KEY, BALLDONTLIE_KEY) if not os.environ.get(name)]
    if missing:
        print(f"Not set: {', '.join(missing)}")
    followed = {f.id for f in cfg.follows}
    with tempfile.TemporaryDirectory() as tmp:
        found = collect(cfg, followed, cache=Path(tmp) / "last.json", **kwargs)
    for name, source in found["sources"].items():
        data = source["data"]
        if name == "f1":
            nxt = (data or {}).get("next") or {}
            print(f"f1: ok, {nxt.get('name', 'no race weekend in the next 14 days')}")
            continue
        print(f"{name}: ok, {len(data)} match(es)")
        for m in data:
            print(f"   {m['kickoff']}  {m['home']} v {m['away']}  [{m['competition']}] {m['status']}")
    wanted: set[str] = {v.source for k, v in cfg.scores.teams.items() if k in followed}
    if followed & set(cfg.scores.f1_follows):
        wanted.add("f1")
    failed = sorted(wanted - set(found["sources"]))
    if failed:
        print(f"No answer from: {', '.join(failed)}")
    return 1 if missing or failed else 0


def write_scores(cfg: ProfileConfig, data_dir: Path, followed: set[str], **kwargs: Any) -> None:
    """Add scores.json to a private export. Does nothing when the switch is off."""
    if not cfg.scores.enabled:
        return
    found = collect(cfg, followed, **kwargs)
    (data_dir / "scores.json").write_text(
        json.dumps(found, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    ok = sum(1 for s in found["sources"].values() if s["ok"])
    print(f"Scores: {ok} of {len(found['sources'])} source(s) answered.")
