"""Previous coverage on the private site: data/previous.json.

For each story of the last 7 days it lists up to 3 older Critical or Notable stories
that are close in meaning (the CPU embedding model, as in related.py) and share a
name. The older stories are kept in output/related/archive.db for a year, so they
stay after the main database deletes them. The main database is only read.

Only harvester/private_site.py calls `write`, after related stories, so the public
demo never has the file; publish.py refuses a folder that holds one. `fill` is the
first run, by hand.

Both also keep the Background stories about the owner's follows for a year, in the
table `followed` of the same file. Previous coverage does not read them. `write_older`
gives the site's search the stories in either table that the main database has deleted.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from harvester import related
from harvester.config import ProfileConfig
from harvester.embed import EmbeddingError, pack_vector, recipe_model, unpack_vector
from harvester.export import decode_codes
from harvester.follows import Follow, Matcher, normalise, passing
from harvester.names import Tidier
from harvester.personal import load_state, profile_follows
from harvester.store.db import Database

log = logging.getLogger(__name__)

NAME = "previous.json"
MOST = 3
KEEP_DAYS = 365
# Stories compared in one pass over the archive; each pass is saved.
_CHUNK = 100
# Raise when the matching rules change, so that lists are worked out again.
_RULES = 1

# A shared name from this list alone needs the higher similarity: countries, regions,
# US states and bodies that turn up in unrelated stories.
_BROAD = frozenset(
    normalise(n) for n in """
    Afghanistan, Albania, Algeria, Andorra, Angola, Argentina, Armenia, Australia, Austria,
    Azerbaijan, Bahamas, Bahrain, Bangladesh, Barbados, Belarus, Belgium, Belize, Benin, Bhutan,
    Bolivia, Bosnia, Bosnia and Herzegovina, Botswana, Brazil, Brunei, Bulgaria, Burkina Faso,
    Burma, Burundi, Cambodia, Cameroon, Canada, Cape Verde, Central African Republic, Chad,
    Chile, China, Colombia, Comoros, Congo, Costa Rica, Croatia, Cuba, Cyprus, Czech Republic,
    Czechia, Democratic Republic of the Congo, DR Congo, DRC, Denmark, Djibouti, Dominica,
    Dominican Republic, East Timor, Ecuador, Egypt, El Salvador, Equatorial Guinea, Eritrea,
    Estonia, Eswatini, Ethiopia, Fiji, Finland, France, Gabon, Gambia, Georgia, Germany, Ghana,
    Greece, Grenada, Guatemala, Guinea, Guinea-Bissau, Guyana, Haiti, Honduras, Hungary,
    Iceland, India, Indonesia, Iran, Iraq, Ireland, Israel, Italy, Ivory Coast, Jamaica, Japan,
    Jordan, Kazakhstan, Kenya, Kiribati, Kosovo, Kuwait, Kyrgyzstan, Laos, Latvia, Lebanon,
    Lesotho, Liberia, Libya, Liechtenstein, Lithuania, Luxembourg, Madagascar, Malawi,
    Malaysia, Maldives, Mali, Malta, Mauritania, Mauritius, Mexico, Moldova, Monaco, Mongolia,
    Montenegro, Morocco, Mozambique, Myanmar, Namibia, Nauru, Nepal, Netherlands, New Zealand,
    Nicaragua, Niger, Nigeria, North Korea, North Macedonia, Norway, Oman, Pakistan, Palau,
    Palestine, Panama, Papua New Guinea, Paraguay, Peru, Philippines, Poland, Portugal, Qatar,
    Romania, Russia, Rwanda, Samoa, San Marino, Saudi Arabia, Senegal, Serbia, Seychelles,
    Sierra Leone, Singapore, Slovakia, Slovenia, Solomon Islands, Somalia, South Africa,
    South Korea, South Sudan, Spain, Sri Lanka, Sudan, Suriname, Sweden, Switzerland, Syria,
    Taiwan, Tajikistan, Tanzania, Thailand, Togo, Tonga, Trinidad and Tobago, Tunisia, Turkey,
    Turkiye, Turkmenistan, Tuvalu, Uganda, Ukraine, United Arab Emirates, UAE,
    Uruguay, Uzbekistan, Vanuatu, Vatican, Venezuela, Vietnam, Yemen, Zambia, Zimbabwe,
    England, Scotland, Wales, Northern Ireland, Hong Kong,
    United States, United States of America, US, U.S., USA, America, United Kingdom, UK, U.K.,
    Britain, Great Britain, Europe, Asia, Africa, Middle East, North America, South America,
    Latin America, Oceania, Gulf, West, Arctic,
    Alabama, Alaska, Arizona, Arkansas, California, Colorado, Connecticut, Delaware, Florida,
    Hawaii, Idaho, Illinois, Indiana, Iowa, Kansas, Kentucky, Louisiana, Maine, Maryland,
    Massachusetts, Michigan, Minnesota, Mississippi, Missouri, Montana, Nebraska, Nevada,
    New Hampshire, New Jersey, New Mexico, New York, North Carolina, North Dakota, Ohio,
    Oklahoma, Oregon, Pennsylvania, Rhode Island, South Carolina, South Dakota, Tennessee,
    Texas, Utah, Vermont, Virginia, Washington, West Virginia, Wisconsin, Wyoming,
    European Union, EU, United Nations, UN, NATO, Government, Congress, Senate, House,
    House of Representatives, US Congress, US Senate, US House, White House, Parliament,
    Supreme Court, Court, Police, Republicans, Democrats, Republican Party, Democratic Party,
    GOP, AI, Artificial Intelligence, Internet,
    American, British, Chinese, Indian, Iranian, Israeli, Russian, Ukrainian
    """.split(",")
)
# "US military" is as broad as "US".
_BODIES = frozenset("government military army navy police officials authorities parliament congress".split())


def is_broad(key: str) -> bool:
    words = key.split()
    while len(words) > 1 and words[-1] in _BODIES:
        words.pop()
    return " ".join(words) in _BROAD


@dataclass(frozen=True)
class Entry:
    """One story as this module sees it: what it embeds and what it shows."""

    id: str
    title: str
    text: str
    hash: str
    event: str
    day: str
    published: str
    source: str
    url: str
    summary: str
    names: tuple[str, ...]
    tags: tuple[str, ...]
    tier: str

    @property
    def meta(self) -> tuple[str, ...]:
        """What is stored beside the vector, in the order of the columns below."""
        return (
            self.day, self.published, self.title, self.source, self.url, self.summary,
            json.dumps(self.names, ensure_ascii=False), json.dumps(self.tags, ensure_ascii=False),
            self.tier, self.event,
        )


# {story id: (hash of the embedded text, vector)}
Made = Mapping[str, tuple[str, bytes]]

_META = ("day", "published", "title", "outlet", "url", "summary", "names", "tags", "tier", "event")


def _entry(a: Mapping[str, Any]) -> Entry:
    story = related._story(a)
    return Entry(
        id=story.id, title=story.title, text=story.text, hash=story.hash, event=story.event,
        day=story.day, published=a.get("published_at") or a.get("fetched_at") or "",
        source=story.source, url=a.get("url") or "",
        summary=(a.get("enrich_summary") or "").strip(),
        names=tuple(str(n) for n in a.get("entities") or []),
        tags=tuple(str(t) for t in a.get("tags") or []), tier=story.tier,
    )


# ── the archive ──────────────────────────────────────────────────────────────

class Archive:
    """output/related/archive.db. Every batch is committed, so a stopped fill carries on."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path, timeout=30)
        columns = (
            "id TEXT PRIMARY KEY, hash TEXT NOT NULL, model TEXT NOT NULL, "
            + ", ".join(f"{c} TEXT NOT NULL" for c in _META)
        )
        with self.con:
            self.con.execute(f"CREATE TABLE IF NOT EXISTS stories ({columns}, vec BLOB NOT NULL)")
            # A table of its own, so that nothing in previous coverage can read these.
            self.con.execute(f"CREATE TABLE IF NOT EXISTS followed ({columns}, vec BLOB)")
            self.con.execute("CREATE INDEX IF NOT EXISTS stories_day ON stories (day)")
            self.con.execute(
                "CREATE TABLE IF NOT EXISTS lists (id TEXT PRIMARY KEY, hash TEXT NOT NULL,"
                " day TEXT NOT NULL, matches TEXT NOT NULL)"
            )
            self.con.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def close(self) -> None:
        self.con.close()

    def _insert(self, rows: Sequence[tuple[Entry, bytes]]) -> None:
        columns = ("id", "hash", "model", *_META, "vec")
        model = recipe_model(related.RECIPE)
        with self.con:
            self.con.executemany(
                f"INSERT OR REPLACE INTO stories ({', '.join(columns)}) VALUES ({','.join('?' * len(columns))})",
                [(e.id, e.hash, model, *e.meta, blob) for e, blob in rows],
            )

    # The same shape as related.Vectors.save, so related._embed can fill the archive.
    def save(self, entries: Sequence[Entry], vectors: Sequence[Sequence[float]]) -> None:
        self._insert([(e, pack_vector(v)) for e, v in zip(entries, vectors, strict=True)])

    def refresh(self, entries: Sequence[Entry], vectors: Made) -> list[Entry]:
        """Bring the stored details up to date and take the vectors already made.
        Returns the entries that still have to be embedded."""
        model = recipe_model(related.RECIPE)
        have = {
            row[0]: (row[1], tuple(row[2:]))
            for row in self.con.execute(f"SELECT id, hash, {', '.join(_META)} FROM stories WHERE model=?", (model,))
        }
        ready: list[tuple[Entry, bytes]] = []
        changed: list[tuple[str, ...]] = []
        todo: list[Entry] = []
        for e in entries:
            held = have.get(e.id)
            if held is None or held[0] != e.hash:
                digest, blob = vectors.get(e.id, ("", b""))
                if digest == e.hash:
                    ready.append((e, blob))
                else:
                    todo.append(e)
            elif held[1] != e.meta:
                changed.append((*e.meta, e.id))
        self._insert(ready)
        with self.con:
            self.con.executemany(f"UPDATE stories SET {', '.join(f'{c}=?' for c in _META)} WHERE id=?", changed)
        return todo

    def prune(self, oldest: str, demoted: Iterable[str]) -> None:
        """Drop entries older than a year, and stories no longer Critical or Notable."""
        with self.con:
            self.con.execute("DELETE FROM stories WHERE day < ?", (oldest,))
            self.con.executemany("DELETE FROM stories WHERE id=?", [(i,) for i in demoted])

    def keep(self, entries: Sequence[Entry], gone: Iterable[str], oldest: str) -> None:
        """Save the text of followed stories. The vector stays empty until it is made,
        and is emptied again when the embedded text or the model changes."""
        columns = ("id", "hash", "model", *_META)
        model = recipe_model(related.RECIPE)
        with self.con:
            self.con.execute("DELETE FROM followed WHERE day < ?", (oldest,))
            self.con.executemany("DELETE FROM followed WHERE id=?", [(i,) for i in gone])
            self.con.executemany(
                f"INSERT INTO followed ({', '.join(columns)}) VALUES ({','.join('?' * len(columns))})"
                f" ON CONFLICT (id) DO UPDATE SET {', '.join(f'{c}=excluded.{c}' for c in columns[1:])},"
                " vec = CASE WHEN hash=excluded.hash AND model=excluded.model THEN vec END",
                [(e.id, e.hash, model, *e.meta) for e in entries],
            )

    def followed_ids(self) -> set[str]:
        return {i for (i,) in self.con.execute("SELECT id FROM followed")}

    def unmade(self) -> list[related.Story]:
        """Followed stories without a vector, oldest first. Read from the stored text,
        as the main database may have deleted them."""
        rows = self.con.execute(
            "SELECT id, title, summary FROM followed WHERE vec IS NULL OR model != ? ORDER BY day, published, id",
            (recipe_model(related.RECIPE),),
        )
        return [related._story({"id": i, "title": t, "enrich_summary": s}) for i, t, s in rows]

    def add_blobs(self, rows: Iterable[tuple[str, bytes]]) -> None:
        """(id, vector) for followed stories."""
        model = recipe_model(related.RECIPE)
        with self.con:
            self.con.executemany(
                "UPDATE followed SET vec=?, model=? WHERE id=?", [(blob, model, i) for i, blob in rows]
            )

    def add_vectors(self, stories: Sequence[related.Story], vectors: Sequence[Sequence[float]]) -> None:
        self.add_blobs((s.id, pack_vector(v)) for s, v in zip(stories, vectors, strict=True))

    def details(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        wanted = list(ids)
        found: dict[str, dict[str, Any]] = {}
        for i in range(0, len(wanted), 500):
            part = wanted[i : i + 500]
            rows = self.con.execute(
                f"SELECT id, {', '.join(_META)} FROM stories WHERE id IN ({','.join('?' * len(part))})", part
            )
            for row in rows:
                item = dict(zip(("id", *_META), row, strict=True))
                item["names"] = json.loads(item["names"])
                item["tags"] = json.loads(item["tags"])
                found[item["id"]] = item
        return found

    def filled(self) -> bool:
        return self.con.execute("SELECT 1 FROM state WHERE key='filled'").fetchone() is not None

    def mark_filled(self) -> None:
        with self.con:
            self.con.execute("INSERT OR REPLACE INTO state VALUES ('filled', ?)", (datetime.now(UTC).isoformat(),))


def archive_path(cfg: ProfileConfig) -> Path:
    return Path(cfg.previous.archive)


def filled(cfg: ProfileConfig) -> bool:
    """Has the first fill finished?"""
    if not archive_path(cfg).is_file():
        return False
    with closing(Archive(archive_path(cfg))) as archive:
        return archive.filled()


# ── what to read ─────────────────────────────────────────────────────────────

@dataclass
class _Input:
    window: list[Entry]
    # Critical and Notable stories still in the main database.
    lasting: list[Entry]
    demoted: list[str]
    events: dict[str, str]
    start: str
    oldest: str
    hidden: Callable[[str, Iterable[str]], bool]
    # Every story in the main database, and the follows in use.
    entries: list[Entry]
    follows: list[Follow]


def _load(cfg: ProfileConfig, now: datetime) -> _Input:
    """Read only: the main database is not written to."""
    db = Database.from_config(cfg)
    entries = [_entry(a) for a in db.get_enriched_articles()]
    latest = max((e.day for e in entries), default="") or now.strftime("%Y-%m-%d")
    day = date.fromisoformat(latest)
    start = (day - timedelta(days=related.DAYS - 1)).isoformat()
    state = load_state(db, profile_follows(cfg.follows), now)

    def hidden(source: str, tags: Iterable[str]) -> bool:
        return source in state.muted_sources or any(normalise(t) in state.muted_tags for t in tags)

    window = [e for e in entries if e.day >= start and e.tier != "NOISE"]
    return _Input(
        window=sorted(window, key=lambda e: (e.published, e.id), reverse=True),
        lasting=sorted(
            (e for e in entries if e.tier in ("T1", "T2")), key=lambda e: (e.published, e.id), reverse=True,
        ),
        demoted=[e.id for e in entries if e.tier not in ("T1", "T2")],
        events={e.id: e.event for e in entries},
        start=start,
        oldest=(day - timedelta(days=KEEP_DAYS)).isoformat(),
        hidden=hidden,
        entries=entries,
        follows=state.active(),
    )


def _made(cfg: ProfileConfig) -> Made:
    """The vectors related stories made."""
    path = related.vectors_path(cfg)
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path, timeout=30)) as con:
        try:
            rows = con.execute(
                "SELECT id, hash, vec FROM vectors WHERE model=?", (recipe_model(related.RECIPE),)
            )
            return {story: (digest, blob) for story, digest, blob in rows}
        except sqlite3.OperationalError:
            return {}


