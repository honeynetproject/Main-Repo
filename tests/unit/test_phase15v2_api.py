"""Phase 15 v2: the inter-container APIs (D-279 to D-283). [IMPL]

The read API's decision and agent routes (read-only; accepted is never shown as applied), request IDs in the AI Core,
controller and Safety Guard APIs and their propagation, bounded retries, OpenAPI parity, token fail-closed behaviour
on the new routes, and the controller's eviction of closed sessions (R-08).
"""
import json
import re
import threading
import time
import types
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import ai_core.api.server as API
import controller.service as CS
import safety_guard.service as GS
from ai_core.adaptive import store
from ai_core.orchestrator.controller_client import ControllerClient
from controller import RLController, StaticSessionStatus
from controller.session_status import REQUEST_ID, HttpSessionStatus
from tests.controller_fakes import FakeCowrieAdapter
from tests.phase15v2_helpers import SID, FakeController, Lab, preferring_agent, serve, settle

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "t" * 40


def call(url, method="GET", headers=None, body=None):
    req = urllib.request.Request(url, method=method, data=body, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


@pytest.fixture
def learned(tmp_path):
    """A database with one act-learn session: two decisions (one applied), one transition, a pending third."""
    table = tmp_path / "adaptive" / "qtable.json"
    agent = preferring_agent(5)
    store.save(agent, table)
    gate = threading.Event()
    gate.set()
    ctl = FakeController(gate=gate)
    lab = Lab(tmp_path, mode="act-learn", agent=agent, controller=ctl, table_path=table)
    lab.pipe.save_checkpoint("start")
    lab.send(lab.login(), lab.cmd("uname -a"))
    settle(lab.pipe, lab.conn, "action_results", 1)
    lab.send(lab.cmd("cat /etc/passwd"))
    gate.clear()                                       # the next request stays pending (accepted, not applied)
    lab.send(lab.login("s2"), lab.cmd("id", "s2"))
    ctx = API.ApiContext(tmp_path / "platform.sqlite3", token=TOKEN, require_token=True,
                         status_provider=lambda: {"orchestrator_mode": "act-learn", "agent": dict(lab.pipe.status)})
    srv = API.make_server(ctx, "127.0.0.1", 0)
    url = serve(srv)
    yield {"url": url, "lab": lab, "ctx": ctx}
    srv.shutdown()
    gate.set()
    lab.pipe.close()


def get(fx, path, **headers):
    status, hdrs, body = call(fx["url"] + path, headers={"Authorization": "Bearer " + TOKEN, **headers})
    return status, hdrs, json.loads(body) if body else None


# ---- decisions and agent routes (D-279) ------------------------------------------------------------------------------

def test_decisions_show_state_mask_selection_execution_reward_and_latency(learned):
    status, _, body = get(learned, f"/api/v1/sessions/{SID}/decisions")
    assert status == 200
    first, second = body["items"]
    assert set(first["features"]) == {"stage", "tempo", "last_reaction", "engaged", "profile_family", "risk"}
    assert first["permitted"][0] == 0 and first["selected_action"] == 5 and first["kind"] == "opening"
    assert (first["status"], first["executed_action"], first["result_code"]) == ("applied", 5, "profile_applied")
    assert first["reward"] is not None and "novelty" in first["reward_components"]
    assert first["closed_by"] == second["decision_id"] and first["applied_at"] and first["committed_at"]
    assert (second["status"], second["executed_action"]) == ("not_submitted", 0)        # D (active) is not in P(s)
    assert (first["policy_id"], first["table_action"], first["created_at"]) == ("agent", 5, first["decided_at"])
    _, _, other = get(learned, "/api/v1/sessions/s2/decisions")
    pending = other["items"][0]
    assert (pending["submitted"], pending["status"], pending["executed_action"]) == (1, "accepted", None)
    assert pending["applied_at"] is None                                               # accepted is never applied


def test_agent_status_transitions_and_learning(learned):
    _, _, st = get(learned, "/api/v1/agent/status")
    assert (st["mode"], st["policy"], st["learning"], st["updates"]) == ("act-learn", "agent", True, 1)
    assert st["versions"]["state"] == "cdp-adaptive-state-v1" and len(st["qtable_payload_sha256"]) == 64
    assert st["last_checkpoint"]["reason"] == "start" and st["transitions_total"] == 1 and st["decisions_total"] == 3
    _, _, tr = get(learned, f"/api/v1/agent/transitions?session_id={SID}")
    (t,) = tr["items"]
    assert (t["executed_action"], t["terminal"]) == (5, 0) and "engagement" in t["components_json"]
    _, _, ln = get(learned, "/api/v1/agent/learning")
    (ep,) = ln["episodes"]
    assert ep["session_id"] == SID and ep["transitions"] == 1 and ep["reward_total"] == pytest.approx(t["reward"])
    assert ln["totals"] == {"episodes": 1, "transitions": 1, "reward_total": pytest.approx(t["reward"]),
                            "executed_actions": {"5": 1}}
    assert get(learned, "/api/v1/agent/transitions?session_id=bad%20id")[0] == 400


def test_the_read_api_is_read_only_and_fails_closed_without_its_token(learned):
    assert call(learned["url"] + "/api/v1/agent/status", method="POST", body=b"{}",
                headers={"Authorization": "Bearer " + TOKEN})[0] == 501
    for path in ("/api/v1/agent/status", "/api/v1/agent/transitions", "/api/v1/agent/learning",
                 f"/api/v1/sessions/{SID}/decisions"):
        assert call(learned["url"] + path)[0] == 401
    learned["ctx"].token = None                                         # required but not configured
    assert call(learned["url"] + "/api/v1/agent/status")[0] == 503
    learned["ctx"].token = TOKEN
    assert get(learned, "/api/v1/agent/unknown")[0] == 404 and get(learned, "/api/v2/health")[0] == 404


# ---- request IDs (D-280) ----------------------------------------------------------------------------------------------

def test_the_ai_core_api_echoes_or_creates_a_request_id(learned):
    _, hdrs, _ = get(learned, "/api/v1/health", **{"X-Request-ID": "abc-123.x:y"})
    assert hdrs["X-Request-ID"] == "abc-123.x:y"
    for bad in ({"X-Request-ID": "has spaces"}, {}):
        _, hdrs, _ = get(learned, "/api/v1/health", **bad)
        assert uuid.UUID(hdrs["X-Request-ID"])


def test_the_controller_api_echoes_the_request_id_and_hands_it_to_its_status_lookups():
    seen = []

    class AiCore(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append(self.headers.get("X-Request-ID"))
            data = json.dumps({"session_id": SID, "store_status": "active", "status": "active",
                               "contained": False}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    ai = ThreadingHTTPServer(("127.0.0.1", 0), AiCore)
    ai_url = serve(ai)
    ctrl = RLController(FakeCowrieAdapter(), session_status=HttpSessionStatus(ai_url))
    svc = CS.ControllerService(ctrl)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), CS.make_handler(svc))
    url = serve(srv)
    try:
        did = str(uuid.uuid4())
        req = {"schema_version": "2.0", "decision_id": did, "idempotency_key": "cdp-live-" + did, "session_id": SID,
               "state_id": 300, "action_id": 3, "parameters": {}, "reason_codes": ["policy_agent"],
               "requested_at": time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime())}
        status, hdrs, _ = call(url + "/api/v1/actions", "POST", {"X-Request-ID": did, "Content-Type": "application/json"},
                               json.dumps(req).encode())
        assert status == 202 and hdrs["X-Request-ID"] == did
        for _ in range(100):
            final = json.loads(call(url + f"/api/v1/actions/{did}")[2])
            if final["status"] != "accepted":
                break
            time.sleep(0.02)
        assert final["status"] == "applied" and did in seen                       # propagated to AI Core
        assert uuid.UUID(call(url + "/api/v1/health")[1]["X-Request-ID"])
        assert call(url + "/api/v1/nothing")[0] == 404
    finally:
        srv.shutdown(); ai.shutdown(); svc.stop()


