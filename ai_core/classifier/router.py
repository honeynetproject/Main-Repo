"""Phase 9: ClassifierRouter - the single classification interface inside AI Core.

    router = ClassifierRouter()                       # loads the Phase 8 model ONCE; never raises
    result = router.classify(session_id, command_text, metadata)   # -> ClassificationResult (schema v1.1)
    router.health()                                   # -> ClassifierHealth

Routing (docs/CLASSIFIER_ROUTER.md):
* invalid request -> status failed / invalid_input (never Harmless, never the fallback);
* model available and its output passes every contract check -> model result
  (status ok, or uncertain when no label reaches the 0.5 threshold; in that case the rules are
  run as SUPPLEMENTARY evidence and never change the model's labels or scores);
* genuine model failure (unavailable at start-up, tokenizer/forward exception, timeout,
  invalid output) -> deterministic rule fallback (degraded, or uncertain when no rule matched);
* fallback unavailable or raising -> status failed, nothing fabricated.

The model is loaded once in __init__. There are no retries and no reload method: recovery means
constructing a new router (service restart). Inference runs on a worker thread so a call can be
abandoned after CLASSIFIER_TIMEOUT_MS; Python cannot cancel it, so at most one inference is ever
in flight and requests arriving while an abandoned call is still running go to the fallback
(model_busy) instead of queueing. The timeout is a deadline from the request's arrival: time spent
waiting for another caller's inference counts against it (audit F-09). Logs never contain the command text or exception messages from
inference.

Importable without torch: the Phase 8 loader is imported lazily inside __init__.
"""
from __future__ import annotations

import importlib
import logging
import math
import os
import threading
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from ai_core.sessions.fullsession import clean_full_session

from .contract import LABELS, MAX_LENGTH, PREPROCESSING_VERSION, THRESHOLD
from .errors import InvalidOutputError, ModelArtifactError, TokenizationError
from .result import (
    ClassificationMetadata, ClassificationResult, FailureCategory, FallbackReason, InputError, Status,
    build_failed_result, build_fallback_result, build_model_result, new_classification_id,
)
from .rules import RuleEngine

log = logging.getLogger("ai_core.classifier.router")

DEFAULT_TIMEOUT_MS = 2000.0          # Phase 8: p95 119 ms, max 233 ms per call on the 4-core test CPU
DEFAULT_MAX_INPUT_CHARS = 262_144    # longest training session: 175,022 characters
MAX_SESSION_ID_LEN = 128
FAILURE_LOG_INTERVAL_S = 60.0
SMOKE_TEXT = "id uname -a pwd ls -la cat /etc/os-release whoami exit"   # fixed, non-sensitive (Phase 6 T01)
# The start-up smoke inference includes one-off warm-up cost, so it gets its own budget: a tight
# per-request timeout must not disable the model for the whole process. Bounded, so a hung first
# inference delays start-up by at most this long and then leaves the model unavailable.
SMOKE_TIMEOUT_S = 30.0

_LOAD_REASONS = frozenset({
    FallbackReason.MODEL_RUNTIME_MISSING, FallbackReason.MODEL_ARTIFACT_MISSING,
    FallbackReason.MODEL_ARTIFACT_INVALID, FallbackReason.MODEL_LOAD_ERROR,
    FallbackReason.MODEL_SMOKE_CHECK_FAILED,
})


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _code(s: Optional[str]) -> Optional[str]:
    """Keep only short identifier-like codes (exception class names, fixed codes)."""
    if s is None:
        return None
    ok = isinstance(s, str) and 0 < len(s) <= 64 and s[0].isalpha() and s.isascii() and s.replace("_", "").isalnum()
    return s if ok else "unknown"


def _kv(fields: Mapping[str, Any]) -> str:
    return " ".join(f"{k}={'-' if v is None else v}" for k, v in fields.items())


def _load_message(exc: BaseException) -> str:
    """Start-up only (no session text exists yet): one line, bounded length."""
    return " ".join(str(exc).split())[:300]


