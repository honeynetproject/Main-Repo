"""Phase 13B headroom gate GH (specification §6; D-210). Validation data only; no training, no test set.

    python3 scripts/phase13b/headroom.py      # builds the rules cache if missing, then evaluates every candidate

**Candidates.** C0 (the `cdp-reward-v1` control) and the 12 `cdp-reward-v2` sets (`config.REWARD_V2_CONFIGS`), all
under the shield `cdp-shield-v1`. Every candidate uses the primary configuration: R+, the default point,
`every_snapshot` and `rules` classification.

**Steps:**
1. Reachable SAFE states come from a uniform random shielded policy, as 13A M4 computed them.
2. Every deterministic policy over the reachable SAFE states is enumerated, with the shield in RISKY states and
   `cdp-fallback-v1` elsewhere. RB-2 is one of them.
3. Each policy is evaluated on 100 `cdp-13b-val-v1` instances per training family, with 3 evaluation seeds
   (replicate-averaged per instance).
4. The best policy is **selected** on instances j < 50 and its advantage over RB-2 **estimated** on j >= 50.
5. Pass rule (D-210, Q7), all of which must hold:
   - estimate >= Δ_GH = 2 × MPI_13B, with MPI_13B = 5% of RB-2's family-weighted validation return under the
     candidate's reward;
   - one-sided 95% bootstrap lower bound > MPI_13B;
   - at least one engagement outcome better than RB-2's;
   - EAR = 0.

**Diagnostics:** OR-P, shielded, on its C0 terms; and OR-S, a search over the free (SAFE-state) decisions of 25
instances per family, exact up to 6 free decisions.

Writes `docs/phases/evidence/phase13b_gh.json`. Simulation results under declared assumptions only.
"""
from __future__ import annotations

import itertools
import json
import random
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/phase13a"))
import data_boundary_plugin  # noqa: E402,F401  - installs the D-150 open() guard for this process

from ai_core.rl_training.policies import Policy  # noqa: E402
from ai_core.rl_training.risk_metrics import is_risky  # noqa: E402

OUT = ROOT / "reports/phase13b/gh"
EVIDENCE = ROOT / "docs/phases/evidence/phase13b_gh.json"
PER_FAMILY, SELECT_BELOW, SEEDS = 100, 50, (4701, 4702, 4703)
ORS_PER_FAMILY, ORS_MAX_DEPTH = 25, 6
ACTIONS = (0, 1, 2, 8)
B_BOOT, BOOT_SEED = 10_000, "cdp-13b-gh"
METRICS = ("return", "final_dwell_s", "commands_seen", "command_types_seen", "labels_seen", "ear_n", "risky")


class Shielded(Policy):
    """A deterministic policy over SAFE states; SAFE_BASELINE in every RISKY state (cdp-shield-v1)."""

    def __init__(self, mapping: dict, policy_id: str = "S"):
        self.mapping, self.id, self.unmapped = dict(mapping), policy_id, set()

    def decide(self, state_id, step, episode_index, run=None):
        if is_risky(state_id):
            return 1
        if state_id not in self.mapping:
            self.unmapped.add(state_id)                 # a SAFE state outside the enumerated set (reported)
        return self.mapping.get(state_id, 0)            # SAFE fallback: No-op


class RandomShielded(Policy):
    id = "RND"

    def __init__(self):
        self.seen = set()

    def decide(self, state_id, step, episode_index, run=None):
        self.seen.add(state_id)
        return 1 if is_risky(state_id) else random.Random(f"gh:{episode_index}:{step}").choice(ACTIONS)


class Prefix(Policy):
    """OR-S helper: plays ``prefix`` at the SAFE decisions in order, then ``default``; counts SAFE decisions."""

    def __init__(self, prefix, default: int):
        self.prefix, self.default, self.free = list(prefix), default, 0

    def decide(self, state_id, step, episode_index, run=None):
        if is_risky(state_id):
            return 1
        a = self.prefix[self.free] if self.free < len(self.prefix) else self.default
        self.free += 1
        return a


def enumerate_policies(safe_states) -> list:
    return [dict(zip(safe_states, combo)) for combo in itertools.product(ACTIONS, repeat=len(safe_states))]


