#!/usr/bin/env python3
"""Phase 15 v2 lab checks (OT-11: L15-1 to L15-6 and L15-8; D-285). Standard library only.

Run on the Ubuntu VM from the repository root, with the application stack up (each run asks for sudo):

    .venv/bin/python scripts/phase15v2/lab_checks.py health
    .venv/bin/python scripts/phase15v2/lab_checks.py shadow --last-session
    .venv/bin/python scripts/phase15v2/lab_checks.py act --last-session
    .venv/bin/python scripts/phase15v2/lab_checks.py learn --last-session
    .venv/bin/python scripts/phase15v2/lab_checks.py learn --resume-check
    .venv/bin/python scripts/phase15v2/lab_checks.py controller-down --last-session
    .venv/bin/python scripts/phase15v2/lab_checks.py burst --last-session

The APIs listen on the internal ``app_plane`` network, which did not exist on the VM before the stack's first start
(so the host's reach could not be verified) and whose tokens should stay inside the containers. The script therefore
sends ITSELF to the running ai-core container: ``sudo docker compose exec -T ai-core python3 - --inside <check>``.
Inside, it opens the platform database read-only and calls the AI Core API (127.0.0.1), the controller
(``CONTROLLER_URL``) and the Safety Guard (no token there: it only checks that the guard refuses), with the tokens
already in the container's environment. It prints one JSON document of status codes, IDs, counts and timestamps,
never a token or a command's text. Back on the host the script records the result in
``docs/phases/evidence/phase15v2_lab.json`` and prints PASS or FAIL with the reasons.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# Inside ai-core the script arrives on stdin ("<stdin>" under /app): only the host side uses ROOT. Owner's fix of the
# first OT-11 run, 2026-11-22 (D-289).
_SCRIPT_PATH = Path(__file__).resolve()
ROOT = _SCRIPT_PATH.parents[2] if len(_SCRIPT_PATH.parents) > 2 else Path.cwd()
EVIDENCE = ROOT / "docs/phases/evidence/phase15v2_lab.json"
FORMAT = "cdp-phase15v2-lab-v1"
SERVICES = ("cowrie", "ai-core", "controller", "safety-guard", "dashboard")
COMPONENTS = {"novelty", "engagement", "ioc", "dwell", "switch_cost", "action_failure", "inconsistency"}
SESSION_CHECKS = ("shadow", "act", "learn", "controller-down", "burst")
CHECK_IDS = {"health": ["L15-1"], "shadow": ["L15-2"], "act": ["L15-3", "L15-8"], "learn": ["L15-4", "L15-5"],
             "resume": ["L15-4-resume"], "controller-down": ["L15-6"], "burst": ["L15-8-burst"]}


# ---- inside the ai-core container ---------------------------------------------------------------------------------

def http(url, token=None):
    """(status, JSON or None); (None, error class) when unreachable. The token is sent, never returned."""
    headers = {"X-Request-ID": "lab-checks"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, ValueError) as e:
        return None, type(e).__name__


def env(name, default=None):
    return os.environ.get(name) or default


def ai(path, token=True):
    return http(f"http://127.0.0.1:{env('API_PORT', '8000')}{path}", env("AI_CORE_API_TOKEN") if token else None)


def agent_status() -> dict:
    """The loop's status document, or {} when the API cannot be read (the reasons then say what is missing)."""
    _, st = ai("/api/v1/agent/status")
    return st if isinstance(st, dict) else {}


def db():
    path = Path(env("DATABASE_DIR", "/app/db")) / env("DATABASE_FILE", "platform.sqlite3")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def rows(conn, sql, *args):
    return [dict(r) for r in conn.execute(sql, args)]


def file_sha256(path):
    import hashlib
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def last_session(conn):
    r = conn.execute("SELECT s.session_id FROM sessions s WHERE EXISTS (SELECT 1 FROM events e WHERE e.session_id = "
                     "s.session_id AND e.source_event_type = 'cowrie.login.success') ORDER BY s.started_at_utc DESC, "
                     "s.rowid DESC LIMIT 1").fetchone()
    return r[0] if r else None


