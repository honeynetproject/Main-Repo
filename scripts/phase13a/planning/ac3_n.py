"""Phase 13A M4: AC-3 sample-size planning at TV_plan (spec §17.1; D-167). numpy, `.venv-ml` only.

    .venv-ml/bin/python scripts/phase13a/planning/ac3_n.py [--sims 300]

The complete tuple criterion is simulated for the 12 pre-registered tuples at a true TV of TV_plan = 0.2†. A tuple
passes if all three hold:
- the Holm-adjusted p of the paired permutation test < 0.05;
- TV_bc >= 0.1;
- the paired-bootstrap 95% CI lower bound > 0.

n is the smallest value >= n_min = 400† at which each tuple passes with probability >= 80%.

**Generative model (stated for review).** Arm 2 draws X from a K = 6 category distribution (probabilities
proportional to 1/k). Arm 1 equals arm 2 with probability 1 - TV_plan, and otherwise takes a category outside
arm 2's support. The marginal TV is therefore exactly TV_plan, and pairs are as correlated as a common-random-
numbers design makes them.

Simulation settings (an approximation of the pre-registered 10,000 / 2,000): 2,000 permutations and 1,000 bootstrap
replicates per tuple. Writes `reports/phase13a/m4/ac3_n.json`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
M4 = ROOT / "reports/phase13a/m4"
TV_PLAN, TV_MIN, ALPHA, N_MIN, K, TUPLES, PERMS, BOOT = 0.2, 0.1, 0.05, 400, 6, 12, 2000, 1000


def tv_counts(c1, c2, n):
    return 0.5 * np.abs(c1 - c2).sum(axis=-1) / n


def one_tuple(n, rng):
    p = 1.0 / np.arange(1, K + 1)
    p /= p.sum()
    x2 = rng.choice(K, size=n, p=p)
    shift = rng.random(n) < TV_PLAN
    x1 = np.where(shift, K + rng.choice(K, size=n, p=p), x2)          # disjoint categories K..2K-1
    oh1, oh2 = np.eye(2 * K)[x1], np.eye(2 * K)[x2]
    obs = tv_counts(oh1.sum(0), oh2.sum(0), n)
    flips = rng.random((PERMS, n)) < 0.5
    c1 = (~flips) @ oh1 + flips @ oh2
    c2 = flips @ oh1 + (~flips) @ oh2
    null = tv_counts(c1, c2, n)
    p_val = (1 + np.sum(null >= obs - 1e-12)) / (PERMS + 1)
    idx = rng.integers(0, n, size=(BOOT, n))
    b1 = np.stack([np.bincount(x1[r], minlength=2 * K) for r in idx])
    b2 = np.stack([np.bincount(x2[r], minlength=2 * K) for r in idx])
    boot = tv_counts(b1, b2, n) - null.mean()
    return p_val, obs - null.mean(), np.quantile(boot, 0.025)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sims", type=int, default=300)
    args = ap.parse_args(argv)
    rng = np.random.default_rng(20261120)
    rows = []
    for n in (400, 500, 600, 800):
        passes = np.zeros(TUPLES)
        for _ in range(args.sims):
            res = [one_tuple(n, rng) for _ in range(TUPLES)]
            ps = np.array([r[0] for r in res])
            order = np.argsort(ps)
            adj, run = np.empty(TUPLES), 0.0
            for k, i in enumerate(order):
                run = max(run, min(1.0, (TUPLES - k) * ps[i]))
                adj[i] = run
            passes += [(adj[t] < ALPHA) and (res[t][1] >= TV_MIN) and (res[t][2] > 0) for t in range(TUPLES)]
        rate = passes / args.sims
        rows.append({"n": n, "min_tuple_pass_rate": float(rate.min()), "mean_tuple_pass_rate": float(rate.mean())})
        print(rows[-1], flush=True)
    ok = [r["n"] for r in rows if r["min_tuple_pass_rate"] >= 0.8]
    out = {"format": "cdp-13a-m4-ac3-n-v1", "TV_plan": TV_PLAN, "TV_min": TV_MIN, "n_min": N_MIN, "tuples": TUPLES,
           "permutations": PERMS, "bootstrap": BOOT, "sims": args.sims, "grid": rows,
           "n": max(N_MIN, ok[0]) if ok else None, "model": "K=6 categories, 1/k probabilities; arm 1 shifted to a "
           "disjoint category with probability TV_plan"}
    (M4 / "ac3_n.json").write_text(json.dumps(out, indent=1) + "\n")
    print("n =", out["n"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
