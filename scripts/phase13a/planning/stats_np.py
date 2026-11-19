"""numpy mirror of ``ai_core/rl_training/stats.py`` for the M4 planning simulations (D-167; `.venv-ml` only).

Same estimands and procedures. Given the same resampling indices (``stats.crossed_draws`` and
``stats.artifact_draws``), the results equal the reference implementation to floating-point rounding; a test checks
this. The simulations draw their own indices with numpy's Generator, for speed.
"""
from __future__ import annotations

import numpy as np


def family_index(families):
    fams = sorted(set(families))
    return fams, {f: np.array([j for j, x in enumerate(families) if x == f]) for f in fams}


def family_weighted_mean(D, families):
    D = np.asarray(D, dtype=float)
    fams, idx = family_index(families)
    return float(np.mean([D[:, idx[f]].mean() for f in fams]))


def _counts(draws, size):
    """B x size count matrix from B rows of drawn indices."""
    draws = np.asarray(draws)
    B = draws.shape[0]
    out = np.zeros((B, size))
    np.add.at(out, (np.repeat(np.arange(B), draws.shape[1]), draws.ravel()), 1.0)
    return out


def crossed_bootstrap_counts(D, families, seed_counts, col_counts):
    """mu*_b = (1/F) sum_f (seed_counts_b . D_f . col_counts_{b,f}) / (T M_f); col_counts maps family -> B x M_f."""
    D = np.asarray(D, dtype=float)
    T = D.shape[0]
    fams, idx = family_index(families)
    acc = np.zeros(seed_counts.shape[0])
    for f in fams:
        Df = D[:, idx[f]]
        acc += np.einsum("bi,ij,bj->b", seed_counts, Df, col_counts[f]) / (T * Df.shape[1])
    return acc / len(fams)


def crossed_bootstrap_from_draws(D, families, draws):
    """Reference-compatible: ``draws`` from ``stats.crossed_draws`` (global column indices per family)."""
    D = np.asarray(D, dtype=float)
    fams, idx = family_index(families)
    seed_counts = _counts([s for s, _ in draws], D.shape[0])
    col_counts = {}
    for f in fams:
        pos = {int(j): k for k, j in enumerate(idx[f])}
        col_counts[f] = _counts([[pos[j] for j in c[f]] for _, c in draws], len(idx[f]))
    return crossed_bootstrap_counts(D, families, seed_counts, col_counts)


def crossed_bootstrap_rng(D, families, reps, rng):
    D = np.asarray(D, dtype=float)
    T = D.shape[0]
    fams, idx = family_index(families)
    seed_counts = rng.multinomial(T, np.full(T, 1.0 / T), size=reps).astype(float)
    col_counts = {f: rng.multinomial(len(idx[f]), np.full(len(idx[f]), 1.0 / len(idx[f])), size=reps).astype(float)
                  for f in fams}
    return crossed_bootstrap_counts(D, families, seed_counts, col_counts)


def artifact_bootstrap_rng(row, families, reps, rng):
    row = np.asarray(row, dtype=float)
    fams, idx = family_index(families)
    acc = np.zeros(reps)
    for f in fams:
        v = row[idx[f]]
        c = rng.multinomial(len(v), np.full(len(v), 1.0 / len(v)), size=reps)
        acc += (c @ v) / len(v)
    return acc / len(fams)


def random_effects(D, families):
    """Same method-of-moments fit and Satterthwaite df as ``stats.random_effects`` (without the t p-value; the
    caller uses scipy-free t via the reference module when needed)."""
    D = np.asarray(D, dtype=float)
    T, N = D.shape
    fams, idx = family_index(families)
    F = len(fams)
    C = D.copy()
    fmean = {}
    for f in fams:
        fmean[f] = D[:, idx[f]].mean()
        C[:, idx[f]] -= fmean[f]
    seed_m, scen_m = C.mean(axis=1), C.mean(axis=0)
    ms_a = N * (seed_m ** 2).sum() / (T - 1)
    ms_b = T * (scen_m ** 2).sum() / (N - F)
    df_a, df_b, df_e = T - 1, N - F, (T - 1) * (N - F)
    ms_e = ((C - seed_m[:, None] - scen_m[None, :]) ** 2).sum() / df_e
    s_b = sum((1.0 / F) ** 2 / len(idx[f]) for f in fams)
    terms = [(1.0 / (N * T), ms_a, df_a), (s_b / T, ms_b, df_b), (-1.0 / (N * T), ms_e, df_e)]
    var = sum(c * m for c, m, _ in terms)
    truncated = var <= 0
    if truncated:
        terms = terms[:2]
        var = sum(c * m for c, m, _ in terms)
    df = var * var / sum((c * m) ** 2 / d for c, m, d in terms)
    return {"mu": float(np.mean(list(fmean.values()))), "se": float(np.sqrt(var)), "df": float(df),
            "ms_a": float(ms_a), "ms_b": float(ms_b), "ms_e": float(ms_e), "variance_truncated": bool(truncated)}


def holm(p):
    p = np.asarray(p, dtype=float)
    order = np.argsort(p, kind="stable")
    m = len(p)
    adj = np.empty(m)
    running = 0.0
    for k, i in enumerate(order):
        running = max(running, min(1.0, (m - k) * p[i]))
        adj[i] = running
    return adj
