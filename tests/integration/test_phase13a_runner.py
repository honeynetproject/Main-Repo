"""Phase 13A M1: the training runner — reproducibility and exact resume (AC-1), exact updates (AC-2a),
global episode numbering, schedules, logging and provenance (spec §6.3-6.7)."""
import json
from pathlib import Path

import pytest

from ai_core.rl.store import load_qtable
from ai_core.rl_training import Runner, resume_latest, run_training, verify_q_updates
from ai_core.rl_training import provenance
from ai_core.rl_training.canonical import sha256_file
from ai_core.rl_training.environments import Phase12ReferenceEnvironment
from ai_core.rl_training.runner import RunError, iter_lines
from ai_core.rl_training.schedules import alpha_for, epsilon_at

EPS = {"kind": "linear_decay", "start": 1.0, "end": 0.05, "decay_episodes": 90}
ALPHA = {"kind": "visit_count", "omega": 0.8}


def cfg(root, **over):
    c = {"schema": "cdp-train-config-v1", "support_model": {"reject_rate": 0.05, "fail_rate": 0.05},
         "learning": {"alpha": ALPHA, "epsilon": EPS}, "budget": {"hard_cap_episodes": 120, "checkpoint_interval": 20},
         "seeds": {"master_seed": 41, "agent_seed": 42}, "metrics": {"window_episodes": 20},
         "output": {"root": str(root)}}
    c.update(over)
    return c


def records(run_dir: Path):
    manifest = json.loads((run_dir / "manifest.json").read_text())
    return [json.loads(l) for seg in manifest["segments"]
            for l in iter_lines(run_dir / "logs" / seg["transitions"]["file"])]


def same(a, b):
    return (a.transition_log_sha256, a.episode_log_sha256, a.table_sha256, a.metrics) == \
           (b.transition_log_sha256, b.episode_log_sha256, b.table_sha256, b.metrics)


@pytest.fixture(scope="module")
def reference(tmp_path_factory):
    return run_training(cfg(tmp_path_factory.mktemp("ref")))


def test_ac1a_two_runs_of_one_configuration_are_identical(reference, tmp_path):
    again = run_training(cfg(tmp_path))
    assert again.run_id == reference.run_id and same(again, reference)
    assert again.status == "completed" and again.episodes_completed == 120


def test_ac1b_interrupted_at_two_checkpoints_and_after_a_crash_equals_the_uninterrupted_run(reference, tmp_path):
    first = run_training(cfg(tmp_path), stop_after_episode=40)
    assert first.status == "interrupted" and first.episodes_completed == 40
    second = resume_latest(cfg(tmp_path), stop_after_episode=80)
    assert second.status == "interrupted" and second.episodes_completed == 80

    def crash(ep):
        if ep == 93:
            raise RuntimeError("injected")
    with pytest.raises(RuntimeError, match="injected"):
        resume_latest(cfg(tmp_path), episode_hook=crash)
    manifest = json.loads((first.run_dir / "manifest.json").read_text())
    assert manifest["status"] == "failed: RuntimeError" and list((first.run_dir / "logs").glob(".*.tmp"))
    final = resume_latest(cfg(tmp_path))
    assert final.status == "completed" and same(final, reference)
    manifest = json.loads((final.run_dir / "manifest.json").read_text())
    assert [r["from_checkpoint"] for r in manifest["resumes"]] == ["ckpt-e0000040", "ckpt-e0000080", "ckpt-e0000080"]
    assert not list((final.run_dir / "logs").glob(".*"))


def test_ac2a_every_update_is_exact_and_the_replay_equals_the_final_table(reference):
    recs = records(reference.run_dir)
    res = verify_q_updates(recs)
    assert res["transitions_verified"] == reference.global_steps == len(recs)
    stored = load_qtable(reference.run_dir / "checkpoints" / "ckpt-e0000120" / "qtable.json")
    assert res["replayed_values"] == stored.table.values_copy() and res["replayed_visits"] == stored.table.visits_copy()


def test_global_numbering_fresh_ledgers_and_schedules(reference):
    recs = records(reference.run_dir)
    eps_idx = sorted({r["episode_index"] for r in recs})
    assert eps_idx == list(range(120))
    assert all(r["episode_id"] == f"{reference.run_id}-e{r['episode_index']:07d}" for r in recs)
    assert [r["global_step"] for r in recs] == list(range(len(recs)))
    starts = [r for r in recs if r["step"] == 0]
    assert len(starts) == 120 and all("baseline_at_first_decision" in r["reward_components"]["reasons"] for r in starts)
    assert all(r["epsilon"] == epsilon_at(EPS, r["episode_index"]) for r in recs)
    visits = {}
    for r in recs:
        n = visits.get((r["state_id"], r["action_id"]), 0)
        assert r["alpha"] == alpha_for(ALPHA, n)                 # alpha set immediately before each update
        visits[(r["state_id"], r["action_id"])] = n + 1


