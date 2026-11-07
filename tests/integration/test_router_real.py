"""Phase 9 REAL-ARTIFACT integration tests: ClassifierRouter over the actual Phase 8 checkpoint
(models/models/RESCUED_checkpoint.pth, pinned by SHA-256) and real Phase 7 session snapshots
replayed from the captured Cowrie fixture.

Faults are injected through a temporary MODEL_DIR made of symlinks to the real files, from which an
artifact is omitted, replaced by a corrupt file, or restored. The real checkpoint is never modified,
moved or deleted. Skipped (loudly) only when torch or the artifacts are absent."""
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")

from ai_core.classifier import LABELS, ClassificationMetadata, ClassifierRouter  # noqa: E402
from ai_core.classifier import loader as L  # noqa: E402
from ai_core.classifier.loader import SessionClassifier  # noqa: E402
from ai_core.classifier.result import FallbackReason, FailureCategory, Method, Status  # noqa: E402
from ai_core.normalizer.follower import LogFollower  # noqa: E402
from ai_core.persistence import connect, init_schema  # noqa: E402
from ai_core.sessions.fullsession import clean_full_session, decode_session  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
REAL = Path(os.environ.get("MODEL_DIR", ROOT / "models/models"))
CK, TOK = "RESCUED_checkpoint.pth", "distilbert-base-uncased"
PINNED_SHA256 = "d2087f59d336150ac07d4a10903862a0467d53f56b6699d21d4199a261bb9ee1"   # MODEL_CONTRACT.md
EXPECTED_VERSION = f"{CK}@sha256:{PINNED_SHA256[:16]}"
FIXTURE = ROOT / "tests/fixtures/cowrie/phase5_6_sanitized.jsonl"
SAMPLES = ROOT / "tests/fixtures/model/reference_samples.jsonl"
SCHEMA = ROOT / "phase0_contracts/schemas/classification-result.schema.json"

pytestmark = pytest.mark.skipif(not ((REAL / CK).is_file() and (REAL / TOK / "vocab.txt").is_file()),
                                reason=f"real model artifacts not found under {REAL}")

try:
    import jsonschema
    VALIDATOR = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text()),
                                                format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER)
except ImportError:  # pragma: no cover - .venv-ml has it
    VALIDATOR = None


def conforms(result):
    if VALIDATOR is not None:
        errors = [e.message for e in VALIDATOR.iter_errors(result.to_dict())]
        assert not errors, errors
    return result


@pytest.fixture(scope="module")
def real_router():
    r = ClassifierRouter(env={"MODEL_DIR": str(REAL), "MODEL_SHA256": PINNED_SHA256})
    assert r.health().mode == "distilbert", r.health()
    return r


@pytest.fixture(scope="module")
def samples():
    return [json.loads(l) for l in open(SAMPLES)]


@pytest.fixture(scope="module")
def snapshots(tmp_path_factory):
    d = tmp_path_factory.mktemp("phase7")
    shutil.copy(FIXTURE, d / "cowrie.json")
    conn = connect(d / "db.sqlite3")
    init_schema(conn)
    LogFollower(conn, d / "cowrie.json").replay()
    rows = [dict(r) for r in conn.execute("SELECT * FROM sessions ORDER BY started_at_utc, session_id")]
    conn.close()
    assert len(rows) == 14
    return rows


def build_model_dir(root: Path, *, checkpoint="link", omit=(), bad_config=False) -> Path:
    """MODEL_DIR of symlinks to the real artifacts, with controlled faults."""
    d = root / "models"
    tok = d / TOK
    tok.mkdir(parents=True)
    for f in (REAL / TOK).iterdir():
        if f.is_file() and f.name not in omit:
            (tok / f.name).symlink_to(f)
    if bad_config:
        (tok / "config.json").unlink()
        (tok / "config.json").write_text("{not json")
    ck = d / CK
    if checkpoint == "link":
        ck.symlink_to(REAL / CK)
    elif checkpoint == "garbage":
        ck.write_bytes(b"\x00not-a-torch-checkpoint" * 256)
    elif checkpoint == "truncated":
        with open(REAL / CK, "rb") as src:
            ck.write_bytes(src.read(8 << 20))                 # first 8 MiB of the real file
    elif checkpoint == "wrong_head":
        torch.save({"model_state_dict": {"classifier.weight": torch.zeros(6, 768),
                                         "classifier.bias": torch.zeros(6)}}, ck)
    elif checkpoint != "missing":
        raise ValueError(checkpoint)
    return d


