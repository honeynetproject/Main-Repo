"""Phase 9 ClassifierRouter UNIT tests with controlled FAKES (tests/classifier_fakes.py).

They prove routing, validation, failure containment, timeout, health, logging and privacy logic.
They do not prove the real checkpoint works: see tests/integration/test_router_real.py.
Everything here runs without torch except the few tests marked with `needs_torch`, which drive the
real Phase 8 SessionClassifier with a stub model/tokenizer to check the typed loader errors."""
import json
import logging
import math
import re
import sys
import threading
import time
from pathlib import Path

import pytest

from ai_core.classifier import LABELS
from ai_core.classifier.errors import (
    InferenceError, InvalidInputError, InvalidOutputError, ModelArtifactError, TokenizationError,
)
from ai_core.classifier.result import (
    ClassificationMetadata, ClassificationResult, FailureCategory, FallbackReason, InputError, Method,
    ScoreType, Status,
)
from ai_core.classifier.router import (
    DEFAULT_MAX_INPUT_CHARS, DEFAULT_TIMEOUT_MS, SMOKE_TEXT, ClassifierRouter, RouterSettings,
)
from ai_core.classifier.rules import RuleEngine
from tests.classifier_fakes import (
    CORRUPT, MISSING, TEXT, BlockingBehaviour, SpyRules, after_smoke, make_router, prediction, with_fields,
)

ROOT = Path(__file__).resolve().parents[2]
MD = ClassificationMetadata(command_count_total=7, full_session_rule="section0-v1")
SID = "df4e2975db2d"
ROUTER_LOG = "ai_core.classifier.router"


def classify(router, text=TEXT, sid=SID, md=MD):
    r = router.classify(sid, text, md)
    assert isinstance(r, ClassificationResult)
    return r


# ==== 11.1 normal model operation =====================================================================
def test_model_is_loaded_once_at_initialisation_and_never_again():
    router, adapter, cls = make_router()
    assert (cls.check_calls, cls.load_calls) == (1, 1)
    for _ in range(25):
        classify(router)
    assert (cls.check_calls, cls.load_calls) == (1, 1)
    assert router.health().model_load_attempts == 1


def test_text_reaches_the_phase8_adapter_unchanged():
    router, adapter, _ = make_router()
    classify(router, TEXT)
    assert adapter.calls == [SMOKE_TEXT, TEXT]        # start-up smoke check, then the request verbatim


def test_router_does_not_reimplement_preprocessing_or_model_code():
    src = (ROOT / "ai_core/classifier/router.py").read_text()
    for banned in ("transformers", "Tokenizer", "torch.", "sigmoid", "max_length", "truncation",
                   "decode_session", "base64", "mlb", "softmax", "load_state_dict"):
        assert banned not in src, banned
    assert "clean_full_session(text)" in src        # used only to verify the input is already section0-v1


def test_valid_model_output_keeps_label_order_and_probabilities():
    p = prediction({"Discovery": 0.97, "Persistence": 0.81})
    router, _, _ = make_router(p)
    r = classify(router)
    assert (r.method, r.status, r.score_type) == (Method.DISTILBERT, Status.OK, ScoreType.MODEL_PROBABILITY)
    assert tuple(r.scores) == LABELS and dict(r.scores) == p.scores
    assert r.predicted_labels == ("Discovery", "Persistence")
    assert r.threshold == 0.5 and r.preprocessing_version == "section0-v1"


def test_multilabel_output_is_preserved():
    router, _, _ = make_router(prediction({"Defense Evasion": 0.6, "Discovery": 0.99, "Execution": 0.7,
                                           "Persistence": 0.95}))
    assert classify(router).predicted_labels == ("Defense Evasion", "Discovery", "Execution", "Persistence")


def test_valid_harmless_is_a_normal_model_result_and_does_not_invoke_rules():
    spy = SpyRules()
    router, _, _ = make_router(prediction({"Harmless": 0.93}), rules=spy)
    r = classify(router, "crontab -l uname")              # rules WOULD match; they must not be consulted
    assert (r.method, r.status, r.predicted_labels) == (Method.DISTILBERT, Status.OK, ("Harmless",))
    assert r.fallback_reason is None and r.rule_evidence == () and spy.calls == 0


def test_latency_and_model_version_are_populated():
    ticks = iter(range(0, 10_000, 5))                     # deterministic clock: +5 ms per reading

    router, adapter, _ = make_router(clock=lambda: next(ticks) / 1000.0)
    r = classify(router)
    assert r.model_version == adapter.model_version == router.health().model_version
    assert r.latency_ms > 0 and math.isfinite(r.latency_ms)


