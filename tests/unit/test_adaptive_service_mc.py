"""Agent v2 (D-342): ``ADAPTIVE_AGENT=v2`` in the service — settings, fail-safe table opening, the built pipeline with
start-up recovery, a journal conflict at start running as shadow, the v2 warm start and the operator CLI. [IMPL]"""
import importlib.util
import json
from pathlib import Path

import pytest

from ai_core.adaptive import bundle_mc, cli_mc, store, store_mc
from ai_core.config import Settings
from ai_core.orchestrator.pipeline import LivePipeline
from ai_core.orchestrator.pipeline_mc import LivePipelineMC
from ai_core.persistence import connect, init_schema
from ai_core.service import ServiceSettings, build, open_agent_mc
from tests.classifier_fakes import MISSING, make_router
from tests.conftest import line, make_event
from tests.phase15v2_helpers import SID, FakeController

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "artifacts/rl/cdp-adaptive-bundle-v2-20261126-5c786a8782b9"
# a unique module name: scripts/phase13c/warmstart.py is imported as ``warmstart`` by the 13C tests
_spec = importlib.util.spec_from_file_location("adaptive_v2_warmstart", ROOT / "scripts/adaptive_v2/warmstart.py")
W = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(W)


def _svc(tmp_path, **env):
    return ServiceSettings.from_env({"STATE_DIR": str(tmp_path / "state"), "CONTROLLER_URL": "http://c:9000",
                                     "ADAPTIVE_AGENT": "v2", "REPORTS_ENABLED": "0", **env})


def test_settings():
    assert ServiceSettings.from_env({}).agent_version == "v1"
    assert ServiceSettings.from_env({"ADAPTIVE_AGENT": "V2"}).agent_version == "v2"
    s = ServiceSettings.from_env({"ADAPTIVE_AGENT": "v3"})
    assert s.agent_version == "v1" and "ADAPTIVE_AGENT_invalid" in s.warnings


def test_open_agent_mc_is_fail_safe(tmp_path):
    table = tmp_path / "state" / "adaptive" / "qtable.json"
    mode, _, ts, lock, errors = open_agent_mc(_svc(tmp_path, ORCHESTRATOR_MODE="act-frozen"))
    assert (mode, ts.path, table.exists()) == ("shadow", None, False) and "ADAPTIVE_QTABLE_SHA256" in errors[0]
    lock.close()
    mode, _, ts, lock, errors = open_agent_mc(_svc(tmp_path, ORCHESTRATOR_MODE="act-learn"))
    assert (mode, ts.path, errors) == ("act-learn", table, []) and store_mc.load(table)[0].updates == 0
    lock.close()
    sha = store.file_sha256(table)
    mode, _, ts, lock, errors = open_agent_mc(_svc(tmp_path, ORCHESTRATOR_MODE="act-frozen", ADAPTIVE_QTABLE_SHA256=sha))
    assert (mode, ts.path, errors) == ("act-frozen", table, [])
    lock.close()
    mode, _, ts, lock, errors = open_agent_mc(_svc(tmp_path, ORCHESTRATOR_MODE="act-frozen",
                                                   ADAPTIVE_QTABLE_SHA256="0" * 64))
    assert (mode, ts.path) == ("shadow", None) and "pinned" in errors[0]
    lock.close()
    store.save(store.AdaptiveAgent(), table)                                    # a v1 table under v2
    mode, _, ts, lock, errors = open_agent_mc(_svc(tmp_path, ORCHESTRATOR_MODE="act-learn"))
    assert (mode, ts.path) == ("shadow", None) and "ADAPTIVE_QTABLE_unusable" in errors[0]
    assert store.load(table).updates == 0                                       # never overwritten
    lock.close()
    (tmp_path / "bad.json").write_text(json.dumps({"format": "cdp-adaptive-config-v1"}))
    mode, _, ts, lock, errors = open_agent_mc(_svc(tmp_path, ORCHESTRATOR_MODE="act-learn",
                                                   ADAPTIVE_CONFIG=str(tmp_path / "bad.json")))
    assert (mode, ts.path) == ("shadow", None) and "ADAPTIVE_CONFIG_unusable" in errors[0]
    lock.close()


def _stack(tmp_path, **env):
    log = tmp_path / "cowrie.json"
    log.touch()
    settings = Settings.from_env({"COWRIE_LOG_DIR": str(tmp_path), "DATABASE_DIR": str(tmp_path)})
    conn = connect(settings.database_path)
    init_schema(conn)
    router = lambda: make_router(check_exc=MISSING)[0]                         # noqa: E731
    follower, pipe, _, _ = build(settings, _svc(tmp_path, **env), conn, router_factory=router,
                                 controller=FakeController())
    return log, conn, follower, pipe


def _send(log, follower, pipe, *events):
    with open(log, "ab") as f:
        for e in events:
            f.write(line(e))
    follower.replay()


