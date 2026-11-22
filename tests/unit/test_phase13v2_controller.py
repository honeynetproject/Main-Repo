"""Phase 13 v2: controller v2 (registry cdp-actions-v2, bindings v2, permitted-action policy, switch limit, delay
budget, health for masking) and its equality with the extension's catalogue (D-217, D-224, D-233, D-239). [IMPL]

The adapter here is a controlled fake; ``CowrieHttpAdapter`` against a fake extension over HTTP is covered too. None
of this is evidence that Cowrie changes; that is the trial suites and the owner's lab check (OT-09)."""
import hashlib
import json
import sys
import uuid
from pathlib import Path

import pytest

import controller as C
from ai_core.rl.actions import REGISTRY as V1_REGISTRY
from ai_core.rl.controller_port import ActionRequest
from ai_core.adaptive import actions as A        # Phase 15 v2 (D-283): the canonical registry; actions_v2.py is gone
from controller import policy as P
from controller.adapter import AdapterOutcome
from controller.cowrie_http_adapter import PROFILE_MODULES, CowrieHttpAdapter
from controller.profiles import ACTION_TO_PROFILE_V2, PROFILE_BINDING_VERSION_V2, bindings
from tests.controller_fakes import FAKE_TOKEN, FIXED_NOW_ISO, FakeExtensionServer, fixed_clock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpdeception_core as D  # noqa: E402

SID = "307491d7cd54"
POLICY_FILE = ROOT / "deploy" / "policy" / "permitted_actions.json"
D224 = {"version": "cdp-permitted-actions-v1",
        "comment": "D-224 (2026-11-21). Change only with a dated DECISIONS.md entry.",
        "permitted": {"SAFE": [0, 1, 2, 3, 4, 5, 6, 7, 8], "RISKY": [0, 1, 2, 3, 4, 5, 6, 7, 8]},
        "switch_limit": {"min_commands_between_changes": 2, "min_seconds_between_changes": 5},
        "delay_budget_ms": 90000}


def req(action_id, session_id=SID):
    did = str(uuid.uuid4())
    return ActionRequest(decision_id=did, idempotency_key="cdp-dec-" + did, session_id=session_id, state_id=5,
                         action_id=action_id, requested_at=FIXED_NOW_ISO, reason_codes=("selection_exploit",))


class V3Adapter:
    """A verified v3-like adapter: every profile supported, idempotent apply, a controllable session read-back."""
    name, version, mechanism, cowrie_version = "fake-v3", "1.0", "fake", "3.1.5"

    def __init__(self, supported=A.PROFILES):
        self.supported = set(supported)
        self.state, self.calls, self.info, self.info_error = {}, [], {}, None

    def supported_profiles(self):
        return frozenset(self.supported)

    def apply_profile(self, session_id, profile, *, previous, deadline_s, decision_id=None):
        prev = self.state.get(session_id, "PROFILE_A")
        self.state[session_id] = profile
        self.calls.append(profile)
        return AdapterOutcome(True, "profile_applied", observed_profile=profile, instance_id="ext1",
                              observed_previous=prev)

    def session_info(self, session_id, *, deadline_s):
        if self.info_error is not None:
            raise self.info_error
        base = {"active_profile": self.state.get(session_id, "PROFILE_A"), "commands_since_change": None,
                "seconds_since_change": None, "delay_spent_ms": 0, "delay_budget_exhausted": False}
        base.update(self.info.get(session_id, {}))
        return base


class RiskSource(C.StaticSessionStatus):
    def __init__(self, statuses, risk):
        super().__init__(statuses)
        self._risk = risk

    def risk(self, session_id):
        return self._risk


def policy(**changes):
    doc = json.loads(json.dumps(D224))
    for k, v in changes.items():
        doc[k] = v
    return P.parse_policy(json.dumps(doc).encode(), "test")


def make(adapter=None, pol="d224", status=None):
    adapter = adapter or V3Adapter()
    pol = P.load_policy(POLICY_FILE) if pol == "d224" else pol
    status = status or C.StaticSessionStatus({SID: "active"})
    return C.RLController(adapter, session_status=status, registry=A.REGISTRY, policy=pol, clock=fixed_clock), adapter


# ---- registry and bindings v2 ------------------------------------------------------------------------------------

