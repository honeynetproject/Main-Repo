"""Agent v2: the Q-table file ``cdp-adaptive-qtable-v2`` (D-330, D-339). Standard library only.

The v1 store (``store.py``) labels every table with ``cdp-adaptive-agent-v1``, so an agent-v2 table must not go
through it. This module writes and reads the v2 document: the v1 fields (versions, configuration and its SHA-256,
update counter, Q-values and visits per reached state, ``payload_sha256``) with the agent-v2 versions and
``AgentConfigMC``, plus the two fields of Revision 3 §7.4 that persistence (Stage 1c) uses for exactly-once
application: ``applied_episodes`` (at most 4,096 episode IDs, oldest first) and ``journal_seq``. A simulator table has
an empty list and 0. Writes are atomic (``store.atomic_write``). Loading refuses a bad checksum, another format, a
version that differs from the running code, or malformed content; a v1 table is refused here and a v2 table is
refused by ``store.py``.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Optional

from .actions import REGISTRY_VERSION
from .agent import REWARD_VERSION, AgentError, canonical_json
from .agent_mc import AGENT_VERSION, AdaptiveAgentMC, AgentConfigMC
from .state import STATE_VERSION
from .store import CorruptError, IncompatibleError, _check_state, _encode, _read, atomic_write, file_sha256

QTABLE_FORMAT = "cdp-adaptive-qtable-v2"
VERSIONS = {"state": STATE_VERSION, "actions": REGISTRY_VERSION, "reward": REWARD_VERSION, "agent": AGENT_VERSION}
APPLIED_TAIL = 4096                          # Revision 3 §7.4, pre-registration item 10 of Revision 3 §14
_DOC_KEYS = {"format", "versions", "config", "config_sha256", "counters", "states", "applied_episodes", "journal_seq",
             "payload_sha256"}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def to_document(agent: AdaptiveAgentMC, applied_episodes=(), journal_seq: int = 0) -> dict:
    applied = list(applied_episodes)[-APPLIED_TAIL:]
    doc = {"format": QTABLE_FORMAT, "versions": dict(VERSIONS), "config": agent.config.to_dict(),
           "config_sha256": agent.config.sha256(), "counters": {"updates": agent.updates},
           "states": {str(s): {"q": agent.q[s], "n": agent.n[s]} for s in sorted(agent.q)},
           "applied_episodes": applied, "journal_seq": journal_seq}
    doc["payload_sha256"] = hashlib.sha256(canonical_json(doc)).hexdigest()
    return doc


def from_document(doc, *, expected_config_sha256: Optional[str] = None) -> tuple:
    """``(agent, applied_episodes, journal_seq)``."""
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
        config = AgentConfigMC(**doc["config"])
    except (TypeError, AgentError) as e:
        raise CorruptError(f"bad config: {e}") from None
    if config.sha256() != doc["config_sha256"]:
        raise CorruptError("config_sha256 does not match the config")
    if expected_config_sha256 is not None and doc["config_sha256"] != expected_config_sha256:
        raise IncompatibleError("the table was written under a different agent configuration")
    updates = doc["counters"].get("updates") if isinstance(doc["counters"], dict) else None
    if not isinstance(updates, int) or isinstance(updates, bool) or updates < 0 or not isinstance(doc["states"], dict):
        raise CorruptError("bad counters or states")
    applied, seq = doc["applied_episodes"], doc["journal_seq"]
    if not (isinstance(applied, list) and len(applied) <= APPLIED_TAIL and len(set(applied)) == len(applied)
            and all(isinstance(x, str) and _HEX64.match(x) for x in applied)):
        raise CorruptError("applied_episodes must be distinct SHA-256 hex strings, at most 4,096")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        raise CorruptError("journal_seq must be a non-negative int")
    for sid, entry in doc["states"].items():
        _check_state(sid, entry)
    states = doc["states"]
    agent = AdaptiveAgentMC(config, q={int(s): [float(v) for v in e["q"]] for s, e in states.items()},
                            n={int(s): e["n"] for s, e in states.items()}, updates=updates)
    return agent, applied, seq


def save(agent: AdaptiveAgentMC, path: Path, applied_episodes=(), journal_seq: int = 0) -> dict:
    doc = to_document(agent, applied_episodes, journal_seq)
    atomic_write(path, _encode(doc))
    return doc


def load(path: Path, *, expected_config_sha256: Optional[str] = None,
         expected_file_sha256: Optional[str] = None) -> tuple:
    if expected_file_sha256 is not None and file_sha256(path) != expected_file_sha256:
        raise IncompatibleError(f"{path} is not the pinned file")
    return from_document(_read(path), expected_config_sha256=expected_config_sha256)
