"""Audit remediation F-08 and F-10: adapter read-back uncertainty and durable controller state."""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

from controller import RLController, StaticSessionStatus
from controller.audit import JsonlAuditSink
from controller.cowrie_http_adapter import CowrieHttpAdapter
from controller.store import SqliteControllerStore
from tests.controller_fakes import FAKE_TOKEN, FakeExtensionServer

SID = "307491d7cd54"


def now():
    return datetime.now(timezone.utc)


def req(action_id, n=1, sid=SID, at=None):
    did = f"12345678-1234-4123-8123-{n:012d}"
    return {"schema_version": "1.0", "decision_id": did, "idempotency_key": f"cdp-dec-{did}", "session_id": sid,
            "state_id": 0, "action_id": action_id, "parameters": {}, "reason_codes": [],
            "requested_at": (at or now()).strftime("%Y-%m-%dT%H:%M:%S.%fZ")}


@pytest.fixture
def server():
    s = FakeExtensionServer().start()
    s.live.add(SID)
    yield s
    s.stop()


class FlakyReadBack(CowrieHttpAdapter):
    """Fails the first ``n`` profile read-backs with a transport timeout (probe P8)."""

    def __init__(self, *a, fail_reads=1, **kw):
        super().__init__(*a, **kw)
        self.fail_reads = fail_reads

    def _call(self, method, path, body, timeout):
        if method == "GET" and path.endswith("/profile") and self.fail_reads > 0:
            self.fail_reads -= 1
            return None, None, "adapter_timeout"
        return super()._call(method, path, body, timeout)


# ---- F-08 -----------------------------------------------------------------------------------------

def test_f08_one_failed_read_back_is_retried_and_the_action_is_applied(server):
    a = FlakyReadBack(server.base_url, FAKE_TOKEN, timeout_s=2.0, fail_reads=1)
    out = a.apply_profile(SID, "SAFE_BASELINE", previous="PROFILE_A", deadline_s=5.0)
    assert (out.ok, out.code, out.observed_profile) == (True, "profile_applied", "SAFE_BASELINE")


def test_f08_unverifiable_apply_is_uncertain_and_the_controller_restores_and_agrees_with_cowrie(server):
    a = FlakyReadBack(server.base_url, FAKE_TOKEN, timeout_s=2.0, fail_reads=2)
    out = a.apply_profile(SID, "SAFE_BASELINE", previous="PROFILE_A", deadline_s=5.0)
    assert (out.ok, out.code, out.state_uncertain) == (False, "adapter_error", True)

    a2 = FlakyReadBack(server.base_url, FAKE_TOKEN, timeout_s=2.0, fail_reads=2)
    server.entries.clear()
    c = RLController(a2, session_status=StaticSessionStatus({SID: "active"}))
    r = c.submit(req(1))
    assert (r.status, r.result_code, r.rollback) == ("failed", "adapter_error", "restored")
    # the controller's belief and the extension's registry agree again (before the fix: PROFILE_A vs SAFE_BASELINE)
    assert c.profile_state(SID).active_profile == server.entries[SID] == "PROFILE_A"


def test_f08_read_back_404_means_the_session_ended(server):
    a = CowrieHttpAdapter(server.base_url, FAKE_TOKEN, timeout_s=2.0)
    orig = a._call

    def call(method, path, body, timeout):
        if method == "GET" and path.endswith("/profile"):
            server.live.discard(SID)
        return orig(method, path, body, timeout)
    a._call = call
    out = a.apply_profile(SID, "PROFILE_G", previous="PROFILE_A", deadline_s=5.0)
    assert (out.ok, out.code, out.state_uncertain) == (False, "session_not_found", False)


def test_f08_the_whole_call_respects_the_deadline(server):
    server.delay_s = 0.4
    a = FlakyReadBack(server.base_url, FAKE_TOKEN, timeout_s=2.0, fail_reads=5)
    t0 = time.monotonic()
    a.apply_profile(SID, "PROFILE_G", previous="PROFILE_A", deadline_s=0.6)
    assert time.monotonic() - t0 < 1.2


# ---- F-10 -----------------------------------------------------------------------------------------

class CountingAdapter:
    name, version, mechanism, cowrie_version = "counting", "1.0", "test", None

    def __init__(self):
        self.calls = 0
        self.instance = "inst-1"

    def supported_profiles(self):
        return frozenset({"SAFE_BASELINE", "PROFILE_A", "PROFILE_G"})

    def apply_profile(self, session_id, profile, *, previous, deadline_s, decision_id=None):
        from controller.adapter import AdapterOutcome
        self.calls += 1
        return AdapterOutcome(True, "profile_applied", "ok", observed_profile=profile, instance_id=self.instance)


def test_f10_idempotency_survives_a_controller_restart(tmp_path):
    db = tmp_path / "controller.sqlite3"
    adapter, status = CountingAdapter(), StaticSessionStatus({SID: "active"})
    r1 = RLController(adapter, session_status=status, store=SqliteControllerStore(db)).submit(req(8))
    r2 = RLController(adapter, session_status=status, store=SqliteControllerStore(db)).submit(req(8))
    assert (r1.status, r2.status) == ("applied", "applied") and r2 == r1
    assert adapter.calls == 1                                        # before the fix: 2 (probe P10)


