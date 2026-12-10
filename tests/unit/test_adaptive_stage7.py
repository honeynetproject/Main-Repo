"""MC agent v2, Stage 7 tooling (D-349): the confirmation's decision rules, outcome, exclusions, one-shot marker,
unsealing order and pins. [IMPL]; synthetic arms only: no live run, no confirmation seed, no sealed value read."""
import importlib.util
import json
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "adaptive_v2"))
_spec = importlib.util.spec_from_file_location("adaptive_v2_stage7", ROOT / "scripts/adaptive_v2/stage7.py")
S7 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S7)
FAMS = ("P1", "P2", "P3", "P4", "P5", "P6", "P7")


def arm(shift, sd=0.3, n=140, seed=1, wrong=(), misaligned=()):
    rng = random.Random(seed)
    eps = [{"family": FAMS[i % 7], "seed": i, "split": "heldout", "session": f"s{i}",
            "return": 7.0 + (i % 5) * 0.2 + shift + rng.gauss(0, sd), "aligned": i not in misaligned}
           for i in range(n)]
    return {"dir": "d", "episodes": eps, "records": n, "not_ok": 0, "unmapped": 0,
            "misaligned": len(misaligned), "wrong_arm": [{"session": f"s{i}"} for i in wrong]}


@pytest.mark.parametrize("lo,hi,delta,gated,expected", [
    (-0.29, 0.1, 0.3, True, "PASS"), (-0.30, 0.1, 0.3, True, "INCONCLUSIVE"), (-0.9, -0.31, 0.3, True, "FAIL"),
    (0.01, 0.5, 0.0, True, "PASS"), (-0.01, 0.5, 0.0, True, "INCONCLUSIVE"), (-0.5, -0.01, 0.0, True, "FAIL"),
    (0.01, 0.3, 0.0, False, "SUPERIOR"), (-0.3, -0.01, 0.0, False, "INFERIOR"),
    (-0.1, 0.1, 0.0, False, "NOT DISTINGUISHABLE")])
def test_decision_rules_with_strict_boundaries(lo, hi, delta, gated, expected):
    assert S7.label(lo, hi, delta=delta, gated=gated) == expected


def test_overall_outcome_is_an_intersection():
    g = S7.PLAN["gated"]
    assert S7.overall(dict.fromkeys(g, "PASS")) == "ACCEPT"
    assert S7.overall({**dict.fromkeys(g, "PASS"), g[1]: "FAIL"}) == "REJECT"
    assert S7.overall({**dict.fromkeys(g, "PASS"), g[2]: "INCONCLUSIVE"}) == "INCONCLUSIVE"


def test_analysis_on_synthetic_arms():
    arms = {"agent": arm(0.0, seed=1), "rule-v2": arm(0.02, seed=2), "random": arm(-1.5, seed=3),
            "static-a": arm(-1.2, seed=4)}
    res = S7.analyse(arms)
    assert res["outcome"] == "ACCEPT" and res["labels"]["superiority_vs_rule_v2"] == "NOT DISTINGUISHABLE"
    assert all(v["n"] == 140 for v in res["candidate_vs"].values())
    assert set(res["per_family_vs"]["random"]) >= {"overall", "P1", "P7"}
    worse = {**arms, "agent": arm(-0.8, seed=1)}
    assert S7.analyse(worse)["labels"]["non_inferiority_vs_rule_v2"] == "FAIL"
    assert S7.analyse(worse)["outcome"] == "REJECT"


def test_wrong_arm_and_misaligned_sessions_are_excluded_before_pairing():
    arms = {"agent": arm(0.0, seed=1, wrong=(0, 1), misaligned=(2,)), "rule-v2": arm(0.0, seed=2),
            "random": arm(-1.5, seed=3, misaligned=(3,)), "static-a": arm(-1.2, seed=4)}
    res = S7.analyse(arms)
    assert res["candidate_vs"]["rule-v2"]["n"] == 137 and res["candidate_vs"]["random"]["n"] == 136
    assert res["wrong_arm_sessions"]["agent"] == 2


def test_run_command_uses_the_pinned_positions():
    cmd = S7.run_command("random", ["heldout", 6000, 140])
    assert "--set heldout --start 6000 --sessions 140" in cmd and "confirm-random" in cmd


def test_confirm_needs_its_pins_and_unseal_needs_the_confirmation(tmp_path, monkeypatch):
    monkeypatch.setattr(S7, "RESULT", tmp_path / "result.json")
    monkeypatch.setattr(S7, "check_pins", lambda: {"stage7": {"plan": {"set": ["heldout", 6000, 140]}}})
    with pytest.raises(SystemExit, match="after the confirmatory analysis"):
        S7.main(["unseal"])


def test_the_confirmation_runs_once(tmp_path, monkeypatch):
    marker = tmp_path / ".marker"
    marker.write_text("{}")
    monkeypatch.setattr(S7, "MARKER", marker)
    monkeypatch.setattr(S7, "check_pins", lambda: {"stage7": {"plan": {"set": ["heldout", 6000, 140]}}})
    args = []
    for a in S7.ORDER:
        args += [f"--{a}", str(tmp_path)]
    with pytest.raises(SystemExit, match="not repeated"):
        S7.main(["confirm", *args])


def test_check_pins_refuses_without_the_stage7_addendum():
    # the repository's pin file holds stage5 and n but no stage7 addendum until Claude pins it
    pins = json.loads((ROOT / "docs/phases/evidence/mc_v2_prereg_pin.json").read_text())
    if any(a["role"] == "stage7" for a in pins["addenda"]):
        pytest.skip("the stage-7 addendum is pinned in this checkout")
    with pytest.raises(SystemExit):
        S7.check_pins()
