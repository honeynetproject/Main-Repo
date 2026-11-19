"""Client of the controller service's private REST API (audit F-01/F-03, D-043/D-044, D-173).

``POST /api/v1/actions`` with a Phase 0 ``action-request`` answers 202 ``{"status": "accepted"}`` (accepted is not
applied, D-031); the final ``action-result`` is then read from ``GET /api/v1/actions/{decision_id}``, which returns
the pending ``ActionStatus`` until the controller has finished (D-133). ``GET /api/v1/health`` lists the action IDs
whose profiles the controller has verified right now. Standard library only. Any transport failure is reported as a result with status ``failed`` and code
``controller_unreachable``; it never raises into ingestion.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import FrozenSet, Mapping, Optional
from urllib.parse import urlsplit

MAX_RESPONSE_BYTES = 262_144
CODE_UNREACHABLE = "controller_unreachable"
FINAL = ("applied", "rejected", "failed", "expired")


class ControllerClientError(ValueError):
    pass


class ControllerClient:
    def __init__(self, base_url: str, *, token: Optional[str] = None, timeout_s: float = 8.0,
                 health_ttl_s: float = 5.0, clock=time.monotonic):
        parts = urlsplit(base_url or "")
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.path not in ("", "/"):
            raise ControllerClientError("controller URL must be http(s)://host[:port]")
        self.base_url = base_url.rstrip("/")
        self._token = token or None
        self._timeout = float(timeout_s)
        self._ttl = float(health_ttl_s)
        self._clock = clock
        self._health_at: Optional[float] = None
        self._health: Optional[dict] = None

    def _request(self, method: str, path: str, body: Optional[Mapping] = None):
        data = None if body is None else json.dumps(dict(body), sort_keys=True).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self._token:
            req.add_header("Authorization", "Bearer " + self._token)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
                status = resp.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(MAX_RESPONSE_BYTES + 1), e.code
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("response too large")
        return status, (json.loads(raw.decode("utf-8")) if raw.strip() else None)

    def health(self, force: bool = False) -> Optional[dict]:
        now = self._clock()
        if not force and self._health_at is not None and now - self._health_at <= self._ttl:
            return self._health
        try:
            status, payload = self._request("GET", "/api/v1/health")
            self._health = payload if status == 200 and isinstance(payload, dict) else None
        except (OSError, ValueError):
            self._health = None
        self._health_at = now
        return self._health

    def supported_actions(self) -> FrozenSet[int]:
        h = self.health()
        ids = h.get("supported_action_ids") if h else None
        if not isinstance(ids, list):
            return frozenset()
        return frozenset(i for i in ids if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < 9)

    def submit(self, request: Mapping, *, wait_s: float = 10.0, poll_s: float = 0.05) -> dict:
        """POST, then read the final result. ``failed``/``controller_unreachable`` if none arrives in ``wait_s``."""
        did = request.get("decision_id")

        def unreachable(why: str) -> dict:
            return {"status": "failed", "result_code": CODE_UNREACHABLE, "result_message": why,
                    "decision_id": did, "session_id": request.get("session_id")}
        try:
            status, payload = self._request("POST", "/api/v1/actions", request)
        except (OSError, ValueError) as e:
            return unreachable(type(e).__name__)
        if isinstance(payload, dict) and payload.get("status") in FINAL:
            return payload                                   # 422: the malformed-request result itself
        if status != 202:
            return unreachable(f"http_{status}")
        deadline = self._clock() + wait_s
        while True:
            try:
                status, payload = self._request("GET", f"/api/v1/actions/{did}")
            except (OSError, ValueError) as e:
                return unreachable(type(e).__name__)
            if status == 200 and isinstance(payload, dict) and payload.get("status") in FINAL:
                return payload
            if self._clock() >= deadline:
                return unreachable("no_final_result_in_time")
            time.sleep(poll_s)
