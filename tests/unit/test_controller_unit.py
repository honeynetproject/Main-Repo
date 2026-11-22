"""Phase 13 unit tests: the RL Controller on its own, with a controlled fake adapter (no Cowrie).

Specification section 5 (unit list). Nothing here is evidence that a profile changes Cowrie."""
import json
import re
import threading
import uuid
from datetime import timedelta
from pathlib import Path

import pytest

import controller as C
from ai_core.rl.actions import PROFILES, REGISTRY, SAFE_BASELINE
from ai_core.rl.controller_port import ActionRequest
from ai_core.rl import intent_reward as IR
from controller.adapter import AdapterOutcome
from controller.core import (CODE_ADAPTER_ERROR, CODE_ADAPTER_TIMEOUT, CODE_ADAPTER_UNAVAILABLE,
                             CODE_ADAPTER_VERIFICATION_MISMATCH, PROFILE_SOURCE_APPLIED, PROFILE_SOURCE_ASSUMED,
                             ROLLBACK_FAILED, ROLLBACK_RESTORED)
from controller.profiles import ACTION_TO_PROFILE, PROFILE_TO_ACTION, SAFE_BASELINE_ACTION
from tests.controller_fakes import FIXED_NOW, FIXED_NOW_ISO, FakeCowrieAdapter, fixed_clock

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "phase0_contracts/schemas/action-result.schema.json").read_text())
PROFILE_ACTIONS = tuple(sorted(ACTION_TO_PROFILE))          # 1..8
SID = "307491d7cd54"


def new_request(action_id=2, session_id=SID, requested_at=FIXED_NOW_ISO, decision_id=None, key=None, **kw):
    did = decision_id or str(uuid.uuid4())
    return ActionRequest(decision_id=did, idempotency_key=key or ("cdp-dec-" + did), session_id=session_id,
                         state_id=kw.pop("state_id", 5), action_id=action_id, requested_at=requested_at,
                         reason_codes=kw.pop("reason_codes", ("selection_exploit",)), **kw)


def make(adapter=None, statuses=None, **kw):
    adapter = FakeCowrieAdapter() if adapter is None else adapter
    status = C.StaticSessionStatus({SID: "active", "other": "active"} if statuses is None else statuses)
    ctrl = C.RLController(adapter, session_status=status, clock=kw.pop("clock", fixed_clock), **kw)
    return ctrl, adapter, status


# ---- allowlist and resolution --------------------------------------------------------------------

def test_final_statuses_are_exactly_the_phase12_outcomes():
    assert C.FINAL_STATUSES == IR.OUTCOMES == ("applied", "rejected", "failed", "expired")


def test_allowlist_is_derived_from_the_registry_not_restated():
    assert dict(ACTION_TO_PROFILE) == {a.action_id: a.target_profile for a in REGISTRY if a.target_profile}
    assert set(ACTION_TO_PROFILE) == set(range(1, 9)) and set(ACTION_TO_PROFILE.values()) == set(PROFILES)
    assert PROFILE_TO_ACTION[SAFE_BASELINE] == SAFE_BASELINE_ACTION == 1 and PROFILE_TO_ACTION["PROFILE_A"] == 2
    ctrl, _, _ = make()
    assert [b.action_id for b in ctrl.allowlist] == list(range(1, 9))
    for b in ctrl.allowlist:
        spec = REGISTRY.get(b.action_id)
        assert (b.action_code, b.profile, b.meaning) == (spec.code, spec.target_profile, spec.description)
        assert b.support == C.SUPPORT_VERIFIED and b.adapter == "cowrie-fake"


@pytest.mark.parametrize("action_id", range(9))
def test_all_nine_action_ids_resolve_and_keep_their_meaning(action_id):
    ctrl, adapter, _ = make()
    r = ctrl.submit(new_request(action_id))
    spec = REGISTRY.get(action_id)
    assert (r.action_id, r.action_code, r.requested_profile) == (action_id, spec.code, spec.target_profile)
    assert r.status == "applied" and r.request_status == "accepted"
    if action_id == 0:
        assert r.result_code == "no_op" and not r.adapter_invoked and not r.profile_applied and adapter.calls == []
        assert r.active_profile == r.previous_profile == "PROFILE_A"
    else:
        assert r.result_code in ("profile_applied", "profile_already_active") and r.adapter_invoked and r.profile_applied
        assert r.active_profile == ACTION_TO_PROFILE[action_id] == adapter.calls[-1][1]
        assert r.profile_changed == (ACTION_TO_PROFILE[action_id] != "PROFILE_A")


@pytest.mark.parametrize("bad", [9, -1, 100, "1", True, False, 1.0, None])
def test_unknown_action_ids_are_rejected_without_touching_the_adapter(bad):
    ctrl, adapter, _ = make()
    fields = new_request(2).to_dict()
    fields["action_id"] = bad
    r = ctrl.submit(fields)
    assert (r.status, r.request_status, r.result_code) == ("rejected", "rejected", "malformed_request")
    assert r.action_id is None and r.active_profile is None and not r.adapter_invoked and adapter.calls == []
    assert ctrl.profile_state(SID).active_profile == "PROFILE_A" and ctrl.result(fields["decision_id"]) is None