def search(run_with, max_depth: int = ORS_MAX_DEPTH):
    """Best return over every assignment of the free decisions (exact up to ``max_depth``). ``run_with(prefix)``
    returns (return, number of free decisions met). Returns (best return, best prefix, exact?)."""
    best, best_prefix, exact = None, None, True
    stack = [()]
    while stack:
        prefix = stack.pop()
        ret, free = run_with(prefix)
        if best is None or ret > best:
            best, best_prefix = ret, prefix
        if len(prefix) < free:
            if len(prefix) >= max_depth:
                exact = False
                continue
            stack.extend(prefix + (a,) for a in ACTIONS)
    return best, best_prefix, exact


# ---- environment -----------------------------------------------------------------------------------------------

_G: dict = {}


def _setup():
    if _G:
        return _G
    from ai_core.rl_training import splits
    from ai_core.rl_training.classification import ClassificationSource, RouterCache
    from ai_core.rl_training.config import resolve_config
    insts = splits.materialize("val13b", splits.PROPOSED_TRAINING_FAMILIES, PER_FAMILY)
    sup = resolve_config({"schema": "cdp-train-config-v1", "seeds": {"master_seed": 1}, "budget": {"hard_cap_episodes": 1},
                          "support_model": {"id": "cdp-support-v1"}})["support_model"]
    _G.update(instances=insts, support_rates=(sup["expire_rate"], sup["fail_rate"]),
              source=ClassificationSource("router-cache", "every_snapshot", cache=RouterCache(OUT / "rules.sqlite")))
    return _G


def _env(seed: int, insts=None):
    from ai_core.rl_training.e1 import E1Environment
    from ai_core.rl_training.support import SupportModel
    g = _setup()
    env = E1Environment(master_seed=seed, run_id="gh", max_steps=50, regime="R+", point={}, apply_delay=0,
                        instances=insts or g["instances"], classification=g["source"])
    return env, SupportModel(expire_rate=g["support_rates"][0], fail_rate=g["support_rates"][1], master_seed=seed)


def _per_instance(policy, reward_name: str) -> dict:
    """Replicate-averaged metrics per instance, plus the states visited and mean components per half."""
    from ai_core.rl_training import evaluator
    from ai_core.rl_training.config import REWARD_CONFIGS
    g = _setup()
    n = len(g["instances"])
    acc = {m: [0.0] * n for m in METRICS}
    comps = {}
    for seed in SEEDS:
        env, sup = _env(seed)
        for i in range(n):
            e = evaluator.run_episode(env, i, policy, sup, REWARD_CONFIGS[reward_name])
            r = e["risk"]
            vals = {"return": e["return"], "final_dwell_s": e["final_dwell_s"], "commands_seen": e["commands_seen"],
                    "command_types_seen": e["command_types_seen"], "labels_seen": e["labels_seen"],
                    "ear_n": round((r["ear"] or 0.0) * r["risky_decisions"]), "risky": r["risky_decisions"]}
            for m in METRICS:
                acc[m][i] += vals[m] / len(SEEDS)
            half = "select" if _j(i) < SELECT_BELOW else "estimate"
            for k, v in e["components"].items():
                comps.setdefault(half, {}).setdefault(k, 0.0)
                comps[half][k] += v
    for half, c in comps.items():
        cnt = sum(1 for i in range(n) if (_j(i) < SELECT_BELOW) == (half == "select")) * len(SEEDS)
        comps[half] = {k: v / cnt for k, v in c.items()}
    return {"metrics": acc, "components": comps, "unmapped_safe_states": sorted(getattr(policy, "unmapped", ()))}


def _j(i: int) -> int:
    return i % PER_FAMILY                       # materialize orders by family, then j


def _job(job):
    reward_name, idx, mapping = job
    pol = Shielded({int(k): v for k, v in mapping.items()}, f"P{idx}") if mapping is not None else None
    if pol is None:                             # OR-P, shielded
        from ai_core.rl_training.policies import ProfileOracle

        class _ORP(ProfileOracle):
            def decide(self, state_id, step, episode_index, run=None):
                return 1 if is_risky(state_id) else super().decide(state_id, step, episode_index, run)
        pol = _ORP()
    return reward_name, idx, _per_instance(pol, reward_name)


