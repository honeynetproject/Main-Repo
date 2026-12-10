"""Agent v2 live (Phase 11 v3, D-342): the live loop with the Monte-Carlo agent, its records, restart recovery
(Revision 3 §7.6, R1-R9), exclusion, halting, act-frozen, schema version 4 and the v2 configuration. [IMPL]

Each restart test runs the same recorded script twice, once without interruption and once with a crash (the process
state dropped without any shutdown step) or a restart at the point under test, and requires byte-identical tables and
identical ledger, step, transition and journal rows apart from wall-clock columns."""
import json
import random
import sqlite3
import threading

import pytest

from ai_core.adaptive import config_mc, journal_mc, store_mc
from ai_core.adaptive.agent_mc import AgentConfigMC
from ai_core.adaptive.config import ConfigError
from ai_core.adaptive.journal_mc import TableState
from ai_core.persistence import connect, init_schema
from ai_core.persistence import db as DB
from tests.conftest import make_event
from tests.phase11v3_helpers import CONFIG, SID, LabMC, applied_once, fingerprint, preferring_table
from tests.phase15v2_helpers import FakeController


def batches(lab, sid=SID):
    return [lambda: (lab.login(sid), lab.cmd("uname -a", sid)), lambda: (lab.cmd("id", sid),),
            lambda: (make_event(sid, "cowrie.client.size", ts=lab.at(), width=80, height=24),),   # no decision
            lambda: (lab.cmd("w", sid), lab.cmd("ps", sid)), lambda: (lab.cmd("ls", sid), lab.close(sid))]


def run(tmp_path, name, *, crash_at=None, hook_off=None, graceful_at=None, controller=FakeController, quiesce=5.0):
    d = tmp_path / name
    d.mkdir()
    lab = LabMC(d, controller=controller())
    for i, b in enumerate(batches(lab)):
        lab.append(*b())
        if i == hook_off:
            lab.follower.on_commit = None
        lab.follower.replay()
        lab.follower.on_commit = lab.pipe.process
        lab.quiesce(quiesce)
        if i in (crash_at, hook_off):
            lab.crash()
            lab.start(controller=controller())
        if i == graceful_at:
            lab.pipe.close()
            lab.start(controller=controller())
    return lab, fingerprint(lab)


# ---- records -----------------------------------------------------------------------------------------------------

def test_an_episode_is_applied_once_with_all_its_records(tmp_path):
    lab, fp = run(tmp_path, "a")
    (ep,) = fp["episodes"]
    assert ep["status"] == "applied" and ep["terminal_reason"] == "session_closed" and ep["steps"] == 3
    assert [s["seq"] for s in fp["steps"]] == [0, 1, 2] and [s["terminal"] for s in fp["steps"]] == [0, 0, 1]
    assert len(fp["transitions"]) == 3 and fp["transitions"][-1]["closed_by"] is None and fp["state_rows"] == []
    assert [j["status"] for j in fp["journal"]] == ["COMMITTED"] and applied_once(lab, ep["episode_id"])
    doc = json.loads(lab.table_path.read_text())
    assert doc["format"] == "cdp-adaptive-qtable-v2" and doc["journal_seq"] == 1 and doc["counters"]["updates"] == 3
    assert ep["episode_return"] == pytest.approx(sum(s["reward"] for s in fp["steps"]))
    assert [t["target"] for t in fp["transitions"]] == pytest.approx(
        [sum(s["reward"] for s in fp["steps"][k:]) for k in range(3)])


def test_open_sessions_keep_a_snapshot_and_steps_are_written_when_they_close(tmp_path):
    lab = LabMC(tmp_path, controller=FakeController())
    lab.send(lab.login(), lab.cmd("uname -a"))
    lab.send(lab.cmd("id"))
    (row,) = lab.rows("SELECT * FROM adaptive_session_state")
    snap = json.loads(row["snapshot_json"])
    assert snap["version"] == "cdp-adaptive-session-snapshot-v1" and len(snap["trajectory"]) == 1
    assert json.loads(row["versions_json"])["agent"] == "cdp-adaptive-agent-v2"
    assert len(lab.rows("SELECT * FROM adaptive_steps")) == 1 and lab.rows("SELECT * FROM adaptive_transitions") == []
    assert lab.pipe.table.agent.updates == 0                                    # nothing learned before the end


# ---- R1-R9 ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("k", [0, 1, 3])
def test_r1_crash_between_decisions(tmp_path, k):
    assert run(tmp_path, f"c{k}", crash_at=k)[1] == run(tmp_path, "base")[1]


def test_r2_crash_mid_window(tmp_path):
    assert run(tmp_path, "c", crash_at=2)[1] == run(tmp_path, "base")[1]       # batch 2 has no decision point


