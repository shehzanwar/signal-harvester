"""One event, one story on the private site.

The pipeline groups reports by shared words (harvester/cluster.py) and the app then
joins close groups by word overlap. Both make mistakes. Here the week's reports are
grouped once: two groups are joined only when their reports are alike on average, over
every pair, and most of those pairs share a name or a number. One odd headline can't
chain two events together.

How alike two reports are is mostly their meaning, partly the words they share, less a
little for every hour between them. By meaning alone the steps of a running story, such
as a veto and the vote that overrode it, look like one event.

It reads the files the private export has just written and the vectors Related stories
has just made, so it needs no model, no server and no database. The result goes back
into the same cards, before Related stories lists anything: `cluster_id` is then the
event, and `grouped` tells the app not to join them any further. A card without `grouped` (the public demo, an older saved
edition, a morning when this didn't finish) is grouped by the app as before.

Only harvester/private_site.py calls `write`, on a private export, which publish.py refuses.
"""
from __future__ import annotations

import json
import math
import time
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from harvester.cluster import _compute_idf, _idf_cosine, _title_tokens
from harvester.config import ProfileConfig
from harvester.export import cover
from harvester.match_test import names_and_numbers
from harvester.names import Tidier
from harvester.related import RelatedError, TimeUp, Vectors, _instant, vectors_path

# Reports published further apart than this are never compared directly.
HOURS = 36
# The part of the pairs between two groups that must share a name or number.
SHARED = 0.5
# The part of the likeness that comes from shared words; the rest is meaning.
WORDS = 1 / 3
# Taken off for each hour between two reports: the next step of a story comes later.
PER_HOUR = 0.006


@dataclass(frozen=True)
class Report:
    id: str
    when: float
    # The names and numbers in it. A country counts: many reports name nothing else.
    marks: frozenset[str]
    # The words of its headline and summary.
    words: frozenset[str] = frozenset()


def reports(
    cards: Sequence[Mapping[str, Any]], entities: Mapping[str, Sequence[str]],
    joined: Mapping[str, Sequence[str]] | None = None,
) -> list[Report]:
    tidy = Tidier([n for c in cards for n in entities.get(c["id"], ())], joined)
    found = []
    for c in cards:
        title, summary = c.get("title") or "", c.get("enrich_summary") or ""
        # Headlines capitalise plain words, so only their numbers count.
        written = names_and_numbers(summary) | {n for n in names_and_numbers(title) if n[0].isdigit()}
        names = tidy.keys(entities.get(c["id"], ()))
        found.append(Report(
            c["id"], _instant(c.get("published_at") or c.get("fetched_at")), frozenset(names | written),
            _title_tokens(f"{title} {summary}"),
        ))
    return found


def group(
    found: Sequence[Report], vectors: Sequence[Sequence[float]], floor: float,
    deadline: float = math.inf,
) -> list[list[int]]:
    """Reports of one event together, as indexes into `found`. The most alike pairs go first."""
    idf = _compute_idf([r.words for r in found])

    @cache
    def alike(i: int, j: int) -> float:
        meaning = math.sumprod(vectors[i], vectors[j])
        words = _idf_cosine(found[i].words, found[j].words, idf)
        return (1 - WORDS) * meaning + WORDS * words - PER_HOUR * abs(found[i].when - found[j].when) / 3600

    by_mark: dict[str, list[int]] = {}
    for i, r in enumerate(found):
        for mark in r.marks:
            by_mark.setdefault(mark, []).append(i)
    pairs: list[tuple[float, int, int]] = []
    for i, r in enumerate(found):
        if time.monotonic() >= deadline:
            raise TimeUp
        for j in {j for mark in r.marks for j in by_mark[mark] if j > i}:
            if abs(r.when - found[j].when) <= HOURS * 3600 and (score := alike(i, j)) >= floor:
                pairs.append((score, i, j))
    # Ties by id, so the same stories always give the same events.
    pairs.sort(key=lambda p: (-p[0], *sorted((found[p[1]].id, found[p[2]].id))))

    home = [[i] for i in range(len(found))]
    for _, i, j in pairs:
        if time.monotonic() >= deadline:
            raise TimeUp
        a, b = home[i], home[j]
        if a is b:
            continue
        between = [(min(x, y), max(x, y)) for x in a for y in b]
        if sum(alike(x, y) for x, y in between) < floor * len(between):
            continue
        if sum(not found[x].marks.isdisjoint(found[y].marks) for x, y in between) < SHARED * len(between):
            continue
        a += b
        for x in b:
            home[x] = a
    return [members for i, members in enumerate(home) if members[0] == i]


def apply(cards: list[dict[str, Any]], events: Sequence[Sequence[int]]) -> dict[str, list[dict[str, Any]]]:
    """Write the events into the cards. Returns {article id: the other outlets' reports}."""
    for members in events:
        # The first to arrive names the event, so the name holds from one day to the next.
        first = min((cards[i] for i in members), key=lambda c: (c.get("fetched_at") or "", c["id"]))["id"]
        outlets = list(dict.fromkeys(cards[i]["feed_name"] for i in members))
        for i in members:
            cards[i].update(cluster_id=first, cluster_size=len(members), cluster_sources=outlets, grouped=True)
    cover(cards, {c["id"]: c.get("access") or "free" for c in cards}, private=True)
    also = {}
    for c in cards:
        also[c["id"]] = c.pop("also")
        if c["cluster_size"] == 1:
            del c["cluster_size"], c["cluster_sources"]
        for key in ("access", "free_link"):
            if c[key] is None:
                del c[key]
    return also


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write(cfg: ProfileConfig, data: Path) -> dict[str, int]:
    """Group the week's stories in the private export at `data`. Raises, with the files
    unchanged, when a vector is missing or events.budget_secs has run out."""
    started = time.monotonic()
    deadline = started + cfg.events.budget_secs
    files = {name: _read(data / name) for name in ("index-7d.json", "index-today.json")}
    cards = [c for c in files["index-7d.json"]["items"] if c.get("tier") != "NOISE"]
    details = {
        day: _read(data / "detail" / f"{day}.json")
        for day in sorted({c["fetched_at"][:10] for c in cards})
    }
    with closing(Vectors(vectors_path(cfg))) as store:
        held = store.read(c["id"] for c in cards)
    missing = sum(c["id"] not in held for c in cards)
    if missing:
        raise RelatedError(f"{missing} of {len(cards)} stories have no vector")

    entities = {i: d.get("entities") or [] for day in details.values() for i, d in day.items()}
    before = len({c.get("cluster_id") or c["id"] for c in cards})
    events = group(reports(cards, entities, cfg.joined_names), [held[c["id"]] for c in cards],
                   cfg.events.floor, deadline)
    also = apply(cards, events)

    by_id = {c["id"]: c for c in cards}
    today = files["index-today.json"]
    today["items"] = [by_id.get(c["id"], c) for c in today["items"]]
    for day in details.values():
        for i, detail in day.items():
            if i in also:
                detail.pop("also", None)
                if also[i]:
                    detail["also"] = also[i]
    files.update({f"detail/{day}.json": found for day, found in details.items()})
    made = {n: json.dumps(f, ensure_ascii=False, separators=(",", ":")) for n, f in files.items()}
    for name, text in made.items():
        (data / name).write_text(text, encoding="utf-8")
    print(
        f"Events: {len(cards)} stories are {len(events)} events ({before} before), "
        f"took {time.monotonic() - started:.0f}s."
    )
    return {"stories": len(cards), "events": len(events)}
