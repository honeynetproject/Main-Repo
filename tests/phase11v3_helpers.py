"""Shared helpers for the agent-v2 live tests (Phase 11 v3, D-342): a lab of a temp Cowrie log, the platform database,
an agent-v2 table and ``LivePipelineMC``, which can be crashed (dropped without shutdown) and restarted on the same
files, and a fingerprint of everything an exactly-once update must reproduce."""
import hashlib
import itertools
import json
import time

from ai_core.adaptive.actions import N_ACTIONS
from ai_core.adaptive.agent_mc import AdaptiveAgentMC, AgentConfigMC
from ai_core.adaptive.config_mc import AdaptiveConfigMC
from ai_core.adaptive.journal_mc import TableState
from ai_core.adaptive.state import N_STATES
from ai_core.normalizer.follower import LogFollower
from ai_core.orchestrator.pipeline_mc import LivePipelineMC
from ai_core.persistence import connect, init_schema
from tests.classifier_fakes import MISSING, make_router
from tests.conftest import line, make_event

SID = "aa11bb22cc33"
GREEDY = AgentConfigMC(epsilon_start=0.0, epsilon_floor=0.0)
CONFIG = AdaptiveConfigMC(agent=GREEDY)
WALL_CLOCK = {"created_at", "committed_at", "updated_at", "decided_at", "committed_at", "applied_at", "recorded_at"}


def preferring_table(action: int, config: AgentConfigMC = GREEDY) -> AdaptiveAgentMC:
    row = [1.0 if a == action else 0.5 if a == 0 else 0.0 for a in range(N_ACTIONS)]
    return AdaptiveAgentMC(config, q={s: list(row) for s in range(N_STATES)},
                           n={s: [0] * N_ACTIONS for s in range(N_STATES)})


class LabMC:
    def __init__(self, tmp_path, mode="act-learn", agent=None, controller=None, config=CONFIG, start=True, **kw):
        self.tmp, self.log = tmp_path, tmp_path / "cowrie.json"
        self.log.touch()
        self.db, self.table_path = tmp_path / "platform.sqlite3", tmp_path / "adaptive" / "qtable.json"
        self.config, self.controller, self.kw = config, controller, kw
        if not self.table_path.is_file():
            TableState(agent or preferring_table(5), self.table_path).save()
        self.n = sum(1 for _ in open(self.log, "rb"))       # timestamps continue across processes (one event a line)
        self.pipe = None
        if start:
            self.start(mode)

    def start(self, mode="act-learn", config=None, controller="same"):
        self.conn = connect(self.db)
        init_schema(self.conn)
        if controller != "same":
            self.controller = controller
        table = TableState.load(self.table_path)
        done = self.conn.execute("SELECT COUNT(*) FROM adaptive_decisions").fetchone()[0]
        ids = itertools.count(done)
        self.pipe = LivePipelineMC(self.conn, router_factory=lambda: make_router(check_exc=MISSING)[0], table=table,
                                   mode=mode, controller=self.controller, config=config or self.config,
                                   id_factory=lambda: f"d{next(ids):05d}", **self.kw)
        self.recovered = self.pipe.recover()
        self.follower = LogFollower(self.conn, self.log, on_commit=self.pipe.process)
        return self.pipe

    def crash(self):
        """Drop the process state without any shutdown step (the worker thread is stopped so it cannot answer)."""
        if self.pipe.worker is not None:
            self.pipe.worker._stop.set()
        self.pipe, self.follower = None, None
        self.conn.close()

    def append(self, *events):
        with open(self.log, "ab") as f:
            for e in events:
                f.write(line(e))

    def send(self, *events, hook=True):
        self.append(*events)
        if not hook:
            self.follower.on_commit = None
        self.follower.replay()
        self.follower.on_commit = self.pipe.process
        self.quiesce()

    def quiesce(self, timeout=5.0):
        deadline = time.monotonic() + timeout
        while self.pipe._inflight and time.monotonic() < deadline:
            self.pipe.tick()
            time.sleep(0.01)
        self.pipe.tick()

    def at(self):
        self.n += 1
        return f"2026-11-27T10:{self.n // 60:02d}:{self.n % 60:02d}.000000Z"

    def login(self, sid=SID):
        return make_event(sid, "cowrie.login.success", ts=self.at(), username="root")

    def cmd(self, text, sid=SID):
        return make_event(sid, input=text, ts=self.at())

    def close(self, sid=SID):
        return make_event(sid, "cowrie.session.closed", ts=self.at(), duration_ms=1000)

    def rows(self, sql, *args):
        return [dict(r) for r in self.conn.execute(sql, args)]


def fingerprint(lab) -> dict:
    def table(name, order):
        return [{k: v for k, v in r.items() if k not in WALL_CLOCK} for r in lab.rows(f"SELECT * FROM {name} ORDER BY {order}")]
    return {"table_sha256": hashlib.sha256(lab.table_path.read_bytes()).hexdigest(),
            "episodes": table("adaptive_episodes", "session_id"), "steps": table("adaptive_steps", "session_id, seq"),
            "transitions": table("adaptive_transitions", "session_id, decision_id"),
            "journal": table("adaptive_update_journal", "journal_seq"),
            "state_rows": lab.rows("SELECT session_id FROM adaptive_session_state ORDER BY session_id")}


def applied_once(lab, episode_id) -> bool:
    doc = json.loads(lab.table_path.read_text())
    return (doc["applied_episodes"].count(episode_id) == 1
            and len(lab.rows("SELECT 1 FROM adaptive_update_journal WHERE episode_id=? AND status='COMMITTED'",
                             episode_id)) == 1
            and len(lab.rows("SELECT 1 FROM adaptive_episodes WHERE episode_id=? AND status='applied'", episode_id)) == 1)
