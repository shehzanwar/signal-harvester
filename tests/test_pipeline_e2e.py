"""End-to-end characterization test for run_pipeline().

Runs the whole pipeline against a fully faked network and LLM and compares a
normalized snapshot of everything it produces (DB rows, output files, Discord
messages, LLM call shapes) with tests/fixtures/pipeline_snapshot.json. It exists
so structural refactors of pipeline.py / the store can be shown to be
behaviour-preserving ("same outputs on a recorded run").

Only the network edges are faked (httpx.get/post, trafilatura.fetch_url, the
Lemmy throttle), so the real fetch/extract/enrich/cluster/social/export/prune code
runs. To regenerate after an *intentional* behaviour change:

    UPDATE_SNAPSHOT=1 pytest tests/test_pipeline_e2e.py
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from harvester.config import ProfileConfig
from harvester.pipeline import run_pipeline
from harvester.store.db import Database

SNAPSHOT = Path(__file__).parent / "fixtures" / "pipeline_snapshot.json"

# url -> (feed, title, description)
ARTICLES = {
    "https://news.test/openssl": ("Tech", "CRITICAL OpenSSL vulnerability exploited in the wild",
                                  "A critical OpenSSL flaw is being actively exploited against servers worldwide."),
    "https://news.test/gpu": ("Tech", "NOTABLE new GPU architecture announced by vendor",
                              "The vendor announced a new GPU architecture with large efficiency gains."),
    "https://news.test/blog": ("Tech", "Live blog: product launch event",
                               "Follow along as the company unveils its newest products."),
    "https://news.test/kernel": ("Tech", "NOTABLE kernel release adds scheduler features",
                                 "The new kernel release adds several scheduler features and drivers."),
    "https://news.test/compiler": ("Tech", "FLAKY compiler update changes optimizer defaults",
                                   "A compiler update changes optimizer defaults for release builds."),
    "https://news.test/outage": ("Tech", "BAD database outage postmortem published",
                                 "The vendor published a postmortem of last week's database outage."),
    "https://news.test/bank-openssl": ("Finance", "CRITICAL OpenSSL vulnerability exploited widely, banks patch",
                                       "Banks are patching systems after the OpenSSL vulnerability was exploited."),
    "https://news.test/rates": ("Finance", "CRITICAL central bank raises interest rates sharply",
                                "The central bank raised interest rates by a full point on Thursday."),
    "https://news.test/earnings": ("Finance", "Quarterly earnings beat expectations for retailer",
                                   "The retailer reported quarterly earnings above analyst expectations."),
}

HN_POINTS = {"https://news.test/rates": 800, "https://news.test/openssl": 10}
LEMMY_SCORE = {"https://news.test/gpu": 25}
MASTODON = {"https://news.test/earnings": (40, 12)}


def _rss(feed: str) -> bytes:
    items = "".join(
        f"<item><title>{t}</title><link>{u}</link><guid>{u}</guid>"
        f"<pubDate>Sat, 05 Dec 2026 10:00:00 GMT</pubDate><description>{d}</description></item>"
        for u, (f, t, d) in ARTICLES.items() if f == feed
    )
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>{feed}</title>{items}</channel></rss>'.encode()


class _Resp:
    def __init__(self, status_code=200, content=b"", payload=None, headers=None):
        self.status_code = status_code
        self.content = content
        self._payload = payload
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("error", request=None, response=self)  # type: ignore[arg-type]

    def json(self):
        return self._payload


def _valid_enrichment(title: str) -> dict[str, Any]:
    tier = "T1" if "CRITICAL" in title else "T2" if "NOTABLE" in title else "T3"
    n_entities = 12 if "kernel" in title else 3  # >8 exercises truncation
    return {
        "summary": f"{title} - a short summary of the story for the briefing reader.",
        "tier": tier,
        "tier_rationale": f"Judged {tier} from the headline.",
        "editorial_tone": {"label": "neutral", "score": 0.0, "rationale": "Plain reporting."},
        "predicted_reaction": {"label": "neutral", "score": 0.0, "rationale": "Mild interest."},
        "tags": ["tag-a", "tag-b", "tag-c"],
        "entities": [f"Entity {i}" for i in range(n_entities)],
    }


class _Fakes:
    def __init__(self) -> None:
        self.llm_calls: dict[str, list[list[str]]] = {}
        self.discord: list[dict[str, Any]] = []
        self.get_hosts: dict[str, int] = {}

    def get(self, url, params=None, headers=None, **kw):
        host = re.sub(r"^https?://([^/]+).*$", r"\1", url)
        self.get_hosts[host] = self.get_hosts.get(host, 0) + 1
        if host == "feeds.test":
            feed = "Tech" if "tech" in url else "Finance"
            return _Resp(content=_rss(feed), headers={"ETag": f'"{feed.lower()}-1"'})
        if url.endswith("/v1/models"):
            return _Resp(payload={"data": []})
        if host == "hn.algolia.com":
            pts = HN_POINTS.get(params["query"])
            hits = [{"points": pts, "num_comments": 5, "objectID": "42"}] if pts else []
            return _Resp(payload={"hits": hits})
        if host == "lemmy.world":
            score = LEMMY_SCORE.get(params["q"])
            posts = [{"counts": {"score": score, "comments": 3}, "post": {"ap_id": "https://lemmy.test/p/1"}}] if score else []
            return _Resp(payload={"posts": posts})
        if host == "mastodon.social":
            return _Resp(payload=[
                {"url": u, "history": [{"uses": str(uses), "accounts": str(acc)}]}
                for u, (uses, acc) in MASTODON.items()
            ])
        raise AssertionError(f"unexpected GET {url}")

    def post(self, url, json=None, timeout=None, **kw):
        if "discord.test" in url:
            self.discord.append(json["embeds"][0])
            return _Resp(status_code=204)
        assert url.endswith("/chat/completions"), url
        msgs = json["messages"]
        if msgs[0]["content"].startswith("You are writing a short morning news briefing"):
            return self._completion("Fake morning briefing: the top stories are summarised here.")
        title = re.search(r"^TITLE: (.*)$", msgs[1]["content"], re.M).group(1)  # type: ignore[union-attr]
        calls = self.llm_calls.setdefault(title, [])
        calls.append([m["role"] for m in msgs])
        invalid = json_dumps({"tier": "T9"})
        if "BAD" in title or ("FLAKY" in title and len(calls) == 1):
            return self._completion(invalid)
        return self._completion(json_dumps(_valid_enrichment(title)))

    @staticmethod
    def _completion(content: str) -> _Resp:
        return _Resp(payload={
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        })


def json_dumps(obj: Any) -> str:
    return json.dumps(obj)


def _cfg(tmp_path: Path, concurrency: int) -> ProfileConfig:
    return ProfileConfig.model_validate({
        "profile": "e2e",
        "dashboard_title": "E2E Briefing",
        "feeds": [
            {"name": "Tech", "url": "https://feeds.test/tech.xml", "trust": "high", "category": "technology"},
            {"name": "Finance", "url": "https://feeds.test/fin.xml", "trust": "medium", "category": "finance"},
        ],
        "watch_topics": ["security", "markets"],
        "sentiment_target": "a security-minded reader",
        "tiers": {"T1": "critical events", "T2": "notable events", "T3": "background"},
        "t1_daily_cap": 2,
        "llm": {"backend": "llamacpp", "base_url": "http://localhost:11435/v1", "model": "fake-model",
                "concurrency": concurrency},
        "output": {"root": str(tmp_path / "out"), "formats": ["json", "markdown"],
                   "obsidian_vault": str(tmp_path / "vault")},
        "retention": {"article_days": 90, "health_days": 30},
    })


def _norm(text: str, today: str, run_id: str) -> str:
    text = text.replace(today, "<DATE>").replace(run_id, "<RUN>")
    text = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:\d{2}|Z)?", "<TS>", text)
    return re.sub(r"\b\d{2}:\d{2}(:\d{2})?\b", "<TIME>", text)


def _snapshot(tmp_path: Path, counts: dict[str, int], fakes: _Fakes) -> dict[str, Any]:
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    con = sqlite3.connect(tmp_path / "out" / "e2e.db")
    con.row_factory = sqlite3.Row

    def rows(sql: str) -> list[dict[str, Any]]:
        return [dict(r) for r in con.execute(sql)]

    run = rows("SELECT * FROM runs")
    assert len(run) == 1
    run_id = run[0]["id"]

    articles = rows("""SELECT a.url, a.feed_name, a.title, a.status, a.retry_count, a.cluster_id, a.extracted_text,
                              e.tier, e.summary, e.tier_rationale, e.sentiment_label, e.sentiment_score,
                              e.predicted_reaction_label, e.tags, e.entities, e.niches, e.demoted_from_t1,
                              e.model, e.prompt_version
                       FROM articles a LEFT JOIN enrichments e ON e.article_id = a.id ORDER BY a.url""")
    id_to_url = {r["id"]: r["url"] for r in rows("SELECT id, url FROM articles")}
    for a in articles:
        a["cluster_founder"] = id_to_url.get(a.pop("cluster_id"))
        a["extracted_text"] = (a["extracted_text"] or "")[:80]

    def under(root: Path) -> dict[str, str]:
        out = {}
        for p in sorted(root.rglob("*")):
            rel_path = p.relative_to(root).as_posix()
            if p.is_file() and "weekly" not in rel_path:  # the weekly digest only exists on Sundays
                out[_norm(rel_path, today, run_id)] = _norm(p.read_text(encoding="utf-8"), today, run_id)
        return out

    return {
        "counts": counts,
        "run": {k: run[0][k] for k in ("profile", "fetched", "new", "enriched", "failed")},
        "run_notes": json.loads(run[0]["notes"]),
        "articles": articles,
        "social_signals": rows(
            "SELECT a.url, s.source, s.score, s.comments, s.permalink FROM social_signals s "
            "JOIN articles a ON a.id = s.article_id ORDER BY a.url, s.source"),
        "feed_health": rows("SELECT feed_name, article_count, error FROM feed_health ORDER BY feed_name"),
        "feed_cache": rows("SELECT url, etag, last_modified, article_count, max_articles FROM feed_cache ORDER BY url"),
        "llm_calls": fakes.llm_calls,
        "discord": fakes.discord,
        "http_get_hosts": fakes.get_hosts,
        "digest_files": under(tmp_path / "out" / "digests"),
        "article_json_files": sorted(_norm(p.name, today, run_id)
                                     for p in (tmp_path / "out" / "articles").rglob("*.json")),
        "obsidian_files": under(tmp_path / "vault"),
    }


@pytest.mark.parametrize("concurrency", [1, 2])
def test_run_pipeline_matches_recorded_snapshot(tmp_path, monkeypatch, concurrency):
    fakes = _Fakes()
    monkeypatch.setattr(httpx, "get", fakes.get)
    monkeypatch.setattr(httpx, "post", fakes.post)
    monkeypatch.setattr("trafilatura.fetch_url", lambda url, *a, **k: None)  # force the feed-summary fallback
    monkeypatch.setattr("harvester.social._lemmy_throttle.wait", lambda: None)
    monkeypatch.setattr("harvester.enrich.client.time.sleep", lambda *_: None)
    monkeypatch.setenv("DISCORD_BRIEFING_WEBHOOK_URL", "https://discord.test/hook")
    monkeypatch.delenv("NTFY_TOPIC", raising=False)

    cfg = _cfg(tmp_path, concurrency)
    # The entries are dated; without this a later run would treat them as a new feed's backlog.
    db = Database.from_config(cfg)
    db.init_schema()
    db.save_feed_starts(["Tech", "Finance"], "2026-12-05T00:00:00+00:00")
    counts = run_pipeline(cfg)
    snap = _snapshot(tmp_path, counts, fakes)

    # Thread scheduling can reorder concurrent LLM calls but not their content.
    snap["llm_calls"] = {k: snap["llm_calls"][k] for k in sorted(snap["llm_calls"])}

    if os.environ.get("UPDATE_SNAPSHOT") == "1" and concurrency == 1:
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(json.dumps(snap, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        pytest.skip("snapshot updated")

    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert json.loads(json.dumps(snap, sort_keys=True, ensure_ascii=False)) == expected


def test_run_completes_when_the_embedding_server_is_down(tmp_path, monkeypatch):
    """Embeddings on, but no server answers and the binary is missing: the daily run
    still finishes with the same counts, and no vectors are stored."""
    fakes = _Fakes()
    monkeypatch.setattr(httpx, "get", fakes.get)
    monkeypatch.setattr(httpx, "post", fakes.post)
    monkeypatch.setattr("trafilatura.fetch_url", lambda url, *a, **k: None)
    monkeypatch.setattr("harvester.social._lemmy_throttle.wait", lambda: None)
    monkeypatch.setattr("harvester.enrich.client.time.sleep", lambda *_: None)
    monkeypatch.setenv("DISCORD_BRIEFING_WEBHOOK_URL", "https://discord.test/hook")
    monkeypatch.delenv("NTFY_TOPIC", raising=False)

    cfg = _cfg(tmp_path, 1)
    cfg.embeddings.enabled = True
    cfg.embeddings.port = 1
    cfg.embeddings.server_path = str(tmp_path / "no-such-server.exe")
    db = Database.from_config(cfg)
    db.init_schema()
    db.save_feed_starts(["Tech", "Finance"], "2026-12-05T00:00:00+00:00")
    counts = run_pipeline(cfg)
    baseline = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["counts"]
    assert counts == baseline
    assert db.count_embeddings() == 0