def test_transition_records_carry_the_spec_fields(reference):
    rec = records(reference.run_dir)[5]
    for k in ("episode_index", "outcome", "outcome_code", "profile_before", "profile_after", "budget_before",
              "bootstrap_action", "unsupported_bootstrap", "response_classes", "reaction_rule_ids", "response_regime",
              "selection_mode", "alpha", "epsilon", "gamma", "reward_components"):
        assert k in rec
    assert set(rec["budget_before"]) == {"alignment_remaining", "novelty_remaining", "engagement_paid", "repeat_paid",
                                         "alignment_exhausted", "novelty_exhausted", "engagement_exhausted",
                                         "repeat_floor_reached"}
    closing = [r for r in records(reference.run_dir) if r["terminal_reason"] == "session_closed"]
    assert closing and all(r["outcome"] is None and r["outcome_code"] == "session_closed" and r["reward"] == 0.0
                           for r in closing)


def test_environment_episodes_do_not_depend_on_history():
    env = Phase12ReferenceEnvironment(master_seed=9, run_id="r", max_steps=50, jitter=0.2, compat=False)
    for ep in range(6):
        env.begin(ep)
    late = env.begin(7)
    fresh = Phase12ReferenceEnvironment(master_seed=9, run_id="r", max_steps=50, jitter=0.2, compat=False).begin(7)
    assert (late.scenario.name, late.episode_id, late.first.build.observation, late.first.facts) == \
           (fresh.scenario.name, fresh.episode_id, fresh.first.build.observation, fresh.first.facts)


def test_compressed_logs_have_the_same_content_and_identity(reference, tmp_path):
    gz = run_training(cfg(tmp_path, logging={"compress": True}))
    assert gz.run_id == reference.run_id and same(gz, reference)
    assert all(p.name.endswith(".jsonl.gz") for p in (gz.run_dir / "logs").iterdir())


def test_manifest_and_checksums(reference):
    m = json.loads((reference.run_dir / "manifest.json").read_text())
    assert m["status"] == "completed" and m["config_sha256"] == reference.config_sha256
    assert m["source_sha256"]["ai_core/rl/agent.py"] == "6e59fea93d51d28e85b7ccf0103159757baee55fea6ac491b148c89da732d9cb"
    assert "ai_core/rl_training/runner.py" in m["source_sha256"] and "ai_core/rl/intent_reward.py" in m["source_sha256"]
    assert m["contracts"]["state_encoding"]["n_states"] == 144 and m["contracts"]["reward"]["version"] == "cdp-reward-v1"
    assert m["git"]["commit"] is None and m["final_bundle_ineligible_reasons"]
    assert len(m["checkpoints"]) == 6 and m["transition_log_sha256"] == reference.transition_log_sha256
    for line in (reference.run_dir / "SHA256SUMS").read_text().splitlines():
        sha, name = line.split("  ", 1)
        assert sha256_file(reference.run_dir / name) == sha
    state = json.loads((reference.run_dir / "checkpoints/ckpt-e0000120/state.json").read_text())
    assert state["deployable"] is False and len(state["agent_rng"]["internal"]) == 625


def test_runs_are_never_overwritten_and_resume_refuses_bad_input(reference, tmp_path):
    with pytest.raises(RunError, match="already exists"):
        run_training(cfg(reference.run_dir.parent))
    with pytest.raises(RunError, match="already complete"):
        resume_latest(cfg(reference.run_dir.parent))
    run_training(cfg(tmp_path), stop_after_episode=60)
    run_dir = Runner(cfg(tmp_path)).run_dir
    with pytest.raises(RunError, match="latest checkpoint"):
        run_training(cfg(tmp_path), resume_from=run_dir / "checkpoints" / "ckpt-e0000040")
    seg = sorted((run_dir / "logs").glob("transitions-*"))[0]
    original = seg.read_bytes()
    seg.write_bytes(original + b"\n")
    with pytest.raises(RunError, match="changed since the checkpoint"):
        resume_latest(cfg(tmp_path))
    seg.write_bytes(original)
    stray = run_dir / "logs" / "transitions-e9999999-e9999999.jsonl"
    stray.write_text("")
    with pytest.raises(RunError, match="differ from the checkpoint"):
        resume_latest(cfg(tmp_path))
    stray.unlink()


def test_resume_refuses_changed_source_code(tmp_path, monkeypatch):
    run_training(cfg(tmp_path), stop_after_episode=20)
    real = provenance.source_sha256

    def changed(root=provenance.ROOT, extra=()):
        out = real(root, extra)
        out["ai_core/rl_training/runner.py"] = "0" * 64
        return out
    monkeypatch.setattr("ai_core.rl_training.runner.source_sha256", changed)
    with pytest.raises(RunError, match="source files differ"):
        resume_latest(cfg(tmp_path))


def test_stop_after_must_be_a_checkpoint_boundary(tmp_path):
    with pytest.raises(RunError, match="boundary"):
        run_training(cfg(tmp_path), stop_after_episode=30)
