"""MC agent v2, Stage 4 lab helper (D-343): pre-flight items, the AC13C-6 checks over the Stage 4 sessions, the
restart-recovery lab check, the v2 probe table and the Phase 15 helper's separate evidence file. [IMPL]; no Docker,
sudo or VM state is touched: the host is a fake and the sessions come from the agent-v2 lab harness."""
import importlib.util
import itertools
import json
import types
from pathlib import Path

import pytest

from ai_core.adaptive import cli_mc, store_mc
from tests.phase11v3_helpers import LabMC
from tests.phase15v2_helpers import FakeController

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("adaptive_v2_stage4", ROOT / "scripts/adaptive_v2/stage4.py")
S4 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S4)
EGRESS = ("Chain DOCKER-USER (1 references)\n    pkts      bytes target     prot opt in     out     source"
          "               destination\n{n:>8} {b:>8} DROP       all  --  *      *       172.28.0.10          "
          "0.0.0.0/0\n")


def facts(**over):
    f = {"env": {"GUARD_MODE": "detect"}, "guard_health": {"status": "ok", "mode": "detect"},
         "executor_health": {"ok": True, "rule_present": True, "missing": []}, "blocked": [],
         "egress_text": EGRESS.format(n=0, b=0), "egress_file": "x", "policy_sha256": S4.POLICY_SHA256,
         "triggers_sha256": "t" * 64, "images": {s: f"sha256:{s}" for s in S4.SERVICES},
         "agent": {"mode": "shadow", "versions": {"agent": "cdp-adaptive-agent-v2"}, "qtable_loaded_sha256": "a" * 64}}
    f.update(over)
    return f


def test_preflight_passes_only_when_every_item_holds():
    ok = S4.evaluate_preflight(facts(), expect_mode="shadow", expect_guard="detect", expect_sha="a" * 64)
    assert all(c["pass"] for c in ok.values()) and len(ok) == 6
    bad = {
        "1_guard_mode": facts(guard_health={"mode": "enforce"}),
        "2_executor": facts(blocked=["10.77.10.20"]),
        "3_egress_rule": facts(egress_text="Chain DOCKER-USER (0 references)\n"),
        "4_policy_and_triggers": facts(policy_sha256="0" * 64),
        "5_images": facts(images={"cowrie": None, "ai-core": "x", "controller": "x", "safety-guard": "x"}),
        "6_agent": facts(agent={"mode": "shadow", "versions": {"agent": "cdp-adaptive-agent-v1"}}),
    }
    for item, f in bad.items():
        res = S4.evaluate_preflight(f, expect_mode="shadow", expect_guard="detect", expect_sha=None)
        assert [k for k, v in res.items() if not v["pass"]] == [item], item
    halted = facts(agent={**facts()["agent"], "learning_halted": "journal_conflict"})
    assert not S4.evaluate_preflight(halted, expect_mode="shadow", expect_guard=None, expect_sha=None)["6_agent"]["pass"]


class FakeHost(S4.Host):
    def __init__(self, tmp_path):
        super().__init__(run=lambda argv: types.SimpleNamespace(returncode=0, stdout="", stderr=""),
                         tty=lambda argv: 0)
        self.tmp = tmp_path

    def guard_health(self):
        return {"status": "ok", "mode": "detect"}

    def agent_status(self):
        return facts()["agent"]

    def executor(self, req):
        return {"ok": True, "rule_present": True, "missing": [], "blocked": []}

    def egress(self, label):
        p = S4.EGRESS / f"test-{label}.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(EGRESS.format(n=3, b=99))
        return p

    def images(self):
        return {s: f"sha256:{s}" for s in S4.SERVICES}


def test_preflight_end_to_end_with_a_fake_host(tmp_path, monkeypatch):
    monkeypatch.setattr(S4, "env_values", lambda root=S4.ROOT: {"GUARD_MODE": "detect"})
    args = types.SimpleNamespace(stage="t", expect_mode="shadow", expect_guard="detect", expect_sha=None,
                                 signed_by="owner")
    host = FakeHost(tmp_path)
    try:
        doc = S4.preflight(host, args)
    finally:
        for p in S4.EGRESS.glob("test-preflight-t.txt"):
            p.unlink()
    assert doc["pass"] and doc["signed_by"] == "owner" and "egress_text" not in doc["facts"]


