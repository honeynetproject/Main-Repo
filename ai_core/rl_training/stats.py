"""Phase 13A reference statistics (spec §11.4, §12.5; D-167). Standard library only.

This module is the reference implementation of the planned analysis. The numpy version used by the M4 power
simulations (``scripts/phase13a/planning/``) must give identical results on identical inputs and resampling
indices; a test checks this.

* Student-t distribution (CDF and quantile), used for slope CIs and the random-effects model.
* OLS slope with a t-based CI (C-V plateau test).
* Paired percentile bootstrap of a mean difference (C-V comparisons).
* Crossed ("pigeonhole") bootstrap for the procedure-level estimand (§12.5.3). Each replicate draws T seed
  indices with replacement and, independently for each family, M_f scenario indices with replacement. It then
  takes the family-weighted mean over the full cross, keeping duplicates.
* Artifact-level bootstrap: scenarios are resampled within families for one seed.
* Crossed random-effects model D_ij = mu_f + a_i + b_j(f) + e_ij, fitted by method of moments. Seeds are crossed
  with every scenario, and scenarios are nested in families with fixed family means. The variance of the
  family-weighted mean uses Satterthwaite degrees of freedom.
* Holm step-down adjustment, and Bonferroni-level one-sided lower bounds.

``D`` is always a T x N list of rows (seeds x scenarios), with ``families`` giving each column's family.
Replicates are averaged before calling (spec §12.5.1).
"""
from __future__ import annotations

import math
import random
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

STATS_ID = "cdp-13a-stats-v1"


# ---- Student t -------------------------------------------------------------------------------------------

