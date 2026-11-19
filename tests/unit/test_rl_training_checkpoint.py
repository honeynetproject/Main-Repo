"""Phase 13A M1: checkpoint round trip and refusal on every mismatch (spec §6.5); nothing is repaired."""
import json

import pytest

from ai_core.rl.agent import LearningParams, QTable
from ai_core.rl.store import build_payload
from ai_core.rl_training.canonical import canonical_bytes, sha256_bytes, sha256_file
from ai_core.rl_training.checkpoint import (CheckpointError, checkpoint_name, load_checkpoint, write_checkpoint)

CFG, SRC = "c" * 64, {"ai_core/rl/agent.py": "a" * 64}
PARAMS = LearningParams(alpha=0.25, gamma=0.9, epsilon=0.3)


def table():
    values = [[0.0] * 9 for _ in range(144)]
    visits = [[0] * 9 for _ in range(144)]
    values[5][2], visits[5][2] = 1.5, 3
    return QTable(values, visits)


def write(tmp_path, episode_index=40, **state):
    base = {"config_sha256": CFG, "episode_index": episode_index, "source_sha256": SRC, "params": PARAMS.to_dict(),
            "global_step": 123}
    return write_checkpoint(tmp_path, episode_index=episode_index, table=table(), params=PARAMS,
                            state={**base, **state}, metrics={"episode_index": episode_index})


def resum(path):
    files = ("metrics.json", "qtable.json", "state.json")
    (path / "SHA256SUMS").write_text("".join(f"{sha256_file(path / f)}  {f}\n" for f in files))


def edit_state(path, **changes):
    state = json.loads((path / "state.json").read_text())
    state.update(changes)
    (path / "state.json").write_text(json.dumps(state))
    resum(path)


def test_round_trip(tmp_path):
    path, sha = write(tmp_path)
    assert path.name == checkpoint_name(40) == "ckpt-e0000040"
    loaded = load_checkpoint(path, config_sha256=CFG, source_sha256=SRC)
    assert loaded.sha256 == sha == sha256_bytes((path / "SHA256SUMS").read_bytes())
    assert loaded.state["deployable"] is False and loaded.state["global_step"] == 123
    assert loaded.stored.table == table() and loaded.stored.params == PARAMS
    assert not list(tmp_path.glob(".*"))                       # no temporary directory left behind


def test_checkpoints_are_never_overwritten(tmp_path):
    write(tmp_path)
    with pytest.raises(CheckpointError):
        write(tmp_path)


def test_refuses_a_changed_file(tmp_path):
    path, _ = write(tmp_path)
    (path / "metrics.json").write_text('{"episode_index": 41}\n')
    with pytest.raises(CheckpointError, match="checksum"):
        load_checkpoint(path, config_sha256=CFG, source_sha256=SRC)


@pytest.mark.parametrize("kwargs, fragment", [
    ({"config_sha256": "d" * 64, "source_sha256": SRC}, "different configuration"),
    ({"config_sha256": CFG, "source_sha256": {"ai_core/rl/agent.py": "b" * 64}}, "source files differ"),
    ({"config_sha256": CFG, "source_sha256": {**SRC, "ai_core/rl_training/runner.py": "e" * 64}}, "source files differ"),
])
def test_refuses_another_configuration_or_code(tmp_path, kwargs, fragment):
    path, _ = write(tmp_path)
    with pytest.raises(CheckpointError, match=fragment):
        load_checkpoint(path, **kwargs)


@pytest.mark.parametrize("changes, fragment", [
    ({"deployable": True}, "non-deployable"),
    ({"format": "other"}, "cdp-train-checkpoint-v1"),
    ({"episode_index": 41}, "directory name"),
    ({"params": {"alpha": 0.5, "gamma": 0.9, "epsilon": 0.3}}, "params differ"),
])
def test_refuses_inconsistent_state_even_with_matching_sums(tmp_path, changes, fragment):
    path, _ = write(tmp_path)
    edit_state(path, **changes)
    with pytest.raises(CheckpointError, match=fragment):
        load_checkpoint(path, config_sha256=CFG, source_sha256=SRC)


def test_refuses_an_incompatible_action_registry(tmp_path):
    path, _ = write(tmp_path)
    payload = build_payload(table(), PARAMS)
    payload["actions"]["items"][3]["description"] = "changed"
    payload.pop("sha256")
    payload["sha256"] = sha256_bytes(canonical_bytes(payload))
    (path / "qtable.json").write_bytes(canonical_bytes(payload) + b"\n")
    resum(path)
    with pytest.raises(CheckpointError, match="QTableIncompatibleError"):
        load_checkpoint(path, config_sha256=CFG, source_sha256=SRC)


@pytest.mark.parametrize("sums", ["", "x  qtable.json\n", "{q}  qtable.json\n{s}  state.json\n"])
def test_refuses_missing_or_malformed_sums(tmp_path, sums):
    path, _ = write(tmp_path)
    (path / "SHA256SUMS").write_text(sums.format(q=sha256_file(path / "qtable.json"),
                                                 s=sha256_file(path / "state.json")))
    with pytest.raises(CheckpointError):
        load_checkpoint(path, config_sha256=CFG, source_sha256=SRC)