def test_r3_crash_after_a_decision_before_its_result(tmp_path):
    gate = threading.Event()                                                   # the controller never answers

    def ctl():
        return FakeController(gate=gate)
    base = run(tmp_path, "base", controller=ctl, quiesce=0.1)[1]
    lab, fp = run(tmp_path, "c", crash_at=0, controller=ctl, quiesce=0.1)
    gate.set()
    assert fp == base and fp["steps"][0]["result"] == "expired"


@pytest.mark.parametrize("k", [0, 1, 3, 4])
def test_r4_crash_after_a_commit_before_its_decision_step(tmp_path, k):
    assert run(tmp_path, f"h{k}", hook_off=k)[1] == run(tmp_path, "base")[1]


@pytest.mark.parametrize("k", [0, 3])
def test_r5_graceful_restart_during_a_session(tmp_path, k):
    assert run(tmp_path, f"g{k}", graceful_at=k)[1] == run(tmp_path, "base")[1]


def test_r6_duplicate_terminal_and_replayed_log_apply_nothing_twice(tmp_path):
    lab, fp = run(tmp_path, "a")
    lab.send(lab.close())                                                      # a second close event
    lab.crash()
    lab.start(controller=FakeController())
    lab.follower.replay()
    assert fingerprint(lab) == fp and lab.recovered["reconcile"] == {"order_a": 0, "order_b": 0}


def test_r7_two_interleaved_sessions_with_a_crash(tmp_path):
    def two(name, crash_at=None):
        d = tmp_path / name
        d.mkdir()
        lab = LabMC(d, controller=FakeController())
        a, b = batches(lab, "s-a"), batches(lab, "s-b")
        for i in range(5):
            lab.send(*a[i](), *b[i]())
            if i == crash_at:
                lab.crash()
                lab.start(controller=FakeController())
        return fingerprint(lab)
    base = two("base")
    assert [e["status"] for e in base["episodes"]] == ["applied", "applied"]
    for k in (0, 1, 3):
        assert two(f"c{k}", k) == base


def _crash_mid_session(tmp_path, name="t"):
    d = tmp_path / name
    d.mkdir()
    lab = LabMC(d, controller=FakeController())
    b = batches(lab)
    for i in range(3):
        lab.send(*b[i]())
    pre = lab.table_path.read_bytes()
    lab.crash()
    return lab, b, pre


@pytest.mark.parametrize("tamper,reason", [
    ("DELETE FROM adaptive_steps WHERE seq=0", "integrity_mismatch"),                         # a missing record
    ("UPDATE adaptive_steps SET reward = reward + 1", "integrity_mismatch"),                  # a changed record
    ("UPDATE adaptive_session_state SET snapshot_json = '{\"version\": 0}'", "crash_unrecoverable"),
    ("UPDATE adaptive_session_state SET snapshot_json = 'not json'", "crash_unrecoverable"),
])
def test_r8_a_missing_changed_or_unreadable_record_discards_the_trajectory(tmp_path, tamper, reason):
    lab, b, pre = _crash_mid_session(tmp_path)
    c = sqlite3.connect(lab.db)
    c.execute(tamper)
    c.commit()
    c.close()
    lab.start(controller=FakeController())
    assert lab.recovered["excluded"] == 1
    lab.send(*b[3]())
    lab.send(*b[4]())
    (ep,) = lab.rows("SELECT * FROM adaptive_episodes")
    assert (ep["status"], ep["reason"]) == ("discarded", reason) and lab.table_path.read_bytes() == pre
    assert lab.rows("SELECT * FROM adaptive_update_journal") == [] and lab.rows("SELECT * FROM adaptive_transitions") == []
    assert lab.rows("SELECT * FROM adaptive_session_state") == []


def test_r9_restart_under_another_mode_or_configuration(tmp_path):
    lab, b, pre = _crash_mid_session(tmp_path, "mode")
    lab.start(mode="shadow")
    assert lab.recovered["mode_changed"] == 1
    (ep,) = lab.rows("SELECT * FROM adaptive_episodes")
    assert (ep["status"], ep["reason"]) == ("discarded", "mode_changed") and lab.table_path.read_bytes() == pre
    lab, b, pre = _crash_mid_session(tmp_path, "config")
    lab.start(config=config_mc.AdaptiveConfigMC(agent=CONFIG.agent, checkpoint_every=7), controller=FakeController())
    assert lab.recovered["excluded"] == 1
    lab.send(*b[3]())
    lab.send(*b[4]())
    (ep,) = lab.rows("SELECT * FROM adaptive_episodes")
    assert (ep["status"], ep["reason"]) == ("discarded", "version_mismatch") and lab.table_path.read_bytes() == pre


