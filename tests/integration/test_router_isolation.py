"""Phase 9 failure isolation (spec 7.4, 11.4). Runs without torch.

* Phase 7 ingestion and session persistence keep working, and are never written to, while the
  classifier is degraded (model unavailable) or completely unavailable (model and rules failing).
* An active session can be classified repeatedly as its cumulative text grows.
* Structural decoupling: nothing outside ai_core/classifier imports it; the dashboard, Controller and
  Safety Guard do not exist yet in this repository (only .gitkeep), so their independence can only be
  shown by construction - see docs/phases/PHASE9_REPORT.md.
"""
import hashlib
import re
import shutil
from pathlib import Path

from ai_core import ingest
from ai_core.classifier.result import ClassificationMetadata, FailureCategory, Method, Status
from ai_core.normalizer.follower import LogFollower
from ai_core.persistence import connect
from ai_core.sessions.manager import get_session
from tests.classifier_fakes import MISSING, SpyRules, make_router
from tests.conftest import ingest_dicts, make_event

ROOT = Path(__file__).resolve().parents[2]


def db_fingerprint(conn):
    h = hashlib.sha256()
    for table in ("events", "sessions", "commands", "follower_cursors", "normalization_errors"):
        for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1"):
            h.update(repr(tuple(row)).encode())
    return h.hexdigest()


def classify_all(conn, router):
    out = {}
    for row in conn.execute("SELECT * FROM sessions ORDER BY session_id"):
        row = dict(row)
        out[row["session_id"]] = router.classify(row["session_id"], row["full_session"],
                                                 ClassificationMetadata.from_session(row))
    return out


def test_ingestion_and_persistence_continue_while_classifier_is_degraded_or_unavailable(conn, cowrie_fixture_path, tmp_path):
    lines = cowrie_fixture_path.read_bytes().splitlines(keepends=True)
    log = tmp_path / "cowrie.json"
    log.write_bytes(b"".join(lines[:80]))
    assert LogFollower(conn, log).replay().events_inserted == 80

    degraded, _, _ = make_router(check_exc=MISSING)                                      # rules only
    unavailable, _, _ = make_router(check_exc=MISSING, rules=SpyRules(exc=RuntimeError("x")))  # nothing works
    assert degraded.health().mode == "rule_fallback"

    before = db_fingerprint(conn)
    for router in (degraded, unavailable):
        results = classify_all(conn, router)
        assert results and all(r.method in (Method.RULE_FALLBACK, Method.NONE) for r in results.values())
    assert db_fingerprint(conn) == before                       # the classifier never writes or corrupts the store

    log.write_bytes(b"".join(lines))                           # Cowrie keeps appending
    assert LogFollower(conn, log).replay().events_inserted == len(lines) - 80
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 156
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 14

    results = classify_all(conn, degraded)
    assert results["a0e08a2f3685"].predicted_labels == ("Persistence",)       # crontab -l ...
    assert results["df4e2975db2d"].predicted_labels == ("Discovery",)
    assert results["ce7a2ea57fdd"].status is Status.UNCERTAIN                  # "hello exit": no evidence, not Harmless
    assert results["d4fbde4cdc49"].failure_category is FailureCategory.INVALID_INPUT   # no commands: never classified
    broken = classify_all(conn, unavailable)
    assert all(r.status is Status.FAILED and r.predicted_labels == () for r in broken.values())


def test_active_session_is_reclassified_as_its_cumulative_text_grows(conn):
    router, _, _ = make_router(check_exc=MISSING)
    seen = []
    cmds = ["uname -a", "crontab -l", "chmod +x ./x"]
    for i, cmd in enumerate(cmds):
        ingest_dicts(conn, [make_event(session="live1", ts=f"2026-11-08T10:00:0{i}.000000Z", input=cmd)],
                     start=i * 1000)
        s = get_session(conn, "live1")
        assert s["status"] == "active" and s["is_complete"] == 0
        r = router.classify("live1", s["full_session"], ClassificationMetadata.from_session(s))
        seen.append((s["command_count"], r.predicted_labels))
    assert seen == [(1, ("Discovery",)), (2, ("Discovery", "Persistence")),
                    (3, ("Discovery", "Execution", "Persistence"))]


def test_ingest_cli_does_not_depend_on_the_classifier(monkeypatch, cowrie_fixture_path, tmp_path):
    logdir, dbdir, empty_models = tmp_path / "logs", tmp_path / "db", tmp_path / "no-models"
    logdir.mkdir()
    empty_models.mkdir()
    shutil.copy(cowrie_fixture_path, logdir / "cowrie.json")
    monkeypatch.setenv("COWRIE_LOG_DIR", str(logdir))
    monkeypatch.setenv("DATABASE_DIR", str(dbdir))
    monkeypatch.setenv("MODEL_DIR", str(empty_models))
    make_router(check_exc=MISSING, rules=SpyRules(exc=RuntimeError("x")))   # a broken classifier in the same process
    assert ingest.main(["--replay"]) == 0
    assert connect(dbdir / "platform.sqlite3").execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 14


def test_no_other_component_imports_the_classifier():
    pattern = re.compile(r"^\s*(import|from)\s+(ai_core\.classifier|ai_core\s+import\s+classifier)", re.M)
    offenders = []
    for top in ("ai_core", "controller", "dashboard", "deploy", "cowrie"):
        for p in (ROOT / top).rglob("*.py"):
            if "classifier" in p.relative_to(ROOT).parts:
                continue
            if pattern.search(p.read_text()):
                offenders.append(str(p))
    assert offenders == []
    compose = (ROOT / "compose.yaml").read_text()
    assert "depends_on" not in compose and "healthcheck" not in compose   # no service gated on ai-core/model health


def test_dashboard_and_safety_guard_are_not_implemented_yet():
    # Recorded so the report cannot over-claim. The dashboard exists only as a placeholder. Phase 13 implemented
    # the controller *library* in controller/ (no service image, no verified Cowrie adapter; see
    # docs/CONTROLLER_ACTION_EXECUTION.md); the Safety Guard and containment remain unimplemented everywhere.
    assert [p.name for p in (ROOT / "dashboard").iterdir()] == [".gitkeep"]
    for pkg in ("ai_core", "controller"):
        assert not list(ROOT.glob(f"{pkg}/**/safety*")) and not list(ROOT.glob(f"{pkg}/**/containment*"))


def test_classifier_package_has_no_action_network_or_storage_capability():
    banned = re.compile(r"^\s*(import|from)\s+(subprocess|socket|http|urllib|requests|sqlite3|shutil|ctypes)\b", re.M)
    for p in (ROOT / "ai_core/classifier").glob("*.py"):
        assert not banned.search(p.read_text()), p
    src = (ROOT / "ai_core/classifier/router.py").read_text() + (ROOT / "ai_core/classifier/rules.py").read_text()
    for word in ("block_source_ip", "terminate", "disconnect", "contain(", "/v1/actions"):
        assert word not in src, word