@dataclass(frozen=True)
class RouterSettings:
    timeout_ms: float = DEFAULT_TIMEOUT_MS
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    config_warnings: Tuple[str, ...] = ()

    def __post_init__(self):
        if not (isinstance(self.timeout_ms, (int, float)) and not isinstance(self.timeout_ms, bool)
                and math.isfinite(self.timeout_ms) and self.timeout_ms > 0):
            raise ValueError("timeout_ms must be a finite number > 0")
        if not (_is_int(self.max_input_chars) and self.max_input_chars > 0):
            raise ValueError("max_input_chars must be an int > 0")

    @classmethod
    def from_env(cls, env=None) -> "RouterSettings":
        """CLASSIFIER_TIMEOUT_MS, CLASSIFIER_MAX_INPUT_CHARS. Invalid values fall back to the
        defaults (recorded in config_warnings) so a typo cannot stop AI Core."""
        env = os.environ if env is None else env
        warnings = []

        def num(name, default, cast):
            raw = env.get(name)
            if raw is None or raw == "":
                return default
            try:
                v = cast(raw)
                if math.isfinite(v) and v > 0:
                    return v
            except (TypeError, ValueError):
                pass
            warnings.append(f"{name}_invalid")
            return default

        return cls(timeout_ms=num("CLASSIFIER_TIMEOUT_MS", DEFAULT_TIMEOUT_MS, float),
                   max_input_chars=num("CLASSIFIER_MAX_INPUT_CHARS", DEFAULT_MAX_INPUT_CHARS, int),
                   config_warnings=tuple(warnings))


@dataclass(frozen=True)
class ClassifierHealth:
    mode: str                         # distilbert | rule_fallback | unavailable (OpenAPI classifier_mode)
    model_state: str                  # available | busy | unavailable
    model_version: Optional[str]
    model_failure_reason: Optional[str]
    model_failure_detail: Optional[str]
    model_load_attempts: int          # 1 per router; never retried
    fallback_available: bool
    fallback_failure_detail: Optional[str]
    rule_set_version: Optional[str]
    timeout_ms: float
    max_input_chars: int
    initialized_at_utc: str
    counters: Mapping[str, int]

    def to_dict(self) -> Dict[str, Any]:
        d = dict(self.__dict__)
        d["counters"] = dict(self.counters)
        return d


class _InferenceJob:
    __slots__ = ("done", "prediction", "error")

    def __init__(self):
        self.done = threading.Event()
        self.prediction = None
        self.error: Optional[BaseException] = None

    def run(self, predict: Callable, text: str) -> None:
        try:
            self.prediction = predict(text)
        except BaseException as exc:  # noqa: BLE001 - kept for routing; never re-raised or printed
            self.error = exc
        finally:
            self.done.set()


class _FailureLog:
    """WARNING on the first occurrence of a failure key, then at most one summary per interval
    with the number of suppressed repeats. Health counters always hold the full totals."""

    def __init__(self, interval_s: float, clock: Callable[[], float]):
        self._interval, self._clock = interval_s, clock
        self._state: Dict[str, list] = {}
        self._lock = threading.Lock()

    def report(self, key: str, **fields) -> None:
        with self._lock:
            now = self._clock()
            st = self._state.get(key)
            if st is not None and now - st[0] < self._interval:
                st[1] += 1
                return
            suppressed = 0 if st is None else st[1]
            self._state[key] = [now, 0]
        fields = {"failure": key, **fields, "suppressed_since_last": suppressed}
        log.warning("classifier failure %s", _kv(fields), extra={"classifier_failure": fields})


