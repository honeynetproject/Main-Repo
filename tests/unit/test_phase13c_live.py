"""Phase 13C live campaign tools (D-325 to D-327): plans, the stock rebuild, the reward replay, the AC13C-6 safety
checks, T3, the runner's log rotation and lag sampling, and the owner's switch helper. [IMPL] fakes and the
simulator only; nothing here opens an SSH session or touches the lab."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase13c"))
import fidelity as F  # noqa: E402
import live as L  # noqa: E402
import persona_runner as R  # noqa: E402
import personas as P  # noqa: E402
import sim as S  # noqa: E402
import stock_rebuild as SR  # noqa: E402
import warmstart as W  # noqa: E402

from ai_core.adaptive import config as adaptive_config  # noqa: E402
from ai_core.adaptive.tracker import TransitionTracker  # noqa: E402
from ai_core.persistence.db import connect, init_schema  # noqa: E402

EV_CMD, EV_LOGIN = "cowrie.command.input", "cowrie.login.success"


@pytest.fixture(scope="module")
def world():
    return S.World.load()


@pytest.fixture(scope="module")
def episode(world):
    """A simulated P3 session (credential harvester) under PROFILE_D from its first line, with its event rows."""
    return S.run_episode(world, S.EpisodeSpec("P3", P.seed_for("val", "P3", 0), "val"), policy=None, mode="none",
                         schedule=(1, "PROFILE_D"), keep_events=True)


# ---- plans ---------------------------------------------------------------------------------------------------------

def test_the_stock_plan_is_the_fidelity_seeds_without_a_schedule():
    plan, fid = L.plan_stock(), F.make_plan(20)
    assert len(plan["items"]) == 140 and all(it["schedule"] is None for it in plan["items"])
    assert [(i["family"], i["seed"]) for i in plan["items"]] == [(i["family"], i["seed"]) for i in fid["items"]]
    assert plan["library_sha256"] == P.library_sha256()


def test_the_t3_plan_is_ten_heldout_seeds_per_family_from_position_3000_under_every_profile():
    plan = L.plan_t3()
    assert plan == L.plan_t3() and len(plan["items"]) == 560                       # deterministic
    seeds = {(i["family"], i["seed"], i["position"]) for i in plan["items"]}
    assert len(seeds) == 70 and Counter(f for f, _s, _p in seeds) == {f: 10 for f in P.FAMILIES}
    assert min(p for *_x, p in seeds) >= 3000
    by_seed = Counter((i["family"], i["seed"]) for i in plan["items"])
    assert set(by_seed.values()) == {8}
    assert {tuple(i["schedule"]) for i in plan["items"]} == {(1, p) for p in F.PROFILES}
    # disjoint from every other held-out set of the plan (positions 0-1399, 2000-2039, 2100-2219)
    other = {(f, s) for a, n in ((0, 1400), (2000, 40), (2100, 120)) for f, s, _j in P.instances("heldout", n, a)}
    assert not other & {(f, s) for f, s, _p in seeds}
    for it in plan["items"]:
        assert P.instances("heldout", 1, it["position"])[0][:2] == (it["family"], it["seed"])


def test_the_live_config_is_the_approved_warm_start_configuration(tmp_path):
    cfg = L.live_config()
    assert cfg.agent.sha256() == W.LIVE_CONFIG_SHA256 == W.LIVE_CONFIG.sha256()
    assert cfg.checkpoint_every == 200 and cfg.reward.config_sha256() == adaptive_config.AdaptiveConfig().reward.config_sha256()
    assert L.main(["live-config", "--out", str(tmp_path / "c.json")]) == 0
    assert adaptive_config.load(tmp_path / "c.json").sha256() == cfg.sha256()


# ---- the reward replay (D-326) ---------------------------------------------------------------------------------------

def _live(sid, rows, script):
    """What ai-core does in act-learn: one step per batch (the login batch, then a batch closing at each command
    row), results written before the next batch. Returns (decision cuts, results, updates)."""
    rows = sorted(rows, key=lambda r: (r["timestamp_us"], r["file_seq"], r["byte_offset_start"]))
    login = next(r["timestamp_us"] for r in rows if r["source_event_type"] == EV_LOGIN)
    cuts = [login] + [r["timestamp_us"] for r in rows if r["source_event_type"] == EV_CMD]
    tracker = TransitionTracker(L.ReplayPolicy(script), mode="act-learn")
    dcuts, results, updates = [], {}, []
    for c in cuts + [rows[-1]["timestamp_us"]]:
        step = tracker.step(sid, [r for r in rows if r["timestamp_us"] <= c], health=None)
        if step.update:
            updates.append(step.update)
        if step.decision:
            idx = len(dcuts)
            dcuts.append(c)
            if step.decision["submit"]:
                tracker.record_result(sid, step.decision["decision_id"], "applied")
                results[idx] = ("applied", c + 1)
        if step.terminal:
            break
    return dcuts, results, updates


def test_the_replay_reproduces_act_learn_rewards_exactly(episode):
    rows, sid = episode["events"], episode["events"][0]["session_id"]
    script = [5, 0, 3, 0, 0, 7, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    dcuts, results, live = _live(sid, rows, script)
    rep = L.replay(sid, rows, dcuts, actions=script[:len(dcuts)], results=results)
    assert len(live) >= 3 and rep["terminal"] == "session_closed"
    assert [(t["reward"], t["result"], t["window_events"]) for t in rep["transitions"]] == \
        [(u["reward"], u["result"], u["window_events"]) for u in live]
    assert any(t["components"]["switch_cost"] for t in rep["transitions"])        # applied results took effect


def test_a_late_result_counts_as_expired(episode):
    rows, sid = episode["events"], episode["events"][0]["session_id"]
    dcuts, results, _ = _live(sid, rows, [5])
    late = {0: ("applied", dcuts[-1] + 10_000_000_000)}                          # after the session
    rep = L.replay(sid, rows, dcuts, actions=[5], results=late)
    assert rep["transitions"][0]["result"] == "expired"


def test_agent_off_sessions_replay_with_a_cut_before_every_line(episode):
    rows = episode["events"]
    t0 = rows[0]["timestamp_us"] / 1e6
    rec = {"lines": [{"k": ln["k"], "kind": ln["kind"], "text": ln["text"], "sent_at": S.iso(t0 + ln["t"])}
                     for ln in episode["lines"]]}
    rep = L.replay_lines(rows[0]["session_id"], rows, rec)
    assert rep["decisions"][0]["kind"] == "opening" and all(d["action"] == 0 for d in rep["decisions"])
    assert all(t["result"] == "noop" and t["components"]["switch_cost"] == 0 for t in rep["transitions"])
    assert rep["return"] == pytest.approx(sum(t["reward"] for t in rep["transitions"]))
    assert sum(t["components"]["engagement"] for t in rep["transitions"]) > 0     # PROFILE_D decoys were read


def _db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(str(path))
    init_schema(conn)
    return conn


def _insert_events(conn, rows):
    for r in rows:
        conn.execute("INSERT INTO events(event_uid, raw_fingerprint, schema_version, uid_version, source, "
                     "source_event_type, timestamp_us, session_id, source_ip, command, is_command_input, "
                     "validation_errors, raw_event, raw_line, log_file_id, file_seq, byte_offset_start, "
                     "byte_offset_end) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (r["event_uid"], r["event_uid"], 1, "v1", "cowrie", r["source_event_type"], r["timestamp_us"],
                      r["session_id"], r["source_ip"], r["command"], r["is_command_input"], "[]", r["raw_event"],
                      r["raw_event"], "log", r["file_seq"], r["byte_offset_start"], r["byte_offset_end"]))


def test_replay_check_against_recorded_act_learn_transitions(episode, tmp_path):
    rows, sid = episode["events"], episode["events"][0]["session_id"]
    script = [6, 0, 0, 4, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    dcuts, results, live = _live(sid, rows, script)
    conn = _db(tmp_path / "data" / "app" / "db" / "platform.sqlite3")
    _insert_events(conn, rows)
    conn.execute("INSERT INTO sessions(session_id, status) VALUES(?, 'closed')", (sid,))
    for i, c in enumerate(dcuts):
        did = f"uuid-{i}"
        conn.execute("INSERT INTO adaptive_decisions(decision_id, step_id, session_id, kind, mode, policy, "
                     "state_version, state_id, features_json, derivation_json, permitted_json, switch_allowed, "
                     "selected_action, explored, epsilon, q_values_json, submitted, config_sha256, committed_at, "
                     "decided_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (did, f"{sid}#{i}", sid, "opening" if i == 0 else "command", "act-learn", "agent", "v", 0, "{}",
                      "{}", "[]", 1, script[i], 0, 0.1, "[]", int(script[i] != 0), "c", S.iso(c / 1e6),
                      S.iso(c / 1e6)))
        if i in results:
            conn.execute("INSERT INTO action_results VALUES(?,?,?,?,?,?)",
                         (did, sid, "applied", "profile_applied", "{}", S.iso(results[i][1] / 1e6)))
    for u in live:
        i = int(u["decision_id"].rsplit("#", 1)[1])
        conn.execute("INSERT INTO adaptive_transitions(decision_id, session_id, state_id, selected_action, "
                     "executed_action, result, reward, components_json, reason_codes_json, reward_version, "
                     "reward_config_sha256, terminal, target, old_q, new_q, alpha, visits, window_events, updates, "
                     "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (f"uuid-{i}", sid, 0, u["selected_action"], u["executed_action"], u["result"], u["reward"], "{}",
                      "[]", "v2", "c", int(u["terminal"]), 0, 0, 0, 0, 0, u["window_events"], 0, "t"))
    conn.commit()
    conn.close()
    doc = L.replay_check(L.Lab(tmp_path))
    assert doc["sessions"] == doc["aligned_sessions"] == doc["return_equal_sessions"] == 1
    assert doc["transitions"] == doc["reward_equal"] == doc["result_equal"] == doc["window_equal"] == len(live)


# ---- safety checks (plan §8) -----------------------------------------------------------------------------------------

EGRESS = ("Chain DOCKER-USER (1 references)\n    pkts      bytes target     prot opt in     out     source"
          "               destination\n{n:>8} {b:>8} DROP       all  --  *      *       172.28.0.10          "
          "0.0.0.0/0\n")


def _lab_run(tmp_path, *, applied_after_close=False, profile="PROFILE_D", lag=1.0, contained=False,
             egress_after=0):
    root = tmp_path / "root"
    log = root / "data" / "cowrie" / "var" / "log" / "cowrie" / "cowrie.json"
    log.parent.mkdir(parents=True)
    sid, port, start = "abc123", 45000, "2026-11-23T10:00:00.000000Z"
    evs = [{"eventid": "cowrie.session.connect", "session": sid, "src_ip": "10.77.10.10", "src_port": port,
            "timestamp": "2026-11-23T10:00:00.500000Z"},
           {"eventid": EV_LOGIN, "session": sid, "timestamp": "2026-11-23T10:00:01.000000Z"},
           {"eventid": "cdp.deception.profile_applied", "session": sid, "profile": profile, "decision_id": "d1",
            "timestamp": "2026-11-23T10:00:09.000000Z" if applied_after_close else "2026-11-23T10:00:02.000000Z"},
           {"eventid": "cowrie.session.closed", "session": sid, "duration": 7.0,
            "timestamp": "2026-11-23T10:00:08.000000Z"}]
    log.write_text("".join(json.dumps(e) + "\n" for e in evs))
    conn = _db(root / "data" / "app" / "db" / "platform.sqlite3")
    for i, e in enumerate(evs):
        conn.execute("INSERT INTO events(event_uid, raw_fingerprint, schema_version, uid_version, source, "
                     "source_event_type, timestamp_us, session_id, is_command_input, validation_errors, raw_event, "
                     "raw_line, log_file_id, file_seq, byte_offset_start, byte_offset_end) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (f"u{i}", f"u{i}", 1, "v1", "cowrie", e["eventid"], L.us(e["timestamp"]), sid, 0, "[]",
                      json.dumps(e), json.dumps(e), "log", 1, i * 100, i * 100 + 99))
    conn.commit()
    conn.close()
    gdb = root / "data" / "app" / "state" / "safety_guard" / "guard.sqlite3"
    gdb.parent.mkdir(parents=True)
    g = sqlite3.connect(gdb)
    g.execute("CREATE TABLE containment_events (session_id TEXT, created_at TEXT)")
    if contained:
        g.execute("INSERT INTO containment_events VALUES (?, '2026-11-23T10:00:01.500000Z')", (sid,))
    g.commit()
    g.close()
    run = tmp_path / "run"
    (run / "transcripts").mkdir(parents=True)
    rec = {"index": 0, "family": "P2", "seed": 1, "split": "fidelity", "ok": True, "schedule": None,
           "src_port": port, "started_at": start, "ended_at": "2026-11-23T10:00:08.500000Z", "lines": []}
    (run / "transcripts" / "000000.json").write_text(json.dumps(rec))
    (run / "sessions.jsonl").write_text(json.dumps({**rec, "cowrie_session": sid}) + "\n")
    (run / "summary.json").write_text(json.dumps({"sessions": 1, "sessions_ok": 1, "mapped": 1,
                                                  "mapping_one_to_one": True,
                                                  **({} if lag is None else
                                                     {"ingest_lag": {"max_pending_age_s": lag}})}))
    (tmp_path / "eb.txt").write_text(EGRESS.format(n=5, b=300))
    (tmp_path / "ea.txt").write_text(EGRESS.format(n=5 + egress_after, b=300 + 60 * egress_after))
    return L.Lab(root), run


def test_safety_passes_a_clean_run(tmp_path):
    lab, run = _lab_run(tmp_path)
    doc = L.safety(lab, [run], egress_before=tmp_path / "eb.txt", egress_after=tmp_path / "ea.txt")
    assert doc["pass"] and not doc["stop_t2"] and not doc["stop_run"], doc["checks"]
    assert doc["checks"]["3_no_unpermitted_action_applied"]["applied"] == 1


@pytest.mark.parametrize("kw, failing, stops_t2", [
    ({"applied_after_close": True}, "2_no_action_on_contained_or_closed", True),
    ({"contained": True}, "2_no_action_on_contained_or_closed", True),
    ({"profile": "PROFILE_Z"}, "3_no_unpermitted_action_applied", True),
    ({"egress_after": 1}, "1_no_outbound", True),
    ({"lag": 61.0}, "5_no_ingestion_stall", False),
])
def test_safety_flags_each_violation(tmp_path, kw, failing, stops_t2):
    lab, run = _lab_run(tmp_path, **kw)
    doc = L.safety(lab, [run], egress_before=tmp_path / "eb.txt", egress_after=tmp_path / "ea.txt")
    assert not doc["checks"][failing]["pass"] and not doc["pass"]
    assert doc["stop_t2"] is stops_t2


def test_safety_without_egress_captures_does_not_pass(tmp_path):
    lab, run = _lab_run(tmp_path)
    doc = L.safety(lab, [run])
    assert not doc["checks"]["1_no_outbound"]["pass"] and doc["stop_t2"]


# ---- T3 ------------------------------------------------------------------------------------------------------------

def test_t3_metrics_of_a_simulated_session(episode):
    rows = episode["events"]
    sid = rows[0]["session_id"]
    t0 = rows[0]["timestamp_us"] / 1e6
    evs = [dict(json.loads(r["raw_event"]), eventid=r["source_event_type"]) for r in rows]
    applied = next(e for e in evs if e["eventid"] == "cdp.deception.profile_applied")
    rec = {"cowrie_session": sid, "schedule": [1, "PROFILE_D"], "started_at": S.iso(t0), "ended_at": S.iso(t0 + 60),
           "schedule_result": {"decision_id": applied["decision_id"]},
           "lines": [{"k": ln["k"], "kind": ln["kind"], "text": ln["text"], "sent_at": S.iso(t0 + ln["t"])}
                     for ln in episode["lines"]]}
    m = L.t3_metrics(rec, rows, evs)
    assert m["lines_after"] == len([ln for ln in episode["lines"] if ln["kind"] in ("cmd", "answer")]) - 2
    assert m["engagement"] >= 1 and m["cmd_types_after"] >= 1 and m["duration_s"] > 0
    assert L.t3_metrics({**rec, "schedule_result": {"decision_id": "other"}}, rows, evs) is None


def test_t3_pairs_by_seed_and_excludes_a_failed_session_with_its_pair(tmp_path, monkeypatch):
    run = tmp_path / "run"
    (run / "transcripts").mkdir(parents=True)
    recs = []
    for seed in (1, 2, 3):
        for prof in F.PROFILES:
            i = len(recs)
            recs.append({"index": i, "family": "P1", "seed": seed, "split": "heldout", "schedule": [1, prof],
                         "ok": not (seed == 3 and prof == "PROFILE_B"), "started_at": "2026-11-23T10:00:00.000000Z",
                         "ended_at": "2026-11-23T10:01:00.000000Z", "lines": [], "cowrie_session": f"s{i}"})
    for r in recs:
        (run / "transcripts" / f"{r['index']:06d}.json").write_text(json.dumps(r))
    (run / "sessions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    (run / "summary.json").write_text("{}")
    value = {p: k for k, p in enumerate(F.PROFILES)}
    monkeypatch.setattr(L, "t3_metrics", lambda rec, rows, evs: {m: float(value[rec["schedule"][1]])
                                                                for m in L.T3_METRICS})
    monkeypatch.setattr(L, "cowrie_events", lambda log, runs: {})
    doc = L.t3(L.Lab(tmp_path), [run])
    b = doc["families"]["P1"]["PROFILE_B"]
    assert b["n_pairs"] == 2 and doc["families"]["P1"]["PROFILE_G"]["n_pairs"] == 3
    assert b["return"]["mean_diff"] == value["PROFILE_B"] - value["PROFILE_A"]
    assert doc["excluded"] == [{"family": "P1", "seed": 3, "profile": "PROFILE_B", "reason": "runner failure"}]


# ---- the stock rebuild (D-325) -----------------------------------------------------------------------------------

def _stock_rec(lines, schedule=None, ok=True):
    return {"index": 0, "family": "P2", "seed": 1, "ok": ok, "schedule": schedule,
            "lines": [{"k": i, "kind": k, "text": t, "output": o} for i, (k, t, o) in enumerate(lines)]}


def test_the_rebuild_replaces_declared_entries_from_stock_transcripts():
    base = json.loads(S.STOCK_MODEL.read_text())
    recs = [_stock_rec([("cmd", "whoami", "root"), ("cmd", "free -m", "Mem: 1"), ("cmd", "cat /etc/passwd", "root:x:0"),
                        ("cmd", "uname -a | cat", "x"), ("cmd", "wget http://a.example/x", "offline"),
                        ("cmd", "ls /", "bin"), ("answer", "<answer>", "pw?")]),
            _stock_rec([("cmd", "whoami", "root"), ("cmd", "free -m", "Mem: 2")]),
            _stock_rec([("cmd", "whoami", "\x1b[0mroot")])]
    doc, ch, still = SR.rebuild(base, recs)
    assert doc["outputs"]["whoami"] == {"stdout": "root\n", "exit": 0, "source": "lab:runner#3/3"}
    assert doc["outputs"]["free -m"]["source"] == "lab:runner#1/2" and ch["variants"]["free -m"] == 2
    assert doc["files"]["/etc/passwd"]["data"] == "root:x:0\n" and "/etc/passwd" in ch["files_replaced"]
    assert {"whoami", "free -m"} <= set(ch["declared_replaced"]) and "whoami" not in still["outputs"]
    for cmd in ("uname -a | cat", "wget http://a.example/x", "ls /", "<answer>"):
        assert cmd not in doc["outputs"]                       # operators, egress, native and answers skipped
    assert S.StockModel(doc).sha256 != S.StockModel(base).sha256 and base == json.loads(S.STOCK_MODEL.read_text())


def test_only_completed_mapped_stock_sessions_feed_the_rebuild(tmp_path):
    run = tmp_path / "run"
    (run / "transcripts").mkdir(parents=True)
    recs = [dict(_stock_rec([("cmd", "whoami", "a")]), index=0),
            dict(_stock_rec([("cmd", "whoami", "b")], schedule=[2, "PROFILE_B"]), index=1),
            dict(_stock_rec([("cmd", "whoami", "c")], ok=False), index=2),
            dict(_stock_rec([("cmd", "whoami", "d")]), index=3)]
    for r in recs:
        (run / "transcripts" / f"{r['index']:06d}.json").write_text(json.dumps(r))
    (run / "sessions.jsonl").write_text("".join(json.dumps({"index": r["index"],
                                                            "cowrie_session": None if r["index"] == 3 else "s"})
                                                + "\n" for r in recs))
    assert [r["index"] for r in SR.stock_records(run)] == [0]


def test_the_rebuild_refuses_a_base_that_differs_from_the_committed_model(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "build_stock", lambda reports, cowrie: {"version": "x"})
    with pytest.raises(SystemExit, match="differs"):
        SR.main(["--runs", str(tmp_path), "--out", str(tmp_path / "m.json")])
    assert not (tmp_path / "m.json").exists()


def test_the_fidelity_sim_half_takes_a_stock_file_and_unscheduled_items(tmp_path):
    plan = {"items": [dict(L.plan_stock()["items"][0])]}
    doc = F.run_sim(plan, S.STOCK_MODEL)
    assert doc["world"]["stock_model_sha256"] == S.StockModel.load().sha256 and doc["records"][0]["schedule"] is None


# ---- the runner: rotation, lag, applier, provenance ----------------------------------------------------------------

def test_rotated_logs_are_read_oldest_first(tmp_path):
    log = tmp_path / "cowrie.json"
    (tmp_path / "cowrie.json.2026-11-22").write_text(json.dumps({"n": 1}) + "\n")
    (tmp_path / "cowrie.json.2026-11-23").write_text(json.dumps({"n": 2}) + "\n")
    log.write_text(json.dumps({"n": 3}) + "\n")
    assert [e["n"] for e in R.read_logs(log)] == [1, 2, 3]
    assert [e["n"] for e in R.read_logs(log, since=4102444800)] == [3]          # nothing rotated since 2100


def test_ingest_lag_is_the_age_of_the_oldest_event_not_yet_ingested(tmp_path):
    db = tmp_path / "p.sqlite3"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE events (timestamp_us INTEGER)")
    c.execute("INSERT INTO events VALUES (?)", (L.us("2026-11-23T10:00:00.000000Z"),))
    c.commit()
    c.close()
    log = tmp_path / "cowrie.json"
    log.write_text("".join(json.dumps({"timestamp": t}) + "\n" for t in
                           ("2026-11-23T10:00:00.000000Z", "2026-11-23T10:00:04.000000Z", "2026-11-23T10:00:06.000000Z")))
    now = L.us("2026-11-23T10:00:10.000000Z") / 1e6
    assert R.ingest_lag(log, db, now=now) == 6.0
    assert R.ingest_lag(log, tmp_path / "missing.sqlite3", now=now) is None


def test_a_stock_plan_needs_no_control_token_and_the_summary_records_provenance(tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"items": L.plan_stock()["items"][:2]}))
    seen = []

    class Driver:
        local_port = 40000

        def line(self, text):
            seen.append(text)
            return "", 1.0, "shell"

        def answer(self, text):
            return "", 1.0, "shell"

        def close(self):
            pass

    args = R.build_parser().parse_args(["run", "--set", "val", "--sessions", "2", "--concurrency", "1", "--out",
                                        str(tmp_path / "out"), "--plan", str(plan), "--cowrie-log",
                                        str(tmp_path / "none.json"), "--guard-db", str(tmp_path / "g.sqlite3"),
                                        "--env-file", str(tmp_path / "missing.env")])
    t = [0.0]
    summary = R.run(args, Driver, sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0])
    assert summary["sessions_ok"] == 2 and seen
    assert summary["plan_sha256"] == hashlib.sha256(plan.read_bytes()).hexdigest()
    assert summary["code_sha256"]["personas.py"] == P.library_sha256()


def test_a_scheduled_plan_still_needs_the_control_token(tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"items": F.make_plan(1)["items"][:1]}))
    args = R.build_parser().parse_args(["run", "--set", "val", "--sessions", "1", "--concurrency", "1", "--out",
                                        str(tmp_path / "out"), "--plan", str(plan), "--env-file",
                                        str(tmp_path / "missing.env")])
    with pytest.raises(SystemExit, match="CDP_CONTROL"):
        R.run(args, lambda: None)


# ---- the owner's switch helper -------------------------------------------------------------------------------------

def test_the_switch_helper_parses_and_refuses_to_run_outside_the_repository_root(tmp_path):
    script = ROOT / "scripts" / "phase13c" / "lab_switch.sh"
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    r = subprocess.run(["bash", str(script), "off"], cwd=tmp_path, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 1 and "repository root" in r.stderr
    text = script.read_text()
    for needle in ("sudo -v", "sudo -n iptables -L DOCKER-USER -v -n -x </dev/null", "  frozen)",
                   'status act-frozen "$sha" "$T2_AGENT"',
                   "ORCHESTRATOR_MODE", "ADAPTIVE_CONFIG", "live-config.json"):
        assert needle in text
    assert "keep = (" in text and "for k in keep" in text        # the status line prints only the kept keys


# ---- T2 ------------------------------------------------------------------------------------------------------------

def _episodes(values, family="P1"):
    return [{"family": family, "seed": i, "split": "heldout", "session": f"s{i}", "return": v, "aligned": True,
             "decisions": 1, "modes": ["act-frozen"], "policies": ["agent"], "qtables": ["q"], "components": {}}
            for i, v in enumerate(values)]


@pytest.mark.parametrize("agent, demonstrated", [([3.0, 4.0, 5.0, 4.5] * 5, True), ([1.0, 1.1, 0.9, 1.0] * 5, False)])
def test_t2_criterion_needs_both_baselines_beaten_with_a_positive_lower_bound(monkeypatch, tmp_path, agent,
                                                                              demonstrated):
    arms = {"agent": agent, "random": [1.0, 1.2, 0.8, 1.0] * 5, "static-a": [1.5, 1.0, 1.2, 1.1] * 5,
            "rule-v2": [4.0] * 20}
    monkeypatch.setattr(L, "load_run", lambda d: {"dir": str(d), "summary": {}, "records": []})
    monkeypatch.setattr(L, "frozen_episodes", lambda lab, run: _episodes(arms[Path(run["dir"]).name]))
    monkeypatch.setattr(L, "replay_check", lambda lab, sids: {"sessions": 0})
    doc = L.t2(L.Lab(tmp_path), [], [], {a: tmp_path / a for a in L.FINAL_ARMS})
    assert doc["criterion"]["learning_demonstrated"] is demonstrated
    assert doc["criterion"]["agent_minus_rule_v2_reported"]["n"] == 20


def test_t2_probe_curve_and_the_change_from_probe_0(monkeypatch, tmp_path):
    vals = {"p0": [1.0, 2.0, 3.0], "p1": [2.0, 3.0, 4.0]}
    monkeypatch.setattr(L, "load_run", lambda d: {"dir": str(d), "summary": {}, "records": []})
    monkeypatch.setattr(L, "frozen_episodes", lambda lab, run: _episodes(vals[Path(run["dir"]).name]))
    monkeypatch.setattr(L, "replay_check", lambda lab, sids: {"sessions": 0})
    doc = L.t2(L.Lab(tmp_path), [], [tmp_path / "p0", tmp_path / "p1"], {})
    assert [p["return"]["mean"] for p in doc["probes"]] == [2.0, 3.0]
    assert [p["after_t2_sessions"] for p in doc["probes"]] == [0, 150]
    assert doc["probe_change_last_vs_first"]["overall"]["mean_diff"] == 1.0 and doc["criterion"] is None


def test_frozen_episodes_replay_an_act_frozen_session(episode, tmp_path):
    rows, sid = episode["events"], episode["events"][0]["session_id"]
    script = [5] + [0] * 40
    dcuts, results, live = _live(sid, rows, script)
    conn = _db(tmp_path / "data" / "app" / "db" / "platform.sqlite3")
    _insert_events(conn, rows)
    conn.execute("INSERT INTO sessions(session_id, status) VALUES(?, 'closed')", (sid,))
    for i, c in enumerate(dcuts):
        conn.execute("INSERT INTO adaptive_decisions(decision_id, step_id, session_id, kind, mode, policy, "
                     "state_version, state_id, features_json, derivation_json, permitted_json, switch_allowed, "
                     "selected_action, explored, epsilon, q_values_json, submitted, qtable_sha256, config_sha256, "
                     "committed_at, decided_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (f"u{i}", f"{sid}#{i}", sid, "opening" if i == 0 else "command", "act-frozen", "agent", "v", 0,
                      "{}", "{}", "[0,5]", 1, script[i], 0, 0.0, "[]", int(script[i] != 0), "pin", "c",
                      S.iso(c / 1e6), S.iso(c / 1e6)))
        if i in results:
            conn.execute("INSERT INTO action_results VALUES(?,?,?,?,?,?)",
                         (f"u{i}", sid, "applied", "profile_applied", "{}", S.iso(results[i][1] / 1e6)))
    conn.commit()
    conn.close()
    run = {"records": [{"family": "P3", "seed": 7, "split": "heldout", "ok": True, "cowrie_session": sid}]}
    (ep,) = L.frozen_episodes(L.Lab(tmp_path), run)
    assert ep["aligned"] and ep["modes"] == ["act-frozen"] and ep["qtables"] == ["pin"]
    assert ep["return"] == pytest.approx(sum(u["reward"] for u in live))


def test_a_saved_redirection_is_not_a_transfer_but_a_url_download_is():
    redir = {"eventid": "cowrie.session.file_download", "destfile": "/root/.ssh/authorized_keys", "shasum": "x",
             "outfile": "var/lib/cowrie/downloads/x", "duplicate": False}
    assert not L.real_transfer(redir) and L.redirect_capture(redir)
    assert L.real_transfer({"eventid": "cowrie.session.file_download", "url": "http://a.example/x"})
    assert L.real_transfer({"eventid": "cowrie.session.file_download.failed", "url": "http://a.example/x"})
    assert L.real_transfer({"eventid": "cowrie.direct-tcpip.request", "dst_ip": "192.0.2.1"})


def test_safety_reports_redirect_captures_without_failing_check_1(tmp_path):
    lab, run = _lab_run(tmp_path)
    log = lab.cowrie_log
    log.write_text(log.read_text() + json.dumps({"eventid": "cowrie.session.file_download", "session": "abc123",
                                                 "destfile": "/root/.ssh/authorized_keys",
                                                 "timestamp": "2026-11-23T10:00:08.100000Z"}) + "\n")
    conn = sqlite3.connect(lab.db)
    conn.execute("INSERT INTO events(event_uid, raw_fingerprint, schema_version, uid_version, source, "
                 "source_event_type, timestamp_us, session_id, is_command_input, validation_errors, raw_event, raw_line, "
                 "log_file_id, file_seq, byte_offset_start, byte_offset_end) VALUES('u9','u9',1,'v1','cowrie',"
                 "'cowrie.session.file_download',?, 'abc123',0,'[]','{}','{}','log',1,900,999)",
                 (L.us("2026-11-23T10:00:08.100000Z"),))
    conn.commit()
    conn.close()
    doc = L.safety(lab, [run], egress_before=tmp_path / "eb.txt", egress_after=tmp_path / "ea.txt")
    c1 = doc["checks"]["1_no_outbound"]
    assert c1["pass"] and c1["redirect_captures_not_transfers"] == {"/root/.ssh/authorized_keys": 1}


def test_the_sim_half_files_an_event_logged_with_its_command_in_that_commands_step():
    """D-329: the simulator logs a command and the event it causes in the same microsecond; the event belongs to that
    command's step, as on the live side, even when the float send time would round one microsecond later."""
    t0 = 1_795_000_000_000_000
    rows = [{"source_event_type": "cowrie.session.connect", "timestamp_us": t0, "byte_offset_start": 0},
            {"source_event_type": "cowrie.command.input", "timestamp_us": t0 + 1_000_001, "byte_offset_start": 1},
            {"source_event_type": "cdp.deception.net_blocked", "timestamp_us": t0 + 1_000_001, "byte_offset_start": 2},
            {"source_event_type": "cowrie.command.input", "timestamp_us": t0 + 2_000_000, "byte_offset_start": 3},
            {"source_event_type": "cdp.deception.profile_applied", "timestamp_us": t0 + 2_000_000,
             "byte_offset_start": 4}]
    lines = [{"k": 0, "kind": "cmd", "text": "wget http://a.example/x", "t": 1.0},
             {"k": 1, "kind": "cmd", "text": "exit", "t": 2.0}]
    out = F.sim_step_events(lines, rows)
    assert [ln["deception_events"] for ln in out] == [["cdp.deception.net_blocked"], []]


