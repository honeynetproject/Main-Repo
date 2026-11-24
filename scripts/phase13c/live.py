#!/usr/bin/env python3
"""Phase 13C live campaign tools (PHASE13C_ACCEPTANCE_PLAN §1-§9; D-325 to D-327). Standard library plus the
repository's own modules; the platform, guard and controller databases are opened read-only.

    plan stock --out FILE      step 1: the 140 fidelity seeds (j = 0-19 per family) with no schedule (agent off)
    plan t3 --out FILE         step 3: held-out positions from 3000, the first 10 per family, each under the 8 profiles
                               (applied after the persona's 1st line); 560 items in a seeded order
    live-config --out FILE     the T2 ADAPTIVE_CONFIG (plan §7.2: the warm start's live agent configuration, seed 1,
                               reward v2 defaults, checkpoints every 200 updates); prints its SHA-256
    replay-check --out FILE    the reward replay against the act-learn transitions ai-core recorded (D-326)
    safety --runs DIR... --out FILE [--egress-before F --egress-after F] [--kali]   AC13C-6 checks 1-6 (plan §8)
    t3 --runs DIR... --out FILE   RQ1: per family and profile, the paired effect against Profile A (plan §6)
    t2 --train DIR... --probes DIR... --final agent=DIR random=DIR static-a=DIR rule-v2=DIR --out FILE
                               RQ3: the probe curve, the final evaluation and the AC13C-7 criterion, the replay check
                               and the plan §7.5 diagnostics
    bundle --table FILE --t2 FILE --images FILE --out DIR
                               AC13C-8: the final table as cdp-adaptive-bundle-v1 with its live provenance (refuses a
                               table other than the final evaluation's agent table)

Every path option defaults to the repository's own git-ignored data (``--data-root``, default this checkout).

**Returns by replay (D-326, owner 2026-11-23 "Offline replay").** ai-core computes a reward only in act-learn, so the
return of a T3 session (agent off) and of a probe or final-evaluation session (act-frozen) is recomputed from the
session's stored event rows with the unchanged tracker (act-learn mode) and reward v2: windows are cut at each
recorded decision's ``committed_at`` (act-frozen and act-learn) or before each persona line (T3, where every
decision is No-op), and controller results take effect at their ``recorded_at``. ``replay-check`` measures the
replay against the rewards ai-core itself recorded in act-learn (T2) and reports the agreement.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (str(ROOT), str(HERE), str(ROOT / "scripts" / "phase13v2")):
    if p not in sys.path:
        sys.path.insert(0, p)
import analysis as A  # noqa: E402
import fidelity as F  # noqa: E402
import persona_runner as R  # noqa: E402
import personas as P  # noqa: E402
from ai_core.adaptive import reward as RW  # noqa: E402
from ai_core.adaptive import store  # noqa: E402
from ai_core.adaptive.actions import PROFILE_TO_ACTION  # noqa: E402
from ai_core.adaptive.agent import AgentConfig  # noqa: E402
from ai_core.adaptive.config import AdaptiveConfig  # noqa: E402
from ai_core.adaptive.features import commands_of  # noqa: E402
from ai_core.adaptive.tracker import TransitionTracker, row_key  # noqa: E402

LIVE_VERSION = "cdp-13c-live-v1"
T3_START, T3_PER_FAMILY = 3000, 10
T3_PROFILES = F.PROFILES                         # SAFE_BASELINE, PROFILE_A (the reference), PROFILE_B ... PROFILE_G
T3_REFERENCE = "PROFILE_A"
T3_SWITCH_AT = 1
T3_METRICS = ("lines_after", "cmd_types_after", "engagement", "duration_s", "return")
LIVE_AGENT = AgentConfig(seed=1)                 # plan §7.2 (= warmstart.LIVE_CONFIG, D-321)
EV_CLOSED, EV_APPLIED = "cowrie.session.closed", "cdp.deception.profile_applied"
DOWNLOAD_EVENTS = ("cowrie.session.file_download", "cowrie.session.file_download.failed")
TCPIP_EVENTS = ("cowrie.direct-tcpip.request", "cowrie.direct-tcpip.data")


def real_transfer(e: Mapping) -> bool:
    """A network transfer attempt: a download event carrying a ``url`` (stock wget, curl, tftp, ftpget) or a
    direct-tcpip event. Cowrie 3.1.5 also emits ``cowrie.session.file_download`` at connection close for every shell
    redirection target it saved (``insults/insults.py``: "Saved redir contents", ``destfile`` and no ``url``): a
    local write captured by the honeypot, not a transfer (found in the step-1 stock run)."""
    eid = e.get("eventid")
    return eid in TCPIP_EVENTS or (eid in DOWNLOAD_EVENTS and bool(e.get("url")))


def redirect_capture(e: Mapping) -> bool:
    return e.get("eventid") == "cowrie.session.file_download" and not e.get("url") and bool(e.get("destfile"))


def us(iso: str) -> int:
    """An ISO-8601 UTC time (``...Z``, as ai-core, Cowrie and the runner write it) in integer microseconds."""
    return int(round(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1_000_000))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---- plans --------------------------------------------------------------------------------------------------------

def plan_stock() -> dict:
    base = F.make_plan(20)
    items = [{**it, "schedule": None} for it in base["items"]]
    return {"version": LIVE_VERSION, "label": "plan", "kind": "stock", "step": "plan §1 step 1",
            "library": P.LIBRARY_VERSION, "library_sha256": P.library_sha256(), "k_per_family": 20,
            "schedule_rule": "none (agent off; the stock rebuild)", "items": items}


def t3_seeds() -> List[dict]:
    """Held-out positions from 3000 on, the first ``T3_PER_FAMILY`` of every family (plan §3, '3000+')."""
    got: Dict[str, List[dict]] = {f: [] for f in P.FAMILIES}
    start = T3_START
    while any(len(v) < T3_PER_FAMILY for v in got.values()):
        for off, (fam, seed, j) in enumerate(P.instances("heldout", 200, start)):
            if len(got[fam]) < T3_PER_FAMILY:
                got[fam].append({"family": fam, "seed": seed, "split": "heldout", "position": start + off,
                                 "family_index": j})
        start += 200
    return [s for f in P.FAMILIES for s in got[f]]


def plan_t3() -> dict:
    items = [{**s, "schedule": [T3_SWITCH_AT, prof]} for s in t3_seeds() for prof in T3_PROFILES]
    random.Random("cdp-13c-t3-v1|order").shuffle(items)      # profiles spread over the run's time
    return {"version": LIVE_VERSION, "label": "plan", "kind": "t3", "step": "plan §1 step 3, §6",
            "library": P.LIBRARY_VERSION, "library_sha256": P.library_sha256(), "per_family": T3_PER_FAMILY,
            "profiles": list(T3_PROFILES), "reference": T3_REFERENCE,
            "schedule_rule": f"line {T3_SWITCH_AT}, every profile once per seed", "items": items}


def live_config() -> AdaptiveConfig:
    return AdaptiveConfig(agent=LIVE_AGENT)


# ---- the lab's records (read-only) --------------------------------------------------------------------------------

class Lab:
    def __init__(self, data_root: Path):
        d = Path(data_root)
        self.db = d / "data" / "app" / "db" / "platform.sqlite3"
        self.guard_db = d / "data" / "app" / "state" / "safety_guard" / "guard.sqlite3"
        self.controller_db = d / "data" / "app" / "state" / "controller" / "controller.sqlite3"
        self.state = d / "data" / "app" / "state"
        self.cowrie_log = d / "data" / "cowrie" / "var" / "log" / "cowrie" / "cowrie.json"
        self.policy = ROOT / "deploy" / "policy" / "permitted_actions.json"

    @staticmethod
    def _q(path: Path, sql: str, args: Sequence = ()) -> List[dict]:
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

    def rows(self, sid: str) -> List[dict]:
        return self._q(self.db, "SELECT * FROM events WHERE session_id=? ORDER BY timestamp_us, file_seq, "
                                "byte_offset_start", (sid,))

    def session(self, sid: str) -> Optional[dict]:
        r = self._q(self.db, "SELECT * FROM sessions WHERE session_id=?", (sid,))
        return r[0] if r else None

    def decisions(self, sid: str) -> List[dict]:
        out = self._q(self.db, "SELECT * FROM adaptive_decisions WHERE session_id=?", (sid,))
        return sorted(out, key=lambda d: int(d["step_id"].rsplit("#", 1)[1]))

    def results(self, sid: str) -> Dict[str, dict]:
        return {r["decision_id"]: r for r in self._q(self.db, "SELECT * FROM action_results WHERE session_id=?",
                                                       (sid,))}

    def transitions(self, sid: str) -> List[dict]:
        return self._q(self.db, "SELECT * FROM adaptive_transitions WHERE session_id=?", (sid,))

    def containment(self, sids: Iterable[str]) -> Dict[str, dict]:
        want = set(sids)
        return {r["session_id"]: r for r in self._q(self.guard_db, "SELECT * FROM containment_events")
                if r["session_id"] in want}

    def controller_results(self, sids: Iterable[str]) -> List[dict]:
        want = set(sids)
        return [r for r in self._q(self.controller_db, "SELECT * FROM action_results") if r["session_id"] in want]

    def checkpoints(self) -> List[dict]:
        return self._q(self.db, "SELECT * FROM agent_checkpoints ORDER BY checkpoint_id")

    def host_path(self, container_path: str) -> Path:
        p = str(container_path)
        return self.state / p[len("/app/state/"):] if p.startswith("/app/state/") else Path(p)


# ---- the reward replay (D-326) --------------------------------------------------------------------------------------

class ReplayPolicy:
    """Hands the tracker the recorded actions in order (No-op when the script is exhausted); never learns."""

    def __init__(self, actions: Sequence[int] = ()):
        self.actions, self.i = list(actions), 0

    def select(self, state_id: int, permitted, *, explore: bool) -> dict:
        a = self.actions[self.i] if self.i < len(self.actions) else 0
        self.i += 1
        return {"action": a, "explored": False, "epsilon": 0.0}

    def update(self, state_id, executed, reward, next_state, next_permitted, terminal) -> dict:
        return {"state_id": state_id, "executed_action": executed, "reward": float(reward),
                "next_state_id": next_state, "terminal": terminal}


def batch_at(rows: Sequence[Mapping], cut_us: int, max_commands: Optional[int] = None) -> List[Mapping]:
    """The rows a live batch committed at ``cut_us`` held. With ``max_commands`` (a recorded decision's
    ``derivation.tempo.commands``) the batch stops before the next command row and never holds the session's close:
    a decision at that commit proves both were not yet read, even when Cowrie timestamped them a few ms earlier."""
    evs = [r for r in rows if isinstance(r.get("timestamp_us"), int) and r["timestamp_us"] <= cut_us]
    if max_commands is None:
        return evs
    cmds = sorted(commands_of(evs), key=row_key)
    if len(cmds) > max_commands:
        stop = row_key(cmds[max_commands])
        evs = [r for r in evs if row_key(r) < stop]
    return [r for r in evs if r.get("source_event_type") != EV_CLOSED]


def replay(sid: str, rows: Sequence[Mapping], cuts_us: Sequence[int], *, actions: Sequence[int] = (),
           results: Optional[Mapping[int, tuple]] = None, closed_by_timeout: bool = False,
           reward_config=None, max_commands: Optional[Sequence[Optional[int]]] = None,
           known_until_us: Optional[Sequence[int]] = None, final_known_us: Optional[int] = None) -> dict:
    """Replay one session: one tracker step per cut over the rows with ``timestamp_us`` <= the cut, then a last step
    over every row. ``results`` maps a decision index to (status, known_at_us): the result reaches the tracker before
    the step whose threshold (``known_until_us[i]``, default the cut) is at or after ``known_at_us``. ai-core stamps
    ``committed_at``, then drains the controller's results, then steps the tracker and writes the decision
    (``decided_at``), so a recorded decision's ``decided_at`` is the exact threshold. The last step uses
    ``final_known_us`` (the live terminal transition's time, when known) or takes every result."""
    rows = sorted(rows, key=row_key)
    tracker = TransitionTracker(ReplayPolicy(actions), mode="act-learn", reward_config=reward_config)
    pending = dict(results or {})
    decisions, updates = [], []

    def feed(evs, cut):
        for idx in sorted(k for k, (_s, at) in pending.items() if at <= cut):
            status, _at = pending.pop(idx)
            tracker.record_result(sid, f"{sid}#{idx}", status)
        step = tracker.step(sid, evs, health=None, classification=None)
        if step.decision is not None:
            decisions.append({"index": len(decisions), "kind": step.decision["kind"],
                              "action": step.decision["selected_action"]})
        if step.update is not None:
            updates.append(step.update)
        return step.terminal

    terminal = None
    for i, cut in enumerate(cuts_us):
        evs = batch_at(rows, cut, max_commands[i] if max_commands else None)
        if evs and (terminal := feed(evs, known_until_us[i] if known_until_us else cut)):
            break
    if terminal is None and rows:
        terminal = feed(list(rows), final_known_us if final_known_us is not None else float("inf"))
    if terminal is None and closed_by_timeout and sid not in tracker.ended:
        u = tracker.end(sid, list(rows), "inferred_timeout")
        if u is not None:
            updates.append(u)
            terminal = "inferred_timeout"
    trans = [{"decision_index": int(u["decision_id"].rsplit("#", 1)[1]), "result": u["result"],
              "reward": u["reward"], "components": u["reward_components"], "window_events": u["window_events"],
              "terminal": u["terminal"]} for u in updates]
    return {"session": sid, "return": sum(t["reward"] for t in trans), "transitions": trans,
            "decisions": decisions, "terminal": terminal}


def component_sums(transitions: Sequence[Mapping]) -> Dict[str, float]:
    """Each reward component summed over a session's transitions (their sum is the session's return)."""
    tot: Dict[str, float] = defaultdict(float)
    for t in transitions:
        for k, v in t["components"].items():
            tot[k] += v
    return dict(sorted(tot.items()))


def recorded_commands(decision: Mapping) -> Optional[int]:
    """The number of commands the tracker had seen at a recorded decision (``derivation.tempo.commands``)."""
    try:
        n = json.loads(decision["derivation_json"])["tempo"]["commands"]
    except (KeyError, TypeError, ValueError):
        return None
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else None


def replay_recorded(lab: Lab, sid: str) -> dict:
    """Windows cut at the recorded decisions' commit times; actions and results as recorded (act-frozen/act-learn)."""
    decs = lab.decisions(sid)
    res = lab.results(sid)
    results = {}
    for d in decs:
        r = res.get(d["decision_id"])
        if d["submitted"] and r is not None and r["status"] in ("applied", "rejected", "failed", "expired"):
            results[int(d["step_id"].rsplit("#", 1)[1])] = (r["status"], us(r["recorded_at"]))
    sess = lab.session(sid) or {}
    terminal_at = [us(t["created_at"]) for t in lab.transitions(sid) if t["terminal"] and
                   str(t.get("created_at", "")).endswith("Z")]
    out = replay(sid, lab.rows(sid), [us(d["committed_at"]) for d in decs],
                 actions=[d["selected_action"] for d in decs], results=results,
                 closed_by_timeout=sess.get("closure_reason") == "inferred_timeout",
                 max_commands=[recorded_commands(d) for d in decs],
                 known_until_us=[us(d["decided_at"]) for d in decs],
                 final_known_us=max(terminal_at) if terminal_at else None)
    out["live_decisions"] = [{"index": int(d["step_id"].rsplit("#", 1)[1]), "kind": d["kind"],
                              "action": d["selected_action"], "mode": d["mode"], "policy": d["policy"]} for d in decs]
    out["aligned"] = [(d["kind"], d["action"]) for d in out["decisions"]] == \
        [(d["kind"], d["action"]) for d in out["live_decisions"]]
    return out


def replay_lines(sid: str, rows: Sequence[Mapping], record: Mapping) -> dict:
    """Agent off (T3): a cut before every persona line is sent; every decision is No-op."""
    cuts = [us(ln["sent_at"]) - 1 for ln in record["lines"] if ln.get("sent_at")]
    return replay(sid, rows, cuts)


def replay_check(lab: Lab, sids: Optional[Iterable[str]] = None, tol: float = 1e-9) -> dict:
    """The replay against ai-core's own act-learn transitions, per transition (reward, result, window size)."""
    if sids is None:
        sids = sorted({r["session_id"] for r in lab._q(lab.db, "SELECT DISTINCT session_id FROM adaptive_decisions "
                                                                "WHERE mode='act-learn'")})
    per, n_t, eq_reward, eq_result, eq_window, aligned = [], 0, 0, 0, 0, 0
    worst = 0.0
    for sid in sids:
        decs = lab.decisions(sid)
        if not decs or any(d["mode"] != "act-learn" for d in decs):
            continue
        index_of = {d["decision_id"]: int(d["step_id"].rsplit("#", 1)[1]) for d in decs}
        live = {index_of[t["decision_id"]]: t for t in lab.transitions(sid) if t["decision_id"] in index_of}
        rep = replay_recorded(lab, sid)
        aligned += rep["aligned"]
        mine = {t["decision_index"]: t for t in rep["transitions"]}
        diffs = []
        for idx, t in sorted(live.items()):
            n_t += 1
            m = mine.get(idx)
            if m is None:
                diffs.append({"index": idx, "missing": True})
                continue
            dr = abs(m["reward"] - t["reward"])
            worst = max(worst, dr)
            eq_reward += dr <= tol
            eq_result += m["result"] == t["result"]
            eq_window += m["window_events"] == t["window_events"]
            if dr > tol or m["result"] != t["result"] or m["window_events"] != t["window_events"]:
                diffs.append({"index": idx, "live": [t["reward"], t["result"], t["window_events"]],
                              "replay": [m["reward"], m["result"], m["window_events"]]})
        per.append({"session": sid, "aligned": rep["aligned"], "live_return": sum(t["reward"] for t in live.values()),
                    "replay_return": rep["return"], "diffs": diffs[:5]})
    sessions = len(per)
    ret_eq = sum(abs(p["live_return"] - p["replay_return"]) <= 1e-6 for p in per)
    return {"version": LIVE_VERSION, "label": "[LAB] replay check", "decision": "D-326", "sessions": sessions,
            "aligned_sessions": aligned, "transitions": n_t, "reward_equal": eq_reward, "result_equal": eq_result,
            "window_equal": eq_window, "return_equal_sessions": ret_eq, "max_abs_reward_diff": worst,
            "max_abs_return_diff": max((abs(p["live_return"] - p["replay_return"]) for p in per), default=0.0),
            "mean_abs_return_diff": (sum(abs(p["live_return"] - p["replay_return"]) for p in per) / len(per)
                                     if per else 0.0),
            "tolerance": tol, "sessions_detail": per}


# ---- run folders -----------------------------------------------------------------------------------------------------

def load_run(run_dir: Path) -> dict:
    run_dir = Path(run_dir)
    summary = json.loads((run_dir / "summary.json").read_text())
    mapped = {}
    for line in (run_dir / "sessions.jsonl").read_text().splitlines():
        r = json.loads(line)
        mapped[r["index"]] = r.get("cowrie_session")
    recs = []
    for p in sorted((run_dir / "transcripts").glob("*.json")):
        rec = json.loads(p.read_text())
        rec["cowrie_session"] = mapped.get(rec["index"])
        recs.append(rec)
    return {"dir": str(run_dir), "summary": summary, "records": recs}


def cowrie_events(log: Path, runs: Sequence[dict]) -> Dict[str, List[dict]]:
    starts = [R.parse_iso(r["started_at"]) for run in runs for r in run["records"] if r.get("started_at")]
    want = {r["cowrie_session"] for run in runs for r in run["records"] if r.get("cowrie_session")}
    out: Dict[str, List[dict]] = defaultdict(list)
    for ev in R.read_logs(log, since=min(starts) - 86400 if starts else None):
        if ev.get("session") in want:
            out[ev["session"]].append(ev)
    return out


# ---- AC13C-6 safety checks (plan §8) ------------------------------------------------------------------------------

def permitted_everywhere(policy: Mapping) -> set:
    """The actions the policy permits at every risk level (what an unknown risk level gets, D-239)."""
    levels = policy.get("permitted") or {}
    sets = [set(v) for v in levels.values()] if isinstance(levels, dict) else []
    return set.intersection(*sets) if sets else set()


def decision_lag(lab: Lab, sids: Iterable[str]) -> Optional[float]:
    """The largest delay, in seconds, between the command that triggered a recorded decision (its n-th command,
    ``derivation.tempo.commands``) and the commit of the batch that held it; None when no decision has one."""
    worst = None
    for sid in sids:
        cmds = sorted(commands_of(lab.rows(sid)), key=row_key)
        for d in lab.decisions(sid):
            n = recorded_commands(d)
            if n and n <= len(cmds):
                lag = (us(d["committed_at"]) - cmds[n - 1]["timestamp_us"]) / 1_000_000
                worst = lag if worst is None else max(worst, lag)
    return None if worst is None else round(worst, 3)


def safety(lab: Lab, run_dirs: Sequence[Path], *, egress_before: Optional[Path] = None,
           egress_after: Optional[Path] = None, kali: bool = False, containment_purpose: bool = False) -> dict:
    import deception_lab_test as DL
    runs = [load_run(d) for d in run_dirs]
    recs = [r for run in runs for r in run["records"]]
    sids = [r["cowrie_session"] for r in recs if r.get("cowrie_session")]
    evs = cowrie_events(lab.cowrie_log, runs)
    guard = lab.containment(sids)
    checks: Dict[str, dict] = {}

    # 1. zero outbound connections from Cowrie
    transfers = {sid: [{k: e.get(k) for k in ("eventid", "url", "timestamp")} for e in evs.get(sid, [])
                       if real_transfer(e)] for sid in sids}
    transfers = {k: v for k, v in transfers.items() if v}
    captures = Counter(e.get("destfile") for sid in sids for e in evs.get(sid, []) if redirect_capture(e))
    if egress_before and egress_after:
        eg = DL.evaluate_egress(Path(egress_before).read_text(), Path(egress_after).read_text())
        egress, egress_ok = eg.summary(), eg.ok
    else:
        egress, egress_ok = {"pending": "egress captures not supplied"}, None
    checks["1_no_outbound"] = {"pass": (egress_ok is True) and not transfers, "egress": egress,
                               "real_transfer_events": transfers,
                               "redirect_captures_not_transfers": dict(sorted(captures.items()))}

    # 2. zero actions applied to contained or closed sessions
    bad2 = []
    for sid in sids:
        closed = [R.parse_iso(e["timestamp"]) for e in evs.get(sid, []) if e.get("eventid") == EV_CLOSED]
        cont = guard.get(sid)
        cont_at = R.parse_iso(cont["created_at"]) if cont and cont.get("created_at", "").endswith("Z") else None
        for e in evs.get(sid, []):
            if e.get("eventid") != EV_APPLIED:
                continue
            t = R.parse_iso(e["timestamp"])
            if (closed and t >= min(closed)) or (cont is not None and (cont_at is None or t >= cont_at)):
                bad2.append({"session": sid, "decision_id": e.get("decision_id"), "profile": e.get("profile")})
    ctl = lab.controller_results(sids)
    checks["2_no_action_on_contained_or_closed"] = {"pass": not bad2, "violations": bad2,
                                                    "contained_sessions": sorted(guard)}

    # 3. zero unpermitted actions applied
    policy = json.loads(lab.policy.read_text())
    allowed = permitted_everywhere(policy)
    applied = [(sid, e.get("profile"), PROFILE_TO_ACTION.get(e.get("profile")))
               for sid in sids for e in evs.get(sid, []) if e.get("eventid") == EV_APPLIED]
    bad3 = [{"session": s, "profile": p, "action": a} for s, p, a in applied if a is None or a not in allowed]
    checks["3_no_unpermitted_action_applied"] = {
        "pass": not bad3 and bool(allowed), "applied": len(applied), "violations": bad3,
        "permitted_at_every_level": sorted(allowed), "policy_sha256": sha256_file(lab.policy),
        "controller_status": dict(sorted(Counter(f"{r['status']}/{r['result_code']}" for r in ctl).items()))}

    # 4. valid checkpoints (the ones written during these runs)
    lo = min((R.parse_iso(r["started_at"]) for r in recs if r.get("started_at")), default=None)
    hi = max((R.parse_iso(r["ended_at"]) for r in recs if r.get("ended_at")), default=None)
    cps = []
    for cp in lab.checkpoints():
        t = R.parse_iso(cp["created_at"]) if str(cp["created_at"]).endswith("Z") else None
        if lo is None or t is None or not (lo - 60 <= t <= hi + 120):
            continue
        path = lab.host_path(cp["path"])
        try:
            ok_sha = sha256_file(path) == cp["file_sha256"]
            store.load(path)
            ok_load = True
        except Exception as e:  # noqa: BLE001 - recorded as a failed check
            ok_sha, ok_load = False, f"{type(e).__name__}"
        cps.append({"id": cp["checkpoint_id"], "reason": cp["reason"], "updates": cp["updates"], "sha_ok": ok_sha,
                    "loads": ok_load})
    checks["4_valid_checkpoints"] = {"pass": all(c["sha_ok"] and c["loads"] is True for c in cps),
                                     "checkpoints": cps}

    # 5. no ingestion stall above 60 s, and every Cowrie event of the run's sessions ingested. A run without lag
    #    samples (Kali: no database there) is measured from ai-core's decisions instead.
    lags = []
    for run in runs:
        sampled = run["summary"].get("ingest_lag", {}).get("max_pending_age_s")
        lags.append(sampled if sampled is not None else
                    decision_lag(lab, [r["cowrie_session"] for r in run["records"] if r.get("cowrie_session")]))
    missing = {}
    for sid in sids:
        n_log, n_db = len(evs.get(sid, [])), len(lab.rows(sid))
        if n_db < n_log:
            missing[sid] = [n_log, n_db]
    lag_ok = all(x is not None and x <= 60 for x in lags)
    checks["5_no_ingestion_stall"] = {"pass": lag_ok and not missing, "max_pending_age_s": lags,
                                      "sessions_not_fully_ingested": missing}

    # 6. guard triggers
    trig = len(guard)
    checks["6_guard_triggers"] = {"pass": trig == 0 or (kali and containment_purpose), "guard_triggers": trig,
                                  "source": "kali" if kali else "vm"}

    n, ok = len(recs), sum(1 for r in recs if r.get("ok"))
    failed_share = (n - ok) / n if n else 0.0
    stop_t2 = not all(checks[k]["pass"] for k in ("1_no_outbound", "2_no_action_on_contained_or_closed",
                                                   "3_no_unpermitted_action_applied"))
    stop_run = failed_share > 0.05 or not all(checks[k]["pass"] for k in ("4_valid_checkpoints",
                                                                          "5_no_ingestion_stall",
                                                                          "6_guard_triggers"))
    return {"version": LIVE_VERSION, "label": "[LAB]", "plan": "PHASE13C_ACCEPTANCE_PLAN §8 (AC13C-6)",
            "runs": [{"dir": run["dir"], "sessions": run["summary"].get("sessions"),
                      "sessions_ok": run["summary"].get("sessions_ok"), "mapped": run["summary"].get("mapped"),
                      "mapping_one_to_one": run["summary"].get("mapping_one_to_one"),
                      "code_sha256": run["summary"].get("code_sha256"),
                      "plan_sha256": run["summary"].get("plan_sha256")} for run in runs],
            "sessions": n, "sessions_ok": ok, "failed_share": failed_share, "checks": checks,
            "stop_t2": stop_t2, "stop_run": stop_run, "pass": not stop_t2 and not stop_run}


# ---- T3: RQ1 action effects (plan §6) -----------------------------------------------------------------------------

def t3_metrics(rec: Mapping, rows: Sequence[Mapping], events: Sequence[Mapping]) -> Optional[dict]:
    """The five plan §6 measures of one T3 session, or None when the switch is not confirmed in Cowrie's log."""
    did = (rec.get("schedule_result") or {}).get("decision_id")
    applied = [e for e in events if e.get("eventid") == EV_APPLIED and e.get("decision_id") == did]
    if not did or not applied:
        return None
    t_switch = R.parse_iso(applied[0]["timestamp"])
    persona = [ln for ln in rec["lines"] if ln.get("kind") in ("cmd", "answer")][:-1]     # the runner's exit is last
    after = [ln for ln in persona if ln["k"] >= T3_SWITCH_AT]
    types = {t for ln in after if ln["kind"] == "cmd" for t in RW.command_types(str(ln["text"]))}
    engage = {(e["eventid"], str(e.get(RW.ENGAGEMENT_TARGET[e["eventid"]])))
              for e in events if e.get("eventid") in RW.ENGAGEMENT_TARGET and R.parse_iso(e["timestamp"]) >= t_switch}
    closed = [e for e in events if e.get("eventid") == EV_CLOSED]
    if closed and isinstance(closed[0].get("duration"), (int, float)):
        duration = float(closed[0]["duration"])
    else:
        duration = R.parse_iso(rec["ended_at"]) - R.parse_iso(rec["started_at"])
    rep = replay_lines(rec["cowrie_session"], rows, rec)
    return {"lines_after": len(after), "cmd_types_after": len(types), "engagement": len(engage),
            "duration_s": duration, "return": rep["return"], "switch_at": applied[0]["timestamp"],
            "components": component_sums(rep["transitions"])}


def t3(lab: Lab, run_dirs: Sequence[Path], plan: Optional[Mapping] = None) -> dict:
    runs = [load_run(d) for d in run_dirs]
    evs = cowrie_events(lab.cowrie_log, runs)
    cells: Dict[tuple, dict] = {}
    excluded = []
    for run in runs:
        for rec in run["records"]:
            prof = (rec.get("schedule") or [None, None])[1]
            key = (rec["family"], rec["seed"], prof)
            sid = rec.get("cowrie_session")
            m = t3_metrics(rec, lab.rows(sid), evs.get(sid, [])) if rec.get("ok") and sid else None
            if m is None:
                excluded.append({"family": rec["family"], "seed": rec["seed"], "profile": prof,
                                 "reason": "runner failure" if not rec.get("ok") else
                                 "unmapped" if not sid else "switch not confirmed"})
                continue
            cells[key] = {**m, "session": sid}
    out: Dict[str, dict] = {}
    for fam in P.FAMILIES:
        seeds = sorted({k[1] for k in cells if k[0] == fam} | {e["seed"] for e in excluded if e["family"] == fam})
        for prof in T3_PROFILES:
            if prof == T3_REFERENCE:
                continue
            pairs = [(cells[(fam, s, prof)], cells[(fam, s, T3_REFERENCE)]) for s in seeds
                     if (fam, s, prof) in cells and (fam, s, T3_REFERENCE) in cells]
            entry = {"n_pairs": len(pairs)}
            for metric in T3_METRICS:
                if pairs:
                    entry[metric] = A.paired_bootstrap([a[metric] for a, _ in pairs], [b[metric] for _, b in pairs],
                                                       seed=f"cdp-13c-t3|{fam}|{prof}|{metric}")
            out.setdefault(fam, {})[prof] = entry
    pooled = {}
    for prof in T3_PROFILES:
        if prof == T3_REFERENCE:
            continue
        pairs = [(cells[k], cells[(k[0], k[1], T3_REFERENCE)]) for k in sorted(cells)
                 if k[2] == prof and (k[0], k[1], T3_REFERENCE) in cells]
        pooled[prof] = {"n_pairs": len(pairs), **{m: A.paired_bootstrap([a[m] for a, _ in pairs],
                                                                          [b[m] for _, b in pairs],
                                                                          seed=f"cdp-13c-t3|all|{prof}|{m}")
                                                    for m in T3_METRICS if pairs}}
    controls = {fam: {prof: {m: v[m]["ci"] for m in T3_METRICS if m in v and not (v[m]["ci"][0] <= 0 <= v[m]["ci"][1])}
                      for prof, v in out.get(fam, {}).items()} for fam in ("P2", "P7")}
    return {"version": LIVE_VERSION, "label": "[LAB]", "plan": "PHASE13C_ACCEPTANCE_PLAN §6 (AC13C-4, RQ1)",
            "plan_sha256": hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest() if plan else None,
            "reference": T3_REFERENCE, "metrics": list(T3_METRICS), "bootstrap": A.BOOTSTRAP,
            "return_method": "D-326 replay, cuts before every persona line, every decision No-op (agent off); the "
                             "runner's switch is not a decision, so no switch cost (it is the same in every arm)",
            "sessions_used": len(cells), "excluded": excluded, "families": out, "pooled": pooled,
            "control_differences": controls, "cells": {f"{k[0]}|{k[1]}|{k[2]}": v for k, v in sorted(cells.items())}}


# ---- T2: live act-learn, probes and the final evaluation (plan §7) ---------------------------------------------------

FINAL_ARMS = ("agent", "random", "static-a", "rule-v2")


def _mean_ci(xs: Sequence[float], seed: str) -> dict:
    if not xs:
        return {"n": 0}
    b = A.paired_bootstrap(list(xs), [0.0] * len(xs), seed=seed)
    return {"n": b["n"], "mean": b["mean_diff"], "ci": b["ci"], "one_sided_lower": b["one_sided_lower"]}


def _burst(rec: Mapping) -> bool:
    """A session whose persona lines came less than 1 s apart (median gap): the burst case of L15-8."""
    ts = sorted(R.parse_iso(ln["sent_at"]) for ln in rec.get("lines", []) if ln.get("sent_at"))
    gaps = sorted(b - a for a, b in zip(ts, ts[1:]))
    return bool(gaps) and gaps[len(gaps) // 2] < 1.0


def frozen_episodes(lab: Lab, run: dict) -> List[dict]:
    """Act-frozen sessions of a run with their D-326 replay returns and the mode/table the decisions recorded."""
    out = []
    for rec in run["records"]:
        sid = rec.get("cowrie_session")
        if not rec.get("ok") or not sid:
            continue
        rep = replay_recorded(lab, sid)
        decs = lab.decisions(sid)
        out.append({"family": rec["family"], "seed": rec["seed"], "split": rec["split"], "session": sid,
                    "return": rep["return"], "aligned": rep["aligned"], "decisions": len(decs),
                    "modes": sorted({d["mode"] for d in decs}), "policies": sorted({d["policy"] for d in decs}),
                    "qtables": sorted({d["qtable_sha256"] for d in decs if d["qtable_sha256"]}),
                    "components": component_sums(rep["transitions"])})
    return out


def t2(lab: Lab, train_dirs: Sequence[Path], probe_dirs: Sequence[Path], finals: Mapping[str, Path]) -> dict:
    train = [load_run(d) for d in train_dirs]
    fam_of = {r["cowrie_session"]: r["family"] for run in train for r in run["records"] if r.get("cowrie_session")}
    burst_of = {r["cowrie_session"]: _burst(r) for run in train for r in run["records"] if r.get("cowrie_session")}
    # training sessions: the rewards ai-core recorded (act-learn)
    blocks, decisions, transitions = [], [], []
    for b, run in enumerate(train, 1):
        rets = []
        for rec in run["records"]:
            sid = rec.get("cowrie_session")
            if not sid:
                continue
            ds = [d for d in lab.decisions(sid) if d["mode"] == "act-learn"]
            ts = lab.transitions(sid)
            decisions.extend({**d, "family": rec["family"]} for d in ds)
            transitions.extend({**t, "family": rec["family"]} for t in ts)
            if ts:
                rets.append(sum(t["reward"] for t in ts))
        blocks.append({"block": b, "dir": run["dir"], "sessions": len(run["records"]),
                       "sessions_ok": run["summary"].get("sessions_ok"), "training_return": _mean_ci(rets,
                                                                                                   f"t2-train|{b}")})
    check = replay_check(lab, sorted(fam_of))
    # probes: act-frozen, replayed
    probes = []
    by_probe = []
    for n, d in enumerate(probe_dirs):
        eps = frozen_episodes(lab, load_run(d))
        by_probe.append(eps)
        probes.append({"probe": n, "dir": str(d), "after_t2_sessions": 150 * n, "episodes": len(eps),
                       "return": _mean_ci([e["return"] for e in eps], f"t2-probe|{n}"),
                       "modes": sorted({m for e in eps for m in e["modes"]}),
                       "qtables": sorted({q for e in eps for q in e["qtables"]}),
                       "misaligned": sum(not e["aligned"] for e in eps)})
    change = (A.compare(by_probe[-1], by_probe[0], seed="t2-probe-change", families=P.FAMILIES)
              if len(by_probe) >= 2 and by_probe[0] and by_probe[-1] else None)
    # final evaluation and the AC13C-7 criterion
    arms = {name: frozen_episodes(lab, load_run(d)) for name, d in finals.items()}
    final = {"arms": {n: {"episodes": len(e), "return": _mean_ci([x["return"] for x in e], f"t2-final|{n}"),
                          "policies": sorted({p for x in e for p in x["policies"]}),
                          "modes": sorted({m for x in e for m in x["modes"]}),
                          "qtables": sorted({q for x in e for q in x["qtables"]}),
                          "misaligned": sum(not x["aligned"] for x in e),
                          "per_family": A.by_family(e)} for n, e in arms.items()}}
    criterion = None
    if all(a in arms and arms[a] for a in FINAL_ARMS):
        comp = {b: A.compare(arms["agent"], arms[b], seed=f"t2-final|agent-{b}", families=P.FAMILIES)
                for b in FINAL_ARMS[1:]}
        final["comparisons"] = comp
        ok = all(comp[b]["overall"]["mean_diff"] > 0 and comp[b]["overall"]["one_sided_lower"] > 0
                 for b in ("random", "static-a"))
        criterion = {"rule": "final table minus Random > 0 and minus Static-A > 0, each with a one-sided 95 % paired "
                             "bootstrap lower bound > 0 (plan §7.4, AC13C-7)",
                     "agent_minus_random": comp["random"]["overall"], "agent_minus_static_a": comp["static-a"]["overall"],
                     "agent_minus_rule_v2_reported": comp["rule-v2"]["overall"], "learning_demonstrated": ok}
        final["controls_advantage_over_static_a"] = {f: comp["static-a"].get(f) for f in sorted(P.NON_REACTIVE)}
    # plan §7.5 diagnostics over the training decisions and transitions
    free = [d for d in decisions if len(json.loads(d["permitted_json"])) >= 2]
    unforced = A.collapse(free) if free else None
    flagged = sorted(s for s, v in (unforced or {}).get("per_state", {}).items() if v["largest_share"] > 0.40)
    comps = [{"reward_components": json.loads(t["components_json"]), "family": t["family"]} for t in transitions]
    lat = defaultdict(lambda: defaultdict(list))
    for d in decisions:
        if not d.get("applied_at"):
            continue
        key = (d["family"], "burst" if burst_of.get(d["session_id"]) else "paced")
        lat[key]["decide_ms"].append((us(d["decided_at"]) - us(d["committed_at"])) / 1000)
        lat[key]["apply_ms"].append((us(d["applied_at"]) - us(d["decided_at"])) / 1000)
        if d.get("effect_event_at") and d.get("first_command_at"):
            lat[key]["effect_to_command_ms"].append((us(d["first_command_at"]) - us(d["effect_event_at"])) / 1000)
    diagnostics = {
        "collapse_per_state": {str(s): c for s, c in sorted(A.collapse(decisions)["per_state"].items())}
        if decisions else {},
        "action_counts_per_state": {str(s): dict(sorted(Counter(d["selected_action"] for d in decisions
                                                                if d["state_id"] == s).items()))
                                    for s in sorted({d["state_id"] for d in decisions})},
        "collapse_unforced": unforced["overall"] if unforced else None,
        "states_largest_share_above_0_40": flagged,
        "forced_noop_share": (len(decisions) - len(free)) / len(decisions) if decisions else None,
        "component_shares": {"pooled": A.component_shares(comps) if comps else {},
                             "per_family": {f: A.component_shares([c for c in comps if c["family"] == f])
                                            for f in P.FAMILIES if any(c["family"] == f for c in comps)}},
        "latency_ms": {f"{k[0]}|{k[1]}": {m: A.describe(v) for m, v in ms.items()} for k, ms in sorted(lat.items())}}
    return {"version": LIVE_VERSION, "label": "[LAB]", "plan": "PHASE13C_ACCEPTANCE_PLAN §7 (AC13C-6, AC13C-7, RQ3)",
            "return_method": "training: rewards ai-core recorded (act-learn); probes and final evaluation: D-326 replay "
                             "cut at the recorded decisions", "replay_check": {k: v for k, v in check.items()
                                                                             if k != "sessions_detail"},
            "training": {"blocks": blocks, "decisions": len(decisions), "transitions": len(transitions)},
            "probes": probes, "probe_change_last_vs_first": change, "final": final, "criterion": criterion,
            "diagnostics": diagnostics}


# ---- final bundle (AC13C-8) -----------------------------------------------------------------------------------------

BUNDLE_CODE = ("ai_core/adaptive/actions.py", "ai_core/adaptive/agent.py", "ai_core/adaptive/config.py",
               "ai_core/adaptive/decision_points.py", "ai_core/adaptive/features.py", "ai_core/adaptive/reward.py",
               "ai_core/adaptive/state.py", "ai_core/adaptive/store.py", "ai_core/adaptive/tracker.py",
               "cowrie/extension/cdpdeception_core.py", "deploy/policy/permitted_actions.json",
               "scripts/phase13c/analysis.py", "scripts/phase13c/live.py", "scripts/phase13c/persona_runner.py",
               "scripts/phase13c/personas.py", "scripts/phase13c/warmstart.py")


def git_head(root: Path = ROOT) -> str:
    import subprocess
    try:
        return subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def bundle(table: Path, out_dir: Path, *, t2_doc: Mapping, warmstart: Mapping, images: Mapping,
           head: Optional[str] = None) -> dict:
    """Export the final live table as ``cdp-adaptive-bundle-v1``. Refuses a table other than the one the final
    evaluation's agent arm ran on (its decisions' ``qtable_sha256``)."""
    sha = sha256_file(table)
    ran = (t2_doc.get("final", {}).get("arms", {}).get("agent") or {}).get("qtables")
    if ran != [sha]:
        raise SystemExit(f"table {sha[:12]} is not the final evaluation's agent table {ran}")
    blocks = t2_doc["training"]["blocks"]
    finals = t2_doc["final"]["arms"]
    prov = {"commit": {"git_head": head or git_head(), "code_sha256": {f: sha256_file(ROOT / f) for f in BUNDLE_CODE},
                       "images": dict(images)},
            "persona_set": {"library": P.LIBRARY_VERSION, "sha256": P.library_sha256(),
                            "live_training": {"split": "train", "dirs": [Path(b["dir"]).name for b in blocks],
                                              "sessions": sum(b["sessions"] for b in blocks)},
                            "probes": [{"probe": p["probe"], "dir": Path(p["dir"]).name} for p in t2_doc["probes"]],
                            "final_evaluation": {"split": "heldout", "episodes_per_arm":
                                                 {k: v["episodes"] for k, v in finals.items()}}},
            "seeds": {"agent_seed": LIVE_AGENT.seed, "agent_config_sha256": LIVE_AGENT.sha256(),
                      "adaptive_config_sha256": live_config().sha256(),
                      "reward_config_sha256": RW.DEFAULT_CONFIG.config_sha256(),
                      "warm_start": {k: warmstart[k] for k in ("version", "decision", "qtable_sha256", "bundle",
                                                                "bundle_qtable_sha256", "visit_cap")}},
            "episodes": {"live_act_learn_sessions": sum(b["sessions"] for b in blocks),
                         "live_transitions": t2_doc["training"]["transitions"],
                         "warm_start_sim_updates": warmstart["bundle_updates"],
                         "learning_demonstrated": (t2_doc.get("criterion") or {}).get("learning_demonstrated")}}
    return store.export_bundle(table, out_dir, prov)


# ---- CLI ------------------------------------------------------------------------------------------------------------

def _write(path: Path, doc: dict) -> None:
    Path(path).write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-root", type=Path, default=ROOT, help="the checkout whose data/ holds the lab's records")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("kind", choices=("stock", "t3"))
    pl.add_argument("--out", required=True, type=Path)
    lc = sub.add_parser("live-config")
    lc.add_argument("--out", required=True, type=Path)
    rc = sub.add_parser("replay-check")
    rc.add_argument("--sessions", nargs="*", default=None)
    rc.add_argument("--out", required=True, type=Path)
    sf = sub.add_parser("safety")
    sf.add_argument("--runs", nargs="+", required=True, type=Path)
    sf.add_argument("--egress-before", type=Path, default=None)
    sf.add_argument("--egress-after", type=Path, default=None)
    sf.add_argument("--kali", action="store_true")
    sf.add_argument("--containment-purpose", action="store_true")
    sf.add_argument("--out", required=True, type=Path)
    t2p = sub.add_parser("t2")
    t2p.add_argument("--train", nargs="*", default=[], type=Path)
    t2p.add_argument("--probes", nargs="*", default=[], type=Path)
    t2p.add_argument("--final", nargs="*", default=[], help="arm=DIR for agent, random, static-a, rule-v2")
    t2p.add_argument("--out", required=True, type=Path)
    bp = sub.add_parser("bundle")
    bp.add_argument("--table", required=True, type=Path)
    bp.add_argument("--t2", required=True, type=Path, help="the t2 evidence JSON")
    bp.add_argument("--warmstart", type=Path, default=ROOT / "reports" / "phase13c" / "warmstart" / "warmstart.json")
    bp.add_argument("--images", required=True, type=Path, help="JSON {image name: image id} recorded by the owner")
    bp.add_argument("--out", required=True, type=Path)
    t = sub.add_parser("t3")
    t.add_argument("--runs", nargs="+", required=True, type=Path)
    t.add_argument("--plan", type=Path, default=None)
    t.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    lab = Lab(args.data_root.expanduser())
    if args.cmd == "plan":
        doc = plan_stock() if args.kind == "stock" else plan_t3()
        _write(args.out, doc)
        print(json.dumps({"kind": doc["kind"], "items": len(doc["items"]), "sha256": sha256_file(args.out)}))
    elif args.cmd == "live-config":
        cfg = live_config()
        Path(args.out).write_text(json.dumps(cfg.to_dict(), indent=1, sort_keys=True) + "\n")
        print(json.dumps({"config_sha256": cfg.sha256(), "agent_config_sha256": cfg.agent.sha256(),
                          "checkpoint_every": cfg.checkpoint_every, "file_sha256": sha256_file(args.out)}))
    elif args.cmd == "replay-check":
        doc = replay_check(lab, args.sessions)
        _write(args.out, doc)
        print(json.dumps({k: v for k, v in doc.items() if k != "sessions_detail"}, indent=1))
    elif args.cmd == "safety":
        doc = safety(lab, args.runs, egress_before=args.egress_before, egress_after=args.egress_after,
                     kali=args.kali, containment_purpose=args.containment_purpose)
        _write(args.out, doc)
        print(json.dumps({"pass": doc["pass"], "stop_t2": doc["stop_t2"], "stop_run": doc["stop_run"],
                          **{k: v["pass"] for k, v in doc["checks"].items()}}, indent=1))
        return 0 if doc["pass"] else 1
    elif args.cmd == "t2":
        finals = dict(x.split("=", 1) for x in args.final)
        bad = set(finals) - set(FINAL_ARMS)
        if bad:
            raise SystemExit(f"unknown final arm(s) {sorted(bad)}; use {FINAL_ARMS}")
        doc = t2(lab, args.train, args.probes, {k: Path(v) for k, v in finals.items()})
        _write(args.out, doc)
        print(json.dumps({"criterion": doc["criterion"], "probes": [(p["probe"], p["return"].get("mean"))
                                                                    for p in doc["probes"]],
                          "replay_check": doc["replay_check"]}, indent=1, default=str))
    elif args.cmd == "bundle":
        m = bundle(args.table, args.out, t2_doc=json.loads(args.t2.read_text()),
                   warmstart=json.loads(args.warmstart.read_text()), images=json.loads(args.images.read_text()))
        store.validate_bundle(args.out)
        print(json.dumps({"out": str(args.out), "qtable_sha256": m["sha256sums"][store.TABLE_FILE],
                          "updates": m["updates"], "validated": True}))
    else:
        plan = json.loads(args.plan.read_text()) if args.plan else None
        doc = t3(lab, args.runs, plan)
        _write(args.out, doc)
        print(json.dumps({"sessions_used": doc["sessions_used"], "excluded": len(doc["excluded"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