def test_the_v2_registry_is_the_owner_table_exactly():
    table = [(a.action_id, a.code, a.target_profile, a.family) for a in A.REGISTRY]
    assert table == [(0, "NO_OP", None, None), (1, "RETURN_TO_SAFE_PROFILE", "SAFE_BASELINE", "SAFE"),
                     (2, "PROFILE_A_DEFAULT", "PROFILE_A", "BASELINE"),
                     (3, "PROFILE_B_HIGH_ENGAGEMENT", "PROFILE_B", "ENGAGE"),
                     (4, "PROFILE_C_DELAYED_RESPONSE", "PROFILE_C", "FRICTION"),
                     (5, "PROFILE_D_DECOY_RICH", "PROFILE_D", "LURE"),
                     (6, "PROFILE_E_INFORMATIVE_BREADCRUMBS", "PROFILE_E", "LURE"),
                     (7, "PROFILE_F_CONTROLLED_FRICTION", "PROFILE_F", "FRICTION"),
                     (8, "PROFILE_G_CONTEXTUAL_RESPONSES", "PROFILE_G", "ENGAGE")]
    assert A.REGISTRY.version == A.REGISTRY_VERSION == "cdp-actions-v2" and A.is_v2(A.REGISTRY)
    assert not A.is_v2(V1_REGISTRY)
    with pytest.raises(A.InvalidActionError):
        A.REGISTRY.validate(3, {"cmd": "id"})


def test_the_registry_equals_the_extension_catalogue_and_keeps_the_v1_ids():
    assert {a.action_id: a.code for a in A.REGISTRY} == dict(D.ACTION_CODES)
    assert dict(A.ACTION_TO_PROFILE) == dict(D.ACTION_TO_PROFILE) == dict(ACTION_TO_PROFILE_V2)
    assert dict(A.PROFILE_FAMILY) == {p: f for p, f in D.PROFILE_FAMILY.items()}
    assert {a.action_id: a.target_profile for a in V1_REGISTRY} == {a.action_id: a.target_profile for a in A.REGISTRY}
    assert A.EFFECT_NONE == "none" and A.EFFECT_SET_PROFILE == "set_profile"
    assert {p: tuple(m) for p, m in PROFILE_MODULES.items()} == dict(D.PROFILE_MODULES)


def test_bindings_v2_are_derived_and_follow_the_adapters_verified_set():
    bs = bindings({"PROFILE_D", "SAFE_BASELINE"}, "fake-v3", "fake", A.REGISTRY)
    assert [b.action_code for b in bs] == [a.code for a in A.REGISTRY if a.target_profile]
    assert {b.profile for b in bs if b.support == "verified"} == {"PROFILE_D", "SAFE_BASELINE"}
    assert PROFILE_BINDING_VERSION_V2 == "cdp-profile-bindings-v2"


# ---- the policy file -------------------------------------------------------------------------------------------

def test_the_shipped_policy_is_exactly_d224_and_matches_the_extension_budget():
    assert json.loads(POLICY_FILE.read_text()) == D224
    pol = P.load_policy(POLICY_FILE)
    assert pol.valid and pol.permitted_for("SAFE") == pol.permitted_for(None) == frozenset(range(9))
    assert pol.switch_limit == P.SwitchLimit(2, 5.0) and pol.delay_budget_ms == D.DELAY_BUDGET_MS
    assert pol.describe()["sha256"] == hashlib.sha256(POLICY_FILE.read_bytes()).hexdigest()


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(version="cdp-permitted-actions-v2"), lambda d: d.pop("switch_limit"),
    lambda d: d.update(extra=1), lambda d: d["permitted"].pop("RISKY"), lambda d: d["permitted"].update(MEDIUM=[0]),
    lambda d: d["permitted"].update(SAFE=[1, 2]), lambda d: d["permitted"].update(SAFE=[0, 9]),
    lambda d: d["permitted"].update(SAFE=[0, 0]), lambda d: d["permitted"].update(SAFE=[0, True]),
    lambda d: d["permitted"].update(SAFE="all"), lambda d: d["switch_limit"].update(min_seconds_between_changes=-1),
    lambda d: d["switch_limit"].update(min_commands_between_changes=2.5), lambda d: d.update(delay_budget_ms=None),
    lambda d: d.update(comment=3)])
def test_an_invalid_policy_is_refused(mutate):
    doc = json.loads(json.dumps(D224))
    mutate(doc)
    with pytest.raises(P.PolicyError):
        P.parse_policy(json.dumps(doc).encode())


def test_a_missing_or_invalid_policy_means_noop_only(tmp_path):
    for path, why in ((tmp_path / "absent.json", "unreadable"), (tmp_path / "bad.json", "invalid")):
        if why == "invalid":
            path.write_text("{")
        pol = P.load_policy(path)
        assert not pol.valid and why in pol.reason
        assert pol.permitted_for("SAFE") == pol.permitted_for("RISKY") == pol.permitted_for(None) == {0}
    with pytest.raises(P.PolicyError):
        P.parse_policy(b"x" * 20000)


