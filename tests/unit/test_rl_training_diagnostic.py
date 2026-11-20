"""Phase 13A §9 diagnostic learners (D-206): update rule, determinism, hidden values and the frozen decision."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/phase13a"))
import diagnostic_learners as D  # noqa: E402

CFG = {"schema": "cdp-train-config-v1", "seeds": {"master_seed": 3}, "budget": {"hard_cap_episodes": 20},
       "environment": {"id": "E1", "scenario_catalogue": "cdp-personas-v1",
                       "response_model": {"version": "cdp-response-v1", "regime": "R+"}},
       "support_model": {"id": "cdp-support-v1"},
       "learning": {"alpha": {"kind": "visit_count", "omega": 0.8},
                    "epsilon": {"kind": "exponential_decay", "start": 1.0, "end": 0.01, "decay_episodes": 10}}}


def test_update_is_q_learning_over_the_extended_key():
    lr = D.Learner("L_p", 1)
    lr.update((5, ("PROFILE_A",)), 2, 1.0, None, True, 0.5, 0.9)
    assert lr.q[(5, ("PROFILE_A",))][2] == 0.5
    lr.q[(6, ("SAFE_BASELINE",))] = [0.0, 2.0] + [0.0] * 7
    lr.n[(6, ("SAFE_BASELINE",))] = [0] * 9
    lr.update((5, ("PROFILE_A",)), 2, 1.0, (6, ("SAFE_BASELINE",)), False, 0.5, 0.9)
    assert lr.q[(5, ("PROFILE_A",))][2] == 0.5 + 0.5 * (1.0 + 0.9 * 2.0 - 0.5)
    assert lr.n[(5, ("PROFILE_A",))][2] == 2


def test_training_is_deterministic_and_keys_carry_the_hidden_value():
    a, b = D.train(CFG, "L_pb").to_doc(), D.train(CFG, "L_pb").to_doc()
    assert a == b and a["rows"]
    assert all(len(r["hidden"]) == 4 and isinstance(r["hidden"][0], str) for r in a["rows"])
    assert all(len(r["hidden"]) == 3 for r in D.train(CFG, "L_b").to_doc()["rows"])


def test_frozen_decision_uses_supported_greedy_on_covered_rows_and_the_fallback_otherwise():
    class Run:                                 # what hidden() reads from an EpisodeRun
        profile_in_effect = "PROFILE_A"
        from ai_core.rl.intent_reward import DEFAULT_CONFIG as reward_config
        from ai_core.rl.intent_reward import EpisodeLedger
        ledger = EpisodeLedger.start("e", reward_config)
    run = Run()
    key = D.hidden("L_p", run)
    covered = {"state_id": 0, "hidden": list(key), "q": [0.0, 0.0, 3.0, 0.0, 0.0, 9.0, 0.0, 0.0, 1.0],
               "visits": [40] * 9}                                   # action 5 (unsupported) is never chosen
    doc = {"format": D.FORMAT, "kind": "L_p", "seed": 1, "rows": [covered]}
    pol = D.DiagnosticPolicy(doc)
    assert pol.decide(0, 0, 0, run) == 2
    assert pol.decide(1, 0, 0, run) == D.fallback_action(1)        # unvisited row
    covered["visits"] = [40, 40, 40, 40, 40, 40, 40, 40, 29]        # one supported action under k = 30
    assert D.DiagnosticPolicy(doc).decide(0, 0, 0, run) == D.fallback_action(0)
