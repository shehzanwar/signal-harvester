"""Export pipeline data as static JSON for the public demo and the private site.

Usage: python -m harvester --profile <profile> export [--out output/site-data]

Writes <out>/data/*.json only; the frontend is built separately. The demo is
public, so every field is listed explicitly below: article text, the RSS teaser,
taste-profile matches and anything else not on a list never leaves the machine.

The private export (private=True) is for the owner's site behind a login. It adds
taste matches, library links and the text of free articles, and bundles the
detail of older days into one file per month so the file count stays flat. The
text has files of its own, so a phone can keep the ones it already holds.

Layout (all under data/):
  meta.json, profile.json, stats.json, trends.json
  index-today.json    cards fetched on the latest run day
  index-7d.json       cards fetched in the 7 days up to that day
  archive/YYYY-MM.json  older cards by month, loaded on scroll or search
  detail/YYYY-MM-DD.json  {id: rationales, entities}, loaded when a story is opened.
                      Private export: also `words`, the length of the article text
  text/YYYY-MM-DD.json    private export only: {id: {"reader_text": ...}}, one file
                      beside each detail file that has any; meta.json gives each
                      file a fingerprint
  memories.json       older T1 cards for the "On This Day" panel
  rising.json         names in the news much more than the week before (rising.py)
  sources.json        one line per outlet for 30 days (outlets.py). Private export:
                      also how many stories matched follows and interests

The export also adds to output/history/daily.db (history.py): counts by day.
  personal.json       private export only: follows, mutes, saves and weights
                      (harvester/personal.py)
  saved.json          private export only: the saved stories, card and detail together
  names.json          private export only: people and places named in the week's
                      stories, offered when adding a follow

Each card says which follows its story names and how relevant it is, 0 to 3
(harvester/follows.py). The demo uses the profile's follows only.
"""
from __future__ import annotations

import gzip
import hashlib
import html
import json
import logging
import re
import shutil
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from harvester import history, outlets
from harvester.access import access_level, library_link, reader_text
from harvester.cluster import attach_cluster_metadata
from harvester.config import ProfileConfig
from harvester.enrich.prompts import PROMPT_VERSION
from harvester.follows import Matcher, agreeing_interests, passing, relevance
from harvester.personal import State, load_state, profile_follows
from harvester.rising import rising
from harvester.store.db import Database

log = logging.getLogger(__name__)

DEFAULT_OUT = "output/site-data"

CARD_FIELDS = (
    "id", "feed_name", "url", "title", "published_at", "fetched_at", "tier",
    "enrich_summary", "sentiment_label", "sentiment_score", "tags", "niches",
    "category", "subcategory", "cluster_id", "cluster_size", "cluster_sources",
    "social", "social_score", "predicted_reaction_label", "predicted_reaction_score",
    "follows", "relevance", "follow_places", "interests", "access", "free_link",
)
DETAIL_FIELDS = (
    "tier_rationale", "sentiment_rationale", "predicted_reaction_rationale",
    "entities", "enriched_at", "also",
)
# Added by the private export only. publish.py refuses to publish such an export.
PRIVATE_CARD_FIELDS = ("taste_match", "library")

# "On This Day" shows T1 stories published 7 and 30 days ago. The margins keep it
# working when the PC has been off for a few days since the last export.
_MEMORY_AGES = (range(6, 11), range(29, 35))
_MAX_NAMES = 3000
# Longer "articles" are comment pages and the like: offer only the original.
_MAX_TEXT_WORDS = 20_000
# An HTML code such as &#8217; or &amp;. Only with its semicolon, so "&copy=1" stays.
_ENTITY = re.compile(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);")


def decode_codes(text: str) -> str:
    """HTML codes as characters, decoded once. For output that is shown as plain text:
    the database keeps what the feed sent, so ids and vector hashes don't change."""
    return _ENTITY.sub(lambda m: html.unescape(m[0]), text)