@pytest.mark.parametrize("mutate", [
    lambda f: f.update(decision_id="not-a-uuid"),
    lambda f: f.update(parameters={"command": "uname -a"}),
    lambda f: f.update(parameters={"delay_ms": 10}),
    lambda f: f.update(reason_codes=["uname -a; cat /etc/passwd"]),
    lambda f: f.update(reason_codes=["x"] * 33),
    lambda f: f.update(session_id="bad session id with spaces"),
    lambda f: f.update(idempotency_key="short"),
    lambda f: f.update(extra_field=1),
    lambda f: f.update(requested_at="2026-11-16T10:00:00"),
    lambda f: f.update(state_id=144),
    lambda f: f.pop("session_id"),
    lambda f: f.update(schema_version="3.0"),         # Phase 15 v2 (D-283): 2.0 is now a valid version
    lambda f: f.update(schema_version="2.0", state_id=540),
])
def test_malformed_requests_are_rejected_and_never_logged_verbatim(mutate):
    ctrl, adapter, _ = make()
    fields = new_request(3).to_dict()
    mutate(fields)
    r = ctrl.submit(fields)
    assert r.status == "rejected" and r.result_code == "malformed_request" and adapter.calls == []
    text = json.dumps(ctrl.audit.records)
    assert "uname" not in text and "passwd" not in text and "with spaces" not in text
    assert ctrl.profile_state(SID).active_profile == "PROFILE_A"


def test_non_request_inputs_are_rejected_not_raised():
    ctrl, _, _ = make()
    for bad in (None, 42, "action 3", ["x"], object()):
        r = ctrl.submit(bad)
        assert r.status == "rejected" and r.result_code == "malformed_request" and r.decision_id is None


# ---- No-op, safe baseline, profile A -----------------------------------------------------------

def test_noop_preserves_the_active_profile_and_never_calls_the_adapter():
    ctrl, adapter, _ = make()
    r0 = ctrl.submit(new_request(0))
    assert r0.active_profile == "PROFILE_A" and adapter.calls == []
    assert ctrl.profile_state(SID).source == PROFILE_SOURCE_ASSUMED
    ctrl.submit(new_request(3))                                  # PROFILE_B
    r = ctrl.submit(new_request(0))
    assert r.status == "applied" and r.result_code == "no_op" and r.active_profile == r.previous_profile == "PROFILE_B"
    assert not r.profile_applied and not r.profile_changed and len(adapter.calls) == 1


def test_return_to_safe_selects_the_defined_safe_baseline_and_is_distinct():
    ctrl, adapter, _ = make()
    ctrl.submit(new_request(3))
    r1 = ctrl.submit(new_request(1))
    assert r1.requested_profile == r1.active_profile == SAFE_BASELINE == adapter.calls[-1][1]
    assert r1.status == "applied" and r1.profile_changed
    r2 = ctrl.submit(new_request(2))
    r0 = ctrl.submit(new_request(0))
    assert r2.active_profile == "PROFILE_A" != SAFE_BASELINE and r0.active_profile == "PROFILE_A"
    assert {r1.result_code, r2.result_code, r0.result_code} == {"profile_applied", "no_op"}
    assert r1.adapter_invoked and r2.adapter_invoked and not r0.adapter_invoked


@pytest.mark.parametrize("action_id", PROFILE_ACTIONS)
def test_each_profile_action_maps_only_to_its_approved_profile(action_id):
    ctrl, adapter, _ = make()
    r = ctrl.submit(new_request(action_id))
    expected = REGISTRY.get(action_id).target_profile
    assert r.requested_profile == expected == r.active_profile and adapter.calls == [(SID, expected, "PROFILE_A", 5.0)]
    assert ctrl.profile_state(SID).active_profile == expected and ctrl.profile_state("other").active_profile == "PROFILE_A"


def test_reapplying_the_active_profile_is_idempotent():
    ctrl, adapter, _ = make()
    a = ctrl.submit(new_request(4))
    b = ctrl.submit(new_request(4))
    assert a.result_code == "profile_applied" and a.profile_changed
    assert b.status == "applied" and b.result_code == "profile_already_active" and not b.profile_changed and b.profile_applied
    assert b.previous_profile == b.active_profile == "PROFILE_C" and adapter.state[SID] == "PROFILE_C"
    assert ctrl.profile_state(SID).applied_count == 2 and ctrl.profile_state(SID).last_valid_profile == "PROFILE_C"


# ---- profile definitions and adapter failures --------------------------------------------------

