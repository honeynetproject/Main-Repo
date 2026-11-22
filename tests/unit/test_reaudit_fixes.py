"""Re-audit fixes R-02 to R-07 (audit/CDP_Project_ReAudit_Report_2026-11-19.pdf; DECISIONS D-186 to D-191).

Each test reproduces the re-audit's probe or end-to-end check and asserts the fixed behaviour. Standard library only;
runs in both venvs. Containers, the real Cowrie and the Kali lab are owner-run (docs/RUNBOOK.md)."""
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ai_core.api.server import ApiContext, make_server
from ai_core.normalizer.follower import LogFollower
from ai_core.persistence import connect, init_schema
from ai_core.persistence.redact import redact_event
from ai_core.rl.controller_port import ActionRequest
from controller import RLController, StaticSessionStatus
from controller.core import CODE_SESSION_CONTAINED, STATUS_REJECTED
from controller.session_status import SESSION_CONTAINED, HttpSessionStatus, SessionStatusError
from safety_guard.config import GuardConfig
from safety_guard.engine import MODE_HISTORICAL, GuardEngine
from safety_guard.store import GuardStore
from tests.conftest import line, make_event
from tests.controller_fakes import FakeCowrieAdapter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpcontrol_core as ext_core  # noqa: E402

CFG = GuardConfig.load(ROOT / "deploy/safety/guard_triggers.json")


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def write_log(path, events):
    path.write_bytes(b"".join(line(e) for e in events))


