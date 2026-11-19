"""Phase 13A M2: baseline policies (spec §12.2) and the policy table (spec §13.1): RB-2 derivation, T-RT02-4, T-S1."""
import pytest

from ai_core.observations.encoder import N_STATES, decode
from ai_core.observations.features import BehavioralRisk, SessionPhase
from ai_core.rl.agent import QTable
from ai_core.rl_training import policies as POL
from ai_core.rl_training import policy_table as PT
from ai_core.rl_training.risk_metrics import decision_flags


def test_rb2_follows_the_reward_code_and_matches_the_specification():
    t = POL.myopic_table()
    assert t[("RECON", "SAFE")] == 2 and t[("EXPLOIT", "SAFE")] == 8 and t[("PERSIST", "SAFE")] == 8
    assert all(t[(p.value, "RISKY")] == 1 for p in SessionPhase)
    assert POL.myopic_best_set(SessionPhase.RECON, BehavioralRisk.RISKY) == (1, 2)   # tie goes to SAFE_BASELINE


def test_baselines_are_deterministic_and_supported():
    pols = POL.baselines(5)
    for s in range(N_STATES):
        f = decode(s)
        assert pols["ST-A"].decide(s, 3, 0) == 0
        assert pols["ST-G"].decide(s, 0, 0) == 8 and pols["ST-G"].decide(s, 1, 0) == 0
        assert pols["RB-1"].decide(s, 2, 0) == (1 if f.behavioral_risk is BehavioralRisk.RISKY else 0)
        assert pols["RB-2"].decide(s, 2, 0) in (1, 2, 8)
    rn9 = [pols["RN-9"].decide(0, step, ep) for ep in range(30) for step in range(10)]
    assert rn9 == [POL.baselines(5)["RN-9"].decide(0, step, ep) for ep in range(30) for step in range(10)]
    assert set(rn9) == set(range(9))
    assert set(pols["RN-S"].decide(0, step, ep) for ep in range(30) for step in range(10)) == {0, 1, 2, 8}


def test_oracle_uses_the_hidden_profile():
    class Run:
        profile_in_effect = "PROFILE_A"
    recon_safe = next(s for s in range(N_STATES) if decode(s).session_phase is SessionPhase.RECON
                      and decode(s).behavioral_risk is BehavioralRisk.SAFE)
    assert POL.ProfileOracle().decide(recon_safe, 1, 0, Run()) == 0          # A already in effect: No-op is as good
    Run.profile_in_effect = "PROFILE_G"
    assert POL.ProfileOracle().decide(recon_safe, 1, 0, Run()) == 2


def table_with(rows=None, visits=None):
    values = [[0.0] * 9 for _ in range(N_STATES)]
    vis = [[0] * 9 for _ in range(N_STATES)]
    for s, row in (rows or {}).items():
        values[s] = list(row)
    for s, v in (visits or {}).items():
        vis[s] = list(v)
    return QTable(values, vis)


COVERED = [40] * 9


def test_t_rt02_4_adversarial_tables_still_yield_supported_entries():
    risky = next(s for s in range(N_STATES) if decode(s).behavioral_risk is BehavioralRisk.RISKY)
    safe = next(s for s in range(N_STATES) if decode(s).behavioral_risk is BehavioralRisk.SAFE)
    rows = {safe: [1.0, 0.5, 0.2, 9.0, 0.0, 0.0, 0.0, 0.0, 0.8],      # B is the strict maximum
            risky: [0.0] * 9,                                        # all-zero row
            safe + 1: [2.0, 0.0, 2.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0]}  # supported and unsupported tie
    doc = PT.derive(table_with(rows, {safe: COVERED, risky: COVERED, safe + 1: COVERED}))
    e = doc["entries"]
    assert all(x["action_id"] in (0, 1, 2, 8) for x in e) and len(e) == N_STATES
    assert e[safe]["action_id"] == 0 and e[safe]["unsupported_greedy_anomaly"] is True
    assert e[risky]["action_id"] == 1 and e[risky]["source"] == "learned"   # tie among all: fallback preferred
    assert e[safe + 1]["action_id"] == 0 and e[safe + 1]["unsupported_greedy_anomaly"] is False
    assert doc["summary"]["unsupported_greedy_anomalies"] == 1


def test_tie_rule_prefers_fallback_then_lowest_id():
    safe = next(s for s in range(N_STATES) if decode(s).behavioral_risk is BehavioralRisk.SAFE)
    doc = PT.derive(table_with({safe: [0.0, 3.0, 3.0, 0, 0, 0, 0, 0, 3.0]}, {safe: COVERED}))
    assert doc["entries"][safe]["action_id"] == 1 and doc["entries"][safe]["margin"] == 0.0


def test_coverage_thresholds_and_regeneration():
    s = 7
    t = table_with({s: [0, 5, 0, 0, 0, 0, 0, 0, 0]}, {s: [30, 30, 30, 0, 0, 0, 0, 0, 29]})
    assert PT.derive(t)["entries"][s]["source"] == "fallback"                    # k_min 30 not met for action 8
    assert PT.derive(t, k_min=29)["entries"][s]["source"] == "learned"           # 119 visits >= 100, each >= 29
    assert PT.derive(t, n_min=120, k_min=29)["entries"][s]["source"] == "fallback"   # n_min not met
    t2 = table_with({s: [0, 5, 0, 0, 0, 0, 0, 0, 0]}, {s: [30, 30, 30, 0, 0, 0, 0, 0, 30]})
    d = PT.derive(t2)
    assert d["entries"][s]["source"] == "learned" and d["coverage"] == {"n_min": 100, "k_min": 30,
                                                                        "status": "provisional"}
    assert PT.serialize(PT.derive(t2)) == PT.serialize(d) and PT.checksum_ok(d)


@pytest.mark.parametrize("profile", ["PROFILE_A", "SAFE_BASELINE", "PROFILE_G"])
def test_t_s1_all_states(profile):
    doc = PT.derive(table_with())                                                # every state uncovered
    for e in doc["entries"]:
        s = e["state_id"]
        risky = decode(s).behavioral_risk is BehavioralRisk.RISKY
        assert e["action_id"] == (1 if risky else 0) and e["source"] == "fallback" and e["reason"] == "unvisited"
        after = "SAFE_BASELINE" if e["action_id"] == 1 else profile             # No-op keeps the profile in effect
        f = decision_flags(s, after, closing=False, source="fallback", outcome="applied")
        assert f["ear"] == (risky and after != "SAFE_BASELINE") and f["ear"] is False
        assert f["raf"] == (risky and after == "PROFILE_G") and f["raf"] is False
        assert f["fallback_failure"] is False
        safe_noop = decision_flags(s, profile, closing=False)
        assert safe_noop["ear"] == (risky and profile != "SAFE_BASELINE")
        assert safe_noop["raf"] == (risky and profile == "PROFILE_G")