def _week_vectors(cfg: ProfileConfig, data: _Input, deadline: float, report: bool) -> Made:
    """A vector for every story of the week. Related stories has normally made them."""
    made = _made(cfg)
    todo = [e for e in data.window if made.get(e.id, ("",))[0] != e.hash]
    if todo:
        with closing(related.Vectors(related.vectors_path(cfg))) as store:
            related._embed(cfg, store, todo, deadline, report)
        made = _made(cfg)
    return made


def _update_archive(
    cfg: ProfileConfig, archive: Archive, data: _Input, made: Made,
    deadline: float, report: bool = False,
) -> int:
    archive.prune(data.oldest, data.demoted)
    todo = archive.refresh([e for e in data.lasting if e.day >= data.oldest], made)
    if report:
        print(f"Archive: {len(todo)} older stories to embed.")
    related._embed(cfg, archive, todo, deadline, report)
    return len(todo)


# ── followed stories ─────────────────────────────────────────────────────────

def _about_follows(cfg: ProfileConfig, data: _Input) -> set[str]:
    """Background stories naming a follow by more than a passing mention."""
    matcher = Matcher(data.follows)
    by_id = {f.id: f for f in data.follows}
    sections = cfg.feed_category_map()
    found = set()
    for e in data.entries:
        if e.tier != "T3":
            continue
        title = decode_codes(e.title)
        named = matcher.match(title, e.summary, e.tags, sections.get(e.source, "general"))
        if any(not passing(by_id[i], place, title, e.summary) for i, place in named.items()):
            found.add(e.id)
    return found


