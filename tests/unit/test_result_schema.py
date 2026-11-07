"""Phase 9: common classification-result contract (schema v1.1, D-064).

The dataclass invariant tests run everywhere; the JSON-Schema conformance tests need `jsonschema`
(installed in .venv-ml) and are skipped, with a reason, where it is absent."""
import copy
import json
import math
from pathlib import Path

import pytest

from ai_core.classifier import LABELS
from ai_core.classifier.result import (
    ClassificationMetadata, ClassificationResult, FailureCategory, FallbackReason, InputError, Method,
    RuleEvidence, ScoreType, Status, build_failed_result, build_fallback_result, build_model_result,
)
from tests.classifier_fakes import prediction

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "phase0_contracts/schemas/classification-result.schema.json"
MD = ClassificationMetadata(command_count_total=7, full_session_rule="section0-v1",
                            commands_since_previous_classification=7)
EV = (RuleEvidence("R-DIS-001", 1, "Discovery", "uname"), RuleEvidence("R-PER-001", 1, "Persistence", "crontab"))
RSV = "cdp-rules-v1@sha256:0123456789abcdef"


def examples():
    """One result of every kind the router can produce."""
    return {
        "model_ok": build_model_result(session_id="s1", metadata=MD, prediction=prediction({"Discovery": 0.9}),
                                       latency_ms=95.0),
        "model_harmless": build_model_result(session_id="s1", metadata=MD,
                                             prediction=prediction({"Harmless": 0.8}), latency_ms=1.0),
        "model_multilabel": build_model_result(
            session_id="s1", metadata=MD,
            prediction=prediction({"Discovery": 0.99, "Persistence": 0.97, "Harmless": 0.6}), latency_ms=1.0),
        "model_uncertain": build_model_result(session_id="s1", metadata=MD, prediction=prediction(),
                                              latency_ms=1.0),
        "model_uncertain_with_rules": build_model_result(session_id="s1", metadata=MD, prediction=prediction(),
                                                         latency_ms=1.0, rule_evidence=EV, rule_set_version=RSV),
        "fallback_degraded": build_fallback_result(session_id="s1", metadata=MD,
                                                   reason=FallbackReason.MODEL_ARTIFACT_MISSING,
                                                   rule_evidence=EV, rule_set_version=RSV, latency_ms=0.2),
        "fallback_no_match": build_fallback_result(session_id="s1", metadata=MD,
                                                   reason=FallbackReason.INFERENCE_TIMEOUT, rule_evidence=(),
                                                   rule_set_version=RSV, latency_ms=2000.0,
                                                   failure_detail="inference_timeout"),
        "failed_invalid_input": build_failed_result(session_id="s1", metadata=MD,
                                                    category=FailureCategory.INVALID_INPUT,
                                                    failure_detail=InputError.TEXT_EMPTY.value, latency_ms=0.01),
        "failed_null_session": build_failed_result(session_id=None, metadata=None,
                                                   category=FailureCategory.INVALID_INPUT,
                                                   failure_detail=InputError.SESSION_ID_INVALID.value,
                                                   latency_ms=0.01),
        "failed_no_classifier": build_failed_result(session_id="s1", metadata=MD,
                                                    category=FailureCategory.FALLBACK_UNAVAILABLE,
                                                    fallback_reason=FallbackReason.MODEL_RUNTIME_MISSING,
                                                    preprocessing_version="section0-v1", latency_ms=0.01),
    }