def md(row):
    return ClassificationMetadata.from_session(row)


# ---- model available ----------------------------------------------------------------------------
def test_router_initialises_once_with_the_pinned_contract_model(real_router):
    h = real_router.health()
    assert (h.mode, h.model_state, h.model_version, h.model_load_attempts) == \
        ("distilbert", "available", EXPECTED_VERSION, 1)
    assert isinstance(real_router._adapter, SessionClassifier)          # the Phase 8 adapter itself, reused
    assert h.fallback_available and h.rule_set_version.startswith("cdp-rules-v1@sha256:")


def test_real_phase7_snapshots_get_validated_model_results(real_router, snapshots):
    adapter = real_router._adapter
    summary = {}
    for row in snapshots:
        r = conforms(real_router.classify(row["session_id"], row["full_session"], md(row)))
        if not row["full_session"]:
            assert (r.status, r.failure_detail) == (Status.FAILED, "text_empty")     # never Harmless
            continue
        direct = adapter.predict(row["full_session"])
        assert r.method in (Method.DISTILBERT, Method.DISTILBERT_WITH_RULE_EVIDENCE)
        assert tuple(r.scores) == LABELS
        assert all(abs(r.scores[l] - direct.scores[l]) < 1e-6 for l in LABELS)      # same pipeline, same numbers
        assert r.predicted_labels == direct.predicted_labels and r.model_version == EXPECTED_VERSION
        assert r.command_count_total == row["command_count"] and r.session_id == row["session_id"]
        summary[row["session_id"]] = (r.status.value, r.predicted_labels)
    print("\nPhase 7 snapshot results:", json.dumps(summary))
    assert len(summary) == 8                         # 14 captured sessions, 6 of them without commands
    # The model labels these short lab sessions Harmless (often with Discovery): a normal model result.
    assert any("Harmless" in labels for _, labels in summary.values())


def test_router_reproduces_the_original_training_evaluation(real_router, samples):
    worst = 0.0
    for s in samples:
        text = " ".join(clean_full_session(decode_session(s["raw_session"])))
        assert text == s["training_text"]
        r = conforms(real_router.classify(f"ref{s['sample_id']}", text, ClassificationMetadata(1, "section0-v1")))
        assert r.method is Method.DISTILBERT and r.status is Status.OK
        worst = max(worst, max(abs(r.scores[l] - p) for l, p in zip(LABELS, s["expected_probs"])))
        assert r.predicted_labels == tuple(l for l, p in zip(LABELS, s["expected_probs"]) if p >= 0.5)
    assert worst < 1e-5, worst
    print(f"\nmax |router - original evaluation| = {worst:.3g}")


def test_valid_harmless_from_the_real_model_is_not_a_fallback(real_router, samples):
    harmless = [s for s in samples if s["expected_probs"][LABELS.index("Harmless")] >= 0.5]
    assert harmless
    for s in harmless:
        r = real_router.classify("h1", s["training_text"], ClassificationMetadata(1, "section0-v1"))
        assert "Harmless" in r.predicted_labels and r.method is Method.DISTILBERT and r.fallback_reason is None