# ==== 11.2 model failure and fallback =================================================================
START_FAILURES = [
    ({"check_exc": MISSING}, FallbackReason.MODEL_ARTIFACT_MISSING, "ModelArtifactError"),
    ({"check_exc": ModelArtifactError("missing model artifact(s): /x/distilbert-base-uncased/vocab.txt")},
     FallbackReason.MODEL_ARTIFACT_MISSING, "ModelArtifactError"),
    ({"load_exc": CORRUPT}, FallbackReason.MODEL_ARTIFACT_INVALID, "ModelArtifactError"),
    ({"load_exc": ModelArtifactError("classifier head shape (6, 768) != (7, 768)")},
     FallbackReason.MODEL_ARTIFACT_INVALID, "ModelArtifactError"),
    ({"load_exc": ModelArtifactError("checkpoint sha256 mismatch")}, FallbackReason.MODEL_ARTIFACT_INVALID,
     "ModelArtifactError"),
    ({"load_exc": RuntimeError("unexpected")}, FallbackReason.MODEL_LOAD_ERROR, "RuntimeError"),
    ({"load_exc": MemoryError()}, FallbackReason.MODEL_LOAD_ERROR, "MemoryError"),
    ({"load_exc": ImportError("libtorch")}, FallbackReason.MODEL_RUNTIME_MISSING, "ImportError"),
    ({"check_exc": OSError("io")}, FallbackReason.MODEL_LOAD_ERROR, "OSError"),
]


@pytest.mark.parametrize("kw,reason,detail", START_FAILURES)
def test_start_up_failures_leave_ai_core_running_in_fallback_mode(kw, reason, detail):
    router, adapter, cls = make_router(**kw)                # must not raise
    h = router.health()
    assert (h.mode, h.model_state, h.model_failure_reason, h.model_failure_detail) == \
        ("rule_fallback", "unavailable", reason.value, detail)
    assert h.model_load_attempts == 1 and adapter.calls == []
    r = classify(router, "crontab -l uname -a")
    assert (r.method, r.status, r.fallback_reason) == (Method.RULE_FALLBACK, Status.DEGRADED, reason)
    assert r.model_version is None and r.score_type is ScoreType.RULE_SCORE
    assert [e.rule_id for e in r.rule_evidence] == ["R-DIS-001", "R-PER-001"]


def test_missing_torch_runtime_routes_to_fallback(monkeypatch):
    monkeypatch.setitem(sys.modules, "ai_core.classifier.loader", None)    # import now fails
    router = ClassifierRouter(settings=RouterSettings(), rules_factory=RuleEngine.default)
    h = router.health()
    assert (h.mode, h.model_failure_reason) == ("rule_fallback", "model_runtime_missing")
    assert classify(router, "uname").status is Status.DEGRADED


def test_smoke_check_failure_marks_model_unavailable():
    router, _, _ = make_router(InferenceError("forward pass failed: RuntimeError"))
    h = router.health()
    assert (h.model_state, h.model_failure_reason, h.model_failure_detail) == \
        ("unavailable", "model_smoke_check_failed", "inference_error")
    r = classify(router)
    assert r.method is Method.RULE_FALLBACK and r.fallback_reason is FallbackReason.MODEL_SMOKE_CHECK_FAILED


def test_smoke_check_rejects_invalid_output():
    router, _, _ = make_router(with_fields(prediction(), threshold=0.7))
    assert router.health().model_failure_detail == "invalid_output"


REQUEST_FAILURES = [
    (TokenizationError("tokenizer failed: ValueError"), FallbackReason.TOKENIZATION_ERROR, "TokenizationError"),
    (InferenceError("forward pass failed: RuntimeError"), FallbackReason.INFERENCE_ERROR, "InferenceError"),
    (InvalidOutputError("unexpected logits shape (1, 6)"), FallbackReason.INVALID_OUTPUT, "InvalidOutputError"),
    (InvalidOutputError("non-finite logits"), FallbackReason.INVALID_OUTPUT, "InvalidOutputError"),
    (InvalidInputError("empty session text"), FallbackReason.INFERENCE_ERROR, "InvalidInputError"),
    (RuntimeError("anything"), FallbackReason.INFERENCE_ERROR, "RuntimeError"),
    (KeyboardInterrupt(), FallbackReason.INFERENCE_ERROR, "KeyboardInterrupt"),   # raised in the worker thread
]


