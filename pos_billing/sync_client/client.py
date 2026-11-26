# pos_billing/sync_client/client.py
"""
Zero-dependency HTTP/JSON transport for communicating with the central Flask server.
Uses Python's built-in urllib so the existing Tkinter app needs no new packages.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List


class SyncClientError(Exception):
    """Raised when central server communication fails."""


class SyncClient:
    def __init__(self, base_url: str, api_key: str, branch_code: str, timeout: int = 10) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.branch_code = branch_code
        self.timeout = timeout

    def _headers(self) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-API-Key": self.api_key,
            "X-Branch-Code": self.branch_code,
        }

    def _request(self, method: str, path: str, body: dict | None = None) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        data = json.dumps(body, default=str).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=self._headers(), method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="ignore")
            except Exception:
                pass
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            raise SyncClientError(f"HTTP {exc.code}: {err_body or exc.reason}") from exc
        except Exception as exc:
            raise SyncClientError(f"Network error: {exc}") from exc

    def health_check(self) -> bool:
        try:
            res = self._request("GET", "/api/health")
            return res.get("status") == "ok"
        except SyncClientError:
            return False

    def push_batch(self, events: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self._request(
            "POST",
            "/api/sync/push",
            {
                "branch_code": self.branch_code,
                "events": events,
            },
        )

    def pull_changes(self, since: str = "") -> Dict[str, Any]:
        qs = f"?since={urllib.parse.quote(since)}" if since else ""
        return self._request("GET", f"/api/sync/pull{qs}")