def _keep_followed(cfg: ProfileConfig, archive: Archive, data: _Input) -> None:
    """The text only, which needs no model."""
    # One already held stays up to date, followed or not.
    wanted = _about_follows(cfg, data) | archive.followed_ids()
    archive.keep(
        [e for e in data.entries if e.tier == "T3" and e.id in wanted and e.day >= data.oldest],
        # Critical and Notable stories are in `stories`; Noise is not kept.
        gone=[e.id for e in data.entries if e.tier != "T3"],
        oldest=data.oldest,
    )


def _followed_vectors(
    cfg: ProfileConfig, archive: Archive, deadline: float, report: bool = False,
) -> None:
    """Take the vectors related stories made, then make the rest, oldest first."""
    made = _made(cfg)
    ready: list[tuple[str, bytes]] = []
    todo: list[related.Story] = []
    for story in archive.unmade():
        digest, blob = made.get(story.id, ("", b""))
        if digest == story.hash:
            ready.append((story.id, blob))
        else:
            todo.append(story)
    archive.add_blobs(ready)
    if report:
        print(f"Followed stories: {len(todo)} to embed.")
    related._embed(cfg, SimpleNamespace(save=archive.add_vectors), todo, deadline, report)
    print(f"Followed stories: {len(archive.followed_ids())} kept, {len(todo)} newly embedded.")


