"""Phase 13A M2: E0 correctness end to end — training in E0 with cdp-support-v1 and synthetic personas, the
policy table, AC-2b (provisional definition and thresholds), and the frozen evaluator (paired, table unchanged,
unsupported deployed actions 0)."""
import json

import pytest

from ai_core.rl.store import load_qtable
from ai_core.rl_training import correctness, evaluator, policies, run_training, splits
from ai_core.rl_training import policy_table as PT
from ai_core.rl_training.runner import iter_lines
from ai_core.rl_training.support import SupportModel


@pytest.fixture(scope="module")
def e0_run(tmp_path_factory):
    root = tmp_path_factory.mktemp("e0")
    cfg = {"schema": "cdp-train-config-v1", "environment": {"scenario_catalogue": "cdp-personas-v1"},
           "support_model": {"id": "cdp-support-v1"},
           "learning": {"alpha": {"kind": "visit_count", "omega": 0.8},
                        "epsilon": {"kind": "linear_decay", "start": 1.0, "end": 0.3, "decay_episodes": 1500}},
           "budget": {"hard_cap_episodes": 3000, "checkpoint_interval": 1500}, "seeds": {"master_seed": 1301},
           "logging": {"compress": True}, "output": {"root": str(root)}}
    r = run_training(cfg)
    m = json.loads((r.run_dir / "manifest.json").read_text())
    recs = [json.loads(l) for seg in m["segments"] for l in iter_lines(r.run_dir / "logs" / seg["transitions"]["file"])]
    stored = load_qtable(r.run_dir / "checkpoints" / m["checkpoints"][-1]["name"] / "qtable.json")
    return r, recs, stored


def test_ac2b_check_is_computed_on_covered_decisive_states(e0_run):
    """Mechanics only. Whether a training budget reaches the AC-2b threshold is a result reported by the E0
    evidence runs (``run_phase13a.py evidence-m2``), never asserted on this short development run."""
    r, recs, stored = e0_run
    doc = PT.derive(stored.table)
    res = correctness.ac2b(doc, recs)
    assert res["rb2_consistent_in_all_states"] is True
    assert res["covered_decisive_states"] >= 5 and 0.0 <= res["agreement_share"] <= 1.0
    assert res["agreeing"] + len(res["disagreements"]) == res["covered_decisive_states"]
    for d in res["disagreements"]:
        assert d["deployed"] not in d["acceptable"] and d["deployed"] in (0, 1, 2, 8)
        assert max(d["means"].values()) - d["means"][d["deployed"]] > correctness.TIE
    assert all(e["action_id"] in (0, 1, 2, 8) for e in doc["entries"])


def test_frozen_evaluation_is_paired_and_never_changes_the_table(e0_run):
    r, recs, stored = e0_run
    doc = PT.derive(stored.table)
    val = splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, 6)
    pols = policies.baselines(55)
    pols["RL"] = policies.TablePolicy(doc)
    ev = evaluator.evaluate(pols, val, eval_seed=55, support=SupportModel(master_seed=55),
                            frozen_tables={"RL": (stored.table, stored.params)})
    assert ev["paired"] and ev["epsilon"] == 0.0 and ev["instances"] == 48
    for name in ("RL", "ST-A", "ST-G", "RN-S", "RB-1", "RB-2", "OR-P"):
        s = ev["policies"][name]["summary"]
        assert s["risk"]["unsupported_deployed_actions"] == 0 and s["reward_after_safety_trigger_max"] == 0.0
    assert ev["policies"]["RN-9"]["summary"]["risk"]["unsupported_deployed_actions"] > 0
    assert ev["policies"]["RB-1"]["summary"]["risk"]["ear"] == 0.0 and ev["policies"]["RB-2"]["summary"]["risk"]["ear"] == 0.0
    sha = [e["script_sha256"] for e in ev["policies"]["RL"]["episodes"]]
    assert all([e["script_sha256"] for e in ev["policies"][p]["episodes"]] == sha for p in ev["policies"])
    again = evaluator.evaluate({"RB-2": policies.Myopic()}, val, eval_seed=55, support=SupportModel(master_seed=55))
    assert again["policies"]["RB-2"]["summary"] == ev["policies"]["RB-2"]["summary"]


def test_a_policy_that_mutates_a_frozen_table_is_detected(e0_run):
    r, recs, stored = e0_run
    from ai_core.rl.agent import QTable
    table = QTable(stored.table.values_copy(), stored.table.visits_copy())

    class Mutating(policies.Policy):
        id = "bad"

        def decide(self, state_id, step, episode_index, run=None):
            table._set(state_id, 0, 1.0)
            return 0
    val = splits.materialize("val", ["F1"], 1)
    with pytest.raises(evaluator.FrozenTableChanged):
        evaluator.evaluate({"bad": Mutating()}, val, eval_seed=1, support=SupportModel(master_seed=1),
                           frozen_tables={"bad": (table, stored.params)})