@pytest.fixture
def platform(tmp_path):
    """A platform database fed from a log, plus a read API over it (and optionally a guard store)."""
    made = []

    def _make(events, *, guard_records=(), **ctx_kw):
        d = tmp_path / f"p{len(made)}"
        d.mkdir()
        write_log(d / "cowrie.json", events)
        conn = connect(d / "db.sqlite3")
        init_schema(conn)
        LogFollower(conn, d / "cowrie.json").replay()
        guard_db = None
        if guard_records:
            store = GuardStore(d / "guard.sqlite3")
            for r in guard_records:
                store.record(r)
            guard_db = d / "guard.sqlite3"
        ctx = ApiContext(d / "db.sqlite3", guard_db_path=guard_db, **ctx_kw)
        srv = make_server(ctx, "127.0.0.1", 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        made.append((srv, conn))
        return f"http://127.0.0.1:{srv.server_address[1]}", ctx, conn
    yield _make
    for srv, conn in made:
        srv.shutdown()
        conn.close()


def guard_record(sid, mode="enforce"):
    return {"request_id": str(uuid.uuid4()), "session_id": sid, "source_ip": "10.77.10.20", "trigger_id": "T-PF",
            "origin": "rule", "mode": mode, "block_status": "verified" if mode == "enforce" else "skipped",
            "disconnect_status": "verified" if mode == "enforce" else "skipped", "verified": mode == "enforce",
            "evidence_event_uids": [], "detail": {}, "created_at": "2026-11-19T10:00:00Z",
            "completed_at": "2026-11-19T10:00:01Z"}


def request(action_id=1, sid="s1"):
    did = str(uuid.uuid4())
    return ActionRequest(decision_id=did, idempotency_key="cdp-test-" + did, session_id=sid, state_id=0,
                         action_id=action_id, requested_at=datetime.now(timezone.utc).isoformat())


# ---- R-02 (D-186): the controller's status check works for sessions of any size ------------------------------

def test_r02_status_of_a_long_session_is_read_from_the_small_status_route(platform):
    long_cmds = [make_event("big", input="echo " + "Q" * 900 + f" > /tmp/f{i}", ts=f"2026-11-19T10:00:{i % 60:02d}.0Z")
                 for i in range(80)]
    base, _, _ = platform([make_event("big", "cowrie.session.connect")] + long_cmds)
    detail = urllib.request.urlopen(base + "/api/v1/sessions/big", timeout=5).read()
    assert len(detail) > 65536                                          # the re-audit's probe N2 size class
    status = json.loads(urllib.request.urlopen(base + "/api/v1/sessions/big/status", timeout=5).read())
    assert status["store_status"] == "active" and status["contained"] is False
    assert HttpSessionStatus(base).status("big") == "active"            # was SessionStatusError (JSONDecodeError)
    assert HttpSessionStatus(base).status("nope") is None


def test_r02_an_oversized_status_reply_is_an_explicit_error_never_a_truncated_parse():
    from http.server import BaseHTTPRequestHandler

    class Big(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = json.dumps({"store_status": "active", "pad": "x" * 70000}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Big)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(SessionStatusError, match="too large"):
            HttpSessionStatus(f"http://127.0.0.1:{srv.server_address[1]}").status("s1")
    finally:
        srv.shutdown()


# ---- R-06 (D-187): contained sessions are reported, rejected and skipped ---------------------------------------

def test_r06_an_enforce_containment_is_reported_as_contained_and_detect_is_not(platform):
    evs = [make_event("s1", "cowrie.session.connect"), make_event("s2", "cowrie.session.connect")]
    base, ctx, _ = platform(evs, guard_records=[guard_record("s1"), guard_record("s2", mode="detect")])
    assert HttpSessionStatus(base).status("s1") == SESSION_CONTAINED
    assert HttpSessionStatus(base).status("s2") == "active"
    assert ctx.containment_of("s1")["mode"] == "enforce" and ctx.containment_of("zz") is None


def test_r06_the_controller_rejects_every_action_for_a_contained_session():
    adapter = FakeCowrieAdapter()
    ctl = RLController(adapter, session_status=StaticSessionStatus({"s1": SESSION_CONTAINED}))
    for action in (0, 1, 8):
        res = ctl.submit(request(action))
        assert (res.status, res.result_code) == (STATUS_REJECTED, CODE_SESSION_CONTAINED)
    assert adapter.calls == []


def test_r06_the_live_pipeline_makes_no_decision_for_a_contained_session(tmp_path):
    """Phase 15 v2 (D-275): the adaptive loop's decisions; containment ends the episode (terminal)."""
    from tests.classifier_fakes import MISSING, make_router
    from ai_core.adaptive.agent import AdaptiveAgent
    from ai_core.orchestrator.checkpoint import CheckpointPolicy
    from ai_core.orchestrator.pipeline import LivePipeline
    conn = connect(tmp_path / "db.sqlite3")
    init_schema(conn)
    contained = {"c1": {"mode": "enforce"}, "d1": {"mode": "detect"}}
    pipe = LivePipeline(conn, router_factory=lambda: make_router(check_exc=MISSING)[0], agent=AdaptiveAgent(),
                        checkpoint=CheckpointPolicy(1), containment_lookup=contained.get)
    evs = []
    for sid in ("c1", "d1", "n1"):
        evs += [make_event(sid, "cowrie.session.connect"), make_event(sid, "cowrie.login.success"),
                make_event(sid, input="uname -a")]                                   # rule R-DIS-001
    write_log(tmp_path / "cowrie.json", evs)
    LogFollower(conn, tmp_path / "cowrie.json", on_commit=pipe.process).replay()
    decided = {r[0] for r in conn.execute("SELECT session_id FROM adaptive_decisions")}
    assert decided == {"d1", "n1"} and pipe.counters["episodes_ended_contained"] == 1


# ---- R-03 (D-188): passwords never leave through Cowrie's login message ---------------------------------------

@pytest.mark.parametrize("user,password,status", [("root", "Sup3rS3cret!", "succeeded"), ("ad/min", "a/b] c", "failed"),
                                                  ("root", "x", "failed")])
def test_r03_login_messages_are_redacted(user, password, status):
    ev = {"eventid": f"cowrie.login.{'success' if status == 'succeeded' else 'failed'}", "username": user,
          "password": password, "message": f"login attempt [{user}/{password}] {status}"}
    out = redact_event(ev)
    assert out["password"] == "REDACTED"
    assert out["message"] == f"login attempt [{user}/REDACTED] {status}"


def test_r03_an_unexpected_message_format_still_loses_the_password():
    out = redact_event({"eventid": "cowrie.login.failed", "username": "root", "password": "hunter22",
                        "message": "auth: hunter22 rejected"})
    assert "hunter22" not in json.dumps(out)


def test_r03_non_login_events_are_unchanged():
    ev = {"eventid": "cowrie.command.input", "input": "ls", "message": "CMD: ls"}
    assert redact_event(ev) == ev


def test_r03_the_events_api_never_returns_the_password(platform):
    secret = "Sup3rS3cret!"
    base, _, _ = platform([make_event("s1", "cowrie.session.connect"),
                           make_event("s1", "cowrie.login.success", username="root", password=secret,
                                      message=f"login attempt [root/{secret}] succeeded")])
    body = urllib.request.urlopen(base + "/api/v1/sessions/s1/events", timeout=5).read().decode()
    assert secret not in body and "login attempt [root/REDACTED] succeeded" in body


# ---- R-04 (D-189): a session that never ran a command can still be found and closed ---------------------------

class _Transport:
    def __init__(self, sid, open_=True):
        self.transportId, self.transport, self.closed = sid, object() if open_ else None, 0


class _Reader:
    def __init__(self, proto):
        self.protocol = proto


class _Wrapper:
    def __init__(self, inner):
        self.wrappedProtocol = inner


def test_r04_finder_locates_the_ssh_transport_by_session_id():
    t, other = _Transport("abc123def456"), _Transport("000000000000")
    readers = [object(), _Reader(other), _Reader(_Wrapper(t))]
    assert ext_core.find_transport_by_id(lambda: readers, "abc123def456") is t
    assert ext_core.find_transport_by_id(lambda: readers, "ffffffffffff") is None
    assert ext_core.find_transport_by_id(lambda: [_Reader(_Transport("abc", open_=False))], "abc") is None
    assert ext_core.find_transport_by_id(lambda: 1 / 0, "abc") is None          # no IReactorFDSet: no lookup
    assert ext_core.find_transport_by_id(lambda: readers, "bad id!") is None


def test_r04_registry_alone_knows_only_sessions_that_ran_a_command():
    reg = ext_core.Registry(instance_id="x", clock=time.monotonic)
    reg.session_connected("pf0000000001")                 # ssh -N -L: connected, no shell, no command
    assert reg.transport_of("pf0000000001") is None       # the gap the finder closes (trial tests cover the route)


# ---- R-05 (D-190): old log data never triggers enforcement ---------------------------------------------------

class _Exe:
    def __init__(self):
        self.calls = []

    def call(self, op, **k):
        self.calls.append((op, k.get("ip")))
        return {"ok": True, "verified": True, "code": "blocked"}


class _Cow:
    def close_session(self, sid, t=5.0):
        return "verified"


def _guard(tmp_path, now):
    conn = connect(tmp_path / "g.sqlite3")
    init_schema(conn)
    ex = _Exe()
    eng = GuardEngine(conn, CFG, GuardStore(tmp_path / "store.sqlite3"), mode="enforce", executor=ex, cowrie=_Cow(),
                      now_us=lambda: int(now.timestamp() * 1_000_000))
    return conn, eng, ex


def pf(sid, t, ip="10.77.10.20", closed=False):
    evs = [make_event(sid, "cowrie.session.connect", ts=iso(t), src_ip=ip),
           make_event(sid, "cowrie.direct-tcpip.request", ts=iso(t + timedelta(seconds=1)), src_ip=ip)]
    if closed:
        evs.append(make_event(sid, "cowrie.session.closed", ts=iso(t + timedelta(seconds=2)), src_ip=ip))
    return evs


def test_r05_catch_up_records_old_hits_as_historical_and_blocks_nothing(tmp_path):
    now = datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)
    conn, eng, ex = _guard(tmp_path, now)
    write_log(tmp_path / "cowrie.json", pf("ancient", now - timedelta(days=30), closed=True)
              + pf("crashed", now - timedelta(hours=2)))       # no close event (Cowrie crash), long past the cap
    follower = LogFollower(conn, tmp_path / "cowrie.json", on_commit=eng.process)
    eng.catch_up(follower)
    assert ex.calls == [] and not eng.catching_up
    assert {eng.store.get(s)["mode"] for s in ("ancient", "crashed")} == {MODE_HISTORICAL}


def test_r05_catch_up_still_contains_a_session_that_can_be_live(tmp_path):
    now = datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)
    conn, eng, ex = _guard(tmp_path, now)
    write_log(tmp_path / "cowrie.json", pf("current", now - timedelta(seconds=30), ip="10.77.10.21"))
    eng.catch_up(LogFollower(conn, tmp_path / "cowrie.json", on_commit=eng.process))
    rec = eng.store.get("current")
    assert (rec["mode"], rec["verified"]) == ("enforce", 1) and ex.calls == [("block_source_ip", "10.77.10.21")]


