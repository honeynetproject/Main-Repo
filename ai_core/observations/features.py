"""Phase 11: the six state features and the rule that derives each one (D-095 to D-101).

Every rule is a small pure function so that it can be tested on its own, including its exact
boundaries. The values and thresholds are experimental starting parameters (DECISIONS.md D-020 to
D-025), not validated facts.

Standard library only. This module must not import ``ai_core.classifier`` (guard test, D-105);
the label names are restated here and a test checks they equal ``ai_core.classifier.LABELS``.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from enum import StrEnum
from types import MappingProxyType
from typing import Iterable, Mapping, Optional, Tuple


class ThreatTier(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class SessionPhase(StrEnum):
    RECON = "RECON"
    EXPLOIT = "EXPLOIT"
    PERSIST = "PERSIST"


class AttackerProfile(StrEnum):
    AUTOMATED = "AUTOMATED"   # UI wording: "Automated-like" (a heuristic, not identity)
    HUMAN = "HUMAN"           # UI wording: "Interactive-like"


class BehavioralRisk(StrEnum):
    SAFE = "SAFE"
    RISKY = "RISKY"


class EngagementDepth(StrEnum):
    SHALLOW = "SHALLOW"
    DEEP = "DEEP"


class ModelConfidence(StrEnum):
    LOW = "LOW"
    HIGH = "HIGH"


# Model output order (alphabetical, D-010 resolved). Scores are always keyed by NAME.
LABELS: Tuple[str, ...] = (
    "Defense Evasion",
    "Discovery",
    "Execution",
    "Harmless",
    "Impact",
    "Other",
    "Persistence",
)

# ---- Threat tier (D-095, bins from D-020) -------------------------------------------------------

THREAT_RULE_VERSION = "cdp-threat-v1"
THREAT_WEIGHTS: Mapping[str, float] = MappingProxyType({
    "Impact": 1.0,
    "Persistence": 1.0,
    "Defense Evasion": 1.0,
    "Execution": 0.8,
    "Discovery": 0.5,
    "Other": 0.4,
    "Harmless": 0.0,      # a high Harmless probability never raises the threat risk
})
THREAT_MEDIUM_MIN = 0.3   # LOW: R < 0.3
THREAT_HIGH_MIN = 0.7     # MEDIUM: 0.3 <= R < 0.7; HIGH: R >= 0.7
UNKNOWN_THREAT_TIER = ThreatTier.MEDIUM   # D-101: no usable classification and nothing earlier known


def _is_real(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_unit(v) -> bool:
    return _is_real(v) and math.isfinite(v) and 0.0 <= v <= 1.0


def risk_from_model_scores(scores: Mapping[str, float]) -> float:
    """R = max over all seven labels of weight x model probability."""
    if not isinstance(scores, Mapping) or set(scores) != set(LABELS) or not all(_is_unit(scores[l]) for l in LABELS):
        raise ValueError("scores must hold all seven labels with finite probabilities in [0, 1]")
    return max(THREAT_WEIGHTS[l] * float(scores[l]) for l in LABELS)


def risk_from_rule_labels(labels: Iterable[str]) -> float:
    """R = max weight over the matched labels. Rule scores (1/0) are never used as probabilities."""
    labels = tuple(labels)
    if not labels or any(l not in LABELS for l in labels) or "Harmless" in labels:
        raise ValueError("rule labels must be a non-empty set of project labels without Harmless")
    return max(THREAT_WEIGHTS[l] for l in labels)


def threat_tier_from_risk(risk: float) -> ThreatTier:
    """D-020 bins, compared on the computed value without rounding."""
    if not _is_unit(risk):
        raise ValueError("risk must be a finite number in [0, 1]")
    if risk >= THREAT_HIGH_MIN:
        return ThreatTier.HIGH
    if risk >= THREAT_MEDIUM_MIN:
        return ThreatTier.MEDIUM
    return ThreatTier.LOW


# ---- Session phase (D-096) ----------------------------------------------------------------------

PHASE_OF_LABEL: Mapping[str, SessionPhase] = MappingProxyType({
    "Discovery": SessionPhase.RECON,
    "Execution": SessionPhase.EXPLOIT,
    "Impact": SessionPhase.EXPLOIT,
    "Persistence": SessionPhase.PERSIST,
    "Defense Evasion": SessionPhase.PERSIST,
    # "Other" and "Harmless" map to no phase.
})
PHASE_PRECEDENCE: Tuple[SessionPhase, ...] = (SessionPhase.PERSIST, SessionPhase.EXPLOIT, SessionPhase.RECON)
DEFAULT_PHASE = SessionPhase.RECON


def phase_from_labels(labels: Iterable[str]) -> Optional[SessionPhase]:
    """The most advanced phase among the mapped labels, or None if no label maps to a phase."""
    mapped = {PHASE_OF_LABEL[l] for l in labels if l in PHASE_OF_LABEL}
    for phase in PHASE_PRECEDENCE:
        if phase in mapped:
            return phase
    return None


# ---- Model confidence (D-097) -------------------------------------------------------------------

CONFIDENCE_THRESHOLD = 0.7


def confidence_from_model(scores: Mapping[str, float], predicted_labels: Iterable[str]) -> Tuple[ModelConfidence, Optional[float]]:
    """For a model ``ok`` result: HIGH iff the lowest probability among the predicted labels is >= 0.7.

    Returns (confidence, lowest predicted probability or None when nothing was predicted)."""
    labels = tuple(predicted_labels)
    if not labels:
        return ModelConfidence.LOW, None
    lowest = min(float(scores[l]) for l in labels)
    return (ModelConfidence.HIGH if lowest >= CONFIDENCE_THRESHOLD else ModelConfidence.LOW), lowest


# ---- Session timing (D-098, D-099) --------------------------------------------------------------

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_US = 1_000_000


def parse_utc_us(value) -> Optional[int]:
    """Phase 7 UTC ISO-8601 timestamp -> integer microseconds since the epoch.

    Returns None for a missing, unparseable or timezone-naive value (D-052 rejects naive times)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    delta = dt.astimezone(timezone.utc) - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * _US + delta.microseconds


