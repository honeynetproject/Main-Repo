"""Phase 15 v2: the live adaptive loop (D-215, D-222, D-275 to D-284). [IMPL]

Decision points, the transition lifecycle across batches and at close or containment, mode semantics, masking with the
controller's published policy, the bounded worker queue (R-10), replay determinism, the baselines, the agent
configuration, fail-safe table loading, checkpoints and resume, latency fields, eviction, the schema migration, and
the absence of RB-2 and the D-174 gate from the live path (AC15-2). The controller here is an in-process fake; the
HTTP path is covered by test_remediation_live_slice.py and test_phase15v2_e2e.py.
"""
import ast
import json
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from ai_core.adaptive import config as AC
from ai_core.adaptive import store
from ai_core.adaptive.agent import AdaptiveAgent, AgentError
from ai_core.adaptive.baselines import BaselinePolicy, rule_v2
from ai_core.adaptive.state import decode, encode
from ai_core.orchestrator.pipeline import LivePipeline
from ai_core.persistence import connect, init_schema
from ai_core.persistence import db as DB
from tests.classifier_fakes import MISSING, make_router
from tests.conftest import line, make_event
from tests.phase15v2_helpers import ALL, SID, FakeController, Lab, preferring_agent, settle

ROOT = Path(__file__).resolve().parents[2]


# ---- decision points (D-222) --------------------------------------------------------------------------------------

def test_opening_then_one_decision_per_batch_with_a_command(tmp_path):
    lab = Lab(tmp_path)
    lab.send(make_event(SID, "cowrie.session.connect", ts=lab.at()))
    assert lab.decisions() == []                                                  # no login yet: no episode
    lab.send(lab.login(), lab.cmd("uname -a"))
    lab.send(lab.cmd("id"), lab.cmd("w"))                                         # two commands, one batch
    lab.send(make_event(SID, "cowrie.client.size", ts=lab.at(), width=80, height=24))   # no command: no decision
    lab.send(lab.cmd("ls"))
    assert [(d["kind"], d["step_id"]) for d in lab.decisions()] == [
        ("opening", f"{SID}#0"), ("command", f"{SID}#1"), ("command", f"{SID}#2")]


def test_no_decision_for_a_closed_or_contained_session(tmp_path):
    contained = {}
    lab = Lab(tmp_path, containment_lookup=contained.get)
    lab.send(lab.login(), lab.cmd("uname -a"), lab.login("s2"), lab.cmd("id", "s2"))
    contained["s2"] = {"mode": "enforce"}
    lab.send(lab.cmd("ls"), lab.close(), lab.cmd("ps", "s2"))
    lab.send(lab.cmd("late", "s2"))
    assert [(d["session_id"], d["kind"]) for d in lab.decisions()] == [(SID, "opening"), ("s2", "opening")]
    assert lab.pipe.counters["episodes_ended_contained"] == 1
    assert lab.rows("SELECT session_id FROM session_finalization") == [{"session_id": SID}]


# ---- modes (D-215) ------------------------------------------------------------------------------------------------

def test_shadow_never_submits_or_learns(tmp_path):
    ctl = FakeController()
    lab = Lab(tmp_path, mode="shadow", agent=preferring_agent(5), controller=ctl)
    lab.send(lab.login(), lab.cmd("uname -a"))
    lab.send(lab.cmd("id"))
    lab.send(lab.close())
    assert [(d["selected_action"], d["submitted"]) for d in lab.decisions()] == [(5, 0), (5, 0)]
    assert ctl.submitted == [] and lab.rows("SELECT * FROM action_results") == []
    assert lab.rows("SELECT * FROM adaptive_transitions") == [] and lab.pipe.agent.updates == 0
    lab.pipe.close()


def test_act_frozen_submits_but_never_learns(tmp_path):
    ctl = FakeController()
    lab = Lab(tmp_path, mode="act-frozen", agent=preferring_agent(5), controller=ctl)
    lab.send(lab.login(), lab.cmd("uname -a"))
    settle(lab.pipe, lab.conn, "action_results", 1)
    lab.send(lab.cmd("id"))
    lab.send(lab.close())
    req = ctl.submitted[0]
    assert (req["schema_version"], req["action_id"], req["state_id"]) == ("2.0", 5, lab.decisions()[0]["state_id"])
    assert req["idempotency_key"] == "cdp-live-" + req["decision_id"] == "cdp-live-" + lab.decisions()[0]["decision_id"]
    assert lab.rows("SELECT status, result_code FROM action_results") == [{"status": "applied",
                                                                          "result_code": "profile_applied"}]
    assert json.loads(lab.decisions()[1]["features_json"])["profile_family"] == "LURE"     # confirmed D
    assert lab.rows("SELECT * FROM adaptive_transitions") == [] and lab.pipe.agent.updates == 0
    lab.pipe.close()


