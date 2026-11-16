"""Phase 11: the Observation Builder (D-095 to D-101, D-105).

Inputs, all plain data so this module never imports the classifier package (guard test, D-105):

* ``session_row`` - a Phase 7 ``ai_core.sessions.manager.get_session()`` row (read only);
* ``classification`` - a Phase 9 result as its schema v1.1 dict (``ClassificationResult.to_dict()``),
  or ``None`` when the session has not been classified yet;
* ``memory`` - the session's carry-over (last reliable phase and threat tier), held by the caller.

Output: a Phase 0 ``observation`` v1.0 record (exactly the schema's fields), a separate derivation
record explaining every feature, and the updated memory.

Failure behaviour:

* a structurally invalid session row (caller error) raises ``ObservationInputError``;
* missing or unparseable timestamps are handled by the documented defaults;
* a missing, failed, malformed or inconsistent classification never raises: it becomes "no usable
  classification" (D-101) and is never read as Harmless.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Mapping, Optional, Tuple

from ai_core.sessions.fullsession import RULE_ID as FULL_SESSION_RULE

from .behavior import BEHAVIOR_RULESET, assess_behavior
from .encoder import ENCODING_VERSION, StateFeatures, encode
from .features import (DEFAULT_PHASE, LABELS, THREAT_RULE_VERSION, UNKNOWN_THREAT_TIER, ModelConfidence,
                       SessionPhase, ThreatTier, attacker_profile, confidence_from_model, engagement_depth,
                       phase_from_labels, risk_from_model_scores, risk_from_rule_labels, session_duration_us,
                       threat_tier_from_risk)

OBSERVATION_SCHEMA_VERSION = "1.0"              # phase0_contracts/schemas/observation.schema.json
SUPPORTED_CLASSIFICATION_SCHEMA = "1.1"         # phase0_contracts/schemas/classification-result.schema.json
MODEL_THRESHOLD = 0.5                           # MODEL_CONTRACT.md; a test checks it equals the classifier's
MAX_SESSION_ID_LEN = 128                        # same rule as the ClassifierRouter

MODEL_METHODS = ("distilbert", "distilbert_with_rule_evidence")

# Reason codes for "no usable classification" (D-101)
CLASSIFICATION_NONE = "classification_none"
CLASSIFICATION_FALLBACK_UNCERTAIN = "classification_fallback_uncertain"
CLASSIFICATION_FAILED = "classification_failed"
CLASSIFICATION_INVALID = "classification_invalid"

_USED_KEYS = ("schema_version", "session_id", "classification_id", "method", "status", "score_type", "scores",
              "predicted_labels", "threshold")


class ObservationInputError(ValueError):
    """The session row is structurally invalid (a caller error, not attacker-controlled data)."""


@dataclass(frozen=True)
class SessionMemory:
    """Per-session carry-over between observations (D-096, D-101). Held by the caller in memory."""
    last_reliable_phase: Optional[SessionPhase] = None
    last_reliable_tier: Optional[ThreatTier] = None

    def __post_init__(self):
        if self.last_reliable_phase is not None and type(self.last_reliable_phase) is not SessionPhase:
            raise TypeError("last_reliable_phase must be a SessionPhase or None")
        if self.last_reliable_tier is not None and type(self.last_reliable_tier) is not ThreatTier:
            raise TypeError("last_reliable_tier must be a ThreatTier or None")

    def to_dict(self) -> dict:
        return {"last_reliable_phase": None if self.last_reliable_phase is None else self.last_reliable_phase.value,
                "last_reliable_tier": None if self.last_reliable_tier is None else self.last_reliable_tier.value}


@dataclass(frozen=True)
class ClassificationView:
    """The parts of a validated classification result the builder uses."""
    available: bool
    kind: Optional[str] = None                 # "model" | "rule" when available
    status: Optional[str] = None
    labels: Tuple[str, ...] = ()
    scores: Optional[Mapping[str, float]] = None
    classification_id: Optional[str] = None
    method: Optional[str] = None
    reason: Optional[str] = None               # one of the CLASSIFICATION_* codes when not available


def _is_unit(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0.0 <= v <= 1.0


def _valid_session_id(v) -> bool:
    return (isinstance(v, str) and 0 < len(v) <= MAX_SESSION_ID_LEN and v.isprintable()
            and not any(c.isspace() for c in v))


def _invalid(cid=None, method=None) -> ClassificationView:
    return ClassificationView(False, reason=CLASSIFICATION_INVALID, classification_id=cid, method=method)


def interpret_classification(c, session_id: str) -> ClassificationView:  # noqa: C901 - flat checklist
    """Validate a schema v1.1 result dict and reduce it to what the builder needs. Never raises."""
    if c is None:
        return ClassificationView(False, reason=CLASSIFICATION_NONE)
    if not isinstance(c, Mapping) or any(k not in c for k in _USED_KEYS):
        return _invalid()
    try:
        cid = c["classification_id"] if isinstance(c["classification_id"], str) else None
        method, status = c["method"], c["status"]
        if c["schema_version"] != SUPPORTED_CLASSIFICATION_SCHEMA or not isinstance(method, str) \
                or not isinstance(status, str):
            return _invalid(cid)
        raw_labels = c["predicted_labels"]
        if not isinstance(raw_labels, (list, tuple)) or not all(isinstance(l, str) for l in raw_labels) \
                or len(set(raw_labels)) != len(raw_labels) or any(l not in LABELS for l in raw_labels):
            return _invalid(cid, method)
        labels = tuple(l for l in LABELS if l in raw_labels)        # model order
        scores, sid = c["scores"], c["session_id"]

        if method == "none" or status == "failed":
            if method == "none" and status == "failed" and not labels and scores is None \
                    and (sid is None or sid == session_id):
                return ClassificationView(False, reason=CLASSIFICATION_FAILED, classification_id=cid, method=method,
                                          status=status)
            return _invalid(cid, method)
        if sid != session_id:
            return _invalid(cid, method)

        if method in MODEL_METHODS:
            if status not in ("ok", "uncertain") or c["score_type"] != "model_probability":
                return _invalid(cid, method)
            if not isinstance(scores, Mapping) or set(scores) != set(LABELS) or not all(_is_unit(scores[l]) for l in LABELS):
                return _invalid(cid, method)
            if c["threshold"] != MODEL_THRESHOLD or isinstance(c["threshold"], bool):
                return _invalid(cid, method)
            if labels != tuple(l for l in LABELS if scores[l] >= MODEL_THRESHOLD) or (status == "ok") != bool(labels):
                return _invalid(cid, method)
            return ClassificationView(True, kind="model", status=status, labels=labels,
                                      scores={l: float(scores[l]) for l in LABELS}, classification_id=cid,
                                      method=method)

        if method == "rule_fallback":
            if status == "uncertain":
                if labels or scores is not None:
                    return _invalid(cid, method)
                return ClassificationView(False, reason=CLASSIFICATION_FALLBACK_UNCERTAIN, classification_id=cid,
                                          method=method, status=status)
            if status != "degraded" or not labels or "Harmless" in labels or c["score_type"] != "rule_score":
                return _invalid(cid, method)
            if not isinstance(scores, Mapping) or set(scores) != set(LABELS) or any(
                    isinstance(scores[l], bool) or scores[l] != (1.0 if l in labels else 0.0) for l in LABELS):
                return _invalid(cid, method)
            return ClassificationView(True, kind="rule", status=status, labels=labels, classification_id=cid,
                                      method=method)
        return _invalid(cid, method)                                 # unknown method
    except Exception:  # anything unexpected in a malformed dict is "invalid", never a crash
        return _invalid()


@dataclass(frozen=True)
class Observation:
    """Phase 0 ``observation`` v1.0: exactly the schema's fields (it allows no others)."""
    session_id: str
    observation_id: str
    created_at: str
    state_id: int
    features: StateFeatures
    schema_version: str = OBSERVATION_SCHEMA_VERSION

    def to_dict(self) -> dict:
        return {"schema_version": self.schema_version, "session_id": self.session_id,
                "observation_id": self.observation_id, "created_at": self.created_at,
                "state_id": self.state_id, "features": self.features.to_dict()}


