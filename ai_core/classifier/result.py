"""Phase 9: the common classification result (schema v1.1, decision D-064) and request metadata.

The serialised form is phase0_contracts/schemas/classification-result.schema.json; the meaning of
every field is documented in docs/CLASSIFIER_ROUTER.md. ClassificationResult checks the same
invariants as the schema when it is constructed, so a rule-fallback result cannot carry
model probabilities, an invalid request cannot carry labels, and so on.

Standard library only: importable without torch.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from .contract import LABELS, PREPROCESSING_VERSION

SCHEMA_VERSION = "1.1"
INPUT_POLICY = "cumulative_prefix"   # command_text is the cumulative Phase 7 full_session


class Method(StrEnum):
    DISTILBERT = "distilbert"
    DISTILBERT_WITH_RULE_EVIDENCE = "distilbert_with_rule_evidence"   # uncertain model output + supplementary rules
    RULE_FALLBACK = "rule_fallback"
    NONE = "none"                                                     # nothing could classify the request


class Status(StrEnum):
    OK = "ok"                # valid, unambiguous model result (Harmless included)
    UNCERTAIN = "uncertain"  # a classifier ran but produced no definite label
    DEGRADED = "degraded"    # heuristic rule labels; the model was unavailable or failed
    FAILED = "failed"        # no classification at all (invalid input, or no classifier available)


class ScoreType(StrEnum):
    MODEL_PROBABILITY = "model_probability"
    RULE_SCORE = "rule_score"


class FallbackReason(StrEnum):
    """Why the model output was not used. Load-time reasons persist until the router is re-initialised."""
    MODEL_RUNTIME_MISSING = "model_runtime_missing"        # torch/transformers not importable
    MODEL_ARTIFACT_MISSING = "model_artifact_missing"      # checkpoint/tokenizer/config absent or unreadable
    MODEL_ARTIFACT_INVALID = "model_artifact_invalid"      # corrupt, incompatible, or SHA-256 mismatch
    MODEL_LOAD_ERROR = "model_load_error"                  # any other exception while loading
    MODEL_SMOKE_CHECK_FAILED = "model_smoke_check_failed"  # loaded, but the startup inference was invalid
    TOKENIZATION_ERROR = "tokenization_error"
    INFERENCE_ERROR = "inference_error"
    INFERENCE_TIMEOUT = "inference_timeout"
    MODEL_BUSY = "model_busy"                              # a timed-out inference is still running
    INVALID_OUTPUT = "invalid_output"                      # shape, labels, non-finite or out-of-range scores


class FailureCategory(StrEnum):
    INVALID_INPUT = "invalid_input"
    FALLBACK_UNAVAILABLE = "fallback_unavailable"   # rule engine failed to initialise
    FALLBACK_ERROR = "fallback_error"               # rule evaluation raised
    ROUTER_ERROR = "router_error"                   # unexpected internal error (should not happen)


class InputError(StrEnum):
    """failure_detail codes for FailureCategory.INVALID_INPUT."""
    SESSION_ID_INVALID = "session_id_invalid"
    TEXT_NOT_STR = "text_not_str"
    TEXT_EMPTY = "text_empty"
    TEXT_TOO_LARGE = "text_too_large"
    TEXT_NOT_SECTION0_V1 = "text_not_section0_v1"
    METADATA_INVALID = "metadata_invalid"
    PREPROCESSING_VERSION_MISMATCH = "preprocessing_version_mismatch"


@dataclass(frozen=True)
class ClassificationMetadata:
    """Context the router needs besides the text. Nothing else is passed (no raw events)."""
    command_count_total: int                     # Phase 7 sessions.command_count (non-empty commands)
    full_session_rule: str                       # Phase 7 sessions.full_session_rule; must be "section0-v1"
    commands_since_previous_classification: Optional[int] = None   # caller's cadence (Phase 10); optional

    @classmethod
    def from_session(cls, row: Mapping[str, Any],
                     commands_since_previous_classification: Optional[int] = None) -> "ClassificationMetadata":
        """Build from a Phase 7 ``ai_core.sessions.manager.get_session()`` row."""
        return cls(command_count_total=row["command_count"], full_session_rule=row["full_session_rule"],
                   commands_since_previous_classification=commands_since_previous_classification)


@dataclass(frozen=True)
class RuleEvidence:
    rule_id: str
    rule_version: int
    label: str
    matched: str          # the rule's own pattern that matched; never raw input

    def to_dict(self) -> Dict[str, Any]:
        return {"rule_id": self.rule_id, "rule_version": self.rule_version, "label": self.label,
                "matched": self.matched}


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_unit_float(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0.0 <= v <= 1.0


@dataclass(frozen=True)
class ClassificationResult:
    session_id: Optional[str]
    classification_id: str
    command_count_total: Optional[int]
    commands_since_previous_classification: Optional[int]
    method: Method
    status: Status
    score_type: Optional[ScoreType]
    scores: Optional[Mapping[str, float]]
    predicted_labels: Tuple[str, ...]
    threshold: Optional[float]
    input_truncated: Optional[bool]
    model_version: Optional[str]
    preprocessing_version: Optional[str]
    fallback_reason: Optional[FallbackReason]
    failure_category: Optional[FailureCategory]
    failure_detail: Optional[str]
    rule_evidence: Tuple[RuleEvidence, ...]
    rule_set_version: Optional[str]
    latency_ms: float
    schema_version: str = SCHEMA_VERSION
    input_policy: str = INPUT_POLICY

    def __post_init__(self):
        if self.scores is not None:
            object.__setattr__(self, "scores", MappingProxyType(dict(self.scores)))
        object.__setattr__(self, "predicted_labels", tuple(self.predicted_labels))
        object.__setattr__(self, "rule_evidence", tuple(self.rule_evidence))
        problems = _invariant_violations(self)
        if problems:
            raise ValueError("invalid ClassificationResult: " + "; ".join(problems))

    @property
    def is_model_result(self) -> bool:
        return self.method in (Method.DISTILBERT, Method.DISTILBERT_WITH_RULE_EVIDENCE)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-ready dict conforming to classification-result.schema.json v1.1."""
        def val(e):
            return None if e is None else e.value
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "classification_id": self.classification_id,
            "command_count_total": self.command_count_total,
            "commands_since_previous_classification": self.commands_since_previous_classification,
            "input_policy": self.input_policy,
            "method": self.method.value,
            "status": self.status.value,
            "score_type": val(self.score_type),
            "scores": None if self.scores is None else {k: float(self.scores[k]) for k in LABELS},
            "predicted_labels": list(self.predicted_labels),
            "threshold": self.threshold,
            "input_truncated": self.input_truncated,
            "model_version": self.model_version,
            "preprocessing_version": self.preprocessing_version,
            "fallback_reason": val(self.fallback_reason),
            "failure_category": val(self.failure_category),
            "failure_detail": self.failure_detail,
            "rule_evidence": [e.to_dict() for e in self.rule_evidence],
            "rule_set_version": self.rule_set_version,
            "latency_ms": self.latency_ms,
        }


