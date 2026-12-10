"""Settings for the private site and the few Cloudflare API calls it needs.

Everything comes from environment variables, set in the git-ignored .env file.
Nothing here is ever written to the repository or the logs.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import httpx

API_BASE = "https://api.cloudflare.com/client/v4"
_TIMEOUT = 30.0

# {Settings field: environment variable}
_ENV = {
    "project": "CF_PAGES_PROJECT",
    "pages_host": "CF_PAGES_HOST",
    "api_token": "CLOUDFLARE_API_TOKEN",
    "account_id": "CLOUDFLARE_ACCOUNT_ID",
    "d1_id": "CF_D1_DATABASE_ID",
    "team_domain": "CF_ACCESS_TEAM_DOMAIN",
    "access_aud": "CF_ACCESS_AUD",
    "client_id": "CF_ACCESS_CLIENT_ID",
    "client_secret": "CF_ACCESS_CLIENT_SECRET",
}


class CloudflareError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    project: str = ""
    api_token: str = ""
    account_id: str = ""
    d1_id: str = ""
    team_domain: str = ""
    access_aud: str = ""
    client_id: str = ""
    client_secret: str = ""
    # Only needed if Cloudflare gave the project a different pages.dev name.
    pages_host: str = ""
    d1_name: str = "signal-harvester-taps"

    @classmethod
    def from_env(cls) -> Settings:
        return cls(**{field: os.environ.get(var, "").strip() for field, var in _ENV.items()})

    @property
    def configured(self) -> bool:
        """False until the owner has set up Cloudflare at all."""
        return bool(self.project and self.api_token and self.account_id)

    @property
    def host(self) -> str:
        return self.pages_host or f"{self.project}.pages.dev"

    def missing(self, *fields: str) -> list[str]:
        return [_ENV[f] for f in fields if not getattr(self, f)]


class Api:
    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        try:
            res = httpx.request(
                method, url, headers={"Authorization": f"Bearer {self.s.api_token}"},
                timeout=_TIMEOUT, **kwargs,
            )
            body = res.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise CloudflareError(f"{method} failed: {type(exc).__name__}") from exc
        if res.status_code >= 400 or body.get("success") is False or body.get("errors"):
            messages = "; ".join(str(e.get("message", e)) for e in body.get("errors") or [])
            raise CloudflareError(f"{method} returned {res.status_code}: {messages}")
        return body

    def _account(self, method: str, path: str, **kwargs: Any) -> Any:
        return self._request(method, f"{API_BASE}/accounts/{self.s.account_id}{path}", **kwargs)["result"]

    def project(self) -> dict[str, Any]:
        return self._account("GET", f"/pages/projects/{self.s.project}")

    def deployments(self) -> list[dict[str, Any]]:
        """Newest first."""
        found = self._account("GET", f"/pages/projects/{self.s.project}/deployments")
        return sorted(found, key=lambda d: d.get("created_on", ""), reverse=True)

    def delete_deployment(self, deployment_id: str) -> None:
        # force also removes a deployment that still has a branch alias.
        self._account(
            "DELETE", f"/pages/projects/{self.s.project}/deployments/{deployment_id}",
            params={"force": "true"},
        )

    def d1_size(self) -> int:
        return int(self._account("GET", f"/d1/database/{self.s.d1_id}").get("file_size") or 0)

    def daily_usage(self, day: str) -> dict[str, int]:
        """Functions requests and D1 rows for one UTC day. Needs Account Analytics Read."""
        query = (
            "query($account: String!, $day: Date!) { viewer { accounts(filter: {accountTag: $account}) {"
            " functions: pagesFunctionsInvocationsAdaptiveGroups(limit: 100, filter: {date_geq: $day, date_leq: $day})"
            " { sum { requests } }"
            " d1: d1AnalyticsAdaptiveGroups(limit: 100, filter: {date_geq: $day, date_leq: $day})"
            " { sum { rowsRead rowsWritten } } } } }"
        )
        body = self._request(
            "POST", f"{API_BASE}/graphql",
            json={"query": query, "variables": {"account": self.s.account_id, "day": day}},
        )
        account = body["data"]["viewer"]["accounts"][0]
        return {
            "requests": sum(g["sum"]["requests"] for g in account["functions"]),
            "rows_read": sum(g["sum"]["rowsRead"] for g in account["d1"]),
            "rows_written": sum(g["sum"]["rowsWritten"] for g in account["d1"]),
        }
