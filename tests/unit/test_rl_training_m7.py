"""Phase 13A M7 (D-208): the G3-27 rename rule in the regression tool and the §18.2 diagnosis from evidence."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/phase13a"))
import m7_bundle as M  # noqa: E402
import regression as R  # noqa: E402


def test_a_renamed_test_counts_only_when_its_replacement_passes():
    old, new = next(iter(R.RENAMES.items()))
    assert len(R.RENAMES) == 5 and len(set(R.RENAMES.values())) == 5
    assert R.lost_tests({old: "passed", "t::x": "passed"}, {new: "passed", "t::x": "passed"}) == []
    assert R.lost_tests({old: "passed"}, {new: "failure"}) == [old]
    assert R.lost_tests({old: "passed"}, {}) == [old]
    assert R.lost_tests({"t::y": "passed"}, {"t::y": "skipped"}) == ["t::y"]


def test_diagnosis_is_built_from_committed_evidence_without_a_recommendation():
    d = M.diagnosis()
    assert set(d["causes"]) == {"lack_of_sequential_advantage", "reward_function_limitations",
                                "partial_observability", "assumption_sensitivity", "learning_process_failure"}
    assert d["recommendation"] is None
    ev = d["causes"]["lack_of_sequential_advantage"]["evidence"]
    assert ev["rl_minus_rb2_procedure"] == 0.0 and ev["or_p_mean_return"] == ev["rb2_mean_return"]
    assert d["causes"]["partial_observability"]["evidence"]["any_material"] is False


def test_a_fixed_save_time_makes_the_bundle_qtable_hash_reproducible(tmp_path):
    from ai_core.rl.agent import QTable
    from ai_core.rl_training import validator
    t = QTable()
    a, b, c = (validator.write_bundle(tmp_path / n, t, alpha=0.1, gamma=0.9, date_yyyymmdd="20261120", saved_at_utc=s)
               for n, s in (("a", "2026-11-20T10:32:14.139067Z"), ("b", "2026-11-20T10:32:14.139067Z"), ("c", None)))
    assert a["qtable_sha256"] == b["qtable_sha256"] != c["qtable_sha256"]
    assert validator.validate_bundle(tmp_path / "a").ok
