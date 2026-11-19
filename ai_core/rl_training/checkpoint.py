"""Phase 13A (spec §6.5, D-144): training checkpoints at episode boundaries.

``checkpoints/ckpt-e<NNNNNNN>/`` where NNNNNNN is the number of completed episodes (the global index
of the next episode to run):

* ``qtable.json``  cdp-qtable v1 via ``save_qtable``, with the *current training* params; a training
  checkpoint, never deployable (D-143);
* ``state.json``   episode index, global step, schedule position, the agent generator state, the
  cumulative metrics, the log segments so far, ``config_sha256``, the source hashes, the previous
  checkpoint's hash and ``"deployable": false``;
* ``metrics.json`` the per-checkpoint metrics (frozen validation metrics are added in M2);
* ``SHA256SUMS``   checksums of the three files. The checkpoint's hash is the SHA-256 of this file.

A checkpoint is written into a temporary directory and renamed into place, so a crash never
leaves a half-written checkpoint. Loading verifies every checksum, the configuration hash, the
source hashes, the state encoding and the action registry (via ``load_qtable``), and refuses on
any mismatch. Nothing is ever repaired (D-104 spirit).
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from ai_core.rl.agent import LearningParams
from ai_core.rl.store import QTableStoreError, StoredQTable, load_qtable, save_qtable

from .canonical import atomic_write_bytes, read_json, sha256_bytes, sha256_file, write_json

CHECKPOINT_FORMAT = "cdp-train-checkpoint-v1"
FILES = ("metrics.json", "qtable.json", "state.json")


class CheckpointError(RuntimeError):
    """A checkpoint is missing, corrupt, or belongs to another configuration or code version."""


def checkpoint_name(episode_index: int) -> str:
    return f"ckpt-e{episode_index:07d}"


@dataclass(frozen=True)
class LoadedCheckpoint:
    path: Path
    sha256: str
    state: dict
    stored: StoredQTable


def write_checkpoint(checkpoints_dir: Path, *, episode_index: int, table, params: LearningParams, state: dict,
                     metrics: dict) -> tuple:
    """Write a checkpoint; returns (path, checkpoint_sha256)."""
    checkpoints_dir = Path(checkpoints_dir)
    final = checkpoints_dir / checkpoint_name(episode_index)
    if final.exists():
        raise CheckpointError(f"{final} already exists; checkpoints are never overwritten")
    tmp = checkpoints_dir / f".{final.name}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)               # our own unfinished checkpoint from an interrupted write
    tmp.mkdir(parents=True)
    save_qtable(tmp / "qtable.json", table, params)
    write_json(tmp / "state.json", {**state, "format": CHECKPOINT_FORMAT, "deployable": False})
    write_json(tmp / "metrics.json", metrics)
    sums = "".join(f"{sha256_file(tmp / f)}  {f}\n" for f in FILES).encode("ascii")
    atomic_write_bytes(tmp / "SHA256SUMS", sums)
    os.rename(tmp, final)
    return final, sha256_bytes(sums)


def _parse_sums(path: Path) -> dict:
    try:
        text = path.read_bytes().decode("ascii")
    except (OSError, UnicodeDecodeError) as e:
        raise CheckpointError(f"unreadable SHA256SUMS: {type(e).__name__}") from None
    out = {}
    for line in text.splitlines():
        parts = line.split("  ")
        if len(parts) != 2 or len(parts[0]) != 64:
            raise CheckpointError("malformed SHA256SUMS line")
        out[parts[1]] = parts[0]
    return out


def load_checkpoint(path, *, config_sha256: str, source_sha256: Mapping[str, str]) -> LoadedCheckpoint:
    path = Path(path)
    sums_path = path / "SHA256SUMS"
    if not sums_path.is_file():
        raise CheckpointError(f"{path} has no SHA256SUMS")
    sums = _parse_sums(sums_path)
    if set(sums) != set(FILES):
        raise CheckpointError(f"SHA256SUMS must list exactly {list(FILES)}")
    for name, expected in sums.items():
        f = path / name
        if not f.is_file() or sha256_file(f) != expected:
            raise CheckpointError(f"checksum mismatch for {name}")
    try:
        state = read_json(path / "state.json")
    except (OSError, ValueError) as e:
        raise CheckpointError(f"unreadable state.json: {type(e).__name__}") from None
    if not isinstance(state, dict) or state.get("format") != CHECKPOINT_FORMAT:
        raise CheckpointError("not a cdp-train-checkpoint-v1 state")
    if state.get("deployable") is not False:
        raise CheckpointError("a training checkpoint must be marked non-deployable")
    if state.get("config_sha256") != config_sha256:
        raise CheckpointError("the checkpoint belongs to a different configuration")
    if state.get("source_sha256") != dict(source_sha256):
        changed = sorted(set(state.get("source_sha256") or {}) ^ set(source_sha256)
                         | {k for k, v in (state.get("source_sha256") or {}).items() if source_sha256.get(k) != v})
        raise CheckpointError(f"source files differ from the checkpoint's code: {changed}")
    if path.name != checkpoint_name(state.get("episode_index", -1)):
        raise CheckpointError("the checkpoint directory name does not match its episode index")
    try:
        stored = load_qtable(path / "qtable.json")
    except QTableStoreError as e:
        raise CheckpointError(f"qtable.json rejected: {type(e).__name__}: {e}") from None
    if stored.params.to_dict() != state.get("params"):
        raise CheckpointError("qtable.json params differ from state.json")
    return LoadedCheckpoint(path, sha256_bytes(sums_path.read_bytes()), state, stored)