def _invariant_violations(r: ClassificationResult) -> list:  # noqa: C901 - one flat checklist mirroring the schema
    p = []
    if r.schema_version != SCHEMA_VERSION:
        p.append("schema_version")
    if not isinstance(r.method, Method) or not isinstance(r.status, Status):
        return p + ["method/status must be enum members"]
    if r.score_type is not None and not isinstance(r.score_type, ScoreType):
        p.append("score_type must be a ScoreType")
    if r.fallback_reason is not None and not isinstance(r.fallback_reason, FallbackReason):
        p.append("fallback_reason must be a FallbackReason")
    if r.failure_category is not None and not isinstance(r.failure_category, FailureCategory):
        p.append("failure_category must be a FailureCategory")
    try:
        uuid.UUID(r.classification_id)
    except (ValueError, TypeError, AttributeError):
        p.append("classification_id must be a UUID string")
    if r.session_id is not None and not (isinstance(r.session_id, str) and r.session_id):
        p.append("session_id must be a non-empty string or None")
    if r.command_count_total is not None and not (_is_int(r.command_count_total) and r.command_count_total >= 0):
        p.append("command_count_total must be an int >= 0 or None")
    c = r.commands_since_previous_classification
    if c is not None and not (_is_int(c) and c >= 0):
        p.append("commands_since_previous_classification must be an int >= 0 or None")
    if (r.session_id is None or r.command_count_total is None) and not (
            r.status is Status.FAILED and r.failure_category is FailureCategory.INVALID_INPUT):
        p.append("a null session_id/command_count_total is allowed only for an invalid_input failure")
    if len(set(r.predicted_labels)) != len(r.predicted_labels) or any(l not in LABELS for l in r.predicted_labels):
        p.append("predicted_labels must be unique project labels")
    if r.scores is not None:
        if tuple(r.scores) != LABELS or not all(_is_unit_float(v) for v in r.scores.values()):
            p.append("scores must hold all 7 labels (model order) with finite values in [0, 1]")
    if (r.scores is None) != (r.score_type is None):
        p.append("scores and score_type must both be set or both be None")
    if r.failure_detail is not None and not (isinstance(r.failure_detail, str) and r.failure_detail[:1].isalpha()
                                             and len(r.failure_detail) <= 64
                                             and r.failure_detail.replace("_", "").isalnum()
                                             and r.failure_detail.isascii()):
        p.append("failure_detail must be a short code")
    if not (isinstance(r.latency_ms, (int, float)) and math.isfinite(r.latency_ms) and r.latency_ms >= 0):
        p.append("latency_ms must be finite and >= 0")
    for e in r.rule_evidence:
        if not isinstance(e, RuleEvidence) or e.label not in LABELS or e.label == "Harmless":
            p.append("rule_evidence items must be RuleEvidence for a non-Harmless label")
            break
    labels, ev_labels = set(r.predicted_labels), {e.label for e in r.rule_evidence if isinstance(e, RuleEvidence)}

    if r.method in (Method.DISTILBERT, Method.DISTILBERT_WITH_RULE_EVIDENCE):
        if r.status not in (Status.OK, Status.UNCERTAIN):
            p.append("model results are ok or uncertain")
        if r.score_type is not ScoreType.MODEL_PROBABILITY or r.scores is None:
            p.append("model results carry model probabilities")
        if not (isinstance(r.model_version, str) and r.model_version):
            p.append("model results need model_version")
        if r.preprocessing_version != PREPROCESSING_VERSION:
            p.append("model results need the contract preprocessing_version")
        if not _is_unit_float(r.threshold) or not isinstance(r.input_truncated, bool):
            p.append("model results need threshold and input_truncated")
        if r.fallback_reason is not None or r.failure_category is not None:
            p.append("model results have no fallback_reason/failure_category")
        if r.scores is not None and _is_unit_float(r.threshold) and \
                tuple(l for l in LABELS if r.scores[l] >= r.threshold) != tuple(r.predicted_labels):
            p.append("predicted_labels must equal the labels whose probability >= threshold, in model order")
        if (r.status is Status.OK) != bool(r.predicted_labels):
            p.append("a model result is ok iff it has at least one label")
        if r.method is Method.DISTILBERT and r.rule_evidence:
            p.append("method distilbert carries no rule evidence")
        if r.method is Method.DISTILBERT_WITH_RULE_EVIDENCE and (r.status is not Status.UNCERTAIN or not r.rule_evidence):
            p.append("distilbert_with_rule_evidence is only for uncertain results with rule evidence")
    elif r.method is Method.RULE_FALLBACK:
        if r.fallback_reason is None:
            p.append("rule fallback results need fallback_reason")
        if r.score_type is ScoreType.MODEL_PROBABILITY:
            p.append("rule fallback scores are never model probabilities")
        if r.model_version is not None or r.threshold is not None or r.input_truncated is not None:
            p.append("rule fallback results have no model_version/threshold/input_truncated")
        if r.failure_category is not None:
            p.append("rule fallback results have no failure_category")
        if "Harmless" in labels:
            p.append("the rule fallback never emits Harmless")
        if r.status is Status.DEGRADED:
            if not labels or labels != ev_labels or r.score_type is not ScoreType.RULE_SCORE or r.scores is None:
                p.append("degraded results need labels equal to the rule-evidence labels and rule scores")
            elif any(r.scores[l] != (1.0 if l in labels else 0.0) for l in LABELS):
                p.append("rule scores are 1.0 for matched labels and 0.0 otherwise")
        elif r.status is Status.UNCERTAIN:
            if labels or r.scores is not None or r.rule_evidence:
                p.append("an uncertain fallback result (no rule matched) has no labels, scores or evidence")
        else:
            p.append("rule fallback results are degraded or uncertain")
    else:  # Method.NONE
        if r.status is not Status.FAILED:
            p.append("method none implies status failed")
        if r.scores is not None or labels or r.rule_evidence or r.model_version is not None \
                or r.threshold is not None or r.input_truncated is not None:
            p.append("failed results carry no labels, scores, evidence or model fields")
        if r.failure_category is None:
            p.append("failed results need failure_category")
    if r.status is Status.FAILED and r.method is not Method.NONE:
        p.append("status failed implies method none")
    if r.failure_category is FailureCategory.INVALID_INPUT and r.fallback_reason is not None:
        p.append("invalid input never reaches the fallback")
    return p