def _card(article: dict[str, Any], private: bool) -> dict[str, Any]:
    fields = CARD_FIELDS + PRIVATE_CARD_FIELDS if private else CARD_FIELDS
    card = {k: article.get(k) for k in fields}
    if (card.get("cluster_size") or 1) <= 1:
        card["cluster_size"] = card["cluster_sources"] = None
    if not card.get("social_score"):
        card["social_score"] = None
    # tags stays even when empty (the UI reads its length).
    if not card.get("relevance"):
        card["relevance"] = None
    return {k: v for k, v in card.items() if k == "tags" or v not in (None, "", [])}


def _detail(article: dict[str, Any]) -> dict[str, Any]:
    return {k: article[k] for k in DETAIL_FIELDS if article.get(k) not in (None, "", [])}


def add_relevance(
    articles: list[dict[str, Any]], cfg: ProfileConfig, state: State | None = None
) -> None:
    """Set `follows` and `relevance` on each article.

    Without `state` only the profile counts: that is all the demo may know. With
    it (the private export) the follows are the current ones, and More and Less
    taps move the score by up to 1.
    """
    follows = state.active() if state else profile_follows(cfg.follows)
    matcher = Matcher(follows)
    by_id = {f.id: f for f in follows}
    interest_tags = {key: niche.tags for key, niche in cfg.niches.items()}
    for a in articles:
        tags = a.get("tags") or []
        found = matcher.match(
            a.get("title") or "", a.get("enrich_summary") or "", tags, a.get("category") or ""
        )
        agreeing = agreeing_interests(tags, a.get("niches") or [], interest_tags)
        score: float = relevance(found, bool(agreeing))
        if state:
            moved = score + state.adjustment(a.get("feed_name", ""), tags, found)
            score = round(max(0.0, min(3.0, moved)), 2)
        a["follows"] = list(found)
        a["interests"] = agreeing
        title, summary = a.get("title") or "", a.get("enrich_summary") or ""
        a["follow_places"] = {
            fid: "passing" if passing(by_id[fid], place, title, summary) else place
            for fid, place in found.items()
        }
        a["relevance"] = int(score) if score == int(score) else score