def ms(a, b):
    try:
        return round((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() * 1000, 1)
    except (TypeError, ValueError):
        return None


def session_facts(conn, sid):
    """Decisions, results, transitions and deception events of one session (IDs, codes, counts; no command text)."""
    ds = rows(conn, "SELECT d.*, r.status AS result_status, r.result_code, r.result_json FROM adaptive_decisions d "
                    "LEFT JOIN action_results r ON r.decision_id = d.decision_id WHERE d.session_id = ? "
                    "ORDER BY d.decided_at, d.rowid", sid)
    evs = rows(conn, "SELECT source_event_type, timestamp_utc, raw_event FROM events WHERE session_id = ? "
                     "ORDER BY timestamp_us, file_seq, byte_offset_start", sid)
    deception = []
    for i, e in enumerate(evs):
        if e["source_event_type"].startswith("cdp.deception."):
            raw = json.loads(e["raw_event"])
            deception.append({"i": i, "event": e["source_event_type"], "at": e["timestamp_utc"],
                              "profile": raw.get("profile"), "decision_id": raw.get("decision_id")})
    ts = rows(conn, "SELECT * FROM adaptive_transitions WHERE session_id = ? ORDER BY created_at, rowid", sid)
    s = dict(conn.execute("SELECT status, closure_reason, command_count FROM sessions WHERE session_id = ?",
                          (sid,)).fetchone())
    for d in ds:                      # event -> batch commit (poll interval and batch), the first leg of L15-8
        before = [e["timestamp_utc"] for e in evs if e["timestamp_utc"] and e["timestamp_utc"] <= d["committed_at"]]
        d["ingest_ms"] = ms(before[-1], d["committed_at"]) if before else None
    return ds, ts, deception, s, sum(1 for e in evs if e["source_event_type"] == "cowrie.command.input")


def decision_view(d):
    res = json.loads(d["result_json"]) if d.get("result_json") else {}
    return {"decision_id": d["decision_id"], "kind": d["kind"], "mode": d["mode"], "state_id": d["state_id"],
            "permitted": json.loads(d["permitted_json"]), "selected": d["selected_action"],
            "submitted": d["submitted"], "target_profile": d["target_profile"], "result": d["result_status"],
            "result_code": d["result_code"], "readback_profile": res.get("active_profile"),
            "profile_applied": res.get("profile_applied"),
            "latency": {"ingest_ms": d.get("ingest_ms"), "committed_at": d["committed_at"], "decided_at": d["decided_at"],
                        "applied_at": d["applied_at"], "effect_event_at": d["effect_event_at"],
                        "first_command_at": d["first_command_at"],
                        "decide_ms": ms(d["committed_at"], d["decided_at"]),
                        "apply_ms": ms(d["decided_at"], d["applied_at"]),
                        "effect_to_command_ms": ms(d["effect_event_at"], d["first_command_at"])}}


def check_health(_):
    reasons, f = [], {}
    f["ai_core_with_token"], _ = ai("/api/v1/health")
    f["ai_core_without_token"], _ = ai("/api/v1/health", token=False)
    curl = env("CONTROLLER_URL", "http://controller:9000")
    f["controller_with_token"], doc = http(curl + "/api/v1/health", env("CONTROLLER_API_TOKEN"))
    f["controller_without_token"], _ = http(curl + "/api/v1/health")
    f["guard_without_token"], _ = http("http://safety-guard:9100/api/v1/health")
    doc = doc if isinstance(doc, dict) else {}
    f["controller"] = {k: doc.get(k) for k in ("controller_version", "registry_version", "binding_version",
                                                "supported_profiles", "bound_action_ids", "switch_limit")}
    f["controller"]["policy_valid"] = (doc.get("policy") or {}).get("valid")
    st = agent_status()
    f["agent"] = {k: st.get(k) for k in ("mode", "policy", "versions", "qtable_path", "qtable_loaded_sha256",
                                         "config_sha256", "controller_health_ok")}
    for name, want in (("ai_core_with_token", 200), ("ai_core_without_token", 401), ("controller_with_token", 200),
                       ("controller_without_token", 401), ("guard_without_token", 401)):
        if f[name] != want:
            reasons.append(f"{name}: expected {want}, got {f[name]}")
    if f["controller"]["policy_valid"] is not True:
        reasons.append("controller permitted-action policy not valid")
    if len(f["controller"]["supported_profiles"] or []) != 8:
        reasons.append("controller binds fewer than 8 profiles: is the D-244 Cowrie build (OT-08) running?")
    if not f["agent"].get("mode"):
        reasons.append("no agent status")
    return reasons, f


def check_shadow(conn):
    sid = last_session(conn)
    if sid is None:
        return ["no session with a login"], {}
    ds, ts, deception, s, ncmd = session_facts(conn, sid)
    st = agent_status()
    f = {"session_id": sid, "session": s, "commands": ncmd, "decisions": [decision_view(d) for d in ds],
         "transitions": len(ts), "agent_mode": st.get("mode"), "updates": st.get("updates"),
         "table_unchanged": file_sha256(st.get("qtable_path") or "") == st.get("qtable_loaded_sha256")}
    kinds = [d["kind"] for d in ds]
    reasons = []
    if "opening" not in kinds or "command" not in kinds:
        reasons.append(f"expected an opening and at least one command decision, got {kinds}")
    if any(d["mode"] != "shadow" for d in ds) or st.get("mode") != "shadow":
        reasons.append("not every decision (or the agent) is in shadow mode")
    if any(d["submitted"] or d["result_status"] for d in ds):
        reasons.append("a shadow decision was submitted or has a controller result")
    if ts or not f["table_unchanged"]:
        reasons.append("shadow learned (transitions recorded or the table changed)")
    return reasons, f


def applied_effects(ds, deception):
    """For each applied decision: its profile_applied event, and deception events of that profile after it."""
    out = []
    for d in ds:
        if d["result_status"] != "applied":
            continue
        mark = next((e for e in deception if e["event"] == "cdp.deception.profile_applied"
                     and e["decision_id"] == d["decision_id"]), None)
        later = [e["event"] for e in deception if mark and e["i"] > mark["i"] and e["profile"] == d["target_profile"]
                 and e["event"] != "cdp.deception.profile_applied"]
        out.append({"decision_id": d["decision_id"], "target_profile": d["target_profile"],
                    "profile_applied_event": bool(mark and mark["profile"] == d["target_profile"]),
                    "deception_events_after": later})
    return out


def check_act(conn):
    sid = last_session(conn)
    if sid is None:
        return ["no session with a login"], {}
    ds, ts, deception, s, ncmd = session_facts(conn, sid)
    st = agent_status()
    views = [decision_view(d) for d in ds]
    effects = applied_effects(ds, deception)
    f = {"session_id": sid, "session": s, "commands": ncmd, "decisions": views, "effects": effects,
         "transitions": len(ts), "agent_mode": st.get("mode"), "pinned_sha256": env("ADAPTIVE_QTABLE_SHA256"),
         "table_sha256": file_sha256(st.get("qtable_path") or ""), "latency": [v["latency"] for v in views
                                                                               if v["submitted"]]}
    reasons = []
    if st.get("mode") != "act-frozen" or any(d["mode"] != "act-frozen" for d in ds):
        reasons.append("not every decision (or the agent) is in act-frozen mode")
    sub = [v for v in views if v["submitted"]]
    if not sub:
        reasons.append("no decision was submitted")
    if any(v["result"] is None for v in sub):
        reasons.append("a submitted decision has no final result")
    for v in sub:
        if v["result"] == "applied" and not (v["profile_applied"] and v["readback_profile"] == v["target_profile"]
                                             and v["latency"]["applied_at"]):
            reasons.append(f"decision {v['decision_id']} is applied without a matching read-back")
    if not any(e["profile_applied_event"] and e["deception_events_after"] for e in effects):
        reasons.append("no applied decision is followed by deception events of its profile")
    if ts or f["table_sha256"] != f["pinned_sha256"]:
        reasons.append("act-frozen learned, or the table is not the pinned one")
    return reasons, f


def check_learn(conn):
    sid = last_session(conn)
    if sid is None:
        return ["no session with a login"], {}
    ds, ts, deception, s, ncmd = session_facts(conn, sid)
    st = agent_status()
    start = conn.execute("SELECT payload_sha256, updates FROM agent_checkpoints WHERE reason = 'start' "
                         "ORDER BY checkpoint_id DESC LIMIT 1").fetchone()
    ids = {d["decision_id"] for d in ds}
    applied_ids = {d["decision_id"] for d in ds if d["result_status"] == "applied"}
    marked = {e["decision_id"] for e in deception if e["event"] == "cdp.deception.profile_applied"}
    gaps = ([f"submitted decision {d['decision_id']} has no result" for d in ds if d["submitted"]
             and d["result_status"] is None]
            + [f"transition {t['decision_id']} has no decision" for t in ts if t["decision_id"] not in ids]
            + [f"transition {t['decision_id']} closed by an unknown decision" for t in ts
               if t["closed_by"] and t["closed_by"] not in ids]
            + [f"applied decision {i} has no profile_applied event" for i in sorted(applied_ids - marked)])
    f = {"session_id": sid, "session": s, "commands": ncmd, "decisions": [decision_view(d) for d in ds],
         "transitions": [{k: t[k] for k in ("decision_id", "closed_by", "state_id", "executed_action", "result",
                                            "reward", "terminal", "terminal_reason", "old_q", "new_q", "updates")}
                         | {"components": json.loads(t["components_json"])} for t in ts],
         "agent_mode": st.get("mode"), "updates": st.get("updates"), "epsilon": st.get("epsilon"),
         "payload_sha256": st.get("qtable_payload_sha256"), "start_checkpoint": dict(start) if start else None,
         "traceability_gaps": gaps}
    reasons = []
    if st.get("mode") != "act-learn" or any(d["mode"] != "act-learn" for d in ds):
        reasons.append("not every decision (or the agent) is in act-learn mode")
    if not ts or any(set(t["components"]) != COMPONENTS for t in f["transitions"]):
        reasons.append("no transitions, or a transition without all seven reward components")
    if s["status"] == "closed" and not any(t["terminal"] for t in ts):
        reasons.append("the closed session has no terminal transition")
    if start is None or start["payload_sha256"] == st.get("qtable_payload_sha256"):
        reasons.append("no start checkpoint, or the table has not changed since it")
    reasons += gaps
    return reasons, f


def check_resume(conn):
    cps = rows(conn, "SELECT checkpoint_id, reason, payload_sha256, updates, created_at FROM agent_checkpoints "
                     "ORDER BY checkpoint_id DESC LIMIT 10")
    st = agent_status()
    shutdown = next((c for c in cps if c["reason"] == "shutdown"), None)
    start = next((c for c in cps if c["reason"] == "start" and shutdown and c["checkpoint_id"] > shutdown["checkpoint_id"]),
                 None)
    f = {"checkpoints": cps, "agent_mode": st.get("mode"), "updates": st.get("updates")}
    if shutdown is None or start is None:
        return ["expected a shutdown checkpoint followed by a start checkpoint (restart ai-core first)"], f
    if start["payload_sha256"] != shutdown["payload_sha256"] or start["updates"] != shutdown["updates"]:
        return ["the restart did not load the table saved at shutdown"], f
    return [], f


def check_controller_down(conn):
    sid = last_session(conn)
    if sid is None:
        return ["no session with a login"], {}
    ds, _, _, s, ncmd = session_facts(conn, sid)
    st = agent_status()
    views = [decision_view(d) for d in ds]
    f = {"session_id": sid, "session": s, "commands": ncmd, "decisions": views,
         "controller_health_ok": st.get("controller_health_ok"), "ai_core_health": ai("/api/v1/health")[0]}
    reasons = []
    if s["status"] != "closed" or ncmd == 0:
        reasons.append("the session was not ingested to its close")
    if any(v["result"] == "applied" for v in views):
        reasons.append("a decision was applied while the controller was down")
    for v in views:
        if v["submitted"] and not (v["result"] == "failed" and v["result_code"] in ("controller_unreachable",
                                                                                     "queue_full", "shutdown")):
            reasons.append(f"submitted decision {v['decision_id']} is not failed / controller_unreachable")
        if not v["submitted"] and v["permitted"] != [0] and v["selected"] != 0:
            reasons.append(f"decision {v['decision_id']} selected a profile but was not submitted")
    if not views:
        reasons.append("no decision recorded")
    if st.get("controller_health_ok") is not False or f["ai_core_health"] != 200:
        reasons.append("expected ai-core healthy and the controller reported unreachable")
    return reasons, f


def check_burst(conn):
    """L15-8 for a scripted burst: the latency of every submitted decision, and whether the attacker's commands ended
    before the applied profile took effect (no command after its profile_applied event). Measured, not judged: it
    passes whenever a submitted decision has a final result."""
    sid = last_session(conn)
    if sid is None:
        return ["no session with a login"], {}
    ds, _, _, s, ncmd = session_facts(conn, sid)
    views = [decision_view(d) for d in ds]
    sub = [v for v in views if v["submitted"]]
    f = {"session_id": sid, "session": s, "commands": ncmd, "decisions": views,
         "latency": [dict(v["latency"], target_profile=v["target_profile"], result=v["result"]) for v in sub],
         "ended_before_effect": [v["decision_id"] for v in sub if v["result"] == "applied"
                                 and not v["latency"]["first_command_at"]]}
    if not sub or any(v["result"] is None for v in sub):
        return ["no submitted decision with a final result"], f
    return [], f


CHECKS = {"health": check_health, "shadow": check_shadow, "act": check_act, "learn": check_learn,
          "resume": check_resume, "controller-down": check_controller_down, "burst": check_burst}


def inside(check: str) -> dict:
    conn = None if check == "health" else db()
    try:
        reasons, facts = CHECKS[check](conn)
    finally:
        if conn is not None:
            conn.close()
    return {"check": check, "ids": CHECK_IDS[check], "pass": not reasons, "reasons": reasons, "facts": facts}


# ---- on the VM host ------------------------------------------------------------------------------------------------

def compose(*args) -> list:
    return ["sudo", "docker", "compose", "--profile", "application", *args]


def run_inside(check: str, runner) -> dict:
    cmd = compose("exec", "-T", "ai-core", "python3", "-", "--inside", check) + (["--last-session"]
                                                                                 if check in SESSION_CHECKS else [])
    print("running: " + " ".join(cmd), file=sys.stderr)
    proc = runner(cmd, input=Path(__file__).read_bytes(), capture_output=True)
    try:
        return json.loads(proc.stdout)
    except ValueError:
        tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        return {"check": check, "ids": CHECK_IDS[check], "pass": False, "facts": {},
                "reasons": [f"the check did not run inside ai-core (exit {proc.returncode}): {' | '.join(tail)}"]}


def services_running(runner) -> tuple:
    proc = runner(compose("ps", "--all", "--format", "json"), capture_output=True)
    text = proc.stdout.decode("utf-8", "replace").strip()
    try:
        items = json.loads(text) if text.startswith("[") else [json.loads(l) for l in text.splitlines() if l.strip()]
    except ValueError:
        return {}, ["could not read docker compose ps"]
    state = {i.get("Service"): i.get("State") for i in items}
    missing = [s for s in SERVICES if state.get(s) != "running"]
    return state, [f"service not running: {s} ({state.get(s)})" for s in missing]


def record(result: dict, commit: str, evidence: Path = None) -> None:
    evidence = evidence or EVIDENCE
    doc = json.loads(evidence.read_text()) if evidence.is_file() else {"format": FORMAT, "checks": {}, "runs": []}
    stamped = {"at": datetime.now(timezone.utc).isoformat(), "commit": commit, **result}
    doc["runs"].append(stamped)
    for i in result["ids"]:
        doc["checks"][i] = {"at": stamped["at"], "check": result["check"], "pass": result["pass"],
                            "reasons": result["reasons"]}
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")


def main(argv=None, runner=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("check", choices=("health", "shadow", "act", "learn", "controller-down", "burst", "resume"))
    ap.add_argument("--last-session", action="store_true")
    ap.add_argument("--resume-check", action="store_true")
    ap.add_argument("--evidence", type=Path, default=None,
                    help="record into this file instead of phase15v2_lab.json (agent v2 Stage 4: mc_v2_stage4_lab.json)")
    args = ap.parse_args(argv)
    evidence = (args.evidence if args.evidence is None or args.evidence.is_absolute() else ROOT / args.evidence)
    check = "resume" if args.check == "learn" and args.resume_check else args.check
    if check in SESSION_CHECKS and not args.last_session:
        ap.error(f"{args.check} needs --last-session")
    if args.inside:
        print(json.dumps(inside(check), sort_keys=True, default=str))
        return 0
    if runner is None:
        import subprocess
        runner = subprocess.run
    result = run_inside(check, runner)
    if check == "health":
        state, missing = services_running(runner)
        result["facts"]["services"] = state
        result["reasons"] += missing
        result["pass"] = not result["reasons"]
    git = runner(["git", "rev-parse", "--short=12", "HEAD"], capture_output=True)
    record(result, git.stdout.decode().strip(), evidence)
    for line in json.dumps(result["facts"], indent=1, sort_keys=True, default=str).splitlines()[:60]:
        print(line)
    print(f"{' '.join(result['ids'])} recorded in {(evidence or EVIDENCE).relative_to(ROOT)}")
    print("PASS" if result["pass"] else "FAIL: " + "; ".join(result["reasons"]))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
