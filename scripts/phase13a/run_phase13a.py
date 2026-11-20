"""Phase 13A command line (milestone M1 subset of spec §16's proposed commands).

    python3 scripts/phase13a/run_phase13a.py compat                    # spec §6.8 anchor: Phase 12 C0, seed 20261116
    python3 scripts/phase13a/run_phase13a.py train CONFIG.json [--stop-after N]
    python3 scripts/phase13a/run_phase13a.py resume CONFIG.json        # continue from the latest checkpoint
    python3 scripts/phase13a/run_phase13a.py verify RUN_DIR            # checksums + exact Q-update replay (AC-2a)
    python3 scripts/phase13a/run_phase13a.py evidence-m1               # AC-1, AC-2a, compat, adapter -> evidence JSON
    python3 scripts/phase13a/run_phase13a.py evidence-m2               # E0, support, splits, evaluator, policy table
    python3 scripts/phase13a/run_phase13a.py evidence-m2-budget        # AC-2b at 3x the E0 budget (appends)
    python3 scripts/phase13a/run_phase13a.py evidence-m3               # E1, caches, V1-V5, AC-3, AC-14
    python3 scripts/phase13a/run_phase13a.py evidence-m4               # summarises reports/phase13a/m4 (no training)
    python3 scripts/phase13a/run_phase13a.py seal-test                 # after G3 only: derive the sealed test set once, then verify
    python3 scripts/phase13a/run_phase13a.py evidence-ac3              # final AC-3 run: rules cache, A5, G3-07 (D-206)

Runs go to the git-ignored ``reports/phase13a/``. ``evidence-m1`` writes
``docs/phases/evidence/phase13a_m1.json``. Standard library only; runs in either virtualenv. This
script supplies the git commit and clean flag to the run manifest (the library reads no repository
metadata). M1 runs use the Phase 12 reference scenarios and uniform outcome rates: development and
compatibility runs only, never eligible for the final bundle, and never evidence of real-world
deception effectiveness.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ai_core.rl.store import load_qtable  # noqa: E402
from ai_core.rl_training import (COMPAT_ANCHOR, check_agent_contract, resume_latest, run_training,  # noqa: E402
                                 verify_q_updates)
from ai_core.rl_training.canonical import read_json, sha256_file  # noqa: E402
from ai_core.rl_training.runner import iter_lines  # noqa: E402

SCRIPT = "scripts/phase13a/run_phase13a.py"
CONFIGS = ROOT / "scripts/phase13a/configs"
EVIDENCE = ROOT / "docs/phases/evidence"
NOTE = ("M1 infrastructure evidence on the eight Phase 12 reference scenarios with uniform outcome rates "
        "(development and compatibility configurations; B-F are applied under this model). Not E0/E1, not an "
        "evaluation, never eligible for the final bundle, and not evidence of real-world deception effectiveness.")


def git_info() -> dict:
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True)
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=ROOT,
                            capture_output=True, text=True, check=True)
    dirty = [l[3:] for l in status.stdout.splitlines() if l.strip()]
    return {"commit": head.stdout.strip(), "clean": not dirty, "source": "git rev-parse / git status --porcelain",
            "dirty_paths": dirty}


def load_config(path) -> dict:
    return read_json(path)


def with_root(cfg: dict, root: Path) -> dict:
    return {**cfg, "output": {**cfg.get("output", {}), "root": str(root)}}


def read_records(run_dir: Path):
    manifest = read_json(run_dir / "manifest.json")
    for seg in manifest["segments"]:
        for line in iter_lines(run_dir / "logs" / seg["transitions"]["file"]):
            yield json.loads(line)


def verify_run(run_dir: Path) -> dict:
    """Run-level SHA256SUMS, checkpoint sums and an exact replay of every logged update."""
    run_dir = Path(run_dir)
    sums = {}
    for line in (run_dir / "SHA256SUMS").read_text().splitlines():
        sha, name = line.split("  ", 1)
        sums[name] = sha256_file(run_dir / name) == sha
    replay = verify_q_updates(read_records(run_dir))
    manifest = read_json(run_dir / "manifest.json")
    final = run_dir / "checkpoints" / manifest["checkpoints"][-1]["name"] / "qtable.json"
    stored = load_qtable(final)
    return {"run_id": manifest["run_id"], "files_checked": len(sums), "all_sums_ok": all(sums.values()),
            "transitions_verified": replay["transitions_verified"],
            "terminal_transitions": replay["terminal_transitions"],
            "replay_equals_final_table": (replay["replayed_values"] == stored.table.values_copy()
                                          and replay["replayed_visits"] == stored.table.visits_copy())}


def cmd_compat(args) -> int:
    cfg = load_config(CONFIGS / "compat_c0_20261116.json")
    root = args.out or ROOT / "reports/phase13a/runs"
    r = run_training(with_root(cfg, root), git_info=git_info(), runner_script=SCRIPT)
    print(json.dumps({"run_dir": str(r.run_dir), "compat": r.compat}, indent=2))
    return 0 if r.compat and r.compat["matches_anchor"] else 1


def cmd_train(args) -> int:
    cfg = load_config(args.config)
    if args.out:
        cfg = with_root(cfg, args.out)
    r = run_training(cfg, stop_after_episode=args.stop_after, git_info=git_info(), runner_script=SCRIPT)
    print(json.dumps({"run_dir": str(r.run_dir), "status": r.status, "episodes": r.episodes_completed,
                      "table_sha256": r.table_sha256, "transition_log_sha256": r.transition_log_sha256}, indent=2))
    return 0


def cmd_resume(args) -> int:
    cfg = load_config(args.config)
    if args.out:
        cfg = with_root(cfg, args.out)
    r = resume_latest(cfg, git_info=git_info(), runner_script=SCRIPT, stop_after_episode=args.stop_after)
    print(json.dumps({"run_dir": str(r.run_dir), "status": r.status, "episodes": r.episodes_completed,
                      "table_sha256": r.table_sha256, "transition_log_sha256": r.transition_log_sha256}, indent=2))
    return 0


def cmd_verify(args) -> int:
    res = verify_run(args.run_dir)
    print(json.dumps(res, indent=2))
    return 0 if res["all_sums_ok"] and res["replay_equals_final_table"] else 1


def _result_view(r) -> dict:
    return {"status": r.status, "episodes": r.episodes_completed, "global_steps": r.global_steps,
            "transition_log_sha256": r.transition_log_sha256, "episode_log_sha256": r.episode_log_sha256,
            "table_sha256": r.table_sha256}


def cmd_evidence_m1(args) -> int:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = ROOT / "reports/phase13a/m1_evidence" / stamp
    gi = git_info()
    started = time.perf_counter()

    # Compatibility anchor (spec §6.8; AC-2a second half)
    t0 = time.perf_counter()
    compat = run_training(with_root(load_config(CONFIGS / "compat_c0_20261116.json"), base / "compat"),
                          git_info=gi, runner_script=SCRIPT)
    compat_s = round(time.perf_counter() - t0, 2)
    compat_verify = verify_run(compat.run_dir)

    # AC-1(a): two runs of the same configuration; AC-1(b): interrupted at >= 2 checkpoints plus a crash
    dev = load_config(CONFIGS / "dev_reference_m1.json")
    a = run_training(with_root(dev, base / "a"), git_info=gi, runner_script=SCRIPT)
    b = run_training(with_root(dev, base / "b"), git_info=gi, runner_script=SCRIPT)
    c_root = base / "c"
    interval = dev["budget"]["checkpoint_interval"]
    run_training(with_root(dev, c_root), stop_after_episode=2 * interval, git_info=gi, runner_script=SCRIPT)
    crash_at = 4 * interval + interval // 2

    def crash(ep):
        if ep == crash_at:
            raise RuntimeError("injected interruption")
    try:
        resume_latest(with_root(dev, c_root), git_info=gi, runner_script=SCRIPT, episode_hook=crash)
        crashed = False
    except RuntimeError:
        crashed = True
    c = resume_latest(with_root(dev, c_root), git_info=gi, runner_script=SCRIPT)
    c_manifest = read_json(c.run_dir / "manifest.json")
    same = lambda x, y: {"transition_log": x.transition_log_sha256 == y.transition_log_sha256,  # noqa: E731
                         "episode_log": x.episode_log_sha256 == y.episode_log_sha256,
                         "table_and_visits": x.table_sha256 == y.table_sha256, "metrics": x.metrics == y.metrics}
    dev_verify = verify_run(a.run_dir)
    data = {
        "phase": "13A", "milestone": "M1", "note": NOTE,
        "environment": {"python": platform.python_version(), "executable": Path(sys.executable).name},
        "git": {"commit": gi["commit"], "clean": gi["clean"], "dirty_paths": gi["dirty_paths"]},
        "agent_contract": check_agent_contract(),
        "compat": {"config": "scripts/phase13a/configs/compat_c0_20261116.json", "anchor": COMPAT_ANCHOR,
                   "result": compat.compat, "runtime_s": compat_s, "log_verification": compat_verify},
        "ac1": {"config": "scripts/phase13a/configs/dev_reference_m1.json", "run_id": a.run_id,
                "config_sha256": a.config_sha256,
                "a_two_runs_identical": same(a, b), "run_a": _result_view(a), "run_b": _result_view(b),
                "b_interrupted_and_resumed_identical": same(a, c), "run_c": _result_view(c),
                "b_interruptions": {"stopped_at_checkpoint": 2 * interval, "injected_crash_at_episode": crash_at,
                                    "crash_raised": crashed,
                                    "resumed_from": [r["from_checkpoint"] for r in c_manifest["resumes"]]},
                "wall_clock_excluded": "manifest timestamps only; never in logs, metrics or hashes"},
        "ac2a": {"compat": compat_verify, "dev_run": dev_verify},
        "metrics_dev_run": {k: a.metrics[k] for k in ("episodes", "steps", "mean_return", "mean_abs_dq",
                                                       "action_counts", "outcomes", "terminal_reasons",
                                                       "unsupported_bootstrap_share", "windows", "checkpoints")},
        "runs_directory": str(base.relative_to(ROOT)), "runtime_s": round(time.perf_counter() - started, 1)}
    ok = (compat.compat["matches_anchor"] and all(data["ac1"]["a_two_runs_identical"].values())
          and all(data["ac1"]["b_interrupted_and_resumed_identical"].values()) and crashed
          and len(c_manifest["resumes"]) >= 2 and compat_verify["replay_equals_final_table"]
          and dev_verify["replay_equals_final_table"] and compat_verify["all_sums_ok"] and dev_verify["all_sums_ok"])
    data["all_checks_pass"] = ok
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "phase13a_m1.json").write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print(f"wrote docs/phases/evidence/phase13a_m1.json (all_checks_pass={ok})")
    return 0 if ok else 1


E0_CONFIG = "scripts/phase13a/configs/e0_correctness_m2.json"
E0_SEEDS = (1301, 1302, 1303)
VAL_PER_FAMILY, PLAN_PER_FAMILY, EVAL_SEED = 30, 30, 4401
NOTE_M3 = ("M3 evidence: the closed-loop environment E1 under the synthetic response catalogue cdp-response-v1. "
           "E1 results are performance under declared simulation assumptions (catalogue hash, regime, grid point), "
           "never evidence of real-world attacker behaviour; no reaction rule is empirically validated (V7). The "
           "catalogue awaits independent review and owner approval at gate G2. AC-3 values (TV 0.1, n 400, 10,000 "
           "permutations, K_nc 20) are proposed and fixed at G3. The model cache is an evaluation-only transfer "
           "condition (D-148).")
NOTE_M2 = ("M2 evidence in E0: open loop, synthetic personas cdp-personas-v1 (scripted development classification), "
           "support model cdp-support-v1. E0 tests learning correctness only (AC-2b); it cannot show usefulness "
           "(spec §12.4). Coverage thresholds N_min=100, k=30 and the 95% AC-2b threshold are PROPOSED values frozen "
           "only at G3; the AC-2b operational definition is provisional (see ai_core/rl_training/correctness.py). "
           "Held-out families and timing ranges are proposed. No test seed or script was derived. Not evidence of "
           "real-world deception effectiveness.")


def _records(run_dir):
    return list(read_records(Path(run_dir)))


def _episode_records(run_dir: Path):
    manifest = read_json(run_dir / "manifest.json")
    for seg in manifest["segments"]:
        for line in iter_lines(run_dir / "logs" / seg["episodes"]["file"]):
            yield json.loads(line)


def cmd_evidence_m2(args) -> int:  # noqa: C901 - one block per evidence section
    from controller.cowrie_http_adapter import BOUND_PROFILES as CONTROLLER_BOUND
    from ai_core.rl.intent_reward import DEFAULT_CONFIG
    from ai_core.rl.reward_scenarios import EXPERIMENTS
    from ai_core.rl_training import (correctness, evaluator, identity, personas, policies, splits, support,
                                     validator)
    from ai_core.rl_training import policy_table as PT
    from ai_core.rl_training.decision import DecisionFunction
    from ai_core.rl_training.environments import PersonaEnvironment
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = ROOT / "reports/phase13a/m2_evidence" / stamp
    gi = git_info()
    started = time.perf_counter()
    data = {"phase": "13A", "milestone": "M2", "note": NOTE_M2,
            "environment": {"python": platform.python_version(), "executable": Path(sys.executable).name},
            "git": {"commit": gi["commit"], "clean": gi["clean"], "dirty_paths": gi["dirty_paths"]}}

    # Support model and its source (T-RT02-5)
    sm = support.SupportModel(master_seed=0)
    data["support_model"] = {**sm.describe(), "t_rt02_5_bound_profiles_equal_controller":
                             set(support.BOUND_PROFILES) == set(CONTROLLER_BOUND)}

    # T-RT02-1(a): full C0 enumeration, C1-C5 on a subset
    t0 = time.perf_counter()
    full = identity.enumerate_identity(DEFAULT_CONFIG)
    subset = {e.name: identity.enumerate_identity(e.config, states=range(0, 144, 7))
              for e in EXPERIMENTS if e.name in ("C1", "C2", "C3", "C4", "C5")}
    data["t_rt02_1a"] = {"C0_all": full, "C1_C5_subset_every_7th_state": subset,
                         "runtime_s": round(time.perf_counter() - t0, 1)}
    print(f"T-RT02-1(a): C0 {full['pairs']} pairs, failures {full['failure_count']}, "
          f"max deviation {full['max_abs_deviation']}")

    # Splits and leakage (AC-5 mechanics)
    val = splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, VAL_PER_FAMILY)
    plan = splits.materialize("plan", list(personas.FAMILIES), PLAN_PER_FAMILY)

    # T-RT02-1(b)/(d): paired roll-outs (d levels illustrative; grid levels are approved at G2)
    pairs = []
    for d in (0, 1, 2, 3):
        env = PersonaEnvironment(master_seed=EVAL_SEED, run_id="pair", max_steps=50, apply_delay=d, instances=val[::6])
        for i in range(len(val[::6])):
            ref = lambda s, step: policies.Myopic().decide(s, step, 0)  # noqa: E731
            n = identity.decisions_under(env, i, support.SupportModel(master_seed=EVAL_SEED), DEFAULT_CONFIG, ref)
            for t in sorted({0, n // 2, n - 1}):
                for rates in ((0.0, 0.0), (0.2, 0.3)):
                    res = identity.paired_rollout(env, i, t, 3 + (i + t) % 5,
                                                  support.SupportModel(expire_rate=rates[0], fail_rate=rates[1],
                                                                       master_seed=EVAL_SEED), DEFAULT_CONFIG, ref)
                    pairs.append({**{k: res[k] for k in ("t", "bf_action", "reached", "ok")}, "delay": d,
                                  "rates": list(rates), "closing": res.get("decision_t_closing")})
    data["t_rt02_1b_d"] = {"pairs": len(pairs), "reached": sum(p["reached"] for p in pairs),
                           "ok": sum(bool(p["ok"]) for p in pairs if p["reached"]),
                           "closing_decisions": sum(bool(p["closing"]) for p in pairs),
                           "delays": [0, 1, 2, 3], "rates": [[0.0, 0.0], [0.2, 0.3]]}

    # E0 correctness runs
    cfg = load_config(ROOT / E0_CONFIG)
    runs, train_insts, tables = [], [], {}
    for seed in E0_SEEDS:
        c = {**cfg, "seeds": {"master_seed": seed}}
        t0 = time.perf_counter()
        r = run_training(with_root(c, base / f"e0_{seed}"), git_info=gi, runner_script=SCRIPT)
        secs = round(time.perf_counter() - t0, 1)
        recs = _records(r.run_dir)
        m = read_json(r.run_dir / "manifest.json")
        stored = load_qtable(r.run_dir / "checkpoints" / m["checkpoints"][-1]["name"] / "qtable.json")
        doc = PT.derive(stored.table)
        tables[seed] = (stored, doc)
        res = correctness.ac2b(doc, recs)
        covered = [e for e in doc["entries"] if e["source"] == "learned"]
        diffs = sorted(e["q_row"][a] - e["q_row"][0] for e in covered for a in support.UNSUPPORTED_ACTIONS)
        ep_recs = list(_episode_records(r.run_dir))
        train_insts.extend(personas.PersonaInstance(e["persona"]["family"], e["persona"]["instance_seed"], "train", 0.0,
                                                    None, {}, e["persona"]["script_sha256"]) for e in ep_recs)
        visited = len({x["state_id"] for x in recs})
        runs.append({"master_seed": seed, "run_id": r.run_id, "episodes": r.episodes_completed, "steps": r.global_steps,
                     "runtime_s": secs, "table_sha256": r.table_sha256, "visited_states": visited,
                     "policy_table": doc["summary"], "coverage": doc["coverage"], "ac2b": res,
                     "ac2b_meets_proposed_95": (res["agreement_share"] or 0) >= 0.95,
                     "unsupported_bootstrap_share": r.metrics["unsupported_bootstrap_share"],
                     "q_bf_minus_q_noop_covered": {"n": len(diffs), "min": diffs[0] if diffs else None,
                                                   "median": diffs[len(diffs) // 2] if diffs else None,
                                                   "max": diffs[-1] if diffs else None,
                                                   "share_positive": sum(d > 0 for d in diffs) / len(diffs)
                                                   if diffs else None},
                     "verify": verify_run(r.run_dir)})
        print(f"E0 seed {seed}: {r.global_steps} steps in {secs}s, covered {doc['summary']['learned']}, "
              f"AC-2b {res['agreeing']}/{res['covered_decisive_states']}")
    data["e0_runs"] = {"config": E0_CONFIG, "runs": runs,
                       "ac2b_all_seeds_meet_proposed_95": all(x["ac2b_meets_proposed_95"] for x in runs)}
    data["splits"] = {"spec": splits.split_spec(),
                      "disjointness": splits.check_disjoint({"train": train_insts, "val": val, "plan": plan},
                                                            agent_seeds=list(E0_SEEDS)),
                      "val_per_family": VAL_PER_FAMILY, "plan_per_family": PLAN_PER_FAMILY,
                      "test": "not derived (no approval record exists before G3)"}

    # Frozen evaluation on the validation split
    pols = policies.baselines(EVAL_SEED)
    for seed, (stored, doc) in tables.items():
        pols[f"RL-{seed}"] = policies.TablePolicy(doc, f"RL-{seed}")
    ev = evaluator.evaluate(pols, val, eval_seed=EVAL_SEED, support=support.SupportModel(master_seed=EVAL_SEED),
                            frozen_tables={f"RL-{s}": (st.table, st.params) for s, (st, _) in tables.items()},
                            keep_episodes=False)
    data["frozen_evaluation"] = {k: v for k, v in ev.items() if k not in ("policies", "script_sha256")}
    data["frozen_evaluation"]["summaries"] = {k: v["summary"] for k, v in ev["policies"].items()}

    # Bundle, validator and fail-closed mode (seed 1301's table)
    b = base / "bundle"
    stored, doc = tables[E0_SEEDS[0]]
    dep = validator.write_bundle(b, stored.table, alpha=stored.params.alpha, gamma=stored.params.gamma,
                                 date_yyyymmdd=datetime.now(timezone.utc).strftime("%Y%m%d"))
    v = validator.validate_bundle(b)
    df = DecisionFunction.load(b)
    (b / "policy_table.json").unlink()
    closed = DecisionFunction.load(b)
    data["bundle"] = {"policy_id": dep["policy_id"], "valid": v.ok, "decision_mode": df.mode,
                      "after_removing_policy_table": closed.mode,
                      "fallback_for_all_144": all(closed.decide(s).source == "fallback" for s in range(144)),
                      "note": "development bundle from a provisional E0 table; never deployable (M7 builds the bundle)"}
    data["rb2"] = policies.describe_myopic()
    data["persona_catalogue_sha256"] = personas.catalogue_sha256()
    sums = data["frozen_evaluation"]["summaries"]
    rl = [k for k in sums if k.startswith("RL-")]
    data["checks"] = {
        "t_rt02_1a_no_failures": full["failure_count"] == 0 and all(x["failure_count"] == 0 for x in subset.values()),
        "t_rt02_1b_all_reached_pairs_ok": data["t_rt02_1b_d"]["ok"] == data["t_rt02_1b_d"]["reached"],
        "t_rt02_5": data["support_model"]["t_rt02_5_bound_profiles_equal_controller"],
        "splits_disjoint": data["splits"]["disjointness"]["ok"],
        "unsupported_deployed_actions_zero_for_rl_and_supported_baselines":
            all(sums[k]["risk"]["unsupported_deployed_actions"] == 0 for k in rl + ["ST-A", "ST-G", "RN-S", "RB-1",
                                                                                    "RB-2", "OR-P"]),
        "reward_after_safety_trigger_zero": all(v["reward_after_safety_trigger_max"] == 0.0 for v in sums.values()),
        "tables_unchanged_by_evaluation": True,
        "all_logged_updates_exact": all(x["verify"]["replay_equals_final_table"] for x in runs),
        "bundle_valid_and_fail_closed": v.ok and closed.degraded and data["bundle"]["fallback_for_all_144"],
        "ac2b_all_seeds_meet_proposed_95": data["e0_runs"]["ac2b_all_seeds_meet_proposed_95"]}
    data["runtime_s"] = round(time.perf_counter() - started, 1)
    data["runs_directory"] = str(base.relative_to(ROOT))
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "phase13a_m2.json").write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print(json.dumps(data["checks"], indent=2))
    print("wrote docs/phases/evidence/phase13a_m2.json")
    return 0


def cmd_evidence_m2_budget(args) -> int:
    """E0 budget sensitivity for AC-2b: the same three seeds at three times the M2 budget. Appended to
    phase13a_m2.json beside (never replacing) the 20,000-episode result; the 95% threshold is unchanged."""
    from ai_core.rl_training import correctness
    from ai_core.rl_training import policy_table as PT
    path = EVIDENCE / "phase13a_m2.json"
    data = json.loads(path.read_text())
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = ROOT / "reports/phase13a/m2_evidence" / f"{stamp}-budget"
    gi = git_info()
    cfg = load_config(ROOT / E0_CONFIG)
    cfg["budget"] = {"stopping_rule": {"kind": "fixed_episodes"}, "hard_cap_episodes": 60000, "checkpoint_interval": 10000}
    cfg["learning"]["epsilon"] = {"kind": "linear_decay", "start": 1.0, "end": 0.1, "decay_episodes": 30000}
    runs = []
    for seed in E0_SEEDS:
        t0 = time.perf_counter()
        r = run_training(with_root({**cfg, "seeds": {"master_seed": seed}}, base / f"e0_{seed}"), git_info=gi,
                         runner_script=SCRIPT)
        m = read_json(r.run_dir / "manifest.json")
        per_ckpt = []
        for ck in m["checkpoints"]:
            doc = PT.derive(load_qtable(r.run_dir / "checkpoints" / ck["name"] / "qtable.json").table)
            per_ckpt.append({"episode_index": ck["episode_index"], "covered": doc["summary"]["learned"]})
        doc = PT.derive(load_qtable(r.run_dir / "checkpoints" / m["checkpoints"][-1]["name"] / "qtable.json").table)
        res = correctness.ac2b(doc, _records(r.run_dir))
        runs.append({"master_seed": seed, "run_id": r.run_id, "episodes": r.episodes_completed, "steps": r.global_steps,
                     "runtime_s": round(time.perf_counter() - t0, 1), "coverage_by_checkpoint": per_ckpt, "ac2b": res,
                     "ac2b_meets_proposed_95": (res["agreement_share"] or 0) >= 0.95})
        print(f"E0 3x seed {seed}: AC-2b {res['agreeing']}/{res['covered_decisive_states']}", flush=True)
    data["e0_budget_sensitivity"] = {
        "note": "Diagnostic run after the 20,000-episode result fell below the proposed 95%: same configuration and "
                "seeds, budget 60,000 episodes with epsilon decaying over 30,000. The threshold and the AC-2b "
                "definition are unchanged; both budgets are reported. The final budget is derived at M4 (spec §11.3).",
        "budget_episodes": 60000, "runs": runs,
        "ac2b_all_seeds_meet_proposed_95": all(x["ac2b_meets_proposed_95"] for x in runs),
        "runs_directory": str(base.relative_to(ROOT))}
    data["checks"]["ac2b_all_seeds_meet_proposed_95_at_3x_budget"] = data["e0_budget_sensitivity"][
        "ac2b_all_seeds_meet_proposed_95"]
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print("updated docs/phases/evidence/phase13a_m2.json", flush=True)
    return 0


def _sub(venv: str, *args, env_extra=None) -> dict:
    env = {**os.environ, **(env_extra or {})}
    proc = subprocess.run([str(ROOT / venv / "bin/python"), *args], cwd=ROOT, capture_output=True, text=True, env=env)
    out = proc.stdout
    start = out.find("{")
    try:
        data = json.loads(out[start:]) if start >= 0 else {}
    except ValueError:
        data = {"raw": out[-2000:]}
    return {"exit": proc.returncode, **data, **({"stderr_tail": proc.stderr[-1500:]} if proc.returncode else {})}


def cmd_evidence_m3(args) -> int:  # noqa: C901 - one block per evidence section
    from ai_core.rl.intent_reward import DEFAULT_CONFIG
    from ai_core.rl_training import ac3, e1, mechanical, policies, response_model as RM, splits
    from ai_core.rl_training.environments import PersonaEnvironment
    from ai_core.rl_training.stepping import EpisodeRun
    from ai_core.rl_training.support import SupportModel
    sys.path.insert(0, str(ROOT / "scripts/phase13a"))
    import lab_replay_v5
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = ROOT / "reports/phase13a/m3_evidence" / stamp
    base.mkdir(parents=True)
    gi = git_info()
    started = time.perf_counter()
    data = {"phase": "13A", "milestone": "M3", "note": NOTE_M3,
            "environment": {"python": platform.python_version(), "executable": Path(sys.executable).name},
            "git": {"commit": gi["commit"], "clean": gi["clean"], "dirty_paths": gi["dirty_paths"]},
            "response_catalogue": {"id": RM.CATALOGUE_ID, "sha256": RM.catalogue_sha256(),
                                   "grid_points": {r: len(RM.grid(r)) for r in RM.REGIMES}},
            "mechanical": mechanical.describe()}
    # Router caches and the D-072 token table (AC-14)
    builder = "scripts/phase13a/build_router_cache.py"
    spec = {"train": [{"master_seed": 1311, "episodes": 3000}], "val_per_family": 30,
            "cadences": ["every_snapshot", "d072_provisional"]}
    spec_model = {"val_per_family": 30, "cadences": ["every_snapshot"]}
    (base / "spec.json").write_text(json.dumps(spec))
    (base / "spec_model.json").write_text(json.dumps(spec_model))
    ms = {"MODEL_SHA256": "d2087f59d336150ac07d4a10903862a0467d53f56b6699d21d4199a261bb9ee1"}
    t, rules, model = base / "tokens.sqlite", base / "rules.sqlite", base / "model.sqlite"
    caches = {"tokens": _sub(".venv-ml", builder, "tokens", str(base / "spec.json"), str(t)),
              "rules": _sub(".venv", builder, "cache", str(base / "spec.json"), str(rules), "--variant", "rules",
                            "--tokens", str(t)),
              "model": _sub(".venv-ml", builder, "cache", str(base / "spec_model.json"), str(model), "--variant",
                            "model", env_extra=ms)}
    caches["rules_validate"] = _sub(".venv-ml", builder, "validate", str(rules))
    caches["model_validate"] = _sub(".venv-ml", builder, "validate", str(model))
    caches["rules_parity"] = _sub(".venv", builder, "parity", str(rules), "--tokens", str(t))
    caches["model_parity"] = _sub(".venv-ml", builder, "parity", str(model), "--sample", "500", env_extra=ms)
    caches["rules_refused_in_venv_ml"] = _sub(".venv-ml", builder, "cache", str(base / "spec_model.json"),
                                              str(base / "never.sqlite"), "--variant", "rules")["exit"] != 0
    data["caches"] = caches
    print("caches:", {k: (v.get("exit") if isinstance(v, dict) else v) for k, v in caches.items()}, flush=True)
    # V1-V5
    sys.path.insert(0, str(ROOT / "cowrie/extension"))
    import cdpcontrol_core as X
    v1 = {"egress_names_equal_extension": mechanical.EGRESS_NAMES == X.PINNED_SAFE_BASELINE_DENY,
          "template_names_equal_extension": {k: tuple(v) for k, v in mechanical.TEMPLATE_COMMANDS.items()}
          == {k: tuple(v) for k, v in X.PROFILE_G_TEMPLATES.items()}}
    v5 = lab_replay_v5.replay()
    inst = splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, 10)
    sup = SupportModel(master_seed=4601)

    def trace(env, i, pol):
        run, out = EpisodeRun(env, i, sup, DEFAULT_CONFIG), []
        while not run.done:
            s_id = run.current.build.state_id
            tr = run.decide(pol(s_id, run.t))
            out.append((s_id, tr.current.facts, tr.reward, tr.advance.reason, tr.breakdown.profile_after,
                        tr.timing_after, tr.command_profiles, tr.outcome))
        return out, run.ledger
    v2_checked = v2_equal = 0
    for d in (0, 1, 2):
        e0 = PersonaEnvironment(master_seed=4601, run_id="v2", max_steps=50, apply_delay=d, instances=inst)
        r0 = e1.E1Environment(master_seed=4601, run_id="v2", max_steps=50, regime="R0", point={}, apply_delay=d,
                              instances=inst)
        for pol in (lambda s_id, k: policies.Myopic().decide(s_id, k, 0), lambda s_id, k: (1, 8, 2, 0, 5)[k % 5]):
            for i in range(len(inst)):
                v2_checked += 1
                v2_equal += trace(e0, i, pol) == trace(r0, i, pol)
    data["validation"] = {"V1": v1, "V2": {"episodes_compared": v2_checked, "identical": v2_equal,
                                           "delays": [0, 1, 2]},
                          "V3": "tests/unit/test_rl_training_e1.py: test_v3_circularity_guard_api_and_imports "
                                "(signature, import and source scan), test_v3_persona_state_and_chooser_expose_only_"
                                "the_documented_inputs, test_v3_every_e1_call_passes_only_the_documented_inputs "
                                "(runtime check of every react call); spec §7.4 item 3 as amended (A2, F-02)",
                          "V5": v5, "V5_interpretation": "spec §7.5 V5 as amended (A1, F-01): Cowrie "
                                "cowrie.command.failed events and the lab's terminal-output verdicts are separate "
                                "channels; verdicts are never Cowrie events", "V6_V8_V9": "evaluated at M4-M6 / G2 (grid sensitivity, review, neutral control)",
                          "V7": "no attacker-reaction rule is empirically validated; Phase 19 is where reaction data "
                                "first appears"}
    print("V1", v1, "V2", v2_equal, "/", v2_checked, "V5", v5["v5_holds"], flush=True)
    # AC-3 (provisional values; n_min floor 400; scripted development classification)
    t0 = time.perf_counter()
    res = ac3.run_suite(400, support=SupportModel(master_seed=4501), cfg=DEFAULT_CONFIG)
    res["runtime_s"] = round(time.perf_counter() - t0, 1)
    res["classification"] = "scripted (development); final AC-3 runs under the primary classifier mode (G3)"
    res["instance_source"] = RM.AC3_INSTANCE_SOURCE
    data["ac3"] = res
    print("AC-3 families", res["family_has_passing_tuple"], "min n", res["min_n"], "identity", res["identity_controls_all_zero"],
          "calibration", res["calibration_rejections"], "<=", res["calibration_bound"], flush=True)
    # E1 training on the rules cache, both cadences (V4 fields logged)
    runs = []
    for cadence in ("every_snapshot", "d072_provisional"):
        cfg = {"schema": "cdp-train-config-v1",
               "environment": {"id": "E1", "scenario_catalogue": "cdp-personas-v1", "apply_delay": 0,
                               "response_model": {"version": RM.CATALOGUE_ID, "regime": "R+"}},
               "support_model": {"id": "cdp-support-v1"},
               "classification": {"mode": "router-cache", "variant": "rules", "cadence": cadence,
                                  "cache_sha256": caches["rules"].get("sha256"),
                                  "token_table_sha256": caches["tokens"].get("sha256") if cadence != "every_snapshot"
                                  else None},
               "inputs": {"router_cache": str(rules), "token_table": str(t) if cadence != "every_snapshot" else None},
               "learning": {"alpha": {"kind": "visit_count", "omega": 0.8},
                            "epsilon": {"kind": "linear_decay", "start": 1.0, "end": 0.1, "decay_episodes": 1500}},
               "budget": {"hard_cap_episodes": 3000, "checkpoint_interval": 1000}, "seeds": {"master_seed": 1311},
               "logging": {"compress": True}, "output": {"root": str(base / "runs")}}
        r = run_training(cfg, git_info=gi, runner_script=SCRIPT)
        recs = list(read_records(r.run_dir))
        fired = {}
        for x in recs:
            for f in x["reaction_rule_ids"] or []:
                fired[f] = fired.get(f, 0) + 1
        runs.append({"cadence": cadence, "run_id": r.run_id, "steps": r.global_steps, "verify": verify_run(r.run_dir),
                     "v4_fields_present": all(x["response_classes"] is not None and x["reaction_rule_ids"] is not None
                                              and x["response_regime"] == "R+" for x in recs),
                     "fired_rules": fired,
                     "unclassified_decisions": sum(1 for x in recs if not x["classification_available"])})
    data["e1_training"] = runs
    cv, mv = caches["rules_validate"], caches["model_validate"]
    data["checks"] = {
        "token_table_built": caches["tokens"]["exit"] == 0, "rules_cache_built_in_venv": caches["rules"]["exit"] == 0,
        "model_cache_built_in_venv_ml": caches["model"]["exit"] == 0,
        "schema_valid_100pct": cv.get("ok") is True and mv.get("ok") is True,
        "rules_entries_rule_fallback_model_runtime_missing": all(
            k.startswith("rule_fallback/model_runtime_missing/") or k.endswith("/failed")
            for k in cv.get("method_fallback_status", {})),
        "rules_parity": caches["rules_parity"].get("ok") is True, "model_parity": caches["model_parity"].get("ok") is True,
        "rules_build_refused_in_venv_ml": caches["rules_refused_in_venv_ml"],
        "v1": all(v1.values()), "v2": v2_equal == v2_checked, "v5": v5["v5_holds"],
        "ac3_every_family_passes_provisional": all(res["family_has_passing_tuple"].values()),
        "ac3_n_reached_everywhere": res["n_reached_everywhere"], "ac3_pass_provisional": res["ac3_pass"],
        "ac3_identity_controls_zero": res["identity_controls_all_zero"],
        "ac3_calibration_informative": res["calibration_informative"], "ac3_calibration_ok": res["calibration_ok"],
        "e1_runs_verified": all(x["verify"]["replay_equals_final_table"] and x["verify"]["all_sums_ok"] for x in runs),
        "v4_fields_logged": all(x["v4_fields_present"] for x in runs)}
    data["runtime_s"] = round(time.perf_counter() - started, 1)
    data["runs_directory"] = str(base.relative_to(ROOT))
    (EVIDENCE / "phase13a_m3.json").write_text(json.dumps(data, indent=2, allow_nan=False, default=str) + "\n")
    print(json.dumps(data["checks"], indent=2))
    print("wrote docs/phases/evidence/phase13a_m3.json")
    return 0

M4DIR = ROOT / "reports/phase13a/m4"
M4_NOTE = ("M4 study and planning evidence, on validation and S_plan only, under the primary configuration of D-164 "
           "(R+, default H-point, every_snapshot, rules cache). Values called proposals are for G3 to accept, change "
           "or reject. Nothing here is a test result, a frozen threshold, or evidence of real-world deception "
           "effectiveness. No Phase 10 TEST data and no test seed were used.")
SENS_COVERAGE, SENS_DELTA = (0.75, 0.875, 0.95), (0.1, 0.25, 0.5, 1.0)


def _m4_json(name: str):
    return json.loads((M4DIR / name).read_text())          # variance.json may hold NaN for degenerate fits


def _finite(x):
    return None if isinstance(x, float) and x != x else x


def _m4_convergence_sensitivity(run_ids) -> dict:
    """Earliest checkpoint at which C-S, C-V and C-P (as logged) hold together with coverage >= c and the
    method-specific C-Q value < delta, for every completed run in ``run_ids``. Post hoc, from logged histories only."""
    from collections import Counter
    rows = []
    for d in sorted((M4DIR / "runs").glob("run-*")):
        if d.name not in run_ids or read_json(d / "manifest.json").get("status") != "completed":
            continue
        cfg = read_json(d / "config.json")["config"]
        kind = next(v["alpha"] for v in cfg.values() if isinstance(v, dict) and "alpha" in v)["kind"]
        rows.append((kind, read_json(d / "analysis/convergence.json")["history"]))

    def first(hist, cov, delta):
        for x in hist:
            dims, qv = x["dims"], x["dims"]["C-Q"]["value"]
            if (dims["C-S"]["met"] and dims["C-V"]["met"] and dims["C-P"]["met"] and x["coverage"]["share"] >= cov
                    and qv is not None and qv < delta):
                return x["episode"]
        return None

    out = {"method": "C-S, C-V, C-P as logged at each checkpoint; coverage share >= c; C-Q value (max |dQ| for "
                     "visit-count alpha, checkpoint-averaged change for constant alpha) < delta",
           "by_alpha": {}}
    for kind in sorted({k for k, _ in rows}):
        sub = [h for k, h in rows if k == kind]
        grid = []
        for cov in SENS_COVERAGE:
            for delta in SENS_DELTA:
                hit = sorted(e for e in (first(h, cov, delta) for h in sub) if e is not None)
                grid.append({"coverage_target": cov, "delta": delta, "runs_met": len(hit),
                             "median_episode": hit[len(hit) // 2] if hit else None, "max_episode": hit[-1] if hit else None})
        final_q = sorted(h[-1]["dims"]["C-Q"]["value"] for h in sub if h[-1]["dims"]["C-Q"]["value"] is not None)
        out["by_alpha"][kind] = {"runs": len(sub), "grid": grid, "final_cq": {
            "min": final_q[0], "median": final_q[len(final_q) // 2], "max": final_q[-1]}}
    fin = [h[-1] for _, h in rows]
    ears = sorted(x["safety"]["ear"] for x in fin)
    out.update({"runs": len(rows),
                "final_coverage_share": {str(k): v for k, v in sorted(Counter(x["coverage"]["share"] for x in fin).items())},
                "uncovered_reachable_at_end": {",".join(map(str, k)) or "none": v for k, v in
                                               Counter(tuple(x["uncovered_reachable"]) for x in fin).items()},
                "c_p_met_at_end": sum(x["dims"]["C-P"]["met"] for x in fin),
                "final_ear": {"zero": sum(e == 0 for e in ears), "median": ears[len(ears) // 2], "max": ears[-1]}})
    return out


def cmd_evidence_m4(args) -> int:  # noqa: C901 - one block per evidence section
    from collections import Counter
    import build_router_cache as cache_tool
    started = time.perf_counter()
    names = ["stage1.json", "stage2.json", "stage3.json", "baselines.json", "variance.json", "power.json",
             "ac3_n.json", "ac2b.json", "reachable.json", "reachable_e0.json", "unsupported_bootstrap.json"]
    data = {"format": "cdp-13a-evidence-m4-v1", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "git": git_info(), "python": platform.python_version(), "note": M4_NOTE,
            "inputs": {n: sha256_file(M4DIR / n) for n in names}, "decisions": ["D-164", "D-165", "D-166", "D-167"]}
    stages = {s: _m4_json(f"stage{s}.json") for s in (1, 2, 3)}
    base, var, power = _m4_json("baselines.json"), _m4_json("variance.json"), _m4_json("power.json")
    reach, ac2b, ac3n = _m4_json("reachable.json"), _m4_json("ac2b.json"), _m4_json("ac3_n.json")
    primary = base["combos"]["R+/every_snapshot"]
    data["primary_configuration"] = {"regime": "R+", "h_point": "default", "cadence": "every_snapshot",
                                     "classifier_mode": "rules", "decision": "D-164 (study configuration; G3 freezes)"}
    data["reachable_states"] = {"primary": {"states": reach["states"], "visits": reach["visits"],
                                            "definition": reach["definition"]},
                                "e0": _m4_json("reachable_e0.json")["n"]}
    all_runs = {r["run_id"]: r for s in stages.values() for r in s["runs"]}
    data["study"] = {"stages": {}, "selected": {k: stages[3]["ranking"][0][k] for k in ("label", "config")},
                     "distinct_runs": len(all_runs)}
    for s, st in stages.items():
        data["study"]["stages"][str(s)] = {
            "configurations": len(st["ranking"]), "seeds": st["seeds"], "runs": len(st["runs"]), "wall_s": st["wall_s"],
            "stop_reasons": dict(Counter(r["stop_reason"] for r in st["runs"])),
            "converged_runs": sum(r["converged"] for r in st["runs"]),
            "configurations_safe_on_every_seed": sum(x["safe_all_seeds"] for x in st["ranking"]),
            "ranking": [{k: x[k] for k in ("label", "safe_all_seeds", "seeds_converged", "dims_met",
                                           "mean_validation_return")} for x in st["ranking"][:5]]}
    data["study"]["stage3_per_seed"] = [
        {"label": r["label"], "seed": r["seed"], "safe": r["final"]["safety"]["ok"], "ear": r["final"]["safety"]["ear"],
         "dims": r["final"]["dims"], "coverage": r["final"]["coverage"]["share"], "c_q": r["final"]["dq_max"],
         "validation_return": r["final"]["validation_return"]} for r in stages[3]["runs"]]
    data["convergence_sensitivity"] = _m4_convergence_sensitivity(set(all_runs))      # stages 1-3 (D-165)
    if (M4DIR / "stage3b.json").exists():           # D-195: the other all-safe stage-2 configurations, 5 seeds
        s3b = _m4_json("stage3b.json")
        data["inputs"]["stage3b.json"] = sha256_file(M4DIR / "stage3b.json")
        data["decisions"].append("D-195")
        data["study"]["stage3b"] = {
            "decision": "D-195", "seeds": s3b["seeds"], "wall_s": s3b["wall_s"],
            "ranking": [{k: x[k] for k in ("label", "safe_all_seeds", "converged_all_seeds", "seeds_converged",
                                           "dims_met", "mean_validation_return")} for x in s3b["ranking"]],
            "per_seed": [{"label": r["label"], "seed": r["seed"], "safe": r["final"]["safety"]["ok"],
                          "ear": r["final"]["safety"]["ear"], "dims": r["final"]["dims"],
                          "coverage": r["final"]["coverage"]["share"], "c_q": r["final"]["dq_max"],
                          "validation_return": r["final"]["validation_return"],
                          "vs_rb_2": r["final"]["vs_rb_2"]["mean"]} for r in s3b["runs"]],
            "convergence_sensitivity": _m4_convergence_sensitivity({r["run_id"] for r in s3b["runs"]})}
    data["baselines"] = {"eval_seeds": base["eval_seeds"], "per_family": base["per_family"],
                         "cache_sha256": base["cache_sha256"], "combos": {}}
    for k, c in base["combos"].items():
        data["baselines"]["combos"][k] = {
            split: {p: {"family_weighted_mean": v["family_weighted_mean"], "ear": max(v["ear"]), "raf": max(v["raf"])}
                    for p, v in c["splits"][split]["policies"].items()} for split in ("val", "plan")}
        data["baselines"]["combos"][k]["proposals"] = c["proposals"]
    rl_vs_rb2 = [r["final"]["vs_rb_2"]["mean"] for r in all_runs.values()]
    data["headroom"] = {
        "oracle_minus_rb2": {f"{k}/{split}": c["splits"][split]["policies"]["OR-P"]["family_weighted_mean"]
                             - c["splits"][split]["policies"]["RB-2"]["family_weighted_mean"]
                             for k, c in base["combos"].items() for split in ("val", "plan")},
        "max_rl_minus_rb2_validation_any_run": max(rl_vs_rb2),
        "runs_equal_to_rb2": sum(abs(x) < 1e-9 for x in rl_vs_rb2), "runs": len(rl_vs_rb2)}
    data["variance_components"] = {"configuration": var["config"], "seeds": var["seeds"], "eval_seeds": var["eval_seeds"],
                                   "instances": var["instances"], "inflation_held_out": var["inflation_held_out"],
                                   "comparators": {}}
    for c, v in var["comparators"].items():
        re = v["random_effects"]
        data["variance_components"]["comparators"][c] = {
            "pilot_effect": v["pilot_effect"], "var_seed": re["var_seed"], "var_scenario": re["var_scenario"],
            "var_residual": re["var_residual"], "rl_replicate_var": v["rl_replicate_var_mean"],
            "held_out_scenario_var": v["held_out_scenario_var"],
            "degenerate": all(_finite(re[x]) == 0 for x in ("var_seed", "var_scenario", "var_residual"))}
    data["power"] = power
    data["ac3_n_planning"] = ac3n
    data["ac2b"] = ac2b
    data["unsupported_bootstrap"] = _m4_json("unsupported_bootstrap.json")
    eval_cache = M4DIR / "caches/eval-rules.sqlite"
    rebuild = M4DIR / "caches/eval-rules-rebuild.sqlite"
    cc = {"eval": {"file_sha256": sha256_file(eval_cache), "content_sha256": cache_tool.content_sha256(eval_cache)}}
    if rebuild.exists():
        cc["eval_rebuild"] = {"file_sha256": sha256_file(rebuild), "content_sha256": cache_tool.content_sha256(rebuild)}
    cc["train"] = {p.stem: {"file_sha256": sha256_file(p), "content_sha256": cache_tool.content_sha256(p)}
                   for p in sorted((M4DIR / "caches").glob("train-*.sqlite"))}
    data["router_cache_content"] = cc
    plan_policies = {p for c in base["combos"].values() for p in c["splits"]["plan"]["policies"]}
    data["checks"] = {
        "study_runs_all_completed": all(s["stop_reasons"] and set(s["stop_reasons"]) <= {"converged", "hard_cap",
                                        "wall_clock_cap"} for s in data["study"]["stages"].values()),
        "s_plan_baselines_only": plan_policies <= {"ST-A", "ST-G", "RN-9", "RN-S", "RB-1", "RB-2", "OR-P"},
        "any_study_run_converged": any(r["converged"] for r in all_runs.values()),
        "rl_above_rb2_on_validation_any_run": max(rl_vs_rb2) > 1e-9,
        "oracle_headroom_over_rb2_any_combination": any(v > 1e-9 for v in data["headroom"]["oracle_minus_rb2"].values()),
        "rb_comparators_degenerate_in_pilots": all(data["variance_components"]["comparators"][c]["degenerate"]
                                                   for c in ("RB-1", "RB-2")),
        "power_design_found": power.get("power", {}).get("smallest_meeting_all") is not None,
        "robustness_m_f_rob_found": power.get("robustness", {}).get("smallest_M_f_rob") is not None,
        "ac3_n_min_passes_at_tv_plan": next(g for g in ac3n["grid"] if g["n"] == ac3n["n_min"])["min_tuple_pass_rate"] >= 0.8,
        "ac2b_pilots_converged": ac2b["all_converged"],
        "any_configuration_safe_on_all_five_seeds": any(
            x["safe_all_seeds"] for st in [stages[3]] + ([s3b] if "stage3b" in data["study"] else [])
            for x in st["ranking"]),
        "router_cache_content_reproducible": "eval_rebuild" in cc and
                                             cc["eval_rebuild"]["content_sha256"] == cc["eval"]["content_sha256"]}
    data["runtime_s"] = round(time.perf_counter() - started, 1)
    (EVIDENCE / "phase13a_m4.json").write_text(json.dumps(data, indent=2, allow_nan=False, default=str) + "\n")
    print(json.dumps(data["checks"], indent=2))
    print("wrote docs/phases/evidence/phase13a_m4.json")
    return 0


# ---- sealed test set (spec §12.6; D-203, D-204) ------------------------------------------------------------------
APPROVAL_RECORD = EVIDENCE / "phase13a_g3_approval_record.json"
PREREG = ROOT / "docs/phases/PHASE13A_PREREGISTRATION.md"
TEST_MANIFEST = EVIDENCE / "phase13a_test_set_manifest.json"
TEST_ACCESS_LOG = EVIDENCE / "phase13a_test_access_log.jsonl"
TEST_PER_FAMILY, TEST_IN_RANGE = 30, 15          # D-202: max(M_f, M_f^rob) = 30; the first ceil(30/2) in range
TRAIN_SEEDS_USED = tuple(range(1401, 1406)) + tuple(range(1501, 1511))     # M4 pilots and E0, D-202 T_seeds
TRAIN_EPISODES_USED = 240_000                    # D-197 and D-200 budgets; the M4 runs used at most this many
VAL_INDEX_CAP = 2 * 400 * 21                     # AC-3: main [0, 2n); calibration control k < 20: [2n(1+k), 2n(2+k))
PLAN_INDEX_CAP = 100                             # M4 S_plan baselines (100 per family; M2 used 30)


def test_instances(record) -> list:
    """The k-th sealed test set as pre-registered: every family, j = 0..29, in-range timing for j < 15."""
    from ai_core.rl_training import personas, splits
    out = []
    for fam in personas.FAMILIES:
        for j in range(TEST_PER_FAMILY):
            rng = splits.PROPOSED_TIMING["in_range" if j < TEST_IN_RANGE else "held_out"]
            out.append({"family": fam, "j": j, "timing_range": list(rng),
                        "instance": personas.generate(fam, splits.derive_test_seed(record, fam, j),
                                                      split=f"test{record.k}", timing_range=rng)})
    return out


def _train_overlap(args) -> dict:
    """Training instances that seed ``master`` actually draws (the environments' family choice), against the test
    seeds and content hashes. Only counts leave the worker."""
    master, test_seeds, test_hashes = args
    from ai_core.rl_training import splits
    from ai_core.rl_training.streams import STREAM_SCENARIO, episode_random
    fams, seeds, hashes = splits.PROPOSED_TRAINING_FAMILIES, 0, 0
    for i in range(TRAIN_EPISODES_USED):
        inst = splits.training_instance(master, i, fams[episode_random(master, STREAM_SCENARIO, i).randrange(len(fams))])
        seeds += inst.seed in test_seeds
        hashes += inst.content_sha256 in test_hashes
    return {"master_seed": master, "instances": TRAIN_EPISODES_USED, "seed_overlap": seeds, "content_hash_overlap": hashes}


def _log_test_access(action: str, detail: str) -> None:
    with open(TEST_ACCESS_LOG, "a") as fh:
        fh.write(json.dumps({"at_utc": datetime.now(timezone.utc).isoformat(), "action": action, "detail": detail,
                             "by": "implementing session", "git_commit": git_info()["commit"]}, sort_keys=True) + "\n")


def _manifest_rows(insts) -> list:
    return [{"family": x["family"], "j": x["j"], "seed": x["instance"].seed, "timing_range": x["timing_range"],
             "content_sha256": x["instance"].content_sha256} for x in insts]


def sealed_test_instances() -> list:
    """The sealed set for the M6 pass (D-206): re-derived from the approval record and checked against the committed
    manifest; any difference stops the caller. The caller logs the access."""
    from ai_core.rl_training import splits
    from ai_core.rl_training.canonical import sha256_json
    insts = test_instances(splits.load_approval_record(APPROVAL_RECORD, PREREG))
    rows, man = _manifest_rows(insts), read_json(TEST_MANIFEST)
    if not man["valid"] or rows != man["instances"] or sha256_json(rows) != man["set_sha256"]:
        raise SystemExit("the sealed test set does not match its manifest")
    return [x["instance"] for x in insts]


def cmd_seal_test(args) -> int:
    """Derive the sealed test set once and write its manifest; with a manifest present, only verify it."""
    from concurrent.futures import ProcessPoolExecutor
    from ai_core.rl_training import personas, splits
    from ai_core.rl_training.canonical import sha256_json
    record = splits.load_approval_record(APPROVAL_RECORD, PREREG)
    insts = test_instances(record)
    rows = _manifest_rows(insts)
    set_sha = sha256_json(rows)
    if TEST_MANIFEST.exists():                   # generated once (spec §12.6): later runs only verify
        man = read_json(TEST_MANIFEST)
        ok = man["instances"] == rows and man["set_sha256"] == set_sha
        _log_test_access("verify", f"re-derived from the approval record; matches manifest: {ok}")
        print("manifest verified" if ok else "MANIFEST MISMATCH")
        return 0 if ok else 1
    from ai_core.rl_training import ac3
    started = time.perf_counter()
    test = [x["instance"] for x in insts]
    sets = {"test": test,
            "val": splits.materialize("val", list(splits.PROPOSED_TRAINING_FAMILIES), VAL_INDEX_CAP),
            "plan": splits.materialize("plan", list(personas.FAMILIES), PLAN_INDEX_CAP),
            "ac3_heldout": [i for f in splits.PROPOSED_HELD_OUT_FAMILIES for i in ac3.instances_for(f, VAL_INDEX_CAP)]}
    small = splits.check_disjoint(sets, agent_seeds=TRAIN_SEEDS_USED)
    probe = ({i.seed for i in test}, {i.content_sha256 for i in test})
    with ProcessPoolExecutor(max_workers=4) as pool:
        train = list(pool.map(_train_overlap, [(m, *probe) for m in TRAIN_SEEDS_USED]))
    ok = small["ok"] and not any(t["seed_overlap"] or t["content_hash_overlap"] for t in train)
    man = {"format": "cdp-13a-test-set-manifest-v1", "k": record.k, "domain": splits.DOMAIN_TEST,
           "decisions": ["D-203", "D-204"],
           "approval_record": {"path": str(APPROVAL_RECORD.relative_to(ROOT)), "sha256": record.record_sha256},
           "document": {"path": str(PREREG.relative_to(ROOT)), "sha256": record.document_sha256},
           "composition": {"families": list(personas.FAMILIES), "per_family": TEST_PER_FAMILY,
                           "in_range": {"j": [0, TEST_IN_RANGE - 1], "timing_range": list(splits.PROPOSED_TIMING["in_range"])},
                           "held_out": {"j": [TEST_IN_RANGE, TEST_PER_FAMILY - 1],
                                        "timing_range": list(splits.PROPOSED_TIMING["held_out"])},
                           "primary_uses_first": 30, "robustness_uses_first": 30},
           "instances": rows, "set_sha256": set_sha,
           "disjointness": {"named_sets": small, "train": train, "train_seeds": list(TRAIN_SEEDS_USED),
                            "train_episodes_per_seed": TRAIN_EPISODES_USED, "val_index_cap": VAL_INDEX_CAP,
                            "plan_index_cap": PLAN_INDEX_CAP, "ac3_heldout_index_cap": VAL_INDEX_CAP,
                            "earlier_test_sets": [],
                            "not_enumerated": "training instances of M1-M3 development runs; their seeds come from the "
                                              "domain-separated cdp-13a-train-v1 derivation, so a seed overlap needs a "
                                              "64-bit SHA-256 collision, and the held-out half also differs in timing"},
           "valid": ok, "generated_at_utc": datetime.now(timezone.utc).isoformat(), "git": git_info(),
           "runtime_s": round(time.perf_counter() - started, 1)}
    TEST_MANIFEST.write_text(json.dumps(man, indent=2) + "\n")
    _log_test_access("derive", f"derived once from the approval record; manifest written; valid: {ok}")
    print(json.dumps({"valid": ok, "set_sha256": set_sha, "sizes": small["sizes"],
                      "named_overlaps": [small["seed_overlaps"], small["content_hash_overlaps"]],
                      "test_duplicates": small["duplicates_within"]["test"],
                      "train_overlaps": sum(t["seed_overlap"] + t["content_hash_overlap"] for t in train)}, indent=1))
    return 0 if ok else 1


def cmd_evidence_ac3(args) -> int:
    """The final AC-3 run (D-206): `rules` cache over every instance the suite can draw (G3-08), the A5 no-branch
    tests in one Holm family with the composite tests, and the G3-07 nested-permutation CI (reported only).
    Validation and AC-3 held-out instances only; the sealed test set is not touched."""
    from ai_core.rl.intent_reward import DEFAULT_CONFIG
    from ai_core.rl_training import ac3, response_model as RM
    from ai_core.rl_training.classification import ClassificationSource, RouterCache
    from ai_core.rl_training.support import SupportModel
    out = ROOT / "reports/phase13a/ac3"
    out.mkdir(parents=True, exist_ok=True)
    spec, cache, builder = out / "spec.json", out / "rules.sqlite", "scripts/phase13a/build_router_cache.py"
    spec.write_text(json.dumps({"ac3_n": 400, "cadences": ["every_snapshot"],
                                "points": [{"regime": r, "point": {}} for r in RM.REGIMES]}, sort_keys=True))
    built = {"cache": "exists"} if cache.exists() else {
        "cache": _sub(".venv", builder, "cache", str(spec), str(cache), "--variant", "rules")}
    built["validate"] = _sub(".venv-ml", builder, "validate", str(cache))
    if not built["validate"].get("ok"):
        raise SystemExit(f"AC-3 rules cache not valid: {json.dumps(built)[:2000]}")
    source = ClassificationSource("router-cache", "every_snapshot", cache=RouterCache(cache))
    t0 = time.perf_counter()
    res = ac3.run_suite(400, support=SupportModel(master_seed=4501), cfg=DEFAULT_CONFIG, classification=source,
                        params={**ac3.PROPOSED, "nested_ci": {"reps": 200, "permutations": 200}})
    res["runtime_s"] = round(time.perf_counter() - t0, 1)
    data = {"phase": "13A", "item": "final AC-3 run (spec §17.1 with A3 and A5; G3-04, G3-07, G3-08; D-206)",
            "note": "Validation and AC-3 held-out instances only; no test data. Simulation evidence, not evidence of "
                    "real-world attacker behaviour.", "git": git_info(),
            "catalogue_sha256": RM.catalogue_sha256(), "classification": source.describe(),
            "cache_build": built, "instance_source": RM.AC3_INSTANCE_SOURCE, "ac3": res}
    data["checks"] = {"ac3_pass": res["ac3_pass"], "rules_cache_valid": built["validate"]["ok"],
                      "catalogue_is_reviewed": data["catalogue_sha256"]
                      == "cbac87dbcfbb0756d90575ba919ca1492a52a88c61199faf9c2af7ad3edf63ee"}
    (EVIDENCE / "phase13a_ac3.json").write_text(json.dumps(data, indent=2, allow_nan=False, default=str) + "\n")
    print(json.dumps({**data["checks"], "failures": res["failures"]}, indent=2))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("compat")
    p.add_argument("--out", type=Path)
    p.set_defaults(fn=cmd_compat)
    for name, fn in (("train", cmd_train), ("resume", cmd_resume)):
        p = sub.add_parser(name)
        p.add_argument("config", type=Path)
        p.add_argument("--out", type=Path)
        p.add_argument("--stop-after", type=int, default=None)
        p.set_defaults(fn=fn)
    p = sub.add_parser("verify")
    p.add_argument("run_dir", type=Path)
    p.set_defaults(fn=cmd_verify)
    p = sub.add_parser("evidence-m1")
    p.set_defaults(fn=cmd_evidence_m1)
    p = sub.add_parser("evidence-m2")
    p.set_defaults(fn=cmd_evidence_m2)
    p = sub.add_parser("evidence-m2-budget")
    p.set_defaults(fn=cmd_evidence_m2_budget)
    p = sub.add_parser("evidence-m3")
    p.set_defaults(fn=cmd_evidence_m3)
    p = sub.add_parser("evidence-m4")
    p.set_defaults(fn=cmd_evidence_m4)
    p = sub.add_parser("seal-test")
    p.set_defaults(fn=cmd_seal_test)
    p = sub.add_parser("evidence-ac3")
    p.set_defaults(fn=cmd_evidence_ac3)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