def test_a_session_begun_in_another_mode_is_never_learned(tmp_path):
    lab = LabMC(tmp_path, mode="shadow")
    lab.send(lab.login(), lab.cmd("uname -a"))
    lab.crash()
    pre = lab.table_path.read_bytes()
    lab.start(controller=FakeController())
    lab.send(lab.cmd("id"))
    lab.send(lab.close())
    (ep,) = lab.rows("SELECT * FROM adaptive_episodes")
    assert (ep["status"], ep["reason"]) == ("discarded", "mode_changed") and lab.table_path.read_bytes() == pre
    assert [d["step_id"] for d in lab.rows("SELECT step_id FROM adaptive_decisions ORDER BY rowid")] == [
        f"{SID}#0", f"{SID}#1"]                                              # step IDs continue, never reused


def test_randomised_crash_campaign_three_interleaved_sessions(tmp_path):
    """30 seeded trials: random crash and unhooked-commit points across three interleaved sessions."""
    sids = ("s-1", "s-2", "s-3")

    def three(name, crashes=(), unhooked=()):
        d = tmp_path / name
        d.mkdir()
        lab = LabMC(d, controller=FakeController())
        bs = {s: batches(lab, s) for s in sids}
        for i in range(5):
            for j, s in enumerate(sids):
                step = i * 3 + j
                lab.append(*bs[s][i]())
                if step in unhooked:
                    lab.follower.on_commit = None
                lab.follower.replay()
                lab.follower.on_commit = lab.pipe.process
                lab.quiesce()
                if step in crashes or step in unhooked:
                    lab.crash()
                    lab.start(controller=FakeController())
        return fingerprint(lab)
    base = three("base")
    assert len(base["episodes"]) == 3 and all(e["status"] == "applied" for e in base["episodes"])
    rng = random.Random("cdp-mc-v2-campaign")
    for t in range(30):
        points = rng.sample(range(15), rng.randint(1, 3))
        cut = rng.randint(0, len(points))
        assert three(f"t{t}", crashes=points[:cut], unhooked=points[cut:]) == base, (t, points, cut)


# ---- halting, frozen, schema, configuration ----------------------------------------------------------------------

def test_a_journal_write_failure_halts_learning_and_recovery_finishes_the_update(tmp_path, monkeypatch):
    lab = LabMC(tmp_path, controller=FakeController())
    b = batches(lab)
    for i in range(4):
        lab.send(*b[i]())

    def disk_full(*a, **k):
        raise OSError("no space left")
    monkeypatch.setattr(journal_mc, "apply_and_save", disk_full)
    lab.send(*b[4]())
    assert lab.pipe.halted.startswith("journal_write_failed") and lab.pipe.tracker.learn is False
    (row,) = lab.rows("SELECT status FROM adaptive_update_journal")
    assert row["status"] == "PREPARED" and lab.rows("SELECT * FROM adaptive_episodes") == []
    lab.send(lab.login("s2"), lab.cmd("uname -a", "s2"))
    assert lab.pipe.counters.get("submit_skipped_halted", 0) == 1             # no submission while halted
    monkeypatch.undo()
    lab.crash()
    lab.start(controller=FakeController())
    assert lab.recovered["reconcile"] == {"order_a": 0, "order_b": 1}
    (ep,) = lab.rows("SELECT * FROM adaptive_episodes WHERE session_id=?", SID)
    assert ep["status"] == "applied" and applied_once(lab, ep["episode_id"])


def test_act_frozen_v2_submits_never_learns_and_names_its_table(tmp_path):
    ctl = FakeController()
    lab = LabMC(tmp_path, mode="act-frozen", controller=ctl)
    pre = lab.table_path.read_bytes()
    for f in batches(lab):
        lab.send(*f())
    assert ctl.submitted and lab.table_path.read_bytes() == pre
    assert lab.rows("SELECT * FROM adaptive_episodes") == [] and lab.rows("SELECT * FROM adaptive_steps") == []
    sha = store_mc.file_sha256(lab.table_path)
    assert {d["qtable_sha256"] for d in lab.rows("SELECT qtable_sha256 FROM adaptive_decisions")} == {sha}
    assert lab.pipe.status["versions"]["agent"] == "cdp-adaptive-agent-v2"


def test_checkpoints_carry_the_exactly_once_fields(tmp_path):
    lab, fp = run(tmp_path, "a")
    path = lab.pipe.save_checkpoint("test")
    agent, applied, seq = store_mc.load(path)
    assert applied == [fp["episodes"][0]["episode_id"]] and seq == 1 and agent.updates == 3
    (row,) = lab.rows("SELECT * FROM agent_checkpoints WHERE reason='test'")
    assert row["payload_sha256"] == lab.pipe.table.payload_sha256()


