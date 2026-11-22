"""Phase 12 v2: analysis helpers for run reports (AC12v2-3; D-268): action frequency per state, collapse descriptors
and component shares, on hand-built records and on real tracker update records."""
import math
from collections import Counter
from pathlib import Path

from ai_core.adaptive import agent as G
from ai_core.adaptive import reward as R
from ai_core.adaptive import reward_analysis as A
from ai_core.adaptive import tracker as TR
from tests import adaptive_fakes as FK

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/cowrie/phase5_6_sanitized.jsonl"


def recs(*pairs):
    return [{"state_id": s, "selected_action": a} for s, a in pairs]


def test_action_frequency_per_state():
    assert A.action_frequency(recs((1, 0), (1, 3), (1, 3), (7, 2))) == {1: Counter({3: 2, 0: 1}), 7: Counter({2: 1})}


def test_collapse_descriptors():
    collapsed = A.collapse(recs(*[(s, 4) for s in range(5)]))
    assert collapsed["overall"] == {"n": 5, "distinct": 1, "largest_share": 1.0, "entropy_bits": 0.0}
    spread = A.collapse(recs((0, 0), (0, 1), (0, 2), (0, 3)))
    assert spread["overall"]["largest_share"] == 0.25 and math.isclose(spread["overall"]["entropy_bits"], 2.0)
    assert list(spread["per_state"]) == [0]
    assert A.collapse([]) == {"overall": {"n": 0, "distinct": 0, "largest_share": 0.0, "entropy_bits": 0.0},
                              "per_state": {}}


def test_component_shares():
    shares = A.component_shares([{"reward_components": {"novelty": 3.0, "switch_cost": -0.25, "dwell": 0.0}},
                                 {"reward_components": {"novelty": 1.0, "switch_cost": -0.75, "dwell": 0.0}}])
    assert shares == {"dwell": 0.0, "novelty": 0.8, "switch_cost": 0.2}
    assert A.component_shares([{"reward_components": {"novelty": 0.0}}]) == {"novelty": 0.0}
    assert A.component_shares([]) == {}


def test_helpers_read_real_tracker_records(tmp_path):
    tr = TR.TransitionTracker(G.AdaptiveAgent(G.AgentConfig(seed=3)), mode="act-learn")
    decisions, updates = FK.replay(FIXTURE, tmp_path / "a.db", tr, controller=FK.ScriptedController())
    assert A.collapse(decisions)["overall"]["n"] == len(decisions) and A.collapse(updates)["overall"]["n"] == len(updates)
    shares = A.component_shares(updates)
    assert set(shares) == set(R.COMPONENTS) and math.isclose(sum(shares.values()), 1.0)
