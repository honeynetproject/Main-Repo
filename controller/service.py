"""The controller service (audit F-03, D-044, D-179): ``python -m controller.service``. Standard library only.

Private REST API on the ``control_plane`` network (never published):

* ``POST /api/v1/actions`` - a Phase 0 ``action-request``. 202 ``{"decision_id", "status": "accepted"}``: accepted
  for validation and execution, NOT applied (D-031). A request that is not even JSON with a ``decision_id`` gets 422.
* ``GET /api/v1/actions/{decision_id}`` - the pending ``ActionStatus`` while queued, then the final ``action-result``
  v1.0 (D-133). 404 if unknown.
* ``GET /api/v1/actions?session_id=`` - recent final results (from the durable store).
* ``GET /api/v1/health`` - controller version, adapter, the verified profiles and their action IDs; for the v2
  controller also the registry and binding versions, the permitted-action policy (version, SHA-256, validity), the
  switch limit, the delay budget and the action masks per risk level (Phase 13 v2, D-224).

The service builds the v2 controller: registry ``cdp-actions-v2`` and the policy at ``CONTROLLER_POLICY_PATH``
(default ``deploy/policy/permitted_actions.json``, shipped in the image); without a valid policy only No-op is accepted.

One worker thread applies requests in arrival order through ``RLController`` (which re-validates everything and
holds the only adapter). Results, profile states and audit records are durable (``SqliteControllerStore``, F-10).
``CONTROLLER_API_TOKEN`` is required as a bearer token: started from the environment without it, the service refuses
every request with 503 unless ``CONTROLLER_API_ALLOW_NO_TOKEN=1`` opts out explicitly (re-audit R-07, D-191).

Environment: ``CONTROLLER_HOST`` (0.0.0.0), ``CONTROLLER_PORT`` (9000), ``CDP_CONTROL_URL`` + ``CDP_CONTROL_TOKEN``
(the Cowrie extension; without them the unverified adapter is used and every profile action is rejected),
``AI_CORE_URL`` (session status over HTTP) or ``DATABASE_PATH`` (read-only SQLite status), ``STATE_DIR``.

Phase 15 v2: every response carries ``X-Request-ID`` (the caller's safe value, else a new UUID), logged with the route
and status; the worker hands it to the session-status lookups it makes for that request, so AI Core logs the same ID
(D-280). The request schema 2.0 carries a ``cdp-adaptive-state-v1`` state ID (D-283). When idle for ``sweep_s``, the
worker evicts the state of closed sessions (re-audit R-08, D-281). ``ROUTES`` is the complete list of routes: anything
else is 404, and a test checks it against the OpenAPI contract (D-282).
"""
from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import queue
import re
import signal
import threading
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Optional
from urllib.parse import parse_qs, urlsplit

from .adapter import UnverifiedCowrieAdapter
from ai_core.adaptive import actions as actions_v2           # the canonical cdp-actions-v2 registry (D-283)
from .core import CONTROLLER_VERSION, RLController
from .policy import DEFAULT_POLICY_PATH, ENV_POLICY_PATH, RISK_LEVELS, load_policy
from .cowrie_http_adapter import CowrieHttpAdapter
from .profiles import PROFILE_BINDING_VERSION_V2, PROFILE_TO_ACTION
from .session_status import REQUEST_ID, HttpSessionStatus, SQLiteSessionStatus
from .store import SqliteControllerStore, default_store_path

log = logging.getLogger("controller.service")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_BODY = 16384
SERVICE_VERSION = "cdp-controller-service-v1"
RID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
SWEEP_S = 60.0
ROUTES = (("GET", "/api/v1/health"), ("GET", "/api/v1/actions"), ("GET", "/api/v1/actions/{decision_id}"),
          ("POST", "/api/v1/actions"))


def known_route(method: str, path: str) -> bool:
    parts = [p for p in path.split("/") if p]
    for m, template in ROUTES:
        tpl = [p for p in template.split("/") if p]
        if m == method and len(tpl) == len(parts) and all(a[0] == "{" or a == b for a, b in zip(tpl, parts)):
            return True
    return False


