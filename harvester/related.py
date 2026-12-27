"""Related stories on the private site: data/related.json.

Stories are matched by meaning with the CPU embedding model (harvester/embed.py). The
vectors are kept in a file of their own, so the main database is only read. The file
written lists, for each story of the last 7 days, up to 5 close stories from other
events, and which stories are close to one the owner tapped More or Save on.

An event is the pipeline's group, or the one events.py has just written into the cards.
It runs between the vectors, which it needs, and the lists, which need its events.

Only harvester/private_site.py calls `write`, so the public demo never has the file;
publish.py refuses a folder that holds one. `fill` is the first run, by hand.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from harvester.config import ProfileConfig
from harvester.embed import (
    EmbeddingClient,
    EmbeddingError,
    EmbeddingServer,
    document_input,
    pack_vector,
    recipe_model,
    unpack_vector,
)
from harvester.export import decode_codes
from harvester.follows import normalise
from harvester.personal import load_state, profile_follows, stored_taps
from harvester.saves import live_taps, saved_from
from harvester.store.db import Database

NAME = "related.json"
RECIPE = "title+summary"
# Lists cover this many days, ending on the latest day with stories (as the export does).
DAYS = 7
# Vectors are kept this long, and those of tapped stories as long as the tap counts.
KEEP_DAYS = 8
TAP_DAYS = 30
MOST = 5
_TRIES = 5


class RelatedError(RuntimeError):
    pass


class TimeUp(RelatedError):
    def __init__(self) -> None:
        super().__init__("ran out of time; the next run carries on")


@dataclass(frozen=True)
class Story:
    id: str
    title: str
    # What is embedded, and a hash of it: a changed headline or summary is embedded again.
    text: str
    hash: str
    event: str
    day: str
    when: float
    source: str
    tags: frozenset[str]
    tier: str


def _instant(when: str | None) -> float:
    try:
        return datetime.fromisoformat((when or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _story(a: Mapping[str, Any]) -> Story:
    text = document_input(dict(a), RECIPE)
    return Story(
        id=a["id"],
        title=a.get("title") or "",
        text=text,
        hash=hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
        event=a.get("cluster_id") or a["id"],
        day=(a.get("fetched_at") or "")[:10],
        when=_instant(a.get("published_at") or a.get("fetched_at")),
        source=a.get("feed_name") or "",
        tags=frozenset(n for t in a.get("tags") or [] if (n := normalise(t))),
        tier=a.get("tier") or "",
    )


# ── the taps ─────────────────────────────────────────────────────────────────

def tapped(taps: Iterable[Mapping[str, Any]], now: datetime) -> dict[str, str | None]:
    """{article id: its headline when the tap kept one} for stories with a live More or
    Save tap made in the last TAP_DAYS. Undone taps, unsaves and a later Less don't count."""
    live = live_taps(taps)
    saved = saved_from(live)
    votes: dict[str, str] = {}
    for tap in live:
        if tap.get("article_id") and tap["action"] in ("more", "less"):
            votes[tap["article_id"]] = tap["action"]
    since = (now - timedelta(days=TAP_DAYS)).timestamp()
    found: dict[str, str | None] = {}
    for tap in live:
        article, action = tap.get("article_id"), tap["action"]
        if not article or _instant(tap.get("created_at")) < since:
            continue
        if (action == "more" and votes.get(article) == "more") or (action == "save" and article in saved):
            if votes.get(article) == "less":
                continue
            story = tap.get("story") or {}
            found[article] = story.get("title") or found.get(article)
    return found


# ── the vectors ──────────────────────────────────────────────────────────────