def test_invalid_profile_definitions_are_rejected():
    with pytest.raises(C.InvalidProfileError):
        C.validate_profile("PROFILE_X")
    with pytest.raises(C.InvalidProfileError):
        C.validate_profile(None)
    with pytest.raises(C.ControllerConfigError, match="invalid profile"):
        make(FakeCowrieAdapter(supported=("PROFILE_A", "PROFILE_X")))
    with pytest.raises(C.ControllerConfigError):
        make(initial_profile="PROFILE_Z")
    with pytest.raises(ValueError):
        AdapterOutcome(True, "ok", observed_profile="PROFILE_X")
    with pytest.raises(ValueError):
        AdapterOutcome(True, "ok", state_uncertain=True)
    with pytest.raises(ValueError):
        AdapterOutcome(False, "bad code with spaces")
    with pytest.raises(C.InvalidProfileError):
        C.bindings(["nope"], "x", "y")


@pytest.mark.parametrize("behaviour,code", [
    (AdapterOutcome(False, CODE_ADAPTER_UNAVAILABLE, "down"), CODE_ADAPTER_UNAVAILABLE),
    (AdapterOutcome(False, CODE_ADAPTER_TIMEOUT), CODE_ADAPTER_TIMEOUT),
    (AdapterOutcome(False, "unknown_adapter_code"), CODE_ADAPTER_ERROR),
    (RuntimeError("boom"), CODE_ADAPTER_ERROR),
    (lambda s, p, prev: "not an outcome", CODE_ADAPTER_ERROR),
    (lambda s, p, prev: AdapterOutcome(True, "profile_applied", observed_profile="PROFILE_A"),
     CODE_ADAPTER_VERIFICATION_MISMATCH),
])
def test_adapter_errors_produce_failed_not_applied(behaviour, code):
    ctrl, adapter, _ = make(FakeCowrieAdapter(behaviour=behaviour))
    r = ctrl.submit(new_request(5))
    assert (r.request_status, r.status, r.result_code) == ("accepted", "failed", code)
    assert r.adapter_invoked and not r.profile_applied and not r.profile_changed
    assert r.active_profile == r.previous_profile == "PROFILE_A" and ctrl.profile_state(SID).active_profile == "PROFILE_A"


def test_rejected_and_failed_outcomes_do_not_update_the_active_profile():
    adapter = FakeCowrieAdapter(supported=("PROFILE_B", "SAFE_BASELINE", "PROFILE_C"))
    ctrl, _, _ = make(adapter)
    assert ctrl.submit(new_request(3)).active_profile == "PROFILE_B"
    adapter.fail_next = AdapterOutcome(False, CODE_ADAPTER_ERROR, "transient")
    failed = ctrl.submit(new_request(4))
    rejected = ctrl.submit(new_request(5))                       # PROFILE_D: no verified binding
    assert failed.status == "failed" and failed.active_profile == "PROFILE_B"
    assert rejected.status == "rejected" and rejected.result_code == "profile_unsupported"
    assert rejected.active_profile == "PROFILE_B" and not rejected.adapter_invoked
    assert ctrl.profile_state(SID).active_profile == "PROFILE_B" and adapter.state[SID] == "PROFILE_B"
    assert [b.support for b in ctrl.allowlist] == ["verified", "unverified", "verified", "verified",
                                                   "unverified", "unverified", "unverified", "unverified"]


# ---- duplicates, stale and closed sessions ------------------------------------------------------

def test_duplicate_requests_do_not_apply_the_same_transition_twice():
    ctrl, adapter, _ = make()
    req = new_request(3)
    first = ctrl.submit(req)
    again = ctrl.submit(req)
    assert again is first and len(adapter.calls) == 1 and len(ctrl.results) == 1
    kinds = [rec["record"] for rec in ctrl.audit.records]
    assert kinds == ["action_request", "action_result", "duplicate_request"]
    assert ctrl.audit.records[-1]["original_decision_id"] == req.decision_id
    reused = ctrl.submit(new_request(3, decision_id=req.decision_id, key="another-key-0001"))
    assert reused.status == "rejected" and reused.result_code == "decision_id_reused" and len(adapter.calls) == 1


