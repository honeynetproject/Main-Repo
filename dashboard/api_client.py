"""Read-only client of the AI Core API for the dashboard (standard library; D-008: the dashboard never executes
actions or firewall operations - there is no write method here).

Mock mode (``DASHBOARD_MOCK=1``) answers the same calls from ``dashboard/mock/fixtures.json``, which is recorded from
the real read API over a seeded test database (tests/phase16_helpers.py) and labelled [SIM]. It never touches the network.
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

MAX_BYTES = 8 * 1024 * 1024
MOCK_FILE = Path(__file__).resolve().parent / "mock" / "fixtures.json"


class ApiError(RuntimeError):
    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status   # the HTTP status AI Core answered, or None when it could not be reached


def _q(value: str) -> str:
    return urllib.parse.quote(value, safe="")


class AiCoreClient:
    def __init__(self, base_url: Optional[str] = None, token: Optional[str] = None, timeout_s: float = 5.0,
                 mock: Optional[bool] = None):
        self.base_url = (base_url or os.environ.get("AI_CORE_API_URL", "http://ai-core:8000")).rstrip("/")
        self.token = token if token is not None else (os.environ.get("AI_CORE_API_TOKEN") or None)
        self.timeout_s = timeout_s
        self.mock = os.environ.get("DASHBOARD_MOCK") == "1" if mock is None else mock
        self._fixtures = json.loads(MOCK_FILE.read_text("utf-8")) if self.mock else None

    # ---- transport ----------------------------------------------------------------------------------
    def _get(self, path: str, params: Optional[dict] = None, raw: bool = False):
        if self.mock:
            return self._mock(path, params or {}, raw)
        url = self.base_url + path + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, method="GET")
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                data = r.read(MAX_BYTES)
        except urllib.error.HTTPError as e:
            raise ApiError(f"AI Core answered {e.code} for {path}", e.code) from None
        except (OSError, ValueError) as e:
            raise ApiError(f"AI Core unreachable ({type(e).__name__})") from None
        return data if raw else json.loads(data.decode("utf-8"))

    def _mock(self, path: str, params: dict, raw: bool):
        """Answer one call from the recorded fixtures with the filtering the real server does (status, limit, ids)."""
        f, p = self._fixtures, [x for x in path.split("/") if x][2:]
        limit = int(params.get("limit", 200))

        def items(rows):
            return {"items": rows[:limit]}

        if p in (["health"], ["status"]):
            return f[p[0]]
        if p in (["agent", "status"], ["agent", "learning"]):
            return f["agent_" + p[1]]
        if p == ["sessions"]:
            want = params.get("status", "all")
            return items([s for s in f["sessions"] if want == "all" or s["status"] == want
                          or (want == "closed" and s["store_status"] == "closed")])
        if p[:1] == ["sessions"] and len(p) in (2, 3) and p[1] in f["session"]:
            if len(p) == 2:
                return f["session"][p[1]]
            if p[2] in ("decisions", "events"):
                return items(f[p[2]][p[1]])
        if p == ["predictions"]:
            return items(f["predictions"])
        if p == ["detections"]:
            kept = f["detections"]["items"][:limit]
            sids = {i["session_id"] for i in kept}
            # the API picks examples in session order, so keeping the first sessions' examples equals computing on them
            examples = {t: [e for e in ex if e["session_id"] in sids]
                        for t, ex in (f["detections"].get("technique_examples") or {}).items()}
            return {**f["detections"], "items": kept,
                    "technique_examples": {t: ex for t, ex in examples.items() if ex}}
        if p == ["agent", "transitions"]:
            return items([t for t in f["transitions"] if params.get("session_id") in (None, t["session_id"])])
        if p in (["containments"], ["reports"]):
            return items(f[p[0]])
        if len(p) == 3 and p[0] == "reports" and p[2] == "download" and params.get("format") in f["downloads"].get(p[1], {}):
            body = base64.b64decode(f["downloads"][p[1]][params["format"]])
            return body if raw else json.loads(body)
        raise ApiError(f"AI Core answered 404 for {path}", 404)

    # ---- calls --------------------------------------------------------------------------------------
    def health(self) -> dict:
        return self._get("/api/v1/health")

    def status(self) -> dict:
        return self._get("/api/v1/status")

    def sessions(self, status: str = "all", limit: int = 200) -> list:
        return self._get("/api/v1/sessions", {"status": status, "limit": limit})["items"]

    def session(self, session_id: str) -> dict:
        return self._get(f"/api/v1/sessions/{_q(session_id)}")

    def decisions(self, session_id: str) -> list:
        return self._get(f"/api/v1/sessions/{_q(session_id)}/decisions")["items"]

    def events(self, session_id: str, limit: int = 500) -> list:
        return self._get(f"/api/v1/sessions/{_q(session_id)}/events", {"limit": limit})["items"]

    def predictions(self, limit: int = 200) -> list:
        return self._get("/api/v1/predictions", {"limit": limit})["items"]

    def detections(self, limit: int = 200) -> dict:
        """Technique summaries of the newest sessions (D-425): ``version``, ``technique_names``, ``items`` and (D-428)
        ``technique_examples``."""
        return self._get("/api/v1/detections", {"limit": limit})

    def agent_status(self) -> dict:
        return self._get("/api/v1/agent/status")

    def agent_transitions(self, session_id: Optional[str] = None, limit: int = 200) -> list:
        return self._get("/api/v1/agent/transitions", {"limit": limit, **({"session_id": session_id} if session_id else {})})["items"]

    def agent_learning(self, limit: int = 500) -> dict:
        return self._get("/api/v1/agent/learning", {"limit": limit})

    def containments(self) -> list:
        return self._get("/api/v1/containments")["items"]

    def reports(self, limit: int = 200) -> list:
        return self._get("/api/v1/reports", {"limit": limit})["items"]

    def report_file(self, report_id: str, fmt: str) -> bytes:
        if fmt not in ("pdf", "stix"):
            raise ValueError("fmt must be pdf or stix")
        return self._get(f"/api/v1/reports/{report_id}/download", {"format": fmt}, raw=True)
