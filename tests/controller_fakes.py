"""Controlled test doubles for the Phase 13 controller tests.

These are STUBS: they prove the controller's lifecycle, validation, idempotency and fail-closed
logic. They do not touch Cowrie and are not evidence that any profile changes Cowrie behaviour
(no verified mechanism exists; see docs/CONTROLLER_ACTION_EXECUTION.md)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from ai_core.rl.actions import N_ACTIONS, PROFILES
from ai_core.rl.agent import Selection
from controller.adapter import AdapterOutcome

FIXED_NOW = datetime(2026, 11, 16, 10, 0, 0, tzinfo=timezone.utc)
FIXED_NOW_ISO = "2026-11-16T10:00:00.000000Z"


def fixed_clock() -> datetime:
    return FIXED_NOW


class FakeCowrieAdapter:
    """In-memory adapter. ``behaviour`` is None (apply and observe the profile), an AdapterOutcome to
    return, an exception instance to raise, or a callable(session_id, profile, previous) returning one
    of those. ``fail_next`` overrides the behaviour for exactly one call."""
    name = "cowrie-fake"
    version = "test"
    cowrie_version = None
    mechanism = "in-memory-test-double"

    def __init__(self, supported=PROFILES, behaviour=None, *, instance_id=None, report_previous=False):
        self._supported = frozenset(supported)
        self.behaviour = behaviour
        self.fail_next = None
        self.calls: List[Tuple[str, str, str, float]] = []
        self.decision_ids: List[Optional[str]] = []
        self.state: Dict[str, str] = {}
        self.instance_id = instance_id            # None: the outcome carries no instance (Phase 13 first-pass behaviour)
        self.report_previous = report_previous    # True: the outcome reports the profile this fake held before

    def supported_profiles(self):
        return self._supported

    def restart(self, new_instance_id: str) -> None:
        """Simulate a backend restart: empty registry, new instance."""
        self.state = {}
        self.instance_id = new_instance_id

    def _stamp(self, out: AdapterOutcome, session_id: str, previous_held: Optional[str]) -> AdapterOutcome:
        if self.instance_id is None and not self.report_previous:
            return out
        return AdapterOutcome(out.ok, out.code, out.detail, out.observed_profile, out.state_uncertain,
                              instance_id=self.instance_id,
                              observed_previous=previous_held if self.report_previous else out.observed_previous)

    def apply_profile(self, session_id: str, profile: str, *, previous: str, deadline_s: float,
                      decision_id: Optional[str] = None) -> AdapterOutcome:
        self.calls.append((session_id, profile, previous, deadline_s))
        self.decision_ids.append(decision_id)
        previous_held = self.state.get(session_id, "PROFILE_A")
        b = self.fail_next if self.fail_next is not None else self.behaviour
        self.fail_next = None
        if callable(b) and not isinstance(b, (AdapterOutcome, BaseException)):
            b = b(session_id, profile, previous)
        if isinstance(b, BaseException):
            raise b
        if b is None:
            self.state[session_id] = profile
            return self._stamp(AdapterOutcome(True, "profile_applied", observed_profile=profile), session_id, previous_held)
        if isinstance(b, AdapterOutcome) and b.ok:
            self.state[session_id] = profile
        return self._stamp(b, session_id, previous_held) if isinstance(b, AdapterOutcome) else b


class StrictFakeAdapter(FakeCowrieAdapter):
    """Records every attribute the controller touches, so a test can prove it uses only the protocol."""

    def __init__(self, *a, **kw):
        object.__setattr__(self, "accessed", [])
        super().__init__(*a, **kw)

    def __getattribute__(self, name):
        if not name.startswith("_") and name not in ("accessed", "calls", "decision_ids", "state", "behaviour",
                                                     "fail_next", "instance_id", "report_previous"):
            object.__getattribute__(self, "accessed").append(name)
        return object.__getattribute__(self, name)


class ScriptedAgent:
    """Replaces the Q-learning agent in pipeline tests: returns the scripted action IDs in order."""

    def __init__(self, action_ids):
        self._ids = list(action_ids)
        self._i = 0
        for a in self._ids:
            assert isinstance(a, int) and 0 <= a < N_ACTIONS

    def select_action(self, state_id: int) -> Selection:
        a = self._ids[self._i % len(self._ids)]
        self._i += 1
        return Selection(state_id, a, "exploit", (0.0,) * N_ACTIONS, (a,))


def session_rows(session_id: str = "307491d7cd54", status: str = "active", count: int = 7) -> dict:
    return {"session_id": session_id, "command_count": count, "full_session": "id uname -a ls -la pwd whoami exit",
            "full_session_rule": "section0-v1", "started_at_utc": "2026-11-04T20:33:27.991783Z",
            "last_activity_at_utc": "2026-11-04T20:34:06.461977Z", "status": status}


# ---- a fake cdpcontrol extension over real HTTP (adapter and pipeline tests) -----------------------

import json as _json
import threading as _threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FAKE_TOKEN = "t" * 40
FAKE_PROFILE_MODULES = {   # extension v3 profile composition (docs/DECEPTION_ACTIONS.md section 4)
    "SAFE_BASELINE": ("M-NET-DENY",), "PROFILE_A": ("M-NET-OFFLINE",),
    "PROFILE_B": ("M-NET-SIMULATE", "M-EXEC-SIMULATE", "M-PKG-SIMULATE"), "PROFILE_C": ("M-NET-OFFLINE", "M-DELAY"),
    "PROFILE_D": ("M-NET-OFFLINE", "M-DECOY"), "PROFILE_E": ("M-NET-OFFLINE", "M-BREADCRUMB"),
    "PROFILE_F": ("M-NET-OFFLINE", "M-FRICTION"), "PROFILE_G": ("M-NET-OFFLINE", "M-TEMPLATES-CTX")}


class FakeExtensionServer:
    """Imitates ``cowrie.output.cdpcontrol`` (extension v3, D-233) on 127.0.0.1 for ``CowrieHttpAdapter`` tests.

    ``live`` and ``entries`` model the extension registry; ``next_status`` forces one status code on
    the next POST; ``read_back`` forces the profile reported by GET; ``delay_s`` delays every answer.
    ``supported`` is the lab-verified profile set (its modules are reported ``verified``); ``modules`` overrides the
    per-module health; ``info[sid]`` overrides fields of the v3 ``/profile`` read-back (switch limit, delay budget)."""

    def __init__(self, token=FAKE_TOKEN, *, hook_ok=True, instance_id="ext-1", extension_version="cdp-cowrie-ext-v3"):
        self.token, self.hook_ok, self.instance_id, self.extension_version = token, hook_ok, instance_id, extension_version
        self.live = set()
        self.entries = {}
        self.requests = []
        self.next_status = None
        self.read_back = None
        self.delay_s = 0.0
        self.supported = ["SAFE_BASELINE", "PROFILE_A", "PROFILE_G"]
        self.modules = None
        self.info = {}
        self.commands = {}
        self.changed_at_count = {}
        server = self
        import time as _time

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, status, payload):
                data = _json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)

            def _auth(self):
                return self.headers.get("Authorization") == "Bearer " + server.token

            def do_GET(self):
                if server.delay_s:
                    _time.sleep(server.delay_s)
                server.requests.append(("GET", self.path, None))
                if not self._auth():
                    return self._send(401, {})
                if self.path == "/internal/v1/health":
                    return self._send(200, {"extension_version": server.extension_version, "cowrie_version": "3.1.5",
                                            "instance_id": server.instance_id, "hook_ok": server.hook_ok,
                                            "live_sessions": len(server.live), "supported_profiles": server.supported,
                                            "applicable_profiles": sorted(FAKE_PROFILE_MODULES),
                                            "modules": server.module_health()})
                parts = self.path.split("/")
                if len(parts) == 6 and parts[1:4] == ["internal", "v1", "sessions"] and parts[5] == "profile":
                    sid = parts[4]
                    if sid not in server.live:
                        return self._send(404, {"code": "session_not_found"})
                    profile = server.read_back or server.entries.get(sid, "PROFILE_A")
                    count = server.commands.get(sid, 0)
                    at = server.changed_at_count.get(sid)
                    body = {"session_id": sid, "active_profile": profile,
                            "source": "applied" if sid in server.entries else "stock", "instance_id": server.instance_id,
                            "live": True, "command_count": count,
                            "commands_since_change": None if at is None else count - at,
                            "seconds_since_change": None if at is None else 3600.0, "delay_spent_ms": 0,
                            "delay_budget_ms": 90000, "delay_budget_exhausted": False}
                    body.update(server.info.get(sid, {}))
                    return self._send(200, body)
                return self._send(404, {})

            def do_POST(self):
                if server.delay_s:
                    _time.sleep(server.delay_s)
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                server.requests.append(("POST", self.path, body))
                if not self._auth():
                    return self._send(401, {})
                if server.next_status is not None:
                    status, server.next_status = server.next_status, None
                    return self._send(status, {"code": "forced", "instance_id": server.instance_id})
                parts = self.path.split("/")
                if not (len(parts) == 6 and parts[1:4] == ["internal", "v1", "sessions"] and parts[5] == "actions"):
                    return self._send(404, {})
                sid = parts[4]
                payload = _json.loads(body.decode())
                if sid not in server.live:
                    return self._send(404, {"code": "session_not_found", "instance_id": server.instance_id})
                previous = server.entries.get(sid, "PROFILE_A")
                server.entries[sid] = payload["profile"]
                if previous != payload["profile"]:
                    server.changed_at_count[sid] = server.commands.get(sid, 0)
                return self._send(200, {"session_id": sid, "previous_profile": previous,
                                        "active_profile": payload["profile"], "applied": True,
                                        "instance_id": server.instance_id, "hook_ok": server.hook_ok})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = _threading.Thread(target=self._server.serve_forever, daemon=True)

    def module_health(self) -> dict:
        if self.modules is not None:
            return self.modules
        verified = {m for p in self.supported for m in FAKE_PROFILE_MODULES.get(p, ())}
        return {m: {"pin_ok": True, "content_ok": True, "applicable": True, "verified": m in verified,
                    "content_sha256": None} for mods in FAKE_PROFILE_MODULES.values() for m in mods}

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._server.shutdown()
        self._server.server_close()

    def restart(self, new_instance_id: str):
        """A backend restart: empty registry, no live sessions, new instance."""
        self.live = set()
        self.entries = {}
        self.commands = {}
        self.changed_at_count = {}
        self.instance_id = new_instance_id