def test_concurrent_duplicates_apply_once():
    ctrl, adapter, _ = make()
    req = new_request(6)
    results = []
    threads = [threading.Thread(target=lambda: results.append(ctrl.submit(req))) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(adapter.calls) == 1 and all(r is results[0] for r in results) and results[0].status == "applied"


@pytest.mark.parametrize("requested_at,status,code", [
    ((FIXED_NOW - timedelta(seconds=61)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "expired", "request_expired"),
    ((FIXED_NOW - timedelta(seconds=59)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "applied", "profile_applied"),
    ((FIXED_NOW + timedelta(seconds=6)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "rejected", "request_timestamp_invalid"),
    ((FIXED_NOW + timedelta(seconds=4)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "applied", "profile_applied"),
    ("2026-11-16T12:59:30.000000+03:00", "applied", "profile_applied"),      # same instant in another zone
])
def test_stale_or_future_requests(requested_at, status, code):
    ctrl, adapter, _ = make()
    r = ctrl.submit(new_request(3, requested_at=requested_at))
    assert (r.status, r.result_code) == (status, code)
    assert r.adapter_invoked == (status == "applied") and (ctrl.profile_state(SID).active_profile == "PROFILE_B") == (status == "applied")


class _Broken:
    def status(self, session_id):
        raise RuntimeError("db down")


@pytest.mark.parametrize("statuses,status,code", [
    ({SID: "closed"}, "expired", "session_closed"),
    ({}, "rejected", "session_unknown"),
    # Re-audit R-06 (D-187): "contained" gained a meaning (Safety Guard containment) and its own code; the
    # fail-closed check for an unexpected status value keeps its own case.
    ({SID: "contained"}, "rejected", "session_contained"),
    ({SID: "suspended"}, "rejected", "session_status_invalid"),
    ({SID: ""}, "rejected", "session_status_invalid"),
    (None, "rejected", "session_status_unavailable"),
])
@pytest.mark.parametrize("action_id", [0, 1, 3])
def test_closed_unknown_or_unavailable_sessions_fail_closed(statuses, status, code, action_id):
    adapter = FakeCowrieAdapter()
    source = _Broken() if statuses is None else C.StaticSessionStatus(statuses)
    ctrl = C.RLController(adapter, session_status=source, clock=fixed_clock)
    r = ctrl.submit(new_request(action_id))
    assert (r.status, r.result_code, r.request_status) == (status, code, status)
    assert not r.adapter_invoked and adapter.calls == [] and r.active_profile == "PROFILE_A"
    assert ctrl.profile_state(SID).active_profile == "PROFILE_A" and ctrl.profile_state(SID).source == PROFILE_SOURCE_ASSUMED


def test_a_session_that_closes_later_expires_new_requests_but_keeps_its_record():
    ctrl, adapter, status = make()
    assert ctrl.submit(new_request(3)).status == "applied"
    status.set(SID, "closed")
    r = ctrl.submit(new_request(1))
    assert r.status == "expired" and r.result_code == "session_closed" and r.active_profile == "PROFILE_B"
    assert ctrl.profile_state(SID).active_profile == "PROFILE_B" and len(adapter.calls) == 1


# ---- rollback and fail-closed state -------------------------------------------------------------

def test_partial_failure_restores_the_last_valid_profile():
    adapter = FakeCowrieAdapter()
    ctrl, _, _ = make(adapter)
    ctrl.submit(new_request(3))
    adapter.fail_next = AdapterOutcome(False, CODE_ADAPTER_ERROR, "half applied", state_uncertain=True)
    r = ctrl.submit(new_request(7))
    assert r.status == "failed" and r.rollback == ROLLBACK_RESTORED and r.active_profile == "PROFILE_B"
    assert [c[1] for c in adapter.calls] == ["PROFILE_B", "PROFILE_F", "PROFILE_B"] and adapter.state[SID] == "PROFILE_B"
    st = ctrl.profile_state(SID)
    assert not st.uncertain and st.active_profile == st.last_valid_profile == "PROFILE_B"
    assert ctrl.submit(new_request(5)).status == "applied"


def test_failed_restore_fails_closed_until_the_safe_baseline_is_applied():
    adapter = FakeCowrieAdapter()
    ctrl, _, _ = make(adapter)
    ctrl.submit(new_request(3))
    adapter.behaviour = AdapterOutcome(False, CODE_ADAPTER_ERROR, "down", state_uncertain=True)
    r = ctrl.submit(new_request(7))
    assert r.status == "failed" and r.rollback == ROLLBACK_FAILED and r.active_profile == "PROFILE_B"
    assert ctrl.profile_state(SID).uncertain
    adapter.behaviour = None
    blocked = ctrl.submit(new_request(5))
    assert blocked.status == "rejected" and blocked.result_code == "profile_state_uncertain" and not blocked.adapter_invoked
    noop = ctrl.submit(new_request(0))
    assert noop.status == "applied" and noop.active_profile == "PROFILE_B"
    safe = ctrl.submit(new_request(1))
    assert safe.status == "applied" and safe.active_profile == SAFE_BASELINE and not ctrl.profile_state(SID).uncertain
    assert ctrl.submit(new_request(5)).status == "applied"


def test_rollback_after_an_adapter_exception():
    adapter = FakeCowrieAdapter()
    ctrl, _, _ = make(adapter)
    adapter.fail_next = RuntimeError("crash")
    r = ctrl.submit(new_request(8))
    assert r.status == "failed" and r.result_code == CODE_ADAPTER_ERROR and r.rollback == ROLLBACK_RESTORED
    assert r.active_profile == "PROFILE_A" and [c[1] for c in adapter.calls] == ["PROFILE_G", "PROFILE_A"]


# ---- production adapter -------------------------------------------------------------------------

def test_production_adapter_applies_noop_and_rejects_every_profile_action_as_unsupported():
    ctrl, _, _ = make(C.UnverifiedCowrieAdapter())
    assert ctrl.supported_profiles == frozenset() and all(b.support == "unverified" for b in ctrl.allowlist)
    for action_id in PROFILE_ACTIONS:
        r = ctrl.submit(new_request(action_id))
        assert (r.status, r.result_code, r.adapter_invoked, r.profile_applied) == ("rejected", "profile_unsupported", False, False)
        assert r.active_profile == "PROFILE_A"
    r = ctrl.submit(new_request(0))
    assert r.status == "applied" and r.result_code == "no_op"
    assert ctrl.profile_state(SID).source == PROFILE_SOURCE_ASSUMED and ctrl.describe()["adapter"]["mechanism"] == "none"
    out = C.UnverifiedCowrieAdapter().apply_profile(SID, "PROFILE_B", previous="PROFILE_A", deadline_s=1.0)
    assert not out.ok and out.code == CODE_ADAPTER_UNAVAILABLE


def test_default_controller_uses_the_unverified_adapter():
    ctrl = C.RLController(session_status=C.StaticSessionStatus({SID: "active"}), clock=fixed_clock)
    assert ctrl.adapter.name == "cowrie-unverified" and ctrl.submit(new_request(2)).status == "rejected"


# ---- records, audit, schema ---------------------------------------------------------------------

def results_of_every_kind():
    adapter = FakeCowrieAdapter()
    ctrl, _, status = make(adapter, statuses={SID: "active", "closed1": "closed"})
    out = [ctrl.submit(new_request(0)), ctrl.submit(new_request(3)), ctrl.submit(new_request(3)),
           ctrl.submit(new_request(1, session_id="closed1")), ctrl.submit(new_request(2, session_id="nosuch")),
           ctrl.submit(new_request(4, requested_at="2020-01-01T00:00:00.000000Z"))]
    adapter.fail_next = AdapterOutcome(False, CODE_ADAPTER_TIMEOUT, "slow", state_uncertain=True)
    out.append(ctrl.submit(new_request(5)))
    out.append(ctrl.submit({"action_id": 3}))
    fields = new_request(6).to_dict()
    fields["reason_codes"] = ["rm -rf /"]
    out.append(ctrl.submit(fields))
    return ctrl, out


def test_results_match_the_schema_structure_and_audit_is_sanitized():
    ctrl, results = results_of_every_kind()
    assert {r.status for r in results} == set(C.FINAL_STATUSES)
    for r in results:
        d = r.to_dict()
        assert set(d) == set(SCHEMA["required"]) == set(SCHEMA["properties"])
        assert d["status"] in SCHEMA["properties"]["status"]["enum"]
        assert d["request_status"] in SCHEMA["properties"]["request_status"]["enum"]
        assert re.match(SCHEMA["properties"]["result_code"]["pattern"], d["result_code"])
        assert d["result_code"] in C.RESULT_CODES
    kinds = {rec["record"] for rec in ctrl.audit.records}
    assert kinds == {"action_request", "action_result"}
    text = json.dumps(ctrl.audit.records)
    assert "rm -rf" not in text and "uname" not in text
    for rec in ctrl.audit.records:
        if rec["record"] == "action_request":
            assert set(rec) == {"record", "controller_version", "received_at", "episode_id", "request"}
            assert rec["request"]["parameters"] == {} and all(C.audit.safe_code(x) for x in rec["request"]["reason_codes"])
        else:
            assert set(rec) == {"record", "result"} and set(rec["result"]) == set(SCHEMA["required"])
    requests = [rec for rec in ctrl.audit.records if rec["record"] == "action_request"]
    finals = [rec for rec in ctrl.audit.records if rec["record"] == "action_result"]
    assert len(finals) == len(results) and len(requests) == len(results) - 2      # the two malformed ones are not stored as requests


def test_jsonl_audit_sink_writes_canonical_ascii_lines(tmp_path):
    path = tmp_path / "state" / "controller" / "actions.jsonl"
    ctrl, _, _ = make(audit=C.JsonlAuditSink(path))
    ctrl.submit(new_request(3))
    ctrl.submit(new_request(0, reason_codes=("sel_exploit", "é-not-ascii-is-rejected")))
    lines = path.read_bytes().split(b"\n")
    assert lines[-1] == b"" and len(lines) == 4          # request, result, result (malformed), trailing newline
    for line in lines[:-1]:
        rec = json.loads(line)
        assert line.decode("ascii") and rec["record"] in ("action_request", "action_result")
        assert line + b"\n" == C.audit.encode_record(rec).encode("ascii")
    assert C.default_audit_path({"STATE_DIR": "/x"}) == Path("/x/controller/controller_actions.jsonl")


def test_result_record_invariants_are_enforced():
    base = results_of_every_kind()[1][1].to_dict()
    with pytest.raises(ValueError):
        C.ActionResult(**dict(base, request_status="rejected"))             # applied needs accepted
    with pytest.raises(ValueError):
        C.ActionResult(**dict(base, status="rejected", profile_applied=True))
    with pytest.raises(ValueError):
        C.ActionResult(**dict(base, result_code="made_up"))
    with pytest.raises(ValueError):
        C.ActionResult(**dict(base, status="requested"))


@pytest.mark.parametrize("episode_id,expected", [("ep-1", "ep-1"), ("bad id", None), (None, None)])
def test_episode_id_is_recorded_only_when_it_is_a_safe_code(episode_id, expected):
    ctrl, _, _ = make()
    assert ctrl.submit(new_request(0), episode_id=episode_id).episode_id == expected


def test_profile_state_tracks_source_and_counts_separately_from_the_q_table():
    ctrl, _, _ = make()
    assert ctrl.profile_state(SID).to_dict() == {"session_id": SID, "active_profile": "PROFILE_A",
                                                 "last_valid_profile": "PROFILE_A", "source": PROFILE_SOURCE_ASSUMED,
                                                 "uncertain": False, "applied_count": 0, "last_decision_id": None,
                                                 "updated_at": None, "adapter_instance": None, "closed_at_adapter": False}
    r = ctrl.submit(new_request(3))
    st = ctrl.profile_state(SID)
    assert st.source == PROFILE_SOURCE_APPLIED and st.applied_count == 1 and st.last_decision_id == r.decision_id
    assert st.updated_at == FIXED_NOW_ISO


# ---- JSON Schema conformance (.venv-ml) ---------------------------------------------------------

def test_results_are_schema_valid():
    js = pytest.importorskip("jsonschema", reason="jsonschema not installed in this environment")
    js.Draft202012Validator.check_schema(SCHEMA)
    v = js.Draft202012Validator(SCHEMA, format_checker=js.Draft202012Validator.FORMAT_CHECKER)
    for r in results_of_every_kind()[1]:
        v.validate(r.to_dict())


# ---- safety boundary ------------------------------------------------------------------------------

def test_no_action_can_invoke_containment_or_command_execution():
    banned = re.compile(r"\b(subprocess|os\.system|os\.popen|pty|socket|docker|iptables|nft|ufw)\b")
    forbidden = re.compile(r"block|terminat|disconnect|kill|contain|firewall", re.I)
    files = list((ROOT / "controller").glob("*.py")) + list((ROOT / "cowrie" / "extension").glob("*.py"))
    assert len(files) >= 10
    for p in files:
        code = "\n".join(l for l in p.read_text().splitlines() if not l.lstrip().startswith(("#", '"""')))
        words = set(banned.findall(code))
        if p.name.endswith("_trial.py"):
            # D-241 (Phase 13 v2): the image-build trial suite must instrument socket.socket to prove that no
            # deception profile ever calls it (PHASE13_V2_SPECIFICATION.md section 6), so only that word is allowed,
            # only in trial modules. Production modules stay fully scanned and must also import no network module
            # (tests/unit/test_phase13v2_scans.py).
            words -= {"socket"}
        assert not words, (p, words)
        defs = re.findall(r"^\s*def\s+([a-zA-Z_]\w*)", p.read_text(), re.M)
        # D-175 (2026-11-19): the extension gains exactly one approved containment operation, the Safety Guard's
        # per-session close (guard token only; the controller's token is refused). The controller stays clean.
        allowed = {"_handle_guard_disconnect"} if p.name == "cdpcontrol_http.py" else set()
        if p.name.endswith("_trial.py"):                     # test method names describe checks, not capabilities
            allowed |= {d for d in defs if d.startswith("test_")}
        assert not [d for d in defs if forbidden.search(d) and d not in allowed], p
    assert not [n for n in dir(C.RLController) if forbidden.search(n)]
    import inspect
    sig = inspect.signature(C.CowrieAdapter.apply_profile)
    assert list(sig.parameters) == ["self", "session_id", "profile", "previous", "deadline_s", "decision_id"]
    ctrl, adapter, _ = make()
    r = ctrl.submit(dict(new_request(8).to_dict(), parameters={"template": "id; uname -a"}))
    assert r.status == "rejected" and adapter.calls == []


def test_controller_configuration_is_validated():
    class NoName:
        version = "1"; mechanism = "none"
        def supported_profiles(self): return frozenset()
        def apply_profile(self, *a, **k): return AdapterOutcome(False, "adapter_unavailable")
    with pytest.raises(C.ControllerConfigError):
        C.RLController(NoName(), session_status=C.StaticSessionStatus())
    with pytest.raises(C.ControllerConfigError):
        C.RLController(FakeCowrieAdapter(), session_status=object())
    for kw in (dict(max_request_age_s=0), dict(clock_skew_s=-1), dict(adapter_deadline_s=True), dict(max_request_age_s="60")):
        with pytest.raises(C.ControllerConfigError):
            C.RLController(FakeCowrieAdapter(), session_status=C.StaticSessionStatus(), **kw)


# ---- session status from the Phase 7 database ----------------------------------------------------

def test_sqlite_session_status_reads_the_phase7_table_read_only(conn, tmp_path):
    from tests.conftest import ingest_dicts, make_event
    ingest_dicts(conn, [make_event("open1", "cowrie.session.connect"), make_event("open1"),
                        make_event("done1", "cowrie.session.connect"), make_event("done1"),
                        make_event("done1", "cowrie.session.closed")])
    path = tmp_path / "t.sqlite3"
    src = C.SQLiteSessionStatus(path)
    assert (src.status("open1"), src.status("done1"), src.status("nosuch"), src.status("")) == ("active", "closed", None, None)
    with pytest.raises(C.SessionStatusError):
        C.SQLiteSessionStatus(tmp_path / "missing.sqlite3").status("open1")
    ctrl = C.RLController(FakeCowrieAdapter(), session_status=src, clock=fixed_clock)
    assert ctrl.submit(new_request(3, session_id="open1")).status == "applied"
    assert ctrl.submit(new_request(3, session_id="done1")).result_code == "session_closed"


# ---- reward bridge --------------------------------------------------------------------------------

def test_reward_bridge_is_a_checked_identity_with_the_phase12_vocabulary():
    _, results = results_of_every_kind()
    assert any(r.result_code == "session_closed" for r in results)
    for r in results:
        if r.result_code in ("session_closed", "session_not_found"):
            assert C.reward_outcome(r) is None                              # D-131: closing-snapshot decision
        elif r.action_id == 0 and r.status != "applied":
            with pytest.raises(C.OutcomeNotRepresentable):
                C.reward_outcome(r)
        elif r.decision_id is None:
            assert C.reward_outcome(r) == "rejected"
        else:
            assert C.reward_outcome(r) == r.status in IR.OUTCOMES
        assert C.reward_outcome(r, closing_decision=True) is None
    with pytest.raises(TypeError):
        C.reward_outcome({"status": "applied"})


def test_d131_closed_session_results_are_closing_decisions_but_old_requests_still_expire():
    ctrl, _, _ = make(statuses={SID: "closed"})
    closed_noop = ctrl.submit(new_request(0))
    closed_profile = ctrl.submit(new_request(3))
    assert closed_noop.result_code == closed_profile.result_code == "session_closed"
    assert C.reward_outcome(closed_noop) is None and C.reward_outcome(closed_profile) is None
    ctrl, _, _ = make()
    old = ctrl.submit(new_request(0, requested_at="2020-01-01T00:00:00.000000Z"))
    assert old.result_code == "request_expired"
    with pytest.raises(C.OutcomeNotRepresentable, match="D-122"):
        C.reward_outcome(old)                                                # a late No-op has no representation
    old_profile = ctrl.submit(new_request(4, requested_at="2020-01-01T00:00:00.000000Z"))
    assert C.reward_outcome(old_profile) == "expired"                        # P_action applies


# ---- restart and stale state (design v3 section 2.6; R1-R6) ------------------------------------------

def test_r1_adapter_restart_resets_states_and_expires_the_dead_session():
    adapter = FakeCowrieAdapter(instance_id="i1", report_previous=True)
    ctrl, _, _ = make(adapter, statuses={SID: "active", "other": "active"})
    assert ctrl.submit(new_request(8)).active_profile == "PROFILE_G"
    assert ctrl.submit(new_request(3, session_id="other")).active_profile == "PROFILE_B"
    assert ctrl.describe()["adapter_instance"] == "i1" and ctrl.profile_state(SID).adapter_instance == "i1"
    adapter.restart("i2")
    adapter.fail_next = AdapterOutcome(False, "session_not_found", "gone")
    r = ctrl.submit(new_request(1))
    assert (r.request_status, r.status, r.result_code) == ("accepted", "expired", "session_not_found")
    assert not r.profile_applied and "adapter_instance_changed=i2" in r.result_message
    assert ctrl.describe()["adapter_instance"] == "i2"
    for sid in (SID, "other"):
        st = ctrl.profile_state(sid)
        assert st.active_profile == st.last_valid_profile == "PROFILE_A" and st.source == "reset_after_adapter_restart"
    assert ctrl.profile_state(SID).closed_at_adapter and not ctrl.profile_state("other").closed_at_adapter
    kinds = [rec["record"] for rec in ctrl.audit.records]
    assert "adapter_instance_changed" in kinds
    rec = next(rec for rec in ctrl.audit.records if rec["record"] == "adapter_instance_changed")
    assert (rec["previous"], rec["current"], rec["reset_sessions"]) == ("i1", "i2", 2)
    assert C.reward_outcome(r) is None


def test_r2_new_sessions_after_a_restart_apply_normally():
    adapter = FakeCowrieAdapter(instance_id="i1")
    ctrl, _, status = make(adapter)
    ctrl.submit(new_request(8))
    adapter.restart("i2")
    status.set("fresh", "active")
    r = ctrl.submit(new_request(3, session_id="fresh"))
    assert r.status == "applied" and ctrl.profile_state("fresh").adapter_instance == "i2"
    assert ctrl.profile_state("fresh").source == "applied" and ctrl.profile_state(SID).source == "reset_after_adapter_restart"


def test_r3_observed_previous_corrects_the_controller_belief():
    adapter = FakeCowrieAdapter(report_previous=True)
    ctrl, _, _ = make(adapter)
    ctrl.submit(new_request(3))                      # controller: B; fake: B
    adapter.state[SID] = "PROFILE_C"                 # drift outside the controller's view
    r = ctrl.submit(new_request(8))
    assert r.status == "applied" and r.previous_profile == "PROFILE_C" and "observed_previous=PROFILE_C" in r.result_message
    assert r.active_profile == "PROFILE_G" and r.profile_changed
    ctrl2, adapter2, _ = make(FakeCowrieAdapter(report_previous=True))
    adapter2.state[SID] = "PROFILE_D"                # a controller that restarted with assumed_initial state
    r2 = ctrl2.submit(new_request(5))                # requests D, which the backend already holds
    assert r2.status == "applied" and r2.result_code == "profile_already_active" and r2.previous_profile == "PROFILE_D"
    assert not r2.profile_changed


def test_r5_sessions_the_backend_reported_gone_expire_without_further_calls():
    adapter = FakeCowrieAdapter(instance_id="i1")
    ctrl, _, _ = make(adapter)
    adapter.fail_next = AdapterOutcome(False, "session_not_found")
    first = ctrl.submit(new_request(3))
    calls = len(adapter.calls)
    later_noop = ctrl.submit(new_request(0))
    later_profile = ctrl.submit(new_request(8))
    assert first.result_code == later_noop.result_code == later_profile.result_code == "session_not_found"
    assert later_noop.status == later_profile.status == "expired" and len(adapter.calls) == calls
    assert C.reward_outcome(later_noop) is None and C.reward_outcome(later_profile) is None


def test_unverified_and_first_pass_fakes_carry_no_instance_and_keep_their_behaviour():
    ctrl, adapter, _ = make()
    r = ctrl.submit(new_request(3))
    assert r.status == "applied" and ctrl.describe()["adapter_instance"] is None and adapter.decision_ids == [r.decision_id]
    assert ctrl.profile_state(SID).adapter_instance is None


def test_request_schema_2_0_carries_an_adaptive_state_id():
    """Phase 15 v2 (D-283): the live loop's requests use cdp-adaptive-state-v1 state IDs (0..539); the controller only
    validates and records them. v1.0 keeps its 0..143 range."""
    ctrl, adapter, _ = make()
    fields = new_request(3).to_dict()
    fields.update(schema_version="2.0", state_id=539)
    assert ctrl.submit(fields).status == "applied"
    v1 = new_request(3).to_dict()
    v1.update(state_id=539)
    r = ctrl.submit(v1)
    assert (r.status, r.result_code) == ("rejected", "malformed_request")


# ---- D-133: the OpenAPI and the JSON schema describe the same final record ---------------------------

def test_openapi_action_result_component_equals_the_json_schema():
    yaml = pytest.importorskip("yaml", reason="PyYAML not installed in this environment")
    api = yaml.safe_load((ROOT / "phase0_contracts/contracts/openapi.yaml").read_text())
    comp = api["components"]["schemas"]
    assert comp["ActionResult"]["properties"] == SCHEMA["properties"]
    assert comp["ActionResult"]["required"] == SCHEMA["required"] and comp["ActionResult"]["additionalProperties"] is False
    pending = comp["ActionStatus"]
    assert pending["properties"]["status"] == {"type": "string", "const": "accepted"}
    assert set(pending["properties"]) == {"decision_id", "status", "result_code", "result_message", "completed_at"}
    assert set(pending["properties"]) <= set(SCHEMA["properties"])                 # the five shared fields
    resp = api["paths"]["/api/v1/actions/{decision_id}"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert [r["$ref"].rsplit("/", 1)[1] for r in resp["oneOf"]] == ["ActionStatus", "ActionResult"]
    assert resp["discriminator"]["mapping"]["accepted"].endswith("ActionStatus")
    assert {resp["discriminator"]["mapping"][s].rsplit("/", 1)[1] for s in C.FINAL_STATUSES} == {"ActionResult"}
    ext = api["paths"]["/internal/v1/sessions/{session_id}/actions"]["post"]
    assert ext["servers"][0]["url"] == "http://cowrie:2224"
    assert ext["requestBody"]["content"]["application/json"]["schema"]["properties"]["profile"]["enum"] == \
        ["SAFE_BASELINE", "PROFILE_A", "PROFILE_G"]
    assert "2223" not in (ROOT / "phase0_contracts/contracts/openapi.yaml").read_text()


def test_the_allowlist_follows_the_adapters_current_answer():
    adapter = FakeCowrieAdapter(supported=("PROFILE_G",))
    ctrl, _, _ = make(adapter)
    assert ctrl.submit(new_request(8)).status == "applied"
    adapter._supported = frozenset()                         # e.g. the extension reports hook_ok: false
    r = ctrl.submit(new_request(8))
    assert (r.status, r.result_code, r.adapter_invoked) == ("rejected", "profile_unsupported", False)
    assert [b.support for b in ctrl.allowlist] == ["unverified"] * 8 and ctrl.supported_profiles == frozenset()

    class Flaky(FakeCowrieAdapter):
        def supported_profiles(self):
            raise OSError("health endpoint down")
    with pytest.raises(C.ControllerConfigError):              # construction still validates the adapter
        make(Flaky())
    flaky = FakeCowrieAdapter(supported=("PROFILE_G",))
    ctrl2, _, _ = make(flaky)
    flaky.supported_profiles = lambda: (_ for _ in ()).throw(OSError("down"))
    r2 = ctrl2.submit(new_request(8))
    assert (r2.status, r2.result_code) == ("rejected", "profile_unsupported")      # an error means nothing supported
