"""Audit remediation F-02 (D-175, D-185, D-034-D-036): Safety Guard triggers, enforcement, executor, independence.

Acceptance T10 (containment: block + disconnect, recorded separately and verified) and T11 (a failed firewall
block is reported as a failure) are exercised here against fakes; the live lab run is owner-run (runbook)."""
import importlib.util
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from ai_core.persistence import connect, init_schema
from safety_guard.clients import ExecutorClient
from safety_guard.config import GuardConfig, GuardConfigError
from safety_guard.engine import GuardEngine
from safety_guard.store import GuardStore
from safety_guard.triggers import evaluate
from tests.conftest import ingest_dicts, make_event

ROOT = Path(__file__).resolve().parents[2]
CFG = GuardConfig.load(ROOT / "deploy/safety/guard_triggers.json")
ATTACKER = "10.77.10.20"

spec = importlib.util.spec_from_file_location("cdp_fw", ROOT / "deploy/firewall-executor/cdp_firewall_executor.py")
FW = importlib.util.module_from_spec(spec)
spec.loader.exec_module(FW)


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "g.sqlite3"); init_schema(c)
    yield c
    c.close()


class FakeExecutor:
    def __init__(self, ok=True):
        self.ok, self.calls = ok, []

    def call(self, op, **args):
        self.calls.append((op, args))
        return {"ok": self.ok, "verified": self.ok, "code": "blocked" if self.ok else "block_not_verified"}


class FakeCowrie:
    def __init__(self, result="verified"):
        self.result, self.calls = result, []

    def close_session(self, sid, verify_timeout_s=5.0):
        self.calls.append(sid)
        return self.result


def ev(sid, eventid="cowrie.command.input", t=0, ip=ATTACKER, **kw):
    return make_event(session=sid, eventid=eventid, ts=f"2026-11-19T10:{t // 60:02d}:{t % 60:02d}.000000Z", src_ip=ip,
                      **kw)


# ---- triggers -------------------------------------------------------------------------------------

def test_port_forward_attempt_triggers(conn):
    ingest_dicts(conn, [ev("s1", "cowrie.session.connect"), ev("s1", "cowrie.direct-tcpip.request", 1,
                                                               dst_ip="8.8.8.8", dst_port=53)])
    (hit,) = evaluate(conn, ["s1"], CFG)
    assert (hit.trigger_id, hit.source_ip, len(hit.evidence_event_uids)) == ("T-PF", ATTACKER, 1)


def test_connection_flood_triggers_only_above_the_threshold(conn):
    """D-290 (R-13, OT-15 (a)): only authenticated connections count."""
    ingest_dicts(conn, [ev(f"c{i}", "cowrie.login.success", i, username="root") for i in range(29)])
    assert evaluate(conn, ["c28"], CFG) == []
    ingest_dicts(conn, [ev("c29", "cowrie.login.success", 29, username="root")], start=10**6)
    assert [h.trigger_id for h in evaluate(conn, ["c29"], CFG)] == ["T-CF"]