def test_act_learn_records_transitions_across_batches_and_a_terminal_one_at_close(tmp_path):
    ctl = FakeController()
    table = tmp_path / "adaptive" / "qtable.json"
    agent = preferring_agent(5)
    store.save(agent, table)
    lab = Lab(tmp_path, mode="act-learn", agent=agent, controller=ctl, table_path=table)
    lab.send(lab.login(), lab.cmd("uname -a"))
    settle(lab.pipe, lab.conn, "action_results", 1)
    lab.send(lab.cmd("cat /etc/passwd"), lab.cmd("wget http://example.invalid/x.sh"))
    lab.send(lab.cmd("ls"), lab.close())
    d = lab.decisions()
    t = lab.rows("SELECT * FROM adaptive_transitions ORDER BY rowid")
    assert [x["decision_id"] for x in t] == [d[0]["decision_id"], d[1]["decision_id"]]
    assert [x["closed_by"] for x in t] == [d[1]["decision_id"], None]               # the last one is terminal
    assert [(x["terminal"], x["terminal_reason"]) for x in t] == [(0, None), (1, "session_closed")]
    assert (t[0]["result"], t[0]["executed_action"], t[0]["next_state_id"]) == ("applied", 5, d[1]["state_id"])
    c = json.loads(t[0]["components_json"])
    assert c["novelty"] > 0 and c["switch_cost"] == -0.25 and t[0]["reward"] == pytest.approx(sum(c.values()))
    assert t[0]["reward_version"] == "cdp-adaptive-reward-v2" and lab.pipe.agent.updates == 2
    assert store.load(table).updates == 2                                            # saved after the batch
    lab.pipe.close()
    assert [r["reason"] for r in lab.rows("SELECT reason FROM agent_checkpoints")] == ["shutdown"]


def test_a_rejected_request_is_an_executed_no_op_with_the_failure_penalty(tmp_path):
    ctl = FakeController(status="rejected")
    table = tmp_path / "adaptive" / "qtable.json"
    lab = Lab(tmp_path, mode="act-learn", agent=preferring_agent(5), controller=ctl, table_path=table)
    lab.send(lab.login(), lab.cmd("uname -a"))
    settle(lab.pipe, lab.conn, "action_results", 1)
    lab.send(lab.cmd("id"))
    t = lab.rows("SELECT * FROM adaptive_transitions")[0]
    assert (t["result"], t["executed_action"], json.loads(t["components_json"])["action_failure"]) == (
        "rejected", 0, -1.0)
    lab.pipe.close()


# ---- masking with the controller's policy (D-224) -------------------------------------------------------------------

def test_the_selection_stays_inside_the_controllers_published_mask(tmp_path):
    lab = Lab(tmp_path, mode="act-frozen", agent=preferring_agent(5), controller=FakeController(mask=[0, 3]))
    lab.send(lab.login(), lab.cmd("uname -a"))
    d = lab.decisions()[0]
    assert json.loads(d["permitted_json"]) == [0, 3] and d["selected_action"] == 0 and d["submitted"] == 0
    lab.pipe.close()


def test_the_switch_limit_and_an_unreadable_health_leave_only_no_op(tmp_path):
    ctl = FakeController(switch_limit={"min_commands_between_changes": 5, "min_seconds_between_changes": 0})
    lab = Lab(tmp_path, mode="act-frozen", agent=preferring_agent(5), controller=ctl)
    lab.send(lab.login(), lab.cmd("uname -a"))
    settle(lab.pipe, lab.conn, "action_results", 1)
    lab.send(lab.cmd("id"))
    d = lab.decisions()
    assert d[0]["selected_action"] == 5 and (json.loads(d[1]["permitted_json"]), d[1]["switch_allowed"]) == ([0], 0)
    lab.pipe.worker.health = None                                                   # health unreadable: fail closed
    lab.send(lab.login("s2"), lab.cmd("id", "s2"))
    assert json.loads(lab.decisions()[2]["permitted_json"]) == [0]
    lab.pipe.close()


