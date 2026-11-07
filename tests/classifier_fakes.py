"""Controlled fakes for the Phase 9 ClassifierRouter unit tests (no torch needed).

These are STUBS: they prove routing/validation logic, not that the real checkpoint works.
Real-artifact behaviour is covered by tests/integration/test_router_real.py."""
from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from typing import Dict, Optional, Tuple

from ai_core.classifier import LABELS, THRESHOLD, PREPROCESSING_VERSION
from ai_core.classifier.errors import ModelArtifactError

# Phase 6 capture, session 307491d7cd54, section0-v1 form (deliberately != the router's smoke text)
TEXT = "id uname -a ls -la pwd cat /etc/os-release whoami exit"


@dataclass(frozen=True)
class FakePrediction:
    """Same attributes as ai_core.classifier.loader.Prediction."""
    scores: Dict[str, float]
    predicted_labels: Tuple[str, ...]
    threshold: float = THRESHOLD
    token_count: int = 12
    truncated: bool = False
    model_version: str = "stub.pth@sha256:0000000000000000"
    preprocessing_version: str = PREPROCESSING_VERSION
    latency_ms: float = 1.0


def prediction(probs: Optional[Dict[str, float]] = None, default: float = 0.1, **kw) -> FakePrediction:
    scores = {l: float((probs or {}).get(l, default)) for l in LABELS}
    labels = tuple(l for l in LABELS if scores[l] >= THRESHOLD)
    return FakePrediction(scores=scores, predicted_labels=labels, **kw)


class FakeAdapter:
    """Stands in for a loaded SessionClassifier. `behaviour` is a FakePrediction, an exception
    instance to raise, or a callable(text) -> FakePrediction."""

    def __init__(self, behaviour=None, model_version="stub.pth@sha256:0000000000000000"):
        self.behaviour = behaviour if behaviour is not None else prediction({"Discovery": 0.9})
        self.model_version = model_version
        self.calls = []

    def predict(self, text):
        self.calls.append(text)
        b = self.behaviour
        if isinstance(b, BaseException):
            raise b
        if callable(b):
            return b(text)
        return b


def make_adapter_class(adapter=None, *, check_exc=None, load_exc=None):
    """A SessionClassifier-like class: check_artifacts(cfg) and load(cfg) counted per class."""
    adapter = adapter or FakeAdapter()

    class FakeSessionClassifier:
        check_calls = 0
        load_calls = 0
        instance = adapter

        @staticmethod
        def check_artifacts(cfg):
            FakeSessionClassifier.check_calls += 1
            if check_exc is not None:
                raise check_exc

        @classmethod
        def load(cls, cfg):
            cls.load_calls += 1
            if load_exc is not None:
                raise load_exc
            return adapter

    return FakeSessionClassifier


class BlockingBehaviour:
    """predict() blocks until release() — simulates a hung/slow forward pass."""

    def __init__(self, result=None):
        self.release_event = threading.Event()
        self.started = threading.Event()
        self.result = result or prediction({"Discovery": 0.9})

    def __call__(self, text):
        self.started.set()
        self.release_event.wait(30)
        return self.result

    def release(self):
        self.release_event.set()


MISSING = ModelArtifactError("missing model artifact(s): /x/RESCUED_checkpoint.pth (MODEL_DIR=/x)")
CORRUPT = ModelArtifactError("cannot read checkpoint /x/RESCUED_checkpoint.pth: invalid load key")


def with_fields(pred: FakePrediction, **kw) -> FakePrediction:
    return replace(pred, **kw)


def after_smoke(behaviour, smoke_result=None):
    """Valid output for the FIRST call (the router's start-up smoke check), then `behaviour` for every
    live request, so a per-request failure can be tested separately from a start-up failure."""
    from ai_core.classifier.router import SMOKE_TEXT
    ok = smoke_result or prediction({"Discovery": 0.9})
    seen = []

    def run(text):
        if not seen:
            seen.append(text)
            assert text == SMOKE_TEXT
            return ok
        if isinstance(behaviour, BaseException):
            raise behaviour
        return behaviour(text) if callable(behaviour) else behaviour
    return run


class SpyRules:
    """Wraps a rule engine; counts calls; can be made to raise."""

    def __init__(self, inner=None, exc=None):
        from ai_core.classifier.rules import RuleEngine
        self.inner = inner or RuleEngine.default()
        self.version = self.inner.version
        self.exc = exc
        self.calls = 0

    def evaluate(self, text):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return self.inner.evaluate(text)


def make_router(behaviour=None, *, check_exc=None, load_exc=None, rules=None, rules_factory=None,
                timeout_ms=2000.0, max_input_chars=None, **kw):
    """Router over a FakeAdapter. Returns (router, adapter, adapter_class)."""
    from ai_core.classifier.router import ClassifierRouter, RouterSettings, DEFAULT_MAX_INPUT_CHARS
    adapter = FakeAdapter(behaviour)
    cls = make_adapter_class(adapter, check_exc=check_exc, load_exc=load_exc)
    if rules_factory is None:
        spy = rules if rules is not None else SpyRules()
        rules_factory = lambda: spy  # noqa: E731
    settings = RouterSettings(timeout_ms=timeout_ms, max_input_chars=max_input_chars or DEFAULT_MAX_INPUT_CHARS)
    router = ClassifierRouter(settings=settings, model_config=object(), adapter_class=cls,
                              rules_factory=rules_factory, **kw)
    return router, adapter, cls
