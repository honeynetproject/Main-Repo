"""Phase 15 v2: the OT-11 lab helper scripts/phase15v2/lab_checks.py (D-285). [IMPL]

The in-container checks against a database written by the real live loop, the host side (the docker exec it runs,
the evidence file, PASS/FAIL), that no token is ever printed, that it is standard library only, and that every
command in the OT-11 guide parses.
"""
import ast
import importlib.util
import io
import json
import re
import sys
import types
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from ai_core.adaptive import store
from tests.conftest import make_event
from tests.phase15v2_helpers import SID, FakeController, Lab, preferring_agent, settle

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("lab_checks", ROOT / "scripts/phase15v2/lab_checks.py")
LC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(LC)
SECRET = "s3cret-token-value-that-must-never-print-0123456789"


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    """An act-frozen session recorded by the real loop, the extension's events for the applied profile included."""
    table = tmp_path / "adaptive" / "qtable.json"
    store.save(preferring_agent(5), table)
    lab = Lab(tmp_path, mode="act-frozen", agent=store.load(table), controller=FakeController(), table_path=table)
    lab.send(lab.login(), lab.cmd("uname -a"))
    settle(lab.pipe, lab.conn, "action_results", 1)
    did = lab.decisions()[0]["decision_id"]
    lab.send(make_event(SID, "cdp.deception.profile_applied", ts=lab.at(), profile="PROFILE_D", decision_id=did),
             lab.cmd("ls -la /root"),
             make_event(SID, "cdp.deception.decoy_access", ts=lab.at(), profile="PROFILE_D", decoy_id="aws"))
    lab.send(lab.close())
    lab.pipe._snapshot()
    status = dict(lab.pipe.status)
    monkeypatch.setenv("DATABASE_DIR", str(tmp_path))
    monkeypatch.setenv("ADAPTIVE_QTABLE_SHA256", store.file_sha256(table))
    monkeypatch.setattr(LC, "ai", lambda path, token=True: (200, status) if path.endswith("agent/status") else (200, {}))
    yield lab, status
    lab.pipe.close()


def test_act_passes_on_a_real_act_frozen_session_and_records_latency(frozen):
    out = LC.inside("act")
    assert out["pass"], out["reasons"]
    (eff,) = out["facts"]["effects"]
    assert eff["profile_applied_event"] and eff["deception_events_after"] == ["cdp.deception.decoy_access"]
    lat = out["facts"]["latency"][0]
    assert lat["applied_at"] and lat["effect_event_at"] and lat["first_command_at"] and lat["decide_ms"] >= 0


def test_act_fails_when_the_profile_left_no_trace_or_the_mode_is_wrong(frozen, monkeypatch):
    lab, status = frozen
    assert not LC.inside("shadow")["pass"]                                   # the session was not a shadow one
    monkeypatch.setattr(LC, "ai", lambda path, token=True: (200, {**status, "mode": "act-learn"}))
    out = LC.inside("act")
    assert not out["pass"] and any("act-frozen" in r for r in out["reasons"])


def test_burst_records_latency_and_whether_the_attacker_finished_first(frozen):
    lab, _ = frozen
    out = LC.inside("burst")
    assert out["pass"] and out["facts"]["ended_before_effect"] == []           # a command ran under PROFILE_D
    (lat,) = out["facts"]["latency"]
    assert lat["target_profile"] == "PROFILE_D" and lat["ingest_ms"] is not None and lat["ingest_ms"] >= 0
    # a burst: the session closes right after the apply, before any command runs under the new profile
    lab.send(lab.login("b1"), lab.cmd("uname -a", "b1"))
    settle(lab.pipe, lab.conn, "action_results", 2)
    did = lab.decisions()[-1]["decision_id"]
    lab.send(make_event("b1", "cdp.deception.profile_applied", ts=lab.at(), profile="PROFILE_D", decision_id=did),
             lab.close("b1"))
    out = LC.inside("burst")
    assert out["pass"] and out["facts"]["session_id"] == "b1" and out["facts"]["ended_before_effect"] == [did]


def test_the_helper_runs_from_stdin_as_it_does_inside_ai_core(tmp_path):
    """The first OT-11 runs crashed at import inside the container: from stdin, __file__ is "<stdin>" under /app, which
    has fewer than three parents (D-289). Run it the same way from "/" (shallower still)."""
    import subprocess
    from ai_core.persistence import connect, init_schema
    init_schema(connect(tmp_path / "platform.sqlite3"))
    script = (ROOT / "scripts/phase15v2/lab_checks.py").read_bytes()
    env = {"PATH": "/usr/bin:/bin", "DATABASE_DIR": str(tmp_path), "API_PORT": "9"}
    out = subprocess.run([sys.executable, "-", "--inside", "learn", "--resume-check"], input=script, cwd="/",
                         capture_output=True, env=env, timeout=60)
    assert out.returncode == 0, out.stderr.decode()[-500:]
    res = json.loads(out.stdout)
    assert res["check"] == "resume" and not res["pass"]                            # no checkpoints in an empty DB


