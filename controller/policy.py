"""Phase 13 v2: the permitted-action policy ``cdp-permitted-actions-v1`` (D-224, D-239). Standard library only.

The policy lives in ``deploy/policy/permitted_actions.json`` and changes only with a dated DECISIONS.md entry. There
are **no defaults in code**: a missing, unreadable or invalid file gives the No-op-only policy, under which every
profile action is ``rejected / not_permitted``. The policy holds:
- the permitted action IDs per behavioural-risk level (SAFE, RISKY); No-op must be permitted at every level;
- the per-session switch limit (minimum commands and seconds between two profile changes);
- the Profile C delay budget in milliseconds.

The controller does not yet have a trusted source of a session's risk level (AI Core's status route carries none).
When the risk is unknown it uses the actions permitted at *every* level, the most restrictive choice (D-239).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import FrozenSet, Mapping, Optional

POLICY_VERSION = "cdp-permitted-actions-v1"
RISK_LEVELS = ("SAFE", "RISKY")
DEFAULT_POLICY_PATH = Path("deploy/policy/permitted_actions.json")
ENV_POLICY_PATH = "CONTROLLER_POLICY_PATH"
MAX_POLICY_BYTES = 16384
N_ACTIONS = 9
TOP_KEYS = frozenset({"version", "comment", "permitted", "switch_limit", "delay_budget_ms"})
REQUIRED_KEYS = TOP_KEYS - {"comment"}
SWITCH_KEYS = frozenset({"min_commands_between_changes", "min_seconds_between_changes"})


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class SwitchLimit:
    min_commands: int
    min_seconds: float

    def to_dict(self) -> dict:
        return {"min_commands_between_changes": self.min_commands, "min_seconds_between_changes": self.min_seconds}


@dataclass(frozen=True)
class PermittedActionPolicy:
    valid: bool
    version: Optional[str]
    sha256: Optional[str]
    source: Optional[str]
    reason: Optional[str]
    permitted: Mapping[str, FrozenSet[int]] = field(default_factory=dict)
    switch_limit: Optional[SwitchLimit] = None
    delay_budget_ms: Optional[int] = None

    @property
    def permitted_all_levels(self) -> FrozenSet[int]:
        sets = [self.permitted.get(level, frozenset({0})) for level in RISK_LEVELS]
        out = sets[0]
        for s in sets[1:]:
            out = out & s
        return frozenset(out) | {0}

    def permitted_for(self, risk: Optional[str]) -> FrozenSet[int]:
        """The permitted IDs for a risk level; an unknown level gets the intersection (fail closed)."""
        if risk in RISK_LEVELS and risk in self.permitted:
            return frozenset(self.permitted[risk]) | {0}
        return self.permitted_all_levels

    def describe(self) -> dict:
        return {"version": self.version, "valid": self.valid, "sha256": self.sha256, "source": self.source,
                "reason": self.reason, "permitted": {k: sorted(v) for k, v in sorted(self.permitted.items())},
                "permitted_when_risk_unknown": sorted(self.permitted_all_levels),
                "switch_limit": self.switch_limit.to_dict() if self.switch_limit else None,
                "delay_budget_ms": self.delay_budget_ms}


def noop_only(reason: str, source: Optional[str] = None, sha256: Optional[str] = None) -> PermittedActionPolicy:
    return PermittedActionPolicy(False, None, sha256, source, reason,
                                 MappingProxyType({level: frozenset({0}) for level in RISK_LEVELS}), None, None)


def _int(v, lo, hi, name) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise PolicyError(f"{name} must be an integer in [{lo}, {hi}]")
    return v


def parse_policy(data: bytes, source: Optional[str] = None) -> PermittedActionPolicy:
    """Validate the policy file's bytes; raises PolicyError on anything but an exact ``cdp-permitted-actions-v1``."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_POLICY_BYTES:
        raise PolicyError("policy missing or larger than 16 KiB")
    sha = hashlib.sha256(data).hexdigest()
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise PolicyError("policy is not JSON") from None
    if not isinstance(obj, dict) or not REQUIRED_KEYS <= set(obj) or set(obj) - TOP_KEYS:
        raise PolicyError("policy keys differ from cdp-permitted-actions-v1")
    if obj["version"] != POLICY_VERSION:
        raise PolicyError(f"policy version must be {POLICY_VERSION}")
    if "comment" in obj and (not isinstance(obj["comment"], str) or len(obj["comment"]) > 500):
        raise PolicyError("comment must be a string of at most 500 characters")
    permitted = obj["permitted"]
    if not isinstance(permitted, dict) or set(permitted) != set(RISK_LEVELS):
        raise PolicyError(f"permitted must name exactly {RISK_LEVELS}")
    sets = {}
    for level in RISK_LEVELS:
        ids = permitted[level]
        if not isinstance(ids, list) or len(set(map(repr, ids))) != len(ids):
            raise PolicyError(f"permitted.{level} must be a list without duplicates")
        values = frozenset(_int(i, 0, N_ACTIONS - 1, f"permitted.{level}[]") for i in ids)
        if 0 not in values:
            raise PolicyError(f"permitted.{level} must include No-op (0)")
        sets[level] = values
    sl = obj["switch_limit"]
    if not isinstance(sl, dict) or set(sl) != SWITCH_KEYS:
        raise PolicyError(f"switch_limit must hold exactly {sorted(SWITCH_KEYS)}")
    commands = _int(sl["min_commands_between_changes"], 0, 1000, "min_commands_between_changes")
    seconds = sl["min_seconds_between_changes"]
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or not 0 <= seconds <= 3600:
        raise PolicyError("min_seconds_between_changes must be a number in [0, 3600]")
    budget = _int(obj["delay_budget_ms"], 0, 600000, "delay_budget_ms")
    return PermittedActionPolicy(True, POLICY_VERSION, sha, source, None, MappingProxyType(sets),
                                 SwitchLimit(commands, float(seconds)), budget)


def load_policy(path) -> PermittedActionPolicy:
    """The policy at ``path``, or the No-op-only policy with the reason (never raises)."""
    source = str(path)
    try:
        data = Path(path).read_bytes()
    except OSError as e:
        return noop_only(f"policy unreadable: {type(e).__name__}", source)
    try:
        return parse_policy(data, source)
    except PolicyError as e:
        return noop_only(f"policy invalid: {e}", source, hashlib.sha256(data).hexdigest())
