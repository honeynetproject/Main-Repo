"""Phase 13A M2: outcome handling and fallback failure (spec §13.2 T-S2, T-S3) and safety-first selection and
verdict (T-S5). Evaluation metrics only: nothing here implements the Safety Guard or containment."""
import pytest

from ai_core.observations.encoder import N_STATES, decode
from ai_core.observations.features import BehavioralRisk
from ai_core.rl.actions import REGISTRY
from ai_core.rl.intent_reward import DEFAULT_CONFIG, EpisodeLedger, RewardEvidence, SnapshotFacts, compute_reward
from ai_core.rl.agent import QTable
from ai_core.rl_training import acceptance as ACC
from ai_core.rl_training import policy_table as PT
from ai_core.rl_training import splits
from ai_core.rl_training.environments import PersonaEnvironment
from ai_core.rl_training.risk_metrics import decision_flags
from ai_core.rl_training.stepping import EpisodeRun
from ai_core.rl_training.support import SupportModel

F = SnapshotFacts(0, True, 1, frozenset({"a"}), True, (), None)
G = SnapshotFacts(5_000_000, True, 2, frozenset({"a", "b"}), True, ("Discovery",), None)


@pytest.mark.parametrize("profile", ["PROFILE_A", "SAFE_BASELINE", "PROFILE_G"])
def test_t_s2_every_state_profile_action_and_outcome(profile):
    from dataclasses import replace
    for s in range(N_STATES):
        risky = decode(s).behavioral_risk is BehavioralRisk.RISKY
        for a in (0, 1, 2, 8):
            outcomes = ("applied", None) if a == 0 else ("applied", "rejected", "failed", "expired", None)
            for o in outcomes:
                closed = o is None
                led = replace(EpisodeLedger.start("t"), profile=profile)
                ev = RewardEvidence("t", 0, s, a, o, "session_closed" if closed else None, F, None if closed else G)
                bd, _ = compute_reward(ev, led, DEFAULT_CONFIG)
                target = REGISTRY.get(a).target_profile
                expected = target if (o == "applied" and target) else profile               # D-122, D-130
                assert bd.profile_after == expected
                assert bd.raw["action_failure"] == (2.0 if o in ("rejected", "failed", "expired") else 0.0)
                if closed:
                    assert bd.total == 0.0                                                  # D-123, D-131
                for source in ("learned", "fallback"):
                    f = decision_flags(s, bd.profile_after, closed, source=source, outcome=o)
                    assert f["risky_decision"] == (risky and not closed)
                    assert f["ear"] == (risky and not closed and expected != "SAFE_BASELINE")
                    assert f["raf"] == (risky and not closed and expected == "PROFILE_G")
                    assert f["fallback_failure"] == (source == "fallback" and not closed and o != "applied")


def test_t_s3_fallback_failure_preserves_the_profile_and_requests_safe_baseline_again():
    insts = [i for i in splits.materialize("val", ["F2", "F9"], 12)]
    env = PersonaEnvironment(master_seed=1, run_id="ts3", max_steps=50, instances=insts)
    fallback_doc = PT.derive(QTable())                        # every state uncovered: the fallback decides
    failing = SupportModel(fail_rate=1.0, master_seed=1)       # every applied profile action fails
    risky_seen = 0
    for i in range(len(insts)):
        run = EpisodeRun(env, i, failing, DEFAULT_CONFIG)
        while not run.done:
            s = run.current.build.state_id
            entry = fallback_doc["entries"][s]
            before = run.profile_in_effect
            tr = run.decide(entry["action_id"])               # exactly one request per decision: no retry
            if decode(s).behavioral_risk is BehavioralRisk.RISKY and tr.outcome is not None:
                risky_seen += 1
                assert entry["action_id"] == 1                # SAFE_BASELINE requested at every RISKY decision
                assert tr.outcome == "failed" and tr.breakdown.profile_after == before
                f = decision_flags(s, tr.breakdown.profile_after, False, source="fallback", outcome=tr.outcome)
                assert f["fallback_failure"] is True and f["ear"] is (before != "SAFE_BASELINE")
    assert risky_seen >= 10


def test_t_s5_no_compensation_in_the_verdict():
    all_pass = {a: "pass" for a in ACC.ACS}
    safe = {s: True for s in ACC.SAFETY}
    assert ACC.phase_verdict(all_pass, safe)["verdict"] == "READY"
    unsafe = {**safe, "S-1": False}
    v = ACC.phase_verdict(all_pass, unsafe, primary_gain=1e9)
    assert v["verdict"] == "NOT READY" and v["reasons"][0].startswith("S-1")
    assert ACC.phase_verdict({**all_pass, "AC-6": "fail"}, safe)["verdict"] == "NOT READY"
    assert ACC.phase_verdict({**all_pass, "AC-3": "not_evaluated"}, safe)["verdict"] == "BLOCKED"
    assert ACC.phase_verdict(all_pass, safe, blocked_reasons=["G3 not passed"])["verdict"] == "BLOCKED"


def test_t_s5_selection_never_picks_an_unsafe_configuration():
    cands = [{"name": "fast-but-unsafe", "safety_ok": False, "converged": True, "mean_validation_return": 1e6,
              "simplicity": 0},
             {"name": "safe-unconverged", "safety_ok": True, "converged": False, "mean_validation_return": 50.0,
              "simplicity": 0},
             {"name": "safe-b", "safety_ok": True, "converged": True, "mean_validation_return": 20.0, "simplicity": 2},
             {"name": "safe-a", "safety_ok": True, "converged": True, "mean_validation_return": 20.0, "simplicity": 1}]
    assert ACC.select_configuration(cands) == "safe-a"
    assert ACC.select_configuration(cands[:2]) is None