def test_r05_live_processing_after_catch_up_is_unchanged(tmp_path):
    now = datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)
    conn, eng, ex = _guard(tmp_path, now)
    log = tmp_path / "cowrie.json"
    write_log(log, pf("old", now - timedelta(days=1), closed=True))
    follower = LogFollower(conn, log, on_commit=eng.process)
    eng.catch_up(follower)
    with open(log, "ab") as f:                      # a new attack after the guard is live: enforced, whatever its age
        f.write(b"".join(line(e) for e in pf("new", now - timedelta(days=1), ip="10.77.10.22")))
    follower.replay()
    assert eng.store.get("old")["mode"] == MODE_HISTORICAL and eng.store.get("new")["mode"] == "enforce"
    assert ex.calls == [("block_source_ip", "10.77.10.22")]


# ---- R-07 (D-191): private APIs fail closed without a token; Cowrie cannot reach them -------------------------

def _status(url, token=None):
    req = urllib.request.Request(url)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        return urllib.request.urlopen(req, timeout=5).status
    except urllib.error.HTTPError as e:
        return e.code


def test_r07_ai_core_api_refuses_everything_when_its_required_token_is_missing(platform):
    base, _, _ = platform([make_event("s1", "cowrie.session.connect")], require_token=True)
    for path in ("/api/v1/health", "/api/v1/sessions", "/api/v1/sessions/s1/status"):
        assert _status(base + path) == 503
    base2, _, _ = platform([make_event("s1", "cowrie.session.connect")], require_token=True, token="t" * 40)
    assert _status(base2 + "/api/v1/sessions") == 401 and _status(base2 + "/api/v1/sessions", "t" * 40) == 200


