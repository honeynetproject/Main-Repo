"""Audit remediation F-09: CLASSIFIER_TIMEOUT_MS bounds latency even under concurrent requests.

Before the fix, the model lock was held while waiting for the worker thread, so concurrent callers queued and
each one's timeout only started once it held the lock (probe P4: 1.2 s / 2.4 s / 3.6 s with a 2 s timeout)."""
import threading
import time

from ai_core.classifier.result import ClassificationMetadata, FallbackReason, Method
from tests.classifier_fakes import TEXT, after_smoke, make_router, prediction

MD = ClassificationMetadata(command_count_total=8, commands_since_previous_classification=None,
                            full_session_rule="section0-v1")


def slow(seconds):
    def run(text):
        time.sleep(seconds)
        return prediction({"Discovery": 0.9})
    return run


def test_concurrent_requests_never_exceed_the_timeout():
    router, adapter, _ = make_router(after_smoke(slow(0.30)), timeout_ms=450)
    results, lock = {}, threading.Lock()

    def call(i):
        t0 = time.monotonic()
        r = router.classify(f"s{i}", TEXT, MD)
        with lock:
            results[i] = (time.monotonic() - t0, r)

    threads = [threading.Thread(target=call, args=(i,)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(results) == 3
    for elapsed, r in results.values():
        assert elapsed < 0.45 + 0.15, elapsed                 # the deadline holds for every caller
    methods = sorted(r.method.value for _, r in results.values())
    assert methods.count(Method.DISTILBERT.value) >= 1        # the first caller still gets the model
    reasons = {r.fallback_reason for _, r in results.values() if r.method is not Method.DISTILBERT}
    assert reasons <= {FallbackReason.MODEL_BUSY, FallbackReason.INFERENCE_TIMEOUT}


def test_sequential_requests_are_unaffected():
    router, _, _ = make_router(after_smoke(slow(0.01)), timeout_ms=500)
    for i in range(5):
        assert router.classify(f"s{i}", TEXT, MD).method is Method.DISTILBERT