def test_the_v4_migration_backs_up_once_and_is_additive(tmp_path):
    path = tmp_path / "platform.sqlite3"
    conn = connect(path)
    conn.executescript(DB.DDL.split("-- Agent v2, Phase 11 v3")[0])            # a schema-3 database
    conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', '3')")
    conn.execute("INSERT INTO session_finalization VALUES('s', 'x')")
    init_schema(conn)
    backups = sorted(tmp_path.glob("platform.sqlite3.bak-schema3-*"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert old.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='adaptive_update_journal'").fetchone()[0] == 0
    old.close()
    assert conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(DB.SCHEMA_VERSION)
    assert [tuple(r) for r in conn.execute("SELECT * FROM session_finalization")] == [("s", "x")]
    for t in ("adaptive_steps", "adaptive_episodes", "adaptive_session_state", "adaptive_update_journal",
              "adaptive_rollbacks"):
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name=?", (t,)).fetchone()[0] == 1
    init_schema(conn)
    assert len(list(tmp_path.glob("platform.sqlite3.bak-*"))) == 1


def test_v2_configuration(tmp_path):
    c = config_mc.load()
    assert c.to_dict()["format"] == "cdp-adaptive-config-v2" and "gamma" not in c.to_dict()["agent"]
    assert c.agent.alpha_power == 0.9 and c.agent.epsilon_start == 0.2 and c.sha256() != CONFIG.sha256()
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"format": "cdp-adaptive-config-v2", "agent": {"seed": 1}}))
    assert config_mc.load(p).agent == AgentConfigMC(seed=1)
    for bad in ({"format": "cdp-adaptive-config-v1"}, {"format": "cdp-adaptive-config-v2", "agent": {"gamma": 0.9}},
                {"format": "cdp-adaptive-config-v2", "extra": 1}):
        p.write_text(json.dumps(bad))
        with pytest.raises(ConfigError):
            config_mc.load(p)


# ---- journal reconciliation on its own -----------------------------------------------------------------------------

def _journal_lab(tmp_path):
    conn = connect(tmp_path / "db.sqlite3")
    init_schema(conn)
    ts = TableState(preferring_table(5), tmp_path / "q.json")
    ts.save()
    return conn, ts


def _prepare(conn, ts, sid="s"):
    plan = ts.agent.plan_episode([(1, 0, 1.0), (2, 5, 0.5)])
    led = {"episode_id": ("e" + sid * 63)[:64], "session_id": sid, "trajectory_sha256": "t" * 64,
           "status": "applied", "reason": None, "terminal_reason": "session_closed", "steps": 2, "return": 1.5,
           "contained": False, "late_applied": 0, "failed_attempts": 0}
    seq = journal_mc.prepare(conn, ts, led["episode_id"], sid, "t" * 64, plan, {"ledger": led})
    return seq, led["episode_id"], plan


def test_reconcile_orders_a_b_and_conflicts(tmp_path):
    conn, ts = _journal_lab(tmp_path)
    seq, eid, plan = _prepare(conn, ts)                                        # order B: nothing applied yet
    assert journal_mc.reconcile(conn, ts) == {"order_a": 0, "order_b": 1}
    assert eid in ts.applied and ts.journal_seq == seq and ts.agent.updates == 2
    assert conn.execute("SELECT status FROM adaptive_update_journal").fetchone()[0] == "COMMITTED"
    seq2, eid2, plan2 = _prepare(conn, ts, "u")                                # order A: table saved, T2 missing
    journal_mc.apply_and_save(ts, eid2, seq2, journal_mc.deltas_of(plan2))
    assert journal_mc.reconcile(conn, ts) == {"order_a": 1, "order_b": 0}
    _prepare(conn, ts, "w")
    ts.agent.q[3] = [9.0] * 9                                                 # table matches neither state
    with pytest.raises(journal_mc.JournalConflict):
        journal_mc.reconcile(conn, ts)
    assert conn.execute("SELECT COUNT(*) FROM adaptive_update_journal WHERE status='CONFLICT'").fetchone()[0] == 1


def test_reconcile_refuses_a_committed_episode_missing_from_the_table(tmp_path):
    conn, ts = _journal_lab(tmp_path)
    pre = ts.document()
    _prepare(conn, ts)
    journal_mc.reconcile(conn, ts)
    old, applied, seq = store_mc.from_document(pre)                           # an older table, no rollback record
    with pytest.raises(journal_mc.JournalConflict):
        journal_mc.reconcile(conn, TableState(old, ts.path, applied, seq))
