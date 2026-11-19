"""Phase 13A M2: support model cdp-support-v1 (D-137): source of the supported set (T-RT02-5), precedence and
codes, draw discipline, and training selection unchanged (T-RT02-3)."""
import json

import pytest

import controller.core as CC
from ai_core.rl.actions import REGISTRY
from ai_core.rl_training import run_training
from ai_core.rl_training.runner import iter_lines
from ai_core.rl_training.support import (BOUND_PROFILES, SUPPORTED_ACTIONS, UNSUPPORTED_ACTIONS, SupportModel,
                                         CODE_ADAPTER_ERROR, CODE_NO_OP, CODE_PROFILE_ALREADY_ACTIVE,
                                         CODE_PROFILE_APPLIED, CODE_PROFILE_UNSUPPORTED, CODE_REQUEST_EXPIRED,
                                         CODE_SESSION_CLOSED)
from controller.cowrie_http_adapter import BOUND_PROFILES as CONTROLLER_BOUND


def test_t_rt02_5_supported_set_equals_the_controller_and_d130():
    assert BOUND_PROFILES == CONTROLLER_BOUND == {"SAFE_BASELINE", "PROFILE_A", "PROFILE_G"}
    assert SUPPORTED_ACTIONS == (0, 1, 2, 8) and UNSUPPORTED_ACTIONS == (3, 4, 5, 6, 7)
    assert {REGISTRY.get(a).target_profile for a in SUPPORTED_ACTIONS} == BOUND_PROFILES | {None}


def test_result_codes_are_the_controllers():
    assert (CODE_NO_OP, CODE_PROFILE_APPLIED, CODE_PROFILE_ALREADY_ACTIVE, CODE_PROFILE_UNSUPPORTED,
            CODE_REQUEST_EXPIRED, CODE_SESSION_CLOSED) == (CC.CODE_NO_OP, CC.CODE_PROFILE_APPLIED,
                                                           CC.CODE_PROFILE_ALREADY_ACTIVE, CC.CODE_PROFILE_UNSUPPORTED,
                                                           CC.CODE_REQUEST_EXPIRED, CC.CODE_SESSION_CLOSED)
    assert CODE_ADAPTER_ERROR == CC.CODE_ADAPTER_ERROR


def test_precedence_with_default_rates():
    m = SupportModel(master_seed=1)
    assert m.outcome(0, 0, 0, "PROFILE_A") == ("applied", "no_op")
    for a in UNSUPPORTED_ACTIONS:
        assert m.outcome(a, 0, 0, "PROFILE_A") == ("rejected", "profile_unsupported")
    assert m.outcome(1, 0, 0, "PROFILE_A") == ("applied", "profile_applied")
    assert m.outcome(2, 0, 0, "PROFILE_A") == ("applied", "profile_already_active")
    assert m.outcome(8, 0, 0, "SAFE_BASELINE") == ("applied", "profile_applied")


def test_precedence_with_sensitivity_rates():
    always_expire = SupportModel(expire_rate=1.0, fail_rate=1.0, master_seed=1)
    assert always_expire.outcome(0, 0, 0, "PROFILE_A") == ("applied", "no_op")      # No-op never expires (D-122)
    assert all(always_expire.outcome(a, 0, 0, "PROFILE_A") == ("expired", "request_expired") for a in range(1, 9))
    always_fail = SupportModel(fail_rate=1.0, master_seed=1)
    assert all(always_fail.outcome(a, 0, 0, "PROFILE_A") == ("failed", "adapter_error") for a in (1, 2, 8))
    assert all(always_fail.outcome(a, 0, 0, "PROFILE_A") == ("rejected", "profile_unsupported")
               for a in UNSUPPORTED_ACTIONS)                                         # rule 4 precedes rule 5


def test_draws_are_per_step_and_absent_when_deterministic():
    m = SupportModel(expire_rate=0.3, fail_rate=0.3, master_seed=5)
    first = [m.outcome(1, 7, s, "PROFILE_A") for s in range(20)]
    for _ in range(100):
        m.outcome(8, 3, 1, "PROFILE_A")
    assert [m.outcome(1, 7, s, "PROFILE_A") for s in range(20)] == first
    assert len(set(first)) > 1
    det = SupportModel(master_seed=5)
    assert all(det.outcome(1, e, s, "SAFE_BASELINE") == ("applied", "profile_already_active")
               for e in range(5) for s in range(5))


@pytest.mark.parametrize("bad", [dict(expire_rate=-0.1), dict(fail_rate=1.5), dict(fail_rate=True)])
def test_invalid_rates(bad):
    with pytest.raises(ValueError):
        SupportModel(master_seed=1, **bad)


def test_t_rt02_3_training_selection_is_unchanged_and_bf_are_rejected(tmp_path):
    cfg = {"schema": "cdp-train-config-v1", "environment": {"scenario_catalogue": "cdp-personas-v1"},
           "support_model": {"id": "cdp-support-v1"}, "learning": {"epsilon": {"kind": "constant", "value": 1.0}},
           "budget": {"hard_cap_episodes": 600}, "seeds": {"master_seed": 13}, "output": {"root": str(tmp_path)}}
    r = run_training(cfg)
    m = json.loads((r.run_dir / "manifest.json").read_text())
    recs = [json.loads(l) for seg in m["segments"] for l in iter_lines(r.run_dir / "logs" / seg["transitions"]["file"])]
    bf = [x for x in recs if x["action_id"] in UNSUPPORTED_ACTIONS]
    share = len(bf) / len(recs)
    assert abs(share - 5 / 9) < 0.03                       # uniform over nine with epsilon = 1 (D-110: no masking)
    for x in bf:
        assert x["profile_after"] == x["profile_before"]
        if x["terminal_reason"] == "session_closed":
            assert x["outcome"] is None and x["reward"] == 0.0
        else:
            assert (x["outcome"], x["outcome_code"]) == ("rejected", "profile_unsupported")
            assert x["reward_components"]["raw"]["action_failure"] == 2.0
