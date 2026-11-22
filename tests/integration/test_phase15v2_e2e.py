"""Phase 15 v2 end to end, in process (spec §6). [IMPL]

An attacker script -> a fake Cowrie whose outputs depend on the profile a fake extension holds for the session ->
Phase 7 ingestion -> the live adaptive loop in act-learn -> controller service v2 over HTTP -> CowrieHttpAdapter ->
the fake extension. The profile the agent selects changes what the session's next commands produce (``cdp.deception.*``
events), the outcome reward sees it, the Q-table learns from it, the chain event -> decision -> transition -> action
result resolves without a gap, and a restart resumes from the shutdown checkpoint. Nothing here is evidence about the
real Cowrie: that is OT-09 (extension) and OT-11 (this loop in the lab).
"""
import json
import urllib.request

import pytest

from ai_core.adaptive import store
from ai_core.adaptive.config import FORMAT, load as load_config
from ai_core.api.server import ApiContext, make_server
from ai_core.config import Settings
from ai_core.persistence import connect, init_schema
from ai_core.service import ServiceSettings, build
from controller.session_status import HttpSessionStatus
from tests.classifier_fakes import MISSING, make_router
from tests.conftest import line, make_event
from tests.controller_fakes import FAKE_TOKEN, FakeExtensionServer
from tests.phase15v2_helpers import preferring_agent, serve, settle, v2_controller

SID = "e2e0e2e0e2e0"
ALL_PROFILES = ["SAFE_BASELINE", "PROFILE_A", "PROFILE_B", "PROFILE_C", "PROFILE_D", "PROFILE_E", "PROFILE_F",
                "PROFILE_G"]
DECOY = "cat /root/.aws/credentials"


class FakeCowrie:
    """Cowrie-like JSONL for one session. Each command's extra events depend on the profile the fake extension holds
    for the session at that moment: PROFILE_D answers the decoy file (``decoy_access``), PROFILE_B simulates downloads,
    any other profile answers network tools as offline. An apply is reported as ``profile_applied`` (with its decision
    ID) before the next command, as the extension queues it (DECEPTION_ACTIONS.md §5)."""

    def __init__(self, log, ext, sid):
        self.log, self.ext, self.sid, self.s, self.reported = log, ext, sid, 0, 0

    def _ts(self):
        self.s += 1
        return f"2026-11-22T11:00:{self.s:02d}.000000Z"

    def _ev(self, eventid, **kw):
        return make_event(self.sid, eventid, ts=self._ts(), **kw)

    def write(self, events):
        with open(self.log, "ab") as f:
            for e in events:
                f.write(line(e))

    def login(self, *commands):
        self.ext.live.add(self.sid)
        self.ext.commands[self.sid] = 0
        self.write([self._ev("cowrie.session.connect"), self._ev("cowrie.login.success", username="root")])
        for c in commands:
            self.run(c)

    def run(self, command):
        evs, profile = [], self.ext.entries.get(self.sid, "PROFILE_A")
        applies = [json.loads(b) for (m, p, b) in self.ext.requests if m == "POST" and f"/{self.sid}/actions" in p]
        for a in applies[self.reported:]:
            evs.append(self._ev("cdp.deception.profile_applied", profile=a["profile"], decision_id=a["decision_id"],
                                previous_profile="PROFILE_A", action_id=None))
        self.reported = len(applies)
        evs.append(self._ev("cowrie.command.input", input=command))
        self.ext.commands[self.sid] += 1
        if profile == "PROFILE_D" and command == DECOY:
            evs.append(self._ev("cdp.deception.decoy_access", profile=profile, decoy_id="aws-credentials",
                                path="/root/.aws/credentials", operation="read"))
        elif command.startswith("wget") and profile == "PROFILE_B":
            evs.append(self._ev("cdp.deception.download_simulated", profile=profile, tool="wget",
                                url=command.split()[1], host="example.invalid", path="/x.sh", size=1024))
        elif command.startswith("wget"):
            evs.append(self._ev("cdp.deception.net_blocked", profile=profile, tool="wget", mode="offline",
                                host="example.invalid"))
        self.write(evs)

    def close(self):
        self.write([self._ev("cowrie.session.closed", duration_ms=30000)])