def test_f10_profile_state_and_adapter_instance_survive_a_restart(tmp_path):
    db = tmp_path / "controller.sqlite3"
    adapter, status = CountingAdapter(), StaticSessionStatus({SID: "active"})
    RLController(adapter, session_status=status, store=SqliteControllerStore(db)).submit(req(8, 1))
    c2 = RLController(adapter, session_status=status, store=SqliteControllerStore(db))
    assert c2.profile_state(SID).active_profile == "PROFILE_G"
    assert c2.describe()["adapter_instance"] == "inst-1"
    assert c2.result("12345678-1234-4123-8123-000000000001").status == "applied"


def test_f10_decision_id_reuse_is_detected_after_a_restart(tmp_path):
    db = tmp_path / "controller.sqlite3"
    adapter, status = CountingAdapter(), StaticSessionStatus({SID: "active"})
    RLController(adapter, session_status=status, store=SqliteControllerStore(db)).submit(req(8, 1))
    again = req(2, 1)
    again["idempotency_key"] = "another-key-123"
    r = RLController(adapter, session_status=status, store=SqliteControllerStore(db)).submit(again)
    assert (r.status, r.result_code) == ("rejected", "decision_id_reused") and adapter.calls == 1


def test_f10_closed_sessions_are_evicted(tmp_path):
    db = tmp_path / "controller.sqlite3"
    status = StaticSessionStatus({SID: "active"})
    store = SqliteControllerStore(db)
    c = RLController(CountingAdapter(), session_status=status, store=store)
    c.submit(req(8, 1))
    assert SID in c._states and store.load_states()
    status.set(SID, "closed")
    c.submit(req(2, 2))
    assert SID not in c._states and store.load_states() == []
    assert c.profile_state(SID).active_profile == "PROFILE_G"            # last state still readable (bounded record)


def test_f10_in_memory_indexes_are_bounded_by_age(tmp_path):
    clock = [now()]
    status = StaticSessionStatus({f"s{i}": "active" for i in range(50)})
    c = RLController(CountingAdapter(), session_status=status, clock=lambda: clock[0])
    for i in range(50):
        c.submit(req(0, i, sid=f"s{i}", at=clock[0]))
    assert len(c._by_key) == 50
    clock[0] = clock[0] + timedelta(minutes=10)
    c.submit(req(0, 99, sid="s1", at=clock[0]))
    assert len(c._by_key) == 1                                       # entries older than the replay window pruned
    old = req(0, 3, sid="s3", at=clock[0] - timedelta(minutes=10))
    assert c.submit(old).status == "expired"                         # a pruned key can never be applied again


def test_f10_jsonl_audit_lines_are_fsynced(tmp_path, monkeypatch):
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(fd), real(fd))[1])
    sink = JsonlAuditSink(tmp_path / "a.jsonl")
    sink.append({"record": "x"})
    assert synced and json.loads((tmp_path / "a.jsonl").read_text()) == {"record": "x"}


def test_f10_store_doubles_as_a_durable_audit_sink(tmp_path):
    store = SqliteControllerStore(tmp_path / "c.sqlite3")
    c = RLController(CountingAdapter(), session_status=StaticSessionStatus({SID: "active"}), audit=store, store=store)
    c.submit(req(8, 1))
    kinds = [r["record"] for r in store.audit_records()]
    assert kinds == ["action_request", "action_result"]


def test_controller_service_contract_accepts_then_reports_the_final_result(tmp_path):
    import threading
    import time as _t
    import urllib.request
    from http.server import ThreadingHTTPServer
    from controller.service import ControllerService, make_handler
    store = SqliteControllerStore(tmp_path / "c.sqlite3")
    adapter = CountingAdapter()
    svc = ControllerService(RLController(adapter, session_status=StaticSessionStatus({SID: "active"}), audit=store,
                                         store=store), store)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(body):
        r = urllib.request.Request(base + "/api/v1/actions", data=json.dumps(body).encode(), method="POST",
                                   headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    import urllib.error
    try:
        status, body = post(req(8, 1))
        assert (status, body["status"]) == (202, "accepted")                  # accepted is not applied (D-031)
        did = body["decision_id"]
        for _ in range(100):
            with urllib.request.urlopen(f"{base}/api/v1/actions/{did}", timeout=5) as r:
                got = json.loads(r.read())
            if got["status"] != "accepted":
                break
            _t.sleep(0.02)
        assert got["status"] == "applied"
        post(req(8, 1))                                                       # a repeat: answered from the store
        _t.sleep(0.2)
        assert adapter.calls == 1 and [r["record"] for r in store.audit_records()][-1] == "duplicate_request"
        status, body = post({"decision_id": "not-a-uuid"})
        assert status == 422 and body["result_code"] == "malformed_request"
        with urllib.request.urlopen(f"{base}/api/v1/health", timeout=5) as r:
            h = json.loads(r.read())
        assert h["supported_action_ids"] == [0, 1, 2, 8] and h["durable_store"] is True
    finally:
        srv.shutdown(); svc.stop()