def test_an_unknown_risk_level_gets_the_intersection():
    pol = policy(permitted={"SAFE": [0, 1, 2, 3, 4, 5, 6, 7, 8], "RISKY": [0, 1, 2, 7]})
    assert pol.permitted_for("RISKY") == {0, 1, 2, 7} and pol.permitted_for(None) == {0, 1, 2, 7}
    assert pol.permitted_for("bogus") == {0, 1, 2, 7}


# ---- enforcement -------------------------------------------------------------------------------------------------

def test_a_controller_without_a_policy_accepts_only_noop():
    ctrl, adapter = make(pol=None)
    assert ctrl.submit(req(0)).status == "applied"
    r = ctrl.submit(req(5))
    assert (r.status, r.result_code) == ("rejected", "not_permitted") and not adapter.calls
    assert r.controller_version == "cdp-controller-v2" and r.action_code == "PROFILE_D_DECOY_RICH"


def test_the_policy_is_enforced_per_trusted_risk_level_and_as_intersection_when_unknown():
    pol = policy(permitted={"SAFE": [0, 1, 2, 3, 4, 5, 6, 7, 8], "RISKY": [0, 1, 7]})
    ctrl, _ = make(pol=pol, status=RiskSource({SID: "active"}, "SAFE"))
    assert ctrl.submit(req(3)).status == "applied"
    ctrl, _ = make(pol=pol, status=RiskSource({SID: "active"}, "RISKY"))
    assert ctrl.submit(req(3)).result_code == "not_permitted" and ctrl.submit(req(7)).status == "applied"
    ctrl, _ = make(pol=pol)                                        # no risk source: the intersection
    assert ctrl.submit(req(3)).result_code == "not_permitted"


def test_the_switch_limit_holds_changes_but_never_the_first_one_or_reapplication():
    ctrl, adapter = make()
    first = ctrl.submit(req(5))                                     # opening decision: no previous change
    assert (first.status, first.result_code) == ("applied", "profile_applied")
    adapter.info[SID] = {"commands_since_change": 1, "seconds_since_change": 30.0}
    held = ctrl.submit(req(6))
    assert (held.status, held.result_code) == ("rejected", "switch_limit") and "1 commands" in held.result_message
    assert ctrl.submit(req(5)).result_code == "profile_already_active"          # re-application is not a change
    adapter.info[SID] = {"commands_since_change": 4, "seconds_since_change": 2.0}
    assert ctrl.submit(req(6)).result_code == "switch_limit"
    adapter.info[SID] = {"commands_since_change": 2, "seconds_since_change": 5.0}
    assert ctrl.submit(req(6)).status == "applied" and adapter.calls == ["PROFILE_D", "PROFILE_D", "PROFILE_E"]
    assert ctrl.submit(req(0)).status == "applied"                              # No-op is never limited


def test_the_delay_budget_refuses_profile_c_once_spent():
    ctrl, adapter = make()
    adapter.info[SID] = {"delay_spent_ms": 89999}
    assert ctrl.submit(req(4)).status == "applied"
    adapter.info[SID] = {"delay_spent_ms": 90000, "commands_since_change": 9, "seconds_since_change": 99.0}
    r = ctrl.submit(req(4))
    assert (r.status, r.result_code) == ("rejected", "delay_budget_exhausted")
    adapter.info[SID] = {"delay_spent_ms": 10, "delay_budget_exhausted": True, "commands_since_change": 9,
                         "seconds_since_change": 99.0}
    assert ctrl.submit(req(4)).result_code == "delay_budget_exhausted"
    assert ctrl.submit(req(2)).status == "applied"                  # other profiles are unaffected


def test_an_unavailable_or_implausible_read_back_fails_closed():
    ctrl, adapter = make()
    adapter.info_error = OSError("down")
    r = ctrl.submit(req(5))
    assert (r.status, r.result_code) == ("rejected", "adapter_unavailable") and not adapter.calls
    adapter.info_error = None
    adapter.info[SID] = {"commands_since_change": -3}
    assert ctrl.submit(req(5)).result_code == "adapter_unavailable"
    adapter.info[SID] = {"session_not_found": True}
    adapter.apply_profile = lambda *a, **k: AdapterOutcome(False, "session_not_found")
    gone = ctrl.submit(req(5))
    assert (gone.status, gone.result_code) == ("expired", "session_not_found")


def test_contained_and_closed_sessions_are_still_refused():
    ctrl, adapter = make(status=C.StaticSessionStatus({SID: "contained", "closed1": "closed"}))
    assert ctrl.submit(req(5)).result_code == "session_contained"
    assert ctrl.submit(req(0)).result_code == "session_contained"
    assert ctrl.submit(req(5, session_id="closed1")).result_code == "session_closed" and not adapter.calls


