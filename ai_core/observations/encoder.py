"""Phase 11: deterministic encoding between the six features and state IDs 0-143 (D-102).

Encoding ``cdp-state-v1`` is a mixed-radix number. Features are taken in the order below (threat
tier most significant) and each value contributes its index in the enum's declaration order:

    state_id = ((((t*3 + p)*2 + a)*2 + b)*2 + e)*2 + c

    t threat_tier       LOW 0, MEDIUM 1, HIGH 2
    p session_phase     RECON 0, EXPLOIT 1, PERSIST 2
    a attacker_profile  AUTOMATED 0, HUMAN 1
    b behavioral_risk   SAFE 0, RISKY 1
    e engagement_depth  SHALLOW 0, DEEP 1
    c model_confidence  LOW 0, HIGH 1

Changing the order or any value list is a new encoding version and invalidates saved Q-tables.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import prod
from typing import Mapping, Tuple, Type

from .features import (AttackerProfile, BehavioralRisk, EngagementDepth, ModelConfidence, SessionPhase,
                       ThreatTier)

ENCODING_VERSION = "cdp-state-v1"

FEATURES: Tuple[Tuple[str, Type], ...] = (
    ("threat_tier", ThreatTier),
    ("session_phase", SessionPhase),
    ("attacker_profile", AttackerProfile),
    ("behavioral_risk", BehavioralRisk),
    ("engagement_depth", EngagementDepth),
    ("model_confidence", ModelConfidence),
)
FEATURE_NAMES: Tuple[str, ...] = tuple(name for name, _ in FEATURES)
N_STATES = prod(len(enum) for _, enum in FEATURES)
assert N_STATES == 144, "the approved state space has exactly 144 states"


class StateEncodingError(ValueError):
    """An invalid feature value or state ID."""


@dataclass(frozen=True)
class StateFeatures:
    """One point of the six-feature state space. Each field must be a member of its own enum
    (StrEnum members compare equal to plain strings, so the type is checked explicitly)."""
    threat_tier: ThreatTier
    session_phase: SessionPhase
    attacker_profile: AttackerProfile
    behavioral_risk: BehavioralRisk
    engagement_depth: EngagementDepth
    model_confidence: ModelConfidence

    def __post_init__(self):
        for name, enum in FEATURES:
            if type(getattr(self, name)) is not enum:
                raise StateEncodingError(f"{name} must be a {enum.__name__} member")

    def to_dict(self) -> dict:
        return {name: getattr(self, name).value for name in FEATURE_NAMES}

    @classmethod
    def from_dict(cls, data: Mapping) -> "StateFeatures":
        if not isinstance(data, Mapping) or set(data) != set(FEATURE_NAMES):
            raise StateEncodingError(f"features must have exactly the keys {list(FEATURE_NAMES)}")
        values = {}
        for name, enum in FEATURES:
            raw = data[name]
            if not isinstance(raw, str):
                raise StateEncodingError(f"{name} must be a string")
            try:
                values[name] = enum(raw)
            except ValueError:
                raise StateEncodingError(f"{name}: invalid value {raw!r}") from None
        return cls(**values)


def _is_state_id(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v < N_STATES


def validate_state_id(state_id) -> int:
    if not _is_state_id(state_id):
        raise StateEncodingError(f"state_id must be an int in 0..{N_STATES - 1}")
    return state_id


def encode(features: StateFeatures) -> int:
    if not isinstance(features, StateFeatures):
        raise StateEncodingError("encode() takes a StateFeatures")
    state_id = 0
    for name, enum in FEATURES:
        state_id = state_id * len(enum) + list(enum).index(getattr(features, name))
    return state_id


def decode(state_id: int) -> StateFeatures:
    rest = validate_state_id(state_id)
    values = {}
    for name, enum in reversed(FEATURES):
        rest, index = divmod(rest, len(enum))
        values[name] = list(enum)[index]
    return StateFeatures(**values)


def all_states() -> Tuple[StateFeatures, ...]:
    """Every state, in state-ID order."""
    return tuple(decode(i) for i in range(N_STATES))


def encoding_spec() -> dict:
    """What a saved Q-table must agree with (D-104)."""
    return {"version": ENCODING_VERSION, "n_states": N_STATES,
            "features": [{"name": name, "values": [m.value for m in enum]} for name, enum in FEATURES]}