# ---- the bounded worker queue (R-10) ---------------------------------------------------------------------------------

def test_ingestion_never_waits_for_the_controller_and_a_full_queue_is_queue_full(tmp_path):
    gate = threading.Event()
    ctl = FakeController(gate=gate)
    lab = Lab(tmp_path, mode="act-frozen", agent=preferring_agent(5), controller=ctl, queue_size=1)
    start = time.monotonic()
    for i in range(3):                                   # three sessions: one in flight, one queued, one refused
        lab.send(lab.login(f"q{i}"), lab.cmd("uname -a", f"q{i}"))
    assert time.monotonic() - start < 2.0                                          # the controller is still blocked
    full = lab.rows("SELECT session_id, status, result_code FROM action_results")
    assert full == [{"session_id": "q2", "status": "failed", "result_code": "queue_full"}]
    gate.set()
    settle(lab.pipe, lab.conn, "action_results", 3)
    assert sorted((r["session_id"], r["status"]) for r in lab.rows("SELECT * FROM action_results")) == [
        ("q0", "applied"), ("q1", "applied"), ("q2", "failed")]
    lab.pipe.close()


def test_shutdown_reports_queued_requests_as_never_submitted(tmp_path):
    gate = threading.Event()
    lab = Lab(tmp_path, mode="act-frozen", agent=preferring_agent(5), controller=FakeController(gate=gate))
    for i in range(2):
        lab.send(lab.login(f"q{i}"), lab.cmd("uname -a", f"q{i}"))
    time.sleep(0.1)                                      # q0 is in flight, q1 waits in the queue
    lab.pipe.worker._stop.set()
    gate.set()
    lab.pipe.close()
    codes = {r["session_id"]: r["result_code"] for r in lab.rows("SELECT * FROM action_results")}
    assert codes.get("q1") == "shutdown"


# ---- replay determinism ---------------------------------------------------------------------------------------------

def test_replaying_the_same_log_gives_the_same_decisions(tmp_path):
    def run(sub):
        lab = Lab(tmp_path / sub, mode="act-frozen", agent=AdaptiveAgent(), controller=FakeController())
        lab.send(lab.login(), lab.cmd("uname -a"), lab.login("s2"), lab.cmd("wget http://example.invalid/a", "s2"))
        settle(lab.pipe, lab.conn, "action_results", 2)
        lab.send(lab.cmd("cat /etc/shadow"), lab.cmd("chmod +x a", "s2"))
        lab.pipe.close()
        return [(d["session_id"], d["kind"], d["state_id"], d["permitted_json"], d["selected_action"])
                for d in lab.decisions()]
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    first, second = run("a"), run("b")
    assert first == second and len(first) == 4


# ---- baselines, configuration and table loading (D-276) ---------------------------------------------------------------

def test_rule_v2_and_the_static_and_random_baselines():
    s = lambda **f: encode({"stage": "RECON", "tempo": "UNKNOWN", "last_reaction": "NONE", "engaged": "NO",  # noqa
                            "profile_family": "BASELINE", "risk": "SAFE", **f})
    assert rule_v2(decode(s(stage="POST", risk="RISKY"))) == "PROFILE_F" and rule_v2(decode(s(stage="POST"))) is None
    assert rule_v2(decode(s(stage="PAYLOAD"))) == "PROFILE_B"
    assert rule_v2(decode(s(tempo="INTERACTIVE_LIKE"))) == "PROFILE_E" and rule_v2(decode(s())) == "PROFILE_D"
    assert BaselinePolicy("rule-v2").select(s(), ALL, explore=False)["action"] == 5
    assert BaselinePolicy("rule-v2").select(s(), [0, 3], explore=False)["action"] == 0     # target outside P(s)
    assert BaselinePolicy("static-a").select(s(), [0, 1, 3], explore=False)["action"] == 0  # A active: never in P(s)
    picks = {BaselinePolicy("random", 7).select(s(), [0, 4], explore=False)["action"] for _ in range(1)}
    assert picks <= {0, 4}
    with pytest.raises(AgentError):
        BaselinePolicy("random").update(0, 0, 0.0, None, None, True)
    with pytest.raises(ValueError):
        LivePipeline(None, router_factory=None, agent=AdaptiveAgent(), mode="act-learn",
                     controller=FakeController(), policy=BaselinePolicy("random"), policy_name="random")