def test_an_unverified_binding_is_rejected_before_the_limits():
    ctrl, adapter = make(adapter=V3Adapter(supported={"SAFE_BASELINE", "PROFILE_A"}))
    assert ctrl.submit(req(8)).result_code == "profile_unsupported" and not adapter.calls


def test_the_failed_restore_return_to_safe_is_exempt_from_the_switch_limit():
    ctrl, adapter = make()
    ctrl.submit(req(5))
    state = ctrl.profile_state(SID)
    ctrl._set_state(SID, state.__class__(**{**state.to_dict(), "uncertain": True}))
    adapter.info[SID] = {"commands_since_change": 0, "seconds_since_change": 0.1}
    assert ctrl.submit(req(1)).status == "applied"


def test_the_v1_path_is_unchanged_and_refuses_a_policy():
    with pytest.raises(C.ControllerConfigError):
        C.RLController(V3Adapter(), session_status=C.StaticSessionStatus({SID: "active"}), policy=P.load_policy(POLICY_FILE))
    v1 = C.RLController(V3Adapter(), session_status=C.StaticSessionStatus({SID: "active"}), clock=fixed_clock)
    r = v1.submit(req(3))
    assert (r.status, r.controller_version, v1.policy) == ("applied", "cdp-controller-v1", None)
    assert r.action_code == "PROFILE_B_HIGH_ENGAGEMENT"
    assert ("registry_version" not in v1.describe()) and make()[0].describe()["policy"]["valid"]


# ---- through the HTTP adapter and the service ----------------------------------------------------------------------

def test_end_to_end_through_the_http_adapter_with_the_switch_limit():
    server = FakeExtensionServer().start()
    try:
        server.live.add(SID)
        server.supported = list(A.PROFILES)
        ctrl = C.RLController(CowrieHttpAdapter(server.base_url, FAKE_TOKEN, timeout_s=2.0),
                              session_status=C.StaticSessionStatus({SID: "active"}), registry=A.REGISTRY,
                              policy=P.load_policy(POLICY_FILE), clock=fixed_clock)
        assert ctrl.submit(req(5)).status == "applied" and server.entries[SID] == "PROFILE_D"
        server.commands[SID] = 1                                      # one command since the change
        assert ctrl.submit(req(8)).result_code == "switch_limit"
        server.commands[SID] = 2
        assert ctrl.submit(req(8)).status == "applied" and server.entries[SID] == "PROFILE_G"
        server.info[SID] = {"delay_budget_exhausted": True}
        server.commands[SID] = 9
        assert ctrl.submit(req(4)).result_code == "delay_budget_exhausted"
        server.supported = ["SAFE_BASELINE", "PROFILE_A"]
        ctrl.adapter._health_at = None
        assert ctrl.submit(req(6)).result_code == "profile_unsupported"
    finally:
        server.stop()


def test_service_health_publishes_policy_bindings_and_masks(tmp_path):
    from controller.service import ControllerService, build_from_env
    ctrl, _ = make(adapter=V3Adapter(supported={"SAFE_BASELINE", "PROFILE_A", "PROFILE_D"}),
                   pol=policy(permitted={"SAFE": [0, 1, 2, 3, 4, 5, 6, 7, 8], "RISKY": [0, 1, 2]}))
    svc = ControllerService(ctrl)
    try:
        h = svc.health()
    finally:
        svc.stop()
    assert (h["registry_version"], h["binding_version"], h["controller_version"]) == (
        "cdp-actions-v2", "cdp-profile-bindings-v2", "cdp-controller-v2")
    assert h["bound_action_ids"] == [0, 1, 2, 5] and h["mask"] == {"SAFE": [0, 1, 2, 5], "RISKY": [0, 1, 2]}
    assert h["mask_when_risk_unknown"] == [0, 1, 2] and h["switch_limit"]["min_commands_between_changes"] == 2
    assert h["policy"]["valid"] and h["delay_budget_ms"] == 90000 and len(h["bindings"]) == 8
    env = {"CONTROLLER_POLICY_PATH": str(tmp_path / "missing.json"), "DATABASE_PATH": str(tmp_path / "db.sqlite3"),
           "STATE_DIR": str(tmp_path / "state"), "CONTROLLER_API_ALLOW_NO_TOKEN": "1"}
    svc = build_from_env(env)
    try:
        h = svc.health()
        assert h["policy"]["valid"] is False and h["mask_when_risk_unknown"] == [0]
        assert svc.controller.v2 and svc.controller.registry is A.REGISTRY
    finally:
        svc.stop()
    env["CONTROLLER_POLICY_PATH"] = str(POLICY_FILE)
    svc = build_from_env(env)
    try:
        assert svc.health()["policy"]["valid"] is True
    finally:
        svc.stop()