def _instant(when: str | None) -> float:
    """Sources write offsets differently, so times can't be compared as text."""
    try:
        return datetime.fromisoformat((when or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def add_coverage(
    articles: list[dict[str, Any]], cfg: ProfileConfig, private: bool = False
) -> None:
    """Set `access`, `free_link` and `also` from the other outlets covering each story.

    On the private site a library outlet counts as free.
    """
    cover(articles, {a["id"]: access_level(a, cfg) for a in articles}, private)


def cover(articles: list[dict[str, Any]], levels: dict[str, str], private: bool = False) -> None:
    """add_coverage, once each story's access level is known."""
    def free(a: dict[str, Any]) -> bool:
        return levels[a["id"]] == "free" or (private and a.get("library") is not None)

    clusters: dict[str, list[dict[str, Any]]] = {}
    for a in articles:
        clusters.setdefault(a.get("cluster_id") or a["id"], []).append(a)

    for members in clusters.values():
        # One link per outlet, free ones first, then in the order they were published.
        ordered = sorted(members, key=lambda m: (not free(m), _instant(m.get("published_at"))))
        for a in members:
            a["access"] = None if levels[a["id"]] == "free" else levels[a["id"]]
            others: dict[str, dict[str, Any]] = {}
            for m in ordered:
                name = m.get("feed_name", "")
                if name != a.get("feed_name") and name not in others:
                    others[name] = {
                        "outlet": name,
                        "url": m.get("url", ""),
                        "title": m.get("title", ""),
                        "published_at": m.get("published_at"),
                        **({} if free(m) else {"access": levels[m["id"]]}),
                    }
            a["also"] = list(others.values())
            best = next((m for m in ordered if free(m)), None)
            a["free_link"] = (
                {"outlet": best.get("feed_name", ""), "url": best.get("url", "")}
                if best and not free(a)
                else None
            )


def _figures(
    cfg: ProfileConfig, articles: list[dict[str, Any]], latest: str, state: State | None
) -> dict[str, Any]:
    """The daily totals, rising.json and sources.json. Never stops the export."""
    made: dict[str, Any] = {}

    def attempt(what: str, make: Any) -> Any:
        try:
            return make()
        except Exception as exc:  # the site goes up with or without them
            log.warning("export: no %s this time: %s", what, exc)
            print(f"  (no {what} this time: {exc})")
            return None

    path = history.history_path(cfg)
    attempt("daily totals", lambda: history.update(
        path, cfg.profile, articles, cfg.joined_names, cfg.retention.t3_days))
    if state:
        attempt("daily totals of matches",
                lambda: history.update_matched(path, cfg.profile, articles))

    muted = state.muted_tags if state else set()
    made["rising.json"] = attempt(
        "Rising list", lambda: rising(articles, latest, cfg.joined_names, muted))

    def sources() -> dict[str, Any]:
        first, last = outlets.window(latest)
        return outlets.report(
            articles, latest, [f.name for f in cfg.feeds], cfg.feed_category_map(),
            history.totals(path, cfg.profile, first, last),
            history.matched_totals(path, cfg.profile, first, last) if state else None,
        )

    made["sources.json"] = attempt("Sources list", sources)
    return {name: found for name, found in made.items() if found is not None}


def export_site(cfg: ProfileConfig, out_dir: str = DEFAULT_OUT, private: bool = False) -> None:
    data_dir = Path(out_dir) / "data"
    # Start empty so a month or day that dropped out of the database does not linger.
    if data_dir.exists():
        shutil.rmtree(data_dir)
    (data_dir / "archive").mkdir(parents=True)
    (data_dir / "detail").mkdir()
    if private:
        (data_dir / "text").mkdir()

    db = Database.from_config(cfg)
    articles = db.get_enriched_articles()
    # Taps are only ever read for the private export.
    state = None
    if private:
        db.init_schema()
        state = load_state(db, profile_follows(cfg.follows))
    # The section first: a follow can be limited to some sections.
    cat_map = cfg.feed_category_map()
    subcat_map = cfg.feed_subcategory_map()
    for a in articles:
        a["title"] = decode_codes(a["title"] or "")
        a["category"] = cat_map.get(a.get("feed_name", ""), "general")
        a["subcategory"] = subcat_map.get(a.get("feed_name", ""), "")
    add_relevance(articles, cfg, state)

    # Over the whole set, so a cluster split across files still counts every source.
    attach_cluster_metadata(articles)
    for a in articles:
        if private:
            a["library"] = library_link(a.get("url", ""), cfg)
    add_coverage(articles, cfg, private)

    # "Today" is the latest day with articles, not the clock's: the same rule the
    # live API uses, so a re-export in the evening does not come out empty.
    days = [(a.get("fetched_at") or "")[:10] for a in articles]
    latest = max(days, default="") or datetime.now(UTC).strftime("%Y-%m-%d")
    latest_date = date.fromisoformat(latest)
    week_start = (latest_date - timedelta(days=6)).isoformat()
    memory_days = {
        (latest_date - timedelta(days=age)).isoformat() for ages in _MEMORY_AGES for age in ages
    }

    today: list[dict[str, Any]] = []
    week: list[dict[str, Any]] = []
    months: dict[str, list[dict[str, Any]]] = {}
    details: dict[str, dict[str, Any]] = {}
    texts: dict[str, dict[str, dict[str, str]]] = {}
    memories: list[dict[str, Any]] = []
    saved: list[dict[str, Any]] = []
    names: Counter[str] = Counter()
    for a, day in zip(articles, days, strict=True):
        card = _card(a, private)
        if day >= week_start:
            week.append(card)
            if day == latest:
                today.append(card)
        else:
            months.setdefault(day[:7] or "unknown", []).append(card)
        detail = _detail(a)
        # Private: one file per day for the last week, one per month before that.
        key = (day if not private or day >= week_start else day[:7]) or "unknown"
        details.setdefault(key, {})[a["id"]] = detail
        # Text is only kept for retention.raw_data_days, so only recent days have it.
        text = reader_text(a, cfg) if private else None
        text = decode_codes(text) if text else None
        words = len(text.split()) if text else 0
        if text and words <= _MAX_TEXT_WORDS:
            detail["words"] = words
            texts.setdefault(key, {})[a["id"]] = {"reader_text": text}
        else:
            text = None
        if state and a["id"] in state.saved:
            # A saved story carries its text with it, however old it gets.
            saved.append({**card, **detail, **({"reader_text": text} if text else {})})
        if private and day >= week_start and a.get("tier") != "NOISE":
            names.update({n.strip() for n in a.get("entities") or [] if n.strip()})
        if a.get("tier") == "T1" and (a.get("published_at") or "")[:10] in memory_days:
            memories.append(card)

    profile_info = {
        "profile": cfg.profile,
        "dashboard_title": cfg.dashboard_title,
        "watch_topics": cfg.watch_topics,
        "feeds": [{"name": f.name, "url": f.url, "trust": f.trust} for f in cfg.feeds],
        "model": cfg.llm.model,
        "niches": {key: {"label": n.label, "emoji": n.emoji} for key, n in cfg.niches.items()},
        "follows": [{"id": f.id, "label": f.label, "kind": f.kind} for f in cfg.follows],
    }
    meta = {
        "exported_at": datetime.now(UTC).isoformat(),
        "prompt_version": PROMPT_VERSION,
        "total_articles": len(articles),
        "profile": cfg.profile,
        "static": True,
        "archive": sorted(months, reverse=True),
    }
    if private:
        meta["private"] = True
        meta["detail_days"] = sorted((d for d in details if len(d) == 10), reverse=True)

    sizes: dict[str, tuple[int, int]] = {}

    def write(name: str, obj: Any) -> bytes:
        raw = json.dumps(obj, ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")
        (data_dir / name).write_bytes(raw)
        sizes[name] = (len(raw), len(gzip.compress(raw, 6)))
        return raw

    write("index-today.json", {"total": len(today), "items": today})
    write("index-7d.json", {"total": len(week), "items": week})
    for month, items in months.items():
        write(f"archive/{month}.json", {"total": len(items), "items": items})
    for day, entries in details.items():
        write(f"detail/{day}.json", entries)
    if private:
        # Sorted, so a day nothing has happened to is the same file, byte for byte.
        meta["text_files"] = {
            key: hashlib.sha256(write(f"text/{key}.json", dict(sorted(entries.items())))).hexdigest()[:16]
            for key, entries in sorted(texts.items())
        }
    write("memories.json", {"total": len(memories), "items": memories})
    for name, found in _figures(cfg, articles, latest, state).items():
        write(name, found)
    write("stats.json", db.get_stats())
    write("trends.json", db.get_trends(days=30))
    write("profile.json", profile_info)
    write("meta.json", meta)
    if state:
        write("personal.json", state.to_json())
        write("saved.json", {"total": len(saved), "items": saved})
        write("names.json", {"names": names.most_common(_MAX_NAMES)})

    def report(label: str, names: list[str]) -> None:
        raw = sum(sizes[n][0] for n in names)
        gz = sum(sizes[n][1] for n in names)
        print(f"  {label:<28} {raw / 1024:>9.1f} KB  {gz / 1024:>8.1f} KB gzipped")

    print(f"\nData files written to {data_dir}:")
    for name in ("index-today.json", "index-7d.json", "memories.json"):
        report(name, [name])
    report(f"archive/ ({len(months)} files)", [n for n in sizes if n.startswith("archive/")])
    report(f"detail/ ({len(details)} files)", [n for n in sizes if n.startswith("detail/")])
    if private:
        report(f"text/ ({len(texts)} files)", [n for n in sizes if n.startswith("text/")])
    report("first paint (today + small)", [
        "index-today.json", "meta.json", "profile.json", "stats.json", "trends.json",
    ])
    print(f"\nExport complete: {len(articles)} articles")