class Vectors:
    """output/related/vectors.db. Each batch is committed, so a stopped fill carries on."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path, timeout=30)
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS vectors (id TEXT PRIMARY KEY, hash TEXT NOT NULL,"
            " model TEXT NOT NULL, day TEXT NOT NULL, vec BLOB NOT NULL)"
        )
        self.con.commit()

    def close(self) -> None:
        self.con.close()

    def hashes(self) -> dict[str, str]:
        rows = self.con.execute("SELECT id, hash FROM vectors WHERE model=?", (recipe_model(RECIPE),))
        return dict(rows.fetchall())

    def save(self, stories: Sequence[Story], vectors: Sequence[Sequence[float]]) -> None:
        model = recipe_model(RECIPE)
        with self.con:
            self.con.executemany(
                "INSERT OR REPLACE INTO vectors (id, hash, model, day, vec) VALUES (?,?,?,?,?)",
                [(s.id, s.hash, model, s.day, pack_vector(v)) for s, v in zip(stories, vectors, strict=True)],
            )

    def read(self, ids: Iterable[str]) -> dict[str, list[float]]:
        wanted = set(ids)
        rows = self.con.execute("SELECT id, vec FROM vectors WHERE model=?", (recipe_model(RECIPE),))
        return {i: unpack_vector(blob) for i, blob in rows if i in wanted}

    def prune(self, before: str, keep: Iterable[str]) -> None:
        kept = set(keep)
        old = [i for (i,) in self.con.execute("SELECT id FROM vectors WHERE day < ?", (before,)) if i not in kept]
        with self.con:
            self.con.executemany("DELETE FROM vectors WHERE id=?", [(i,) for i in old])


def vectors_path(cfg: ProfileConfig) -> Path:
    return Path(cfg.related.vectors)


def filled(cfg: ProfileConfig) -> bool:
    """Has anything been embedded yet?"""
    path = vectors_path(cfg)
    if not path.is_file():
        return False
    with closing(sqlite3.connect(path)) as con:
        try:
            return con.execute("SELECT 1 FROM vectors LIMIT 1").fetchone() is not None
        except sqlite3.OperationalError:
            return False


# ── embedding ────────────────────────────────────────────────────────────────

class _Client(EmbeddingClient):
    """No request, retries included, outlasts the deadline."""

    def __init__(self, cfg: Any, deadline: float) -> None:
        super().__init__(cfg, attempts=1)
        self.deadline = deadline

    def _request(self, method: str, path: str, **kw: Any) -> Any:
        wanted = kw.pop("timeout", 120.0)
        for attempt in range(_TRIES):
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise EmbeddingError("out of time")
            try:
                return super()._request(method, path, timeout=min(wanted, left), **kw)
            except EmbeddingError:
                if attempt == _TRIES - 1:
                    raise
                time.sleep(0.2 * 2**attempt)


def _embed(
    cfg: ProfileConfig, store: Any, todo: Sequence[Any], deadline: float, report: bool = False,
) -> None:
    """Embed `todo`, newest first, saving each batch. Starts the server only if needed.
    Also used by previous.py: `store` has `save`, and each of `todo` has `text`."""
    if not todo:
        return
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeUp
    settings = cfg.embeddings.model_copy(
        update={"startup_timeout": int(min(cfg.embeddings.startup_timeout, left))}
    )
    server = EmbeddingServer(settings)
    server.client = _Client(settings, deadline)
    size = settings.batch_size
    try:
        if not server.start():
            raise TimeUp if time.monotonic() >= deadline else RelatedError("the embedding server did not start")
        for i in range(0, len(todo), size):
            if time.monotonic() >= deadline:
                raise TimeUp
            batch = todo[i : i + size]
            store.save(batch, server.client.embed([s.text for s in batch]))
            if report and (i // size) % 10 == 0:
                print(f"  embedded {i + len(batch)} of {len(todo)}")
    finally:
        server.stop()


# ── matching ─────────────────────────────────────────────────────────────────

def close_pairs(
    vectors: Sequence[Sequence[float]], floor: float, deadline: float = math.inf,
) -> list[list[tuple[float, int]]]:
    """For each vector, the others at `floor` or above, as (similarity, index).

    The vectors are normalised, so the dot product is the cosine similarity.
    """
    found: list[list[tuple[float, int]]] = [[] for _ in vectors]
    for i, a in enumerate(vectors):
        if time.monotonic() >= deadline:
            raise TimeUp
        for j in range(i + 1, len(vectors)):
            alike = math.sumprod(a, vectors[j])
            if alike >= floor:
                found[i].append((alike, j))
                found[j].append((alike, i))
    return found


def pick(
    story: Story, candidates: Iterable[tuple[float, Story]], hidden: Any, most: int = MOST,
) -> list[tuple[float, Story]]:
    """The closest `most`, one per event, none of the story's own event, newest first.
    A muted story is left out unless it is Critical."""
    events = {story.event}
    chosen: list[tuple[float, Story]] = []
    for alike, other in sorted(candidates, key=lambda c: (-c[0], -c[1].when, c[1].id)):
        if len(chosen) >= most:
            break
        if other.event in events or (other.tier != "T1" and hidden(other)):
            continue
        events.add(other.event)
        chosen.append((alike, other))
    return sorted(chosen, key=lambda c: (-c[1].when, c[1].id))


@dataclass
class _Input:
    window: list[Story]
    # Every story to hold a vector: the window and the tapped ones still in the database.
    wanted: list[Story]
    headlines: dict[str, str]
    muted_sources: set[str]
    muted_tags: set[str]
    keep_from: str

    def hidden(self, s: Story) -> bool:
        return s.source in self.muted_sources or bool(s.tags & self.muted_tags)


def _load(cfg: ProfileConfig, now: datetime) -> _Input:
    """Read only: the main database is not written to."""
    db = Database.from_config(cfg)
    stories = {a["id"]: _story(a) for a in db.get_enriched_articles()}
    latest = max((s.day for s in stories.values()), default="") or now.strftime("%Y-%m-%d")
    day = date.fromisoformat(latest)
    start = (day - timedelta(days=DAYS - 1)).isoformat()
    window = [s for s in stories.values() if s.day >= start and s.tier != "NOISE"]
    state = load_state(db, profile_follows(cfg.follows), now)
    taps = tapped(stored_taps(db), now)
    # The stored headline first: a tap's copy was made on the site, so it is decoded already.
    headlines = {i: stories[i].title if i in stories else title or "" for i, title in taps.items()}
    wanted = {s.id: s for s in window}
    wanted.update({i: stories[i] for i in taps if i in stories})
    return _Input(
        window=sorted(window, key=lambda s: (-s.when, s.id)),
        wanted=sorted(wanted.values(), key=lambda s: (-s.when, s.id)),
        headlines={i: t for i, t in headlines.items() if t},
        muted_sources=state.muted_sources,
        muted_tags=state.muted_tags,
        keep_from=(day - timedelta(days=KEEP_DAYS - 1)).isoformat(),
    )


def _todo(store: Vectors, stories: list[Story]) -> list[Story]:
    have = store.hashes()
    return [s for s in stories if have.get(s.id) != s.hash]


def build(cfg: ProfileConfig, store: Vectors, data: _Input, deadline: float) -> dict[str, Any]:
    """The contents of related.json, from stories that all have vectors."""
    held = store.read([s.id for s in data.wanted] + list(data.headlines))
    window = [s for s in data.window if s.id in held]
    floor = cfg.related.floor
    pairs = close_pairs([held[s.id] for s in window], floor, deadline)
    stories: dict[str, list[str]] = {}
    for i, story in enumerate(window):
        chosen = pick(story, ((alike, window[j]) for alike, j in pairs[i]), data.hidden)
        if chosen:
            stories[story.id] = [s.id for _, s in chosen]

    events = {s.id: s.event for s in data.wanted}
    mine = [i for i in data.headlines if i in held]
    near: dict[str, dict[str, str]] = {}
    for story in window:
        if time.monotonic() >= deadline:
            raise TimeUp
        best = max(
            ((math.sumprod(held[story.id], held[i]), i) for i in mine
             if i != story.id and events.get(i, i) != story.event),
            default=None,
        )
        if best and best[0] >= floor:
            near[story.id] = {"id": best[1], "title": decode_codes(data.headlines[best[1]])}
    return {"stories": stories, "taps": near}


def _regrouped(data: _Input, out: Path) -> _Input:
    """`data` with the events that events.py wrote into the export at `out`. A story it
    did not group, such as a tapped one older than the week, keeps the pipeline's."""
    try:
        cards = json.loads((out / "index-7d.json").read_text(encoding="utf-8"))["items"]
    except FileNotFoundError:
        return data
    events = {c["id"]: c["cluster_id"] for c in cards if c.get("grouped")}

    def moved(stories: list[Story]) -> list[Story]:
        return [replace(s, event=events.get(s.id, s.event)) for s in stories]

    return replace(data, window=moved(data.window), wanted=moved(data.wanted))


