"""Phase 11 evidence: state table, simulator reproducibility, offline integration replay, benchmark.

    python scripts/phase11/run_phase11.py states                 # 144 states + 9 actions
    python scripts/phase11/run_phase11.py simulate [--seed N] [--episodes K]
    python scripts/phase11/run_phase11.py replay [--router auto|rules]
    python scripts/phase11/run_phase11.py bench
    python scripts/phase11/run_phase11.py all

Aggregates go to docs/phases/evidence/phase11_*.json. Per-step logs and the saved Q-table go to the
git-ignored reports/phase11/. Nothing here touches Cowrie, the network, the live database or the
model files. Run from the repository root (.venv works; .venv-ml uses the real model for `replay`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ai_core.observations import ObservationBuilder, all_states, decode, encode, encoding_spec  # noqa: E402
from ai_core.observations.behavior import BEHAVIOR_RULESET, INDICATORS  # noqa: E402
from ai_core.observations.features import THREAT_RULE_VERSION, THREAT_WEIGHTS  # noqa: E402
from ai_core.rl import (REGISTRY, DecisionPipeline, LearningParams, QLearningAgent, load_qtable,  # noqa: E402
                        run_simulation, save_qtable, table_sha256)
from ai_core.rl.scenarios import SCENARIOS  # noqa: E402

EVIDENCE = ROOT / "docs" / "phases" / "evidence"
REPORTS = ROOT / "reports" / "phase11"
FIXTURE = ROOT / "tests" / "fixtures" / "cowrie" / "phase5_6_sanitized.jsonl"
NOTE = "Synthetic/offline evidence that the Phase 11 mechanics work; not evidence of deception effectiveness."


def write(name: str, data: dict) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / name
    path.write_text(json.dumps(data, indent=2, sort_keys=False) + "\n")
    print(f"wrote {path.relative_to(ROOT)}")
    return path


def env_info() -> dict:
    try:
        import torch  # noqa: F401
        torch_available = True
    except ImportError:
        torch_available = False
    return {"python": platform.python_version(), "executable": os.path.relpath(sys.executable, ROOT),
            "torch_available": torch_available}


def cmd_states(_args) -> dict:
    states = all_states()
    ids = [encode(s) for s in states]
    data = {"phase": 11, "encoding": encoding_spec(),
            "checks": {"n_states": len(states), "unique_ids": len(set(ids)) == 144, "ids_are_0_to_143": ids == list(range(144)),
                       "round_trip_all": all(decode(encode(s)) == s for s in states)},
            "states": [{"state_id": encode(s), "features": s.to_dict()} for s in states],
            "actions": {"registry_version": REGISTRY.snapshot()["version"], "n_actions": len(REGISTRY),
                        "items": [a.to_dict() for a in REGISTRY]},
            "rule_versions": {"threat": THREAT_RULE_VERSION, "threat_weights": dict(THREAT_WEIGHTS),
                              "behavior": BEHAVIOR_RULESET,
                              "behavior_indicators": [{"indicator_id": i.indicator_id, "category": i.category,
                                                       "patterns": [{"kind": p.kind, "tokens": list(p.tokens),
                                                                     "exception": p.exception} for p in i.patterns]}
                                                      for i in INDICATORS]}}
    assert all(data["checks"].values()), data["checks"]
    write("phase11_states.json", data)
    return data


def cmd_simulate(args) -> dict:
    REPORTS.mkdir(parents=True, exist_ok=True)
    params = LearningParams()
    a = run_simulation(seed=args.seed, episodes=args.episodes, params=params, log_path=REPORTS / "sim_run_a.jsonl")
    b = run_simulation(seed=args.seed, episodes=args.episodes, params=params, log_path=REPORTS / "sim_run_b.jsonl")
    c = run_simulation(seed=args.seed + 1, episodes=args.episodes, params=params)
    bytes_identical = (REPORTS / "sim_run_a.jsonl").read_bytes() == (REPORTS / "sim_run_b.jsonl").read_bytes()
    qpath = REPORTS / "qtable.json"
    saved_sha = save_qtable(qpath, a.agent.table, params)
    loaded = load_qtable(qpath)
    first = a.transitions[0]
    data = {"phase": 11, "note": NOTE, "environment": env_info(),
            "config": {"seed": args.seed, "episodes": args.episodes, "params": params.to_dict(), "jitter": 0.2,
                       "scenarios": [{"name": s.name, "steps": len(s.steps), "description": s.description}
                                     for s in SCENARIOS]},
            "reproducibility": {"same_seed_log_bytes_identical": bytes_identical,
                                "same_seed_log_sha256": [a.log_sha256, b.log_sha256],
                                "same_seed_table_sha256": [a.table_sha256, b.table_sha256],
                                "different_seed_log_sha256": c.log_sha256,
                                "different_seed_differs": c.log_sha256 != a.log_sha256},
            "run": a.summary(),
            "persistence": {"file": str(qpath.relative_to(ROOT)), "payload_sha256": saved_sha,
                            "reload_identical": loaded.table == a.agent.table and loaded.params == params,
                            "reload_table_sha256": table_sha256(loaded.table, loaded.params)},
            "example_transition": first,
            "learned_greedy_actions": {str(s): a.agent.greedy_action(s)
                                       for s in sorted({t["state_id"] for t in a.transitions})}}
    assert bytes_identical and a.table_sha256 == b.table_sha256 and data["reproducibility"]["different_seed_differs"]
    assert data["persistence"]["reload_identical"]
    write("phase11_simulator.json", data)
    return data


def make_router(kind: str):
    from ai_core.classifier import ClassifierRouter
    if kind == "rules":                       # force the fallback even where the model is present
        return ClassifierRouter(env={**os.environ, "MODEL_DIR": str(ROOT / "nonexistent-phase11-model-dir")})
    return ClassifierRouter()


def db_fingerprint(conn) -> str:
    h = hashlib.sha256()
    for table in ("events", "sessions", "commands", "follower_cursors", "normalization_errors"):
        for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1"):
            h.update(repr(tuple(row)).encode())
    return h.hexdigest()


def cmd_replay(args) -> dict:
    from ai_core.classifier import ClassificationMetadata
    from ai_core.normalizer.follower import LogFollower
    from ai_core.persistence import connect, init_schema
    router = make_router(args.router)
    with tempfile.TemporaryDirectory() as tmp:
        conn = connect(Path(tmp) / "phase11_replay.sqlite3")
        init_schema(conn)
        LogFollower(conn, FIXTURE).replay()
        before = db_fingerprint(conn)
        counter = iter(range(10 ** 6))
        pipe = DecisionPipeline(QLearningAgent(LearningParams(), seed=args.seed),
                                id_factory=lambda: f"00000000-0000-4000-8000-{next(counter):012d}",
                                clock=lambda: "2026-11-16T00:00:00.000000Z")
        rows = [dict(r) for r in conn.execute("SELECT * FROM sessions ORDER BY started_at_utc, session_id")]
        sessions = []
        for row in rows:
            result = router.classify(row["session_id"], row["full_session"], ClassificationMetadata.from_session(row))
            d = pipe.decide(row, result.to_dict())
            der = d.build.derivation
            sessions.append({"session_id": row["session_id"], "status": row["status"],
                             "command_count": row["command_count"],
                             "classification": {"method": result.method.value, "status": result.status.value,
                                                "labels": list(result.predicted_labels),
                                                "fallback_reason": None if result.fallback_reason is None
                                                else result.fallback_reason.value,
                                                "failure_detail": result.failure_detail},
                             "features": d.build.features.to_dict(), "state_id": d.state_id,
                             "threat_risk": der.threat_risk, "action_id": d.action_id,
                             "action_code": REGISTRY.get(d.action_id).code, "selection_mode": d.selection.mode,
                             "submission_status": d.submission.status, "reason_codes": list(d.request.reason_codes)})
        unchanged = db_fingerprint(conn) == before
        conn.close()
    data = {"phase": 11, "note": "Offline replay of the sanitized Phase 5/6 fixture; not connected to live ingestion.",
            "environment": env_info(), "router": {"requested": args.router, **{
                k: v for k, v in router.health().to_dict().items()
                if k in ("mode", "model_state", "model_version", "model_failure_reason", "rule_set_version")}},
            "seed": args.seed, "sessions_decided": len(sessions), "phase7_store_unchanged": unchanged,
            "all_states_valid": all(0 <= s["state_id"] <= 143 for s in sessions),
            "all_submissions_requested": all(s["submission_status"] == "requested" for s in sessions),
            "sessions": sessions}
    assert unchanged and data["all_states_valid"] and data["all_submissions_requested"]
    suffix = "rules" if args.router == "rules" else data["router"]["mode"]
    write(f"phase11_integration_{suffix}.json", data)
    return data


def _percentiles(samples_us):
    s = sorted(samples_us)
    return {"n": len(s), "p50_us": round(statistics.median(s), 2), "p95_us": round(s[int(0.95 * (len(s) - 1))], 2),
            "max_us": round(s[-1], 2)}


def cmd_bench(args) -> dict:
    from ai_core.rl.scenarios import scripted_result
    step = SCENARIOS[1].steps[2]
    row = {"session_id": "bench", "command_count": step.command_count, "full_session": step.full_session,
           "full_session_rule": "section0-v1", "started_at_utc": "2026-01-01T00:00:00.000000Z",
           "last_activity_at_utc": "2026-01-01T00:00:04.000000Z"}
    cls = scripted_result("bench", step.command_count, step.classification, "00000000-0000-4000-8000-000000000000")
    builder, agent = ObservationBuilder(), QLearningAgent(seed=0)
    pipe = DecisionPipeline(QLearningAgent(seed=0))
    t_build, t_select, t_update, t_decide = [], [], [], []
    for i in range(args.iterations):
        t0 = time.perf_counter_ns()
        b = builder.build(row, cls)
        t1 = time.perf_counter_ns()
        sel = agent.select_action(b.state_id)
        t2 = time.perf_counter_ns()
        agent.update(b.state_id, sel.action_id, 0.1, (b.state_id + 1) % 144, False)
        t3 = time.perf_counter_ns()
        pipe.decide(row, cls)
        t4 = time.perf_counter_ns()
        t_build.append((t1 - t0) / 1e3)
        t_select.append((t2 - t1) / 1e3)
        t_update.append((t3 - t2) / 1e3)
        t_decide.append((t4 - t3) / 1e3)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "q.json"
        saves, loads = [], []
        for _ in range(20):
            t0 = time.perf_counter_ns()
            save_qtable(p, agent.table, agent.params)
            t1 = time.perf_counter_ns()
            load_qtable(p)
            t2 = time.perf_counter_ns()
            saves.append((t1 - t0) / 1e3)
            loads.append((t2 - t1) / 1e3)
        size = p.stat().st_size
    t0 = time.perf_counter()
    sim = run_simulation(seed=1, episodes=500)
    sim_s = time.perf_counter() - t0
    data = {"phase": 11, "environment": env_info(),
            "note": "One run on the development VM; indicative only. Excludes classifier inference (Phase 8/9).",
            "observation_build": _percentiles(t_build), "action_select": _percentiles(t_select),
            "q_update": _percentiles(t_update), "pipeline_decide": _percentiles(t_decide),
            "qtable_save": _percentiles(saves), "qtable_load": _percentiles(loads), "qtable_file_bytes": size,
            "simulator": {"episodes": 500, "steps": len(sim.transitions), "seconds": round(sim_s, 3),
                          "steps_per_second": round(len(sim.transitions) / sim_s, 1)}}
    write("phase11_benchmark.json", data)
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("states")
    s = sub.add_parser("simulate")
    s.add_argument("--seed", type=int, default=20261116)
    s.add_argument("--episodes", type=int, default=500)
    r = sub.add_parser("replay")
    r.add_argument("--router", choices=("auto", "rules"), default="auto")
    r.add_argument("--seed", type=int, default=20261116)
    b = sub.add_parser("bench")
    b.add_argument("--iterations", type=int, default=2000)
    a = sub.add_parser("all")
    a.add_argument("--seed", type=int, default=20261116)
    a.add_argument("--episodes", type=int, default=500)
    a.add_argument("--iterations", type=int, default=2000)
    args = ap.parse_args(argv)
    if args.cmd == "all":
        cmd_states(args)
        cmd_simulate(args)
        args.router = "rules"
        cmd_replay(args)
        args.router = "auto"
        cmd_replay(args)
        cmd_bench(args)
    else:
        {"states": cmd_states, "simulate": cmd_simulate, "replay": cmd_replay, "bench": cmd_bench}[args.cmd](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
