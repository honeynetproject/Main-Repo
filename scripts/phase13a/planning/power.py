"""Phase 13A M4: simulation-based power, small-seed calibration and robustness sample size (spec §12.5.3–12.5.5;
D-167). numpy, `.venv-ml` only.

    .venv-ml/bin/python scripts/phase13a/planning/power.py power        # T, M_f, R for (i), (ii), (iii)
    .venv-ml/bin/python scripts/phase13a/planning/power.py robustness   # M_f^rob for the K robustness conditions

The inputs are `reports/phase13a/m4/variance.json` (pilot policies on validation) and
`reports/phase13a/m4/baselines.json` (MPI for the primary combination). The output is
`reports/phase13a/m4/power.json`.

**Planning model, per comparator k.** D_ij = mu_k + a_i + b_j + e_ij, with
a ~ N(0, s_a^2), b_j ~ N(0, s_b,f^2) by family, and e ~ N(0, s_res^2 + s_rep^2 / R):
- s_a^2 and s_res^2 come from the pilot random-effects fit;
- s_b,f^2 is the pilot scenario variance per training family, and the derived held-out value for F3 and F10;
- the residual is split into its replicate part (the RL replicate variance) and the remainder.

The test split has the 10 families with equal weights and M_f scenarios each. The designated seed is i = 0.

**Degenerate comparators.** A comparator with every pilot difference exactly 0 (at M4: RB-1 and RB-2, which the
pilot policies match return for return) has no variance to plan with. It borrows the ST-A components and keeps its
own effect; `proxy_variance` in the output names it.

**Analysis simulated.**
1. Procedure level: p is the larger of the crossed-bootstrap p and the random-effects p.
2. Artifact level: the scenario bootstrap for seed 0.
3. Holm over the 12 hypotheses (6 comparators x 2 estimands).
4. The MPI condition on each point estimate.

The simulation uses B = 2,000 bootstrap replicates (the final analysis uses 10,000) and S datasets per design
point. Comparators are simulated independently. Holm is valid under any dependence, so this only affects how
accurate the power estimate is.

**Requirements (§12.5.5).**
- (i) RL vs RB-2 passes at both levels with probability >= 80% at mu = Delta_plan.
- (ii) All 12 pass jointly with probability >= 80%. Each comparator's mu is max(pilot estimate, Delta_plan).
- (iii) The small-seed calibration holds: 95% intervals cover the true mu in >= 93% of null datasets, for both the
  percentile bootstrap and the random-effects t interval.
- Floors: T >= 10, M_f >= 30.

**Robustness (§12.5.4).** K = 110 conditions:
- the 80 non-primary R+ points;
- the 27 R- points;
- the 3 R0 points (the neutral control, included in planning).

Each condition is a non-inferiority test at one-sided alpha 0.05 of H0: mu <= -NIM, at a true mu of 0. M_f^rob is
the smallest value with P(all K pass) = p_c^K >= 80% (conditions treated as independent), with a floor of 30.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stats_np  # noqa: E402
from ai_core.rl_training import stats as S  # noqa: E402

M4 = ROOT / "reports/phase13a/m4"
FAMILIES = ("F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10")
COMPARATORS = ("ST-A", "ST-G", "RN-9", "RN-S", "RB-1", "RB-2")
B_SIM, ALPHA, K_ROBUST = 2000, 0.05, 110
PROXY = "ST-A"   # stand-in for degenerate comparators: differs from RB-2 only in the RISKY-state choice


def load_model():
    var = json.loads((M4 / "variance.json").read_text())
    base = json.loads((M4 / "baselines.json").read_text())["combos"]["R+/every_snapshot"]
    mpi = base["proposals"]["MPI"]
    model = {}
    for c in COMPARATORS:
        v = var["comparators"][c]
        re = v["random_effects"]
        scen = dict(v["scenario_var_by_family"])
        scen.update({f: x for f, x in v["held_out_scenario_var"].items() if x is not None})
        rep = v["rl_replicate_var_mean"]
        model[c] = {"effect": v["pilot_effect"], "s_a2": re["var_seed"], "s_b2": scen,
                    "s_res2": max(re["var_residual"] - rep / len(var["eval_seeds"]), 0.0), "s_rep2": rep}
    # A comparator whose pilot differences are identically 0 (RL return-identical to it) has no variance to plan
    # with; it borrows PROXY's components, keeps its own effect, and the output says so.
    for c, m in model.items():
        if c != PROXY and m["s_a2"] == m["s_res2"] == m["s_rep2"] == 0 and not any(m["s_b2"].values()):
            model[c] = {**model[PROXY], "effect": m["effect"], "proxy": PROXY}
    return model, mpi


def simulate_D(m, mu, T, M, R, rng):
    fams = [f for f in FAMILIES for _ in range(M)]
    a = rng.normal(0, math.sqrt(m["s_a2"]), size=T)
    b = np.concatenate([rng.normal(0, math.sqrt(max(m["s_b2"].get(f, np.mean(list(m["s_b2"].values()))), 0)), size=M)
                        for f in FAMILIES])
    e = rng.normal(0, math.sqrt(m["s_res2"] + m["s_rep2"] / R), size=(T, len(fams)))
    return mu + a[:, None] + b[None, :] + e, fams


def analyse(D, fams, rng):
    boot = stats_np.crossed_bootstrap_rng(D, fams, B_SIM, rng)
    p_boot = (1 + np.sum(boot <= 0)) / (B_SIM + 1)
    re = stats_np.random_effects(D, fams)
    p_re = 1.0 - S.t_cdf(re["mu"] / re["se"], re["df"]) if re["se"] > 0 else 1.0
    art = stats_np.artifact_bootstrap_rng(D[0], fams, B_SIM, rng)
    p_art = (1 + np.sum(art <= 0)) / (B_SIM + 1)
    return {"proc_est": re["mu"], "proc_p": max(p_boot, p_re), "art_est": stats_np.family_weighted_mean(D[:1], fams),
            "art_p": p_art, "boot": boot, "re": re}


def design_power(model, mpi, delta, T, M, R, sims, rng):
    pass_rb2 = pass_all = 0
    for _ in range(sims):
        ps, ests = [], []
        for c in COMPARATORS:
            mu = delta if c == "RB-2" else max(model[c]["effect"], delta)
            D, fams = simulate_D(model[c], mu, T, M, R, rng)
            r = analyse(D, fams, rng)
            ps += [r["proc_p"], r["art_p"]]
            ests += [r["proc_est"], r["art_est"]]
        adj = stats_np.holm(ps)
        ok = [(adj[k] < ALPHA) and (ests[k] >= mpi) for k in range(len(ps))]
        k_rb2 = 2 * COMPARATORS.index("RB-2")
        pass_rb2 += ok[k_rb2] and ok[k_rb2 + 1]
        pass_all += all(ok)
    return pass_rb2 / sims, pass_all / sims


def calibration(model, T, M, R, sims, rng):
    """Coverage of nominal 95% two-sided intervals for the procedure-level mu (RB-2 comparator model, mu = 0)."""
    cov_b = cov_t = 0
    for _ in range(sims):
        D, fams = simulate_D(model["RB-2"], 0.0, T, M, R, rng)
        r = analyse(D, fams, rng)
        lo, hi = np.quantile(r["boot"], [0.025, 0.975])
        cov_b += lo <= 0.0 <= hi
        q = S.t_quantile(0.975, r["re"]["df"])
        cov_t += abs(r["re"]["mu"]) <= q * r["re"]["se"]
    return cov_b / sims, cov_t / sims


def cmd_power(args) -> int:
    model, mpi = load_model()
    if mpi is None:
        raise SystemExit("MPI undefined (RB-2 validation return <= 0): the owner sets it (spec §12.5.2)")
    delta = 2.0 * mpi
    rng = np.random.default_rng(20261118)
    grid = [(T, M, R) for T in args.T for M in (30, 40, 50, 75, 100) for R in (1, 3)]
    rows, chosen, t0 = [], None, time.perf_counter()
    for T, M, R in grid:
        p_rb2, p_all = design_power(model, mpi, delta, T, M, R, args.sims, rng)
        cov_b, cov_t = calibration(model, T, M, R, args.sims, rng)
        row = {"T": T, "M_f": M, "R": R, "power_rb2_both_levels": p_rb2, "power_all_12": p_all,
               "coverage_bootstrap": cov_b, "coverage_random_effects": cov_t,
               "meets": p_rb2 >= 0.8 and p_all >= 0.8 and cov_b >= 0.93 and cov_t >= 0.93}
        rows.append(row)
        print(row, f"{time.perf_counter() - t0:.0f}s", flush=True)
        if row["meets"] and chosen is None:
            chosen = row
    cost = sorted((r for r in rows if r["meets"]), key=lambda r: (r["T"] * r["M_f"] * r["R"], r["T"]))
    out = {"format": "cdp-13a-m4-power-v1", "MPI": mpi, "Delta_plan": delta, "sims_per_point": args.sims,
           "bootstrap_reps_in_simulation": B_SIM, "grid": rows,
           "proxy_variance": {c: m["proxy"] for c, m in model.items() if "proxy" in m},
           "smallest_meeting_all": cost[0] if cost else None,
           "note": "comparators simulated independently; Holm is valid under dependence; T >= 10 and M_f >= 30 floors"}
    prev = json.loads((M4 / "power.json").read_text()) if (M4 / "power.json").exists() else {}
    prev.update({"power": out})
    (M4 / "power.json").write_text(json.dumps(prev, indent=1) + "\n")
    print("smallest:", out["smallest_meeting_all"])
    return 0


def cmd_robustness(args) -> int:
    model, mpi = load_model()
    prev = json.loads((M4 / "power.json").read_text())
    best = prev["power"]["smallest_meeting_all"] or {"T": 10, "R": 3}
    T, R, nim = best["T"], best["R"], mpi
    rng = np.random.default_rng(20261119)
    rows = []
    for M in (30, 50, 75, 100, 150, 200, 300):
        passes = 0
        for _ in range(args.sims):
            D, fams = simulate_D(model["RB-2"], 0.0, T, M, R, rng)
            boot = stats_np.crossed_bootstrap_rng(D, fams, B_SIM, rng)
            p_boot = (1 + np.sum(boot <= -nim)) / (B_SIM + 1)
            re = stats_np.random_effects(D, fams)
            p_re = 1.0 - S.t_cdf((re["mu"] + nim) / re["se"], re["df"]) if re["se"] > 0 else 1.0
            passes += max(p_boot, p_re) < ALPHA
        pc = passes / args.sims
        rows.append({"M_f_rob": M, "per_condition_power": pc, "p_all_K": pc ** K_ROBUST})
        print(rows[-1], flush=True)
        if rows[-1]["p_all_K"] >= 0.8:          # power rises with M, so the first passing size is the smallest
            break
    ok = [r for r in rows if r["p_all_K"] >= 0.8]
    prev["robustness"] = {"K": K_ROBUST, "NIM": nim, "T": T, "R": R, "grid": rows,
                          "variance_model": model["RB-2"].get("proxy", "RB-2"),
                          "smallest_M_f_rob": ok[0]["M_f_rob"] if ok else None,
                          "note": "true difference 0 at every condition; conditions treated as independent"}
    (M4 / "power.json").write_text(json.dumps(prev, indent=1) + "\n")
    print("M_f_rob:", prev["robustness"]["smallest_M_f_rob"])
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["power", "robustness"])
    ap.add_argument("--sims", type=int, default=300)
    ap.add_argument("--T", type=int, nargs="+", default=[10, 12, 15, 20, 25],
                    help="seed counts to try (at M4 the pilot seed variance is 0, so only the floor 10 is run)")
    args = ap.parse_args(argv)
    return {"power": cmd_power, "robustness": cmd_robustness}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
