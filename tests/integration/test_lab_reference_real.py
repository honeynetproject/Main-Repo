"""Audit remediation F-25 (D-183): real-model parity on NON-TEST data, so it is part of every .venv-ml regression.

The references (tests/fixtures/model/lab_reference.jsonl) come only from the sanitized lab capture and synthetic
command sequences (scripts/remediation/build_lab_reference.py); no Phase 10 TEST-derived material is involved.
Skips where torch/transformers or the model artifacts are absent (a skip is not a pass)."""
import json
import os
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")

ROOT = Path(__file__).resolve().parents[2]
REAL = Path(os.environ.get("MODEL_DIR", ROOT / "models/models"))
REFS = [json.loads(l) for l in (ROOT / "tests/fixtures/model/lab_reference.jsonl").read_text().splitlines()]
pytestmark = pytest.mark.skipif(not ((REAL / "RESCUED_checkpoint.pth").is_file()
                                     and (REAL / "distilbert-base-uncased" / "vocab.txt").is_file()),
                                reason=f"real model artifacts not found under {REAL}")


@pytest.fixture(scope="module")
def clf():
    from ai_core.classifier.loader import ClassifierConfig, SessionClassifier
    return SessionClassifier.load(ClassifierConfig.from_env({"MODEL_DIR": str(REAL)}))


def test_references_are_lab_or_synthetic_only():
    assert REFS and all(r["id"].split(":")[0] in ("lab", "synthetic") for r in REFS)


@pytest.mark.parametrize("ref", REFS, ids=[r["id"] for r in REFS])
def test_real_model_reproduces_the_lab_reference(clf, ref):
    p = clf.predict(ref["text"])
    assert p.model_version == ref["model_version"]
    assert list(p.predicted_labels) == ref["predicted_labels"]
    assert (p.token_count, p.truncated) == (ref["token_count"], ref["truncated"])
    for label, score in ref["scores"].items():
        assert abs(p.scores[label] - score) <= 1e-5, label


def test_router_uses_the_real_model_on_the_lab_references():
    from ai_core.classifier.result import ClassificationMetadata, Method
    from ai_core.classifier.router import ClassifierRouter
    router = ClassifierRouter(env={"MODEL_DIR": str(REAL)})
    assert router.health().mode == "distilbert"
    for ref in REFS[:5]:
        r = router.classify("labref", ref["text"], ClassificationMetadata(command_count_total=1,
                                                                          commands_since_previous_classification=None,
                                                                          full_session_rule="section0-v1"))
        assert r.method is Method.DISTILBERT and list(r.predicted_labels) == ref["predicted_labels"]


def test_live_pipeline_runs_on_the_real_model_in_shadow_mode(tmp_path):
    from ai_core.config import Settings
    from ai_core.persistence import connect, init_schema
    from ai_core.service import ServiceSettings, build
    db = tmp_path / "platform.sqlite3"
    conn = connect(db); init_schema(conn)
    (tmp_path / "cowrie.json").write_bytes((ROOT / "tests/fixtures/cowrie/phase5_6_sanitized.jsonl").read_bytes())
    settings = Settings.from_env({"COWRIE_LOG_DIR": str(tmp_path), "DATABASE_DIR": str(tmp_path),
                                  "FOLLOW_BATCH_LINES": "1"})          # one line per batch: sessions are live
    svc = ServiceSettings.from_env({"ORCHESTRATOR_MODE": "shadow", "CHECKPOINT_FIRST_COMMANDS": "1",
                                    "REPORT_DIR": str(tmp_path / "reports"), "STATE_DIR": str(tmp_path / "state")})
    os.environ.setdefault("MODEL_DIR", str(REAL))
    follower, pipeline, reports, _ = build(settings, svc, conn)
    follower.replay()
    assert pipeline.classifier_health()["mode"] == "distilbert"
    methods = {r[0] for r in conn.execute("SELECT method FROM predictions")}
    assert methods <= {"distilbert", "distilbert_with_rule_evidence"} and methods
    assert conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 14          # every fixture session closed
    # Phase 15 v2 (D-275): the adaptive agent decides in shadow; without a controller P(s) is No-op only (fail closed)
    states = [r[0] for r in conn.execute("SELECT state_id FROM adaptive_decisions")]
    assert states and all(0 <= s < 540 for s in states)
    assert {tuple(r) for r in conn.execute("SELECT selected_action, submitted FROM adaptive_decisions")} == {(0, 0)}
    pipeline.close()