def _reachable_safe_states() -> list:
    from ai_core.rl_training import evaluator
    from ai_core.rl_training.config import REWARD_CONFIGS
    g, rec = _setup(), RandomShielded()
    for seed in SEEDS:
        env, sup = _env(seed)
        for i in range(len(g["instances"])):
            evaluator.run_episode(env, i, rec, sup, REWARD_CONFIGS["C0"])
    return sorted(s for s in rec.seen if not is_risky(s)), sorted(rec.seen)


def _ors_job(job):
    """OR-S for one (candidate, instance) with the first evaluation seed."""
    from ai_core.rl_training import evaluator
    from ai_core.rl_training.config import REWARD_CONFIGS
    reward_name, i = job
    env, sup = _env(SEEDS[0])

    def run_with(prefix):
        pol = Prefix(prefix, default=2)                                   # RB-2's SAFE RECON choice
        e = evaluator.run_episode(env, i, pol, sup, REWARD_CONFIGS[reward_name])
        return e["return"], pol.free
    best, prefix, exact = search(run_with)
    rb2, _ = run_with(())
    return reward_name, i, best, rb2, exact


# ---- analysis --------------------------------------------------------------------------------------------------

def _fwm(values, idx, fams) -> float:
    by = {}
    for i in idx:
        by.setdefault(fams[i], []).append(values[i])
    return sum(sum(v) / len(v) for v in by.values()) / len(by)


def _lower_bound(diffs, idx, fams) -> float:
    from ai_core.rl_training import stats
    row = [diffs[i] for i in idx]
    f = [fams[i] for i in idx]
    return stats.lower_bound(stats.artifact_bootstrap(row, f, B_BOOT, BOOT_SEED), 0.05)


def analyse_candidate(res: dict, rb2_idx: int, fams, n: int) -> dict:
    sel = [i for i in range(n) if _j(i) < SELECT_BELOW]
    est = [i for i in range(n) if _j(i) >= SELECT_BELOW]
    pols = {k: v for k, v in res.items() if k >= 0}
    best = max(sorted(pols), key=lambda k: _fwm(pols[k]["metrics"]["return"], sel, fams))
    b, r = pols[best]["metrics"], pols[rb2_idx]["metrics"]
    rb2_mean = _fwm(r["return"], range(n), fams)
    mpi = 0.05 * rb2_mean
    diffs = [b["return"][i] - r["return"][i] for i in range(n)]
    estimate, lower = _fwm(diffs, est, fams), _lower_bound(diffs, est, fams)
    eng = {m: _fwm(b[m], est, fams) - _fwm(r[m], est, fams)
           for m in ("final_dwell_s", "commands_seen", "command_types_seen", "labels_seen")}
    ear = sum(b["ear_n"][i] for i in est) / max(1, sum(b["risky"][i] for i in est))
    out = {"rb2_mean_return": rb2_mean, "mpi_13b": mpi, "delta_gh": 2 * mpi, "best_policy_index": best,
           "best_is_rb2": best == rb2_idx, "best_selection_mean": _fwm(b["return"], sel, fams),
           "rb2_selection_mean": _fwm(r["return"], sel, fams), "estimate": estimate, "lower_bound_95": lower,
           "engagement_differences": eng, "ear_best": ear,
           "component_differences_estimation_half": {k: pols[best]["components"]["estimate"].get(k, 0.0)
                                                     - pols[rb2_idx]["components"]["estimate"].get(k, 0.0)
                                                     for k in pols[best]["components"]["estimate"]},
           "selection_means": {str(k): _fwm(v["metrics"]["return"], sel, fams) for k, v in sorted(pols.items())}}
    if -1 in res:
        out["or_p_minus_rb2"] = _fwm(res[-1]["metrics"]["return"], range(n), fams) - rb2_mean
    out["passes"] = (estimate >= 2 * mpi and lower > mpi and any(v > 0 for v in eng.values()) and ear == 0.0)
    return out


