"""Phase 13A M4: the convergence stopping rule cdp-convergence-v1 (spec §11.3-11.5)."""
import json
import sys
from pathlib import Path

from ai_core.rl_training import convergence as C
from ai_core.rl_training import run_training

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/phase13a"))


def test_window_extends_until_it_spans_ten_percent_of_the_implied_budget():
    hist = [{"episode": e} for e in range(1000, 21000, 1000)]
    rule = {"W": 5, "span_fraction": 0.1, "budget_factor": 2}
    w = C.window(hist, 20000, rule)
    assert w[-1]["episode"] == 20000 and w[-1]["episode"] - w[0]["episode"] >= 4000 and len(w) == 5
    assert C.window(hist[:3], 3000, rule) == []
    wide = C.window(hist, 20000, dict(rule, span_fraction=0.5))     # needs 20,000 episodes of span: not available
    assert wide == []


def test_coverage_counts_only_reachable_states_with_enough_visits():
    visits = [[0] * 9 for _ in range(144)]
    visits[3] = [40, 40, 40, 0, 0, 0, 0, 0, 40]           # covered: 160 visits, every supported action >= 30
    visits[4] = [200, 0, 0, 0, 0, 0, 0, 0, 0]             # visited but not covered
    cov = C.coverage(visits, [3, 4, 5], 100, 30)
    assert cov["covered_reachable"] == 1 and cov["share"] == 1 / 3 and cov["uncovered_reachable"] == [4, 5]
    q0 = [[0.0] * 4 for _ in range(144)]
    q1 = [row[:] for row in q0]
    q1[3][2] = 0.3
    q1[4][0] = 9.0                                         # not covered: ignored
    assert C.max_abs_dq(q0, q1, [3]) == 0.3 and C.max_abs_dq(q0, q1, []) is None


RULE = {"kind": "convergence", "wall_clock_cap_s": 3600, "W": 3, "delta": 5.0, "span_fraction": 0.1,
        "budget_factor": 2, "n_min": 20, "k_min": 3, "coverage_target": 0.5, "level": 0.95,
        "reachable_states": list(range(144)),
        "validation": {"per_family": 4, "eval_seed": 4401, "bootstrap": 200,
                       "nim": {"kind": "fraction_of_rb2", "value": 0.05}},
        "safety": {"ear_margin": 0.0, "raf_margin": 0.0}}


def _cfg(root):
    return {"schema": "cdp-train-config-v1",
            "environment": {"id": "E0", "scenario_catalogue": "cdp-personas-v1", "apply_delay": 0},
            "support_model": {"id": "cdp-support-v1"}, "classification": {"mode": "scripted", "cadence": "every_snapshot"},
            "learning": {"alpha": {"kind": "visit_count", "omega": 0.8},
                         "epsilon": {"kind": "linear_decay", "start": 1.0, "end": 0.1, "decay_episodes": 400}},
            "budget": {"stopping_rule": RULE, "hard_cap_episodes": 900, "checkpoint_interval": 300},
            "seeds": {"master_seed": 11}, "logging": {"compress": False, "transitions": False},
            "output": {"root": str(root)}}


def _strip(hist):
    return [{k: v for k, v in h.items() if k != "elapsed_s"} for h in hist]


def test_convergence_run_logs_every_dimension_and_resumes_exactly(tmp_path):
    from run_phase13a import git_info
    gi = git_info()
    a = run_training(_cfg(tmp_path / "a"), git_info=gi, runner_script="scripts/phase13a/run_phase13a.py")
    ma = json.loads((a.run_dir / "manifest.json").read_text())
    conv = ma["convergence"]
    assert a.status == "completed" and conv["stop_reason"] in ("hard_cap", "converged")
    assert set(conv["first_met"]) == set(C.DIMENSIONS) and conv["validation"]["instances"] == 32
    assert "not replay-verifiable" in ma["transition_log"]
    hist_a = json.loads((a.run_dir / "analysis/convergence.json").read_text())["history"]
    assert all(set(h["dims"]) == set(C.DIMENSIONS) for h in hist_a) and len(hist_a) == a.episodes_completed // 300
    # interrupted after the first checkpoint, then resumed: identical table and convergence history
    b = run_training(_cfg(tmp_path / "b"), git_info=gi, runner_script="scripts/phase13a/run_phase13a.py",
                     stop_after_episode=300)
    assert b.status == "interrupted"
    from ai_core.rl_training import resume_latest
    b2 = resume_latest(_cfg(tmp_path / "b"), git_info=gi, runner_script="scripts/phase13a/run_phase13a.py")
    hist_b = json.loads((b2.run_dir / "analysis/convergence.json").read_text())["history"]
    assert b2.table_sha256 == a.table_sha256 and _strip(hist_b) == _strip(hist_a)


def test_stop_on_convergence_false_monitors_to_the_budget(tmp_path, monkeypatch):
    """D-205: with ``stop_on_convergence: false`` a converged checkpoint is recorded but does not end the run."""
    import pytest
    from run_phase13a import git_info
    from ai_core.rl_training.config import TrainingConfigError, resolve_config
    orig = C.ConvergenceMonitor.at_checkpoint
    monkeypatch.setattr(C.ConvergenceMonitor, "at_checkpoint",
                        lambda self, *a, **k: {**orig(self, *a, **k), "converged": True})
    gi = git_info()
    stop = run_training(_cfg(tmp_path / "stop"), git_info=gi, runner_script="scripts/phase13a/run_phase13a.py")
    cfg = _cfg(tmp_path / "go")
    cfg["budget"]["stopping_rule"] = {**RULE, "stop_on_convergence": False}
    go = run_training(cfg, git_info=gi, runner_script="scripts/phase13a/run_phase13a.py")
    assert stop.episodes_completed == 300 and go.episodes_completed == 900
    assert json.loads((go.run_dir / "manifest.json").read_text())["convergence"]["stop_reason"] == "hard_cap"
    assert "stop_on_convergence" not in resolve_config(_cfg(tmp_path))["budget"]["stopping_rule"]   # old hashes kept
    cfg["budget"]["stopping_rule"]["stop_on_convergence"] = "no"
    with pytest.raises(TrainingConfigError):
        resolve_config(cfg)
