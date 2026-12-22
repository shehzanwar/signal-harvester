"""Browser-like page fetch (curl_cffi with Chrome's TLS fingerprint), used only as a fallback.

Some sites answer the plain fetcher with 401/403 but serve full text to a client that looks like
Chrome. One BrowserFetcher is made per run and shared by the extract threads. It keeps the
fetching polite: at most one request per host every `min_gap` seconds, a time budget for the whole
run, and no more requests to a host for the rest of the run after it answers 403 or 429.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from urllib.parse import urlparse

log = logging.getLogger(__name__)

MIN_GAP_SECS = 2.0
RUN_BUDGET_SECS = 300.0
_TIMEOUT_SECS = 25

# Callable returning (status code, body text) for a URL; replaced in tests.
Getter = Callable[[str], tuple[int, str]]


def _curl_get(url: str) -> tuple[int, str]:
    from curl_cffi import requests as cr

    r = cr.get(url, impersonate="chrome", timeout=_TIMEOUT_SECS, allow_redirects=True)
    return r.status_code, r.text


class BrowserFetcher:
    def __init__(
        self,
        *,
        min_gap: float = MIN_GAP_SECS,
        budget: float = RUN_BUDGET_SECS,
        getter: Getter | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._min_gap = min_gap
        self._budget = budget
        self._get = getter or _curl_get
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_slot: dict[str, float] = {}
        self._backed_off: set[str] = set()
        self._spent = 0.0
        self.requests = 0

    @property
    def spent(self) -> float:
        """Seconds of waiting and fetching used so far, summed over all hosts."""
        return self._spent

    def fetch(self, url: str) -> str | None:
        """The page HTML, or None when skipped, blocked, over budget or failed."""
        host = urlparse(url).netloc.lower()
        with self._lock:
            if host in self._backed_off or self._spent >= self._budget:
                return None
            now = self._clock()
            slot = max(now, self._next_slot.get(host, now))
            self._next_slot[host] = slot + self._min_gap
            wait = slot - now
            # Reserve the wait now so threads queued on one host count against the budget.
            self._spent += wait
        if wait > 0:
            self._sleep(wait)
        started = self._clock()
        try:
            status, body = self._get(url)
        except Exception as exc:
            log.warning("browser_fetch_error url=%s error=%s", url, type(exc).__name__)
            self._add_spent(self._clock() - started)
            return None
        self._add_spent(self._clock() - started)
        self.requests += 1
        if status in (403, 429):
            with self._lock:
                self._backed_off.add(host)
            log.warning("browser_fetch_backoff host=%s status=%d", host, status)
            return None
        if status != 200:
            return None
        return body

    def _add_spent(self, secs: float) -> None:
        with self._lock:
            self._spent += max(secs, 0.0)
