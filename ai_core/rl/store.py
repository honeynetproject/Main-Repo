"""Phase 11: Q-table persistence as a versioned, checksummed JSON file (D-104).

File format ``cdp-qtable`` version 1: one JSON object holding the state encoding, the action
registry, the learning parameters, the 144 x 9 values, the visit counts, created/updated times and
``sha256``, the SHA-256 of the canonical JSON of every other field. Python floats survive the round
trip exactly. No session text, credentials or other secrets are stored.

Writes are atomic: the data goes to a temporary file in the same directory, which is flushed and
fsynced and then replaces the target with ``os.replace``; the directory is fsynced afterwards. If
anything fails, the previous file is left as it was and the temporary file is removed.

Loading never repairs anything. It raises ``QTableMissingError`` (no file), ``QTableCorruptError``
(unreadable, checksum mismatch, wrong shape, non-finite or wrongly typed values) or
``QTableIncompatibleError`` (different format version, state encoding or action registry). A new
table is created only by ``load_or_create`` and only when no file exists.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Optional

from ai_core.observations.encoder import N_STATES, encoding_spec

from .actions import N_ACTIONS, REGISTRY, ActionRegistry
from .agent import LearningParams, QLearningValueError, QTable

FORMAT = "cdp-qtable"
FORMAT_VERSION = 1
DEFAULT_FILE_NAME = "qtable.json"
MAX_FILE_BYTES = 8 * 1024 * 1024       # a valid file is about 30 KB; anything far larger is not ours
_KEYS = {"format", "format_version", "state_encoding", "actions", "params", "q_values", "visit_counts",
         "created_at_utc", "updated_at_utc", "sha256"}


class QTableStoreError(Exception):
    """Base class for Q-table persistence errors."""


class QTableMissingError(QTableStoreError):
    pass


class QTableCorruptError(QTableStoreError):
    pass


class QTableIncompatibleError(QTableStoreError):
    pass


@dataclass(frozen=True)
class StoredQTable:
    table: QTable
    params: LearningParams
    created_at_utc: str
    updated_at_utc: str
    sha256: str


def default_qtable_path(env: Optional[Mapping[str, str]] = None) -> Path:
    """``$STATE_DIR/qtable.json``; STATE_DIR defaults to ``data/app/state`` (git-ignored; compose mounts it)."""
    env = os.environ if env is None else env
    return Path(env.get("STATE_DIR", "data/app/state")) / env.get("QTABLE_FILE", DEFAULT_FILE_NAME)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def payload_sha256(payload: Mapping) -> str:
    """SHA-256 of the canonical JSON of every field except ``sha256``."""
    return hashlib.sha256(_canonical({k: v for k, v in payload.items() if k != "sha256"})).hexdigest()


def table_sha256(table: QTable, params: LearningParams, registry: ActionRegistry = REGISTRY) -> str:
    """Content hash of a table, independent of timestamps (used to compare runs)."""
    return hashlib.sha256(_canonical({"state_encoding": encoding_spec(), "actions": registry.snapshot(),
                                      "params": params.to_dict(), "q_values": table.values_copy(),
                                      "visit_counts": table.visits_copy()})).hexdigest()


def build_payload(table: QTable, params: LearningParams, *, registry: ActionRegistry = REGISTRY,
                  created_at_utc: Optional[str] = None, updated_at_utc: Optional[str] = None) -> dict:
    if not isinstance(table, QTable) or not isinstance(params, LearningParams):
        raise TypeError("build_payload needs a QTable and LearningParams")
    now = _now()
    payload = {"format": FORMAT, "format_version": FORMAT_VERSION, "state_encoding": encoding_spec(),
               "actions": registry.snapshot(), "params": params.to_dict(), "q_values": table.values_copy(),
               "visit_counts": table.visits_copy(), "created_at_utc": created_at_utc or now,
               "updated_at_utc": updated_at_utc or now}
    payload["sha256"] = payload_sha256(payload)
    return payload


def _fsync_dir(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def save_qtable(path, table: QTable, params: LearningParams, *, registry: ActionRegistry = REGISTRY,
                created_at_utc: Optional[str] = None, updated_at_utc: Optional[str] = None) -> str:
    """Atomically write the table. Returns the payload checksum. The previous file survives any failure."""
    path = Path(path)
    payload = build_payload(table, params, registry=registry, created_at_utc=created_at_utc,
                            updated_at_utc=updated_at_utc)
    data = _canonical(payload) + b"\n"         # validated (finite, allow_nan=False) before touching disk
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    _fsync_dir(path.parent)
    return payload["sha256"]


def _reject_constant(name):
    raise ValueError(f"non-finite JSON constant {name}")


def load_qtable(path, *, registry: ActionRegistry = REGISTRY) -> StoredQTable:
    path = Path(path)
    if not path.is_file():
        raise QTableMissingError(f"no Q-table at {path}")
    try:
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise QTableCorruptError(f"file too large ({size} bytes)")
        data = json.loads(path.read_bytes().decode("ascii"), parse_constant=_reject_constant)
    except QTableCorruptError:
        raise
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as e:
        raise QTableCorruptError(f"unreadable Q-table file: {type(e).__name__}") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise QTableCorruptError("not a cdp-qtable file")
    if data.get("format_version") != FORMAT_VERSION or isinstance(data.get("format_version"), bool):
        raise QTableIncompatibleError(f"format_version {data.get('format_version')!r} is not {FORMAT_VERSION}")
    if set(data) != _KEYS:
        raise QTableCorruptError("unexpected or missing fields")
    try:
        expected = payload_sha256(data)
    except (ValueError, TypeError):            # e.g. 1e400 parses to inf, which has no canonical JSON
        raise QTableCorruptError("non-finite or unserialisable value") from None
    if not isinstance(data["sha256"], str) or expected != data["sha256"]:
        raise QTableCorruptError("checksum mismatch")
    if data["state_encoding"] != encoding_spec():
        raise QTableIncompatibleError("state encoding differs from this code's cdp-state encoding")
    if data["actions"] != registry.snapshot():
        raise QTableIncompatibleError("action registry differs from this code's registry")
    try:
        params = LearningParams(**data["params"]) if isinstance(data["params"], dict) else None
        if params is None or set(data["params"]) != {"alpha", "gamma", "epsilon"}:
            raise QTableCorruptError("invalid params")
        values = data["q_values"]
        if not (isinstance(values, list) and len(values) == N_STATES
                and all(isinstance(r, list) and len(r) == N_ACTIONS for r in values)):
            raise QTableCorruptError(f"q_values must be {N_STATES} x {N_ACTIONS}")
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                   for r in values for v in r):
            raise QTableCorruptError("q_values must be finite numbers")
        table = QTable([[float(v) for v in r] for r in values], data["visit_counts"])
    except (QLearningValueError, TypeError) as e:
        raise QTableCorruptError(f"invalid contents: {e}") from None
    for k in ("created_at_utc", "updated_at_utc"):
        if not isinstance(data[k], str) or not data[k]:
            raise QTableCorruptError(f"{k} must be a non-empty string")
    return StoredQTable(table, params, data["created_at_utc"], data["updated_at_utc"], data["sha256"])


def load_or_create(path, params: LearningParams, *, registry: ActionRegistry = REGISTRY) -> StoredQTable:
    """Load the table, or return a new all-zero table when (and only when) no file exists.
    Nothing is written; call ``save_qtable`` to persist. Corrupt or incompatible files still raise."""
    try:
        return load_qtable(path, registry=registry)
    except QTableMissingError:
        now = _now()
        table = QTable()
        return StoredQTable(table, params, now, now, payload_sha256(build_payload(table, params, registry=registry,
                                                                                created_at_utc=now,
                                                                                updated_at_utc=now)))