@pytest.mark.parametrize("exc,reason,detail", REQUEST_FAILURES)
def test_per_request_model_failures_route_to_fallback(exc, reason, detail):
    router, _, cls = make_router(after_smoke(exc))
    r = classify(router, "chmod x ./x")
    assert (r.method, r.status, r.fallback_reason, r.failure_detail) == \
        (Method.RULE_FALLBACK, Status.DEGRADED, reason, detail)
    assert r.predicted_labels == ("Execution",) and r.score_type is ScoreType.RULE_SCORE
    assert router.health().mode == "distilbert" and cls.load_calls == 1       # no reload, model still loaded


BAD_OUTPUTS = [
    (prediction(probs={"Discovery": 0.9}, default=0.1), "drop_label", "label_mismatch"),
    (prediction(), "reorder", "label_mismatch"),
    (with_fields(prediction(), scores={**prediction().scores, "Impact": float("nan")}), None, "score_invalid"),
    (with_fields(prediction(), scores={**prediction().scores, "Impact": float("inf")}), None, "score_invalid"),
    (with_fields(prediction(), scores={**prediction().scores, "Impact": 1.5}), None, "score_invalid"),
    (with_fields(prediction(), scores={**prediction().scores, "Impact": True}), None, "score_invalid"),
    (with_fields(prediction(), predicted_labels=("Harmless",)), None, "labels_inconsistent"),
    (with_fields(prediction(), predicted_labels=["Discovery"]), None, "labels_inconsistent"),
    (with_fields(prediction(), threshold=0.7), None, "threshold_mismatch"),
    (with_fields(prediction(), preprocessing_version="section0-v2"), None, "preprocessing_mismatch"),
    (with_fields(prediction(), model_version="other.pth"), None, "model_version_mismatch"),
    (with_fields(prediction(), token_count=0), None, "token_info_invalid"),
    (with_fields(prediction(), token_count=129), None, "token_info_invalid"),
    (with_fields(prediction(), truncated="no"), None, "token_info_invalid"),
    (None, None, "prediction_unreadable"),
    ("not a prediction", None, "prediction_unreadable"),
]


@pytest.mark.parametrize("pred,mutation,code", BAD_OUTPUTS)
def test_invalid_model_output_is_never_accepted(pred, mutation, code):
    if mutation == "drop_label":
        pred = with_fields(pred, scores={k: v for k, v in pred.scores.items() if k != "Other"})
    elif mutation == "reorder":
        pred = with_fields(pred, scores=dict(reversed(list(pred.scores.items()))))
    router, _, _ = make_router(after_smoke(lambda t: pred))
    r = classify(router, "uname")
    assert (r.method, r.fallback_reason, r.failure_detail) == (Method.RULE_FALLBACK, FallbackReason.INVALID_OUTPUT, code)
    assert r.score_type is ScoreType.RULE_SCORE and r.model_version is None


def test_inference_timeout_routes_to_fallback_and_marks_model_busy():
    blocker = BlockingBehaviour()
    router, adapter, _ = make_router(after_smoke(blocker), timeout_ms=60)
    t0 = time.perf_counter()
    r = classify(router, "uname")
    elapsed = time.perf_counter() - t0
    assert (r.method, r.fallback_reason, r.status) == (Method.RULE_FALLBACK, FallbackReason.INFERENCE_TIMEOUT,
                                                       Status.DEGRADED)
    assert 0.05 <= elapsed < 2.0 and r.latency_ms >= 50
    assert router.health().model_state == "busy" and router.health().mode == "rule_fallback"

    # while the abandoned call runs, requests do NOT start another inference (no queue, no thread growth)
    n_calls = len(adapter.calls)
    r2 = classify(router, "uname")
    assert r2.fallback_reason is FallbackReason.MODEL_BUSY and len(adapter.calls) == n_calls

    # once it finishes, its late result is discarded and the model is used again
    blocker.release()
    for _ in range(200):
        if router.health().model_state == "available":
            break
        time.sleep(0.01)
    blocker.result = prediction({"Discovery": 0.9})
    router_after = classify(router, "uname")
    assert router_after.method is Method.DISTILBERT       # the blocker returns immediately now
    assert router.health().counters["late_completions"] == 1
    assert router.health().counters["fallback_reason.inference_timeout"] == 1


def test_slow_first_inference_does_not_fail_the_smoke_check_under_a_tight_request_timeout():
    def slow(text):
        time.sleep(0.15)
        return prediction({"Discovery": 0.9})
    router, _, _ = make_router(slow, timeout_ms=30)
    assert router.health().model_state == "available"                 # smoke used the start-up budget
    assert classify(router, "uname").fallback_reason is FallbackReason.INFERENCE_TIMEOUT   # live calls use 30 ms


