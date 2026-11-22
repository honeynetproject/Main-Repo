"""Phase 11 v2: Q-table persistence ``cdp-adaptive-qtable-v1``, checkpoints, rollback and bundles
``cdp-adaptive-bundle-v1`` (RL_ADAPTIVE_AGENT §6; D-216, D-253). Standard library only.

Layout under ``$STATE_DIR/adaptive/``: ``qtable.json`` (the live table), ``checkpoints/<UTC>-<sha12>.json``,
``rollback.log`` (one JSON line per rollback) and ``.writer.lock``. A table document holds the state, action, reward
and agent versions, the agent configuration and its SHA-256, the update counter, Q-values and visits per reached
state, and ``payload_sha256`` over everything else (canonical JSON). Writes are atomic: temporary file in the same
directory, fsync, rename, directory fsync. Loading refuses a bad checksum, a version that differs from the running
code, or malformed content. One writer: the live process holds ``WriterLock`` while it runs, and ``rollback`` takes
the same lock without waiting, so it refuses to run while ai-core is up.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Optional

from .actions import N_ACTIONS, REGISTRY_VERSION
from .agent import AGENT_VERSION, REWARD_VERSION, AdaptiveAgent, AgentConfig, AgentError, canonical_json
from .state import N_STATES, STATE_VERSION

QTABLE_FORMAT = "cdp-adaptive-qtable-v1"
BUNDLE_FORMAT = "cdp-adaptive-bundle-v1"
VERSIONS = {"state": STATE_VERSION, "actions": REGISTRY_VERSION, "reward": REWARD_VERSION, "agent": AGENT_VERSION}
CHECKPOINT_EVERY = 200                       # updates (provisional K, RL_ADAPTIVE_AGENT §6)
TABLE_FILE, MANIFEST_FILE = "qtable.json", "manifest.json"
PROVENANCE_KEYS = ("commit", "persona_set", "seeds", "episodes")
_DOC_KEYS = {"format", "versions", "config", "config_sha256", "counters", "states", "payload_sha256"}


class StoreError(Exception):
    pass


class CorruptError(StoreError):
    pass


class IncompatibleError(StoreError):
    pass


def adaptive_dir(env: Mapping = os.environ) -> Path:
    return Path(env.get("STATE_DIR", "data/app/state")) / "adaptive"


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def to_document(agent: AdaptiveAgent) -> dict:
    doc = {"format": QTABLE_FORMAT, "versions": dict(VERSIONS), "config": agent.config.to_dict(),
           "config_sha256": agent.config.sha256(), "counters": {"updates": agent.updates},
           "states": {str(s): {"q": agent.q[s], "n": agent.n[s]} for s in sorted(agent.q)}}
    doc["payload_sha256"] = hashlib.sha256(canonical_json(doc)).hexdigest()
    return doc


def _check_state(sid: str, entry) -> None:
    if not (sid.isdigit() and str(int(sid)) == sid and int(sid) < N_STATES):
        raise CorruptError(f"bad state id {sid!r}")
    if not isinstance(entry, dict) or set(entry) != {"q", "n"}:
        raise CorruptError(f"state {sid}: expected q and n")
    q, n = entry["q"], entry["n"]
    if not (isinstance(q, list) and len(q) == N_ACTIONS and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in q)):
        raise CorruptError(f"state {sid}: q must be {N_ACTIONS} finite numbers")
    if not (isinstance(n, list) and len(n) == N_ACTIONS and all(
            isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in n)):
        raise CorruptError(f"state {sid}: n must be {N_ACTIONS} non-negative ints")


def from_document(doc, *, expected_config_sha256: Optional[str] = None) -> AdaptiveAgent:
    if not isinstance(doc, dict) or set(doc) != _DOC_KEYS or doc["format"] != QTABLE_FORMAT:
        raise CorruptError(f"not a {QTABLE_FORMAT} document")
    body = {k: v for k, v in doc.items() if k != "payload_sha256"}
    try:
        ok = hashlib.sha256(canonical_json(body)).hexdigest() == doc["payload_sha256"]
    except (TypeError, ValueError) as e:
        raise CorruptError(f"unhashable content: {e}") from None
    if not ok:
        raise CorruptError("payload_sha256 mismatch")
    if doc["versions"] != VERSIONS:
        raise IncompatibleError(f"versions {doc['versions']} differ from the running code's {VERSIONS}")
    try:
        config = AgentConfig(**doc["config"])
    except (TypeError, AgentError) as e:
        raise CorruptError(f"bad config: {e}") from None
    if config.sha256() != doc["config_sha256"]:
        raise CorruptError("config_sha256 does not match the config")
    if expected_config_sha256 is not None and doc["config_sha256"] != expected_config_sha256:
        raise IncompatibleError("the table was written under a different agent configuration")
    updates = doc["counters"].get("updates") if isinstance(doc["counters"], dict) else None
    if not isinstance(updates, int) or isinstance(updates, bool) or updates < 0 or not isinstance(doc["states"], dict):
        raise CorruptError("bad counters or states")
    for sid, entry in doc["states"].items():
        _check_state(sid, entry)
    states = doc["states"]
    return AdaptiveAgent(config, q={int(s): [float(v) for v in e["q"]] for s, e in states.items()},
                         n={int(s): e["n"] for s, e in states.items()}, updates=updates)


def _read(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_bytes())
    except FileNotFoundError:
        raise
    except (OSError, ValueError) as e:
        raise CorruptError(f"{path}: {e}") from None


def load(path: Path, *, expected_config_sha256: Optional[str] = None,
         expected_file_sha256: Optional[str] = None) -> AdaptiveAgent:
    """``expected_file_sha256`` pins an exact file (act-frozen, RL_ADAPTIVE_AGENT §6)."""
    if expected_file_sha256 is not None and file_sha256(path) != expected_file_sha256:
        raise IncompatibleError(f"{path} is not the pinned file")
    return from_document(_read(path), expected_config_sha256=expected_config_sha256)


def atomic_write(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    dfd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _encode(doc: dict) -> bytes:
    return json.dumps(doc, indent=1, sort_keys=True, allow_nan=False).encode() + b"\n"


def save(agent: AdaptiveAgent, path: Path) -> dict:
    doc = to_document(agent)
    atomic_write(path, _encode(doc))
    return doc


def checkpoint(agent: AdaptiveAgent, adir: Path) -> Path:
    doc = to_document(agent)
    path = Path(adir) / "checkpoints" / f"{_utc()}-{doc['payload_sha256'][:12]}.json"
    atomic_write(path, _encode(doc))
    return path


def checkpoint_due(agent: AdaptiveAgent) -> bool:
    """Every ``CHECKPOINT_EVERY`` updates; the live loop also checkpoints at every mode change."""
    return agent.updates > 0 and agent.updates % CHECKPOINT_EVERY == 0


def list_checkpoints(adir: Path) -> list:
    out = []
    for p in sorted((Path(adir) / "checkpoints").glob("*.json")):
        try:
            a = load(p)
            out.append({"name": p.name, "ok": True, "updates": a.updates, "states": len(a.q),
                        "file_sha256": file_sha256(p)})
        except (StoreError, OSError) as e:
            out.append({"name": p.name, "ok": False, "error": str(e)})
    return out


class WriterLock:
    """Exclusive, non-blocking lock on ``<adaptive dir>/.writer.lock``; released on close or process exit."""

    def __init__(self, adir: Path):
        Path(adir).mkdir(parents=True, exist_ok=True)
        self._fh = open(Path(adir) / ".writer.lock", "a")
        try:
            fcntl.flock(self._fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._fh.close()
            raise StoreError("another process holds the adaptive writer lock (is ai-core running?)") from None

    def close(self) -> None:
        self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def rollback(adir: Path, name: str) -> dict:
    """Validated copy of ``checkpoints/<name>`` over the live table, recorded in ``rollback.log``."""
    adir = Path(adir)
    if Path(name).name != name or not name.endswith(".json"):
        raise StoreError("give a checkpoint file name from the checkpoints directory")
    src = adir / "checkpoints" / name
    agent = load(src)
    with WriterLock(adir):
        live = adir / TABLE_FILE
        record = {"at": datetime.now(timezone.utc).isoformat(), "checkpoint": name, "updates": agent.updates,
                  "checkpoint_file_sha256": file_sha256(src),
                  "previous_file_sha256": file_sha256(live) if live.is_file() else None}
        atomic_write(live, src.read_bytes())
        with open(adir / "rollback.log", "a") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
    return record


def export_bundle(source: Path, out_dir: Path, provenance: Mapping) -> dict:
    if set(provenance) != set(PROVENANCE_KEYS):
        raise StoreError(f"provenance must give exactly {PROVENANCE_KEYS}")
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise StoreError(f"{out_dir} is not empty")
    doc = _read(source)
    from_document(doc)
    data = Path(source).read_bytes()
    manifest = {"format": BUNDLE_FORMAT, "qtable_format": QTABLE_FORMAT, "versions": dict(VERSIONS),
                "provenance": dict(provenance), "configuration": doc["config"], "config_sha256": doc["config_sha256"],
                "updates": doc["counters"]["updates"], "sha256sums": {TABLE_FILE: hashlib.sha256(data).hexdigest()},
                "created_at": datetime.now(timezone.utc).isoformat()}
    atomic_write(out_dir / TABLE_FILE, data)
    atomic_write(out_dir / MANIFEST_FILE, json.dumps(manifest, indent=1, sort_keys=True).encode() + b"\n")
    return manifest


def validate_bundle(bundle_dir: Path):
    """``(agent, manifest)`` if every version field matches the running code and every hash checks out."""
    bundle_dir = Path(bundle_dir)
    m = _read(bundle_dir / MANIFEST_FILE)
    if not isinstance(m, dict) or m.get("format") != BUNDLE_FORMAT or m.get("qtable_format") != QTABLE_FORMAT:
        raise CorruptError(f"not a {BUNDLE_FORMAT} manifest")
    if m.get("versions") != VERSIONS:
        raise IncompatibleError(f"bundle versions {m.get('versions')} differ from the running code's {VERSIONS}")
    if not isinstance(m.get("provenance"), dict) or set(m["provenance"]) != set(PROVENANCE_KEYS):
        raise CorruptError("manifest provenance incomplete")
    sums = m.get("sha256sums")
    if not isinstance(sums, dict) or set(sums) != {TABLE_FILE} or file_sha256(bundle_dir / TABLE_FILE) != sums[TABLE_FILE]:
        raise CorruptError("SHA-256 of qtable.json does not match the manifest")
    agent = load(bundle_dir / TABLE_FILE, expected_config_sha256=m.get("config_sha256"))
    if m.get("configuration") != agent.config.to_dict() or m.get("updates") != agent.updates:
        raise CorruptError("manifest configuration or update count does not match the table")
    return agent, m
