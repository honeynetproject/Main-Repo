"""The guard's two effectors (D-036): the firewall executor (fixed operations over a protected Unix socket) and the
Cowrie extension's guard-only routes (separate token, D-175). Every failure is returned as a status, never raised."""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from typing import Optional, Tuple

MAX_REPLY = 65536


class ExecutorClient:
    def __init__(self, socket_path: str, *, timeout_s: float = 5.0):
        self.socket_path = socket_path
        self.timeout_s = timeout_s

    def call(self, op: str, **args) -> dict:
        request = json.dumps({"op": op, **args}, sort_keys=True).encode() + b"\n"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(self.timeout_s)
                s.connect(self.socket_path)
                s.sendall(request)
                buf = b""
                while b"\n" not in buf and len(buf) < MAX_REPLY:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
            reply = json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
            return reply if isinstance(reply, dict) else {"ok": False, "code": "executor_bad_reply"}
        except (OSError, ValueError) as e:
            return {"ok": False, "code": "executor_unreachable", "detail": type(e).__name__}


class CowrieGuardClient:
    def __init__(self, base_url: str, guard_token: str, *, timeout_s: float = 3.0):
        self.base_url = base_url.rstrip("/")
        self._token = guard_token
        self.timeout_s = timeout_s

    def _request(self, method: str, path: str) -> Tuple[Optional[int], Optional[dict]]:
        req = urllib.request.Request(self.base_url + path, data=b"{}" if method == "POST" else None, method=method)
        req.add_header("Authorization", "Bearer " + self._token)
        if method == "POST":
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                return r.status, json.loads(r.read(MAX_REPLY).decode() or "null")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read(MAX_REPLY).decode() or "null")
            except ValueError:
                return e.code, None
        except (OSError, ValueError):
            return None, None

    def is_live(self, session_id: str) -> Optional[bool]:
        status, payload = self._request("GET", f"/internal/v1/sessions/{session_id}/live")
        return payload.get("live") if status == 200 and isinstance(payload, dict) else None

    def close_session(self, session_id: str, verify_timeout_s: float = 5.0, poll_s: float = 0.2) -> str:
        """``verified`` | ``requested_unverified`` | ``not_live`` | ``no_transport_reference`` | ``failed``."""
        status, payload = self._request("POST", f"/internal/v1/sessions/{session_id}/disconnect")
        if status == 404:
            return "not_live"
        if status == 409:
            return "no_transport_reference"
        if status != 200:
            return "failed"
        deadline = time.monotonic() + verify_timeout_s
        while time.monotonic() < deadline:
            if self.is_live(session_id) is False:
                return "verified"
            time.sleep(poll_s)
        return "requested_unverified"
