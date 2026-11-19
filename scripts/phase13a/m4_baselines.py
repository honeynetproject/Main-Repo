"""Phase 13A M4: baseline runs on S_val and S_plan (spec §12.5.2, §12.5.5, §9 item 6; D-164).

    .venv-ml/bin/python scripts/phase13a/m4_baselines.py tokens     # D-072 token table for the eval cache (D-154)
    .venv/bin/python    scripts/phase13a/m4_baselines.py cache      # rules cache: S_val + S_plan, R-/R+ default points
    python3             scripts/phase13a/m4_baselines.py run        # every baseline, 4 combinations, R = 3

Only the baseline policies are run: ST-A, ST-G, RN-9, RN-S, RB-1, RB-2, plus the diagnostic OR-P. Never an RL
policy on `S_plan` (spec §12.5.5).

Instances: 100 `S_val` instances per training family, and 100 `S_plan` instances per family including the
held-out F3 and F10.

Combinations: regime {R-, R+} at the default H point x cadence {every_snapshot, d072_provisional}, rules cache.

Replicates: R = 3 evaluation seeds (4401, 4402, 4403), which vary the reaction and outcome draws. Returns are
averaged within an instance before any variance is taken (spec §12.5.1).

Outputs, per combination:
- family-weighted mean returns (equal family weights);
- the per-family scenario-level variance of replicate-averaged returns;
- the within-instance replicate variance;
- EAR and RAF.

Proposals derived for each combination, all marked as proposals (G3 freezes them):
- MPI = 5% of RB-2's family-weighted validation return (Q10);
- materiality = MPI;
- NIM = MPI;
- Delta_plan = 2 x MPI.

Writes `reports/phase13a/m4/baselines.json` (git-ignored); the M4 evidence summarises it.
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
M4 = ROOT / "reports/phase13a/m4"
EVAL_SEEDS = (4401, 4402, 4403)
PER_FAMILY = 100
COMBOS = [("R-", "every_snapshot"), ("R+", "every_snapshot"), ("R-", "d072_provisional"), ("R+", "d072_provisional")]
SPEC = {"val_per_family": PER_FAMILY, "plan_per_family": PER_FAMILY, "cadences": ["every_snapshot", "d072_provisional"],
        "points": [{"regime": "R-", "point": {}}, {"regime": "R+", "point": {}}]}
TOK, CACHE = M4 / "caches" / "eval-tokens.sqlite", M4 / "caches" / "eval-rules.sqlite"
MPI_FRACTION, DELTA_FACTOR = 0.05, 2.0


def _spec_file() -> Path:
    p = M4 / "caches" / "eval.spec.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(SPEC, sort_keys=True))
    return p


def cmd_tokens(args) -> int:
    return subprocess.run([sys.executable, "scripts/phase13a/build_router_cache.py", "tokens", str(_spec_file()),
                           str(TOK)], cwd=ROOT).returncode


def cmd_cache(args) -> int:
    return subprocess.run([sys.executable, "scripts/phase13a/build_router_cache.py", "cache", str(_spec_file()),
                           str(CACHE), "--variant", "rules", "--tokens", str(TOK)], cwd=ROOT).returncode


def family_weighted(values_by_family: dict) -> float:
    return sum(sum(v) / len(v) for v in values_by_family.values()) / len(values_by_family)


def run_combo(combo) -> dict:
    regime, cadence = combo
    from ai_core.rl.intent_reward import DEFAULT_CONFIG
    from ai_core.rl_training import evaluator, splits
    from ai_core.rl_training.canonical import sha256_file
    from ai_core.rl_training.classification import ClassificationSource, RouterCache, TokenTable
    from ai_core.rl_training.e1 import E1Environment
    from ai_core.rl_training.personas import FAMILIES
    from ai_core.rl_training.policies import baselines
    from ai_core.rl_training.support import SupportModel
    cache = RouterCache(CACHE, sha256_file(CACHE))
    tokens = TokenTable(TOK, sha256_file(TOK)) if cadence == "d072_provisional" else None
    sets = {"val": splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, PER_FAMILY),
            "plan": splits.materialize("plan", list(FAMILIES), PER_FAMILY)}
    out = {}
    for split, insts in sets.items():
        per_policy = {}
        for seed in EVAL_SEEDS:
            src = ClassificationSource("router-cache", cadence, cache=cache, tokens=tokens)
            env = E1Environment(master_seed=seed, run_id=f"base-{split}-{seed}", max_steps=50, regime=regime, point={},
                                apply_delay=0, instances=insts, classification=src)
            res = evaluator.evaluate(baselines(seed), insts, eval_seed=seed, support=SupportModel(master_seed=seed),
                                     reward_config=DEFAULT_CONFIG, env=env)["policies"]
            for name, r in res.items():
                d = per_policy.setdefault(name, {"returns": [], "risk": [], "unclassified": []})
                d["returns"].append([e["return"] for e in r["episodes"]])
                d["risk"].append(r["summary"]["risk"])
        fam = [i.family for i in insts]
        summ = {}
        for name, d in per_policy.items():
            reps = d["returns"]
            avg = [sum(r[j] for r in reps) / len(reps) for j in range(len(insts))]
            by_f = {}
            for f, v in zip(fam, avg):
                by_f.setdefault(f, []).append(v)
            rep_var = statistics.fmean(statistics.variance([r[j] for r in reps]) for j in range(len(insts)))
            summ[name] = {"family_weighted_mean": family_weighted(by_f),
                          "mean_by_family": {f: statistics.fmean(v) for f, v in sorted(by_f.items())},
                          "scenario_var_by_family": {f: statistics.variance(v) for f, v in sorted(by_f.items())},
                          "replicate_var_mean": rep_var, "replicate_averaged_returns": avg,
                          "ear": [x["ear"] for x in d["risk"]], "raf": [x["raf"] for x in d["risk"]]}
        out[split] = {"instances": len(insts), "families": sorted(set(fam)), "policies": summ}
    rb2 = out["val"]["policies"]["RB-2"]["family_weighted_mean"]
    mpi = MPI_FRACTION * rb2 if rb2 > 0 else None
    return {"regime": regime, "cadence": cadence, "point": "default", "splits": out,
            "proposals": {"MPI": mpi, "materiality": mpi, "NIM": mpi, "Delta_plan": DELTA_FACTOR * mpi if mpi else None,
                          "rule": f"MPI = {MPI_FRACTION} x RB-2 family-weighted validation return; materiality = NIM = "
                                  f"MPI; Delta_plan = {DELTA_FACTOR} x MPI (spec §12.5.2, §12.5.5, §9; proposals)",
                          "owner_must_set": rb2 <= 0}}


def cmd_run(args) -> int:
    from ai_core.rl_training.canonical import sha256_file
    t0 = time.perf_counter()
    with ProcessPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run_combo, COMBOS))
    out = {"format": "cdp-13a-m4-baselines-v1", "eval_seeds": list(EVAL_SEEDS), "per_family": PER_FAMILY,
           "cache_sha256": sha256_file(CACHE), "token_table_sha256": sha256_file(TOK),
           "note": "baseline policies only; S_plan never sees an RL policy (spec §12.5.5)",
           "combos": {f"{r['regime']}/{r['cadence']}": r for r in results}, "wall_s": round(time.perf_counter() - t0, 1)}
    (M4 / "baselines.json").write_text(json.dumps(out, indent=1) + "\n")
    for k, r in out["combos"].items():
        v = r["splits"]["val"]["policies"]
        print(k, {p: round(v[p]["family_weighted_mean"], 3) for p in v}, "MPI", r["proposals"]["MPI"])
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("tokens", cmd_tokens), ("cache", cmd_cache), ("run", cmd_run)):
        sub.add_parser(name).set_defaults(fn=fn)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