@pytest.fixture
def stack(tmp_path):
    ext = FakeExtensionServer().start()
    ext.supported = list(ALL_PROFILES)
    db = tmp_path / "db" / "platform.sqlite3"
    db.parent.mkdir()
    conn = connect(db)
    init_schema(conn)
    api_ctx = ApiContext(db)
    api = make_server(api_ctx, "127.0.0.1", 0)
    api_url = serve(api)
    ctrl, svc, csrv, ctrl_url = v2_controller(ext.base_url, FAKE_TOKEN, HttpSessionStatus(api_url),
                                              tmp_path / "controller.sqlite3")
    cfg = tmp_path / "adaptive_config.json"
    cfg.write_text(json.dumps({"format": FORMAT, "agent": {"epsilon_start": 0.0, "epsilon_floor": 0.0}}))
    table = tmp_path / "state" / "adaptive" / "qtable.json"
    store.save(preferring_agent(5, load_config(cfg).agent), table)        # a warm table that prefers PROFILE_D
    env = {"ORCHESTRATOR_MODE": "act-learn", "CONTROLLER_URL": ctrl_url, "STATE_DIR": str(tmp_path / "state"),
           "ADAPTIVE_CONFIG": str(cfg), "REPORTS_ENABLED": "0"}
    settings = Settings.from_env({"COWRIE_LOG_DIR": str(tmp_path), "DATABASE_DIR": str(db.parent)})
    (tmp_path / "cowrie.json").touch()
    pipelines = []

    def start():
        follower, pipeline, _, ctx = build(settings, ServiceSettings.from_env(env), conn,
                                           router_factory=lambda: make_router(check_exc=MISSING)[0])
        api_ctx.status_provider = ctx.status_provider
        pipelines.append(pipeline)
        return follower, pipeline
    yield {"ext": ext, "conn": conn, "api_url": api_url, "ctrl_url": ctrl_url, "table": table, "start": start,
           "cowrie": FakeCowrie(tmp_path / "cowrie.json", ext, SID)}
    for p in pipelines:
        p.close()
    csrv.shutdown(); api.shutdown(); svc.stop(); ext.stop(); conn.close()


def get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read())


def test_the_agent_changes_the_session_and_learns_from_the_reaction(stack):
    conn, cowrie, ext = stack["conn"], stack["cowrie"], stack["ext"]
    follower, pipe = stack["start"]()
    assert pipe.mode == "act-learn" and pipe.status["epsilon"] == 0.0
    start_sha = store.file_sha256(stack["table"])

    cowrie.login(DECOY)                                  # the decoy command runs under stock Cowrie (PROFILE_A)
    follower.replay()
    settle(pipe, conn, "action_results", 1)
    assert ext.entries[SID] == "PROFILE_D"               # the opening decision applied PROFILE_D to this session
    cowrie.run(DECOY)                                    # the same command, now under PROFILE_D
    follower.replay()
    cowrie.close()
    follower.replay()

    kinds = [r[0] for r in conn.execute("SELECT source_event_type FROM events WHERE session_id=? ORDER BY timestamp_us",
                                        (SID,))]
    decoy_at = kinds.index("cdp.deception.decoy_access")
    assert kinds.count("cdp.deception.decoy_access") == 1 and kinds.index("cdp.deception.profile_applied") < decoy_at
    assert kinds[:decoy_at].count("cowrie.command.input") == 2         # the first DECOY (under A) produced nothing

    d = [dict(r) for r in conn.execute("SELECT * FROM adaptive_decisions ORDER BY rowid")]
    t = [dict(r) for r in conn.execute("SELECT * FROM adaptive_transitions ORDER BY rowid")]
    assert [(x["kind"], x["selected_action"], x["submitted"]) for x in d] == [("opening", 5, 1), ("command", 0, 0)]
    assert json.loads(d[1]["features_json"])["engaged"] == "YES"       # the reaction is in the next state
    assert [(x["executed_action"], x["terminal"], x["terminal_reason"]) for x in t] == [
        (5, 0, None), (0, 1, "session_closed")]
    comps = json.loads(t[0]["components_json"])
    assert comps["engagement"] == 2.0 and comps["switch_cost"] == -0.25          # the reward saw the decoy access
    assert t[0]["new_q"] != t[0]["old_q"] and pipe.agent.updates == 2
    assert store.file_sha256(stack["table"]) != start_sha                         # saved after the batch

    # latency fields (D-284) and traceability: event -> decision -> transition -> action result (L15-5 in process)
    assert d[0]["applied_at"] and d[0]["effect_event_at"] and d[0]["first_command_at"] > d[0]["effect_event_at"]
    applied = conn.execute("SELECT raw_event FROM events WHERE source_event_type='cdp.deception.profile_applied'")
    assert json.loads(applied.fetchone()[0])["decision_id"] == d[0]["decision_id"] == t[0]["decision_id"]
    assert conn.execute("SELECT status FROM action_results WHERE decision_id=?", (d[0]["decision_id"],)).fetchone()[0] \
        == "applied" == get(f"{stack['ctrl_url']}/api/v1/actions/{d[0]['decision_id']}")["status"]

    learning = get(f"{stack['api_url']}/api/v1/agent/learning")
    assert learning["episodes"][0]["session_id"] == SID and learning["episodes"][0]["ended"] == 1
    assert get(f"{stack['api_url']}/api/v1/agent/status")["updates"] == 2

    # shutdown checkpoint, then a restart resumes from it
    pipe.close()
    shutdown = dict(conn.execute("SELECT * FROM agent_checkpoints WHERE reason='shutdown'").fetchone())
    _, pipe2 = stack["start"]()
    assert pipe2.agent.updates == 2 and pipe2.status["qtable_payload_sha256"] == shutdown["payload_sha256"]
    assert pipe2.loaded_sha256 == store.file_sha256(stack["table"])
