"""Embeddings: a local CPU embedding server, stored vectors and calibrated similarity.

The model (nomic-embed-text-v2-moe, 768 dimensions, 512-token limit) runs in its own
llama-server on the CPU, started only when there is something to embed and stopped
afterwards, by PID. It never uses the GPU and never touches the enrichment server.

Vectors are float32, L2-normalised, little-endian, so cosine similarity is a dot product.
Pure standard library on purpose: nothing here needs NumPy.

Failure policy: nothing in this module may stop a daily run. Every entry point the
pipeline uses returns a result (or False) instead of raising.
"""
from __future__ import annotations

import logging
import math
import os
import re
import subprocess
import sys
import time
from array import array
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

import httpx

from harvester.config import EmbeddingsConfig

log = logging.getLogger(__name__)

DOC_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "
MODEL_NAME = "nomic-v2-moe"
RECIPES = ("title+text", "title+summary")
# 512 tokens is roughly 2,000 characters of English; stay well inside it (numbers and non-English cost more).
MAX_CHARS = 1400
_TEXT_CHARS = 500
_FEED_MARK = "[feed summary]"


# ---------------------------------------------------------------- vectors


def normalize(vec: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0.0:
        return list(vec)
    return [x / norm for x in vec]


def pack_vector(vec: Sequence[float]) -> bytes:
    """L2-normalise and pack as little-endian float32."""
    arr = array("f", normalize(vec))
    if sys.byteorder == "big":
        arr.byteswap()
    return arr.tobytes()


def unpack_vector(blob: bytes) -> list[float]:
    if len(blob) % 4:
        raise ValueError(f"vector blob of {len(blob)} bytes is not float32")
    arr = array("f")
    arr.frombytes(blob)
    if sys.byteorder == "big":
        arr.byteswap()
    return list(arr)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Dot product of two normalised vectors (cosine similarity)."""
    return sum(x * y for x, y in zip(a, b, strict=True))


def calibrate(raw: float, lo: float, hi: float) -> float:
    """Map a raw cosine onto 0-1: `lo` and below -> 0 (unrelated), `hi` and above -> 1 (same story)."""
    if hi <= lo:
        raise ValueError("sim_hi must be above sim_lo")
    return min(1.0, max(0.0, (raw - lo) / (hi - lo)))


def percentile(values: Sequence[float], q: float) -> float:
    """q in 0-100, linear interpolation."""
    if not values:
        raise ValueError("no values")
    s = sorted(values)
    pos = (len(s) - 1) * q / 100.0
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


# ---------------------------------------------------------------- text recipes


def _clean(text: str | None) -> str:
    t = (text or "").replace(_FEED_MARK, " ")
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def recipe_model(recipe: str) -> str:
    """The value stored in embeddings.model, e.g. `nomic-v2-moe:title+summary`."""
    if recipe not in RECIPES:
        raise ValueError(f"unknown recipe {recipe!r}; expected one of {RECIPES}")
    return f"{MODEL_NAME}:{recipe}"


def build_text(article: dict[str, Any], recipe: str) -> str:
    """The stored article text for `recipe`, without the search_document prefix.

    title+text    : title, blank line, the first ~500 characters of the article text
                    (the feed teaser when the text is gone; `[feed summary]` removed)
    title+summary : title, blank line, our own enrichment summary
    """
    title = _clean(article.get("title"))
    if recipe == "title+text":
        body = _clean(article.get("extracted_text")) or _clean(article.get("summary"))
        body = body[:_TEXT_CHARS]
    elif recipe == "title+summary":
        body = _clean(article.get("enrich_summary"))
    else:
        raise ValueError(f"unknown recipe {recipe!r}")
    text = f"{title}\n\n{body}" if body else title
    return text[:MAX_CHARS]


def document_input(article: dict[str, Any], recipe: str) -> str:
    return DOC_PREFIX + build_text(article, recipe)


# ---------------------------------------------------------------- server


def _retry_delays(attempts: int, base: float) -> list[float]:
    return [base * (2**i) for i in range(attempts - 1)]


def _expand(path: str) -> str:
    return os.path.expanduser(path)


class EmbeddingError(RuntimeError):
    pass


class EmbeddingClient:
    """Talks to the embedding llama-server. Retries connection resets: this PC drops
    a share of new TCP connections to 127.0.0.1, so a reset is expected, not an outage."""

    def __init__(self, cfg: EmbeddingsConfig, *, attempts: int = 5, base_delay: float = 0.2) -> None:
        self.base_url = f"http://{cfg.host}:{cfg.port}"
        self.attempts = attempts
        self.base_delay = base_delay

    def _request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        delays = _retry_delays(self.attempts, self.base_delay)
        timeout = kw.pop("timeout", 120.0)
        last: Exception | None = None
        for i in range(self.attempts):
            try:
                with httpx.Client(timeout=timeout) as c:
                    resp = c.request(method, self.base_url + path, **kw)
                return resp
            except (httpx.TransportError, OSError) as exc:  # reset, refused, timeout
                last = exc
                if i < len(delays):
                    time.sleep(delays[i])
        raise EmbeddingError(f"{method} {path} failed after {self.attempts} tries: {last}")

    def healthy(self) -> bool:
        try:
            return self._request("GET", "/health", timeout=5.0).status_code == 200
        except EmbeddingError:
            return False

    def embed(self, inputs: list[str]) -> list[list[float]]:
        """One normalised vector per input, in order."""
        resp = self._request("POST", "/v1/embeddings", json={"input": inputs, "model": MODEL_NAME})
        if resp.status_code != 200:
            raise EmbeddingError(f"embedding server replied {resp.status_code}: {resp.text[:200]}")
        data = sorted(resp.json()["data"], key=lambda d: d["index"])
        if len(data) != len(inputs):
            raise EmbeddingError(f"asked for {len(inputs)} vectors, got {len(data)}")
        return [normalize(d["embedding"]) for d in data]


class EmbeddingServer:
    """Starts the CPU embedding server and stops it again, by PID. A server that is
    already answering on the port is used and left running (we did not start it)."""

    def __init__(self, cfg: EmbeddingsConfig, log_dir: str | Path = "logs") -> None:
        self.cfg = cfg
        self.client = EmbeddingClient(cfg)
        self.log_dir = Path(log_dir)
        self.proc: subprocess.Popen[bytes] | None = None
        self._log_fh: Any = None
        self._t_start = 0.0

    def command(self) -> list[str]:
        c = self.cfg
        return [
            _expand(c.server_path), "-m", _expand(c.model_path), "--embeddings", "--pooling", "mean",
            "-ngl", "0", "--device", "none", "--host", c.host, "--port", str(c.port),
            "-t", str(c.threads), "-c", "1024", "-b", "1024", "-ub", "1024", "-np", "1",
        ]

    def start(self) -> bool:
        """True when the server is answering. Never raises."""
        try:
            if self.client.healthy():
                log.info("embed_server_reused port=%d", self.cfg.port)
                return True
            if not Path(_expand(self.cfg.server_path)).exists() or not Path(_expand(self.cfg.model_path)).exists():
                log.warning("embed_server_missing server=%s model=%s", self.cfg.server_path, self.cfg.model_path)
                return False
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self._log_fh = open(self.log_dir / "embed-server.log", "ab")  # noqa: SIM115
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._t_start = time.monotonic()
            self.proc = subprocess.Popen(
                self.command(), stdout=self._log_fh, stderr=subprocess.STDOUT, creationflags=flags,
                env={**os.environ, "CUDA_VISIBLE_DEVICES": "-1"},  # CPU only: hide the GPU entirely
            )
            log.info("embed_server_start pid=%d port=%d", self.proc.pid, self.cfg.port)
            deadline = time.monotonic() + self.cfg.startup_timeout
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    log.warning("embed_server_exited code=%s", self.proc.returncode)
                    self.stop()
                    return False
                if self.client.healthy():
                    log.info("embed_server_ready secs=%.1f", time.monotonic() - self._t_start)
                    return True
                time.sleep(1.0)
            log.warning("embed_server_timeout secs=%d", self.cfg.startup_timeout)
            self.stop()
            return False
        except Exception as exc:
            log.warning("embed_server_start_failed error=%s", exc)
            self.stop()
            return False

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            pid = proc.pid
            with suppress(Exception):
                proc.terminate()
                proc.wait(timeout=10)
            if proc.poll() is None:
                with suppress(Exception):
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
                    else:
                        proc.kill()
            log.info("embed_server_stop pid=%d up_secs=%.1f", pid, time.monotonic() - self._t_start)
        if self._log_fh is not None:
            with suppress(Exception):
                self._log_fh.close()
            self._log_fh = None

    def __enter__(self) -> EmbeddingServer:
        self.ok = self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()


# ---------------------------------------------------------------- embedding a list of articles


def embed_articles(
    db: Any,
    articles: list[dict[str, Any]],
    cfg: EmbeddingsConfig,
    client: EmbeddingClient,
    *,
    budget_secs: float | None = None,
) -> dict[str, float | int]:
    """Embed `articles` in batches and store each batch as it completes (so a stopped run
    resumes). Stops early, without error, when `budget_secs` has run out or a batch fails."""
    model = recipe_model(cfg.recipe)
    t0 = time.monotonic()
    done = 0
    failed = 0
    for i in range(0, len(articles), cfg.batch_size):
        if budget_secs is not None and time.monotonic() - t0 > budget_secs:
            log.warning("embed_budget_spent done=%d left=%d", done, len(articles) - done - failed)
            break
        batch = articles[i : i + cfg.batch_size]
        try:
            vecs = client.embed([document_input(a, cfg.recipe) for a in batch])
        except Exception as exc:
            failed += len(batch)
            log.warning("embed_batch_failed size=%d error=%s", len(batch), exc)
            break  # the server is probably gone: stop rather than retry every batch
        db.save_embeddings(
            [(a["id"], model, len(v), pack_vector(v)) for a, v in zip(batch, vecs, strict=True)]
        )
        done += len(batch)
    secs = time.monotonic() - t0
    per = secs / done if done else 0.0
    log.info("embed_done model=%s articles=%d failed=%d secs=%.1f per_article_ms=%.0f",
             model, done, failed, secs, per * 1000)
    return {"embedded": done, "failed": failed, "secs": secs, "per_article_ms": per * 1000}
