"""Embeddings: vector packing, calibration, text recipes, the table, the stage and its
fallback. A fake embedding server stands in for llama-server; no model is loaded."""
from __future__ import annotations

import http.client
import json
import math
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from harvester.config import EmbeddingsConfig, ProfileConfig
from harvester.embed import (
    DOC_PREFIX,
    EmbeddingClient,
    EmbeddingError,
    EmbeddingServer,
    build_text,
    calibrate,
    cosine,
    document_input,
    pack_vector,
    percentile,
    recipe_model,
    unpack_vector,
)
from harvester.stages import embed as embed_stage
from harvester.stages.context import RunContext
from harvester.store.db import Database

DIM = 8


def _fake_vec(text: str) -> list[float]:
    """Deterministic pseudo-embedding from the text's words (same words -> same vector)."""
    v = [0.0] * DIM
    for w in text.lower().split():
        v[sum(map(ord, w)) % DIM] += 1.0
    return v


class _Handler(BaseHTTPRequestHandler):
    # With HTTP/1.0 the server closes first. On some Windows PCs the client then gets a
    # reset, or nothing at all, instead of the reply that was already sent.
    protocol_version = "HTTP/1.1"

    def log_message(self, *a) -> None:
        pass

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.extend(body["input"])
        if self.server.fail:
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = [{"index": i, "embedding": _fake_vec(t)} for i, t in enumerate(body["input"])]
        raw = json.dumps({"data": data[::-1]}).encode()  # out of order on purpose
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:
        # The same PCs can turn the client's own close into a reset, after the reply.
        if not isinstance(sys.exception(), ConnectionResetError):
            super().handle_error(request, client_address)


@pytest.fixture
def fake_server():
    srv = _Server(("127.0.0.1", 0), _Handler)
    srv.seen, srv.fail = [], False
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _ecfg(port: int, **kw) -> EmbeddingsConfig:
    return EmbeddingsConfig(enabled=True, host="127.0.0.1", port=port, **kw)


# ---------------------------------------------------------------- vectors


def test_pack_unpack_roundtrip_is_normalised_float32_little_endian():
    blob = pack_vector([3.0, 4.0, 0.0])
    assert len(blob) == 12
    assert blob[:4] == b"\x9a\x99\x19\x3f"  # 0.6f little-endian
    back = unpack_vector(blob)
    assert back == pytest.approx([0.6, 0.8, 0.0], abs=1e-6)
    assert math.sqrt(sum(x * x for x in back)) == pytest.approx(1.0, abs=1e-6)


def test_unpack_rejects_a_blob_that_is_not_float32():
    with pytest.raises(ValueError):
        unpack_vector(b"\x00\x01\x02")


def test_cosine_of_normalised_vectors():
    a, b = unpack_vector(pack_vector([1, 0])), unpack_vector(pack_vector([1, 1]))
    assert cosine(a, a) == pytest.approx(1.0, abs=1e-6)
    assert cosine(a, b) == pytest.approx(math.sqrt(0.5), abs=1e-6)


def test_zero_vector_does_not_divide_by_zero():
    assert unpack_vector(pack_vector([0.0, 0.0])) == [0.0, 0.0]


# ---------------------------------------------------------------- calibration


def test_calibrate_maps_between_the_two_set_values_and_clamps():
    assert calibrate(0.3, 0.3, 0.8) == 0.0
    assert calibrate(0.8, 0.3, 0.8) == 1.0
    assert calibrate(0.55, 0.3, 0.8) == pytest.approx(0.5)
    assert calibrate(0.1, 0.3, 0.8) == 0.0
    assert calibrate(0.95, 0.3, 0.8) == 1.0
    with pytest.raises(ValueError):
        calibrate(0.5, 0.8, 0.3)


def test_percentile_interpolates():
    vals = [0.0, 1.0, 2.0, 3.0, 4.0]
    assert percentile(vals, 50) == 2.0
    assert percentile(vals, 95) == pytest.approx(3.8)
    assert percentile(vals, 0) == 0.0 and percentile(vals, 100) == 4.0


# ---------------------------------------------------------------- recipes


ART = {
    "title": "Example Corp posts quarterly results",
    "extracted_text": "[feed summary]\n" + "word " * 300,
    "summary": "<p>Feed teaser</p>",
    "enrich_summary": "A short house-style summary.",
}


def test_title_text_recipe_drops_the_marker_and_cuts_to_500_chars():
    t = build_text(ART, "title+text")
    title, body = t.split("\n\n")
    assert title == ART["title"]
    assert "[feed summary]" not in body
    assert len(body) == 500