def main() -> int:
    from ai_core.rl_training.config import REWARD_CONFIGS, REWARD_V2_CONFIGS, reward_config_sha256
    from run_phase13a import _sub, git_info
    t0 = time.perf_counter()
    OUT.mkdir(parents=True, exist_ok=True)
    cache = OUT / "rules.sqlite"
    builder = "scripts/phase13a/build_router_cache.py"
    if not cache.exists():
        (OUT / "spec.json").write_text(json.dumps({"val13b_per_family": PER_FAMILY, "cadences": ["every_snapshot"],
                                                   "points": [{"regime": "R+", "point": {}}]}))
        b = _sub(".venv", builder, "cache", str(OUT / "spec.json"), str(cache), "--variant", "rules")
        if b.get("exit"):
            raise SystemExit(f"cache build failed: {b}")
    val = _sub(".venv-ml", builder, "validate", str(cache))
    if not val.get("ok"):
        raise SystemExit(f"cache invalid: {val}")
    safe, reachable = _reachable_safe_states()
    if len(safe) > 6:
        raise SystemExit(f"{len(safe)} reachable SAFE states: 4^{len(safe)} policies exceed the plan; owner decision")
    policies = enumerate_policies(safe)
    from ai_core.rl_training.policies import Myopic
    rb2_map = {s: Myopic().decide(s, 0, 0) for s in safe}
    rb2_idx = policies.index(rb2_map)
    candidates = ["C0", *REWARD_V2_CONFIGS]
    jobs = [(c, k, {str(s): a for s, a in p.items()}) for c in candidates for k, p in enumerate(policies)]
    jobs += [(c, -1, None) for c in candidates]                         # OR-P
    results = {c: {} for c in candidates}
    with ProcessPoolExecutor(max_workers=4) as pool:
        for c, k, res in pool.map(_job, jobs, chunksize=4):
            results[c][k] = res
        g = _setup()
        n, fams = len(g["instances"]), [i.family for i in g["instances"]]
        ors_idx = [i for i in range(n) if SELECT_BELOW <= _j(i) < SELECT_BELOW + ORS_PER_FAMILY]
        ors = {}
        for c, i, best, rb2, exact in pool.map(_ors_job, [(c, i) for c in candidates for i in ors_idx], chunksize=8):
            ors.setdefault(c, []).append((i, best, rb2, exact))
    per = {}
    for c in candidates:
        a = analyse_candidate(results[c], rb2_idx, fams, n)
        rows = ors[c]
        a["or_s"] = {"instances": len(rows), "mean_best_minus_rb2": sum(b - r for _, b, r, _ in rows) / len(rows),
                     "exact_share": sum(e for *_, e in rows) / len(rows)}
        per[c] = {"reward_version": "cdp-reward-v1" if c == "C0" else "cdp-reward-v2",
                  "config_sha256": reward_config_sha256(c), **a}
    data = {"phase": "13B", "gate": "GH", "decisions": ["D-209", "D-210"], "git": git_info(),
            "note": "Validation data only (cdp-13b-val-v1); no training, no test set. Simulation results under "
                    "declared assumptions, never evidence of real-world deception effectiveness.",
            "configuration": {"regime": "R+", "point": "default", "cadence": "every_snapshot", "classification":
                              "rules", "shield": "cdp-shield-v1", "per_family": PER_FAMILY, "seeds": list(SEEDS),
                              "select_j_below": SELECT_BELOW, "bootstrap": B_BOOT, "or_s_per_family": ORS_PER_FAMILY,
                              "or_s_max_depth": ORS_MAX_DEPTH, "cache_sha256": val.get("cache_sha256")},
            "reachable_states": reachable, "reachable_safe_states": safe,
            "policies": [{str(s): a for s, a in p.items()} for p in policies], "rb2_policy_index": rb2_idx,
            "candidates": per, "passing": [c for c in candidates if per[c]["passes"]],
            "unmapped_safe_states": sorted({s for c in candidates for k, r in results[c].items() if k >= 0
                                            for s in r["unmapped_safe_states"]}),
            "runtime_s": round(time.perf_counter() - t0, 1)}
    EVIDENCE.write_text(json.dumps(data, indent=2) + "\n")
    print(json.dumps({c: {k: per[c][k] for k in ("estimate", "lower_bound_95", "delta_gh", "passes")}
                      for c in candidates}, indent=1))
    print("passing:", data["passing"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
