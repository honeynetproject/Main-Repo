"""Phase 13A (AC-3, spec §17.1): action-conditioned next-snapshot differences in E1.

For each pre-registered tuple (family f, context c, actions a1, a2, regime) a controlled intervention
experiment, separate from training: n scenario instances from the validation generator; each runs to context
c under the reference policy (No-op), then takes a1 in one arm and a2 in the other with common random numbers
for every other stream; the next-snapshot descriptor X is recorded. The scenario instance is the sampling unit.

* Descriptor X (owner decision D-158): (next state ID, or ``session_closed`` when the next snapshot closes the
  session -- a persona abort, the script end or a D-135 limit -- or the terminal reason when the episode ends;
  commands added binned {0, 1, 2, >=3}; reaction branch = the sorted IDs of the rules that fired, or ``none``).
  Categories with an expected count under 5 per arm are pooled (the pooling rule is still a G3 decision).
* Context and sampling (D-157): the decision just before the first step (index >= 1) with the persona's fetch
  command or a template command; instances are drawn in index order until n reach it (at most 2n), skips counted.
  Instance source (D-156): S_val for validation families, the dedicated domain for held-out families.
* Statistic TV = 1/2 sum |p1(x) - p2(x)|; paired permutation test (arm labels swapped within instances),
  bias-corrected TV_bc = TV - mean(TV under the permutation null), paired bootstrap CI over instances,
  Holm-Bonferroni across tuples. A tuple passes if Holm-adjusted p < alpha, TV_bc >= tv_min and the CI lower
  bound is > 0. A5 (D-202): every tuple is also tested on X without its branch, in the same Holm family (D-206),
  and each family needs a composite pass and a no-branch pass. Exact-identity controls must give TV = 0 exactly. Statistical calibration controls (same action
  in both arms, independent random numbers) must reject no more often than the binomial bound.

Thresholds and sample sizes are *proposed* (TV 0.1, TV_plan 0.2, n_min 400, 10,000 permutations, K_nc 20) and
fixed at pre-registration (G3); n per tuple comes from the M4 power simulation.

**Diagnostics (reported, never part of the pass criterion; inputs to G3 decisions):**
* per-component TV and TV_bc of X (state, commands-added bin, branch, state and bin together, closing, and X
  without its branch component), showing which component carries a difference;
* the share of next snapshots in each arm that are closing snapshots (a persona abort, the script end or a D-135
  limit), which X does not show as such;
* the same test under the literal reading ``X_literal`` (next state ID even when the next snapshot closes the
  session), which was the M3 descriptor and is kept for continuity.
Diagnostics use ``component_permutations`` (default 2,000).
"""
from __future__ import annotations

import math
import random
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .splits import DOMAIN_AC3_HELDOUT
from .stepping import EpisodeRun

PROPOSED = {"alpha": 0.05, "tv_min": 0.1, "tv_plan": 0.2, "n_min": 400, "permutations": 10000, "bootstrap": 2000,
            "k_nc": 20, "alpha_nc": 0.05}
COMPONENT_PERMUTATIONS = 2000            # diagnostics only
COMPONENTS = {"state": lambda x, c: (x[0],), "commands_added": lambda x, c: (x[1],), "branch": lambda x, c: (x[2],),
              "state_and_commands_added": lambda x, c: (x[0], x[1]), "closing": lambda x, c: (c,),
              # X of D-158 without its branch component (G3-04): what the observable part alone shows
              "x_without_branch": lambda x, c: ("session_closed" if c else x[0], x[1])}


def with_closing(x: Tuple, closing: bool) -> Tuple:
    """Apply the closing reading (D-158) to a literal descriptor: a closing next snapshot shows as ``session_closed``."""
    return (("session_closed",) + tuple(x[1:])) if closing else x


def descriptor(step_result, closing: bool) -> Tuple:
    """X for one decision (D-158). ``closing``: the next snapshot closes the session."""
    return with_closing(literal_descriptor(step_result), closing)


def literal_descriptor(step_result) -> Tuple:
    """X_literal (the M3 reading, a diagnostic): (next state ID or terminal reason, commands added binned, branch)."""
    adv = step_result.advance
    target = adv.reason if adv.terminal else adv.next.build.state_id
    added = 0 if adv.next is None else max(0, adv.next.facts.command_count - step_result.current.facts.command_count)
    return (target, min(added, 3), "+".join(sorted(step_result.fired_rules or ())) or "none")


def tv(xs: Sequence, ys: Sequence) -> float:
    cx, cy = Counter(xs), Counter(ys)
    nx, ny = len(xs), len(ys)
    return 0.5 * sum(abs(cx[k] / nx - cy[k] / ny) for k in set(cx) | set(cy))


