"""Phase 13A M4: the staged hyperparameter study (D-164, D-165, D-166; spec §11.2-11.5).

    python3 scripts/phase13a/m4_study.py caches                # per-seed training caches (+ S_val), 2 at a time
    python3 scripts/phase13a/m4_study.py reachable             # empirical reachable-state reference set
    python3 scripts/phase13a/m4_study.py stage 1|2|3           # run a stage (resumable; 4 workers)
    python3 scripts/phase13a/m4_study.py stage 3b              # D-195: the other all-safe stage-2 configs, 5 seeds
    python3 scripts/phase13a/m4_study.py bootstrap-share       # unsupported-bootstrap share, stage-3 top config

**Primary configuration (D-164, provisional until G3):** E1, regime R+, default H point, cadence
`every_snapshot`, `rules` router cache. Pilot seeds 1401 to 1405. Validation: 100 `S_val` instances per training
family, evaluation seed 4401.

**Cap (D-166):** 30 min wall clock or 120,000 episodes per run, 4 parallel workers.

**Convergence:** `cdp-convergence-v1` with the spec's proposed values: W 5, delta 0.1, a span of 10% of a budget
of 2 x the convergence point, N_min 100, k 30, coverage 95% of the empirical reachable set, NIM 5% of RB-2's
validation return, and safety margins 0 (provisional rule of the M4 plan).

**Stages (D-165).**
- Stage 1: every alpha x epsilon at gamma 0.9 on seeds 1401-1402.
- Stage 2: the 5 best stage-1 configurations x gamma {0, 0.5, 0.9} on seeds 1401-1403.
- Stage 3: the top 3 on seeds 1401-1405.

**Selection.** A configuration is kept if it passes C-S on every seed at its final checkpoint, and it is
converged if every seed met all five dimensions. Kept configurations are ranked as follows:
1. safety on every seed;
2. converged on every seed;
3. seeds converged;
4. dimensions met at the final checkpoint (summed over seeds);
5. mean validation return at the final checkpoint;
6. simplicity: constant over decaying, then the baseline values.

The spec's selection rule is ranks 1, 2, 5 and 6. Ranks 3 and 4 only order configurations for carrying them
into the next stage when fewer than the needed number converge; the final choice uses the spec rule.

Epsilon decay lengths are absolute episodes: f x the pilot cap (P3 of the M4 plan). Runs, caches and summaries go
to the git-ignored `reports/phase13a/m4/`. Pilot runs log episode summaries only (`logging.transitions` false),
so they are not replay-verifiable (AC-2a applies to final runs).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

M4 = ROOT / "reports/phase13a/m4"
PILOT_SEEDS = (1401, 1402, 1403, 1404, 1405)
STAGE_SEEDS = {1: PILOT_SEEDS[:2], 2: PILOT_SEEDS[:3], 3: PILOT_SEEDS, "3b": PILOT_SEEDS}
EVAL_SEED, VAL_PER_FAMILY = 4401, 100
CAP_EPISODES, CAP_SECONDS, INTERVAL, WORKERS = 120_000, 1800, 2000, 4
PRIMARY = {"regime": "R+", "point": {}, "cadence": "every_snapshot", "variant": "rules"}
REACH_EPISODES = 4000                       # per pilot seed, uniform supported-action policy (RN-S)
ALPHAS = [{"kind": "constant", "value": 0.1}, {"kind": "constant", "value": 0.05}, {"kind": "constant", "value": 0.2},
          {"kind": "visit_count", "omega": 0.6}, {"kind": "visit_count", "omega": 0.8}]
EPSILONS = [{"kind": "constant", "value": 0.1}] + [
    {"kind": kind, "start": e0, "end": emin, "decay_episodes": int(f * CAP_EPISODES)}
    for kind in ("linear_decay", "exponential_decay") for e0 in (1.0, 0.3) for emin in (0.01, 0.05) for f in (0.5, 0.8)]
GAMMAS = [0.0, 0.5, 0.9]
CARRY = {1: 5, 2: 3}


def _label(alpha, eps, gamma) -> str:
    a = f"a=c{alpha['value']}" if alpha["kind"] == "constant" else f"a=vc{alpha['omega']}"
    if eps["kind"] == "constant":
        e = f"e=c{eps['value']}"
    else:
        e = f"e={'lin' if eps['kind'] == 'linear_decay' else 'exp'}{eps['start']}>{eps['end']}/{eps['decay_episodes']}"
    return f"{a},{e},g={gamma}"


def _simplicity(alpha, eps, gamma) -> tuple:
    base_a = alpha == ALPHAS[0]
    return (alpha["kind"] != "constant", eps["kind"] != "constant", not base_a, eps != EPSILONS[0], gamma != 0.9)


# ---- caches --------------------------------------------------------------------------------------------------

def cache_path(seed: int) -> Path:
    return M4 / "caches" / f"train-{seed}.sqlite"


def cmd_caches(args) -> int:
    (M4 / "caches").mkdir(parents=True, exist_ok=True)

    def build(seed):
        out = cache_path(seed)
        if out.exists():
            return seed, "exists"
        spec = {"train": [{"master_seed": seed, "episodes": CAP_EPISODES}], "val_per_family": VAL_PER_FAMILY,
                "cadences": [PRIMARY["cadence"]], "points": [{"regime": PRIMARY["regime"], "point": PRIMARY["point"]}]}
        sp = M4 / "caches" / f"train-{seed}.spec.json"
        sp.write_text(json.dumps(spec, sort_keys=True))
        t = time.perf_counter()
        proc = subprocess.run([str(ROOT / ".venv/bin/python"), "scripts/phase13a/build_router_cache.py", "cache",
                               str(sp), str(out), "--variant", "rules"], cwd=ROOT, capture_output=True, text=True)
        if proc.returncode:
            raise SystemExit(f"cache build failed for seed {seed}: {proc.stderr[-2000:]}")
        return seed, f"built in {time.perf_counter() - t:.0f}s: {proc.stdout.strip()[-200:]}"
    with ThreadPoolExecutor(max_workers=2) as pool:
        for seed, msg in pool.map(build, PILOT_SEEDS):
            print(seed, msg, flush=True)
    from ai_core.rl_training.canonical import sha256_file
    shas = {str(s): sha256_file(cache_path(s)) for s in PILOT_SEEDS}
    (M4 / "caches" / "caches.json").write_text(json.dumps(shas, indent=2) + "\n")
    print(json.dumps(shas, indent=2))
    return 0


def cache_shas() -> dict:
    return json.loads((M4 / "caches" / "caches.json").read_text())


# ---- reachable states ----------------------------------------------------------------------------------------

def cmd_reachable(args) -> int:
    from ai_core.rl.intent_reward import DEFAULT_CONFIG
    from ai_core.rl_training.classification import ClassificationSource, RouterCache
    from ai_core.rl_training.e1 import E1Environment
    from ai_core.rl_training.policies import RandomPolicy
    from ai_core.rl_training.stepping import EpisodeRun
    from ai_core.rl_training.support import SUPPORTED_ACTIONS, SupportModel
    shas, visited, per_seed = cache_shas(), {}, {}
    for seed in PILOT_SEEDS:
        src = ClassificationSource("router-cache", PRIMARY["cadence"],
                                   cache=RouterCache(cache_path(seed), shas[str(seed)]))
        env = E1Environment(master_seed=seed, run_id="reach", max_steps=50, regime=PRIMARY["regime"],
                            point=PRIMARY["point"], apply_delay=0, classification=src)
        pol, sup, seen = RandomPolicy(SUPPORTED_ACTIONS, seed, "RN-S"), SupportModel(master_seed=seed), {}
        for i in range(REACH_EPISODES):
            run = EpisodeRun(env, i, sup, DEFAULT_CONFIG)
            while not run.done:
                s = run.current.build.state_id
                seen[s] = seen.get(s, 0) + 1
                run.decide(pol.decide(s, run.t, i, run))
        per_seed[seed] = len(seen)
        for s, c in seen.items():
            visited[s] = visited.get(s, 0) + c
        print(seed, len(seen), "states", flush=True)
    out = {"format": "cdp-13a-reachable-v1", "definition": f"states visited at least once by RN-S over the first "
           f"{REACH_EPISODES} training episodes of each pilot seed {list(PILOT_SEEDS)}, primary configuration (D-164)",
           "states": sorted(visited), "visits": {str(k): v for k, v in sorted(visited.items())},
           "per_seed": {str(k): v for k, v in per_seed.items()}, "n": len(visited)}
    (M4 / "reachable.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps({k: out[k] for k in ("n", "per_seed")}))
    return 0


# ---- configurations and runs ---------------------------------------------------------------------------------

def make_config(alpha, eps, gamma, seed) -> dict:
    reach = json.loads((M4 / "reachable.json").read_text())["states"]
    rule = {"kind": "convergence", "wall_clock_cap_s": CAP_SECONDS, "W": 5, "delta": 0.1, "span_fraction": 0.1,
            "budget_factor": 2, "n_min": 100, "k_min": 30, "coverage_target": 0.95, "level": 0.95,
            "reachable_states": reach,
            "validation": {"per_family": VAL_PER_FAMILY, "eval_seed": EVAL_SEED, "bootstrap": 1000,
                           "nim": {"kind": "fraction_of_rb2", "value": 0.05}},
            "safety": {"ear_margin": 0.0, "raf_margin": 0.0}}
    return {"schema": "cdp-train-config-v1",
            "environment": {"id": "E1", "scenario_catalogue": "cdp-personas-v1", "apply_delay": 0,
                            "response_model": {"version": "cdp-response-v1", "regime": PRIMARY["regime"],
                                               "h_point": PRIMARY["point"]}},
            "support_model": {"id": "cdp-support-v1"},
            "classification": {"mode": "router-cache", "variant": PRIMARY["variant"], "cadence": PRIMARY["cadence"],
                               "cache_sha256": cache_shas()[str(seed)], "token_table_sha256": None},
            "inputs": {"router_cache": str(cache_path(seed).relative_to(ROOT)), "token_table": None},
            "learning": {"gamma": gamma, "alpha": alpha, "epsilon": eps, "max_steps": 50},
            "budget": {"stopping_rule": rule, "hard_cap_episodes": CAP_EPISODES, "checkpoint_interval": INTERVAL},
            "seeds": {"master_seed": seed}, "metrics": {"window_episodes": 1000},
            "logging": {"compress": True, "transitions": False}, "output": {"root": str((M4 / "runs").relative_to(ROOT))}}


def run_one(job) -> dict:
    label, seed, cfg = job
    from ai_core.rl_training import resume_latest, run_training
    from ai_core.rl_training.canonical import read_json
    from ai_core.rl_training.config import resolve_config
    from ai_core.rl_training.runner import run_directory
    from run_phase13a import git_info
    rdir = run_directory(resolve_config(cfg))
    man = rdir / "manifest.json"
    if man.exists() and read_json(man).get("status") == "completed":
        pass
    elif (rdir / "checkpoints").exists() and any((rdir / "checkpoints").glob("ckpt-e*")):
        resume_latest(cfg, git_info=git_info(), runner_script="scripts/phase13a/m4_study.py")
    else:
        if rdir.exists():
            import shutil
            shutil.rmtree(rdir)                     # a run that died before its first checkpoint
        run_training(cfg, git_info=git_info(), runner_script="scripts/phase13a/m4_study.py")
    m = read_json(man)
    conv = m["convergence"]
    hist = read_json(rdir / "analysis" / "convergence.json")["history"]
    last = hist[-1]
    return {"label": label, "seed": seed, "run_id": m["run_id"], "episodes": m["episodes_completed"],
            "stop_reason": conv["stop_reason"], "converged": conv["converged"],
            "convergence_episode": conv["convergence_episode"], "first_met": conv["first_met"],
            "elapsed_s": conv["elapsed_s"], "final": {"episode": last["episode"],
                                                      "dims": {d: last["dims"][d]["met"] for d in last["dims"]},
                                                      "validation_return": last["validation"]["mean_return"],
                                                      "vs_rb_2": last["validation"]["vs_rb_2"],
                                                      "vs_rn_s": last["validation"]["vs_rn_s"],
                                                      "nim": last["validation"]["nim"],
                                                      "safety": last["safety"], "coverage": last["coverage"],
                                                      "dq_max": last["dq_max"]},
            "baselines": {k: v["mean_return"] for k, v in conv["validation_baselines"].items()},
            "baseline_risk": {k: v["risk"] for k, v in conv["validation_baselines"].items()}}


def stage_configs(stage) -> list:
    if stage == "3b":       # D-195: stage-2 configurations safe on every seed that stage 3 did not carry
        done = {json.dumps(c) for c in stage_configs(3)}
        s2 = json.loads((M4 / "stage2.json").read_text())["ranking"]
        return [tuple(r["config"]) for r in s2 if r["safe_all_seeds"] and json.dumps(tuple(r["config"])) not in done]
    if stage == 1:
        cands = [(a, e, 0.9) for a in ALPHAS for e in EPSILONS]
    else:
        prev = json.loads((M4 / f"stage{stage - 1}.json").read_text())
        top = [tuple(c["config"]) for c in prev["ranking"][:CARRY[stage - 1]]]
        cands = [(a, e, g) for a, e, _ in top for g in GAMMAS] if stage == 2 else top
        seen, uniq = set(), []
        for c in cands:
            k = json.dumps(c, sort_keys=True)
            if k not in seen:
                seen.add(k)
                uniq.append(c)
        cands = uniq
    return cands


def rank(results: list, cands: list) -> list:
    rows = []
    for a, e, g in cands:
        lab = _label(a, e, g)
        rs = [r for r in results if r["label"] == lab]
        safe = all(r["final"]["safety"]["ok"] for r in rs)
        conv = all(r["converged"] for r in rs)
        rows.append({"label": lab, "config": [a, e, g], "seeds": [r["seed"] for r in rs], "safe_all_seeds": safe,
                     "converged_all_seeds": conv, "seeds_converged": sum(r["converged"] for r in rs),
                     "dims_met": sum(sum(r["final"]["dims"].values()) for r in rs),
                     "mean_validation_return": sum(r["final"]["validation_return"] for r in rs) / len(rs),
                     "convergence_episodes": [r["convergence_episode"] for r in rs],
                     "stop_reasons": [r["stop_reason"] for r in rs], "simplicity": list(_simplicity(a, e, g))})
    rows.sort(key=lambda x: (not x["safe_all_seeds"], not x["converged_all_seeds"], -x["seeds_converged"],
                             -x["dims_met"], -x["mean_validation_return"], x["simplicity"]))
    return rows


def cmd_stage(args) -> int:
    stage = args.stage if args.stage == "3b" else int(args.stage)
    cands = stage_configs(stage)
    jobs = [(_label(a, e, g), s, make_config(a, e, g, s)) for a, e, g in cands for s in STAGE_SEEDS[stage]]
    out = M4 / f"stage{stage}.json"
    print(f"stage {stage}: {len(cands)} configurations x {len(STAGE_SEEDS[stage])} seeds = {len(jobs)} runs", flush=True)
    results, t0 = [], time.perf_counter()
    with ProcessPoolExecutor(max_workers=WORKERS) as pool:
        futs = {pool.submit(run_one, j): j[:2] for j in jobs}
        for k, f in enumerate(as_completed(futs), 1):
            r = f.result()
            results.append(r)
            print(f"[{k}/{len(jobs)} {time.perf_counter() - t0:.0f}s] {r['label']} seed {r['seed']}: {r['stop_reason']} "
                  f"at {r['episodes']} ep, safe={r['final']['safety']['ok']}, dims={r['final']['dims']}, "
                  f"val={r['final']['validation_return']:.3f}", flush=True)
    ranking = rank(results, cands)
    out.write_text(json.dumps({"format": "cdp-13a-m4-stage-v1", "stage": stage, "seeds": list(STAGE_SEEDS[stage]),
                               "cap": {"episodes": CAP_EPISODES, "seconds": CAP_SECONDS}, "workers": WORKERS,
                               "runs": sorted(results, key=lambda r: (r["label"], r["seed"])), "ranking": ranking,
                               "wall_s": round(time.perf_counter() - t0, 1)}, indent=2) + "\n")
    print(json.dumps(ranking[:5], indent=1)[:3000])
    return 0


def cmd_bootstrap_share(args) -> int:
    """Unsupported-bootstrap share (spec §8.1 diagnostic) of the stage-3 top configuration, from the cumulative
    counters in its checkpoints (study runs log no transitions): overall, and over the last 10% of episodes."""
    from ai_core.rl_training.checkpoint import load_checkpoint
    st = json.loads((M4 / "stage3.json").read_text())
    label = st["ranking"][0]["label"]
    out = {"format": "cdp-13a-m4-unsupported-bootstrap-v1", "label": label, "seeds": {}}
    for r in sorted((r for r in st["runs"] if r["label"] == label), key=lambda r: r["seed"]):
        d = M4 / "runs" / r["run_id"]
        man = json.loads((d / "manifest.json").read_text())

        def counters(name):
            m = load_checkpoint(d / "checkpoints" / name, config_sha256=man["config_sha256"],
                                source_sha256=man["source_sha256"]).state["metrics"]
            return m["unsupported_bootstrap"], m["bootstrap_updates"]
        cps = man["checkpoints"]
        cut = next(c for c in cps if c["episode_index"] >= 0.9 * cps[-1]["episode_index"])
        (u1, n1), (u0, n0) = counters(cps[-1]["name"]), counters(cut["name"])
        out["seeds"][str(r["seed"])] = {"overall": u1 / n1, "last_10pct": (u1 - u0) / (n1 - n0) if n1 > n0 else None,
                                        "unsupported": u1, "bootstrap_updates": n1}
        print(r["seed"], out["seeds"][str(r["seed"])], flush=True)
    (M4 / "unsupported_bootstrap.json").write_text(json.dumps(out, indent=1) + "\n")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("caches").set_defaults(fn=cmd_caches)
    sub.add_parser("reachable").set_defaults(fn=cmd_reachable)
    sub.add_parser("bootstrap-share").set_defaults(fn=cmd_bootstrap_share)
    p = sub.add_parser("stage")
    p.add_argument("stage", choices=["1", "2", "3", "3b"])
    p.set_defaults(fn=cmd_stage)
    args = ap.parse_args(argv)
    os.chdir(ROOT)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