def write(
    cfg: ProfileConfig, out: Path, *, now: datetime | None = None,
    group: Callable[[], object] = lambda: None,
) -> dict[str, Any] | None:
    """Write data/related.json. Raises when it can't finish in related.budget_secs;
    the vectors made by then are kept. `group` runs once the vectors are made; its
    time does not count."""
    if not filled(cfg):
        print("Related stories: not filled yet; run `python -m harvester related-fill` once.")
        return None
    started = time.monotonic()
    deadline = started + cfg.related.budget_secs
    data = _load(cfg, now or datetime.now(UTC))
    with closing(Vectors(vectors_path(cfg))) as store:
        store.prune(data.keep_from, data.headlines)
        todo = _todo(store, data.wanted)
        _embed(cfg, store, todo, deadline)
        before = time.monotonic()
        group()
        waited = time.monotonic() - before
        started, deadline = started + waited, deadline + waited
        found = build(cfg, store, _regrouped(data, out), deadline)
    (out / NAME).write_text(json.dumps(found, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"Related stories: {len(found['stories'])} of {len(data.window)} have a list, "
        f"{len(todo)} newly embedded, took {time.monotonic() - started:.0f}s."
    )
    return found


def fill(cfg: ProfileConfig, *, now: datetime | None = None) -> int:
    """Embed every story that has no vector yet, with no time limit. Safe to stop and
    run again. Returns a process exit code."""
    started = time.monotonic()
    data = _load(cfg, now or datetime.now(UTC))
    with closing(Vectors(vectors_path(cfg))) as store:
        todo = _todo(store, data.wanted)
        print(f"{len(data.wanted)} stories, {len(todo)} to embed.")
        try:
            _embed(cfg, store, todo, math.inf, report=True)
        except (RelatedError, EmbeddingError) as exc:
            print(f"Stopped: {exc}. Run it again to carry on.")
            return 1
    print(f"Done in {time.monotonic() - started:.0f}s. The next upload includes the lists.")
    return 0