# ---- semantics of the builders ---------------------------------------------------------------
def test_builders_produce_the_documented_method_and_status():
    ex = examples()
    expect = {
        "model_ok": (Method.DISTILBERT, Status.OK), "model_harmless": (Method.DISTILBERT, Status.OK),
        "model_multilabel": (Method.DISTILBERT, Status.OK), "model_uncertain": (Method.DISTILBERT, Status.UNCERTAIN),
        "model_uncertain_with_rules": (Method.DISTILBERT_WITH_RULE_EVIDENCE, Status.UNCERTAIN),
        "fallback_degraded": (Method.RULE_FALLBACK, Status.DEGRADED),
        "fallback_no_match": (Method.RULE_FALLBACK, Status.UNCERTAIN),
        "failed_invalid_input": (Method.NONE, Status.FAILED), "failed_null_session": (Method.NONE, Status.FAILED),
        "failed_no_classifier": (Method.NONE, Status.FAILED),
    }
    for k, r in ex.items():
        assert (r.method, r.status) == expect[k], k


def test_valid_harmless_is_an_ordinary_model_result():
    r = examples()["model_harmless"]
    assert r.predicted_labels == ("Harmless",) and r.status is Status.OK and r.fallback_reason is None


def test_multilabel_model_output_is_preserved_in_model_order():
    r = examples()["model_multilabel"]
    assert r.predicted_labels == ("Discovery", "Harmless", "Persistence")
    assert list(r.to_dict()["scores"]) == list(LABELS)


def test_supplementary_rules_do_not_change_model_labels_or_scores():
    plain, withr = examples()["model_uncertain"], examples()["model_uncertain_with_rules"]
    assert withr.predicted_labels == plain.predicted_labels == ()
    assert dict(withr.scores) == dict(plain.scores) and withr.score_type is ScoreType.MODEL_PROBABILITY
    assert [e.rule_id for e in withr.rule_evidence] == ["R-DIS-001", "R-PER-001"]


def test_rules_are_not_attached_to_a_definite_model_result():
    r = build_model_result(session_id="s1", metadata=MD, prediction=prediction({"Discovery": 0.9}),
                           latency_ms=1.0, rule_evidence=EV, rule_set_version=RSV)
    assert r.method is Method.DISTILBERT and r.rule_evidence == () and r.rule_set_version is None


def test_fallback_scores_are_heuristic_indicators_not_probabilities():
    d = examples()["fallback_degraded"].to_dict()
    assert d["score_type"] == "rule_score" and d["model_version"] is None and d["threshold"] is None
    assert d["scores"] == {l: (1.0 if l in ("Discovery", "Persistence") else 0.0) for l in LABELS}
    assert d["predicted_labels"] == ["Discovery", "Persistence"]


def test_no_rule_match_is_uncertain_not_harmless():
    d = examples()["fallback_no_match"].to_dict()
    assert d["status"] == "uncertain" and d["predicted_labels"] == [] and d["scores"] is None
    assert d["score_type"] is None and d["fallback_reason"] == "inference_timeout"


def test_failed_results_fabricate_nothing():
    for k in ("failed_invalid_input", "failed_null_session", "failed_no_classifier"):
        d = examples()[k].to_dict()
        assert d["predicted_labels"] == [] and d["scores"] is None and d["score_type"] is None
        assert d["model_version"] is None and d["rule_evidence"] == []


def test_to_dict_is_strict_json():
    for r in examples().values():
        json.dumps(r.to_dict(), allow_nan=False)


def test_metadata_from_phase7_session_row():
    row = {"session_id": "a0e08a2f3685", "command_count": 3, "full_session_rule": "section0-v1", "full_session": "x"}
    md = ClassificationMetadata.from_session(row, commands_since_previous_classification=3)
    assert md == ClassificationMetadata(3, "section0-v1", 3)


# ---- invariants enforced by the dataclass ------------------------------------------------------
def _kw(r: ClassificationResult, **over):
    d = {f: getattr(r, f) for f in r.__dataclass_fields__}
    d.update(over)
    return d