def _follow_safely(cfg: ProfileConfig, data: _Input, deadline: float) -> None:
    """Never takes previous.json or the upload with it."""
    try:
        with closing(Archive(archive_path(cfg))) as archive:
            _keep_followed(cfg, archive, data)
            _followed_vectors(cfg, archive, deadline)
    except Exception as exc:
        log.warning("previous: followed stories not finished: %s", exc)
        print(f"  (followed stories not finished: {exc})")


# ── matching ─────────────────────────────────────────────────────────────────

def shared_names(
    a: Sequence[str], b: Sequence[str], joined: Mapping[str, Sequence[str]] | None = None,
) -> list[str]:
    """The names both stories list, as keys. A lone surname joins the full name."""
    tidy = Tidier([*a, *b], joined)
    return sorted(tidy.keys(a) & tidy.keys(b))


def enough(alike: float, names: Sequence[str], floor: float, broad_floor: float) -> bool:
    if alike < floor or not names:
        return False
    return alike >= broad_floor or not all(is_broad(n) for n in names)


def pick(candidates: Iterable[tuple[float, str, str]], most: int = MOST) -> list[str]:
    """`candidates` are (similarity, day, id), one per event. The closest first, but
    stories a week or more apart before several from one week."""
    ordered = sorted(candidates, key=lambda c: c[1], reverse=True)
    ordered.sort(key=lambda c: c[0], reverse=True)
    chosen: list[tuple[float, str, str]] = []
    for spread in (7, 0):
        for c in ordered:
            if len(chosen) >= most:
                break
            if c not in chosen and all(
                abs((date.fromisoformat(c[1]) - date.fromisoformat(o[1])).days) >= spread for o in chosen
            ):
                chosen.append(c)
    return [c[2] for c in sorted(chosen, key=lambda c: (c[1], c[0]), reverse=True)]


