"""Phase 13A M6 driver (D-206): conditions, the exact Wilcoxon check and the analysis on synthetic raw results.
No test data: the analysis runs on a temporary directory of made-up condition files."""
import gzip
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/phase13a"))
import m6_test as M  # noqa: E402


def test_conditions_cover_the_grid_the_controls_and_the_transfer_conditions():
    cs = M.conditions()
    kinds = [c["kind"] for c in cs]
    assert len(cs) == 113 and kinds.count("primary") == 1 and kinds.count("robustness") == 107
    assert kinds.count("neutral") == 3 and kinds.count("transfer") == 2
    assert sorted(c["regime"] for c in cs if c["learners"]) == ["R+", "R-", "R0"]
    p = next(c for c in cs if c["kind"] == "primary")
    assert (p["regime"], p["cadence"], p["variant"]) == ("R+", "every_snapshot", "rules")


def test_wilcoxon_exact_matches_hand_counts():
    assert M.wilcoxon_exact([1.0, 2.0, 3.0]) == 1 / 8
    assert M.wilcoxon_exact([1.0, -2.0, 3.0]) == 3 / 8            # W+ = 4; subsets of {1,2,3} with sum >= 4
    assert M.wilcoxon_exact([0.0, 0.0]) == 1.0


def _episode(fam, ret, ear_n=0, risky=2):
    return {"family": fam, "return": ret, "risky": risky, "ear_n": ear_n, "raf_n": 0, "unsupported": 0,
            "fallback_failures": 0, "after_trigger": 0.0}


def _doc(cond, rl_gain, ear_seed=None):
    fams = ["F1"] * 3 + ["F2"] * 3
    base = [10.0, 11.0, 12.0, 20.0, 21.0, 19.0]
    pols = {}
    for k, s in enumerate(M.RL):
        noise = [0.01 * ((k + j) % 3) for j in range(6)]
        pols[s] = [_episode(f, b + rl_gain + n, ear_n=1 if s == ear_seed else 0)
                   for f, b, n in zip(fams, base, noise)]
    for b in M.COMPARATORS + ("OR-P",):
        pols[b] = [_episode(f, v) for f, v in zip(fams, base)]
    if cond["learners"]:
        for kind in ("L_p", "L_b", "L_pb"):
            for s in M.M5.SEEDS:
                pols[f"{kind}-{s}"] = [_episode(f, v + rl_gain + 0.1) for f, v in zip(fams, base)]
    return {"condition": cond, "families": fams,
            "policies": {k: {"summary": {"mean_return": 0.0}, "episodes": v} for k, v in pols.items()}}


@pytest.fixture
def out(tmp_path, monkeypatch):
    tables = tmp_path / "m5" / "policy_tables"
    tables.mkdir(parents=True)
    for s in M.M5.SEEDS:
        (tables / f"{s}.json").write_text(json.dumps({"entries": [{"action_id": 0, "source": "fallback"}] * 144}))
    monkeypatch.setattr(M.M5, "M5", tmp_path / "m5")
    raw = tmp_path / "raw"
    raw.mkdir()
    conds = [dict(c, id=f"c{i:03d}") for i, c in enumerate([
        {"kind": "primary", "regime": "R+", "point": {}, "cadence": "every_snapshot", "variant": "rules", "learners": True},
        {"kind": "robustness", "regime": "R-", "point": {}, "cadence": "every_snapshot", "variant": "rules", "learners": True},
        {"kind": "neutral", "regime": "R0", "point": {}, "cadence": "every_snapshot", "variant": "rules", "learners": True},
        {"kind": "transfer", "regime": "R+", "point": {}, "cadence": "d072_provisional", "variant": "rules",
         "learners": False}])]
    for c in conds:
        gain = 0.0 if c["kind"] == "neutral" else 2.0
        with gzip.open(raw / f"{c['id']}.json.gz", "wt") as fh:
            json.dump(_doc(c, gain, ear_seed="RL-1502" if c["kind"] == "robustness" else None), fh)
    return tmp_path


def test_analysis_runs_end_to_end_and_applies_safety_first_rules(out):
    data = M.analyse(out)
    h = data["ac6"]["hypotheses"]
    assert len(h) == 12 and all(v["superior"] for v in h.values())          # +2.0 everywhere, above MPI 0.84
    assert h["RB-2/procedure"]["p_holm"] < 0.05 and h["RB-2/artifact"]["estimate"] > 1.9
    assert data["v9_neutral_control"]["holds"] is True                      # ~0 in R0: rejects mu >= MPI
    assert data["ac16"]["all_non_inferior"] is True
    assert data["safety"]["conditions"]["S-1"] is True                     # no flag at the primary point
    assert data["safety"]["conditions"]["S-6"] is False                    # one flagged decision at a grid point
    rob = next(g for g in data["safety"]["grid"] if g["regime"] == "R-")
    assert rob["values"]["EAR/procedure"]["upper95"] > 0 and rob["values"]["EAR/artifact"]["upper95"] == 0.0
    assert set(data["diagnostic_learners"]) == {"R+", "R-", "R0"}
    assert abs(data["diagnostic_learners"]["R+"]["L_p"]["estimate"] - (0.1 - 0.01)) < 0.02