def test_hung_smoke_check_is_bounded_and_leaves_the_model_unavailable(monkeypatch):
    import ai_core.classifier.router as router_mod
    monkeypatch.setattr(router_mod, "SMOKE_TIMEOUT_S", 0.1)
    blocker = BlockingBehaviour()
    t0 = time.perf_counter()
    router, _, _ = make_router(blocker, timeout_ms=50)
    assert time.perf_counter() - t0 < 2.0
    h = router.health()
    blocker.release()
    assert (h.model_state, h.model_failure_reason, h.model_failure_detail) == \
        ("unavailable", "model_smoke_check_failed", "inference_timeout")
    assert classify(router, "uname").method is Method.RULE_FALLBACK


def test_timed_out_router_never_reports_success_for_that_request():
    blocker = BlockingBehaviour(result=prediction({"Harmless": 0.99}))
    router, _, _ = make_router(after_smoke(blocker), timeout_ms=30)
    r = classify(router, "hello exit")
    blocker.release()
    assert r.method is Method.RULE_FALLBACK and r.status is Status.UNCERTAIN and r.predicted_labels == ()


# ---- input validation --------------------------------------------------------------------------------
@pytest.mark.parametrize("text,detail", [
    ("", InputError.TEXT_EMPTY), ("   ", InputError.TEXT_EMPTY), ("\n\t", InputError.TEXT_EMPTY),
    (None, InputError.TEXT_NOT_STR), (b"uname", InputError.TEXT_NOT_STR), (5, InputError.TEXT_NOT_STR),
    (["uname"], InputError.TEXT_NOT_STR),
    ("cat /etc/passwd | grep root", InputError.TEXT_NOT_SECTION0_V1),       # raw command, not cleaned
    ("uname -a ; ls", InputError.TEXT_NOT_SECTION0_V1),
    ("uname  -a", InputError.TEXT_NOT_SECTION0_V1),                         # double space
    (" uname", InputError.TEXT_NOT_SECTION0_V1),
    ("uname\x00", InputError.TEXT_NOT_SECTION0_V1),
    ("python3", InputError.TEXT_NOT_SECTION0_V1),                           # trailing digits are stripped by section0-v1
    ("export A=1", InputError.TEXT_NOT_SECTION0_V1),
    ("ls \ud800", InputError.TEXT_NOT_SECTION0_V1),                         # lone surrogate
    ("x" * (DEFAULT_MAX_INPUT_CHARS + 1), InputError.TEXT_TOO_LARGE),
])
def test_malformed_or_empty_input_is_rejected_explicitly_never_harmless(text, detail):
    spy = SpyRules()
    router, adapter, _ = make_router(prediction({"Harmless": 0.99}), rules=spy)
    r = classify(router, text)
    assert (r.method, r.status, r.failure_category, r.failure_detail) == \
        (Method.NONE, Status.FAILED, FailureCategory.INVALID_INPUT, detail.value)
    assert r.predicted_labels == () and r.scores is None and r.fallback_reason is None
    assert adapter.calls == [SMOKE_TEXT] and spy.calls == 0               # neither path was asked


@pytest.mark.parametrize("sid", [None, "", "a b", "x" * 129, 5, "id\n", "\x1b[31m"])
def test_missing_or_invalid_session_id_is_rejected(sid):
    router, _, _ = make_router()
    r = router.classify(sid, TEXT, MD)
    assert r.session_id is None and r.failure_detail == InputError.SESSION_ID_INVALID.value
    assert r.status is Status.FAILED and r.command_count_total == 7


@pytest.mark.parametrize("md", [None, {"command_count_total": 1, "full_session_rule": "section0-v1"},
                                ClassificationMetadata(-1, "section0-v1"), ClassificationMetadata(True, "section0-v1"),
                                ClassificationMetadata(1.0, "section0-v1"), ClassificationMetadata(1, None),
                                ClassificationMetadata(1, "section0-v1", -2)])
def test_invalid_metadata_is_rejected(md):
    router, _, _ = make_router()
    r = router.classify(SID, TEXT, md)
    assert r.failure_detail == InputError.METADATA_INVALID.value and r.command_count_total is None
    assert r.session_id == SID


def test_preprocessing_version_mismatch_is_rejected():
    router, _, _ = make_router()
    r = router.classify(SID, TEXT, ClassificationMetadata(7, "section0-v2"))
    assert r.failure_detail == InputError.PREPROCESSING_VERSION_MISMATCH.value


def test_very_long_input_is_passed_whole_to_phase8_which_truncates():
    long_text = " ".join(["uname", "ls"] * 5_000)                           # 10,000 tokens, ~40k chars
    router, adapter, _ = make_router(after_smoke(lambda t: prediction({"Discovery": 0.9}, token_count=128,
                                                                        truncated=True)))
    r = classify(router, long_text)
    assert adapter.calls[-1] == long_text and r.input_truncated is True and r.status is Status.OK