def test_the_guard_api_echoes_or_creates_a_request_id():
    engine = types.SimpleNamespace(config=object(), mode="detect", counters={},
                                   store=types.SimpleNamespace(all=lambda: []))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), GS.make_handler(engine, token=TOKEN))
    url = serve(srv)
    try:
        status, hdrs, _ = call(url + "/api/v1/health", headers={"Authorization": "Bearer " + TOKEN,
                                                                "X-Request-ID": "op-7"})
        assert (status, hdrs["X-Request-ID"]) == (200, "op-7")
        status, hdrs, _ = call(url + "/api/v1/health")
        assert status == 401 and uuid.UUID(hdrs["X-Request-ID"])
        assert call(url + "/api/v1/other", headers={"Authorization": "Bearer " + TOKEN})[0] == 404
    finally:
        srv.shutdown()


# ---- bounded retries (D-280) --------------------------------------------------------------------------------------------

def test_the_controller_client_retries_a_dropped_post_with_the_same_request_id():
    posts, did = [], str(uuid.uuid4())

    class Flaky(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            posts.append(self.headers.get("X-Request-ID"))
            if len(posts) == 1:
                self.close_connection = True
                self.connection.shutdown(2)                     # a transport error, never an HTTP answer
                return
            self._send(202, {"decision_id": did, "status": "accepted"})

        def do_GET(self):
            self._send(200, {"decision_id": did, "status": "applied", "result_code": "profile_applied"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Flaky)
    url = serve(srv)
    try:
        res = ControllerClient(url, timeout_s=2.0).submit({"decision_id": did, "session_id": SID})
        assert res["status"] == "applied" and posts == [did, did]
    finally:
        srv.shutdown()


def test_the_status_lookup_retries_once_then_fails_closed():
    from controller.session_status import SessionStatusError
    token = REQUEST_ID.set("r-1")
    try:
        with pytest.raises(SessionStatusError):
            HttpSessionStatus("http://127.0.0.1:9", timeout_s=0.2).status(SID)
    finally:
        REQUEST_ID.reset(token)


# ---- OpenAPI parity (D-282) -----------------------------------------------------------------------------------------------

def openapi_operations():
    ops, path = set(), None
    for raw in (ROOT / "phase0_contracts/contracts/openapi.yaml").read_text().splitlines():
        m = re.match(r"^  (/\S+):\s*$", raw)
        if m:
            path = m.group(1)
            continue
        if re.match(r"^\S", raw):
            path = None
        m = re.match(r"^    (get|post|put|patch|delete):\s*$", raw)
        if m and path:
            ops.add((m.group(1).upper(), path))
    return ops


@pytest.mark.parametrize("module", [API, CS, GS], ids=["ai-core", "controller", "safety-guard"])
def test_every_implemented_route_is_in_the_openapi_contract(module):
    assert set(module.ROUTES) <= openapi_operations(), set(module.ROUTES) - openapi_operations()


def test_every_ai_core_route_is_served(learned):
    for method, template in API.ROUTES:
        path = template.replace("{session_id}", SID).replace("{report_id}", str(uuid.uuid4()))
        status, _, body = get(learned, path + ("?format=pdf" if path.endswith("download") else ""))
        assert status in (200, 400, 404) and not (status == 404 and body == {"error": "not_found"} and
                                                  "reports" not in path), (path, status, body)


# ---- eviction (R-08, D-281) --------------------------------------------------------------------------------------------------

def test_the_controller_evicts_closed_sessions_when_idle():
    statuses = StaticSessionStatus({SID: "active"})
    ctrl = RLController(FakeCowrieAdapter(), session_status=statuses)
    from tests.unit.test_controller_unit import new_request
    assert ctrl.submit(new_request(3, session_id=SID, requested_at=time.strftime(
        "%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime()))).status == "applied"
    assert SID in ctrl._states and ctrl.evict_closed() == 0
    statuses.set(SID, "closed")
    svc = CS.ControllerService(ctrl, sweep_s=0.05)                     # the worker sweeps when idle
    try:
        for _ in range(100):
            if SID not in ctrl._states:
                break
            time.sleep(0.02)
        assert SID not in ctrl._states
    finally:
        svc.stop()