def pool(pairs: Sequence[Tuple], min_expected: float = 5.0) -> List[Tuple]:
    """Pre-registered pooling (proposal, fixed at G3): a category whose combined count over both arms is below
    2 * min_expected first loses its state component (replaced by 'pooled'), then its commands-added bin; the
    reaction branch is never pooled away, so an action-dependent reaction stays visible. Anything still rare
    after that is merged into one 'pooled' category."""
    current = [(a, b) for a, b in pairs]

    def coarsen(x, level):
        if level == 0 or x == ("pooled",):
            return x
        if level == 1:
            return ("pooled",) + tuple(x[1:])
        if level == 2:
            return ("pooled", "pooled") + tuple(x[2:])
        return ("pooled",)
    for level in (1, 2, 3):
        counts = Counter([a for a, _ in current] + [b for _, b in current])
        rare = {k for k, v in counts.items() if v < 2 * min_expected}
        if not rare:
            break
        current = [(coarsen(a, level) if a in rare else a, coarsen(b, level) if b in rare else b) for a, b in current]
    return current


def permutation_test(pairs: Sequence[Tuple], permutations: int, seed: str) -> Dict:
    xs, ys = [a for a, _ in pairs], [b for _, b in pairs]
    observed = tv(xs, ys)
    rng = random.Random(seed)
    null, ge = [], 0
    for _ in range(permutations):
        px, py = [], []
        for a, b in pairs:
            if rng.random() < 0.5:
                a, b = b, a
            px.append(a)
            py.append(b)
        t = tv(px, py)
        null.append(t)
        ge += t >= observed - 1e-12
    null_mean = sum(null) / len(null)
    return {"tv": observed, "null_mean": null_mean, "tv_bc": observed - null_mean,
            "p": (1 + ge) / (permutations + 1)}


def bootstrap_ci(pairs: Sequence[Tuple], null_mean: float, reps: int, seed: str, level: float = 0.95) -> Tuple:
    rng = random.Random(seed)
    n = len(pairs)
    vals = sorted(tv([pairs[i][0] for i in idx], [pairs[i][1] for i in idx]) - null_mean
                  for idx in ([rng.randrange(n) for _ in range(n)] for _ in range(reps)))
    lo = vals[int(math.floor((1 - level) / 2 * reps))]
    hi = vals[min(reps - 1, int(math.ceil((1 + level) / 2 * reps)) - 1)]
    return lo, hi


def nested_bootstrap_ci(pairs: Sequence[Tuple], reps: int, permutations: int, seed: str,
                        level: float = 0.95) -> Tuple:
    """G3-07 option B (reported only): the null mean is re-estimated by permutation inside every resample."""
    rng = random.Random(seed)
    n = len(pairs)
    vals = sorted(permutation_test([pairs[rng.randrange(n)] for _ in range(n)], permutations, f"{seed}:{r}")["tv_bc"]
                  for r in range(reps))
    return vals[int(math.floor((1 - level) / 2 * reps))], vals[min(reps - 1, int(math.ceil((1 + level) / 2 * reps)) - 1)]


