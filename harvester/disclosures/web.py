"""Polite requests that look like a browser's.

Both sites refuse ordinary programs, so curl_cffi sends Chrome's own handshake. Requests
to one site are at least 2 seconds apart. A 403, a 429 or a page that isn't what was asked
for raises Refused, and the caller sends that site nothing more for the rest of the run.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

MIN_GAP = 2.0
_TIMEOUT = 60


class FetchError(RuntimeError):
    """A request that failed and may work another night."""


class Refused(FetchError):
    """The site turned us away, or warned us: stop asking for tonight."""


@dataclass
class Reply:
    status: int
    content: bytes
    url: str
    headers: dict[str, str] = field(default_factory=dict)  # names lower-cased

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        try:
            return json.loads(self.text)
        except ValueError as exc:
            # A page where data was expected is how a block or a warning shows up.
            raise Refused(f"no data from {self.url}") from exc


class Transport(Protocol):
    cookies: Any

    def request(self, method: str, url: str, **kwargs: Any) -> Any: ...


def browser_session() -> Transport:
    try:
        from curl_cffi import requests as cr
    except ImportError as exc:
        raise FetchError("curl_cffi is not installed (pip install -e .[markets])") from exc
    return cr.Session(impersonate="chrome", timeout=_TIMEOUT)  # type: ignore[return-value]


@dataclass
class Web:
    session: Transport
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    gap: float = MIN_GAP
    _last: dict[str, float] = field(default_factory=dict)
    _closed: set[str] = field(default_factory=set)

    def cookie(self, name: str) -> str:
        return str(self.session.cookies.get(name) or "")

    def get(self, url: str, **kwargs: Any) -> Reply:
        return self._send("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Reply:
        return self._send("POST", url, **kwargs)

    def _send(self, method: str, url: str, **kwargs: Any) -> Reply:
        host = urlsplit(url).hostname or ""
        if host in self._closed:
            raise Refused(f"{host} refused earlier in this run")
        if host in self._last:
            left = self.gap - (self.clock() - self._last[host])
            if left > 0:
                self.sleep(left)
        try:
            res = self.session.request(method, url, **kwargs)
        except Exception as exc:  # curl_cffi's errors share no useful base
            raise FetchError(f"{url}: {exc}") from exc
        finally:
            self._last[host] = self.clock()
        if res.status_code in (403, 429):
            self.close(url)
            raise Refused(f"{url}: {res.status_code}")
        if res.status_code >= 400:
            raise FetchError(f"{url}: {res.status_code}")
        headers = {str(k).lower(): str(v) for k, v in dict(getattr(res, "headers", {})).items()}
        return Reply(res.status_code, res.content, str(res.url), headers)

    def close(self, url: str) -> None:
        self._closed.add(urlsplit(url).hostname or "")