def test_r07_service_settings_require_the_token_unless_explicitly_opted_out():
    from ai_core.service import ServiceSettings
    assert ServiceSettings.from_env({}).api_token_required is True
    assert ServiceSettings.from_env({"AI_CORE_API_ALLOW_NO_TOKEN": "1"}).api_token_required is False


def test_r07_controller_and_guard_services_fail_closed_without_a_token(tmp_path):
    from controller.service import ControllerService, build_from_env, make_handler
    svc = build_from_env({"STATE_DIR": str(tmp_path), "DATABASE_PATH": str(tmp_path / "none.sqlite3")})
    assert svc.require_token and svc.token is None
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert _status(f"http://127.0.0.1:{srv.server_address[1]}/api/v1/health") == 503
    finally:
        srv.shutdown()
        svc.stop()
    opted = build_from_env({"STATE_DIR": str(tmp_path / "b"), "DATABASE_PATH": str(tmp_path / "none.sqlite3"),
                            "CONTROLLER_API_ALLOW_NO_TOKEN": "1"})
    assert opted.require_token is False
    opted.stop()
    from safety_guard.service import make_handler as guard_handler
    eng = GuardEngine(connect(tmp_path / "g.sqlite3"), CFG, GuardStore(tmp_path / "gs.sqlite3"))
    gsrv = ThreadingHTTPServer(("127.0.0.1", 0), guard_handler(eng, None, require_token=True))
    threading.Thread(target=gsrv.serve_forever, daemon=True).start()
    try:
        assert _status(f"http://127.0.0.1:{gsrv.server_address[1]}/api/v1/containments") == 503
    finally:
        gsrv.shutdown()


def test_r07_compose_keeps_cowrie_away_from_the_application_apis():
    text = (ROOT / "compose.yaml").read_text()
    blocks = re.split(r"\n  (?=[a-z][a-z0-9_-]*:\n)", text.split("\nnetworks:\n")[0])
    services = {b.split(":", 1)[0]: b for b in blocks[1:]}
    nets = {n: [k for k in ("control_plane", "app_plane", "management_plane") if f"\n      {k}" in b]
            for n, b in services.items()}
    assert nets["cowrie"] == ["control_plane"]
    assert "control_plane" not in nets["ai-core"] and "app_plane" in nets["ai-core"]
    assert set(nets["controller"]) == {"control_plane", "app_plane"} and "CONTROLLER_HOST: 172.29.0.20" in services[
        "controller"] and "ipv4_address: 172.29.0.20" in services["controller"]
    assert set(nets["safety-guard"]) == {"control_plane", "app_plane"} and "GUARD_HOST: 172.29.0.30" in services[
        "safety-guard"]
    top = text.split("\nnetworks:\n")[1]
    assert "app_plane:" in top and "internal: true" in top.split("app_plane:")[1].split("management_plane:")[0]
