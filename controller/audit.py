"""Phase 13: append-only audit records of controller requests and results (D-031: stored separately).

Records hold identifiers, action and profile names, statuses, reason and result codes and
timestamps only. The controller never puts command text, credentials or session content in a
record: every free string it accepts must match ``SAFE_CODE_RE``, and adapter detail text is the
adapter's own short printable message.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import List, Mapping, Optional, Protocol, runtime_checkable

SAFE_CODE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
DEFAULT_AUDIT_FILE = "controller_actions.jsonl"


def safe_code(value) -> bool:
    return isinstance(value, str) and SAFE_CODE_RE.match(value) is not None


def default_audit_path(env: Optional[Mapping[str, str]] = None) -> Path:
    """``$STATE_DIR/controller/controller_actions.jsonl``; STATE_DIR defaults to ``data/app/state`` (git-ignored)."""
    env = os.environ if env is None else env
    return Path(env.get("STATE_DIR", "data/app/state")) / "controller" / env.get("CONTROLLER_AUDIT_FILE",
                                                                                 DEFAULT_AUDIT_FILE)


def encode_record(record: Mapping) -> str:
    """One canonical JSON line: sorted keys, ASCII only, no NaN."""
    return json.dumps(dict(record), sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":")) + "\n"


@runtime_checkable
class AuditSink(Protocol):
    def append(self, record: Mapping) -> None: ...


class MemoryAuditSink:
    """Keeps the decoded records in memory (tests, offline scripts)."""

    def __init__(self):
        self.records: List[dict] = []

    def append(self, record: Mapping) -> None:
        self.records.append(json.loads(encode_record(record)))


class JsonlAuditSink:
    """Appends one JSON line per record to a file; never reads or rewrites it.

    Each line is flushed and fsynced before ``append`` returns (audit F-10), so an acknowledged
    record survives a power failure. ``fsync=False`` is for bulk offline use only."""

    def __init__(self, path, *, fsync: bool = True):
        self.path = Path(path)
        self.fsync = fsync

    def append(self, record: Mapping) -> None:
        line = encode_record(record)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="ascii") as f:
            f.write(line)
            f.flush()
            if self.fsync:
                os.fsync(f.fileno())
