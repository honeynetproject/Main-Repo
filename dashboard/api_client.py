"""Read-only client of the AI Core API for the dashboard (standard library; D-008: the dashboard never executes
actions or firewall operations - there is no write method here)."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

MAX_BYTES = 8 * 1024 * 1024


class ApiError(RuntimeError):
    pass


class AiCoreClient:
    def __init__(self, base_url: Optional[str] = None, token: Optional[str] = None, timeout_s: float = 5.0):
        self.base_url = (base_url or os.environ.get("AI_CORE_API_URL", "http://ai-core:8000")).rstrip("/")
        self.token = token if token is not None else (os.environ.get("AI_CORE_API_TOKEN") or None)
        self.timeout_s = timeout_s

    def _get(self, path: str, params: Optional[dict] = None, raw: bool = False):
        url = self.base_url + path + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, method="GET")
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                data = r.read(MAX_BYTES)
        except urllib.error.HTTPError as e:
            raise ApiError(f"AI Core answered {e.code} for {path}") from None
        except (OSError, ValueError) as e:
            raise ApiError(f"AI Core unreachable ({type(e).__name__})") from None
        return data if raw else json.loads(data.decode("utf-8"))

    def health(self) -> dict:
        return self._get("/api/v1/health")

    def status(self) -> dict:
        return self._get("/api/v1/status")

    def sessions(self, status: str = "all", limit: int = 200) -> list:
        return self._get("/api/v1/sessions", {"status": status, "limit": limit})["items"]

    def session(self, session_id: str) -> dict:
        return self._get(f"/api/v1/sessions/{urllib.parse.quote(session_id, safe='')}")

    def events(self, session_id: str, limit: int = 500) -> list:
        return self._get(f"/api/v1/sessions/{urllib.parse.quote(session_id, safe='')}/events", {"limit": limit})["items"]

    def containments(self) -> list:
        return self._get("/api/v1/containments")["items"]

    def reports(self, limit: int = 200) -> list:
        return self._get("/api/v1/reports", {"limit": limit})["items"]

    def report_file(self, report_id: str, fmt: str) -> bytes:
        if fmt not in ("pdf", "stix"):
            raise ValueError("fmt must be pdf or stix")
        return self._get(f"/api/v1/reports/{report_id}/download", {"format": fmt}, raw=True)


ACTION_NAMES = {0: "No-op", 1: "Return to safe profile", 2: "Profile A (default)", 3: "Profile B", 4: "Profile C",
                5: "Profile D", 6: "Profile E", 7: "Profile F", 8: "Profile G (contextual)"}


def decision_rows(decisions: list) -> list:
    """Flat rows for the decision table: accepted is never shown as applied (D-031)."""
    rows = []
    for d in decisions:
        rows.append({"time": d.get("created_at"), "state": d.get("state_id"), "policy": d.get("policy_id"),
                     "action": ACTION_NAMES.get(d.get("selected_action"), d.get("selected_action")),
                     "masked": d.get("table_action") != d.get("selected_action"), "mode": d.get("mode"),
                     "controller": d.get("status"), "result_code": d.get("result_code")})
    return rows
