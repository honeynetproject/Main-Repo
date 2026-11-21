"""Phase 13B M1 (D-210): shield, cdp-reward-v2 parameter sets, the 13B validation domain and the headroom helpers.
Validation and synthetic data only."""
import json
import sys
from pathlib import Path

import pytest

from ai_core.rl_training import policy_table as PT, splits
from ai_core.rl_training.config import REWARD_V2_CONFIGS, TrainingConfigError, resolve_config
from ai_core.rl_training.risk_metrics import is_risky

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/phase13b"))
sys.path.insert(0, str(ROOT / "tests/unit"))
import headroom as H  # noqa: E402
from test_phase13b_preserves_13a import CFG  # noqa: E402

V2 = next(iter(REWARD_V2_CONFIGS))


def test_shield_key_is_optional_and_validated():
    assert "shield" not in resolve_config(CFG)["learning"]
    assert resolve_config({**CFG, "learning": {**CFG["learning"], "shield": "cdp-shield-v1"}})["learning"]["shield"] \
        == "cdp-shield-v1"
    with pytest.raises(TrainingConfigError):
        resolve_config({**CFG, "learning": {**CFG["learning"], "shield": "none"}})


def test_reward_v2_pairs_only_with_its_parameter_sets():
    r = resolve_config({**CFG, "reward": {"version": "cdp-reward-v2", "config_name": V2}})["reward"]
    assert r["version"] == "cdp-reward-v2" and r["config_name"] == V2
    for bad in ({"version": "cdp-reward-v2"}, {"version": "cdp-reward-v1", "config_name": V2}):
        with pytest.raises(TrainingConfigError, match="reward.version"):
            resolve_config({**CFG, "reward": bad})
    assert len(REWARD_V2_CONFIGS) == 12
    assert all("PROFILE_A" in c.risk_exposing_profiles and "SAFE_BASELINE" not in c.risk_exposing_profiles
               for c in REWARD_V2_CONFIGS.values())


def test_rb2_is_the_same_under_every_v2_set():
    from ai_core.rl_training.policies import myopic_table
    assert all(myopic_table(n) == myopic_table() for n in REWARD_V2_CONFIGS)


def test_a_shielded_run_executes_and_updates_safe_baseline_in_risky_states(tmp_path):
    from ai_core.rl_training import run_training, verify_q_updates
    from ai_core.rl_training.runner import iter_lines
    cfg = {**CFG, "budget": {"hard_cap_episodes": 60}, "output": {"root": str(tmp_path)},
           "learning": {**CFG["learning"], "shield": "cdp-shield-v1"},
           "reward": {"version": "cdp-reward-v2", "config_name": V2}}
    r = run_training(cfg)
    man = json.loads((r.run_dir / "manifest.json").read_text())
    recs = [json.loads(x) for seg in man["segments"] for x in iter_lines(r.run_dir / "logs" / seg["transitions"]["file"])]
    risky = [x for x in recs if is_risky(x["state_id"])]
    assert risky and all(x["action_id"] == 1 for x in risky)
    assert any(x["selected_action_id"] != 1 for x in risky)                 # the shield did act
    assert all(x["action_id"] == x["selected_action_id"] for x in recs if not is_risky(x["state_id"]))
    assert {x["reward_source"] for x in recs} == {"cdp-reward-v2"}
    assert verify_q_updates(recs)["transitions_verified"] == len(recs)       # AC-2a on the executed action (raises otherwise)


def test_a_shielded_policy_table_deploys_safe_baseline_in_every_risky_state():
    from ai_core.rl.agent import QTable
    t = QTable([[0.0, 0.0, 1.0] + [0.0] * 6 for _ in range(144)], [[40] * 9 for _ in range(144)])   # greedy: A
    doc = PT.derive(t, shield="cdp-shield-v1")
    assert doc["shield"] == "cdp-shield-v1"
    assert all(e["action_id"] == (1 if is_risky(e["state_id"]) else 2) for e in doc["entries"])
    plain = PT.derive(t)
    assert "shield" not in plain and all(e["action_id"] == 2 for e in plain["entries"])


def test_the_13b_validation_domain_is_fresh():
    a = splits.materialize("val13b", splits.PROPOSED_TRAINING_FAMILIES, 3)
    b = splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, 3)
    assert not {i.content_sha256 for i in a} & {i.content_sha256 for i in b}
    with pytest.raises(splits.SplitError):
        splits.materialize("val13b", ["F3"], 1)


def test_policy_enumeration_includes_rb2_and_the_shield_holds():
    pols = H.enumerate_policies([48, 56, 58])
    assert len(pols) == 64 and {48: 2, 56: 2, 58: 2} in pols
    p = H.Shielded({48: 8})
    assert p.decide(52, 0, 0) == 1 and p.decide(48, 0, 0) == 8 and p.decide(56, 0, 0) == 0
    assert p.unmapped == {56}


def test_search_finds_the_best_assignment_and_flags_depth():
    def run_with(prefix):                      # 3 free decisions; the best sequence is (8, 1, 0)
        target = (8, 1, 0)
        full = tuple(prefix) + (2,) * (3 - len(prefix))
        return sum(a == b for a, b in zip(full, target)), 3
    best, prefix, exact = H.search(run_with)
    assert best == 3 and tuple(prefix)[:3] == (8, 1, 0) and exact
    assert H.search(run_with, max_depth=1)[2] is False


def test_the_pass_rule_uses_the_estimation_half():
    n, fams = 200, ["F1"] * 100 + ["F2"] * 100
    flat = {m: [0.0] * n for m in H.METRICS}
    def res(gain_select, gain_est, eng=0.0):
        m = {k: list(v) for k, v in flat.items()}
        m["return"] = [10.0 + (gain_select if H._j(i) < H.SELECT_BELOW else gain_est) for i in range(n)]
        m["commands_seen"] = [eng] * n
        return {"metrics": m, "components": {"estimate": {}, "select": {}}, "unmapped_safe_states": []}
    base = res(0.0, 0.0)
    out = H.analyse_candidate({0: base, 1: res(3.0, 3.0, eng=1.0)}, 0, fams, n)
    assert out["best_policy_index"] == 1 and out["passes"]
    out = H.analyse_candidate({0: base, 1: res(3.0, 0.0, eng=1.0)}, 0, fams, n)
    assert out["best_policy_index"] == 1 and not out["passes"]              # selection luck does not pass