def test_input_above_the_cap_is_rejected_in_bounded_time():
    router, adapter, _ = make_router()
    t0 = time.perf_counter()
    r = classify(router, "a " * 2_000_000)
    assert time.perf_counter() - t0 < 0.5 and r.failure_detail == "text_too_large" and len(adapter.calls) == 1


def test_validation_of_input_at_the_cap_is_bounded():
    router, _, _ = make_router()
    text = ("uname " * 50_000)[:DEFAULT_MAX_INPUT_CHARS].strip()
    t0 = time.perf_counter()
    classify(router, text)
    assert time.perf_counter() - t0 < 2.0


# ---- fallback semantics ---------------------------------------------------------------------------------
def test_fallback_is_heuristic_with_rule_evidence():
    router, _, _ = make_router(check_exc=MISSING)
    r = classify(router, "crontab -l uname -a chmod x")
    d = r.to_dict()
    assert d["method"] == "rule_fallback" and d["score_type"] == "rule_score" and d["model_version"] is None
    assert {e["rule_id"] for e in d["rule_evidence"]} == {"R-PER-001", "R-DIS-001", "R-EXE-001"}
    assert d["rule_set_version"] == RuleEngine.default().version


def test_no_rule_match_after_model_failure_is_uncertain_never_harmless():
    router, _, _ = make_router(check_exc=MISSING)
    r = classify(router, "hello exit")
    assert (r.method, r.status, r.predicted_labels, r.scores) == (Method.RULE_FALLBACK, Status.UNCERTAIN, (), None)
    assert "Harmless" not in r.predicted_labels


def test_multiple_rules_give_multiple_labels():
    router, _, _ = make_router(check_exc=MISSING)
    r = classify(router, "cd /dev/shm chattr i crontab uname nohup")
    assert r.predicted_labels == ("Defense Evasion", "Discovery", "Execution", "Persistence")


def test_fallback_is_deterministic():
    router, _, _ = make_router(check_exc=MISSING)
    a = classify(router, "crontab uname ./x").to_dict()
    b = classify(router, "crontab uname ./x").to_dict()
    for d in (a, b):
        d.pop("classification_id")
        d.pop("latency_ms")
    assert a == b


def test_rule_engine_exception_during_fallback_is_contained():
    router, _, _ = make_router(check_exc=MISSING, rules=SpyRules(exc=RuntimeError("bug")))
    r = classify(router)
    assert (r.method, r.status, r.failure_category, r.fallback_reason) == \
        (Method.NONE, Status.FAILED, FailureCategory.FALLBACK_ERROR, FallbackReason.MODEL_ARTIFACT_MISSING)
    assert r.predicted_labels == () and r.scores is None


def test_rule_engine_exception_during_supplementary_evidence_keeps_the_model_result():
    router, _, _ = make_router(prediction(), rules=SpyRules(exc=RuntimeError("bug")))
    r = classify(router)
    assert (r.method, r.status, r.rule_evidence) == (Method.DISTILBERT, Status.UNCERTAIN, ())


def test_rule_engine_init_failure_is_reported_and_does_not_claim_readiness():
    def broken():
        raise ValueError("bad table")
    router, _, _ = make_router(rules_factory=broken)
    h = router.health()
    assert (h.mode, h.fallback_available, h.fallback_failure_detail, h.rule_set_version) == \
        ("distilbert", False, "ValueError", None)
    assert classify(router).status is Status.OK                       # model path unaffected


def _broken_rules():
    raise RuntimeError("rule table unavailable")


@pytest.mark.parametrize("kw", [{"check_exc": MISSING}, {"behaviour": after_smoke(InferenceError("x"))}])
def test_no_classifier_available_gives_explicit_failure_without_fabrication(kw):
    kw = dict(kw)
    behaviour = kw.pop("behaviour", None)
    router, _, _ = make_router(behaviour, rules_factory=_broken_rules, **kw)
    r = classify(router)
    assert (r.method, r.status, r.failure_category) == (Method.NONE, Status.FAILED, FailureCategory.FALLBACK_UNAVAILABLE)
    assert r.fallback_reason is not None and r.predicted_labels == () and r.scores is None
    if "check_exc" in kw:
        assert router.health().mode == "unavailable"


def test_bad_rule_engine_object_is_rejected_at_init():
    router, _, _ = make_router(rules_factory=lambda: object())
    assert router.health().fallback_available is False