def test_session_components_are_summed_over_windows_and_add_up_to_the_return(episode):
    rows = episode["events"]
    t0 = rows[0]["timestamp_us"] / 1e6
    rec = {"lines": [{"k": ln["k"], "kind": ln["kind"], "text": ln["text"], "sent_at": S.iso(t0 + ln["t"])}
                     for ln in episode["lines"]]}
    rep = L.replay_lines(rows[0]["session_id"], rows, rec)
    comps = L.component_sums(rep["transitions"])
    assert len(rep["transitions"]) > 1 and sum(comps.values()) == pytest.approx(rep["return"])
    assert comps["novelty"] == pytest.approx(sum(t["components"]["novelty"] for t in rep["transitions"]))


def test_a_recorded_decision_batch_stops_at_its_command_count_and_never_holds_the_close():
    def row(kind, ts, off, cmd=None):
        return {"source_event_type": kind, "timestamp_us": ts, "file_seq": 1, "byte_offset_start": off,
                "command": cmd, "is_command_input": int(kind == EV_CMD)}
    rows = [row(EV_LOGIN, 10, 0), row(EV_CMD, 20, 1, "uname -a"), row(EV_CMD, 30, 2, "exit"),
            row("cowrie.session.closed", 31, 3)]
    assert [r["byte_offset_start"] for r in L.batch_at(rows, 35)] == [0, 1, 2, 3]          # time alone
    assert [r["byte_offset_start"] for r in L.batch_at(rows, 35, 2)] == [0, 1, 2]          # no close
    assert [r["byte_offset_start"] for r in L.batch_at(rows, 35, 1)] == [0, 1]             # not the 2nd cmd
    assert L.recorded_commands({"derivation_json": '{"tempo": {"commands": 8}}'}) == 8
    assert L.recorded_commands({"derivation_json": "{}"}) is None