def test_title_text_falls_back_to_the_feed_teaser_when_the_text_is_gone():
    assert build_text({**ART, "extracted_text": None}, "title+text").endswith("Feed teaser")


def test_title_summary_recipe_uses_our_summary():
    assert build_text(ART, "title+summary") == "Example Corp posts quarterly results\n\nA short house-style summary."


def test_document_input_carries_the_document_prefix_and_stays_short():
    out = document_input({**ART, "enrich_summary": "x " * 5000}, "title+summary")
    assert out.startswith(DOC_PREFIX)
    assert len(out) <= len(DOC_PREFIX) + 1400


def test_recipe_model_names():
    assert recipe_model("title+summary") == "nomic-v2-moe:title+summary"
    with pytest.raises(ValueError):
        recipe_model("nope")


# ---------------------------------------------------------------- client


def test_the_fake_server_leaves_the_client_to_close(fake_server):
    con = http.client.HTTPConnection("127.0.0.1", fake_server.server_port, timeout=5)
    con.request("GET", "/health")
    assert not con.getresponse().will_close
    con.close()


def test_client_returns_vectors_in_input_order(fake_server):
    c = EmbeddingClient(_ecfg(fake_server.server_port))
    assert c.healthy()
    vecs = c.embed(["alpha beta", "gamma"])
    assert len(vecs) == 2
    assert vecs[0] == pytest.approx(
        [x / math.sqrt(sum(y * y for y in _fake_vec("alpha beta"))) for x in _fake_vec("alpha beta")]
    )


def test_client_retries_connection_resets(fake_server, monkeypatch):
    import httpx

    calls = {"n": 0}
    real = httpx.Client.request

    def flaky(self, *a, **kw):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise httpx.ConnectError("reset")
        return real(self, *a, **kw)

    monkeypatch.setattr(httpx.Client, "request", flaky)
    c = EmbeddingClient(_ecfg(fake_server.server_port), attempts=5, base_delay=0)
    assert len(c.embed(["x"])) == 1
    assert calls["n"] >= 4


def test_client_gives_up_with_a_clear_error():
    c = EmbeddingClient(_ecfg(1), attempts=2, base_delay=0)  # nothing listens on port 1
    assert not c.healthy()
    with pytest.raises(EmbeddingError):
        c.embed(["x"])


def test_server_error_status_is_an_error(fake_server):
    fake_server.fail = True
    with pytest.raises(EmbeddingError):
        EmbeddingClient(_ecfg(fake_server.server_port)).embed(["x"])


# ---------------------------------------------------------------- table + migration