# ---- builders used by the router (and tests) --------------------------------------------------

def new_classification_id() -> str:
    return str(uuid.uuid4())


def build_model_result(*, session_id: str, metadata: ClassificationMetadata, prediction, latency_ms: float,
                       rule_evidence: Sequence[RuleEvidence] = (), rule_set_version: Optional[str] = None,
                       classification_id: Optional[str] = None) -> ClassificationResult:
    """From a validated Phase 8 Prediction. Status follows from the labels; rules only add evidence."""
    labels = tuple(prediction.predicted_labels)
    evidence = tuple(rule_evidence) if not labels else ()
    method = Method.DISTILBERT_WITH_RULE_EVIDENCE if evidence else Method.DISTILBERT
    return ClassificationResult(
        session_id=session_id, classification_id=classification_id or new_classification_id(),
        command_count_total=metadata.command_count_total,
        commands_since_previous_classification=metadata.commands_since_previous_classification,
        method=method, status=Status.OK if labels else Status.UNCERTAIN,
        score_type=ScoreType.MODEL_PROBABILITY, scores=dict(prediction.scores), predicted_labels=labels,
        threshold=float(prediction.threshold), input_truncated=bool(prediction.truncated),
        model_version=prediction.model_version, preprocessing_version=prediction.preprocessing_version,
        fallback_reason=None, failure_category=None, failure_detail=None, rule_evidence=evidence,
        rule_set_version=rule_set_version if evidence else None, latency_ms=latency_ms)