# ==== 11.3 uncertainty and result semantics =============================================================
def test_ambiguous_model_output_is_uncertain_not_forced_to_a_label():
    router, _, _ = make_router(prediction({"Discovery": 0.49, "Persistence": 0.3}), rules=SpyRules())
    r = classify(router, "hello exit")                           # no rule evidence either
    assert (r.method, r.status, r.predicted_labels) == (Method.DISTILBERT, Status.UNCERTAIN, ())
    assert r.scores["Discovery"] == pytest.approx(0.49)


def test_supplementary_rules_never_overwrite_the_model_output():
    p = prediction({"Discovery": 0.49})
    router, _, _ = make_router(p)
    r = classify(router, "crontab -l uname -a")
    assert (r.method, r.status) == (Method.DISTILBERT_WITH_RULE_EVIDENCE, Status.UNCERTAIN)
    assert r.predicted_labels == () and dict(r.scores) == p.scores and r.score_type is ScoreType.MODEL_PROBABILITY
    assert [e.rule_id for e in r.rule_evidence] == ["R-DIS-001", "R-PER-001"]


def test_harmless_together_with_attack_labels_is_a_definite_result():
    # 90 % of Harmless training sessions also carry attack labels (docs/CLASSIFIER_ROUTER.md)
    router, _, _ = make_router(prediction({"Harmless": 0.7, "Discovery": 0.9}))
    r = classify(router)
    assert r.status is Status.OK and r.predicted_labels == ("Discovery", "Harmless")


def test_valid_harmless_and_inference_failure_are_distinguishable():
    ok_router, _, _ = make_router(prediction({"Harmless": 0.9}))
    bad_router, _, _ = make_router(after_smoke(InferenceError("x")))
    ok, bad = classify(ok_router, "hello exit"), classify(bad_router, "hello exit")
    assert (ok.method, ok.status, ok.predicted_labels) == (Method.DISTILBERT, Status.OK, ("Harmless",))
    assert (bad.method, bad.status, bad.predicted_labels) == (Method.RULE_FALLBACK, Status.UNCERTAIN, ())


def test_fallback_scores_are_never_labelled_model_probabilities():
    for kw in ({"check_exc": MISSING}, {"behaviour": after_smoke(InferenceError("x"))}):
        behaviour = kw.pop("behaviour", None)
        router, _, _ = make_router(behaviour, **kw)
        for text in ("uname crontab", "hello exit", "chmod x"):
            r = classify(router, text)
            assert r.method is Method.RULE_FALLBACK and r.score_type in (ScoreType.RULE_SCORE, None)
            assert r.to_dict()["score_type"] != "model_probability"


# ==== 11.4 availability, isolation, recovery ===========================================================
def test_recovery_after_reinitialisation_with_a_valid_model():
    broken, _, _ = make_router(check_exc=MISSING)
    assert classify(broken).method is Method.RULE_FALLBACK
    restarted, _, _ = make_router(prediction({"Discovery": 0.9}))       # "service restart" with the model back
    r = classify(restarted)
    assert (r.method, r.status) == (Method.DISTILBERT, Status.OK) and restarted.health().mode == "distilbert"


def test_repeated_failures_never_trigger_reloads_or_retries():
    router, adapter, cls = make_router(after_smoke(InferenceError("x")))
    for _ in range(50):
        classify(router)
    assert (cls.check_calls, cls.load_calls) == (1, 1)
    assert len(adapter.calls) == 51                                       # smoke + exactly one attempt per request
    broken, _, bcls = make_router(load_exc=CORRUPT)
    for _ in range(50):
        classify(broken)
    assert (bcls.check_calls, bcls.load_calls) == (1, 1) and broken.health().model_load_attempts == 1


def test_router_has_no_reload_or_retry_entry_point():
    public = {n for n in dir(ClassifierRouter) if not n.startswith("_")}
    assert public == {"classify", "health"}


@pytest.mark.parametrize("args", [
    (None, None, None), (SID, None, MD), (SID, TEXT, None), (object(), object(), object()),
    (SID, "x" * 10, MD), (SID, "\ud800", MD), ("s" * 1000, TEXT, MD),
])
def test_classify_never_raises(args):
    router, _, _ = make_router()
    assert isinstance(router.classify(*args), ClassificationResult)


def test_failing_id_factory_does_not_break_classify():
    def bad_ids():
        raise RuntimeError("no ids")
    router, _, _ = make_router(id_factory=bad_ids)
    r = classify(router)
    assert r.status is Status.OK and len(r.classification_id) == 36


def test_unexpected_internal_error_is_contained(monkeypatch):
    router, _, _ = make_router()
    monkeypatch.setattr(router, "_run_model", lambda text: 1 / 0)
    r = classify(router)
    assert (r.status, r.failure_category, r.failure_detail) == (Status.FAILED, FailureCategory.ROUTER_ERROR,
                                                                "ZeroDivisionError")