def test_the_adaptive_configuration_and_its_hash(tmp_path):
    assert AC.load() == AC.AdaptiveConfig()
    f = tmp_path / "c.json"
    f.write_text(json.dumps(AC.AdaptiveConfig().to_dict()))
    assert AC.load(f).sha256() == AC.AdaptiveConfig().sha256()                      # explicit defaults, same hash
    f.write_text(json.dumps({"format": AC.FORMAT, "agent": {"epsilon_start": 0.0, "epsilon_floor": 0.0},
                             "checkpoint_every": 5}))
    c = AC.load(f)
    assert (c.agent.epsilon_start, c.checkpoint_every) == (0.0, 5) and c.sha256() != AC.AdaptiveConfig().sha256()
    for bad in ({"format": "x"}, {"format": AC.FORMAT, "extra": 1}, {"format": AC.FORMAT, "checkpoint_every": 0},
                {"format": AC.FORMAT, "reward": {"version": "v0"}}, {"format": AC.FORMAT, "agent": {"gamma": 2}}):
        f.write_text(json.dumps(bad))
        with pytest.raises(AC.ConfigError):
            AC.load(f)


def _svc(tmp_path, **env):
    from ai_core.service import ServiceSettings
    return ServiceSettings.from_env({"STATE_DIR": str(tmp_path / "state"), "CONTROLLER_URL": "http://c:9000", **env})


def test_open_agent_is_fail_safe(tmp_path):
    from ai_core.service import open_agent
    table = tmp_path / "state" / "adaptive" / "qtable.json"
    mode, _, agent, path, lock, errors = open_agent(_svc(tmp_path, ORCHESTRATOR_MODE="act-frozen"))
    assert (mode, path, table.exists()) == ("shadow", None, False) and "ADAPTIVE_QTABLE_SHA256" in errors[0]
    lock.close()
    mode, _, agent, path, lock, errors = open_agent(_svc(tmp_path))                 # shadow creates the empty table
    assert (mode, path, errors) == ("shadow", table, []) and store.load(table).updates == 0
    lock.close()
    sha = store.file_sha256(table)
    mode, _, _, path, lock, errors = open_agent(_svc(tmp_path, ORCHESTRATOR_MODE="act-frozen",
                                                     ADAPTIVE_QTABLE_SHA256=sha))
    assert (mode, path, errors) == ("act-frozen", table, [])
    with pytest.raises(store.StoreError):                                           # one writer per table
        store.WriterLock(table.parent)
    lock.close()
    mode, _, _, path, lock, errors = open_agent(_svc(tmp_path, ORCHESTRATOR_MODE="act-frozen",
                                                     ADAPTIVE_QTABLE_SHA256="0" * 64))
    assert (mode, path) == ("shadow", None) and "pinned" in errors[0]
    lock.close()
    table.write_text("{broken")
    mode, _, _, path, lock, errors = open_agent(_svc(tmp_path, ORCHESTRATOR_MODE="act-learn"))
    assert (mode, path) == ("shadow", None) and table.read_text() == "{broken"     # never overwritten
    lock.close()