def test_build_v2_act_learn_learns_once_per_episode_and_resumes(tmp_path):
    log, conn, follower, pipe = _stack(tmp_path, ORCHESTRATOR_MODE="act-learn")
    assert isinstance(pipe, LivePipelineMC) and pipe.mode == "act-learn" and pipe.halted is None
    _send(log, follower, pipe, make_event(SID, "cowrie.login.success", ts="2026-11-27T10:00:00.000000Z"),
          make_event(SID, input="uname -a", ts="2026-11-27T10:00:01.000000Z"))
    _send(log, follower, pipe, make_event(SID, input="id", ts="2026-11-27T10:00:02.000000Z"))
    assert pipe.table.agent.updates == 0
    pipe.close()
    _, pipe2, _, _ = build(Settings.from_env({"COWRIE_LOG_DIR": str(tmp_path), "DATABASE_DIR": str(tmp_path)}),
                           _svc(tmp_path, ORCHESTRATOR_MODE="act-learn"), conn,
                           router_factory=lambda: make_router(check_exc=MISSING)[0], controller=FakeController())
    assert SID in pipe2.tracker.sessions                                        # restored from its snapshot
    reasons = [r["reason"] for r in conn.execute("SELECT reason FROM agent_checkpoints ORDER BY checkpoint_id")]
    assert reasons == ["start", "shutdown", "start"]
    pipe2.close()


def test_a_journal_conflict_at_start_runs_as_shadow(tmp_path):
    log, conn, follower, pipe = _stack(tmp_path, ORCHESTRATOR_MODE="act-learn")
    pipe.close()
    with conn:
        conn.execute("INSERT INTO adaptive_update_journal(episode_id, session_id, trajectory_sha256, pre_table_sha256, "
                     "deltas_json, payload_json, status, created_at) VALUES('e', 's', 't', 'p', '{}', '{}', 'CONFLICT', "
                     "'now')")
    table = tmp_path / "state" / "adaptive" / "qtable.json"
    before = table.read_bytes()
    _, pipe2, _, _ = build(Settings.from_env({"COWRIE_LOG_DIR": str(tmp_path), "DATABASE_DIR": str(tmp_path)}),
                           _svc(tmp_path, ORCHESTRATOR_MODE="act-learn"), conn,
                           router_factory=lambda: make_router(check_exc=MISSING)[0], controller=FakeController())
    assert pipe2.mode == "shadow" and pipe2.table.path is None and pipe2.tracker.learning is False
    pipe2.close()
    assert table.read_bytes() == before


def test_v1_remains_the_default_pipeline(tmp_path):
    log, conn, follower, pipe = _stack(tmp_path, ORCHESTRATOR_MODE="shadow", ADAPTIVE_AGENT="v1")
    assert type(pipe) is LivePipeline
    pipe.close()


def test_warm_start_from_the_stage3_bundle(tmp_path):
    live, config, prov = W.warm_start(BUNDLE)
    sim, _m = bundle_mc.validate_bundle(BUNDLE)
    assert live.updates == 0 and live.config.seed == 1 and live.epsilon() == 0.2 and live.q == sim.q
    assert all(c == min(s, 20) for st in sim.n for c, s in zip(live.n[st], sim.n[st]))
    assert prov["visits_capped"] > 0 and prov["alpha_at_cap"] == 1 / 21 ** 0.9
    assert W.main(["--bundle", str(BUNDLE), "--out", str(tmp_path / "ws")]) == 0
    agent, applied, seq = store_mc.load(tmp_path / "ws" / "qtable.json",
                                        expected_config_sha256=config.agent.sha256())
    assert (applied, seq) == ([], 0)
    from ai_core.adaptive import config_mc
    assert config_mc.load(tmp_path / "ws" / "config.json").sha256() == prov["live_config_sha256"]
    with pytest.raises(SystemExit):
        W.main(["--bundle", str(BUNDLE), "--out", str(tmp_path / "ws")])     # never into a non-empty directory


def test_cli_status_checkpoints_journal_and_rollback(tmp_path, capsys):
    log, conn, follower, pipe = _stack(tmp_path, ORCHESTRATOR_MODE="act-learn")
    pipe.close()
    state = tmp_path / "state"
    assert cli_mc.main(["--state-dir", str(state), "status"]) == 0
    assert json.loads(capsys.readouterr().out)["versions"]["agent"] == "cdp-adaptive-agent-v2"
    assert cli_mc.main(["--state-dir", str(state), "checkpoints"]) == 0
    names = [c["name"] for c in json.loads(capsys.readouterr().out)]
    assert len(names) == 2
    db = tmp_path / "platform.sqlite3"
    assert cli_mc.main(["--state-dir", str(state), "journal", "--db", str(db)]) == 0
    assert json.loads(capsys.readouterr().out)["counts"] == {}
    assert cli_mc.main(["--state-dir", str(state), "rollback", "--to", names[0], "--db", str(db)]) == 0
    assert json.loads(capsys.readouterr().out)["rows_rolled_back"] == 0
    assert cli_mc.main(["validate-bundle", str(BUNDLE)]) == 0