class ControllerService:
    def __init__(self, controller: RLController, store: Optional[SqliteControllerStore] = None,
                 token: Optional[str] = None, require_token: bool = False, sweep_s: float = SWEEP_S):
        self.controller = controller
        self.sweep_s = float(sweep_s)
        self.store = store
        self.token = token or None
        self.require_token = bool(require_token)
        self._queue: "queue.Queue" = queue.Queue()
        self._pending: Dict[str, dict] = {}
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._run, name="controller-worker", daemon=True)
        self._worker.start()

    def _run(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=self.sweep_s)
            except queue.Empty:
                try:
                    n = self.controller.evict_closed()
                    if n:
                        log.info("controller_evicted_closed_sessions count=%d", n)
                except Exception as exc:  # noqa: BLE001 - housekeeping never stops the worker
                    log.error("controller_evict_error category=%s", type(exc).__name__)
                continue
            if item is None:
                return
            req, rid = item
            token = REQUEST_ID.set(rid)
            try:
                self.controller.submit(req)
            except Exception as exc:  # noqa: BLE001 - submit never raises for a bad request; this is a bug guard
                log.error("controller_submit_error request_id=%s category=%s", rid, type(exc).__name__)
            finally:
                REQUEST_ID.reset(token)
                with self._lock:
                    self._pending.pop(req.get("decision_id"), None)

    def stop(self) -> None:
        self._queue.put(None)

    def accept(self, request: dict, request_id: Optional[str] = None) -> tuple:
        did = request.get("decision_id") if isinstance(request, dict) else None
        if not (isinstance(did, str) and UUID_RE.match(did)):
            result = self.controller.submit(request if isinstance(request, dict) else {})   # malformed result
            return 422, result.to_dict()
        # Always handed to RLController (unless already queued): a repeat is answered from its store without touching
        # the adapter and is audited as a duplicate, a reused decision_id with another key is rejected and audited.
        with self._lock:
            if did not in self._pending:
                if self.controller.result(did) is None:
                    self._pending[did] = {"decision_id": did, "status": "accepted",
                                          "received_at": datetime.now(timezone.utc).isoformat()}
                self._queue.put((request, request_id))
        return 202, {"decision_id": did, "status": "accepted"}

    def status_of(self, decision_id: str) -> Optional[dict]:
        final = self.controller.result(decision_id)
        if final is not None:
            return final.to_dict()
        with self._lock:
            if decision_id in self._pending:
                return {"decision_id": decision_id, "status": "accepted", "result_code": None,
                        "result_message": None, "completed_at": None}
        return None

    def health(self) -> dict:
        """Versions, adapter and bindings; for the v2 controller also the policy and the masks the agent uses, so it
        can select from exactly the set the controller will accept (D-224; the controller still re-validates)."""
        ctrl = self.controller
        supported = sorted(ctrl.supported_profiles)
        bound = sorted({0} | {PROFILE_TO_ACTION[p] for p in supported})
        d = {"status": "ok", "service_version": SERVICE_VERSION,
             "controller_version": getattr(ctrl, "controller_version", CONTROLLER_VERSION),
             "adapter": ctrl.describe()["adapter"], "supported_profiles": supported, "supported_action_ids": bound,
             "queued": self._queue.qsize(), "durable_store": self.store is not None}
        if getattr(ctrl, "v2", False):
            policy = ctrl.policy
            d.update({"registry_version": actions_v2.REGISTRY_VERSION,
                      "binding_version": PROFILE_BINDING_VERSION_V2, "bound_action_ids": bound,
                      "bindings": [b.to_dict() for b in ctrl.allowlist], "policy": policy.describe(),
                      "mask": {level: sorted(set(bound) & policy.permitted_for(level)) for level in RISK_LEVELS},
                      "mask_when_risk_unknown": sorted(set(bound) & policy.permitted_all_levels),
                      "switch_limit": policy.switch_limit.to_dict() if policy.switch_limit else None,
                      "delay_budget_ms": policy.delay_budget_ms})
        return d


