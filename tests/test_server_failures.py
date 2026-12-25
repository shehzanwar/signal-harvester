"""Enrichment against a fake llama-server that stops, hangs or recovers. No model needed."""
from __future__ import annotations

import json
import os
import socket
import struct
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx
import pytest

from harvester.config import ProfileConfig
from harvester.stages import enrich as enrich_stage
from harvester.stages.context import RunContext
from harvester.store.db import Database

_GOOD = json.dumps({
    "summary": "An OpenSSL vulnerability story summarised for the reader.",
    "tier": "T3",
    "tier_rationale": "Routine.",
    "editorial_tone": {"label": "neutral", "score": 0.0, "rationale": "Plain."},
    "predicted_reaction": {"label": "neutral", "score": 0.0, "rationale": "Plain."},
    "tags": ["openssl", "vulnerability", "tls"],
})


class FakeServer(ThreadingHTTPServer):
    """`plan(n)` says what the n-th completion request gets: "ok", "bad" (not JSON),
    "500", "drop" (connection reset, no reply), "hang" (no reply in time) or "gone" (the
    server stops). Once `gone` is set, nothing is answered at all."""

    daemon_threads = True

    def __init__(self, plan) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.plan = plan
        self.gone = threading.Event()
        self.release = threading.Event()
        self.may_stop = lambda: True
        self.stories = 0
        self._lock = threading.Lock()
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, request, client_address) -> None:
        pass

    def stop(self) -> None:
        deadline = time.monotonic() + 5
        while not self.may_stop() and time.monotonic() < deadline:
            time.sleep(0.005)
        self.gone.set()

    def next_action(self) -> str:
        with self._lock:
            self.stories += 1
            return self.plan(self.stories)


