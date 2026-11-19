"""Phase 13A M1: compatibility mode reproduces the approved Phase 12 run (spec §6.8, AC-2a, D-144).

C0, seed 20261116, 1,000 episodes: the runner's final table must be ``b3adf597...`` and the Phase 12
projection of its log must hash to ``15f46835...`` (the Phase 12 log). Equal hashes mean byte-identical
records, so this proves the new loop computes the same updates as the approved simulator. The claim
covers this one recorded trajectory only (no paired roll-outs under other actions).
"""
import json
from pathlib import Path

import pytest

from ai_core.rl_training import COMPAT_ANCHOR, TrainingConfigError, run_training, verify_q_updates
from ai_core.rl_training.environments import Phase12ReferenceEnvironment
from ai_core.rl_training.runner import RunError, iter_lines

ROOT = Path(__file__).resolve().parents[2]
CONFIG = json.loads((ROOT / "scripts/phase13a/configs/compat_c0_20261116.json").read_text())


@pytest.fixture(scope="module")
def compat_run(tmp_path_factory):
    root = tmp_path_factory.mktemp("compat")
    return run_training({**CONFIG, "output": {"root": str(root)}})


def test_compat_reproduces_the_phase12_anchor(compat_run):
    assert compat_run.status == "completed" and compat_run.episodes_completed == 1000
    assert compat_run.table_sha256 == COMPAT_ANCHOR["table_sha256"] == \
        "b3adf597f63a7740623e653ea10c9f222cfc1c5ec41d87476ed961b62b6fa7a4"
    assert compat_run.compat["phase12_log_sha256"] == COMPAT_ANCHOR["log_sha256"] == \
        "15f46835f9b6a10f5380b47b8c81edf13a3f8fe71c7b39aa82f271c26addc75c"
    assert compat_run.compat["matches_anchor"] is True
    assert json.loads((compat_run.run_dir / "manifest.json").read_text())["compat"]["matches_anchor"] is True


def test_compat_log_is_one_segment_and_every_update_is_exact(compat_run):
    manifest = json.loads((compat_run.run_dir / "manifest.json").read_text())
    assert len(manifest["segments"]) == 1 and len(manifest["checkpoints"]) == 1
    seg = manifest["segments"][0]
    recs = [json.loads(l) for l in iter_lines(compat_run.run_dir / "logs" / seg["transitions"]["file"])]
    assert len(recs) == compat_run.global_steps == 5625
    assert verify_q_updates(recs)["transitions_verified"] == 5625
    assert recs[0]["episode_id"] == "ep-20261116-00000" and recs[-1]["episode_index"] == 999


def test_compat_runs_cannot_be_checkpointed_or_resumed(compat_run, tmp_path):
    with pytest.raises(TrainingConfigError, match="one segment"):
        run_training({**CONFIG, "budget": {**CONFIG["budget"], "checkpoint_interval": 100},
                      "output": {"root": str(tmp_path)}})
    ckpt = compat_run.run_dir / "checkpoints" / "ckpt-e0001000"
    with pytest.raises(RunError, match="cannot be resumed"):
        run_training({**CONFIG, "output": {"root": str(compat_run.run_dir.parent)}}, resume_from=ckpt)


def test_compat_environment_refuses_out_of_order_episodes():
    env = Phase12ReferenceEnvironment(master_seed=1, run_id="x", max_steps=50, jitter=0.2, compat=True)
    env.begin(0)
    with pytest.raises(RuntimeError, match="in order"):
        env.begin(2)


def test_a_compat_run_with_other_parameters_makes_no_anchor_claim(tmp_path):
    r = run_training({**CONFIG, "budget": {**CONFIG["budget"], "hard_cap_episodes": 16},
                      "output": {"root": str(tmp_path)}})
    assert r.compat["anchor"] is None and r.compat["matches_anchor"] is None