@dataclass(frozen=True)
class ObservationDerivation:
    """Why each feature has its value. Kept out of the Observation, whose schema allows no extra fields."""
    classification_available: bool
    classification_reason: Optional[str]
    classification_id: Optional[str]
    classification_method: Optional[str]
    classification_status: Optional[str]
    active_labels: Tuple[str, ...]
    threat_rule_version: str
    threat_risk: Optional[float]
    threat_source: str
    phase_source: str
    confidence_lowest_predicted: Optional[float]
    command_count: int
    duration_us: Optional[int]
    command_rate_per_minute: Optional[float]
    behavior: dict
    encoding_version: str
    reason_codes: Tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        return {"classification_available": self.classification_available,
                "classification_reason": self.classification_reason,
                "classification_id": self.classification_id,
                "classification_method": self.classification_method,
                "classification_status": self.classification_status,
                "active_labels": list(self.active_labels),
                "threat_rule_version": self.threat_rule_version, "threat_risk": self.threat_risk,
                "threat_source": self.threat_source, "phase_source": self.phase_source,
                "confidence_lowest_predicted": self.confidence_lowest_predicted,
                "command_count": self.command_count, "duration_us": self.duration_us,
                "command_rate_per_minute": self.command_rate_per_minute, "behavior": dict(self.behavior),
                "encoding_version": self.encoding_version, "reason_codes": list(self.reason_codes)}


@dataclass(frozen=True)
class BuildResult:
    observation: Observation
    derivation: ObservationDerivation
    memory: SessionMemory

    @property
    def state_id(self) -> int:
        return self.observation.state_id

    @property
    def features(self) -> StateFeatures:
        return self.observation.features


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _new_uuid() -> str:
    return str(uuid.uuid4())


