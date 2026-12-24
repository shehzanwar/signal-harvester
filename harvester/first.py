"""`run --first`: a small first edition, so there is something to read within minutes.

It runs the normal pipeline on fewer feeds with a lower cap each. Nothing is marked
as read that wasn't stored, so the next normal run picks up the rest.
"""
from __future__ import annotations

import math
from itertools import zip_longest
from pathlib import Path

from harvester.config import FeedConfig, ProfileConfig
from harvester.enrich.client import EnrichmentClient
from harvester.pipeline import run_pipeline

FIRST_STORIES = 30
# Measured on a 12 GB NVIDIA card (RTX 5070), with the rest between stories.
SECONDS_PER_STORY = 5.5
_FETCH_SECONDS = 30
_FRONTEND = Path(__file__).resolve().parent.parent / "frontend" / "dist" / "index.html"


def first_edition(cfg: ProfileConfig, stories: int = FIRST_STORIES) -> ProfileConfig:
    """The same settings, limited to about `stories` stories spread over the packs."""
    packs = cfg.personal.feed_packs if cfg.personal else {}
    groups: dict[str, list[FeedConfig]] = {}
    for feed in cfg.feeds:
        groups.setdefault(packs.get(feed.name, feed.category), []).append(feed)
    # One feed from each pack in turn, so a long list still covers every pack.
    turns = [f for turn in zip_longest(*groups.values()) for f in turn if f is not None]
    chosen = turns[:stories]
    base, spare = divmod(stories, len(chosen))
    limited = []
    for i, feed in enumerate(chosen):
        normal = feed.max_articles if feed.max_articles is not None else cfg.max_articles_per_feed
        limited.append(feed.model_copy(update={"max_articles": min(normal, base + (i < spare))}))
    return cfg.model_copy(update={"feeds": limited})


def expected(cfg: ProfileConfig) -> tuple[int, int]:
    """(most stories it can read, minutes it should take on the measured card)."""
    stories = sum(f.max_articles or cfg.max_articles_per_feed for f in cfg.feeds)
    return stories, math.ceil((stories * SECONDS_PER_STORY + _FETCH_SECONDS) / 60)


def run_first(cfg: ProfileConfig) -> int:
    """Returns a process exit code."""
    if cfg.personal is None:
        print(
            "run --first is for your own settings. Copy configs/my-settings.example.yaml to "
            "configs/my-settings.yaml, pick your packs, and run it again."
        )
        return 1
    if not EnrichmentClient(cfg).health_check():
        print(
            "The model server is not answering, so no stories can be summarized. Start "
            "llama-server (docs/setup.md), then check with: python -m harvester doctor"
        )
        return 1
    small = first_edition(cfg)
    stories, minutes = expected(small)
    print(
        f"Making a first edition: up to {stories} recent stories from {len(small.feeds)} feeds.\n"
        f"Expect about {minutes} minute(s) on a 12 GB NVIDIA card; slower cards take longer."
    )
    counts = run_pipeline(small)
    if not counts["new"]:
        print("\nNo new stories this time. If you expected some, run: python -m harvester doctor")
    elif counts["enriched"] * 2 < counts["new"]:
        print(
            f"\nOnly {counts['enriched']} of {counts['new']} stories were summarized. "
            "Find out why with: python -m harvester doctor"
        )
        return 1
    print("\nYour first edition is ready. To open the dashboard:")
    if not _FRONTEND.is_file():
        print("  cd frontend && npm ci && npm run build && cd ..")
    print("  python -m harvester serve")
    print("  then open http://127.0.0.1:8001 in your browser")
    return 0