class ClassifierRouter:
    def __init__(self, *, settings: Optional[RouterSettings] = None, model_config: Any = None,
                 adapter_class: Any = None, rules_factory: Callable[[], Any] = RuleEngine.default,
                 env: Optional[Mapping[str, str]] = None, clock: Callable[[], float] = time.perf_counter,
                 log_clock: Callable[[], float] = time.monotonic,
                 id_factory: Callable[[], str] = new_classification_id):
        """Never raises because of the model or the rules. `adapter_class`/`model_config` default to
        the Phase 8 SessionClassifier and ClassifierConfig.from_env(env); tests inject fakes."""
        self.settings = settings if settings is not None else RouterSettings.from_env(env)
        self._timeout_s = self.settings.timeout_ms / 1000.0
        self._clock, self._id_factory = clock, id_factory
        self._model_lock = threading.Lock()
        self._request_local = threading.local()        # per-thread arrival time of the current request (F-09)
        self._stats_lock = threading.Lock()
        self._counters: Counter = Counter()
        self._failures = _FailureLog(FAILURE_LOG_INTERVAL_S, log_clock)
        self._inflight: Optional[_InferenceJob] = None
        self._adapter = None
        self._model_version: Optional[str] = None
        self._model_reason: Optional[FallbackReason] = None
        self._model_detail: Optional[str] = None
        self._model_load_attempts = 0
        self._rules = None
        self._rules_detail: Optional[str] = None
        self.initialized_at_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        for w in self.settings.config_warnings:
            log.warning("classifier config %s; default used", w)
        self._init_rules(rules_factory)
        self._init_model(model_config, adapter_class, env)
        h = self.health()
        log.info("classifier router ready %s", _kv({
            "mode": h.mode, "model_state": h.model_state, "model_version": h.model_version,
            "model_failure_reason": h.model_failure_reason, "fallback_available": h.fallback_available,
            "rule_set_version": h.rule_set_version, "timeout_ms": h.timeout_ms}))

    # ---- initialisation -------------------------------------------------------------------
    def _init_rules(self, factory) -> None:
        try:
            engine = factory()
            if not (callable(getattr(engine, "evaluate", None)) and isinstance(getattr(engine, "version", None), str)):
                raise TypeError("rule engine lacks evaluate()/version")
            self._rules = engine
        except Exception as exc:  # noqa: BLE001
            self._rules, self._rules_detail = None, _code(type(exc).__name__)
            log.error("classifier rule fallback unavailable %s",
                      _kv({"detail": self._rules_detail, "message": _load_message(exc)}))

    def _model_unavailable(self, reason: FallbackReason, exc: Optional[BaseException], detail: Optional[str] = None):
        self._adapter, self._model_version = None, None
        self._model_reason = reason
        self._model_detail = _code(detail or (type(exc).__name__ if exc is not None else None))
        log.warning("classifier model unavailable %s", _kv({
            "reason": reason.value, "detail": self._model_detail,
            "message": _load_message(exc) if exc is not None else None,
            "fallback_available": self._rules is not None}))

    def _init_model(self, cfg, adapter_class, env) -> None:
        self._model_load_attempts += 1
        t0 = self._clock()
        try:
            if adapter_class is None:
                try:
                    loader = importlib.import_module("ai_core.classifier.loader")   # imports torch
                except ImportError as exc:
                    return self._model_unavailable(FallbackReason.MODEL_RUNTIME_MISSING, exc)
                adapter_class = loader.SessionClassifier
                if cfg is None:
                    cfg = loader.ClassifierConfig.from_env(env)
            try:
                adapter_class.check_artifacts(cfg)
            except ModelArtifactError as exc:
                return self._model_unavailable(FallbackReason.MODEL_ARTIFACT_MISSING, exc)
            try:
                adapter = adapter_class.load(cfg)
            except ModelArtifactError as exc:
                return self._model_unavailable(FallbackReason.MODEL_ARTIFACT_INVALID, exc)
            except ImportError as exc:
                return self._model_unavailable(FallbackReason.MODEL_RUNTIME_MISSING, exc)
        except Exception as exc:  # noqa: BLE001 - any other load failure is contained
            return self._model_unavailable(FallbackReason.MODEL_LOAD_ERROR, exc)
        version = getattr(adapter, "model_version", None)
        if not (isinstance(version, str) and version) or not callable(getattr(adapter, "predict", None)):
            return self._model_unavailable(FallbackReason.MODEL_LOAD_ERROR, None, "adapter_invalid")
        self._adapter, self._model_version = adapter, version
        pred, reason, _ = self._run_model(SMOKE_TEXT, max(self._timeout_s, SMOKE_TIMEOUT_S))   # same checks as live
        if pred is None:
            return self._model_unavailable(FallbackReason.MODEL_SMOKE_CHECK_FAILED, None, reason.value)
        log.info("classifier model available %s", _kv({
            "model_version": version, "load_and_smoke_ms": f"{(self._clock() - t0) * 1000:.1f}"}))

    # ---- model path -----------------------------------------------------------------------------
    def _run_model(self, text: str, timeout_s: Optional[float] = None, started: Optional[float] = None):
        """(prediction, None, None) on a validated model output, else (None, reason, detail).

        The timeout is a deadline measured from ``started`` (the request's arrival, ``time.monotonic``),
        so waiting for another caller's inference counts against it (audit F-09): a caller that cannot
        start its own inference before the deadline goes to the fallback as ``model_busy`` instead of
        queueing behind the others."""
        timeout_s = self._timeout_s if timeout_s is None else timeout_s
        if started is None:
            started = getattr(self._request_local, "arrival", None)
            self._request_local.arrival = None         # one request, one deadline
        deadline = (time.monotonic() if started is None else started) + timeout_s
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not self._model_lock.acquire(timeout=remaining):
            if self._adapter is None:
                return None, self._model_reason, self._model_detail
            return None, FallbackReason.MODEL_BUSY, "deadline_passed_waiting_for_model"
        try:
            adapter = self._adapter
            if adapter is None:
                return None, self._model_reason, self._model_detail
            prev = self._inflight
            if prev is not None:
                if not prev.done.is_set():
                    return None, FallbackReason.MODEL_BUSY, "previous_inference_running"
                self._inflight = None
                self._count("late_completions")
                log.info("classifier abandoned inference finished; its result was discarded")
            job = _InferenceJob()
            threading.Thread(target=job.run, args=(adapter.predict, text), name="classifier-inference",
                             daemon=True).start()
            if not job.done.wait(max(0.0, deadline - time.monotonic())):
                self._inflight = job
                return None, FallbackReason.INFERENCE_TIMEOUT, None
        finally:
            self._model_lock.release()
        if job.error is not None:
            e = job.error
            if isinstance(e, TokenizationError):
                reason = FallbackReason.TOKENIZATION_ERROR
            elif isinstance(e, InvalidOutputError):
                reason = FallbackReason.INVALID_OUTPUT
            else:   # InferenceError, InvalidInputError (cannot pass our validation) or anything unexpected
                reason = FallbackReason.INFERENCE_ERROR
            return None, reason, _code(type(e).__name__)
        problem = self._validate_prediction(job.prediction)
        if problem is not None:
            return None, FallbackReason.INVALID_OUTPUT, problem
        return job.prediction, None, None

    def _validate_prediction(self, p) -> Optional[str]:
        """Router-side check of the Phase 8 output contract (MODEL_CONTRACT.md section 4)."""
        try:
            scores = p.scores
            if not isinstance(scores, Mapping) or tuple(scores.keys()) != LABELS:
                return "label_mismatch"
            for v in scores.values():
                if not (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0.0 <= v <= 1.0):
                    return "score_invalid"
            if not isinstance(p.threshold, (int, float)) or isinstance(p.threshold, bool) or p.threshold != THRESHOLD:
                return "threshold_mismatch"
            if not isinstance(p.predicted_labels, tuple) or \
                    p.predicted_labels != tuple(l for l in LABELS if scores[l] >= THRESHOLD):
                return "labels_inconsistent"
            if p.preprocessing_version != PREPROCESSING_VERSION:
                return "preprocessing_mismatch"
            if p.model_version != self._model_version:
                return "model_version_mismatch"
            if not (_is_int(p.token_count) and 1 <= p.token_count <= MAX_LENGTH) or not isinstance(p.truncated, bool):
                return "token_info_invalid"
        except Exception:  # noqa: BLE001
            return "prediction_unreadable"
        return None

    # ---- request validation ---------------------------------------------------------------------
    def _validate(self, session_id, text, metadata):
        sid = session_id if (isinstance(session_id, str) and 0 < len(session_id) <= MAX_SESSION_ID_LEN
                             and session_id.isprintable() and not any(c.isspace() for c in session_id)) else None
        md = metadata if (isinstance(metadata, ClassificationMetadata)
                          and _is_int(metadata.command_count_total) and metadata.command_count_total >= 0
                          and (metadata.commands_since_previous_classification is None
                               or (_is_int(metadata.commands_since_previous_classification)
                                   and metadata.commands_since_previous_classification >= 0))
                          and isinstance(metadata.full_session_rule, str)) else None
        if sid is None:
            return InputError.SESSION_ID_INVALID, None, md
        if md is None:
            return InputError.METADATA_INVALID, sid, None
        if md.full_session_rule != PREPROCESSING_VERSION:
            return InputError.PREPROCESSING_VERSION_MISMATCH, sid, md
        if not isinstance(text, str):
            return InputError.TEXT_NOT_STR, sid, md
        if not text.strip():
            return InputError.TEXT_EMPTY, sid, md
        if len(text) > self.settings.max_input_chars:
            return InputError.TEXT_TOO_LARGE, sid, md
        # section0-v1 output is a fixed point of the Phase 7 cleaner: anything else (raw commands,
        # separators, control characters, double spaces) was not built with the model contract.
        if " ".join(clean_full_session(text)) != text:
            return InputError.TEXT_NOT_SECTION0_V1, sid, md
        return None, sid, md

    # ---- public interface -----------------------------------------------------------------------
    def classify(self, session_id: str, command_text: str, metadata: ClassificationMetadata) -> ClassificationResult:
        """Classify the cumulative Phase 7 session text. Never raises (except BaseException such as
        KeyboardInterrupt); every outcome is a schema-v1.1 ClassificationResult."""
        t0 = self._clock()
        arrival = time.monotonic()
        try:
            cid = self._id_factory()
        except Exception:  # noqa: BLE001 - an injected factory must not break the never-raise guarantee
            cid = new_classification_id()
        detail, sid, md = None, None, None
        try:
            detail, sid, md = self._validate(session_id, command_text, metadata)
            self._request_local.arrival = arrival
            result = self._classify(t0, cid, detail, sid, md, command_text)
        except Exception as exc:  # noqa: BLE001 - defensive; contained and reported
            result = self._router_error(t0, cid, sid, md, exc)
        self._record(result)
        return result

    def _ms(self, t0) -> float:
        return max(0.0, (self._clock() - t0) * 1000.0)

    def _classify(self, t0, cid, detail, sid, md, text) -> ClassificationResult:
        if detail is not None:
            return build_failed_result(session_id=sid, metadata=md, category=FailureCategory.INVALID_INPUT,
                                       failure_detail=detail.value, latency_ms=self._ms(t0), classification_id=cid)
        pred, reason, rdetail = self._run_model(text)
        if pred is not None:
            evidence, rsv = (), None
            if not pred.predicted_labels and self._rules is not None:     # uncertain: supplementary evidence
                try:
                    evidence, rsv = self._rules.evaluate(text), self._rules.version
                except Exception as exc:  # noqa: BLE001 - optional evidence; the model result stands
                    self._failures.report("supplementary_rules_error", detail=_code(type(exc).__name__))
                    evidence, rsv = (), None
            return build_model_result(session_id=sid, metadata=md, prediction=pred, latency_ms=self._ms(t0),
                                      rule_evidence=evidence, rule_set_version=rsv, classification_id=cid)
        self._failures.report(f"model:{reason.value}", detail=rdetail)
        if self._rules is None:
            return build_failed_result(session_id=sid, metadata=md, category=FailureCategory.FALLBACK_UNAVAILABLE,
                                       fallback_reason=reason, failure_detail=self._rules_detail,
                                       preprocessing_version=PREPROCESSING_VERSION, latency_ms=self._ms(t0),
                                       classification_id=cid)
        try:
            evidence = self._rules.evaluate(text)
        except Exception as exc:  # noqa: BLE001
            self._failures.report("fallback_error", detail=_code(type(exc).__name__))
            return build_failed_result(session_id=sid, metadata=md, category=FailureCategory.FALLBACK_ERROR,
                                       fallback_reason=reason, failure_detail=_code(type(exc).__name__),
                                       preprocessing_version=PREPROCESSING_VERSION, latency_ms=self._ms(t0),
                                       classification_id=cid)
        return build_fallback_result(session_id=sid, metadata=md, reason=reason, rule_evidence=evidence,
                                     rule_set_version=self._rules.version, failure_detail=rdetail,
                                     latency_ms=self._ms(t0), classification_id=cid)

    def _router_error(self, t0, cid, sid, md, exc) -> ClassificationResult:
        self._failures.report("router_error", detail=_code(type(exc).__name__))
        if sid is None or md is None:      # a null id/count is representable only as invalid input
            return build_failed_result(session_id=sid, metadata=md, category=FailureCategory.INVALID_INPUT,
                                       failure_detail=(InputError.SESSION_ID_INVALID if sid is None
                                                       else InputError.METADATA_INVALID).value,
                                       latency_ms=self._ms(t0), classification_id=cid)
        return build_failed_result(session_id=sid, metadata=md, category=FailureCategory.ROUTER_ERROR,
                                   failure_detail=_code(type(exc).__name__), latency_ms=self._ms(t0),
                                   classification_id=cid)

    # ---- observability ----------------------------------------------------------------------------
    def _count(self, *keys: str) -> None:
        with self._stats_lock:
            for k in keys:
                self._counters[k] += 1

    def _record(self, r: ClassificationResult) -> None:
        keys = ["results_total", f"method.{r.method.value}", f"status.{r.status.value}"]
        if r.fallback_reason is not None:
            keys.append(f"fallback_reason.{r.fallback_reason.value}")
        if r.failure_category is not None:
            keys.append(f"failure_category.{r.failure_category.value}")
        self._count(*keys)
        if r.status is Status.FAILED:
            self._failures.report(f"result:{r.failure_category.value}", detail=r.failure_detail)
        fields = {
            "session_id": r.session_id, "classification_id": r.classification_id, "method": r.method.value,
            "status": r.status.value, "labels": ",".join(r.predicted_labels) or None,
            "model_version": r.model_version, "latency_ms": f"{r.latency_ms:.3f}",
            "timed_out": r.fallback_reason is FallbackReason.INFERENCE_TIMEOUT,
            "fallback_reason": r.fallback_reason.value if r.fallback_reason else None,
            "failure_category": r.failure_category.value if r.failure_category else None,
            "failure_detail": r.failure_detail,
            "rule_ids": ",".join(e.rule_id for e in r.rule_evidence) or None,
        }
        log.info("classification %s", _kv(fields), extra={"classification": fields})

    def health(self) -> ClassifierHealth:
        with self._stats_lock:
            counters = dict(self._counters)
        job = self._inflight
        if self._adapter is None:
            state = "unavailable"
        elif job is not None and not job.done.is_set():
            state = "busy"
        else:
            state = "available"
        mode = "distilbert" if state == "available" else ("rule_fallback" if self._rules is not None else "unavailable")
        return ClassifierHealth(
            mode=mode, model_state=state, model_version=self._model_version,
            model_failure_reason=self._model_reason.value if self._model_reason else None,
            model_failure_detail=self._model_detail, model_load_attempts=self._model_load_attempts,
            fallback_available=self._rules is not None, fallback_failure_detail=self._rules_detail,
            rule_set_version=getattr(self._rules, "version", None), timeout_ms=self.settings.timeout_ms,
            max_input_chars=self.settings.max_input_chars, initialized_at_utc=self.initialized_at_utc,
            counters=counters)