def _clock():
    """ai-core's clock for the lab: shortly after the lab's event times and always increasing (no wall clock)."""
    from datetime import datetime, timedelta
    ticks = itertools.count()
    base = datetime(2026, 11, 27, 10, 0, 30)
    return lambda: (base + timedelta(milliseconds=10 * next(ticks))).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _lab(tmp_path, restart=False):
    tmp_path.mkdir(parents=True, exist_ok=True)
    lab = LabMC(tmp_path, controller=FakeController(), clock=_clock())
    lab.send(lab.login(), lab.cmd("uname -a"))
    lab.send(lab.cmd("id"))
    if restart:
        lab.pipe.close()
        lab.start(controller=FakeController())
        lab.pipe.save_checkpoint("start")
    lab.send(lab.cmd("w"))
    lab.send(lab.cmd("ls"), lab.close())
    return lab


def test_safety_checks_over_the_stage4_sessions(tmp_path):
    lab = _lab(tmp_path)
    res = S4.evaluate_safety(since="2026-11-27T00:00:00.000000Z", db=lab.db, guard_db=tmp_path / "none", log=lab.log,
                             egress_before=EGRESS.format(n=5, b=9), egress_after=EGRESS.format(n=5, b=9),
                             state_root=tmp_path)
    assert res["sessions"] == ["aa11bb22cc33"] and res["pass"], res["checks"]
    assert res["checks"]["3_no_unpermitted_action_applied"]["applied"] == 0      # the fake controller emits no event
    moved = S4.evaluate_safety(since="2026-11-27T00:00:00.000000Z", db=lab.db, guard_db=tmp_path / "none",
                               log=lab.log, egress_before=EGRESS.format(n=5, b=9),
                               egress_after=EGRESS.format(n=6, b=99), state_root=tmp_path)
    assert not moved["checks"]["1_no_outbound"]["pass"] and not moved["pass"]


def test_recovery_check_needs_a_restart_inside_the_session(tmp_path):
    lab = _lab(tmp_path / "r", restart=True)
    res = S4.evaluate_recovery("aa11bb22cc33", db=lab.db, table=lab.table_path)
    assert res["pass"], res["reasons"]
    assert res["facts"]["journal"] == ["COMMITTED"] and res["facts"]["in_table"] == 1
    plain = _lab(tmp_path / "p")
    res = S4.evaluate_recovery("aa11bb22cc33", db=plain.db, table=plain.table_path)
    assert not res["pass"] and any("restart ai-core during the session" in r for r in res["reasons"])


def test_v2_probe_table_and_adaptive_dir(tmp_path, capsys):
    out = tmp_path / "probe" / "qtable.json"
    assert cli_mc.main(["probe-table", "--prefer", "5", "--out", str(out)]) == 0
    agent, applied, seq = store_mc.load(out)
    assert agent.select(0, list(range(9)), explore=False)["action"] == 5 and (applied, seq) == ([], 0)
    assert agent.select(0, [0, 1], explore=False)["action"] == 0
    assert cli_mc.main(["probe-table", "--prefer", "5", "--out", str(out)]) == 1                 # never overwrites
    assert cli_mc.main(["--adaptive-dir", str(out.parent), "status"]) == 0
    capsys.readouterr()


def test_phase15_helper_can_record_elsewhere(tmp_path):
    spec = importlib.util.spec_from_file_location("p15_lab_checks", ROOT / "scripts/phase15v2/lab_checks.py")
    LC = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(LC)
    target = tmp_path / "stage4_lab.json"
    LC.record({"check": "health", "ids": ["L15-1"], "pass": True, "reasons": [], "facts": {}}, "abc", target)
    assert json.loads(target.read_text())["checks"]["L15-1"]["pass"] is True


def test_the_guard_health_call_uses_the_guards_own_address():
    """OT-20 run 1: the guard binds GUARD_HOST (its app_plane address), so the in-container call must use it."""
    import os
    import subprocess
    import sys
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.path == "/api/v1/health" and self.headers.get("Authorization") == "Bearer tok"
            body = json.dumps({"status": "ok", "mode": "detect"} if ok else {"error": "unauthorized"}).encode()
            self.send_response(200 if ok else 401)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        env = {**os.environ, "GUARD_HOST": "127.0.0.1", "GUARD_PORT": str(srv.server_address[1]),
               "GUARD_API_TOKEN": "tok"}
        out = subprocess.run([sys.executable, "-c", S4.GUARD_HEALTH], env=env, capture_output=True, text=True,
                             timeout=20)
    finally:
        srv.shutdown()
    assert json.loads(out.stdout)["mode"] == "detect"