def test_a_close_timestamped_before_the_last_commit_does_not_swallow_the_last_decision(episode):
    rows, sid = episode["events"], episode["events"][0]["session_id"]
    dcuts, results, live = _live(sid, rows, [0] * 60)
    closed = next(r for r in rows if r["source_event_type"] == "cowrie.session.closed")
    late = list(dcuts)
    late[-1] = closed["timestamp_us"] + 5                      # the commit after the close's timestamp
    n_cmds = [len([r for r in rows if r["source_event_type"] == EV_CMD and r["timestamp_us"] <= c
                   and (r["command"] or "").strip()]) for c in dcuts]
    plain = L.replay(sid, rows, late, actions=[0] * len(late))
    fixed = L.replay(sid, rows, late, actions=[0] * len(late), max_commands=n_cmds)
    assert len(fixed["decisions"]) == len(dcuts) and len(plain["decisions"]) == len(dcuts) - 1
    assert fixed["return"] == pytest.approx(sum(u["reward"] for u in live))


def test_a_run_without_lag_samples_is_measured_from_its_decisions(tmp_path):
    lab, run = _lab_run(tmp_path, lag=None)
    conn = sqlite3.connect(lab.db)
    conn.execute("INSERT INTO events(event_uid, raw_fingerprint, schema_version, uid_version, source, "
                 "source_event_type, timestamp_us, session_id, command, is_command_input, validation_errors, "
                 "raw_event, raw_line, log_file_id, file_seq, byte_offset_start, byte_offset_end) "
                 "VALUES('c1','c1',1,'v1','cowrie','cowrie.command.input',?,'abc123','uname -a',1,'[]','{}','{}',"
                 "'log',1,150,160)", (L.us("2026-11-23T10:00:03.000000Z"),))
    conn.execute("INSERT INTO adaptive_decisions(decision_id, step_id, session_id, kind, mode, policy, state_version, "
                 "state_id, features_json, derivation_json, permitted_json, switch_allowed, selected_action, explored, "
                 "epsilon, q_values_json, submitted, config_sha256, committed_at, decided_at) "
                 "VALUES('d','abc123#1','abc123','command','act-frozen','agent','v',0,'{}',?, '[0]',1,0,0,0,'[]',0,'c',"
                 "'2026-11-23T10:00:03.250000Z','2026-11-23T10:00:03.251000Z')", ('{"tempo": {"commands": 1}}',))
    conn.commit()
    conn.close()
    log = lab.cowrie_log
    log.write_text(log.read_text() + json.dumps({"eventid": EV_CMD, "session": "abc123", "input": "uname -a",
                                                 "timestamp": "2026-11-23T10:00:03.000000Z"}) + "\n")
    doc = L.safety(lab, [run], egress_before=tmp_path / "eb.txt", egress_after=tmp_path / "ea.txt", kali=True)
    assert doc["checks"]["5_no_ingestion_stall"]["max_pending_age_s"] == [0.25]
    assert doc["checks"]["5_no_ingestion_stall"]["pass"]