class _Handler(BaseHTTPRequestHandler):
    server: FakeServer
    # With HTTP/1.0 the server closes first, which Windows sometimes turns into a reset.
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:
        pass

    def _send(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _drop(self) -> None:
        """No reply, and reset the connection. A plain close from the server's side does not
        always reach the client on Windows, so a dropped request looked like a hung server."""
        linger = struct.pack("HH" if os.name == "nt" else "ii", 1, 0)  # on, 0 s: reset on close
        self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
        self.connection.close()  # takes effect as rfile closes, ahead of the server's shutdown
        self.close_connection = True

    def do_GET(self) -> None:
        if self.server.gone.is_set():
            self._drop()
        else:
            self._send(200, {"data": []})  # a hung server still lists its models

    def do_POST(self) -> None:
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.server.gone.is_set():
            self._drop()
            return
        if payload["max_tokens"] == 1:  # the "are you still there?" probe
            action = self.server.plan(0)
        else:
            action = self.server.next_action()
        if action == "gone":
            self.server.stop()
            self._drop()
        elif action == "drop":
            self._drop()
        elif action == "hang":
            self.server.release.wait(10)
            self.close_connection = True
        elif action == "500":
            self._send(500, {"error": "CUDA error: unknown error"})
        else:
            content = "not json" if action == "bad" else _GOOD
            self._send(200, {"choices": [{"message": {"content": content}}]})


@pytest.fixture
def harness(tmp_path, monkeypatch):
    servers: list[FakeServer] = []
    alerts: list[tuple[str, str, str]] = []
    monkeypatch.setattr("harvester.enrich.client._RETRY_WAIT", 0)
    monkeypatch.setattr("harvester.enrich.client._REQUEST_TIMEOUT", 0.5)
    monkeypatch.setattr("harvester.enrich.client._PROBE_TIMEOUT", 0.5)
    monkeypatch.setattr(enrich_stage, "build_taste_profile", lambda cfg: [])
    monkeypatch.setattr(
        enrich_stage, "notify",
        lambda title, message, priority="default", tags=None: alerts.append((title, message, priority)),
    )

    def run(plan, *, stories: int = 12, concurrency: int = 1, pause_secs: float = 0,
            recorded_before_stop: int = 0):
        server = FakeServer(plan)
        servers.append(server)
        cfg = ProfileConfig.model_validate({
            "profile": "srv",
            "feeds": [{"name": "F", "url": "https://example.com/feed.xml"}],
            "watch_topics": ["security"],
            "sentiment_target": "a security team",
            "tiers": {"T1": "a", "T2": "b", "T3": "c"},
            "llm": {"backend": "llamacpp", "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                    "model": "fake", "concurrency": concurrency, "pause_secs": pause_secs},
            "output": {"root": str(tmp_path / "out")},
        })
        db = Database.from_config(cfg)
        db.init_schema()
        new = db.insert_new_articles([
            {"url": f"https://example.com/{i}", "title": f"OpenSSL vulnerability {i}", "feed_name": "F"}
            for i in range(stories)
        ])
        for art in new:
            db.update_extracted(art["id"], "An OpenSSL vulnerability affects the TLS handshake.")
        ctx = RunContext.start(cfg)
        server.may_stop = lambda: ctx.counts["enriched"] >= recorded_before_stop
        enrich_stage.enrich_articles(ctx)
        with db._conn() as con:
            rows = [tuple(r) for r in con.execute("SELECT status, retry_count FROM articles")]
        return ctx.counts, rows, alerts

    yield run
    for server in servers:
        server.release.set()
        server.shutdown()
        server.server_close()


def _dies_after(good: int, how: str = "drop"):
    """Answers `good` stories, then nothing, the probe included."""
    state = {"dead": False}

    def plan(n: int) -> str:
        if n > good:
            state["dead"] = True
        return how if state["dead"] else "ok"

    return plan


def test_a_dropped_request_is_reset_not_just_closed():
    server = FakeServer(lambda n: "drop")
    try:
        with pytest.raises(httpx.ReadError):  # a plain close reads as RemoteProtocolError
            httpx.post(f"http://127.0.0.1:{server.server_port}/v1/chat/completions", json={"max_tokens": 2})
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("concurrency", [1, 4])
def test_stopped_server_stops_the_run_and_costs_no_retries(harness, monkeypatch, concurrency):
    # A real server takes seconds of retries to fail a story, so the replies it sent
    # before stopping are recorded first. With no retry wait, this one must hold the
    # stop until then, or a late success confirms the failures as the stories' own.
    monkeypatch.setattr("harvester.enrich.client._REQUEST_TIMEOUT", 10)  # outlasts the hold
    counts, rows, alerts = harness(
        _dies_after(3, "gone"), stories=30, concurrency=concurrency, recorded_before_stop=3,
    )
    assert rows.count(("enriched", 0)) == 3
    assert rows.count(("extracted", 0)) == 27  # waiting for the next run, no retry spent
    assert counts["failed"] == 0
    assert len(alerts) == 1
    assert "27 article(s) left waiting" in alerts[0][1]
    assert alerts[0][2] == "urgent"


def test_server_that_only_returns_500_stops_the_run(harness):
    """The process is up and lists its models, but inference is broken."""
    counts, rows, alerts = harness(_dies_after(0, "500"))
    assert rows.count(("extracted", 0)) == 12
    assert counts["failed"] == 0
    assert "12 article(s) left waiting" in alerts[0][1]


def test_hung_server_is_checked_after_the_first_timeout(harness):
    started = time.monotonic()
    counts, rows, alerts = harness(_dies_after(2, "hang"))
    assert rows.count(("enriched", 0)) == 2
    assert rows.count(("extracted", 0)) == 10
    assert "10 article(s) left waiting" in alerts[0][1]
    # One request time-out and one probe time-out, not three tries for each story.
    assert time.monotonic() - started < 5


def test_recovered_server_carries_on_and_counts_the_failures(harness):
    # Stories 2-6 each fail all three tries (requests 2-16); the server then works again.
    plan = lambda n: "500" if 2 <= n <= 16 else "ok"  # noqa: E731
    counts, rows, alerts = harness(plan)
    assert rows.count(("failed_llm", 1)) == 5
    assert rows.count(("enriched", 0)) == 7
    assert (counts["enriched"], counts["failed"]) == (7, 5)
    assert alerts == []


def test_one_dropped_probe_does_not_end_the_run(harness):
    probes = []

    def plan(n: int) -> str:
        if n == 0:
            probes.append(n)
            return "drop" if len(probes) == 1 else "ok"
        return "500" if n <= 15 else "ok"

    counts, rows, alerts = harness(plan)
    assert counts["failed"] == 5
    assert counts["enriched"] == 7
    assert alerts == []


def test_bad_replies_are_not_server_failures(harness):
    counts, rows, alerts = harness(lambda n: "ok" if n == 0 else "bad")
    assert rows.count(("failed_llm", 1)) == 12
    assert counts["failed"] == 12
    assert alerts == []


def test_server_dying_near_the_end_of_the_list_is_still_noticed(harness):
    counts, rows, alerts = harness(_dies_after(10))  # only 2 left: under the limit of 5
    assert rows.count(("extracted", 0)) == 2
    assert counts["failed"] == 0
    assert "2 article(s) left waiting" in alerts[0][1]


def test_pause_secs_rests_after_each_story_the_model_handled(harness, monkeypatch):
    rests: list[float] = []
    fake_time = types.SimpleNamespace(monotonic=time.monotonic, sleep=rests.append)
    monkeypatch.setattr(enrich_stage, "time", fake_time)
    counts, rows, _ = harness(lambda n: "ok", stories=5, pause_secs=1.5)
    assert counts["enriched"] == 5
    assert rests == [1.5] * 5


def test_zero_pause_never_sleeps(harness, monkeypatch):
    rests: list[float] = []
    monkeypatch.setattr(enrich_stage, "time", types.SimpleNamespace(monotonic=time.monotonic, sleep=rests.append))
    harness(lambda n: "ok", stories=3, pause_secs=0)
    assert rests == []