def test_brute_force_never_triggers_the_connection_flood(conn):
    """R-13 (D-290): 100 connections with failed logins in 60 s is brute force, which D-185 does not contain."""
    evs = []
    for i in range(100):
        evs += [ev(f"b{i}", "cowrie.session.connect", i * 6 // 10),
                ev(f"b{i}", "cowrie.login.failed", i * 6 // 10, username="root", password="REDACTED")]
    ingest_dicts(conn, evs)
    assert evaluate(conn, [f"b{i}" for i in range(100)], CFG) == []


def test_command_flood_triggers(conn):
    cfg = GuardConfig.from_dict(dict(json.loads((ROOT / "deploy/safety/guard_triggers.json").read_text()),
                                     triggers={"port_forward": {"enabled": True}, "connection_flood": {"count": 30,
                                               "window_s": 60}, "command_flood": {"per_minute": 10}}))
    ingest_dicts(conn, [make_event(session="f", ts=f"2026-11-19T10:00:{i:02d}.500000Z", input=f"echo {chr(97 + i)}")
                        for i in range(10)])
    assert [h.trigger_id for h in evaluate(conn, ["f"], cfg)] == ["T-CMD"]


def test_ordinary_attacker_activity_does_not_trigger(conn):
    ingest_dicts(conn, [ev("n", "cowrie.session.connect"), ev("n", t=1, input="wget http://x/y"),
                        ev("n", "cowrie.login.failed", 2, username="root", password="REDACTED")])
    assert evaluate(conn, ["n"], CFG) == []


def test_configuration_is_explicit_and_validated(tmp_path):
    with pytest.raises(GuardConfigError):
        GuardConfig.load(tmp_path / "missing.json")
    bad = json.loads((ROOT / "deploy/safety/guard_triggers.json").read_text())
    bad["attacker_networks"] = []
    with pytest.raises(GuardConfigError):
        GuardConfig.from_dict(bad)
    assert CFG.blockable(ATTACKER) == (True, "")
    for ip, why in (("10.77.10.10", "protected_address"), ("192.168.23.1", "protected_address"),
                    ("10.77.20.5", "protected_address"), ("8.8.8.8", "outside_attacker_networks"), ("x", "invalid_ip")):
        assert CFG.blockable(ip) == (False, why)


# ---- enforcement (T10, T11) -----------------------------------------------------------------------

def pf_session(conn, sid="s1", ip=ATTACKER):
    ingest_dicts(conn, [ev(sid, "cowrie.session.connect", ip=ip), ev(sid, "cowrie.direct-tcpip.request", 1, ip=ip)])


def test_t10_enforce_blocks_then_disconnects_and_verifies_both(conn, tmp_path):
    ex, cw = FakeExecutor(), FakeCowrie()
    eng = GuardEngine(conn, CFG, GuardStore(tmp_path / "store.sqlite3"), mode="enforce", executor=ex, cowrie=cw)
    pf_session(conn)
    eng.process(["s1"])
    rec = eng.store.get("s1")
    assert (rec["block_status"], rec["disconnect_status"], rec["verified"]) == ("verified", "verified", 1)
    assert ex.calls[0][0] == "block_source_ip" and ex.calls[0][1]["ip"] == ATTACKER and cw.calls == ["s1"]
    eng.process(["s1"])                                                   # one containment per session
    assert len(ex.calls) == 1 and len(eng.store.all()) == 1


def test_t11_failed_firewall_block_is_reported_as_failure(conn, tmp_path):
    eng = GuardEngine(conn, CFG, GuardStore(tmp_path / "store.sqlite3"), mode="enforce",
                      executor=FakeExecutor(ok=False), cowrie=FakeCowrie())
    pf_session(conn)
    eng.process(["s1"])
    rec = eng.store.get("s1")
    assert (rec["block_status"], rec["verified"]) == ("failed", 0)
    assert rec["disconnect_status"] == "verified"                         # recorded independently (D-036)


def test_protected_sources_are_never_blocked(conn, tmp_path):
    ex = FakeExecutor()
    eng = GuardEngine(conn, CFG, GuardStore(tmp_path / "store.sqlite3"), mode="enforce", executor=ex,
                      cowrie=FakeCowrie())
    pf_session(conn, "vm", ip="10.77.10.10")
    eng.process(["vm"])
    assert eng.store.get("vm")["block_status"] == "refused_protected" and ex.calls == []


def test_detect_mode_records_without_acting(conn, tmp_path):
    ex, cw = FakeExecutor(), FakeCowrie()
    eng = GuardEngine(conn, CFG, GuardStore(tmp_path / "store.sqlite3"), mode="detect", executor=ex, cowrie=cw)
    pf_session(conn)
    eng.process(["s1"])
    rec = eng.store.get("s1")
    assert (rec["mode"], rec["block_status"], rec["disconnect_status"]) == ("detect", "skipped", "skipped")
    assert ex.calls == [] and cw.calls == []


def test_enforce_needs_its_effectors(conn, tmp_path):
    with pytest.raises(ValueError):
        GuardEngine(conn, CFG, GuardStore(tmp_path / "s.sqlite3"), mode="enforce")


def test_guard_is_independent_of_classifier_rl_and_controller():
    code = ("import sys, safety_guard.service, safety_guard.engine; "
            "print(sorted(m for m in sys.modules if m.startswith(('ai_core.classifier', 'ai_core.rl', "
            "'ai_core.observations', 'ai_core.orchestrator', 'ai_core.adaptive', 'controller', 'torch', "
            "'transformers'))))")   # ai_core.adaptive: D-225, D-251
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_guard_works_end_to_end_from_the_cowrie_log(tmp_path):
    from ai_core.normalizer.follower import LogFollower
    from tests.conftest import line
    c = connect(tmp_path / "ingest.sqlite3"); init_schema(c)
    ex, cw = FakeExecutor(), FakeCowrie()
    eng = GuardEngine(c, CFG, GuardStore(tmp_path / "store.sqlite3"), mode="enforce", executor=ex, cowrie=cw)
    log = tmp_path / "cowrie.json"
    log.write_bytes(line(ev("s9", "cowrie.session.connect")) + line(ev("s9", "cowrie.direct-tcpip.request", 2)))
    LogFollower(c, log, on_commit=eng.process).replay()
    assert eng.store.get("s9")["verified"] == 1


# ---- the firewall executor ------------------------------------------------------------------------

def test_executor_validates_and_verifies(tmp_path):
    ex = FW.Executor(FW.FakeBackend(), audit_path=tmp_path / "audit.jsonl")
    ex.backend.setup()
    assert ex.handle({"op": "block_source_ip", "ip": ATTACKER})["verified"] is True
    for ip, code in (("10.77.10.10", "protected_address"), ("192.168.23.1", "protected_address"),
                     ("8.8.8.8", "outside_attacker_networks"), ("::1", "not_ipv4"), ("1.2.3", "invalid_ip")):
        assert ex.handle({"op": "block_source_ip", "ip": ip}) == {"ok": False, "code": code}
    assert ex.handle({"op": "flush_everything"})["code"] == "unknown_operation"
    assert ex.handle({"op": "unblock_source_ip", "ip": ATTACKER})["verified"] is True
    assert len((tmp_path / "audit.jsonl").read_text().splitlines()) == 8


def test_executor_reports_an_unapplied_block_as_failure():
    ex = FW.Executor(FW.FakeBackend(fail_add=True))
    ex.backend.setup()
    assert ex.handle({"op": "block_source_ip", "ip": ATTACKER}) == {
        "ok": False, "verified": False, "ip": ATTACKER, "already_blocked": False, "code": "block_not_verified"}


def test_executor_uses_fixed_argv_scoped_to_cowrie_ssh():
    calls = []
    backend = FW.IpsetBackend(run=lambda argv: (calls.append(argv), 0)[1])
    backend.setup()
    backend.add(ATTACKER)
    assert ["ipset", "create", "cdp_blocked", "hash:ip", "family", "inet", "-exist"] in calls
    rule = next(a for a in calls if a[:3] == ["iptables", "-w", "-C"])
    assert rule[3] == "DOCKER-USER" and "-d" in rule and rule[rule.index("-d") + 1] == "172.28.0.10"
    assert rule[rule.index("--dport") + 1] == "2222" and rule[-2:] == ["-j", "DROP"]
    assert ["ipset", "add", "cdp_blocked", ATTACKER, "-exist"] in calls
    assert all(isinstance(a, list) for a in calls)                       # never a shell string


def test_executor_over_its_unix_socket(tmp_path):
    ex = FW.Executor(FW.FakeBackend())
    ex.backend.setup()
    path = str(tmp_path / "x.sock")
    srv = FW.make_server(ex, path)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        client = ExecutorClient(path, timeout_s=2)
        assert client.call("block_source_ip", ip=ATTACKER, request_id="r1")["verified"] is True
        assert client.call("list_blocked")["blocked"] == [ATTACKER]
        assert oct(Path(path).stat().st_mode & 0o777) == "0o660"
    finally:
        srv.shutdown()
    assert ExecutorClient(path, timeout_s=0.5).call("health")["code"] == "executor_unreachable"


def test_guard_api_validates_containment_requests(tmp_path, conn):
    from safety_guard.service import validate_request
    good = {"request_id": "12345678-1234-4123-8123-123456789abc", "idempotency_key": "k1", "session_id": "s1",
            "source_ip": ATTACKER, "trigger_code": "operator_request", "evidence_event_uids": ["u1"],
            "requested_at": "2026-11-19T10:00:00Z"}
    assert validate_request(good) is good
    for broken in ({**good, "source_ip": "::1"}, {**good, "request_id": "x"},
                   {k: v for k, v in good.items() if k != "evidence_event_uids"}):
        with pytest.raises(ValueError):
            validate_request(broken)
