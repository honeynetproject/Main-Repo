"""Phase 11 integration, offline (D-105, D-106, D-107): the captured Cowrie fixture is replayed through
Phase 7, each session is classified by the Phase 9 ClassifierRouter (controlled fakes here; the real
checkpoint in test_phase11_real.py), and the result dict goes through the Observation Builder, the
encoder, the Q-learning agent and the recording controller port. Runs without torch."""
import subprocess
import sys
from pathlib import Path

import pytest

from ai_core.classifier.errors import InferenceError
from ai_core.classifier.result import ClassificationMetadata
from ai_core.normalizer.follower import LogFollower
from ai_core.rl import REGISTRY, DecisionPipeline, LearningParams, QLearningAgent
from ai_core.sessions.manager import get_session
from tests.classifier_fakes import MISSING, make_router, prediction
from tests.integration.test_router_isolation import db_fingerprint

ROOT = Path(__file__).resolve().parents[2]


def classify(router, row):
    return router.classify(row["session_id"], row["full_session"], ClassificationMetadata.from_session(row)).to_dict()


def sessions(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM sessions ORDER BY started_at_utc, session_id")]


def ids(prefix):
    n = iter(range(10 ** 6))
    return lambda: f"{prefix}-0000-4000-8000-{next(n):012d}"


def pipeline(seed=7, epsilon=0.1):
    return DecisionPipeline(QLearningAgent(LearningParams(epsilon=epsilon), seed=seed),
                            id_factory=ids("00000000"), clock=lambda: "2026-11-16T00:00:00.000000Z")


def run(conn, router, pipe):
    out = []
    for row in sessions(conn):
        out.append((row, pipe.decide(row, classify(router, row))))
    return out


@pytest.fixture
def replayed(conn, cowrie_fixture_path):
    LogFollower(conn, cowrie_fixture_path).replay()
    return conn


def test_rules_only_router_end_to_end(replayed):
    router, _, _ = make_router(check_exc=MISSING)                 # model unavailable -> rule fallback
    before = db_fingerprint(replayed)
    pipe = pipeline()
    results = run(replayed, router, pipe)
    assert len(results) == 14
    for row, d in results:
        assert 0 <= d.state_id <= 143 and d.action_id in REGISTRY.ids
        assert d.request.session_id == row["session_id"] == d.build.observation.session_id
        assert d.submission.status == "requested"                   # never accepted/applied in Phase 11
        der = d.build.derivation
        assert d.build.features.model_confidence.value == "LOW"     # rule results are never HIGH confidence
        if not row["full_session"]:                                 # router: failed / text_empty
            assert der.classification_reason == "classification_failed"
        else:
            assert der.classification_method == "rule_fallback"
            assert der.classification_available == (der.classification_status == "degraded")
    assert len(pipe.port.requests) == 14
    assert db_fingerprint(replayed) == before                       # Phase 11 never writes the Phase 7 store


def test_multilabel_model_output_end_to_end(replayed):
    router, _, _ = make_router(prediction({"Discovery": 0.95, "Execution": 0.75, "Harmless": 0.8}, default=0.02))
    for row, d in run(replayed, router, pipeline()):
        f = d.build.features
        if row["full_session"]:
            assert d.build.derivation.active_labels == ("Discovery", "Execution", "Harmless")
            assert (f.session_phase.value, f.threat_tier.value, f.model_confidence.value) == ("EXPLOIT", "MEDIUM", "HIGH")
        else:
            assert d.build.derivation.classification_reason == "classification_failed"
            assert f.model_confidence.value == "LOW"


def test_model_failure_routes_to_rules_and_is_handled(replayed):
    router, _, _ = make_router(InferenceError("RuntimeError"))     # forward error -> rule fallback
    for row, d in run(replayed, router, pipeline()):
        der = d.build.derivation
        if der.classification_available:
            assert der.classification_method == "rule_fallback" and der.threat_source == "rule_labels"


def test_incomplete_session_is_decided_incrementally_with_carry_over(conn, cowrie_fixture_path, tmp_path):
    lines = cowrie_fixture_path.read_bytes().splitlines(keepends=True)
    sid = "77eb3c0d8161"                                            # 11 commands in the capture
    mine = [i for i, l in enumerate(lines) if sid.encode() in l]
    cut = mine[len(mine) // 2]
    log = tmp_path / "cowrie.json"
    log.write_bytes(b"".join(lines[:cut]))
    LogFollower(conn, log).replay()
    early = get_session(conn, sid)
    assert early["status"] == "active" and 0 < early["command_count"] < 11

    router, _, _ = make_router(check_exc=MISSING)
    pipe = pipeline()
    d0 = pipe.decide(early, None)                                   # before the first classification
    assert d0.build.derivation.classification_reason == "classification_none"
    d1 = pipe.decide(early, classify(router, early))
    log.write_bytes(b"".join(lines))
    LogFollower(conn, log).replay()
    final = get_session(conn, sid)
    assert final["status"] == "closed" and final["command_count"] == 11
    d2 = pipe.decide(final, None)                                   # e.g. a later classification failed to arrive
    assert d2.build.derivation.command_count == 11
    if d1.build.derivation.classification_available:               # carried forward, never Harmless
        assert d2.build.features.session_phase == d1.build.features.session_phase
        assert d2.build.derivation.phase_source == "carried_forward"
    pipe.forget(sid)
    assert pipe.memory(sid).last_reliable_phase is None


def test_decisions_are_reproducible_with_a_fixed_seed(replayed):
    router, _, _ = make_router(check_exc=MISSING)
    a = [(d.state_id, d.action_id, d.selection.mode) for _, d in run(replayed, router, pipeline(seed=3, epsilon=0.5))]
    b = [(d.state_id, d.action_id, d.selection.mode) for _, d in run(replayed, router, pipeline(seed=3, epsilon=0.5))]
    assert a == b


def test_router_results_are_not_changed_by_phase11(replayed):
    router, _, _ = make_router(check_exc=MISSING)
    row = sessions(replayed)[4]
    d = classify(router, row)
    snapshot = dict(d)
    pipeline().decide(row, d)
    assert d == snapshot


def test_phase11_packages_never_load_torch_or_the_classifier():
    code = ("import sys, ai_core.observations, ai_core.rl; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('torch', 'transformers', 'numpy') "
            "or m.startswith('ai_core.classifier')))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_phase11_is_not_wired_into_live_ingestion():
    for p in (ROOT / "ai_core").rglob("*.py"):
        rel = p.relative_to(ROOT / "ai_core").parts
        if rel[0] in ("observations", "rl", "rl_training", "orchestrator", "adaptive"):   # rl_training: D-151; orchestrator: D-173; adaptive: D-251 (read-only v1 helper imports)
            continue
        text = p.read_text()
        assert "ai_core.rl" not in text and "ai_core.observations" not in text, p