def build_fallback_result(*, session_id: str, metadata: ClassificationMetadata, reason: FallbackReason,
                          rule_evidence: Sequence[RuleEvidence], rule_set_version: str, latency_ms: float,
                          failure_detail: Optional[str] = None,
                          classification_id: Optional[str] = None) -> ClassificationResult:
    """Rule fallback after a genuine model failure. No matching rule => uncertain, never Harmless."""
    evidence = tuple(rule_evidence)
    labels = tuple(l for l in LABELS if any(e.label == l for e in evidence))
    return ClassificationResult(
        session_id=session_id, classification_id=classification_id or new_classification_id(),
        command_count_total=metadata.command_count_total,
        commands_since_previous_classification=metadata.commands_since_previous_classification,
        method=Method.RULE_FALLBACK, status=Status.DEGRADED if labels else Status.UNCERTAIN,
        score_type=ScoreType.RULE_SCORE if labels else None,
        scores={l: (1.0 if l in labels else 0.0) for l in LABELS} if labels else None,
        predicted_labels=labels, threshold=None, input_truncated=None, model_version=None,
        preprocessing_version=PREPROCESSING_VERSION, fallback_reason=reason, failure_category=None,
        failure_detail=failure_detail, rule_evidence=evidence, rule_set_version=rule_set_version,
        latency_ms=latency_ms)


def build_failed_result(*, session_id: Optional[str], metadata: Optional[ClassificationMetadata],
                        category: FailureCategory, latency_ms: float, failure_detail: Optional[str] = None,
                        fallback_reason: Optional[FallbackReason] = None,
                        preprocessing_version: Optional[str] = None,
                        classification_id: Optional[str] = None) -> ClassificationResult:
    """No classification produced. Nothing is fabricated: no labels, no scores."""
    return ClassificationResult(
        session_id=session_id, classification_id=classification_id or new_classification_id(),
        command_count_total=None if metadata is None else metadata.command_count_total,
        commands_since_previous_classification=None if metadata is None
        else metadata.commands_since_previous_classification,
        method=Method.NONE, status=Status.FAILED, score_type=None, scores=None, predicted_labels=(),
        threshold=None, input_truncated=None, model_version=None, preprocessing_version=preprocessing_version,
        fallback_reason=fallback_reason, failure_category=category, failure_detail=failure_detail,
        rule_evidence=(), rule_set_version=None, latency_ms=latency_ms)
