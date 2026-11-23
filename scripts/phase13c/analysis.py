#!/usr/bin/env python3
"""Phase 13C analysis helpers (D-315): paired statistics, per-family summaries, collapse and reward-component
descriptors over simulator or lab episode records. Standard library only; deterministic (seeded bootstrap).

Every number these helpers produce carries the label of its input: [SIM] for simulator episodes, [LAB] for runner
episodes. Nothing here decides a verdict; the criteria live in the acceptance plan and in ``train.py``.
"""
from __future__ import annotations

import math
import random
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Sequence

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ai_core.adaptive.reward_analysis import collapse, component_shares  # noqa: E402,F401  (re-exported)

BOOTSTRAP = 10_000


def mean(xs: Sequence[float]) -> float:
    return math.fsum(xs) / len(xs) if xs else float("nan")


def describe(xs: Sequence[float]) -> dict:
    if not xs:
        return {"n": 0}
    sd = statistics.stdev(xs) if len(xs) > 1 else 0.0
    return {"n": len(xs), "mean": mean(xs), "sd": sd, "sem": sd / math.sqrt(len(xs)), "min": min(xs),
            "max": max(xs)}


def paired_bootstrap(a: Sequence[float], b: Sequence[float], *, seed: str = "cdp-13c", reps: int = BOOTSTRAP,
                     level: float = 0.95) -> dict:
    """Mean of a - b over paired items, a two-sided percentile CI at ``level`` and the one-sided lower bound at
    ``level`` (the bootstrap resamples items, keeping each pair together)."""
    if len(a) != len(b) or not a:
        raise ValueError("paired samples must have the same, non-zero length")
    d = [x - y for x, y in zip(a, b)]
    rng = random.Random(f"{seed}|bootstrap")
    n = len(d)
    means = sorted(math.fsum(d[rng.randrange(n)] for _ in range(n)) / n for _ in range(reps))
    lo2, hi2 = means[int((1 - level) / 2 * reps)], means[int((1 + level) / 2 * reps) - 1]
    lo1 = means[int((1 - level) * reps)]
    return {"n": n, "mean_diff": mean(d), "ci": [lo2, hi2], "level": level, "one_sided_lower": lo1,
            "share_positive": sum(x > 0 for x in d) / n, "share_zero": sum(x == 0 for x in d) / n}


def by_family(records: Iterable[Mapping], value: str = "return") -> Dict[str, dict]:
    out = defaultdict(list)
    for r in records:
        out[r["family"]].append(r[value])
    return {f: describe(v) for f, v in sorted(out.items())}


def decisions_of(records: Iterable[Mapping]) -> List[dict]:
    return [d for r in records for d in r["decisions"]]


def updates_of(records: Iterable[Mapping]) -> List[dict]:
    return [u for r in records for u in r["updates"]]


def unforced_collapse(records: Iterable[Mapping]) -> dict:
    """Collapse descriptors (D-127/D-268) over all decisions, and over the decisions where P(s) had a choice."""
    ds = decisions_of(records)
    free = [d for d in ds if len(d["permitted"]) >= 2]
    return {"all": collapse(ds)["overall"], "unforced": collapse(free)["overall"] if free else None,
            "forced_noop_share": (len(ds) - len(free)) / len(ds) if ds else 0.0,
            "permitted_size": dict(sorted(Counter(len(d["permitted"]) for d in ds).items()))}


def family_component_shares(records: Iterable[Mapping]) -> Dict[str, dict]:
    out = defaultdict(list)
    for r in records:
        out[r["family"]].extend(r["updates"])
    return {f: component_shares(u) if u else {} for f, u in sorted(out.items())}


def component_totals(records: Iterable[Mapping]) -> Dict[str, float]:
    tot = defaultdict(float)
    for u in updates_of(records):
        for k, v in u["reward_components"].items():
            tot[k] += v
    return dict(sorted(tot.items()))


def paired_by_item(a: Sequence[Mapping], b: Sequence[Mapping], value: str = "return") -> tuple:
    """Align two episode lists by (family, seed, split) and return the paired value lists."""
    kb = {(r["family"], r["seed"], r["split"]): r[value] for r in b}
    pairs = [(r[value], kb[(r["family"], r["seed"], r["split"])]) for r in a
             if (r["family"], r["seed"], r["split"]) in kb]
    return [x for x, _ in pairs], [y for _, y in pairs]


def compare(a: Sequence[Mapping], b: Sequence[Mapping], *, seed: str, families: Sequence[str] = ()) -> dict:
    """Paired comparison of two policies' episodes on the same items, overall and per family."""
    out = {"overall": paired_bootstrap(*paired_by_item(a, b), seed=seed)}
    for f in families:
        xa = [r for r in a if r["family"] == f]
        xb = [r for r in b if r["family"] == f]
        if xa:
            out[f] = paired_bootstrap(*paired_by_item(xa, xb), seed=f"{seed}|{f}")
    return out
