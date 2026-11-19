"""Phase 13A M1: exact Q-update verification of transition logs (AC-2a) and the Phase 12 projection (spec §6.8)."""
import copy
import json

import pytest

from ai_core.rl import intent_reward as IR
from ai_core.rl import run_simulation
from ai_core.rl.reward_scenarios import REWARD_SCENARIOS
from ai_core.rl_training import run_training
from ai_core.rl_training.runner import iter_lines
from ai_core.rl_training.verify import PHASE12_RECORD_KEYS, LogVerificationError, verify_q_updates


@pytest.fixture(scope="module")
def records(tmp_path_factory):
    root = tmp_path_factory.mktemp("verify")
    cfg = {"schema": "cdp-train-config-v1", "support_model": {"reject_rate": 0.1, "fail_rate": 0.1},
           "learning": {"alpha": {"kind": "visit_count", "omega": 0.6}}, "budget": {"hard_cap_episodes": 60},
           "seeds": {"master_seed": 3}, "output": {"root": str(root)}}
    r = run_training(cfg)
    manifest = json.loads((r.run_dir / "manifest.json").read_text())
    return [json.loads(l) for seg in manifest["segments"]
            for l in iter_lines(r.run_dir / "logs" / seg["transitions"]["file"])]


def test_every_logged_update_is_exact(records):
    res = verify_q_updates(records)
    assert res["transitions_verified"] == len(records) and res["terminal_transitions"] == 60
    assert any(not r["terminal"] for r in records) and len({r["alpha"] for r in records}) > 1


@pytest.mark.parametrize("field, change", [
    ("updated_q", lambda v: v + 1e-12), ("previous_q", lambda v: v + 1.0), ("alpha", lambda v: v * 0.5),
    ("target", lambda v: v + 1e-9), ("reward", lambda v: v + 0.5), ("gamma", lambda v: 0.0),
])
def test_any_tampering_is_detected(records, field, change):
    recs = copy.deepcopy(records)
    # a record where every input matters: non-terminal, non-zero bootstrap (else gamma has no effect)
    i = next(k for k, r in enumerate(recs) if not r["terminal"] and r["bootstrap_value"] not in (None, 0.0) and k > 20)
    recs[i][field] = change(recs[i][field])
    with pytest.raises(LogVerificationError):
        verify_q_updates(recs)


def test_wrong_bootstrap_is_detected(records):
    recs = copy.deepcopy(records)
    i = next(k for k, r in enumerate(recs) if not r["terminal"] and r["bootstrap_value"] != 0.0)
    recs[i]["bootstrap_action"] = (recs[i]["bootstrap_action"] + 1) % 9
    with pytest.raises(LogVerificationError):
        verify_q_updates(recs)


def test_projection_fields_equal_the_phase12_simulator_record():
    sim = run_simulation(seed=1, episodes=1, scenarios=REWARD_SCENARIOS, reward_source=IR.IntentAwareReward(),
                         allow_project_reward=True)
    assert set(sim.transitions[0]) == set(PHASE12_RECORD_KEYS)