def test_concurrent_callers_get_valid_results_and_consistent_counters():
    router, _, _ = make_router()
    results, errors = [], []

    def worker():
        try:
            for _ in range(25):
                results.append(classify(router))
        except Exception as e:  # pragma: no cover - would fail the test below
            errors.append(e)
    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(results) == 200 and all(r.status is Status.OK for r in results)
    assert router.health().counters["results_total"] == 200
    assert len({r.classification_id for r in results}) == 200


def test_health_modes():
    assert make_router()[0].health().mode == "distilbert"
    assert make_router(check_exc=MISSING)[0].health().mode == "rule_fallback"
    bad = make_router(check_exc=MISSING, rules_factory=lambda: None)[0].health()
    assert (bad.mode, bad.model_state, bad.fallback_available) == ("unavailable", "unavailable", False)
    json.dumps(bad.to_dict())


def test_settings_from_env():
    s = RouterSettings.from_env({})
    assert (s.timeout_ms, s.max_input_chars, s.config_warnings) == (DEFAULT_TIMEOUT_MS, DEFAULT_MAX_INPUT_CHARS, ())
    s = RouterSettings.from_env({"CLASSIFIER_TIMEOUT_MS": "750", "CLASSIFIER_MAX_INPUT_CHARS": "1000"})
    assert (s.timeout_ms, s.max_input_chars) == (750.0, 1000)
    s = RouterSettings.from_env({"CLASSIFIER_TIMEOUT_MS": "abc", "CLASSIFIER_MAX_INPUT_CHARS": "-5"})
    assert (s.timeout_ms, s.max_input_chars) == (DEFAULT_TIMEOUT_MS, DEFAULT_MAX_INPUT_CHARS)
    assert s.config_warnings == ("CLASSIFIER_TIMEOUT_MS_invalid", "CLASSIFIER_MAX_INPUT_CHARS_invalid")
    for bad in ({"timeout_ms": 0}, {"timeout_ms": float("inf")}, {"max_input_chars": 0}, {"timeout_ms": True}):
        with pytest.raises(ValueError):
            RouterSettings(**bad)


def test_max_input_chars_setting_is_enforced():
    router, _, _ = make_router(max_input_chars=10)
    assert classify(router, "uname -a ls -la").failure_detail == "text_too_large"


# ==== 11.5 privacy and observability ===================================================================
MARKER = "SECRETMARKERqwerty"


def _all_log_text(records):
    out = []
    for rec in records:
        out.append(rec.getMessage())
        out.append(repr(rec.args))
        out.append(repr({k: v for k, v in rec.__dict__.items() if k in ("classification", "classifier_failure")}))
        if rec.exc_info:
            out.append(repr(rec.exc_info))
    return "\n".join(out)


def test_logs_never_contain_session_text_credentials_or_exception_messages(caplog):
    caplog.set_level(logging.DEBUG)
    text = f"passwd {MARKER} chpasswd root/{MARKER}"
    leaking = TokenizationError(f"tokenizer failed on '{text}'")          # worst case: message echoes input
    scenarios = [
        make_router(prediction({"Discovery": 0.9}))[0],
        make_router(prediction())[0],                                         # uncertain + supplementary rules
        make_router(after_smoke(leaking))[0],
        make_router(after_smoke(RuntimeError(text)))[0],
        make_router(after_smoke(lambda t: with_fields(prediction(), threshold=0.6)))[0],
        make_router(check_exc=MISSING)[0],
        make_router(check_exc=MISSING, rules=SpyRules(exc=ValueError(text)))[0],
    ]
    for router in scenarios:
        classify(router, text)
        router.classify(SID, f"cat /etc/shadow | grep {MARKER}", MD)        # invalid input with the marker
        router.classify(f"bad id {MARKER}", text, MD)
    logged = _all_log_text(caplog.records)
    assert caplog.records and MARKER not in logged and "passwd " not in logged


def test_results_never_echo_input_text():
    router, _, _ = make_router(after_smoke(RuntimeError(f"x {MARKER}")))
    d = classify(router, f"crontab {MARKER}").to_dict()
    assert MARKER not in json.dumps(d)


def test_structured_log_fields_for_every_classification(caplog):
    caplog.set_level(logging.INFO, logger=ROUTER_LOG)
    router, _, _ = make_router(after_smoke(InferenceError("x")))
    classify(router, "crontab")
    recs = [r for r in caplog.records if hasattr(r, "classification")]
    assert len(recs) == 1
    f = recs[0].classification
    assert f["session_id"] == SID and f["method"] == "rule_fallback" and f["status"] == "degraded"
    assert f["fallback_reason"] == "inference_error" and f["rule_ids"] == "R-PER-001" and f["timed_out"] is False
    assert re.fullmatch(r"\d+\.\d{3}", f["latency_ms"])
    assert set(f) == {"session_id", "classification_id", "method", "status", "labels", "model_version", "latency_ms",
                      "timed_out", "fallback_reason", "failure_category", "failure_detail", "rule_ids"}


