"""The Safety Guard service: ``python -m safety_guard.service`` (audit F-02, D-185, D-175).

Its own Phase 7 follower ingests Cowrie's log into the guard's private database (one writer per database, D-042),
and every committed batch is evaluated by ``GuardEngine``. A small private API on the ``control_plane`` network:
``GET /api/v1/health``, ``GET /api/v1/containments`` and ``POST /api/v1/containments`` (an operator's explicit
request, Phase 0 ``ContainmentRequest``; 202 when recorded, 409 when the session already has a containment, 422
otherwise). ``GUARD_API_TOKEN`` is required as a bearer token: without it every request is refused with 503 unless
``GUARD_API_ALLOW_NO_TOKEN=1`` opts out (re-audit R-07). Detection and enforcement never depend on the API. At start the
guard first catches up on the existing log; old hits are recorded as ``historical`` (re-audit R-05, D-190).

Environment: ``GUARD_MODE`` off | detect | enforce (default detect), ``GUARD_CONFIG``
(default ``deploy/safety/guard_triggers.json``), ``GUARD_STATE_DIR`` (store + private ingest database),
``COWRIE_LOG_DIR``, ``CDP_CONTROL_URL`` + ``CDP_GUARD_TOKEN`` (Cowrie guard route), ``FIREWALL_EXECUTOR_SOCKET``
(default ``/run/cdp-firewall/executor.sock``), ``GUARD_HOST``/``GUARD_PORT`` (0.0.0.0:9100).

Phase 15 v2 (D-280, D-282): every response carries ``X-Request-ID`` (the caller's safe value, else a new UUID), logged
with the route and status; ``ROUTES`` is the complete route list (anything else is 404), checked against the OpenAPI
contract by a test. A containment request keeps its own ``request_id`` in the body.
"""
from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import logging
import os
import re
import signal
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ai_core.normalizer.follower import LogFollower
from ai_core.persistence import connect, init_schema

from .clients import CowrieGuardClient, ExecutorClient
from .config import GuardConfig, GuardConfigError
from .engine import MODE_DETECT, MODE_ENFORCE, MODES, GuardEngine
from .store import GuardStore

log = logging.getLogger("safety_guard.service")
SID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "deploy" / "safety" / "guard_triggers.json"


def validate_request(body) -> dict:
    """Phase 0 ContainmentRequest; raises ValueError naming the first problem."""
    if not isinstance(body, dict):
        raise ValueError("body must be an object")
    for k in ("request_id", "idempotency_key", "session_id", "source_ip", "trigger_code", "evidence_event_uids",
              "requested_at"):
        if k not in body:
            raise ValueError(f"missing {k}")
    if not UUID_RE.match(str(body["request_id"])) or not SID_RE.match(str(body["session_id"])):
        raise ValueError("request_id or session_id invalid")
    if ipaddress.ip_address(str(body["source_ip"])).version != 4:
        raise ValueError("source_ip must be IPv4")
    if not (isinstance(body["evidence_event_uids"], list) and all(isinstance(u, str) for u in body["evidence_event_uids"])):
        raise ValueError("evidence_event_uids must be a list of strings")
    if not re.match(r"^[A-Za-z0-9_.:-]{1,64}$", str(body["trigger_code"])):
        raise ValueError("trigger_code invalid")
    return body


RID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
ROUTES = (("GET", "/api/v1/health"), ("GET", "/api/v1/containments"), ("POST", "/api/v1/containments"))


def known_route(method: str, path: str) -> bool:
    return (method, path.split("?")[0].rstrip("/") or "/") in ROUTES