def test_requests_never_reload_the_checkpoint(real_router, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("reloaded during classify()")
    monkeypatch.setattr(L.torch, "load", boom)
    monkeypatch.setattr(L.DistilBertTokenizer, "from_pretrained", boom)
    monkeypatch.setattr(L.DistilBertConfig, "from_pretrained", boom)
    monkeypatch.setattr(L, "sha256_file", boom)
    for _ in range(5):
        assert real_router.classify("s", "uname -a ls", ClassificationMetadata(2, "section0-v1")).method is Method.DISTILBERT
    assert real_router.health().model_load_attempts == 1


def test_very_long_session_is_truncated_by_phase8_and_remains_valid(real_router, samples):
    text = " ".join([samples[0]["training_text"]] * 150)                 # ~20k tokens, well over 128
    assert len(text) < real_router.settings.max_input_chars
    r = conforms(real_router.classify("long1", text, ClassificationMetadata(9999, "section0-v1")))
    direct = real_router._adapter.predict(text)
    assert r.input_truncated is True and r.method is Method.DISTILBERT
    assert all(abs(r.scores[l] - direct.scores[l]) < 1e-6 for l in LABELS)
    too_long = " ".join(["uname"] * 60_000)
    assert real_router.classify("long2", too_long, ClassificationMetadata(1, "section0-v1")).failure_detail == "text_too_large"


def test_router_overhead_over_the_phase8_adapter_is_small(real_router, samples):
    adapter = real_router._adapter
    texts = [s["training_text"] for s in samples] * 2
    direct, routed = [], []
    for t in texts:
        t0 = time.perf_counter()
        adapter.predict(t)
        direct.append((time.perf_counter() - t0) * 1000)
        t0 = time.perf_counter()
        real_router.classify("lat", t, ClassificationMetadata(1, "section0-v1"))
        routed.append((time.perf_counter() - t0) * 1000)
    md_direct, md_routed = statistics.median(direct), statistics.median(routed)
    print(f"\nmedian ms: direct {md_direct:.1f}, router {md_routed:.1f}")
    assert md_routed - md_direct < 25.0


def test_logs_contain_no_session_text_with_the_real_model(real_router, samples, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    for s in samples:
        real_router.classify("p1", s["training_text"], ClassificationMetadata(1, "section0-v1"))
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert caplog.records
    for s in samples:
        assert s["training_text"] not in logged
        for tok in {t for t in s["training_text"].split() if len(t) >= 8}:
            assert tok not in logged, tok


# ---- model unavailable / corrupt (controlled test configuration) --------------------------------
FAULTS = [
    ({"checkpoint": "missing"}, FallbackReason.MODEL_ARTIFACT_MISSING),
    ({"omit": ("vocab.txt",)}, FallbackReason.MODEL_ARTIFACT_MISSING),
    ({"omit": ("config.json",)}, FallbackReason.MODEL_ARTIFACT_MISSING),
    ({"checkpoint": "garbage"}, FallbackReason.MODEL_ARTIFACT_INVALID),
    ({"checkpoint": "truncated"}, FallbackReason.MODEL_ARTIFACT_INVALID),
    ({"checkpoint": "wrong_head"}, FallbackReason.MODEL_ARTIFACT_INVALID),
    ({"bad_config": True}, FallbackReason.MODEL_ARTIFACT_INVALID),
    ({"sha": "0" * 64}, FallbackReason.MODEL_ARTIFACT_INVALID),
]


@pytest.mark.parametrize("fault,reason", FAULTS, ids=lambda x: str(x))
def test_real_artifact_faults_route_to_a_marked_fallback(tmp_path, snapshots, fault, reason):
    fault = dict(fault)
    sha = fault.pop("sha", None)
    d = build_model_dir(tmp_path, **fault)
    env = {"MODEL_DIR": str(d)}
    if sha:
        env["MODEL_SHA256"] = sha
    router = ClassifierRouter(env=env)                                    # must not raise
    h = router.health()
    assert (h.mode, h.model_state, h.model_failure_reason) == ("rule_fallback", "unavailable", reason.value)
    by_id = {row["session_id"]: row for row in snapshots}
    r = conforms(router.classify("a0e08a2f3685", by_id["a0e08a2f3685"]["full_session"], md(by_id["a0e08a2f3685"])))
    assert (r.method, r.status, r.predicted_labels, r.fallback_reason) == \
        (Method.RULE_FALLBACK, Status.DEGRADED, ("Persistence",), reason)
    assert r.score_type.value == "rule_score" and r.model_version is None and r.rule_evidence[0].rule_id == "R-PER-001"
    u = conforms(router.classify("ce7a2ea57fdd", "hello exit", md(by_id["ce7a2ea57fdd"])))
    assert (u.status, u.predicted_labels) == (Status.UNCERTAIN, ())           # no evidence is not Harmless
    assert (REAL / CK).is_file() and not (REAL / CK).is_symlink()             # the real checkpoint is untouched


def test_model_unavailable_while_ingestion_and_persistence_continue(tmp_path):
    router = ClassifierRouter(env={"MODEL_DIR": str(build_model_dir(tmp_path, checkpoint="missing"))})
    lines = FIXTURE.read_bytes().splitlines(keepends=True)
    log = tmp_path / "cowrie.json"
    log.write_bytes(b"".join(lines[:70]))
    conn = connect(tmp_path / "db.sqlite3")
    init_schema(conn)
    LogFollower(conn, log).replay()
    first = [conforms(router.classify(r["session_id"], r["full_session"], md(dict(r))))
             for r in conn.execute("SELECT * FROM sessions")]
    log.write_bytes(b"".join(lines))
    stats = LogFollower(conn, log).replay()
    assert stats.events_inserted == len(lines) - 70 and stats.errors == 0
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 156
    assert conn.execute("SELECT COUNT(*) FROM sessions WHERE status='closed'").fetchone()[0] == 14
    second = [conforms(router.classify(r["session_id"], r["full_session"], md(dict(r))))
              for r in conn.execute("SELECT * FROM sessions")]
    for r in first + second:
        assert r.method in (Method.RULE_FALLBACK, Method.NONE) and r.model_version is None
        assert r.method is Method.RULE_FALLBACK or r.failure_category is FailureCategory.INVALID_INPUT
    assert len(second) == 14


# ---- timeout with the real model ------------------------------------------------------------------
def test_real_inference_timeout_routes_to_fallback_without_claiming_success(samples):
    router = ClassifierRouter(env={"MODEL_DIR": str(REAL), "CLASSIFIER_TIMEOUT_MS": "1"})
    assert router.health().model_state == "available"                    # smoke check used the start-up budget
    text = samples[0]["training_text"]                                   # 128-token session, ~20-100 ms on CPU
    r = conforms(router.classify("t1", text, ClassificationMetadata(1, "section0-v1")))
    assert r.method is Method.RULE_FALLBACK and r.fallback_reason is FallbackReason.INFERENCE_TIMEOUT
    assert r.model_version is None and r.score_type.value == "rule_score"
    r2 = router.classify("t1", text, ClassificationMetadata(1, "section0-v1"))
    assert r2.fallback_reason in (FallbackReason.MODEL_BUSY, FallbackReason.INFERENCE_TIMEOUT)
    for _ in range(500):                                                 # let the abandoned call finish
        if router.health().model_state == "available":
            break
        time.sleep(0.01)
    assert router.health().model_state == "available"
    assert router.health().counters["fallback_reason.inference_timeout"] >= 1


# ---- recovery ---------------------------------------------------------------------------------------
def test_recovery_after_restoring_the_artifact_and_reinitialising(tmp_path, real_router):
    d = build_model_dir(tmp_path, checkpoint="missing")
    hidden = ClassifierRouter(env={"MODEL_DIR": str(d)})
    text = "crontab -l systemctl list-unit-files --type exit"
    assert hidden.classify("a0e08a2f3685", text, ClassificationMetadata(3, "section0-v1")).method is Method.RULE_FALLBACK
    (d / CK).symlink_to(REAL / CK)                                       # restore the hidden artifact
    assert hidden.health().model_state == "unavailable"                  # no silent self-reload
    restarted = ClassifierRouter(env={"MODEL_DIR": str(d)})
    r = conforms(restarted.classify("a0e08a2f3685", text, ClassificationMetadata(3, "section0-v1")))
    ref = real_router.classify("a0e08a2f3685", text, ClassificationMetadata(3, "section0-v1"))
    assert r.method is Method.DISTILBERT and r.predicted_labels == ref.predicted_labels
    assert all(abs(r.scores[l] - ref.scores[l]) < 1e-6 for l in LABELS)


CHILD = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from ai_core.classifier import ClassifierRouter, ClassificationMetadata
router = ClassifierRouter(env={"MODEL_DIR": sys.argv[2]})
res = router.classify("a0e08a2f3685", "crontab -l systemctl list-unit-files --type exit",
                      ClassificationMetadata(3, "section0-v1"))
print(json.dumps({"health": router.health().to_dict(), "result": res.to_dict()}))
"""


def _run_service(model_dir):
    p = subprocess.run([sys.executable, "-I", "-c", CHILD, str(ROOT), str(model_dir)],
                       capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(p.stdout.strip().splitlines()[-1])


def test_recovery_across_a_real_process_restart(tmp_path):
    d = build_model_dir(tmp_path, checkpoint="missing")
    before = _run_service(d)                                             # "AI Core" starts without the model
    assert before["health"]["mode"] == "rule_fallback" and before["result"]["method"] == "rule_fallback"
    assert before["result"]["predicted_labels"] == ["Persistence"]
    (d / CK).symlink_to(REAL / CK)
    after = _run_service(d)                                              # service restart with the model restored
    assert after["health"]["mode"] == "distilbert" and after["result"]["method"] == "distilbert"
    assert after["result"]["model_version"] == EXPECTED_VERSION
    if VALIDATOR is not None:
        for doc in (before["result"], after["result"]):
            assert not list(VALIDATOR.iter_errors(doc))
