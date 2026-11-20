"""Phase 13A M5 (D-205): the final configuration resolves, and the AC-7 agreement and §9 aliasing analyses."""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/phase13a"))
import m5_final as M  # noqa: E402


def test_final_configuration_resolves_and_is_the_frozen_one():
    from ai_core.rl_training.config import resolve_config
    cfg = M.e1_config(1501, {"1501": "0" * 64})
    rule = resolve_config(cfg)["budget"]["stopping_rule"]
    assert rule["stop_on_convergence"] is False and rule["coverage_target"] == 0.875 and rule["delta"] == 0.1
    assert rule["validation"]["nim"] == {"kind": "absolute", "value": 0.84} and rule["safety"]["ear_margin"] == 0
    assert cfg["learning"]["epsilon"]["decay_episodes"] == 96_000 and cfg["budget"]["hard_cap_episodes"] == 240_000


def _rec(ep, step, s, a, target, reward, hp="PROFILE_A", exhausted=False, outcome="applied"):
    return {"episode_index": ep, "global_step": step, "state_id": s, "action_id": a, "target": target,
            "reward": reward, "outcome": outcome, "profile_before": hp,
            "budget_before": {"alignment_exhausted": exhausted, "novelty_exhausted": False,
                              "engagement_exhausted": False}}


def test_aliasing_and_target_moments():
    recs = [_rec(0, 0, 5, 0, 1.0, 1.0), _rec(0, 1, 5, 0, 3.0, 3.0, hp="PROFILE_G", exhausted=True),
            _rec(1, 2, 5, 0, 1.0, 1.0), _rec(1, 3, 5, 1, 2.0, 2.0, outcome=None)]      # the last is a closing decision
    acc = M.merge([M.accumulate(M.new_acc(), recs[:2], 1), M.accumulate(M.new_acc(), recs[2:], 1)])
    assert acc["targets"][(5, 0)][0] == 1 and acc["targets"][(5, 1)][0] == 1         # SE window: episodes >= 1
    assert math.isclose(M.target_sd([3, 5.0, 11.0]), math.sqrt(4 / 3))      # values 1, 1, 3
    out = M.aliasing(acc)["states"]["5"]
    assert out["decisions"] == 3 and math.isclose(out["h_p_mismatch_share"], 1 / 3)
    assert out["reward_variance_explained"]["0"]["p"] == 1.0                          # reward differs only with H_p
    assert M.aliasing(acc)["h_b_any_exhausted_share_by_step"] == {"0": 0.0, "1": 1.0}


def test_final_dims_use_a_window_of_ten_percent_of_the_fixed_budget():
    def ck(ep, act):
        return {"episode": ep, "deployed": [act] * 144, "covered_states": [5], "validation": {"mean_return": 1.0},
                "dims": {"C-Q": {"met": True}, "C-C": {"met": True}, "C-S": {"met": True}, "C-P": {"met": False},
                         "C-V": {"met": False, "beats_rn_s": True, "non_inferior_rb_2": True}}}
    hist = [ck(ep, 2 if ep < 210_000 else 1) for ep in range(180_000, 240_001, 2000)]   # flip 30k before the end
    rule = {"W": 5, "span_fraction": 0.1, "budget_factor": 2, "level": 0.95}
    out = M.final_dims(hist, rule)
    assert out["window_episodes"] == 24_000 and out["window_checkpoints"] == 13
    assert all(out["dims"].values())                                     # the 48k monitor window would see the flip
    hist[-5]["deployed"] = [8] * 144
    assert M.final_dims(hist, rule)["dims"]["C-P"] is False


def _doc(actions):
    """actions: state -> (deployed action, top-two margin); covered entries only."""
    entries = []
    for s in range(144):
        if s in actions:
            act, margin = actions[s]
            row = [0.0] * 9
            row[act] = margin
            entries.append({"source": "learned", "action_id": act, "q_row": row, "margin": margin,
                            "visits_by_action": [100] * 9})
        else:
            entries.append({"source": "fallback", "action_id": 0, "q_row": [0.0] * 9, "margin": None,
                            "visits_by_action": [0] * 9})
    return {"entries": entries}


def test_agreement_counts_decisive_states_and_seed_shares():
    targets = {(s, a): [100, 0.0, 99.0] for s in (1, 2) for a in M.SUPPORTED}      # sd 1, so SE of a margin ~0.14
    docs = {seed: _doc({1: (2, 1.0), 2: (8 if seed < 8 else 2, 0.1)}) for seed in range(10)}
    res = M.agreement(docs, {seed: targets for seed in docs})
    assert res["decisive_states"] == [1]                       # state 2's margin 0.1 is under 2 SE
    assert res["states"][0]["seed_share"] == 1.0 and res["meets"] is True
    docs = {seed: _doc({1: (2 if seed < 7 else 8, 1.0)}) for seed in range(10)}
    res = M.agreement(docs, {seed: targets for seed in docs})
    assert res["states"][0]["seed_share"] == 0.7 and res["meets"] is False
    assert M.agreement({0: _doc({})}, {0: {}})["meets"] is None