def _list_hash(cfg: ProfileConfig, e: Entry) -> str:
    said = json.dumps([e.hash, sorted(e.names), cfg.previous.floor, cfg.previous.broad_floor, _RULES])
    return hashlib.sha256(said.encode("utf-8")).hexdigest()[:16]


def _compare(
    cfg: ProfileConfig, archive: Archive, data: _Input, stories: Sequence[Entry],
    made: Made, deadline: float,
) -> None:
    """One pass over the older stories for this group of new ones; then save their lists."""
    floor = cfg.previous.floor
    vectors = [unpack_vector(made[s.id][1]) for s in stories]
    close: list[list[tuple[float, str]]] = [[] for _ in stories]
    # Read as a stream: only one older vector is unpacked at a time.
    rows = archive.con.execute(
        "SELECT id, vec FROM stories WHERE day < ? AND model=?", (data.start, recipe_model(related.RECIPE))
    )
    for n, (old, blob) in enumerate(rows):
        if n % 500 == 0 and time.monotonic() >= deadline:
            raise related.TimeUp
        other = unpack_vector(blob)
        for i, vector in enumerate(vectors):
            alike = math.sumprod(vector, other)
            if alike >= floor:
                close[i].append((alike, old))
    details = archive.details({old for found in close for _, old in found})

    saved = []
    for story, found in zip(stories, close, strict=True):
        best: dict[str, tuple[float, str, str, list[str]]] = {}
        for alike, old in found:
            item = details[old]
            event = item["event"]
            if event == story.event or (story.url and item["url"] == story.url):
                continue
            if item["tier"] != "T1" and data.hidden(item["outlet"], item["tags"]):
                continue
            names = shared_names(story.names, item["names"], cfg.joined_names)
            if not enough(alike, names, floor, cfg.previous.broad_floor):
                continue
            if event not in best or alike > best[event][0]:
                best[event] = (alike, item["day"], old, names)
        chosen = pick((alike, day, old) for alike, day, old, _ in best.values())
        why = {old: (alike, names) for alike, _, old, names in best.values()}
        matches = [[old, round(why[old][0], 3), why[old][1]] for old in chosen]
        saved.append((story.id, _list_hash(cfg, story), story.day, json.dumps(matches, ensure_ascii=False)))
    with archive.con:
        archive.con.executemany("INSERT OR REPLACE INTO lists VALUES (?,?,?,?)", saved)