def test_repeated_identical_failures_are_rate_limited_but_counted(caplog):
    now = [1000.0]
    router, _, _ = make_router(after_smoke(InferenceError("x")), log_clock=lambda: now[0])
    caplog.set_level(logging.WARNING, logger=ROUTER_LOG)
    for _ in range(100):
        classify(router)
    warn = [r for r in caplog.records if getattr(r, "classifier_failure", {}).get("failure") == "model:inference_error"]
    assert len(warn) == 1 and warn[0].classifier_failure["suppressed_since_last"] == 0
    now[0] += 61
    classify(router)
    warn = [r for r in caplog.records if getattr(r, "classifier_failure", {}).get("failure") == "model:inference_error"]
    assert len(warn) == 2 and warn[1].classifier_failure["suppressed_since_last"] == 99
    assert router.health().counters["fallback_reason.inference_error"] == 101   # the state is never hidden


def test_model_load_failure_is_logged_once_with_an_actionable_reason(caplog):
    caplog.set_level(logging.WARNING, logger=ROUTER_LOG)
    make_router(check_exc=MISSING)
    msgs = [r.getMessage() for r in caplog.records if "model unavailable" in r.getMessage()]
    assert len(msgs) == 1 and "reason=model_artifact_missing" in msgs[0] and "MODEL_DIR" in msgs[0]


# ==== typed Phase 8 loader errors (real SessionClassifier, stub model/tokenizer; need torch) ======
def _real_classifier(tokenizer=None, model=None):
    pytest.importorskip("torch")
    pytest.importorskip("transformers")
    from tests.unit.test_classifier_unit import StubModel, StubTokenizer
    from ai_core.classifier.loader import SessionClassifier
    return SessionClassifier(model or StubModel([0.0] * 7), tokenizer or StubTokenizer(), "stub@v0")


class _RaisingTokenizer:
    def __call__(self, texts, **kw):
        raise ValueError(f"cannot tokenize {texts!r}")


class _RaisingModel:
    def __call__(self, ids, mask):
        raise RuntimeError("out of memory")


def test_loader_wraps_tokenizer_exceptions_without_echoing_input():
    clf = _real_classifier(tokenizer=_RaisingTokenizer())
    with pytest.raises(TokenizationError) as e:
        clf.predict(f"uname {MARKER}")
    assert MARKER not in str(e.value) and "ValueError" in str(e.value)


def test_loader_wraps_forward_pass_exceptions():
    clf = _real_classifier(model=_RaisingModel())
    with pytest.raises(InferenceError) as e:
        clf.predict("uname")
    assert "RuntimeError" in str(e.value)


@pytest.mark.parametrize("logits,reason", [
    ([0.0] * 6, FallbackReason.INVALID_OUTPUT),                       # wrong output dimension
    ([0.0, float("nan"), 0.0, 0.0, 0.0, 0.0, 0.0], FallbackReason.INVALID_OUTPUT),
    ([0.0, float("inf"), 0.0, 0.0, 0.0, 0.0, 0.0], FallbackReason.INVALID_OUTPUT),
])
def test_router_over_real_loader_with_stub_model_routes_invalid_output(logits, reason):
    pytest.importorskip("torch")
    from tests.unit.test_classifier_unit import StubModel
    good = _real_classifier()
    bad = _real_classifier(model=StubModel(logits))

    class Adapter:
        model_version = "stub@v0"

        @staticmethod
        def predict(text):
            return (good if text == SMOKE_TEXT else bad).predict(text)
    router, _, _ = make_router()
    router._adapter, router._model_version = Adapter, "stub@v0"
    r = classify(router, "uname")
    assert r.fallback_reason is reason and r.failure_detail == "InvalidOutputError"


def test_router_over_real_loader_routes_tokenizer_and_forward_failures():
    pytest.importorskip("torch")
    for clf, reason in ((_real_classifier(tokenizer=_RaisingTokenizer()), FallbackReason.TOKENIZATION_ERROR),
                        (_real_classifier(model=_RaisingModel()), FallbackReason.INFERENCE_ERROR)):
        router, _, _ = make_router()
        router._adapter, router._model_version = clf, "stub@v0"
        assert classify(router, "uname").fallback_reason is reason
