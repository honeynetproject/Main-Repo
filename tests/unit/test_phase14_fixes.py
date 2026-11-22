"""Phase 14 fixes after OT-10 runs 1 and 2 (D-290 to D-293). [IMPL]

R-11 (D-291): the firewall executor persists verified blocks, restores them at start, and marks any it cannot restore
as missing; ``deploy/firewall_blocks_check.py`` (called by ``reboot_check.sh``) fails on a missing block.
R-09 (D-292): the live loop finalizes a closed session for the report service only after the Safety Guard is done
with it. (R-13, D-290, is tested in ``test_remediation_safety_guard.py``.)
"""
import importlib.util
import json
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FW = load("cdp_fw_p14", "deploy/firewall-executor/cdp_firewall_executor.py")
BC = load("cdp_blocks_check", "deploy/firewall_blocks_check.py")
ATTACKER = "10.77.10.20"


def block(ex, ip=ATTACKER):
    return ex.handle({"op": "block_source_ip", "ip": ip, "request_id": "r", "session_id": "s"})


# ---- R-11 ---------------------------------------------------------------------------------------------------------

def test_verified_blocks_persist_and_come_back_after_a_reboot(tmp_path):
    state = tmp_path / "blocked.json"
    ex = FW.Executor(FW.FakeBackend(), state_path=state, audit_path=tmp_path / "audit.jsonl")
    ex.backend.setup()
    assert block(ex)["verified"] is True
    assert json.loads(state.read_text()) == {"blocked": [ATTACKER]}
    after = FW.Executor(FW.FakeBackend(), state_path=state, audit_path=tmp_path / "audit.jsonl")   # empty set: reboot
    after.backend.setup()
    assert after.restore() == {"ok": True, "restored": [ATTACKER], "missing": []}
    h = after.handle({"op": "health"})
    assert (h["blocked"], h["persisted"], h["missing"]) == (1, 1, [])
    ops = [json.loads(l)["request"]["op"] for l in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert ops[-2:] == ["restore", "health"]


def test_an_unblock_is_persisted_too(tmp_path):
    state = tmp_path / "blocked.json"
    ex = FW.Executor(FW.FakeBackend(), state_path=state)
    ex.backend.setup()
    block(ex)
    assert ex.handle({"op": "unblock_source_ip", "ip": ATTACKER, "request_id": "u"})["verified"] is True
    assert json.loads(state.read_text()) == {"blocked": []}
    assert FW.Executor(FW.FakeBackend(), state_path=state).restore() == {"ok": True, "restored": [], "missing": []}


def test_a_block_that_cannot_be_restored_is_marked_missing(tmp_path):
    state = tmp_path / "blocked.json"
    state.write_text(json.dumps({"blocked": [ATTACKER, "10.77.20.20"]}))    # the second is protected: never restored
    ex = FW.Executor(FW.FakeBackend(fail_add=True), state_path=state)
    ex.backend.setup()
    assert ex.restore() == {"ok": False, "restored": [], "missing": ["10.77.10.20", "10.77.20.20"]}
    assert ex.handle({"op": "health"})["missing"] == ["10.77.10.20", "10.77.20.20"]


def test_an_unblocked_failure_is_never_persisted(tmp_path):
    state = tmp_path / "blocked.json"
    ex = FW.Executor(FW.FakeBackend(fail_add=True), state_path=state)
    ex.backend.setup()
    assert block(ex)["verified"] is False and not state.exists()


def test_an_unreadable_state_file_is_moved_aside_and_audited(tmp_path):
    state = tmp_path / "blocked.json"
    state.write_text("{not json")
    ex = FW.Executor(FW.FakeBackend(), state_path=state, audit_path=tmp_path / "audit.jsonl")
    assert ex.persisted == set() and not state.exists()
    assert (tmp_path / "blocked.json.unreadable").read_text() == "{not json"
    assert '"state_unreadable"' in (tmp_path / "audit.jsonl").read_text()


def test_the_blocks_check_passes_only_without_missing_blocks(tmp_path):
    state = tmp_path / "blocked.json"
    ex = FW.Executor(FW.FakeBackend(), state_path=state)
    ex.backend.setup()
    block(ex)
    path = str(tmp_path / "x.sock")
    srv = FW.make_server(ex, path)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        health = BC.executor_health(path)
    finally:
        srv.shutdown()
    ok, line = BC.summary(health, [ATTACKER])
    assert ok and "persisted=1 in_set=1 missing=none" in line
    ok, line = BC.summary({**health, "missing": [ATTACKER]}, [])
    assert not ok and "missing=['10.77.10.20']" in line
    assert BC.guard_blocks(tmp_path / "absent.sqlite3") == []


def test_the_unit_keeps_the_state_writable_under_its_hardening():
    unit = (ROOT / "deploy/firewall-executor/cdp-firewall-executor.service").read_text()
    assert "StateDirectory=cdp-firewall" in unit and "--state /var/lib/cdp-firewall/blocked.json" in unit
    assert "ProtectSystem=strict" in unit
    assert "firewall_blocks_check.py" in (ROOT / "deploy/reboot_check.sh").read_text()


# ---- R-09 ---------------------------------------------------------------------------------------------------------

def _r09_lab(tmp_path, record):
    from tests.phase15v2_helpers import Lab
    now = ["2026-11-22T10:00:05.000000Z"]
    lab = Lab(tmp_path, clock=lambda: now[0], containment_lookup=lambda sid: record.get(sid))
    lab.send(lab.login(), lab.cmd("uname -a"), lab.close())            # closed at 10:00:03
    return lab, now


def finalized(lab):
    return [r["session_id"] for r in lab.rows("SELECT session_id FROM session_finalization")]


def test_a_closed_session_is_finalized_only_after_the_grace_period(tmp_path):
    from tests.phase15v2_helpers import SID
    lab, now = _r09_lab(tmp_path, {})
    assert finalized(lab) == [] and lab.pipe.counters["finalization_held"] == 1
    now[0] = "2026-11-22T10:00:19.000000Z"                             # 16 s after the close
    lab.send(lab.login("other"))                                      # any later batch runs the sweep
    assert finalized(lab) == [SID]
    lab.pipe.close()


def test_a_pending_containment_holds_the_report_until_it_completes_or_the_cap(tmp_path):
    from tests.phase15v2_helpers import SID
    record = {SID: {"mode": "detect", "block_status": "pending", "disconnect_status": "pending"}}
    lab, now = _r09_lab(tmp_path, record)
    now[0] = "2026-11-22T10:00:30.000000Z"
    lab.send(lab.login("o1"))
    assert finalized(lab) == []                                       # past the grace, but the guard is not done
    record[SID] = {"mode": "detect", "block_status": "verified", "disconnect_status": "verified"}
    lab.send(lab.login("o2"))
    assert finalized(lab) == [SID]
    lab.pipe.close()
    (tmp_path / "cap").mkdir()
    lab2, now2 = _r09_lab(tmp_path / "cap", {SID: {"block_status": "pending", "disconnect_status": "verified"}})
    now2[0] = "2026-11-22T10:05:10.000000Z"                            # more than FINALIZE_MAX_WAIT_S after the close
    lab2.send(lab2.login("o3"))
    assert finalized(lab2) == [SID]
    lab2.pipe.close()
