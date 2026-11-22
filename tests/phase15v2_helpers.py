"""Shared helpers for the Phase 15 v2 tests: Q-tables that prefer one action, waiting for the controller worker, and a
v2 controller service (registry cdp-actions-v2 + the shipped permitted-action policy) in front of a fake extension."""
import threading
import time
from http.server import ThreadingHTTPServer

from ai_core.adaptive import store
from ai_core.adaptive.actions import ACTION_TO_PROFILE, N_ACTIONS, REGISTRY as V2_REGISTRY
from ai_core.adaptive.agent import AdaptiveAgent, AgentConfig
from ai_core.adaptive.state import N_STATES
from ai_core.normalizer.follower import LogFollower
from ai_core.orchestrator.pipeline import LivePipeline
from ai_core.persistence import connect, init_schema
from tests.classifier_fakes import MISSING, make_router
from tests.conftest import line, make_event

SID = "aa11bb22cc33"
ALL = list(range(9))


def preferring_agent(action: int, config: AgentConfig = AgentConfig()) -> AdaptiveAgent:
    """A table whose greedy choice is ``action`` wherever P(s) holds it, and No-op otherwise (no random ties)."""
    row = [1.0 if a == action else 0.5 if a == 0 else 0.0 for a in range(N_ACTIONS)]
    q = {s: list(row) for s in range(N_STATES)}
    return AdaptiveAgent(config, q=q, n={s: [0] * N_ACTIONS for s in range(N_STATES)})


def write_table(path, agent: AdaptiveAgent) -> str:
    store.save(agent, path)
    return store.file_sha256(path)


def settle(pipeline, conn, table: str, n: int, timeout: float = 8.0) -> None:
    """Run the follower's idle tick until ``table`` has ``n`` rows (the worker answers asynchronously)."""
    deadline = time.monotonic() + timeout
    while True:
        pipeline.tick()
        if conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] >= n or time.monotonic() > deadline:
            return
        time.sleep(0.02)


def serve(server) -> str:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


def v2_controller(ext_url: str, token: str, session_status, store_path):
    """(RLController, ControllerService, http_server, url): controller v2 exactly as ``controller.service`` builds it."""
    from controller import RLController
    from controller.cowrie_http_adapter import CowrieHttpAdapter
    from controller.policy import DEFAULT_POLICY_PATH, load_policy
    from controller.service import ControllerService, make_handler
    from controller.store import SqliteControllerStore
    st = SqliteControllerStore(store_path)
    ctrl = RLController(CowrieHttpAdapter(ext_url, token, timeout_s=2.0), session_status=session_status, audit=st,
                        store=st, registry=V2_REGISTRY, policy=load_policy(DEFAULT_POLICY_PATH))
    svc = ControllerService(ctrl, st)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc))
    return ctrl, svc, srv, serve(srv)


class FakeController:
    """health() publishes masks like controller v2; submit() returns a final result (optionally after ``gate``)."""
    base_url = "fake://controller"

    def __init__(self, mask=ALL, status="applied", switch_limit=None, gate=None):
        self.mask, self.status, self.switch_limit, self.gate = list(mask), status, switch_limit, gate
        self.submitted = []

    def health(self):
        return {"mask": {"SAFE": self.mask, "RISKY": self.mask}, "mask_when_risk_unknown": self.mask,
                "switch_limit": self.switch_limit, "policy": {"version": "cdp-permitted-actions-v1"}}

    def submit(self, req):
        if self.gate is not None:
            self.gate.wait(5)
        self.submitted.append(req)
        ok, target = self.status == "applied", ACTION_TO_PROFILE.get(req["action_id"])
        return {"status": self.status, "result_code": "profile_applied" if ok else "not_permitted",
                "decision_id": req["decision_id"], "session_id": req["session_id"], "requested_profile": target,
                "active_profile": target if ok else "PROFILE_A", "profile_applied": ok,
                "completed_at": "2026-11-22T10:00:09.000000Z"}


class Lab:
    """A temp Cowrie log, the platform database, a follower and one pipeline."""

    def __init__(self, tmp_path, mode="shadow", agent=None, controller=None, **kw):
        self.tmp, self.log = tmp_path, tmp_path / "cowrie.json"
        self.log.touch()
        self.conn = connect(tmp_path / "platform.sqlite3")
        init_schema(self.conn)
        self.pipe = LivePipeline(self.conn, router_factory=lambda: make_router(check_exc=MISSING)[0],
                                 agent=agent or AdaptiveAgent(), mode=mode, controller=controller, **kw)
        self.follower = LogFollower(self.conn, self.log, on_commit=self.pipe.process)
        self.n = 0

    def send(self, *events):
        with open(self.log, "ab") as f:
            for e in events:
                f.write(line(e))
        self.follower.replay()

    def at(self):
        self.n += 1
        return f"2026-11-22T10:00:{self.n:02d}.000000Z"

    def login(self, sid=SID):
        return make_event(sid, "cowrie.login.success", ts=self.at(), username="root")

    def cmd(self, text, sid=SID):
        return make_event(sid, input=text, ts=self.at())

    def close(self, sid=SID):
        return make_event(sid, "cowrie.session.closed", ts=self.at(), duration_ms=1000)

    def rows(self, sql, *args):
        return [dict(r) for r in self.conn.execute(sql, args)]

    def decisions(self):
        return self.rows("SELECT * FROM adaptive_decisions ORDER BY rowid")
