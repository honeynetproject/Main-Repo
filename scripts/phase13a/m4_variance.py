"""Phase 13A M4: variance components from pilot policies on validation (spec §12.5.5). Standard library.

    .venv/bin/python scripts/phase13a/m4_variance.py STAGE_JSON [--config LABEL]

The pilot policies are the final checkpoints of the chosen configuration's stage runs (by default the top of the
stage ranking), turned into policy tables (`policy_table.derive`, N_min 100, k 30). Each is evaluated on the
800 `S_val` instances under the primary configuration (D-164), with the same R = 3 evaluation seeds,
environment construction and cache as `m4_baselines.py`, so it is paired with every baseline under common random
numbers.

For each comparator B, the matrix D_ij is the replicate-averaged RL - B over (seed i, instance j). The script
reports:
- the random-effects variance components (seed, scenario, residual);
- the within-cell replicate variance of the difference;
- the family-weighted pilot effect.

For the held-out families F3 and F10, which RL never sees here, the scenario-level variance of the difference is
taken as the validation families' ratio (paired-difference scenario variance / baseline-return scenario variance)
times the held-out families' `S_plan` baseline variance, times 1.5 (spec §12.5.5, proposed). Output goes to
`reports/phase13a/m4/variance.json`.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
M4 = ROOT / "reports/phase13a/m4"
COMPARATORS = ("ST-A", "ST-G", "RN-9", "RN-S", "RB-1", "RB-2")
INFLATION = 1.5


def policy_doc(run_dir: Path) -> dict:
    from ai_core.rl_training.canonical import read_json
    from ai_core.rl_training.checkpoint import load_checkpoint
    from ai_core.rl_training.policy_table import derive
    man = read_json(run_dir / "manifest.json")
    last = man["checkpoints"][-1]
    loaded = load_checkpoint(run_dir / "checkpoints" / last["name"], config_sha256=man["config_sha256"],
                             source_sha256=man["source_sha256"])
    return derive(loaded.stored.table, n_min=100, k_min=30)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage_json")
    ap.add_argument("--config")
    args = ap.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import m4_baselines as B
    from ai_core.rl.intent_reward import DEFAULT_CONFIG
    from ai_core.rl_training import evaluator, splits, stats
    from ai_core.rl_training.canonical import sha256_file
    from ai_core.rl_training.classification import ClassificationSource, RouterCache
    from ai_core.rl_training.e1 import E1Environment
    from ai_core.rl_training.policies import TablePolicy
    from ai_core.rl_training.support import SupportModel
    stage = json.loads(Path(args.stage_json).read_text())
    label = args.config or stage["ranking"][0]["label"]
    runs = sorted((r for r in stage["runs"] if r["label"] == label), key=lambda r: r["seed"])
    base = json.loads((M4 / "baselines.json").read_text())["combos"]["R+/every_snapshot"]["splits"]
    insts = splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, B.PER_FAMILY)
    fams = [i.family for i in insts]
    cache = RouterCache(B.CACHE, sha256_file(B.CACHE))
    rl = []                                            # [seed][rep][instance]
    for r in runs:
        doc = policy_doc(M4 / "runs" / r["run_id"])
        reps = []
        for seed in B.EVAL_SEEDS:
            env = E1Environment(master_seed=seed, run_id=f"base-val-{seed}", max_steps=50, regime="R+", point={},
                                apply_delay=0, instances=insts,
                                classification=ClassificationSource("router-cache", "every_snapshot", cache=cache))
            res = evaluator.evaluate({"RL": TablePolicy(doc)}, insts, eval_seed=seed,
                                     support=SupportModel(master_seed=seed), reward_config=DEFAULT_CONFIG, env=env)
            reps.append([e["return"] for e in res["policies"]["RL"]["episodes"]])
        rl.append(reps)
        print("seed", r["seed"], "mean", round(statistics.fmean(sum(x) / 3 for x in zip(*reps)), 3), flush=True)
    out = {"format": "cdp-13a-m4-variance-v1", "config": label, "seeds": [r["seed"] for r in runs],
           "run_ids": [r["run_id"] for r in runs], "eval_seeds": list(B.EVAL_SEEDS), "instances": len(insts),
           "inflation_held_out": INFLATION, "comparators": {}}
    held = [f for f in base["plan"]["families"] if f not in set(fams)]
    for cname in COMPARATORS:
        b_avg = base["val"]["policies"][cname]["replicate_averaged_returns"]
        D = [[sum(rep[j] for rep in seed_reps) / len(seed_reps) - b_avg[j] for j in range(len(insts))]
             for seed_reps in rl]
        re = stats.random_effects(D, fams)
        # replicate variance of the paired difference needs per-replicate baseline returns: reconstruct from RL only
        rep_var = statistics.fmean(statistics.variance([rep[j] for rep in seed_reps]) for seed_reps in rl
                                   for j in range(len(insts)))
        by_f = {}
        for j, f in enumerate(fams):
            by_f.setdefault(f, []).append(statistics.fmean(row[j] for row in D))
        diff_scen_var = {f: statistics.variance(v) for f, v in by_f.items()}
        base_scen_var = base["val"]["policies"][cname]["scenario_var_by_family"]
        ratios = [diff_scen_var[f] / base_scen_var[f] for f in diff_scen_var if base_scen_var[f] > 0]
        ratio = statistics.fmean(ratios) if ratios else None
        plan_var = base["plan"]["policies"][cname]["scenario_var_by_family"]
        held_var = {f: (ratio * plan_var[f] * INFLATION if ratio is not None else None) for f in held}
        out["comparators"][cname] = {
            "pilot_effect": stats.family_weighted_mean(D, fams), "random_effects": re,
            "rl_replicate_var_mean": rep_var, "scenario_var_by_family": diff_scen_var,
            "ratio_diff_to_baseline_var": ratio, "held_out_scenario_var": held_var}
        print(cname, "effect", round(out["comparators"][cname]["pilot_effect"], 3), "var seed/scen/res",
              round(re["var_seed"], 3), round(re["var_scenario"], 3), round(re["var_residual"], 3), flush=True)
    (M4 / "variance.json").write_text(json.dumps(out, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