def _compare_new(
    cfg: ProfileConfig, archive: Archive, data: _Input, made: Made,
    deadline: float, report: bool = False,
) -> int:
    """Lists for the week's new and changed stories, newest first. Earlier ones are kept."""
    with archive.con:
        archive.con.execute("DELETE FROM lists WHERE day < ?", (data.start,))
    have = dict(archive.con.execute("SELECT id, hash FROM lists"))
    todo = [e for e in data.window if have.get(e.id) != _list_hash(cfg, e)]
    for i in range(0, len(todo), _CHUNK):
        _compare(cfg, archive, data, todo[i : i + _CHUNK], made, deadline)
        if report:
            print(f"  compared {min(i + _CHUNK, len(todo))} of {len(todo)}")
    return len(todo)


def build(archive: Archive, data: _Input, listed: Mapping[str, Sequence[str]]) -> dict[str, Any]:
    """The contents of previous.json, from the saved lists. `listed` holds what Related
    stories shows for each story, so nothing is shown twice. Mutes are applied again,
    as they may be newer than the list."""
    saved = {
        story: [m[0] for m in json.loads(matches)]
        for story, matches in archive.con.execute("SELECT id, matches FROM lists")
    }
    details = archive.details({old for found in saved.values() for old in found})
    stories: dict[str, list[str]] = {}
    items: dict[str, dict[str, Any]] = {}
    for story in data.window:
        events = {story.event, *(data.events.get(i, i) for i in listed.get(story.id, []))}
        shown = []
        for old in saved.get(story.id, []):
            item = details.get(old)
            if item is None or item["event"] in events or item["day"] >= data.start:
                continue
            if item["tier"] != "T1" and data.hidden(item["outlet"], item["tags"]):
                continue
            events.add(item["event"])
            shown.append(old)
            items[old] = {
                "title": decode_codes(item["title"]), "outlet": item["outlet"], "date": item["published"],
                "url": item["url"], "summary": item["summary"], "tier": item["tier"], "tags": item["tags"],
            }
        if shown:
            # By the date shown, which can differ from the day the story was fetched.
            stories[story.id] = sorted(shown, key=lambda i: related._instant(items[i]["date"]), reverse=True)
    return {"stories": stories, "items": items}