def make_handler(engine: GuardEngine, token=None, require_token: bool = False):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "cdp-safety-guard"
        request_id = None

        def log_message(self, *a):
            pass

        def _begin(self):
            got = self.headers.get("X-Request-ID", "")
            self.request_id = got if RID_RE.match(got) else str(uuid.uuid4())

        def _send(self, status, payload):
            data = json.dumps(payload, sort_keys=True, default=str).encode()
            log.info("api_request request_id=%s method=%s path=%s status=%d", self.request_id, self.command,
                     self.path.split("?")[0], status)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-Request-ID", self.request_id or "")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _ok(self):
            return not token or hmac.compare_digest(self.headers.get("Authorization", "").encode(),
                                                    ("Bearer " + token).encode())

        def _unconfigured(self):
            return require_token and not token

        def do_GET(self):
            self._begin()
            if self._unconfigured():
                return self._send(503, {"error": "api_token_not_configured"})
            if not self._ok():
                return self._send(401, {"error": "unauthorized"})
            if not known_route("GET", self.path):
                return self._send(404, {"error": "not_found"})
            if self.path == "/api/v1/health":
                return self._send(200, {"status": "ok" if engine.config else "unconfigured", "mode": engine.mode,
                                        "counters": engine.counters})
            if self.path.split("?")[0] == "/api/v1/containments":
                return self._send(200, {"items": engine.store.all()})
            return self._send(404, {"error": "not_found"})

        def do_POST(self):
            self._begin()
            if self._unconfigured():
                return self._send(503, {"error": "api_token_not_configured"})
            if not self._ok():
                return self._send(401, {"error": "unauthorized"})
            if not known_route("POST", self.path) or self.path != "/api/v1/containments":
                return self._send(404, {"error": "not_found"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = validate_request(json.loads(self.rfile.read(min(n, 16384)).decode()))
            except (ValueError, UnicodeDecodeError) as e:
                return self._send(422, {"error": "invalid_request", "detail": str(e)[:200]})
            if engine.store.has_session(body["session_id"]):
                return self._send(409, {"error": "session_already_contained"})
            engine.contain(body["session_id"], body["source_ip"], f"manual:{body['trigger_code']}",
                           body["evidence_event_uids"], origin="operator", request_id=body["request_id"])
            return self._send(202, {"request_id": body["request_id"], "status": "accepted"})
    return Handler


def build_from_env(env=None):
    env = os.environ if env is None else env
    mode = env.get("GUARD_MODE", MODE_DETECT).strip().lower()
    if mode not in MODES:
        log.warning("GUARD_MODE invalid; using detect")
        mode = MODE_DETECT
    try:
        config = GuardConfig.load(env.get("GUARD_CONFIG") or DEFAULT_CONFIG)
    except GuardConfigError as e:
        log.error("guard unconfigured (%s): nothing will be evaluated", e)
        config = None
    state = Path(env.get("GUARD_STATE_DIR", "data/app/state/safety_guard"))
    store = GuardStore(state / "guard.sqlite3")
    conn = connect(state / "guard_ingest.sqlite3")
    init_schema(conn)
    executor = cowrie = None
    if env.get("CDP_CONTROL_URL") and env.get("CDP_GUARD_TOKEN"):
        cowrie = CowrieGuardClient(env["CDP_CONTROL_URL"], env["CDP_GUARD_TOKEN"])
    executor = ExecutorClient(env.get("FIREWALL_EXECUTOR_SOCKET", "/run/cdp-firewall/executor.sock"))
    if mode == MODE_ENFORCE and (cowrie is None or config is None):
        log.error("enforce needs GUARD_CONFIG, CDP_CONTROL_URL and CDP_GUARD_TOKEN; falling back to detect")
        mode = MODE_DETECT
    engine = GuardEngine(conn, config, store, mode=mode, executor=executor, cowrie=cowrie)
    log_path = Path(env.get("COWRIE_LOG_DIR", "data/cowrie/var/log/cowrie")) / env.get("COWRIE_LOG_NAME", "cowrie.json")
    follower = LogFollower(conn, log_path, on_commit=engine.process)
    return engine, follower


def main(argv=None) -> int:
    argparse.ArgumentParser(description="CDP Safety Guard").parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    engine, follower = build_from_env()
    token = os.environ.get("GUARD_API_TOKEN") or None
    required = os.environ.get("GUARD_API_ALLOW_NO_TOKEN", "").strip().lower() not in ("1", "true", "yes")
    if required and not token:
        log.error("GUARD_API_TOKEN is not set: the guard API refuses every request (503); detection is unaffected")
    srv = ThreadingHTTPServer((os.environ.get("GUARD_HOST", "0.0.0.0"), int(os.environ.get("GUARD_PORT", "9100"))),
                              make_handler(engine, token, require_token=required))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True, name="guard-api").start()
    engine.catch_up(follower)                       # re-audit R-05: old log data never triggers enforcement
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    log.info("safety guard started mode=%s configured=%s", engine.mode, engine.config is not None)
    follower.run(stop, 1.0)
    srv.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