def session_duration_us(started_at_utc, last_activity_at_utc) -> Optional[int]:
    """last_activity - started, from the Phase 7 session row (event time). None if either is unusable.
    The result may be zero or negative; callers treat <= 0 as undefined where it matters."""
    start, last = parse_utc_us(started_at_utc), parse_utc_us(last_activity_at_utc)
    if start is None or last is None:
        return None
    return last - start


# ---- Attacker profile (D-098) -------------------------------------------------------------------

AUTOMATED_RATE_PER_MINUTE = 10   # strictly greater than 10 commands/minute -> AUTOMATED
PROFILE_RATE_UNDEFINED = "profile_rate_undefined"


def attacker_profile(command_count: int, duration_us: Optional[int]) -> Tuple[AttackerProfile, Optional[float], Optional[str]]:
    """Returns (profile, commands per minute or None, reason code or None).

    count / minutes > 10  <=>  count * 60e6 > 10 * duration_us  <=>  6e6 * count > duration_us,
    evaluated in integers so the boundary (exactly 10/minute -> HUMAN) is exact."""
    if duration_us is None or duration_us <= 0 or command_count <= 0:
        return AttackerProfile.HUMAN, None, PROFILE_RATE_UNDEFINED
    rate = command_count * 60 * _US / duration_us
    if 6 * _US * command_count > duration_us:
        return AttackerProfile.AUTOMATED, rate, None
    return AttackerProfile.HUMAN, rate, None


# ---- Engagement depth (D-099) -------------------------------------------------------------------

DEEP_MIN_DURATION_US = 60 * _US
DEEP_MIN_COMMANDS = 5
DEPTH_DURATION_UNKNOWN = "depth_duration_unknown"


def engagement_depth(command_count: int, duration_us: Optional[int]) -> Tuple[EngagementDepth, Optional[str]]:
    """DEEP iff duration >= 60 s AND commands >= 5; otherwise SHALLOW. Unknown duration -> SHALLOW."""
    if duration_us is None:
        return EngagementDepth.SHALLOW, DEPTH_DURATION_UNKNOWN
    if duration_us >= DEEP_MIN_DURATION_US and command_count >= DEEP_MIN_COMMANDS:
        return EngagementDepth.DEEP, None
    return EngagementDepth.SHALLOW, None
