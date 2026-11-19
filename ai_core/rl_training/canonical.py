"""Phase 13A: canonical JSON and hashing helpers shared by the training package.

Canonical JSON is the project's form (sorted keys, no whitespace, ASCII, no NaN or infinity), the
same as ``ai_core/rl/store.py`` and the Phase 11/12 transition logs, so hashes are comparable.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def canonical_line(record: Mapping) -> bytes:
    """One JSONL line, byte-identical to the Phase 11/12 simulator's ``_line``."""
    return canonical_bytes(record) + b"\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_json(obj: Any) -> str:
    return sha256_bytes(canonical_bytes(obj))


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fsync_dir(directory: Path) -> None:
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


def atomic_write_bytes(path, data: bytes) -> None:
    """Write via a temporary file in the same directory, fsync, then ``os.replace``."""
    path = Path(path)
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
    fsync_dir(path.parent)


def write_json(path, obj: Any, *, indent: bool = True) -> None:
    data = (json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) if indent else canonical_bytes(obj).decode())
    atomic_write_bytes(path, data.encode("ascii") + b"\n")


def read_json(path) -> Any:
    def _reject(name):
        raise ValueError(f"non-finite JSON constant {name}")
    return json.loads(Path(path).read_bytes().decode("ascii"), parse_constant=_reject)