def test_controller_down_and_learn_checks_reject_this_session(frozen):
    assert not LC.inside("controller-down")["pass"]                          # it was applied: the controller was up
    learn = LC.inside("learn")
    assert not learn["pass"] and any("act-learn" in r for r in learn["reasons"])


def test_health_compares_status_codes_and_never_prints_a_token(monkeypatch):
    for k in ("AI_CORE_API_TOKEN", "CONTROLLER_API_TOKEN"):
        monkeypatch.setenv(k, SECRET)
    controller = {"supported_profiles": ["P"] * 8, "policy": {"valid": True}}

    def fake_http(url, token=None):
        if url.endswith("agent/status"):
            return 200, {"mode": "shadow", "versions": {}}
        if "safety-guard" in url:
            return 401, None
        return (200, controller) if token else (401, None)
    monkeypatch.setattr(LC, "http", fake_http)
    buf = io.StringIO()
    with redirect_stdout(buf):
        assert LC.main(["--inside", "health"]) == 0
    out = json.loads(buf.getvalue())
    assert out["pass"] and SECRET not in buf.getvalue()
    controller["supported_profiles"] = ["P"] * 3
    assert any("OT-08" in r for r in LC.inside("health")["reasons"])


def test_the_host_side_runs_itself_in_ai_core_and_records_evidence(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(LC, "EVIDENCE", tmp_path / "evidence.json")
    monkeypatch.setattr(LC, "ROOT", tmp_path)
    calls = []

    def runner(cmd, input=None, capture_output=True):
        calls.append(cmd)
        if cmd[:2] == ["git", "rev-parse"]:
            return types.SimpleNamespace(returncode=0, stdout=b"abc123def456\n", stderr=b"")
        if "ps" in cmd:
            ps = [{"Service": s, "State": "running"} for s in LC.SERVICES]
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(ps).encode(), stderr=b"")
        assert input == (ROOT / "scripts/phase15v2/lab_checks.py").read_bytes()
        res = {"check": cmd[-2] if cmd[-1] == "--last-session" else cmd[-1], "ids": ["L15-2"], "pass": True,
               "reasons": [], "facts": {"session_id": SID}}
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(res).encode(), stderr=b"")

    assert LC.main(["shadow", "--last-session"], runner=runner) == 0
    assert calls[0] == ["sudo", "docker", "compose", "--profile", "application", "exec", "-T", "ai-core", "python3",
                        "-", "--inside", "shadow", "--last-session"]
    doc = json.loads((tmp_path / "evidence.json").read_text())
    assert doc["format"] == LC.FORMAT and doc["checks"]["L15-2"]["pass"] and doc["runs"][0]["commit"] == "abc123def456"
    assert capsys.readouterr().out.strip().endswith("PASS")
    assert LC.main(["learn", "--resume-check"], runner=runner) == 0
    assert calls[-2][-2:] == ["--inside", "resume"]                       # no --last-session for the resume check
    assert LC.main(["health"], runner=runner) == 0 and json.loads((tmp_path / "evidence.json").read_text())[
        "runs"][-1]["facts"]["services"]["dashboard"] == "running"


def test_a_failure_inside_the_container_is_a_fail_with_its_reason(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(LC, "EVIDENCE", tmp_path / "evidence.json")
    monkeypatch.setattr(LC, "ROOT", tmp_path)

    def runner(cmd, input=None, capture_output=True):
        if cmd[0] == "git":
            return types.SimpleNamespace(returncode=0, stdout=b"x\n", stderr=b"")
        return types.SimpleNamespace(returncode=1, stdout=b"", stderr=b"service \"ai-core\" is not running\n")
    assert LC.main(["act", "--last-session"], runner=runner) == 1
    assert "ai-core" in capsys.readouterr().out.splitlines()[-1]


def test_the_helper_is_standard_library_only():
    tree = ast.parse((ROOT / "scripts/phase15v2/lab_checks.py").read_text())
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods - {"__future__"} <= set(sys.stdlib_module_names)


def test_every_lab_checks_command_in_the_ot11_guide_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(LC, "EVIDENCE", tmp_path / "evidence.json")
    monkeypatch.setattr(LC, "ROOT", tmp_path)
    text = (ROOT / "docs/OWNER_TASKS.md").read_text()
    ot11 = text[text.index("## OT-11"):text.index("## OT-12")]
    cmds = re.findall(r"\.venv/bin/python scripts/phase15v2/lab_checks\.py ([a-z-]+(?: --[a-z-]+)*)", ot11)
    assert set(cmds) == {"health", "shadow --last-session", "act --last-session", "learn --last-session",
                         "learn --resume-check", "controller-down --last-session", "burst --last-session"}

    def runner(cmd, input=None, capture_output=True):
        body = [{"Service": s, "State": "running"} for s in LC.SERVICES] if "ps" in cmd else {
            "check": "x", "ids": ["L"], "pass": True, "reasons": [], "facts": {}}
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(body).encode(), stderr=b"")
    for c in cmds:
        assert LC.main(c.split(), runner=runner) == 0, c