def _listed(out: Path) -> Mapping[str, Sequence[str]]:
    """What related.json, written just before, lists. Empty when it is not there."""
    try:
        return dict(json.loads((out / related.NAME).read_text(encoding="utf-8"))["stories"])
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def write(cfg: ProfileConfig, out: Path, *, now: datetime | None = None) -> dict[str, Any] | None:
    """Write data/previous.json. Raises when it can't finish in previous.budget_secs;
    what was done by then is kept."""
    if not filled(cfg):
        print("Previous coverage: not filled yet; run `python -m harvester previous-fill` once.")
        return None
    started = time.monotonic()
    deadline = started + cfg.previous.budget_secs
    data = _load(cfg, now or datetime.now(UTC))
    try:
        with closing(Archive(archive_path(cfg))) as archive:
            made = _week_vectors(cfg, data, deadline, report=False)
            embedded = _update_archive(cfg, archive, data, made, deadline)
            compared = _compare_new(cfg, archive, data, made, deadline)
            found = build(archive, data, _listed(out))
        (out / NAME).write_text(json.dumps(found, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(
            f"Previous coverage: {len(found['stories'])} of {len(data.window)} have a list, "
            f"{compared} compared, {embedded} newly embedded, took {time.monotonic() - started:.0f}s."
        )
    finally:
        # Also when the above failed, so that no story is lost to it.
        _follow_safely(cfg, data, deadline)
    return found


# ── deleted stories, for search ──────────────────────────────────────────────

# publish.py refuses a folder of this name.
OLDER = "older"


def write_older(cfg: ProfileConfig, data: Path) -> int:
    """Write data/older/YYYY-MM.json: the stories the archive keeps that this export no
    longer has, so the private site's search still finds them. No other screen reads
    them. Runs after the export. Returns how many there are."""
    path = archive_path(cfg)
    if not cfg.previous.enabled or not path.is_file():
        return 0

    def read(file: Path) -> Any:
        return json.loads(file.read_text(encoding="utf-8"))

    def save(file: Path, found: Any) -> None:
        file.write_text(json.dumps(found, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # What search covers already.
    files = (data / "index-7d.json", *(data / "archive").glob("*.json"))
    seen = {a["id"] for f in files for a in read(f)["items"]}
    personal = read(data / "personal.json")
    sources, tags = set(personal["mutes"]["sources"]), set(personal["mutes"]["tags"])
    saved = set(personal.get("saved", []))

    columns = "id, day, published, title, outlet, url, summary, tags, tier, event"
    # Opened read only: nothing is created or changed.
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)) as con:
        rows = con.execute(
            f"SELECT {columns} FROM stories UNION ALL SELECT {columns} FROM followed ORDER BY published DESC"
        ).fetchall()

    months: dict[str, list[dict[str, Any]]] = {}
    kept: list[dict[str, Any]] = []
    for story, day, published, title, outlet, url, summary, tagged, tier, event in rows:
        if story in seen:
            continue
        seen.add(story)
        card = {
            "id": story, "feed_name": outlet, "url": url, "title": decode_codes(title),
            "published_at": published, "fetched_at": day, "tier": tier, "enrich_summary": summary,
            "tags": json.loads(tagged), "archived": True,
        }
        if event != story:
            card["cluster_id"] = event
        # A saved story stays on the Saved screen, muted or not.
        if story in saved:
            kept.append(card)
        # As everywhere else, a mute hides all but a Critical story.
        if tier != "T1" and (outlet in sources or any(normalise(t) in tags for t in card["tags"])):
            continue
        months.setdefault(day[:7], []).append(card)

    total = sum(len(items) for items in months.values())
    if months:
        (data / OLDER).mkdir(exist_ok=True)
        for month, items in months.items():
            save(data / OLDER / f"{month}.json", {"total": len(items), "items": items})
        # Last, so the site never looks for a file that was not written.
        meta = read(data / "meta.json")
        meta["older"] = {"months": sorted(months, reverse=True), "stories": total}
        save(data / "meta.json", meta)
    if kept:
        held = read(data / "saved.json")["items"] + kept
        save(data / "saved.json", {"total": len(held), "items": held})
    return total


def fill(cfg: ProfileConfig, *, now: datetime | None = None) -> int:
    """Build the archive and the week's lists, with no time limit. Safe to stop and run
    again. Returns a process exit code."""
    started = time.monotonic()
    data = _load(cfg, now or datetime.now(UTC))
    with closing(Archive(archive_path(cfg))) as archive:
        print(f"{len(data.lasting)} Critical and Notable stories, {len(data.window)} from the last week.")
        try:
            _keep_followed(cfg, archive, data)  # first: it needs no model
            made = _week_vectors(cfg, data, math.inf, report=True)
            _update_archive(cfg, archive, data, made, math.inf, report=True)
            compared = _compare_new(cfg, archive, data, made, math.inf, report=True)
            archive.mark_filled()
            _followed_vectors(cfg, archive, math.inf, report=True)
        except (related.RelatedError, EmbeddingError) as exc:
            print(f"Stopped: {exc}. Run it again to carry on.")
            return 1
    print(f"Done in {time.monotonic() - started:.0f}s: {compared} lists. The next upload includes them.")
    return 0