def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the regularized incomplete beta (Numerical Recipes, modified Lentz)."""
    tiny, qab, qap, qam = 1e-300, a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_cdf(t: float, df: float) -> float:
    if df <= 0:
        raise ValueError("df must be > 0")
    x = df / (df + t * t)
    tail = 0.5 * betainc(df / 2.0, 0.5, x)
    return 1.0 - tail if t >= 0 else tail


def t_quantile(p: float, df: float) -> float:
    if not 0.0 < p < 1.0:
        raise ValueError("p must be in (0, 1)")
    lo, hi = -1e6, 1e6
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-12:
            break
    return (lo + hi) / 2.0


# ---- regression and paired comparisons ---------------------------------------------------------------------

def slope_ci(xs: Sequence[float], ys: Sequence[float], level: float = 0.95) -> Dict[str, float]:
    """OLS slope of ys on xs with a two-sided t interval (df = n - 2)."""
    n = len(xs)
    if n < 3 or len(ys) != n:
        raise ValueError("slope_ci needs at least 3 paired points")
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        raise ValueError("xs must not be constant")
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    sse = sum((y - a - b * x) ** 2 for x, y in zip(xs, ys))
    se = math.sqrt(sse / (n - 2) / sxx)
    q = t_quantile(0.5 + level / 2.0, n - 2)
    return {"slope": b, "lo": b - q * se, "hi": b + q * se, "se": se, "df": n - 2}


def paired_bootstrap(diffs: Sequence[float], reps: int, seed: str, level: float = 0.95) -> Dict[str, float]:
    """Percentile bootstrap CI of the mean paired difference over sampling units."""
    n = len(diffs)
    if n == 0:
        raise ValueError("no differences")
    rng = random.Random(seed)
    means = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(reps))
    lo = means[int(math.floor((1 - level) / 2 * reps))]
    hi = means[min(reps - 1, int(math.ceil((1 + level) / 2 * reps)) - 1)]
    return {"mean": sum(diffs) / n, "lo": lo, "hi": hi, "reps": reps, "n": n}


# ---- design helpers ----------------------------------------------------------------------------------------

def family_columns(families: Sequence[str]) -> Dict[str, List[int]]:
    cols: Dict[str, List[int]] = {}
    for j, f in enumerate(families):
        cols.setdefault(f, []).append(j)
    return dict(sorted(cols.items()))


def family_weighted_mean(D: Sequence[Sequence[float]], families: Sequence[str],
                         seeds: Optional[Sequence[int]] = None, cols: Optional[Mapping[str, Sequence[int]]] = None
                         ) -> float:
    """(1/F) * sum over families of the mean over (seed, scenario) cells. ``seeds`` and ``cols`` may repeat
    indices (bootstrap draws); duplicates are kept."""
    fam = family_columns(families) if cols is None else cols
    rows = range(len(D)) if seeds is None else seeds
    total = 0.0
    for f, js in fam.items():
        s = 0.0
        for i in rows:
            r = D[i]
            for j in js:
                s += r[j]
        total += s / (len(rows) * len(js))
    return total / len(fam)


def crossed_draws(T: int, families: Sequence[str], reps: int, seed: str) -> List[Tuple[List[int], Dict[str, List[int]]]]:
    """Resampling indices for the crossed bootstrap: per replicate, T seed indices and per-family scenario
    columns, all drawn with replacement. Shared with the numpy implementation for the equivalence test."""
    rng = random.Random(seed)
    fam = family_columns(families)
    out = []
    for _ in range(reps):
        seeds = [rng.randrange(T) for _ in range(T)]
        cols = {f: [js[rng.randrange(len(js))] for _ in range(len(js))] for f, js in fam.items()}
        out.append((seeds, cols))
    return out


def crossed_bootstrap(D, families, reps: int, seed: str, draws=None) -> List[float]:
    draws = draws if draws is not None else crossed_draws(len(D), families, reps, seed)
    return [family_weighted_mean(D, families, seeds=s, cols=c) for s, c in draws]


def artifact_draws(families: Sequence[str], reps: int, seed: str) -> List[Dict[str, List[int]]]:
    rng = random.Random(seed)
    fam = family_columns(families)
    return [{f: [js[rng.randrange(len(js))] for _ in range(len(js))] for f, js in fam.items()} for _ in range(reps)]


def artifact_bootstrap(row: Sequence[float], families, reps: int, seed: str, draws=None) -> List[float]:
    draws = draws if draws is not None else artifact_draws(families, reps, seed)
    return [family_weighted_mean([row], families, cols=c) for c in draws]


def bootstrap_p_one_sided(replicates: Sequence[float]) -> float:
    """p = (1 + #{mu*_b <= 0}) / (B + 1) for H0: mu <= 0 (spec §12.5.2)."""
    return (1 + sum(1 for m in replicates if m <= 0.0)) / (len(replicates) + 1)


def lower_bound(replicates: Sequence[float], alpha: float) -> float:
    """One-sided percentile lower bound at level 1 - alpha."""
    v = sorted(replicates)
    return v[min(len(v) - 1, max(0, int(math.floor(alpha * len(v)))))]


# ---- crossed random-effects model ----------------------------------------------------------------------------

def random_effects(D: Sequence[Sequence[float]], families: Sequence[str]) -> Dict[str, float]:
    """Method-of-moments fit of D_ij = mu_f + a_i + b_j(f) + e_ij, and the one-sided test of H0: mu <= 0 for the
    family-weighted mean, with Satterthwaite degrees of freedom. Expected mean squares:
    E[MS_A] = s_e^2 + N s_a^2, E[MS_B] = s_e^2 + T s_b^2, E[MS_E] = s_e^2 (N scenarios, F families, T seeds).
    Var(mu_hat) = s_a^2/T + S_b s_b^2 + S_b s_e^2/T with S_b = sum_f w_f^2 / M_f, which gives
    Var_hat = MS_A/(N T) + S_b MS_B/T - MS_E/(N T). If that is not positive, the negative term is dropped
    (conservative), and the result says so."""
    T, N = len(D), len(families)
    fam = family_columns(families)
    F = len(fam)
    if T < 2 or any(len(js) < 2 for js in fam.values()):
        raise ValueError("random_effects needs at least 2 seeds and 2 scenarios per family")
    fmean = {f: sum(D[i][j] for i in range(T) for j in js) / (T * len(js)) for f, js in fam.items()}
    fam_of = {j: f for f, js in fam.items() for j in js}
    C = [[D[i][j] - fmean[fam_of[j]] for j in range(N)] for i in range(T)]
    seed_m = [sum(C[i]) / N for i in range(T)]
    scen_m = [sum(C[i][j] for i in range(T)) / T for j in range(N)]
    ms_a = N * sum(m * m for m in seed_m) / (T - 1)
    ms_b = T * sum(m * m for m in scen_m) / (N - F)
    sse = sum((C[i][j] - seed_m[i] - scen_m[j]) ** 2 for i in range(T) for j in range(N))
    df_a, df_b, df_e = T - 1, N - F, (T - 1) * (N - F)
    ms_e = sse / df_e
    w = 1.0 / F
    s_b_coef = sum(w * w / len(js) for js in fam.values())
    terms = [(1.0 / (N * T), ms_a, df_a), (s_b_coef / T, ms_b, df_b), (-1.0 / (N * T), ms_e, df_e)]
    var = sum(c * m for c, m, _ in terms)
    truncated = var <= 0
    if truncated:
        terms = terms[:2]
        var = sum(c * m for c, m, _ in terms)
    df = var * var / sum((c * m) ** 2 / d for c, m, d in terms) if var > 0 else float("nan")
    mu = sum(fmean.values()) / F
    se = math.sqrt(var) if var > 0 else float("nan")
    tstat = mu / se if var > 0 else float("nan")
    p = 1.0 - t_cdf(tstat, df) if var > 0 else float("nan")
    return {"mu": mu, "se": se, "df": df, "t": tstat, "p_one_sided": p, "ms_a": ms_a, "ms_b": ms_b, "ms_e": ms_e,
            "var_seed": max(0.0, (ms_a - ms_e) / N), "var_scenario": max(0.0, (ms_b - ms_e) / T),
            "var_residual": ms_e, "variance_truncated": truncated, "T": T, "N": N, "F": F}


# ---- multiplicity -------------------------------------------------------------------------------------------

def holm(pvalues: Mapping[str, float]) -> Dict[str, float]:
    items = sorted(pvalues.items(), key=lambda kv: (kv[1], kv[0]))
    m, out, running = len(items), {}, 0.0
    for i, (k, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        out[k] = running
    return out
