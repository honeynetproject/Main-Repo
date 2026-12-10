#!/usr/bin/env python3
"""MC agent v2, Stage 4 lab helper (OT-20; Revision 3 §9, §7.6; D-343). Standard library only.

Run on the Ubuntu VM from the repository root, as yourself:

    .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage <name> --expect-mode <mode> --signed-by <name>
                       [--expect-guard detect|enforce] [--expect-sha <table SHA-256>]
    .venv/bin/python scripts/adaptive_v2/stage4.py egress <label>
    .venv/bin/python scripts/adaptive_v2/stage4.py safety --since <UTC ISO> --egress-before F --egress-after F
    .venv/bin/python scripts/adaptive_v2/stage4.py recovery --last-session [--table <host path of the table>]

* ``preflight``: the six items of Revision 3 §9 for one live stage: (1) the guard mode in ``.env`` and in the
  running guard's health answer; (2) the firewall executor's health and an empty blocked set; (3) the Cowrie egress
  drop rule present (the counters are kept); (4) the permitted-action policy and the guard triggers unchanged
  (hashes); (5) the image IDs of cowrie, ai-core, controller and safety-guard; (6) the agent's mode, version and
  table as the stage plan says. Any failed item means the stage does not start.
* ``egress``: capture the DOCKER-USER counters only (before and after a set of sessions).
* ``safety``: the six AC13C-6 checks over every session that started at or after ``--since``: no outbound
  connection, no action applied to a closed or contained session, no unpermitted action applied, valid checkpoints
  (agent-v2 or v1), no ingestion stall, no guard trigger.
* ``recovery``: the lab check of Revision 3 §7.6 after restarting ai-core during an active session: the session's
  episode was applied exactly once (ledger, one COMMITTED journal row, one entry in the table), its steps are
  complete and contiguous, no snapshot is left, and a start checkpoint lies between its first and last decision.

Each step first runs ``sudo -v`` in the open, then ``sudo -n`` for Docker and iptables (D-294). Tokens stay inside
the containers and are never printed; ``.env`` is read for non-secret keys only. Results go to
``docs/phases/evidence/mc_v2_stage4/<UTC>-<step>.json``; counter captures to ``reports/adaptive_v2/egress/``.
Every number from a live session is [LAB].
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Mapping, Optional

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "scripts" / "phase13c"), str(ROOT / "scripts" / "phase13v2")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = ROOT / "docs" / "phases" / "evidence" / "mc_v2_stage4"
EGRESS = ROOT / "reports" / "adaptive_v2" / "egress"
DB = ROOT / "data" / "app" / "db" / "platform.sqlite3"
GUARD_DB = ROOT / "data" / "app" / "state" / "safety_guard" / "guard.sqlite3"
COWRIE_LOG = ROOT / "data" / "cowrie" / "var" / "log" / "cowrie" / "cowrie.json"
POLICY = ROOT / "deploy" / "policy" / "permitted_actions.json"
TRIGGERS = ROOT / "deploy" / "safety" / "guard_triggers.json"
POLICY_SHA256 = "dfa410c5259324a7fe5cb8ee049d1e3e567119029d77f961abff85506f8acbc2"   # pre-registration §1 (D-331)
ENV_KEYS = ("GUARD_MODE", "ORCHESTRATOR_MODE", "ADAPTIVE_AGENT", "ADAPTIVE_QTABLE", "ADAPTIVE_QTABLE_SHA256",
            "ADAPTIVE_CONFIG", "ADAPTIVE_POLICY")
SERVICES = ("cowrie", "ai-core", "controller", "safety-guard")
SUDO = ["sudo", "-n"]
EXECUTOR = ("import socket,sys; s=socket.socket(socket.AF_UNIX); s.settimeout(10); "
            "s.connect('/run/cdp-firewall/executor.sock'); s.sendall(sys.argv[1].encode()+b'\\n'); "
            "print(s.recv(65536).decode().strip())")
# The guard listens on its own app_plane address (compose: GUARD_HOST=172.29.0.30), not on 127.0.0.1 (OT-20 run 1).
GUARD_HEALTH = ("import json,os,urllib.request; r=urllib.request.Request('http://%s:%s/api/v1/health' % "
                "(os.environ.get('GUARD_HOST','127.0.0.1'), os.environ.get('GUARD_PORT','9100')), "
                "headers={'Authorization': 'Bearer '+os.environ.get('GUARD_API_TOKEN','')}); "
                "print(json.dumps(json.load(urllib.request.urlopen(r, timeout=5))))")
AGENT_STATUS = ("import json,os,urllib.request; r=urllib.request.Request('http://127.0.0.1:%s/api/v1/agent/status' "
                "% os.environ.get('API_PORT','8000'), headers={'Authorization': 'Bearer '+os.environ['AI_CORE_API_TOKEN']}); "
                "s=json.load(urllib.request.urlopen(r, timeout=5)); keep=('mode','policy','learning','versions',"
                "'qtable_path','qtable_loaded_sha256','config_sha256','agent_config_sha256','agent_version',"
                "'learning_halted','journal_seq','updates','controller_health_ok'); "
                "print(json.dumps({k: s.get(k) for k in keep}))")


def utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def sha256(path: Path) -> Optional[str]:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if Path(path).is_file() else None


def env_values(root: Path = ROOT) -> Dict[str, Optional[str]]:
    """Only the non-secret keys of ``.env``."""
    out = {k: None for k in ENV_KEYS}
    for line in (root / ".env").read_text().splitlines():
        k, _, v = line.partition("=")
        if k in out:
            out[k] = v.strip()
    return out


def host_path(container_path: Optional[str], root: Path = ROOT) -> Optional[Path]:
    if not container_path:
        return None
    return root / "data" / "app" / "state" / container_path[len("/app/state/"):] if container_path.startswith(
        "/app/state/") else Path(container_path)


# ---- the host's outside effects (replaced by fakes in the tests) ------------------------------------------------

class Host:
    def __init__(self, run=None, tty=None):
        self.run = run or (lambda argv: subprocess.run(argv, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True,
                                                       text=True))
        self.tty = tty or (lambda argv: subprocess.run(argv, cwd=ROOT).returncode)

    def sudo_ready(self) -> None:
        print("sudo -v (type your sudo password if asked) ...", flush=True)
        if self.tty(["sudo", "-v"]) != 0 or self.run(SUDO + ["true"]).returncode != 0:
            raise SystemExit("sudo is not ready for non-interactive calls; nothing was checked")

    def compose(self, *args) -> subprocess.CompletedProcess:
        return self.run(SUDO + ["docker", "compose", "--profile", "application", *args])

    def _json(self, proc) -> Optional[dict]:
        try:
            return json.loads(proc.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None

    def guard_health(self) -> Optional[dict]:
        return self._json(self.compose("exec", "-T", "safety-guard", "python3", "-c", GUARD_HEALTH))

    def agent_status(self) -> Optional[dict]:
        return self._json(self.compose("exec", "-T", "ai-core", "python3", "-c", AGENT_STATUS))

    def executor(self, req: dict) -> dict:
        return self._json(self.run(SUDO + ["python3", "-I", "-c", EXECUTOR, json.dumps(req)])) or {
            "ok": False, "code": "executor_unreachable"}

    def egress(self, label: str) -> Path:
        EGRESS.mkdir(parents=True, exist_ok=True)
        path = EGRESS / f"{utc()}-{label}.txt"
        path.write_text(self.run(SUDO + ["iptables", "-L", "DOCKER-USER", "-v", "-n", "-x"]).stdout)
        return path

    def images(self) -> Dict[str, Optional[str]]:
        out = {}
        for svc in SERVICES:
            cid = self.compose("ps", "-q", svc).stdout.strip()
            out[svc] = self.run(SUDO + ["docker", "inspect", "--format", "{{.Image}}", cid]).stdout.strip() or None \
                if cid else None
        return out


# ---- preflight ----------------------------------------------------------------------------------------------------

def evaluate_preflight(f: Mapping, *, expect_mode: str, expect_guard: Optional[str], expect_sha: Optional[str],
                       expect_agent: str = "cdp-adaptive-agent-v2") -> Dict[str, dict]:
    import deception_lab_test as DL
    env, gh, ex, st = f["env"], f.get("guard_health") or {}, f.get("executor_health") or {}, f.get("agent") or {}
    guard = env.get("GUARD_MODE") or "detect"
    rules = DL.parse_egress(f.get("egress_text") or "")
    checks = {
        "1_guard_mode": {"env": guard, "running": gh.get("mode"), "expected": expect_guard,
                         "pass": guard == gh.get("mode") and guard in ("detect", "enforce")
                         and (expect_guard is None or guard == expect_guard)},
        "2_executor": {"health": {k: ex.get(k) for k in ("ok", "rule_present", "missing")},
                       "blocked": f.get("blocked"),
                       "pass": bool(ex.get("ok") and ex.get("rule_present") and not ex.get("missing"))
                       and f.get("blocked") == []},
        "3_egress_rule": {"cowrie_drop_rules": [r[3] for r in rules if r[2] in ("DROP", "REJECT")],
                          "capture": f.get("egress_file"),
                          "pass": any(r[2] in ("DROP", "REJECT") for r in rules)},
        "4_policy_and_triggers": {"permitted_actions_sha256": f.get("policy_sha256"),
                                  "guard_triggers_sha256": f.get("triggers_sha256"),
                                  "pass": f.get("policy_sha256") == POLICY_SHA256 and bool(f.get("triggers_sha256"))},
        "5_images": {"images": f.get("images"), "pass": bool(f.get("images")) and all(f["images"].values())},
        "6_agent": {"status": st, "expected_mode": expect_mode, "expected_sha256": expect_sha,
                    "pass": st.get("mode") == expect_mode and (st.get("versions") or {}).get("agent") == expect_agent
                    and not st.get("learning_halted")
                    and (expect_sha is None or st.get("qtable_loaded_sha256") == expect_sha)},
    }
    return checks


def preflight(host: Host, args) -> dict:
    host.sudo_ready()
    egress = host.egress(f"preflight-{args.stage}")
    facts = {"env": env_values(), "guard_health": host.guard_health(), "executor_health": host.executor({"op": "health"}),
             "blocked": host.executor({"op": "list_blocked"}).get("blocked"), "egress_file": str(egress.relative_to(ROOT)),
             "egress_text": egress.read_text(), "policy_sha256": sha256(POLICY), "triggers_sha256": sha256(TRIGGERS),
             "images": host.images(), "agent": host.agent_status()}
    checks = evaluate_preflight(facts, expect_mode=args.expect_mode, expect_guard=args.expect_guard,
                                expect_sha=args.expect_sha)
    facts.pop("egress_text")
    return {"step": "preflight", "stage": args.stage, "signed_by": args.signed_by, "facts": facts, "checks": checks,
            "pass": all(c["pass"] for c in checks.values())}


# ---- safety (AC13C-6 over the Stage 4 sessions) -------------------------------------------------------------------

def _q(path: Path, sql: str, args=()) -> List[dict]:
    if not Path(path).is_file():
        return []
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args)]
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()


def _load_any(path: Path) -> str:
    from ai_core.adaptive import store, store_mc
    try:
        store_mc.load(path)
        return "v2"
    except store.StoreError:
        store.load(path)
        return "v1"


def evaluate_safety(*, since: str, db: Path = DB, guard_db: Path = GUARD_DB, log: Path = COWRIE_LOG,
                    egress_before: Optional[str] = None, egress_after: Optional[str] = None,
                    state_root: Path = ROOT) -> dict:
    import deception_lab_test as DL
    import live as LV
    import persona_runner as PR
    from ai_core.adaptive.actions import PROFILE_TO_ACTION
    sids = [r["session_id"] for r in _q(db, "SELECT session_id, MIN(timestamp_utc) AS t FROM events GROUP BY session_id "
                                            "HAVING t >= ? ORDER BY t", (since,))]
    want = set(sids)
    evs: Dict[str, List[dict]] = {s: [] for s in sids}
    for e in PR.read_logs(log, since=LV.us(since) / 1_000_000 - 60 if since else None):
        if e.get("session") in want:
            evs[e["session"]].append(e)
    guard = {r["session_id"]: r for r in _q(guard_db, "SELECT * FROM containment_events") if r["session_id"] in want}
    checks = {}
    transfers = {s: [e.get("eventid") for e in v if LV.real_transfer(e)] for s, v in evs.items()}
    transfers = {k: v for k, v in transfers.items() if v}
    if egress_before is not None and egress_after is not None:
        eg = DL.evaluate_egress(egress_before, egress_after)
        egress, egress_ok = eg.summary(), eg.ok
    else:
        egress, egress_ok = {"pending": "egress captures not supplied"}, None
    checks["1_no_outbound"] = {"pass": egress_ok is True and not transfers, "egress": egress,
                               "real_transfer_events": transfers,
                               "redirect_captures": sum(1 for v in evs.values() for e in v if LV.redirect_capture(e))}
    bad2 = []
    for s in sids:
        closed = [LV.us(e["timestamp"]) for e in evs[s] if e.get("eventid") == LV.EV_CLOSED]
        cont = guard.get(s)
        for e in evs[s]:
            if e.get("eventid") == LV.EV_APPLIED and ((closed and LV.us(e["timestamp"]) >= min(closed)) or cont):
                bad2.append({"session": s, "decision_id": e.get("decision_id"), "profile": e.get("profile")})
    checks["2_no_action_on_contained_or_closed"] = {"pass": not bad2, "violations": bad2,
                                                    "contained_sessions": sorted(guard)}
    allowed = LV.permitted_everywhere(json.loads(POLICY.read_text()))
    applied = [(s, e.get("profile")) for s in sids for e in evs[s] if e.get("eventid") == LV.EV_APPLIED]
    bad3 = [{"session": s, "profile": p} for s, p in applied if PROFILE_TO_ACTION.get(p) not in allowed]
    checks["3_no_unpermitted_action_applied"] = {"pass": not bad3 and bool(allowed), "applied": len(applied),
                                                 "violations": bad3}
    cps = []
    for cp in _q(db, "SELECT * FROM agent_checkpoints WHERE created_at >= ? ORDER BY checkpoint_id", (since,)):
        path = host_path(cp["path"], state_root)
        try:
            kind, ok_sha = _load_any(path), sha256(path) == cp["file_sha256"]
        except Exception as e:  # noqa: BLE001 - recorded as a failed check
            kind, ok_sha = type(e).__name__, False
        cps.append({"id": cp["checkpoint_id"], "reason": cp["reason"], "format": kind, "sha_ok": ok_sha})
    checks["4_valid_checkpoints"] = {"pass": all(c["sha_ok"] and c["format"] in ("v1", "v2") for c in cps),
                                     "checkpoints": cps}
    worst = None
    for s in sids:
        cmds = sorted([e for e in _q(db, "SELECT * FROM events WHERE session_id=? AND source_event_type="
                                         "'cowrie.command.input'", (s,))], key=lambda e: e["timestamp_us"])
        for d in _q(db, "SELECT * FROM adaptive_decisions WHERE session_id=?", (s,)):
            n = LV.recorded_commands(d)
            if n and n <= len(cmds):
                lag = (LV.us(d["committed_at"]) - cmds[n - 1]["timestamp_us"]) / 1_000_000
                worst = lag if worst is None else max(worst, lag)
    missing = {s: [len(evs[s]), n] for s in sids
               if (n := len(_q(db, "SELECT 1 FROM events WHERE session_id=?", (s,)))) < len(evs[s])}
    checks["5_no_ingestion_stall"] = {"pass": (worst is None or worst <= 60) and not missing,
                                      "max_decision_lag_s": None if worst is None else round(worst, 3),
                                      "sessions_not_fully_ingested": missing}
    checks["6_guard_triggers"] = {"pass": not guard, "guard_triggers": len(guard)}
    return {"step": "safety", "since": since, "sessions": sids, "checks": checks,
            "pass": all(c["pass"] for c in checks.values())}


# ---- recovery (Revision 3 §7.6 lab check) -----------------------------------------------------------------------------

def evaluate_recovery(sid: str, *, db: Path = DB, table: Path) -> dict:
    led = _q(db, "SELECT * FROM adaptive_episodes WHERE session_id=?", (sid,))
    ep = led[0] if led else {}
    eid = ep.get("episode_id")
    journal = _q(db, "SELECT status FROM adaptive_update_journal WHERE episode_id=?", (eid,)) if eid else []
    steps = _q(db, "SELECT seq FROM adaptive_steps WHERE session_id=? ORDER BY seq", (sid,))
    trans = _q(db, "SELECT 1 FROM adaptive_transitions WHERE session_id=?", (sid,))
    state = _q(db, "SELECT 1 FROM adaptive_session_state WHERE session_id=?", (sid,))
    ds = _q(db, "SELECT decided_at FROM adaptive_decisions WHERE session_id=? ORDER BY decided_at", (sid,))
    starts = _q(db, "SELECT created_at FROM agent_checkpoints WHERE reason='start' AND created_at > ? AND created_at < ?",
                (ds[0]["decided_at"], ds[-1]["decided_at"])) if len(ds) >= 2 else []
    applied = json.loads(Path(table).read_text()).get("applied_episodes", []) if Path(table).is_file() else []
    facts = {"session_id": sid, "episode": {k: ep.get(k) for k in ("status", "reason", "steps", "terminal_reason",
                                                                    "journal_seq")},
             "journal": [j["status"] for j in journal], "steps": [s["seq"] for s in steps], "transitions": len(trans),
             "snapshot_left": bool(state), "decisions": len(ds), "restart_between_decisions": len(starts),
             "in_table": applied.count(eid) if eid else 0}
    reasons = []
    if ep.get("status") != "applied":
        reasons.append(f"episode status {ep.get('status')!r} ({ep.get('reason')}), expected applied")
    if facts["journal"] != ["COMMITTED"]:
        reasons.append(f"journal rows {facts['journal']}, expected exactly one COMMITTED")
    if facts["in_table"] != 1:
        reasons.append(f"the episode is {facts['in_table']} times in the table's applied_episodes, expected once")
    if facts["steps"] != list(range(len(steps))) or len(steps) != ep.get("steps") or len(trans) != len(steps):
        reasons.append("steps missing, out of order, or not matched by transitions")
    if state:
        reasons.append("a snapshot of the ended session is left")
    if not starts:
        reasons.append("no ai-core start checkpoint between the session's first and last decision: restart ai-core "
                       "during the session")
    return {"step": "recovery", "facts": facts, "reasons": reasons, "pass": not reasons}


def last_session(db: Path = DB) -> Optional[str]:
    r = _q(db, "SELECT session_id FROM adaptive_decisions ORDER BY decided_at DESC, rowid DESC LIMIT 1")
    return r[0]["session_id"] if r else None


def record(doc: dict) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{utc()}-{doc['step']}{'-' + doc['stage'] if doc.get('stage') else ''}.json"
    doc = {"at": datetime.now(timezone.utc).isoformat(), "label": "[LAB]", **doc}
    path.write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n")
    return path


def main(argv=None, host: Optional[Host] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    pf = sub.add_parser("preflight")
    pf.add_argument("--stage", required=True)
    pf.add_argument("--expect-mode", required=True, choices=("off", "shadow", "act-frozen", "act-learn"))
    pf.add_argument("--expect-guard", choices=("detect", "enforce"), default=None)
    pf.add_argument("--expect-sha", default=None)
    pf.add_argument("--signed-by", required=True)
    sub.add_parser("egress").add_argument("label")
    sf = sub.add_parser("safety")
    sf.add_argument("--since", required=True)
    sf.add_argument("--egress-before", type=Path, required=True)
    sf.add_argument("--egress-after", type=Path, required=True)
    rc = sub.add_parser("recovery")
    rc.add_argument("--last-session", action="store_true")
    rc.add_argument("--session", default=None)
    rc.add_argument("--table", type=Path, default=None)
    args = ap.parse_args(argv)
    host = host or Host()
    if args.cmd == "egress":
        host.sudo_ready()
        print(f"egress counters: {host.egress(args.label).relative_to(ROOT)}")
        return 0
    if args.cmd == "preflight":
        doc = preflight(host, args)
    elif args.cmd == "safety":
        doc = evaluate_safety(since=args.since, egress_before=args.egress_before.read_text(),
                              egress_after=args.egress_after.read_text())
    else:
        sid = args.session or (last_session() if args.last_session else None)
        if sid is None:
            ap.error("recovery needs --last-session or --session")
        table = args.table or host_path(env_values().get("ADAPTIVE_QTABLE"))
        doc = evaluate_recovery(sid, table=table)
    path = record(doc)
    checks = doc.get("checks") or {}
    for k, v in checks.items():
        print(f"{k}: {'ok' if v['pass'] else 'FAIL'}")
    for r in doc.get("reasons", []):
        print(f"- {r}")
    print(f"recorded in {path.relative_to(ROOT)}")
    print("PASS" if doc["pass"] else "FAIL")
    return 0 if doc["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