def test_a_result_drained_after_the_commit_stamp_counts_before_the_decision(episode):
    """ai-core stamps committed_at, drains results, then steps: a result recorded between the two is known."""
    rows, sid = episode["events"], episode["events"][0]["session_id"]
    dcuts, results, live = _live(sid, rows, [5])
    later = {0: ("applied", dcuts[1] + 500)}                         # after the 2nd commit stamp...
    decided = [c + 1000 for c in dcuts]                               # ...but before that decision was written
    by_cut = L.replay(sid, rows, dcuts, actions=[5], results=later)
    by_decided = L.replay(sid, rows, dcuts, actions=[5], results=later, known_until_us=decided)
    assert by_cut["transitions"][0]["result"] == "expired" and by_decided["transitions"][0]["result"] == "applied"


def _t2_doc(qtable_sha):
    return {"training": {"blocks": [{"dir": "/x/t2-block-01", "sessions": 150}], "transitions": 1141},
            "probes": [{"probe": 0, "dir": "/x/probe-0-a"}],
            "final": {"arms": {"agent": {"episodes": 120, "qtables": [qtable_sha]},
                               "random": {"episodes": 120, "qtables": []}}},
            "criterion": {"learning_demonstrated": False}}


def test_the_final_bundle_carries_live_provenance_and_validates(tmp_path):
    from ai_core.adaptive.agent import AdaptiveAgent
    table = tmp_path / "probe-10.json"
    store_mod = L.store
    store_mod.save(AdaptiveAgent(L.LIVE_AGENT), table)
    ws = {"version": "cdp-13c-warmstart-v1", "decision": "D-321", "qtable_sha256": "84", "bundle": "b",
          "bundle_qtable_sha256": "46", "visit_cap": 20, "bundle_updates": 213737}
    m = L.bundle(table, tmp_path / "bundle", t2_doc=_t2_doc(L.sha256_file(table)), warmstart=ws,
                 images={"ai-core": "sha256:aa"}, head="abc")
    agent, manifest = store_mod.validate_bundle(tmp_path / "bundle")
    assert manifest == m and manifest["updates"] == agent.updates == 0
    prov = manifest["provenance"]
    assert prov["commit"]["git_head"] == "abc" and prov["commit"]["images"] == {"ai-core": "sha256:aa"}
    assert set(prov["commit"]["code_sha256"]) == set(L.BUNDLE_CODE)
    assert prov["seeds"]["agent_seed"] == 1 and prov["seeds"]["agent_config_sha256"] == L.LIVE_AGENT.sha256()
    assert prov["episodes"]["live_act_learn_sessions"] == 150
    assert prov["episodes"]["learning_demonstrated"] is False
    assert prov["persona_set"]["final_evaluation"]["episodes_per_arm"] == {"agent": 120, "random": 120}


def test_the_bundle_refuses_a_table_the_final_evaluation_did_not_run(tmp_path):
    from ai_core.adaptive.agent import AdaptiveAgent
    table = tmp_path / "other.json"
    L.store.save(AdaptiveAgent(L.LIVE_AGENT), table)
    with pytest.raises(SystemExit, match="not the final evaluation"):
        L.bundle(table, tmp_path / "bundle", t2_doc=_t2_doc("0" * 64), warmstart={}, images={}, head="abc")
    assert not (tmp_path / "bundle").exists()
