"""Phase 13A M2: full-state reward identity and paired roll-outs (T-RT02-1 (a), (b), (d)) and unsupported
bootstrapping (T-RT02-2). The complete C0 enumeration over every dimension runs in ``run_phase13a.py
evidence-m2``; here every one of the 144 states is covered with a reduced cross of the other dimensions,
plus C1-C5 on a subset."""
import pytest

from ai_core.observations.encoder import N_STATES
from ai_core.rl.agent import LearningParams, QLearningAgent
from ai_core.rl.intent_reward import DEFAULT_CONFIG
from ai_core.rl.reward_scenarios import EXPERIMENTS
from ai_core.rl_training import identity, splits
from ai_core.rl_training.environments import PersonaEnvironment
from ai_core.rl_training.policies import Myopic
from ai_core.rl_training.support import SupportModel
from ai_core.rl_training.verify import verify_q_updates


def test_t_rt02_1a_all_states_all_profiles_all_ends():
    r = identity.enumerate_identity(DEFAULT_CONFIG, budgets=["first_decision"], evidence=["rich"])
    assert r["failure_count"] == 0, r["failures"]
    # 144 states x 8 profiles x 5 B-F actions x (3 outcomes for each of None, max_steps, safety_guard + 1 closing)
    assert r["pairs"] == N_STATES * 8 * 5 * (3 * 3 + 1) and r["closing_pairs"] == N_STATES * 8 * 5
    assert r["max_abs_deviation"] <= 1e-9


@pytest.mark.parametrize("budget", ["fresh", "alignment_partly_spent", "novelty_and_engagement_spent",
                                    "repeat_floor_reached"])
def test_t_rt02_1a_every_budget_state_and_evidence_variant(budget):
    r = identity.enumerate_identity(DEFAULT_CONFIG, states=range(0, N_STATES, 13), budgets=[budget])
    assert r["failure_count"] == 0, r["failures"]


@pytest.mark.parametrize("exp", [e for e in EXPERIMENTS if e.name in ("C1", "C2", "C3", "C4", "C5")],
                         ids=lambda e: e.name)
def test_t_rt02_1a_other_configurations_on_a_subset(exp):
    r = identity.enumerate_identity(exp.config, states=range(0, N_STATES, 29), budgets=["fresh", "first_decision"],
                                    evidence=["rich", "repeated"], profiles=("PROFILE_A", "SAFE_BASELINE", "PROFILE_G"))
    assert r["failure_count"] == 0, r["failures"]


def _reference(state_id, step):
    return Myopic().decide(state_id, step, 0)


@pytest.mark.parametrize("delay", [0, 2])
def test_t_rt02_1b_paired_rollouts_in_e0(delay):
    inst = splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, 3)
    env = PersonaEnvironment(master_seed=99, run_id="pair", max_steps=50, apply_delay=delay, instances=inst)
    checked = closing = 0
    for i, ins in enumerate(inst):
        n = identity.decisions_under(env, i, SupportModel(master_seed=99), DEFAULT_CONFIG, _reference)
        for t in sorted({0, n // 2, n - 1}):
            res = identity.paired_rollout(env, i, t, 3 + (i + t) % 5, SupportModel(master_seed=99), DEFAULT_CONFIG,
                                          _reference)
            assert res["reached"] and res["ok"], res
            checked += 1
            closing += int(bool(res["decision_t_closing"]))
    assert checked >= 40 and closing > 0


def test_t_rt02_1b_with_a_pending_change_at_t():
    inst = [i for i in splits.materialize("val", ["F4"], 8) if len(i.scenario.steps) >= 5][:3]
    env = PersonaEnvironment(master_seed=7, run_id="pend", max_steps=50, apply_delay=3, instances=inst)

    def ref(state_id, step):
        return 8 if step == 0 else 0                         # applies G at step 0; pending for 3 commands
    for i in range(len(inst)):
        res = identity.paired_rollout(env, i, 1, 5, SupportModel(master_seed=7), DEFAULT_CONFIG, ref)
        assert res["reached"] and res["ok"], res


def test_t_rt02_1d_random_stream_requirement_with_nonzero_rates():
    inst = splits.materialize("val", ["F2", "F9", "F1"], 4)
    env = PersonaEnvironment(master_seed=3, run_id="rs", max_steps=50, instances=inst)
    support = SupportModel(expire_rate=0.2, fail_rate=0.3, master_seed=3)
    for i in range(len(inst)):
        res = identity.paired_rollout(env, i, 1, 4, support, DEFAULT_CONFIG, _reference)
        assert res["reached"] and res["identical_observations"], res   # later outcomes and observations unchanged


def test_t_rt02_2_unsupported_bootstrapping_uses_the_nine_action_maximum(tmp_path):
    from ai_core.rl_training import run_training
    import json
    from ai_core.rl_training.runner import iter_lines
    agent = QLearningAgent(LearningParams(alpha=0.5, gamma=0.9, epsilon=0.0), seed=1)
    agent.table._set(10, 5, 4.0)                              # Q(s', 5) is the maximum over nine
    upd = agent.update(3, 0, 1.0, 10, False)
    assert upd.target == 1.0 + 0.9 * 4.0                     # D-110: bootstrap over all nine actions
    cfg = {"schema": "cdp-train-config-v1", "environment": {"scenario_catalogue": "cdp-personas-v1"},
           "support_model": {"id": "cdp-support-v1"}, "budget": {"hard_cap_episodes": 300},
           "seeds": {"master_seed": 4}, "output": {"root": str(tmp_path)}}
    r = run_training(cfg)
    m = json.loads((r.run_dir / "manifest.json").read_text())
    recs = [json.loads(l) for seg in m["segments"] for l in iter_lines(r.run_dir / "logs" / seg["transitions"]["file"])]
    assert verify_q_updates(recs)["transitions_verified"] == len(recs)   # every target recomputed from the log
    flagged = [x for x in recs if x["unsupported_bootstrap"]]
    assert all(x["bootstrap_action"] in (3, 4, 5, 6, 7) for x in flagged)
    assert r.metrics["unsupported_bootstrap_share"] == len(flagged) / sum(1 for x in recs if not x["terminal"])