def _session_inputs(row) -> Tuple[str, int, str, Optional[int]]:
    if not isinstance(row, Mapping):
        raise ObservationInputError("session_row must be a mapping (a Phase 7 sessions row)")
    sid = row.get("session_id")
    if not _valid_session_id(sid):
        raise ObservationInputError("session_id must be a printable string of 1-128 characters without whitespace")
    count = row.get("command_count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        raise ObservationInputError("command_count must be an int >= 0")
    text = row.get("full_session")
    if text is None:
        text = ""
    if not isinstance(text, str):
        raise ObservationInputError("full_session must be a str or None")
    if text and row.get("full_session_rule") != FULL_SESSION_RULE:
        raise ObservationInputError(f"full_session_rule must be {FULL_SESSION_RULE!r}")
    return sid, count, text, session_duration_us(row.get("started_at_utc"), row.get("last_activity_at_utc"))


class ObservationBuilder:
    """Builds one observation per call. ``id_factory`` and ``clock`` are injectable for reproducible runs."""

    def __init__(self, *, id_factory: Callable[[], str] = _new_uuid, clock: Callable[[], str] = utc_now_iso):
        self._id_factory = id_factory
        self._clock = clock

    def build(self, session_row: Mapping, classification: Optional[Mapping] = None,
              memory: Optional[SessionMemory] = None) -> BuildResult:
        sid, count, text, duration_us = _session_inputs(session_row)
        memory = memory if memory is not None else SessionMemory()
        if not isinstance(memory, SessionMemory):
            raise ObservationInputError("memory must be a SessionMemory or None")
        view = interpret_classification(classification, sid)
        reasons = []

        # Threat tier (D-095, D-101)
        risk = None
        if view.kind == "model":
            risk, threat_source = risk_from_model_scores(view.scores), "model_scores"
        elif view.kind == "rule":
            risk, threat_source = risk_from_rule_labels(view.labels), "rule_labels"
        if risk is not None:
            tier = threat_tier_from_risk(risk)
            reliable_tier = tier
        elif memory.last_reliable_tier is not None:
            tier, threat_source, reliable_tier = memory.last_reliable_tier, "carried_forward", memory.last_reliable_tier
        else:
            tier, threat_source, reliable_tier = UNKNOWN_THREAT_TIER, "unknown_default", None
        reasons.append(f"threat_{threat_source}")

        # Session phase (D-096)
        model_ok = view.kind == "model" and view.status == "ok"
        active = view.labels if (model_ok or view.kind == "rule") else ()
        phase = phase_from_labels(active)
        if phase is not None:
            phase_source, reliable_phase = "labels", phase
        elif memory.last_reliable_phase is not None:
            phase, phase_source, reliable_phase = memory.last_reliable_phase, "carried_forward", memory.last_reliable_phase
        else:
            phase, phase_source, reliable_phase = DEFAULT_PHASE, "default_recon", None
        reasons.append(f"phase_{phase_source}")

        # Model confidence (D-097)
        lowest = None
        if model_ok:
            confidence, lowest = confidence_from_model(view.scores, view.labels)
            reasons.append("confidence_model_lowest_predicted")
        else:
            confidence = ModelConfidence.LOW
            reasons.append("confidence_low_without_model_ok")

        # Attacker profile, engagement depth (D-098, D-099) and behavioural risk (D-100, D-109)
        profile, rate, profile_reason = attacker_profile(count, duration_us)
        depth, depth_reason = engagement_depth(count, duration_us)
        behavior = assess_behavior(text)
        reasons.extend(r for r in (profile_reason, depth_reason) if r)
        reasons.extend(f"behavior_attempted_{m.indicator_id}" for m in behavior.matches)
        if not view.available:
            reasons.append(view.reason)

        features = StateFeatures(threat_tier=tier, session_phase=phase, attacker_profile=profile,
                                 behavioral_risk=behavior.risk, engagement_depth=depth, model_confidence=confidence)
        observation = Observation(session_id=sid, observation_id=self._id_factory(), created_at=self._clock(),
                                  state_id=encode(features), features=features)
        derivation = ObservationDerivation(
            classification_available=view.available, classification_reason=view.reason,
            classification_id=view.classification_id, classification_method=view.method,
            classification_status=view.status, active_labels=tuple(active), threat_rule_version=THREAT_RULE_VERSION,
            threat_risk=risk, threat_source=threat_source, phase_source=phase_source,
            confidence_lowest_predicted=lowest, command_count=count, duration_us=duration_us,
            command_rate_per_minute=rate, behavior=behavior.to_dict(), encoding_version=ENCODING_VERSION,
            reason_codes=tuple(reasons))
        return BuildResult(observation, derivation,
                           SessionMemory(last_reliable_phase=reliable_phase, last_reliable_tier=reliable_tier))


__all__ = ["BEHAVIOR_RULESET", "BuildResult", "ClassificationView", "Observation", "ObservationBuilder",
           "ObservationDerivation", "ObservationInputError", "SessionMemory", "interpret_classification"]
