"""Phase 11 v2: the observation ``cdp-adaptive-state-v1`` (D-221; docs/RL_ADAPTIVE_AGENT.md §2). Standard library only.

Six features, encoded mixed-radix in the listed order (stage most significant):
``state_id = (((((stage*3 + tempo)*3 + last_reaction)*2 + engaged)*5 + profile_family)*2 + risk)``, 0..539.
``features.derive`` computes the values from stored rows; this module only encodes, decodes and validates.
"""
from __future__ import annotations

from typing import Mapping, Tuple

STATE_VERSION = "cdp-adaptive-state-v1"
FEATURES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("stage", ("RECON", "PAYLOAD", "POST")),
    ("tempo", ("UNKNOWN", "AUTOMATED_LIKE", "INTERACTIVE_LIKE")),
    ("last_reaction", ("NONE", "PROGRESSED", "REPEATED_OR_RETRIED")),
    ("engaged", ("NO", "YES")),
    ("profile_family", ("BASELINE", "SAFE", "ENGAGE", "LURE", "FRICTION")),
    ("risk", ("SAFE", "RISKY")),
)
FEATURE_NAMES = tuple(name for name, _ in FEATURES)
N_STATES = 540


class StateError(ValueError):
    pass


def validate_state_id(state_id) -> int:
    if not isinstance(state_id, int) or isinstance(state_id, bool) or not 0 <= state_id < N_STATES:
        raise StateError(f"state_id must be an int in 0..{N_STATES - 1}")
    return state_id


def encode(values: Mapping[str, str]) -> int:
    if set(values) != set(FEATURE_NAMES):
        raise StateError(f"features must be exactly {FEATURE_NAMES}")
    sid = 0
    for name, domain in FEATURES:
        if values[name] not in domain:
            raise StateError(f"{name} must be one of {domain}")
        sid = sid * len(domain) + domain.index(values[name])
    return sid


def decode(state_id) -> dict:
    sid = validate_state_id(state_id)
    out = {}
    for name, domain in reversed(FEATURES):
        sid, i = divmod(sid, len(domain))
        out[name] = domain[i]
    return {name: out[name] for name in FEATURE_NAMES}


def observation(values: Mapping[str, str], derivation: Mapping) -> dict:
    """The record of one observation: version, state ID, feature values and the derivation that explains each."""
    return {"version": STATE_VERSION, "state_id": encode(values), "features": dict(values),
            "derivation": dict(derivation)}