def make_handler(svc: ControllerService):
    class Handler(BaseHTTPRequestHandler):
        server_version = "cdp-controller"
        protocol_version = "HTTP/1.1"
        request_id = None

        def log_message(self, fmt, *args):
            pass

        def _begin(self) -> None:
            got = self.headers.get("X-Request-ID", "")
            self.request_id = got if RID_RE.match(got) else str(uuid.uuid4())

        def _send(self, status, payload):
            data = json.dumps(payload, sort_keys=True).encode()
            log.info("api_request request_id=%s method=%s path=%s status=%d", self.request_id, self.command,
                     urlsplit(self.path).path, status)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-Request-ID", self.request_id or "")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _unconfigured(self) -> bool:
            return svc.require_token and not svc.token

        def _authorized(self) -> bool:
            if not svc.token:
                return True
            return hmac.compare_digest(self.headers.get("Authorization", "").encode(), ("Bearer " + svc.token).encode())

        def do_GET(self):
            self._begin()
            if self._unconfigured():
                return self._send(503, {"error": "api_token_not_configured"})
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            url = urlsplit(self.path)
            if not known_route("GET", url.path):
                return self._send(404, {"error": "not_found"})
            parts = [p for p in url.path.split("/") if p]
            if parts == ["api", "v1", "health"]:
                return self._send(200, svc.health())
            if parts == ["api", "v1", "actions"] and svc.store is not None:
                sid = parse_qs(url.query).get("session_id", [None])[-1]
                return self._send(200, {"items": svc.store.results(sid, limit=500)})
            if len(parts) == 4 and parts[:3] == ["api", "v1", "actions"] and UUID_RE.match(parts[3]):
                found = svc.status_of(parts[3])
                return self._send(200, found) if found else self._send(404, {"error": "not_found"})
            return self._send(404, {"error": "not_found"})

        def do_POST(self):
            self._begin()
            if self._unconfigured():
                return self._send(503, {"error": "api_token_not_configured"})
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            if not known_route("POST", urlsplit(self.path).path):
                return self._send(404, {"error": "not_found"})
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY:
                return self._send(422, {"error": "body_size"})
            try:
                request = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return self._send(422, {"error": "invalid_json"})
            status, payload = svc.accept(request, self.request_id)
            return self._send(status, payload)
    return Handler


def build_from_env(env=None) -> ControllerService:
    env = os.environ if env is None else env
    if env.get("CDP_CONTROL_URL") and env.get("CDP_CONTROL_TOKEN"):
        adapter = CowrieHttpAdapter(env["CDP_CONTROL_URL"], env["CDP_CONTROL_TOKEN"])
    else:
        log.warning("CDP_CONTROL_URL/CDP_CONTROL_TOKEN not set: no verified adapter, every profile action is rejected")
        adapter = UnverifiedCowrieAdapter()
    if env.get("AI_CORE_URL"):
        status = HttpSessionStatus(env["AI_CORE_URL"], token=env.get("AI_CORE_API_TOKEN"))
    else:
        status = SQLiteSessionStatus(env.get("DATABASE_PATH", "data/app/db/platform.sqlite3"))
    store = SqliteControllerStore(default_store_path(env))
    # Phase 13 v2 (D-217, D-224): the cdp-actions-v2 registry and the permitted-action policy. No policy file, an
    # unreadable one or an invalid one means No-op only (controller.policy.load_policy never invents a default).
    policy = load_policy(env.get(ENV_POLICY_PATH) or DEFAULT_POLICY_PATH)
    if not policy.valid:
        log.error("permitted-action policy unusable (%s): every profile action is rejected as not_permitted",
                  policy.reason)
    controller = RLController(adapter, session_status=status, audit=store, store=store,
                              registry=actions_v2.REGISTRY, policy=policy)
    token = env.get("CONTROLLER_API_TOKEN") or None
    required = env.get("CONTROLLER_API_ALLOW_NO_TOKEN", "").strip().lower() not in ("1", "true", "yes")
    if required and not token:
        log.error("CONTROLLER_API_TOKEN is not set: the controller refuses every request (503) until it is configured")
    return ControllerService(controller, store, token=token, require_token=required)


def main(argv=None) -> int:
    argparse.ArgumentParser(description="CDP controller service").parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    svc = build_from_env()
    host, port = os.environ.get("CONTROLLER_HOST", "0.0.0.0"), int(os.environ.get("CONTROLLER_PORT", "9000"))
    srv = ThreadingHTTPServer((host, port), make_handler(svc))
    srv.daemon_threads = True
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: (stop.set(), threading.Thread(target=srv.shutdown, daemon=True).start()))
    log.info("controller service listening on %s:%d", host, port)
    srv.serve_forever()
    svc.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