def holm(pvalues: Mapping[str, float]) -> Dict[str, float]:
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m, out, running = len(items), {}, 0.0
    for i, (k, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        out[k] = running
    return out


def binomial_upper(k: int, p: float, q: float = 0.95) -> int:
    """Smallest r with P(X <= r) >= q for X ~ Binomial(k, p)."""
    cum = 0.0
    for r in range(k + 1):
        cum += math.comb(k, r) * p ** r * (1 - p) ** (k - r)
        if cum >= q:
            return r
    return k


@dataclass(frozen=True)
class Tuple3:
    id: str
    family: str
    regime: str
    a1: int
    a2: int
    context: str                 # "before_fetch" | "before_first_template"


def context_step(instance, context: str) -> Optional[int]:
    """The decision step c of a pre-registered context: the decision taken just before the first step (index >= 1)
    that contains the persona's fetch command (droppers) or a template command (humans)."""
    from .mechanical import TEMPLATE_NAMES, command_name, segments
    prev = ()
    for i, st in enumerate(instance.scenario.steps):
        added = tuple(st.commands or ())[len(prev):]
        prev = tuple(st.commands or ())
        if i == 0:
            continue
        for c in added:
            segs = segments(c)
            name = command_name(segs[0]) if segs else ""
            if context == "before_fetch" and instance.branches.get("payload") and instance.branches["payload"] in c \
                    and name in ("wget", "curl", "tftp", "ftpget"):
                return i - 1
            if context == "before_first_template" and name in TEMPLATE_NAMES:
                return i - 1
    return None


def paired_observations(make_env: Callable, instances: Sequence, tup: Tuple3, support, cfg,
                        independent: bool = False, limit: Optional[int] = None) -> Dict:
    """One paired X per instance that reaches the context step, in instance order, stopping after ``limit`` pairs.
    ``make_env(arm)`` returns the environment for an arm; with ``independent`` the two arms use different stream
    seeds (calibration controls)."""
    env1, env2 = make_env(0), make_env(1 if independent else 0)
    pairs, literal, closing, skipped, examined = [], [], [], 0, 0
    for i, inst in enumerate(instances):
        if limit is not None and len(pairs) >= limit:
            break
        examined += 1
        c = context_step(inst, tup.context)
        if c is None:
            skipped += 1
            continue
        xs, cl = [], []
        for env, action in ((env1, tup.a1), (env2, tup.a2)):
            run = EpisodeRun(env, i, support, cfg)
            ok = True
            while run.t < c:
                if run.done:
                    ok = False
                    break
                run.decide(0)                                     # the reference policy: No-op
            if not ok or run.done:
                xs = None
                break
            xs.append(literal_descriptor(run.decide(action)))
            cl.append(not run.done and run.is_closing_decision())       # next snapshot closes the session
        if xs is None:
            skipped += 1
            continue
        literal.append(tuple(xs))
        closing.append(tuple(cl))
        pairs.append((with_closing(xs[0], cl[0]), with_closing(xs[1], cl[1])))
    return {"pairs": pairs, "literal": literal, "closing": closing, "skipped": skipped, "examined": examined}


def diagnostics(pairs: Sequence[Tuple], closing: Sequence[Tuple], permutations: int, seed: str) -> Dict:
    """Per-component and literal-reading statistics for one tuple (reported, never a pass criterion). ``pairs`` are
    literal descriptors; ``closing`` the per-arm closing flags."""
    out = {"closing_share_arm1": sum(a for a, _ in closing) / len(closing) if closing else None,
           "closing_share_arm2": sum(b for _, b in closing) / len(closing) if closing else None, "components": {}}
    for name, proj in COMPONENTS.items():
        proj_pairs = pool([(proj(a, ca), proj(b, cb)) for (a, b), (ca, cb) in zip(pairs, closing)])
        st = permutation_test(proj_pairs, permutations, f"{seed}:{name}")
        out["components"][name] = {"tv": st["tv"], "tv_bc": st["tv_bc"], "p": st["p"]}
    st = permutation_test(pool(list(pairs)), permutations, f"{seed}:x_literal")
    out["x_literal"] = {"tv": st["tv"], "tv_bc": st["tv_bc"], "p": st["p"],
                        "differs_from_x": any(ca or cb for ca, cb in closing)}
    return out


class AC3Error(ValueError):
    pass


def evaluate_tuples(results: Mapping[str, List[Tuple]], params: Mapping = PROPOSED, seed: str = "cdp-13a-ac3",
                    target: Optional[int] = None) -> Dict:
    """Per-tuple statistics, Holm across tuples and the pass rule. With ``target`` (D-157), a tuple with fewer than
    ``target`` pairs is a shortfall and cannot pass."""
    stats = {}
    for tid, pairs in results.items():
        pooled = pool(pairs)
        st = permutation_test(pooled, params["permutations"], f"{seed}:{tid}:perm")
        st["ci95"] = bootstrap_ci(pooled, st["null_mean"], params["bootstrap"], f"{seed}:{tid}:boot")
        st["ci_degenerate"] = st["ci95"][0] == st["ci95"][1]        # every resample gave the same TV
        st["n"] = len(pairs)
        stats[tid] = st
    adj = holm({k: v["p"] for k, v in stats.items()})
    for k, v in stats.items():
        v["p_holm"] = adj[k]
        v["shortfall"] = target is not None and v["n"] < target
        v["passes"] = (v["p_holm"] < params["alpha"] and v["tv_bc"] >= params["tv_min"] and v["ci95"][0] > 0
                       and not v["shortfall"])
    return stats


HELD_OUT_DOMAIN = DOMAIN_AC3_HELDOUT              # registered in splits.DOMAINS (D-156)


def instances_for(family: str, n: int, offset: int = 0):
    """AC-3 sampling units: S_val instances for validation families; a dedicated domain for held-out families
    (never in S_val; see ``response_model.AC3_INSTANCE_SOURCE``)."""
    from . import splits
    from .personas import generate
    if family in splits.PROPOSED_HELD_OUT_FAMILIES:
        return [generate(family, splits.scenario_seed(HELD_OUT_DOMAIN, family, j), split="ac3",
                         timing_range=splits.PROPOSED_TIMING["in_range"]) for j in range(offset, offset + n)]
    return [generate(family, splits.scenario_seed(splits.DOMAIN_VAL, family, j), split="val",
                     timing_range=splits.PROPOSED_TIMING["in_range"]) for j in range(offset, offset + n)]


DRAW_FACTOR = 2      # instances drawn per tuple: up to DRAW_FACTOR * n, in instance order, until n pairs are reached
NO_BRANCH = ":no_branch"     # A5 (D-202): the tuple's test on X without its reaction-branch component


def suite_instances(n: int) -> List:
    """Every instance ``run_suite(n)`` can draw: the router cache of the final AC-3 run must cover them (G3-08)."""
    from . import response_model as RM
    cap = DRAW_FACTOR * n
    draws = {(t["family"], 0) for t in (*RM.AC3_TUPLES, *RM.AC3_IDENTITY_CONTROLS)}
    draws |= {(t["family"], cap * (1 + k)) for k, t in enumerate(RM.AC3_CALIBRATION_CONTROLS)}
    return [inst for fam, off in sorted(draws) for inst in instances_for(fam, cap, offset=off)]


def run_suite(n: int, *, support, cfg, params: Mapping = PROPOSED, seed: int = 4501, classification=None) -> Dict:
    """Main tuples, exact-identity controls and calibration controls of ``response_model``'s AC-3 registry.

    Sampling (D-157), applied independently to every tuple and control:
    - each targets n paired instances, with n >= ``params["n_min"]`` (spec §17.1; 400 proposed);
    - instances are drawn in index order from the tuple's own source, and the first n that reach the context are
      used, so selection is deterministic and reproducible;
    - at most ``DRAW_FACTOR * n`` instances are drawn (800 for n = 400);
    - instances that never reach the context are skipped and reported by tuple, family and regime;
    - a tuple or control with fewer than n pairs is a **shortfall**, which fails it, and AC-3 then fails.

    The main tuples and identity controls draw instance indices [0, 2n). Calibration control k draws indices
    [2n(1+k), 2n(2+k)), disjoint from the main tuples and from each other."""
    from . import response_model as RM
    from .e1 import E1Environment
    if not isinstance(n, int) or n < params["n_min"]:
        raise AC3Error(f"n must be an integer >= n_min = {params['n_min']} (spec §17.1)")
    cap = DRAW_FACTOR * n

    def env_maker(regime, insts):
        return lambda arm: E1Environment(master_seed=seed + 7919 * arm, run_id="ac3", max_steps=50, regime=regime,
                                         point={}, apply_delay=0, instances=insts, classification=classification)

    sampling = {}

    def collect(t, kind, offset=0, independent=False):
        insts = instances_for(t["family"], cap, offset=offset)
        tup = Tuple3(t["id"], t["family"], t["regime"], t["a1"], t["a2"], t["context"])
        obs = paired_observations(env_maker(t["regime"], insts), insts, tup, support, cfg, independent, limit=n)
        sampling[t["id"]] = {"kind": kind, "family": t["family"], "regime": t["regime"], "context": t["context"],
                             "instance_indices": [offset, offset + cap], "target": n, "draw_cap": cap,
                             "pairs": len(obs["pairs"]), "examined": obs["examined"], "skipped": obs["skipped"],
                             "shortfall": len(obs["pairs"]) < n}
        return obs
    main, literal, closing = {}, {}, {}
    for t in RM.AC3_TUPLES:
        obs = collect(t, "main")
        main[t["id"]], literal[t["id"]], closing[t["id"]] = obs["pairs"], obs["literal"], obs["closing"]
    no_branch = {tid + NO_BRANCH: [(a[:2], b[:2]) for a, b in pairs] for tid, pairs in main.items()}   # D-158 X shows closing
    stats = evaluate_tuples({**main, **no_branch}, params, f"cdp-13a-ac3:{seed}", target=n)   # one Holm family (D-206)
    comp_perms = params.get("component_permutations", COMPONENT_PERMUTATIONS)
    diag = {tid: diagnostics(literal[tid], closing[tid], comp_perms, f"cdp-13a-ac3-diag:{seed}:{tid}") for tid in main}
    identity = {}
    for t in RM.AC3_IDENTITY_CONTROLS:
        obs = collect(t, "identity")
        pairs = obs["pairs"]
        identity[t["id"]] = {"n": len(pairs), "tv": tv([a for a, _ in pairs], [b for _, b in pairs]),
                             "all_pairs_identical": all(a == b for a, b in pairs)
                             and all(a == b for a, b in obs["literal"]) and all(a == b for a, b in obs["closing"]),
                             "shortfall": len(pairs) < n, "kind": t["kind"]}
    calibration, cal_pooled = {}, {}
    for k, t in enumerate(RM.AC3_CALIBRATION_CONTROLS):
        pairs = collect(t, "calibration", offset=cap * (1 + k), independent=True)["pairs"]
        st = permutation_test(pool(pairs), params["permutations"], f"cdp-13a-ac3-nc:{seed}:{t['id']}")
        calibration[t["id"]] = {"n": len(pairs), "p": st["p"], "rejects": st["p"] < params["alpha_nc"],
                                "differing_pairs": sum(a != b for a, b in pairs), "shortfall": len(pairs) < n}
        cal_pooled[t["id"]] = (pool(pairs), st["null_mean"])
    bound = binomial_upper(len(calibration), params["alpha_nc"])
    rejections = sum(v["rejects"] for v in calibration.values())
    families = sorted({t["family"] for t in RM.AC3_TUPLES})

    def family_passes(suffix):
        return {f: any(stats[t["id"] + suffix]["passes"] for t in RM.AC3_TUPLES if t["family"] == f) for f in families}
    composite, observable = family_passes(""), family_passes(NO_BRANCH)
    family_pass = {f: composite[f] and observable[f] for f in families}          # A5: both, same tuple or another
    shortfalls = sorted(k for k, v in sampling.items() if v["shortfall"])
    identity_ok = all(v["tv"] == 0.0 and v["all_pairs_identical"] and not v["shortfall"] for v in identity.values())
    informative = all(v["differing_pairs"] > 0 for v in calibration.values())
    calibration_ok = rejections <= bound and informative and not any(v["shortfall"] for v in calibration.values())
    failures = ([f"shortfall: {k}" for k in shortfalls]
                + [f"no composite pass: {f}" for f, ok in composite.items() if not ok]
                + [f"no pass without the branch: {f}" for f, ok in observable.items() if not ok]
                + ([] if identity_ok else ["identity controls"]) + ([] if calibration_ok else ["calibration controls"]))
    g307 = None
    if params.get("nested_ci"):          # G3-07 (D-202, D-206): reported only, on the non-degenerate CIs
        r, p = params["nested_ci"]["reps"], params["nested_ci"]["permutations"]
        items = {k: (pool(v), stats[k]["null_mean"]) for k, v in {**main, **no_branch}.items()
                 if not stats[k]["ci_degenerate"]}
        g307 = {"reps": r, "permutations": p, "items": {}}
        for k, (pooled, null_mean) in {**items, **cal_pooled}.items():
            std = stats[k]["ci95"] if k in stats else bootstrap_ci(pooled, null_mean, params["bootstrap"],
                                                                  f"cdp-13a-ac3-g307:{seed}:{k}:boot")
            nest = nested_bootstrap_ci(pooled, r, p, f"cdp-13a-ac3-g307:{seed}:{k}")
            g307["items"][k] = {"ci95": list(std), "ci95_nested": list(nest), "lower_bound_change": nest[0] - std[0]}

    def skips_by(field):
        out = {}
        for v in sampling.values():
            agg = out.setdefault(v["kind"], {}).setdefault(v[field], {"examined": 0, "skipped": 0})
            agg["examined"] += v["examined"]
            agg["skipped"] += v["skipped"]
        return out
    return {"params": dict(params), "n_requested": n, "draw_cap": cap, "tuples": stats, "sampling": sampling,
            "skips": {"by_tuple": {k: v["skipped"] for k, v in sampling.items()}, "by_family": skips_by("family"),
                      "by_regime": skips_by("regime")},
            "diagnostics": {"note": "reported for G3 decisions; never part of the pass criterion",
                            "component_permutations": comp_perms, "tuples": diag, "g3_07_nested_ci": g307},
            "n_reached_everywhere": not shortfalls, "shortfalls": shortfalls,
            "min_n": min(v["pairs"] for v in sampling.values()),
            "family_has_passing_tuple": family_pass, "family_composite_pass": composite,
            "family_no_branch_pass": observable,
            "identity_controls": identity,
            "identity_controls_all_zero": all(v["tv"] == 0.0 and v["all_pairs_identical"] for v in identity.values()),
            "identity_controls_ok": identity_ok,
            "calibration_controls": calibration, "calibration_rejections": rejections, "calibration_bound": bound,
            # a control whose two arms never differ cannot reject; it does not check calibration (defect, not a pass)
            "calibration_informative": informative, "calibration_ok": calibration_ok,
            "ac3_pass": not failures, "failures": failures}
