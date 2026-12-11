"""Which stories are saved, worked out from the stored taps.

On its own so the clean-up (store/retention.py) and the replay (personal.py) read
one rule: a saved story the clean-up missed would be deleted for good.
frontend/src/lib/personal.ts follows the same rule on the phone.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


def live_taps(taps: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The taps that still count, oldest first: each once, without the undone ones.

    An "undo" tap names the id of the tap it cancels.
    """
    unique = {t["id"]: t for t in taps}.values()
    undone = {t.get("value") for t in unique if t["action"] == "undo"}
    return sorted(
        (t for t in unique if t["action"] != "undo" and t["id"] not in undone),
        key=lambda t: (t["created_at"], t["id"]),
    )


def saved_from(taps: Iterable[Mapping[str, Any]]) -> set[str]:
    """Article ids saved and not unsaved since. The latest tap wins."""
    saved: set[str] = set()
    for tap in live_taps(taps):
        article = tap.get("article_id")
        if not article:
            continue
        if tap["action"] == "save":
            saved.add(article)
        elif tap["action"] == "unsave":
            saved.discard(article)
    return saved