def test_migration_adds_the_table_to_an_old_database_and_keeps_its_rows(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE articles (id TEXT PRIMARY KEY, feed_name TEXT NOT NULL, url TEXT NOT NULL, "
                "guid TEXT, title TEXT NOT NULL, published_at TEXT, fetched_at TEXT NOT NULL, "
                "extracted_text TEXT, summary TEXT, status TEXT NOT NULL DEFAULT 'fetched', "
                "retry_count INTEGER DEFAULT 0, cluster_id TEXT)")
    con.execute("INSERT INTO articles (id, feed_name, url, title, fetched_at) VALUES ('a','F','u','t','2026-01-01')")
    con.commit()
    con.close()
    db = Database(path)
    db.init_schema()
    db.init_schema()  # twice: additive and repeatable
    with db._conn() as c:
        cols = [r["name"] for r in c.execute("PRAGMA table_info(embeddings)")]
        assert c.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 1
    assert cols == ["article_id", "model", "dim", "vector", "created_at"]


def _db_with_stories(tmp_path, n=5):
    cfg = _profile(tmp_path)
    db = Database.from_config(cfg)
    db.init_schema()
    new = db.insert_new_articles(
        [{"url": f"https://example.com/{i}", "title": f"Synthetic headline {i}", "feed_name": "F"} for i in range(n)]
    )
    with db._conn() as con:
        for a in new:
            con.execute("UPDATE articles SET status='enriched' WHERE id=?", (a["id"],))
            con.execute(
                "INSERT INTO enrichments (article_id, summary, tier, sentiment_label, sentiment_score, tags, "
                "model, prompt_version, enriched_at) VALUES (?, ?, 'T3', 'neutral', 0, '[]', 'm', 'v1', 'now')",
                (a["id"], f"Summary of synthetic story {a['title'][-1]}"),
            )
    return cfg, db, new


def _profile(tmp_path, **emb) -> ProfileConfig:
    return ProfileConfig.model_validate({
        "profile": "emb",
        "feeds": [{"name": "F", "url": "https://example.com/feed.xml"}],
        "watch_topics": ["security"],
        "sentiment_target": "a team",
        "tiers": {"T1": "a", "T2": "b", "T3": "c"},
        "output": {"root": str(tmp_path / "out")},
        "embeddings": emb,
    })


def test_save_get_and_resume(tmp_path):
    _, db, new = _db_with_stories(tmp_path, 4)
    model = recipe_model("title+summary")
    assert len(db.get_articles_to_embed(model)) == 4
    db.save_embeddings([(new[0]["id"], model, 3, pack_vector([1, 2, 3]))])
    assert {a["id"] for a in db.get_articles_to_embed(model)} == {a["id"] for a in new[1:]}
    assert db.count_embeddings(model) == 1
    # another recipe is still to do for every story
    assert len(db.get_articles_to_embed(recipe_model("title+text"))) == 4
    assert unpack_vector(db.get_embeddings([new[0]["id"]])[new[0]["id"]]) == pytest.approx(
        [1 / math.sqrt(14), 2 / math.sqrt(14), 3 / math.sqrt(14)], abs=1e-6
    )


def test_prune_removes_vectors_with_their_articles(tmp_path):
    _, db, new = _db_with_stories(tmp_path, 2)
    db.save_embeddings([(a["id"], "m", 2, pack_vector([1, 0])) for a in new])
    with db._conn() as con:
        con.execute("UPDATE articles SET fetched_at='2020-01-01T00:00:00+00:00'")
    db.prune(article_days=30, health_days=30)
    assert db.count_embeddings() == 0


# ---------------------------------------------------------------- the stage


def test_stage_stores_a_vector_per_new_article(tmp_path, fake_server):
    cfg = _profile(tmp_path, enabled=True, host="127.0.0.1", port=fake_server.server_port, batch_size=2)
    _, db, new = _db_with_stories(tmp_path, 5)
    ctx = RunContext.start(cfg)
    result = embed_stage.embed_new(ctx)
    assert result["embedded"] == 5 and result["failed"] == 0
    assert db.count_embeddings(recipe_model(cfg.embeddings.recipe)) == 5
    assert all(s.startswith(DOC_PREFIX) for s in fake_server.seen)
    again = embed_stage.embed_new(ctx)  # nothing new: no server round trip
    assert again["embedded"] == 0


def test_stage_is_off_by_default(tmp_path):
    cfg = _profile(tmp_path)
    _db_with_stories(tmp_path, 2)
    assert embed_stage.embed_new(RunContext.start(cfg)) is None


def test_server_down_does_not_stop_the_run(tmp_path, caplog):
    """Nothing listens and the server binary is missing: the stage logs a warning and the
    run carries on (the following clustering stage still works)."""
    from harvester.stages.cluster import cluster_recent

    cfg = _profile(tmp_path, enabled=True, port=1, server_path=str(tmp_path / "missing.exe"))
    _, db, _ = _db_with_stories(tmp_path, 3)
    ctx = RunContext.start(cfg)
    assert embed_stage.embed_new(ctx) is None
    assert any("embed_unavailable" in r.message or "embed_server_missing" in r.message for r in caplog.records)
    cluster_recent(ctx)
    assert db.count_embeddings() == 0


def test_stage_swallows_an_unexpected_error(tmp_path, monkeypatch):
    cfg = _profile(tmp_path, enabled=True)
    _db_with_stories(tmp_path, 1)
    monkeypatch.setattr(embed_stage, "EmbeddingServer", lambda c: (_ for _ in ()).throw(RuntimeError("boom")))
    assert embed_stage.embed_new(RunContext.start(cfg)) is None


def test_server_dying_mid_batch_keeps_finished_batches(tmp_path, fake_server):
    cfg = _profile(tmp_path, enabled=True, host="127.0.0.1", port=fake_server.server_port, batch_size=2)
    _, db, _ = _db_with_stories(tmp_path, 4)
    from harvester.embed import embed_articles

    todo = db.get_articles_to_embed(recipe_model(cfg.embeddings.recipe))

    class Dies(EmbeddingClient):
        n = 0

        def embed(self, inputs):
            Dies.n += 1
            if Dies.n > 1:
                raise EmbeddingError("gone")
            return super().embed(inputs)

    r = embed_articles(db, todo, cfg.embeddings, Dies(cfg.embeddings, base_delay=0))
    assert r["embedded"] == 2 and r["failed"] == 2
    assert db.count_embeddings() == 2


def test_server_command_is_cpu_only_on_the_embedding_port():
    cmd = EmbeddingServer(EmbeddingsConfig()).command()
    assert cmd[cmd.index("-ngl") + 1] == "0"
    assert "--embeddings" in cmd and cmd[cmd.index("--port") + 1] == "11436"
    assert "11435" not in cmd