def test_act_learn_checkpoints_at_start_and_shutdown_and_a_restart_resumes(tmp_path):
    from ai_core.config import Settings
    from ai_core.service import build
    log = tmp_path / "cowrie.json"
    log.touch()
    settings = Settings.from_env({"COWRIE_LOG_DIR": str(tmp_path), "DATABASE_DIR": str(tmp_path)})
    conn = connect(settings.database_path)
    init_schema(conn)
    svc = _svc(tmp_path, ORCHESTRATOR_MODE="act-learn", REPORTS_ENABLED="0")
    router = lambda: make_router(check_exc=MISSING)[0]                                # noqa: E731
    follower, pipe, _, _ = build(settings, svc, conn, router_factory=router, controller=FakeController())
    with open(log, "ab") as f:
        for e in (make_event(SID, "cowrie.login.success", ts="2026-11-22T10:00:00.000000Z"),
                  make_event(SID, input="uname -a", ts="2026-11-22T10:00:01.000000Z")):
            f.write(line(e))
    follower.replay()
    settle(pipe, conn, "action_results", 1)
    with open(log, "ab") as f:
        f.write(line(make_event(SID, input="id", ts="2026-11-22T10:00:02.000000Z")))
    follower.replay()
    assert pipe.agent.updates == 1
    pipe.close()
    rows = [dict(r) for r in conn.execute("SELECT * FROM agent_checkpoints ORDER BY checkpoint_id")]
    assert [r["reason"] for r in rows] == ["start", "shutdown"] and rows[1]["updates"] == 1
    _, pipe2, _, _ = build(settings, svc, conn, router_factory=router, controller=FakeController())
    last = [dict(r) for r in conn.execute("SELECT * FROM agent_checkpoints ORDER BY checkpoint_id")][-1]
    assert last["reason"] == "start" and last["payload_sha256"] == rows[1]["payload_sha256"]
    assert pipe2.agent.updates == 1 and pipe2.status["qtable_payload_sha256"] == rows[1]["payload_sha256"]
    pipe2.close()


# ---- latency fields (D-284) ----------------------------------------------------------------------------------------

def test_latency_fields_follow_the_profile_applied_event_and_the_next_command(tmp_path):
    lab = Lab(tmp_path, mode="act-frozen", agent=preferring_agent(5), controller=FakeController())
    lab.send(lab.login(), lab.cmd("uname -a"))
    settle(lab.pipe, lab.conn, "action_results", 1)
    did = lab.decisions()[0]["decision_id"]
    applied = make_event(SID, "cdp.deception.profile_applied", ts=lab.at(), profile="PROFILE_D", decision_id=did,
                         previous_profile="PROFILE_A", action_id=5)
    lab.send(applied, lab.cmd("ls /root"))
    d = lab.decisions()[0]
    assert d["committed_at"] <= d["decided_at"] and d["applied_at"] == "2026-11-22T10:00:09.000000Z"
    assert (d["effect_event_at"], d["first_command_at"]) == ("2026-11-22T10:00:03.000000Z",
                                                             "2026-11-22T10:00:04.000000Z")
    assert lab.pipe._awaiting == {SID: set()}
    lab.send(lab.close())
    assert lab.pipe._awaiting == {} and lab.pipe._uuid_of == {}                     # eviction at session end
    lab.pipe.close()


# ---- schema v3 migration (D-278) -------------------------------------------------------------------------------------

def test_the_v3_migration_backs_up_once_and_is_additive(tmp_path):
    path = tmp_path / "platform.sqlite3"
    conn = connect(path)
    conn.executescript(DB.DDL.split("-- Phase 15 v2")[0])                           # a schema-2 database
    conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', '2')")
    conn.execute("INSERT INTO session_finalization VALUES('s', 'x')")
    init_schema(conn)
    backups = sorted(tmp_path.glob("platform.sqlite3.bak-schema2-*"))
    assert len(backups) == 1 and oct(backups[0].stat().st_mode & 0o777) == "0o600"
    old = sqlite3.connect(backups[0])
    assert old.execute("SELECT value FROM meta").fetchone()[0] == "2"
    assert old.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='adaptive_decisions'").fetchone()[0] == 0
    old.close()
    assert conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(DB.SCHEMA_VERSION) == "4"   # Phase 17: reports gain a lifecycle (D-369)
    assert [tuple(r) for r in conn.execute("SELECT * FROM session_finalization")] == [("s", "x")]
    init_schema(conn)
    assert len(list(tmp_path.glob("platform.sqlite3.bak-*"))) == 1                  # idempotent: no second copy


# ---- AC15-2: the agent is the only live decision-maker ------------------------------------------------------------------

def _code(path):
    """The module's source without its docstrings (they name what was removed)."""
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and node.body and isinstance(
                node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
            node.body = node.body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def test_rb2_bound_actions_and_the_d174_gate_are_absent_from_the_live_path():
    live = [ROOT / "ai_core/orchestrator/pipeline.py", ROOT / "ai_core/service.py"]
    for p in live:
        text = _code(p)
        assert "orchestrator.policy" not in text and "LivePolicy" not in text and "BOUND_ACTIONS" not in text, p
        assert "first_usable" not in text and "rl_decisions" not in text, p
    assert "TransitionTracker" in live[0].read_text()
