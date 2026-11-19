"""Phase 13A M4: the E0 budget for AC-2b (D-152; spec §11.3, §17 AC-2b). Standard library.

    python3 scripts/phase13a/m4_ac2b.py reachable    # E0 empirical reachable set (RN-S, 4,000 episodes x 5 seeds)
    python3 scripts/phase13a/m4_ac2b.py pilot        # E0 convergence pilots on seeds 1401-1405 (2 workers)
    python3 scripts/phase13a/m4_ac2b.py budget       # fixed-episode runs at the derived budget; AC-2b per seed

E0 uses scripted classification, the M2 correctness configuration (visit-count alpha omega 0.8, linear epsilon
1.0 to 0.1 over 10,000 episodes, gamma 0.9) and `cdp-convergence-v1` with the proposed values. Convergence pilots
cap at 120,000 episodes and 30 minutes.

**Budget.** The largest convergence point across the pilots times 2 (§11.3). If some pilot does not converge, the
largest stopping episode is used and the shortfall is reported.

AC-2b is then measured at the budget with the M2 provisional definition (`correctness.py`), so G3 can freeze the
budget, the definition and the threshold (D-152). E0 runs log transitions, which AC-2b needs. Output goes to
`reports/phase13a/m4/ac2b.json`.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
M4 = ROOT / "reports/phase13a/m4"
SEEDS = (1401, 1402, 1403, 1404, 1405)
LEARN = {"gamma": 0.9, "alpha": {"kind": "visit_count", "omega": 0.8},
         "epsilon": {"kind": "linear_decay", "start": 1.0, "end": 0.1, "decay_episodes": 10000}, "max_steps": 50}


def base_cfg(seed, root):
    return {"schema": "cdp-train-config-v1",
            "environment": {"id": "E0", "scenario_catalogue": "cdp-personas-v1", "apply_delay": 0},
            "support_model": {"id": "cdp-support-v1"}, "classification": {"mode": "scripted", "cadence": "every_snapshot"},
            "learning": LEARN, "seeds": {"master_seed": seed}, "metrics": {"window_episodes": 1000},
            "logging": {"compress": True, "transitions": True}, "output": {"root": str(root.relative_to(ROOT))}}


def cmd_reachable(args) -> int:
    from ai_core.rl.intent_reward import DEFAULT_CONFIG
    from ai_core.rl_training.environments import PersonaEnvironment
    from ai_core.rl_training.policies import RandomPolicy
    from ai_core.rl_training.stepping import EpisodeRun
    from ai_core.rl_training.support import SUPPORTED_ACTIONS, SupportModel
    seen = {}
    for seed in SEEDS:
        env = PersonaEnvironment(master_seed=seed, run_id="reach-e0", max_steps=50, apply_delay=0)
        pol, sup = RandomPolicy(SUPPORTED_ACTIONS, seed, "RN-S"), SupportModel(master_seed=seed)
        for i in range(4000):
            run = EpisodeRun(env, i, sup, DEFAULT_CONFIG)
            while not run.done:
                s = run.current.build.state_id
                seen[s] = seen.get(s, 0) + 1
                run.decide(pol.decide(s, run.t, i, run))
    (M4 / "reachable_e0.json").write_text(json.dumps({"states": sorted(seen), "n": len(seen)}, indent=1) + "\n")
    print(len(seen), "E0 reachable states")
    return 0


def pilot_one(seed):
    from ai_core.rl_training import resume_latest, run_training
    from ai_core.rl_training.canonical import read_json
    from ai_core.rl_training.config import resolve_config
    from ai_core.rl_training.runner import run_directory
    from run_phase13a import git_info
    cfg = base_cfg(seed, M4 / "e0_runs")
    cfg["budget"] = {"hard_cap_episodes": 120_000, "checkpoint_interval": 2000, "stopping_rule": {
        "kind": "convergence", "wall_clock_cap_s": 1800, "W": 5, "delta": 0.1, "span_fraction": 0.1,
        "budget_factor": 2, "n_min": 100, "k_min": 30, "coverage_target": 0.95, "level": 0.95,
        "reachable_states": json.loads((M4 / "reachable_e0.json").read_text())["states"],
        "validation": {"per_family": 100, "eval_seed": 4401, "bootstrap": 1000,
                       "nim": {"kind": "fraction_of_rb2", "value": 0.05}},
        "safety": {"ear_margin": 0.0, "raf_margin": 0.0}}}
    cfg["logging"]["transitions"] = False
    rdir = run_directory(resolve_config(cfg))
    if not (rdir / "manifest.json").exists() or read_json(rdir / "manifest.json").get("status") != "completed":
        if (rdir / "checkpoints").exists() and any((rdir / "checkpoints").glob("ckpt-e*")):
            resume_latest(cfg, git_info=git_info(), runner_script="scripts/phase13a/m4_ac2b.py")
        else:
            if rdir.exists():
                import shutil
                shutil.rmtree(rdir)
            run_training(cfg, git_info=git_info(), runner_script="scripts/phase13a/m4_ac2b.py")
    conv = read_json(rdir / "manifest.json")["convergence"]
    return {"seed": seed, "run_id": rdir.name, "stop_reason": conv["stop_reason"], "converged": conv["converged"],
            "convergence_episode": conv["convergence_episode"], "first_met": conv["first_met"],
            "episodes": read_json(rdir / "manifest.json")["episodes_completed"]}


def cmd_pilot(args) -> int:
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        res = list(pool.map(pilot_one, SEEDS))
    points = [r["convergence_episode"] or r["episodes"] for r in res]
    budget = 2 * max(points)
    out = {"pilots": res, "budget_rule": "2 x largest convergence point (non-converged pilots: their stopping episode)",
           "all_converged": all(r["converged"] for r in res), "budget": budget}
    (M4 / "ac2b.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))
    return 0


def budget_one(args_tuple):
    seed, budget, *root = args_tuple                # optional output root (M5, D-205)
    from ai_core.rl_training import correctness, run_training
    from ai_core.rl_training.canonical import read_json
    from ai_core.rl_training.config import resolve_config
    from ai_core.rl_training.policy_table import derive
    from ai_core.rl_training.runner import iter_lines, run_directory
    from run_phase13a import git_info
    cfg = base_cfg(seed, root[0] if root else M4 / "e0_budget_runs")
    cfg["budget"] = {"hard_cap_episodes": budget, "checkpoint_interval": max(1, budget // 4)}
    rdir = run_directory(resolve_config(cfg))
    if not (rdir / "manifest.json").exists() or read_json(rdir / "manifest.json").get("status") != "completed":
        if rdir.exists():
            import shutil
            shutil.rmtree(rdir)
        run_training(cfg, git_info=git_info(), runner_script="scripts/phase13a/m4_ac2b.py")
    from ai_core.rl_training.checkpoint import load_checkpoint
    man = read_json(rdir / "manifest.json")
    last = man["checkpoints"][-1]
    table = load_checkpoint(rdir / "checkpoints" / last["name"], config_sha256=man["config_sha256"],
                            source_sha256=man["source_sha256"]).stored.table
    recs = (json.loads(line) for seg in man["segments"] for line in iter_lines(rdir / "logs" / seg["transitions"]["file"]))
    res = correctness.ac2b(derive(table), recs)
    from ai_core.observations.encoder import decode
    details = []
    for d in res["disagreements"]:
        f, m = decode(d["state_id"]), d["means"]
        details.append({"state_id": d["state_id"], "phase": f.session_phase.name, "risk": f.behavioral_risk.name,
                        "deployed": d["deployed"], "acceptable": d["acceptable"],
                        "gap": max(m.values()) - m[d["deployed"]]})
    return {"seed": seed, "episodes": budget, "agreement_share": res["agreement_share"],
            "covered_decisive_states": res["covered_decisive_states"], "disagreements": len(res["disagreements"]),
            "disagreement_details": details, "definition": res["definition"]}


def cmd_budget(args) -> int:
    out = json.loads((M4 / "ac2b.json").read_text())
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        res = list(pool.map(budget_one, [(s, out["budget"]) for s in SEEDS]))
    out["at_budget"] = res
    out["min_agreement_share"] = min(r["agreement_share"] or 0 for r in res)
    (M4 / "ac2b.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(res, indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["reachable", "pilot", "budget"])
    ap.add_argument("--workers", type=int, default=2)
    args = ap.parse_args(argv)
    return {"reachable": cmd_reachable, "pilot": cmd_pilot, "budget": cmd_budget}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