@pytest.mark.parametrize("name,over", [
    ("fallback_degraded", {"score_type": ScoreType.MODEL_PROBABILITY}),
    ("fallback_degraded", {"model_version": "x"}),
    ("fallback_degraded", {"predicted_labels": ("Discovery", "Harmless", "Persistence")}),
    ("fallback_degraded", {"scores": {l: 0.7 for l in LABELS}}),
    ("fallback_degraded", {"fallback_reason": None}),
    ("fallback_no_match", {"predicted_labels": ("Harmless",)}),
    ("model_ok", {"predicted_labels": ("Harmless",)}),                 # inconsistent with the scores
    ("model_ok", {"scores": dict(reversed(list(prediction().scores.items())))}),   # wrong label order
    ("model_ok", {"scores": {**prediction().scores, "Impact": math.nan}}),
    ("model_ok", {"fallback_reason": FallbackReason.INFERENCE_ERROR}),
    ("model_ok", {"status": Status.UNCERTAIN}),
    ("model_uncertain", {"status": Status.OK}),
    ("failed_invalid_input", {"predicted_labels": ("Discovery",)}),
    ("failed_invalid_input", {"scores": prediction().scores, "score_type": ScoreType.MODEL_PROBABILITY}),
    ("failed_invalid_input", {"fallback_reason": FallbackReason.INFERENCE_ERROR}),
    ("failed_no_classifier", {"session_id": None}),                     # null id only for invalid input
    ("failed_no_classifier", {"failure_category": None}),
    ("model_ok", {"failure_detail": "contains spaces and input"}),
    ("model_ok", {"classification_id": "not-a-uuid"}),
    ("model_ok", {"latency_ms": -1.0}),
])
def test_invariants_reject_inconsistent_results(name, over):
    with pytest.raises(ValueError):
        ClassificationResult(**_kw(examples()[name], **over))


# ---- JSON Schema conformance -------------------------------------------------------------------
@pytest.fixture(scope="module")
def validator():
    js = pytest.importorskip("jsonschema", reason="jsonschema not installed in this environment")
    schema = json.loads(SCHEMA_PATH.read_text())
    js.Draft202012Validator.check_schema(schema)
    return js.Draft202012Validator(schema, format_checker=js.Draft202012Validator.FORMAT_CHECKER)


def test_schema_is_version_1_1_and_closed():
    schema = json.loads(SCHEMA_PATH.read_text())
    assert schema["properties"]["schema_version"]["const"] == "1.1"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])


@pytest.mark.parametrize("name", list(examples()))
def test_every_result_kind_conforms_to_the_schema(validator, name):
    errors = sorted(validator.iter_errors(examples()[name].to_dict()), key=str)
    assert not errors, [e.message for e in errors]


def _mut(name, **over):
    d = copy.deepcopy(examples()[name].to_dict())
    d.update(over)
    return d


@pytest.mark.parametrize("doc", [
    _mut("fallback_degraded", score_type="model_probability"),      # heuristic scores sold as probabilities
    _mut("fallback_degraded", predicted_labels=["Discovery", "Harmless", "Persistence"]),
    _mut("fallback_degraded", scores={l: 0.7 for l in LABELS}),
    _mut("fallback_degraded", model_version="x"),
    _mut("fallback_no_match", predicted_labels=["Harmless"]),
    _mut("model_ok", predicted_labels=[]),                           # ok needs a label
    _mut("model_ok", fallback_reason="inference_error"),
    _mut("model_uncertain", predicted_labels=["Discovery"]),
    _mut("failed_invalid_input", scores={l: 0.0 for l in LABELS}, score_type="rule_score"),
    _mut("failed_invalid_input", predicted_labels=["Harmless"]),
    _mut("failed_no_classifier", session_id=None),
    _mut("failed_invalid_input", method="rule_fallback"),
    _mut("model_ok", schema_version="1.0"),
    _mut("model_ok", raw_text="uname -a"),                            # closed schema
    _mut("model_ok", failure_detail="free text with spaces"),
    _mut("model_ok", classification_id="not-a-uuid"),
    _mut("fallback_degraded", rule_evidence=[{"rule_id": "R-X-1", "rule_version": 1, "label": "Harmless",
                                              "matched": "x"}]),
])
def test_schema_rejects_inconsistent_documents(validator, doc):
    assert list(validator.iter_errors(doc)), doc
